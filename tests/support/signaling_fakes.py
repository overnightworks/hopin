import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from functools import partial
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import structlog
from fastapi import APIRouter
from starlette.websockets import WebSocketState

from hopin.config.constants import STORED_FRAME_MAX_BYTES, WEBSOCKET_DISCONNECT_EVENT
from hopin.errors import InvalidMessageError
from hopin.participation.held_hearing import HeldKind
from hopin.rooms.models import Account
from hopin.signaling.call_store import seat_key
from hopin.signaling.features import PersonPart, TransitionFeature
from hopin.signaling.scheduler import InMemoryDeadlines
from hopin.signaling.transition import RoomView, Section, Work, failure_fields
from tests.support.manual_scheduler import ARRIVAL_CAP_SECONDS

if TYPE_CHECKING:
    from collections.abc import Mapping

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

ROOM_LIMIT = 5


class SocketAccountResolver:
    async def resolve(self, websocket):
        return websocket.account


ADMITTED_ACCOUNT = Account(id="c1", name="c1")


class HeldHearingFake:
    """The hearing tokens held for accounts, by subject, as the agent layer holds them; a test holds one by name."""

    kinds = (HeldKind.HEARING,)

    def __init__(self):
        self.accounts = set()

    def holds(self, kind, account):
        return kind in self.kinds and account in self.accounts

    def forget(self, account):
        self.accounts.discard(account)


class RecordingDeadlines(InMemoryDeadlines):
    """In-memory deadlines that say which (kind, key) are pending: set and not yet cancelled or fired."""

    def __init__(self, scheduler):
        super().__init__(scheduler)
        self.pending_keys = set()

    def register(self, kind, handler):
        async def fired(key):
            self.pending_keys.discard((kind, key))
            await handler(key)

        super().register(kind, fired)

    def set(self, kind, key, due_in):
        super().set(kind, key, due_in)
        self.pending_keys.add((kind, key))

    def cancel(self, kind, key):
        super().cancel(kind, key)
        self.pending_keys.discard((kind, key))


class _Held:
    """Holds the next `parks` accesses of one room or seat to the call store as they arrive, until the test opens the
    gate; the held ones then go on in the order they arrived. `until_held` waits for that many to be held."""

    def __init__(self, key, parks):
        self._key = key
        self._parks = parks
        self._held = 0
        self._arrival = asyncio.Event()
        self._opened = asyncio.Event()

    async def _holds(self, key):
        """Parks the arrival of an access to `key` until the gate opens, as long as the gate has parks left."""
        if key != self._key or self._held >= self._parks:
            return
        self._held += 1
        self._arrival.set()
        await self._opened.wait()

    async def until_held(self, count):
        async with asyncio.timeout(ARRIVAL_CAP_SECONDS):
            while self._held < count:
                self._arrival.clear()
                await self._arrival.wait()

    def open(self):
        self._opened.set()


class RoomGate(_Held):
    """Holds the next `parks` actions of one room; the held ones then take its lock in the order they arrived."""

    def __init__(self, call_store, monkeypatch, room_id, parks):
        super().__init__(room_id, parks)
        original = call_store.action

        @contextlib.asynccontextmanager
        async def gated(room_id):
            await self._holds(room_id)
            async with original(room_id) as scope:
                yield scope

        monkeypatch.setattr(call_store, "action", gated)


class RoomReadGate(_Held):
    """Holds the next `parks` reads of one room's record."""

    def __init__(self, call_store, monkeypatch, room_id, parks):
        super().__init__(room_id, parks)
        original = call_store.find_room

        async def gated(room_id):
            await self._holds(room_id)
            return await original(room_id)

        monkeypatch.setattr(call_store, "find_room", gated)


class SeatReadGate(_Held):
    """Holds the next `parks` reads of one seat's record, which the read of its room waits for: `answered`, so the
    reader holds what stood before, or before the read is made, so it finds what has changed meanwhile."""

    def __init__(self, call_store, monkeypatch, peer_id, parks, *, answered=True):
        super().__init__(peer_id, parks)
        original = call_store.record_of

        async def gated(peer_id):
            if not answered:
                await self._holds(peer_id)
            record = await original(peer_id)
            if answered:
                await self._holds(peer_id)
            return record

        monkeypatch.setattr(call_store, "record_of", gated)


class SeatRecordGate(_Held):
    """Holds one read of a seat's record in the shared Redis, the one after `passes` earlier reads: before it is made,
    so the reader finds what has changed meanwhile, or `answered`, so the reader holds what stood before. A read inside
    a room's action (`room_actions`) passes uncounted: held, it would keep the change the test makes next waiting."""

    def __init__(self, redis, monkeypatch, peer_id, *, passes, answered, room_actions):
        super().__init__(seat_key(peer_id), parks=1)
        self._passes = passes
        original = redis.hgetall

        async def gated(name):
            if room_actions.get():
                return await original(name)
            if name == self._key and self._passes:
                self._passes -= 1
                return await original(name)
            if not answered:
                await self._holds(name)
            record = await original(name)
            if answered:
                await self._holds(name)
            return record

        monkeypatch.setattr(redis, "hgetall", gated)


class CommitGate(_Held):
    """Holds the next commit that matches, at the entry of `CallStore.commit`, before its draft reads a record, or
    `answered`, right after the store replied, so the committer has not yet acted on what it wrote."""

    def __init__(self, call_store, monkeypatch, matches, *, answered=False):
        super().__init__(True, parks=1)
        original = call_store.commit

        async def gated(commit):
            if not answered:
                await self._holds(matches(commit))
            woken = await original(commit)
            if answered:
                await self._holds(matches(commit))
            return woken

        monkeypatch.setattr(call_store, "commit", gated)


class EmptyLogReadGate(_Held):
    """Holds the first read of one seat's log that finds no frame left, once it is answered."""

    def __init__(self, call_store, monkeypatch, peer_id):
        super().__init__((peer_id, ()), parks=1)
        original = call_store.read_log

        async def gated(peer_id, after_seq):
            read = await original(peer_id, after_seq)
            await self._holds((peer_id, None if read is None else read.frames))
            return read

        monkeypatch.setattr(call_store, "read_log", gated)


def make_ws_mock():
    ws = AsyncMock()
    ws.client_state = WebSocketState.CONNECTED
    ws.application_state = WebSocketState.CONNECTED
    ws.send_text = AsyncMock()
    return ws


def account_named(name):
    return Account(id=name, name=name)


def text_frame(data, seq=None):
    numbered = data if seq is None else {**data, "seq": seq}
    return {"type": "websocket.receive", "text": json.dumps(numbered)}


async def broken_write(_text):
    raise RuntimeError("a write that broke")


def disconnect_frame(code):
    return {"type": WEBSOCKET_DISCONNECT_EVENT, "code": code}


@dataclass(eq=False)
class FakeSocket:
    """A minimal socket: the test pushes inbound frames and reads what the handler sent."""

    frames: list[dict]
    account: Account | None = ADMITTED_ACCOUNT
    client_state: WebSocketState = WebSocketState.CONNECTED
    application_state: WebSocketState = WebSocketState.CONNECTED
    accepted: bool = False
    closed_with: int | None = None
    sent: list[dict] = field(default_factory=list)
    send_gate: asyncio.Event | None = None
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    inbox: asyncio.Queue = field(default_factory=asyncio.Queue)
    arrived: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        for frame in self.frames:
            self.inbox.put_nowait(frame)

    async def accept(self) -> None:
        self.accepted = True

    async def close(self, code: int) -> None:
        self.closed_with = code
        self.application_state = WebSocketState.DISCONNECTED
        self.arrived.set()

    async def receive(self) -> dict:
        if self.inbox.empty():
            self.idle.set()
        frame = await self.inbox.get()
        self.idle.clear()
        if frame["type"] == WEBSOCKET_DISCONNECT_EVENT:
            self.client_state = WebSocketState.DISCONNECTED
        return frame

    def push(self, frame: dict) -> None:
        self.idle.clear()
        self.inbox.put_nowait(frame)

    async def send_text(self, text: str) -> None:
        if self.send_gate is not None:
            await self.send_gate.wait()
        self.sent.append(json.loads(text))
        self.arrived.set()

    async def until_closed(self) -> None:
        await self.wait_until(lambda: self.closed_with is not None)

    async def wait_until(self, condition) -> None:
        """Wait until the condition holds, checking it again as each frame or the close arrives rather than by time."""
        async with asyncio.timeout(ARRIVAL_CAP_SECONDS):
            while not condition():
                self.arrived.clear()
                await self.arrived.wait()


PLACES_TOLD = "places_told"


@dataclass(eq=False)
class RecordingFeature(TransitionFeature):
    """A call feature that records what the call core hands it and handles only the frame types it is given."""

    handles: frozenset[str] = frozenset()
    name: str = "recording"
    browser_modules: tuple[str, ...] = ()
    signal_types: Mapping[str, str] = MappingProxyType({})
    offered: list = field(default_factory=list)
    joined: list = field(default_factory=list)
    left: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    placed: list = field(default_factory=list)
    fails_on_places: bool = False

    def on_frame(self, view, peer_id, frame, transition):
        self.offered.append((peer_id, frame))
        return frame.signal_type in self.handles

    def seat_joined(self, view, peer_id, transition):
        self.joined.append(peer_id)

    def seat_left(self, view, peer_id, transition):
        self.left.append((peer_id, view.room_id, view.name_of(peer_id)))

    def seat_changed(self, view, peer_id, change):
        """Records the seat's standing as it is the moment the call core announces the change."""
        in_room = isinstance(view, RoomView) and view.room_of(peer_id) is not None
        self.changed.append((peer_id, in_room, in_room and view.is_parked(peer_id)))

    def agent_places_changed(self, view, transition):
        """Records the room's agent accounts as they are the moment the call core announces the change, and tells every
        seat them, unless it is built to fail there."""
        accounts = dict(view.agent_accounts)
        self.placed.append((view.room_id, accounts))
        if self.fails_on_places:
            raise RuntimeError(f"places of {', '.join(accounts.values())}")
        for member in view.members:
            transition.send(member, {"type": PLACES_TOLD, "accounts": list(accounts.values())})


class ReachedFeature(RecordingFeature):
    """A call feature that records how the call core reaches it for a person: the rooms it is asked for, as
    (hook, room id) with none for the view of no room, and the accounts it is asked to forget with the seats that had
    left by then. It keeps the state of the rooms in `rooms`."""

    def __init__(self):
        super().__init__()
        self.rooms = ()
        self.reached = []
        self.forgotten = []

    def person_part(self, view, account, *, call_ends):
        self.reached.append(("person_part", view.room_id if isinstance(view, RoomView) else None))
        return PersonPart()

    def take_out(self, view, account, transition, *, call_ends):
        self.reached.append(("take_out", view.room_id))
        return PersonPart()

    def rooms_kept(self):
        return self.rooms

    async def forget(self, account):
        self.forgotten.append((account, len(self.left)))


AGENT_LEFT = "agent_left"


@dataclass(eq=False)
class PlacingFeature(RecordingFeature):
    """A call feature that follows a seat's leave as participation does: it changes the room the seat left, there
    freeing the places of the seat's agents, and tells the seats left of each agent with the departure. `agents` are
    the agent ids by the seat that brought them; `taken_out` are the seats whose places it took out."""

    agents: dict = field(default_factory=dict)
    taken_out: list = field(default_factory=list)
    rooms_of_seats: dict = field(default_factory=dict)
    departed: dict = field(default_factory=dict)

    def seat_joined(self, view, peer_id, transition):
        super().seat_joined(view, peer_id, transition)
        self.rooms_of_seats[peer_id] = view.room_id

    def seat_changed(self, view, peer_id, change):
        super().seat_changed(view, peer_id, change)
        if not isinstance(view, RoomView) and (room_id := self.rooms_of_seats.pop(peer_id, None)):
            change.in_room(room_id, partial(self._take_out, peer_id))

    def seat_left(self, view, peer_id, transition):
        super().seat_left(view, peer_id, transition)
        for agent_id in self.departed.pop(peer_id, []):
            for member in view.members:
                transition.send(member, {"type": AGENT_LEFT, "agent": agent_id})

    def _take_out(self, peer_id, _view, change):
        self.taken_out.append(peer_id)
        agents = self.agents.get(peer_id, [])
        for agent_id in agents:
            change.release_agent_place(agent_id)
        change.after_commit(partial(self.departed.__setitem__, peer_id, agents))


STAGED_LINE = Section[str]("staged_line")


class StagingFeature(TransitionFeature):
    """A call feature on transitions: `stage` keeps its line as the room's state and tells every seat the line; a line
    `refused` is kept and told, then refused. `show` tells its sender the line the room keeps. A seat's leave keeps
    `<name> left` as the line and follows with a hook that tells every seat still in the room the line it keeps. `chain`
    stages its line as `stage` does and follows with a hook that tells every seat a `chained` frame. Each staged line
    registers two effects that note it in `effects`; a line `explosive` has a second effect that raises, and the
    `chain` follower notes in `seen_by_follower` what the effects had noted when it ran."""

    name = "staging"
    browser_modules = ()
    signal_types = MappingProxyType({"STAGE": "stage", "SHOW": "show", "CHAIN": "chain"})

    def __init__(self):
        self.effects: list[str] = []
        self.seen_by_follower: list[str] | None = None

    def on_frame(self, view, peer_id, frame, transition):
        if frame.signal_type == "show":
            transition.send(peer_id, {"type": "staged", "line": view.section(STAGED_LINE)})
            return True
        line = frame.data["line"]
        transition.put(STAGED_LINE, line)
        transition.after_commit(partial(self.effects.append, f"{line} first"), partial(self._second_effect, line))
        for member in view.members:
            transition.send(member, {"type": "staged", "line": line})
        if line == "refused":
            raise InvalidMessageError("The line is refused")
        if frame.signal_type == "chain":
            transition.follow(self._tell_the_chain)
        return True

    def seat_joined(self, view, peer_id, transition):
        pass

    def seat_left(self, view, peer_id, transition):
        transition.put(STAGED_LINE, f"{view.name_of(peer_id)} left")
        transition.follow(self._tell_the_line)

    def _tell_the_line(self, view, transition):
        for member in view.members:
            transition.send(member, {"type": "staged", "line": view.section(STAGED_LINE)})

    def _second_effect(self, line):
        if line == "explosive":
            raise RuntimeError("the effect broke")
        self.effects.append(f"{line} second")

    def _tell_the_chain(self, view, transition):
        self.seen_by_follower = list(self.effects)
        for member in view.members:
            transition.send(member, {"type": "chained"})


class WorkingFeature(TransitionFeature):
    """A call feature on transitions with work: `work` dispatches a work of its key on the sender's seat, or on the seat
    its frame names, which runs
    until it is stopped, raises at once when its key is `failing`, or sends its seat a frame beyond the
    store's cap when its key is `oversized`; `stop` stops the work of its key; `step` starts a
    step in a turn of its own that waits until it is cancelled. It records the keys it is asked to stop and the keys of
    the steps that were cancelled."""

    name = "working"
    browser_modules = ()
    signal_types = MappingProxyType({"WORK": "work", "STOP": "stop", "STEP": "step"})

    def __init__(self):
        self.stop_asked: list[str] = []
        self.steps_cancelled: list[str] = []
        self._stops: dict[str, asyncio.Event] = {}
        self._transitions = None

    def attach(self, transitions):
        self._transitions = transitions

    def on_frame(self, view, peer_id, frame, transition):
        key = frame.data["key"]
        if frame.signal_type == "work":
            transition.dispatch(Work(key, frame.data.get("seat", peer_id)))
        elif frame.signal_type == "step":
            self._transitions.in_own_turn(
                self._step(key), lambda error: logger.error("working_step.failed", **failure_fields(error))
            )
        else:
            transition.stop(key)
        return True

    async def _step(self, key):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.steps_cancelled.append(key)
            raise

    def seat_joined(self, view, peer_id, transition):
        pass

    def seat_left(self, view, peer_id, transition):
        pass

    async def run_work(self, work, live_seats, room):
        if work.key == "failing":
            raise RuntimeError("the work broke")
        if work.key == "oversized":
            too_large = {"type": "work_result", "text": "x" * (STORED_FRAME_MAX_BYTES + 1)}
            await room.apply(lambda _view, transition: transition.send(work.seat, too_large), gone=None)
            return
        await self._stops.setdefault(work.key, asyncio.Event()).wait()

    def stop_work(self, key):
        self.stop_asked.append(key)
        self._stops.setdefault(key, asyncio.Event()).set()


@dataclass(frozen=True)
class WitnessFeatureBuilder:
    """A call feature in the shape the app builds from a feature: `witness` is the call feature, which adds no route
    and no bearer resource."""

    witness: RecordingFeature
    sign_in_scopes: tuple[str, ...] = ()
    frame_sources: tuple[str, ...] = ()
    body_size_rules: tuple[object, ...] = ()

    def __call__(self, **_options):
        return SimpleNamespace(feature=self.witness, router=APIRouter(), bearer_resource=None, alive=lambda: True)
