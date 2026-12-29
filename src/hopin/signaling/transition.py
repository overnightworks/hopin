"""A change of a call as one transition: load the room's view, apply a feature's hook to it, then commit the hook's
state and frames together and wake the seats it sent to. The call core's own actions (a seat opening, a join, a lock, a
leave, a park, a resume, an end) are transitions too, made of edits to rooms and seats beside the frames they send. The
features and the call core commit through one store (`call_store.py`: the calls live in hopin's Redis, and one script
commits each transition), and the commit is the only writer of rooms, seats and seat logs. Work a transition
dispatched runs beside the call, and its results re-enter the room as transitions of their own.

Each hook reads the room's view (`RoomView`: its seats and their accounts and names, its hosts, its parked seats,
whether an agent place is free and the feature's own `Section` of state in that room), puts state, takes or frees agent
places, sends frames and registers the effects on its process only through its `Transition`, and does no other work. A
room that has ended runs no such hook: the transition answers what its caller named for that case and commits nothing.
A hook that may meet no room, such as a seat's leave, reads a `RoomView` or a `NoRoom` and changes through a `Change`,
which frees places and registers effects but keeps no state and sends nothing; a frame from a seat in no call reaches a
hook that may only send to that seat (`SendingChange`). The
store commits state, places and frames in one script, and a hook that raises commits none of them and runs no effect.
The effects (`after_commit`) run in the order they were registered once the store holds the change, before any work,
in-room change or follower. A room's transitions run one at a time within a process, and a hook runs once: a commit
that meets another process's change to what the hook read fails loud, except one that only frees agent places, whose
release is applied again to the room read afresh. Only then are the seats it sent to woken, each writing its logged
frames in the order of their seq; a seat another process serves is woken there (`seat_wakes.py`).

A commit of the call core is carried out at once, its sockets let go and its deadlines set and cancelled before anything
is awaited; then the features hear of it, in the order of its edits and in the same turn of the room.

- A transition may follow itself with another hook, which reads the room as the first one left it and its effects
  made it; a hook that must show the room what its own writes left does so in a follower. The seats of both are woken
  together, also when a later hook or commit fails.
- A seat's departure is told in a commit of its own, drafted again against another process's change as every decision
  of the call core is; then each feature's `seat_left` runs once, and no seat is woken before the last has committed, so
  the room never hears an outdated frame after the leave; the seats of the commits that landed are woken also when a
  feature's `seat_left` fails.
- A frame may name the frames of its seat's queue it supersedes (`Supersedes`, such as a newer answer count an older
  one); the commit drops those not yet being written, and a frame whose write has begun is written all the same.
- The changes a feature starts itself run on the same transitions (`FeatureTransitions`, handed to the feature by
  `attach`). A step whose writes must not hold its caller back, such as showing a started sentence, runs in a turn of
  its own (`in_own_turn`).
- A hook's other work, a call to another service or to a seat's socket, is `Work` the transition dispatches: it runs on
  the process that holds its seat's socket, reaches a connection only there (`LiveSeats.connection_of`), and its
  results re-enter the room as transitions of their own.
"""

import asyncio
import contextlib
from dataclasses import dataclass, field, replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol, cast

import structlog

from hopin.config.constants import RESUME_WINDOW_SECONDS
from hopin.rooms.models import TakenPlace
from hopin.signaling.call_store import (
    Commit,
    CommitRefusedError,
    Edit,
    HostGraceCleared,
    HostGraceStarted,
    Outbound,
    ParticipantRemoved,
    RoomEnded,
    RoomPlaces,
    SeatForgotten,
    SeatParked,
    SeatTakenOver,
)
from hopin.signaling.frames import PeerId
from hopin.signaling.own_turns import OwnTurns
from hopin.signaling.scheduler import DeadlineKind
from hopin.signaling.seat_wakes import SeatWakes
from hopin.signaling.seats import Seats

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping, Sequence

    from starlette.requests import HTTPConnection

    from hopin.rooms.models import Room
    from hopin.signaling.call_store import CallStore
    from hopin.signaling.frames import JsonObject
    from hopin.signaling.replay import Supersedes
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.seats import SeatSocket

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


def failure_fields(error: BaseException) -> dict[str, str]:
    """What a failure's log line carries of its error: the type alone, never its message or what the work carried."""
    return {"error_type": type(error).__name__}


@dataclass(frozen=True)
class Section[State]:
    """A feature's own state in each room, named once by the feature that owns it."""

    name: str


@dataclass(frozen=True)
class _View:
    """What a view of a call reads: the seats of a room, their accounts and names, its hosts and parked seats, whether
    an agent place is free and the feature's own `Section` of state in it. The view of no room has none of them."""

    members: tuple[PeerId, ...] = ()
    hosts: frozenset[PeerId] = frozenset()
    names: Mapping[PeerId, str] = field(default_factory=lambda: MappingProxyType({}))
    accounts: Mapping[PeerId, str] = field(default_factory=lambda: MappingProxyType({}))
    parked: frozenset[PeerId] = frozenset()
    elsewhere: frozenset[PeerId] = frozenset()
    """The seats another process generation holds, whose work that process runs."""
    has_free_place: bool = False
    """Whether the room has a place left for another joined agent."""
    agent_accounts: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    """The subject of the account of each joined agent that has one of its own, by agent id, in the order the agents
    took their places; a person's own agent is not listed."""
    sections: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))

    def name_of(self, peer_id: PeerId) -> str:
        """The name the call shows for a seat of the room, or for the seat whose leave the transition hears."""
        return self.names[peer_id]

    def is_host(self, peer_id: PeerId) -> bool:
        """Whether the seat's account hosts the room."""
        return peer_id in self.hosts

    def seats_in(self, account_id: str) -> tuple[PeerId, ...]:
        """The seats the account holds in the room, parked ones included."""
        return tuple(peer_id for peer_id in self.members if self.accounts[peer_id] == account_id)

    def is_parked(self, peer_id: PeerId) -> bool:
        """Whether the seat of the room has lost its socket and waits for a resume."""
        return peer_id in self.parked

    def section[State](self, section: Section[State]) -> State | None:
        # Only `Transition.put` writes a section, and it takes the section's own state type.
        return cast("State | None", self.sections.get(section.name))


@dataclass(frozen=True)
class RoomView(_View):
    """One room that stands, as its transition loaded it."""

    room_id: str = field(kw_only=True)

    def room_of(self, peer_id: PeerId) -> str | None:
        return self.room_id if peer_id in self.members else None

    def naming(self, peer_id: PeerId, name: str) -> RoomView:
        """This view with the name of a seat it no longer holds, for the transition that hears that seat's leave."""
        names = MappingProxyType({**self.names, peer_id: name})
        # A field-by-field copy drops each field it leaves out; `replace` keeps all and returns its argument type.
        return replace(self, names=names)  # NOSONAR(S5886) replace returns a RoomView here


@dataclass(frozen=True)
class NoRoom(_View):
    """The view of a seat outside any call, or of a room that has ended: nothing in it."""


@dataclass(frozen=True)
class Work:
    """A call to another service or to a seat's socket, which a hook never makes itself: a transition dispatches it,
    and it runs on the process that holds the socket of `seat`. `key` names it among the feature's work."""

    key: str
    seat: PeerId


@dataclass
class StoreChange:
    """What the store commits of any change: the seat it acts for and the frames it sends, none for a change that
    cannot send. Nobody constructs it; a hook gets one of its subclasses."""

    acting: PeerId | None = None

    def outbound(self) -> Sequence[Outbound]:
        """The frames the commit logs: none for a change that cannot send."""
        return ()


@dataclass
class SendingChange(StoreChange):
    """A store change that sends frames, to the seats of its room or, from a seat outside any call, to that seat."""

    frames: list[Outbound] = field(default_factory=list)
    log_broken_write: Callable[[BaseException], None] | None = None

    def send(self, peer_id: PeerId, frame: JsonObject, supersedes: Supersedes | None = None) -> None:
        """Send as the call core sends: logged for a resume, held while the seat is parked or replaying. The commit
        drops the frames it supersedes from the seat's queue, so a seat a slow write holds back never gets an outdated
        one; a frame whose write has begun is written all the same."""
        self.frames.append(Outbound(peer_id, frame, supersedes))

    def log_broken_writes_with(self, log_failure: Callable[[BaseException], None]) -> None:
        """Hand a seat's broken write of this change's frames to `log_failure`, which logs it with `failure_fields`
        and never a frame's text, instead of raising it; every other seat has its frames either way."""
        self.log_broken_write = log_failure

    def outbound(self) -> Sequence[Outbound]:
        return self.frames


@dataclass
class Change(StoreChange):
    """What a hook that sends nothing changes in a room that stands or that has ended: the agent places it frees, the
    effects it registers on its process and the changes of other rooms it commits right after, which only a feature's
    commit runs."""

    released_agents: list[str] = field(default_factory=list)
    after_commits: list[Callable[[], None]] = field(default_factory=list)
    in_rooms: list[tuple[str, Callable[[RoomView | NoRoom, Change], None]]] = field(default_factory=list)

    def release_agent_place(self, agent_id: str) -> None:
        """Free the agent's place; a room that has ended holds none."""
        self.released_agents.append(agent_id)

    def after_commit(self, *effects: Callable[[], None]) -> None:
        """Run the effects, in this order, once the store holds the change: what the hook changes of its own in this
        process, such as the feature's memory, a signal, a log line, a deadline or a turn. A hook that raises, or a
        commit that fails, runs none of them. An effect must not raise or validate."""
        self.after_commits.extend(effects)

    def in_room(self, room_id: str, hook: Callable[[RoomView | NoRoom, Change], None]) -> None:
        """Apply the hook to that room's view as a change of its own, committed right after this one, for a room this
        change's view is not of, such as the room a seat has left; the view is of no room when it has ended."""
        self.in_rooms.append((room_id, hook))

    def written(self) -> Mapping[str, object]:
        """The state of the sections the commit writes: none for a change that keeps no state."""
        return MappingProxyType({})

    def taken(self) -> Sequence[TakenPlace]:
        """The agent places the commit takes: none for a change that takes none."""
        return ()


@dataclass
class Transition(Change, SendingChange):
    """What one hook of a room that stands changes and the frames it sends, applied only by the commit: the state it
    keeps, the agent places it takes, the work it dispatches or stops and the hooks it follows with, which run on the
    room's view once it has committed."""

    puts: dict[str, object] = field(default_factory=dict)
    seated_agents: list[TakenPlace] = field(default_factory=list)
    dispatched: list[Work] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    followers: list[Callable[[RoomView, Transition], None]] = field(default_factory=list)

    def put[State](self, section: Section[State], state: State) -> None:
        self.puts[section.name] = state

    def take_agent_place(self, agent_id: str, account: str | None) -> None:
        """Seat the joined agent among the room's people, with the subject of the account it has of its own, none for a
        person's own agent; the view must have a free place for it."""
        self.seated_agents.append(TakenPlace(agent_id, account))

    def dispatch(self, work: Work) -> None:
        """Run the work once the change has committed."""
        self.dispatched.append(work)

    def stop(self, key: str) -> None:
        """Stop the feature's work of that key, if it still runs, once the change has committed."""
        self.stopped.append(key)

    def follow(self, hook: Callable[[RoomView, Transition], None]) -> None:
        """Apply the hook to the room's view as a transition of its own once this one has committed, so it reads what
        this one changed; the seats of both are woken together."""
        self.followers.append(hook)

    def written(self) -> Mapping[str, object]:
        return self.puts

    def taken(self) -> Sequence[TakenPlace]:
        return self.seated_agents


@dataclass
class CoreTransition(SendingChange):
    """A transition of the call core: the edits it makes to rooms and seats, applied in order by the commit, beside the
    frames it sends. An edit that refuses, such as a join of a locked room, leaves the edits after it unapplied. It
    has no work, followers or in-room changes: the call core's own commit runs none."""

    edits: list[Edit] = field(default_factory=list)
    sockets: dict[PeerId, SeatSocket] = field(default_factory=dict)
    forgotten: dict[PeerId, SeatSocket | None] = field(default_factory=dict)

    def edit(self, edit: Edit) -> None:
        self.edits.append(edit)

    def forget_seat(self, peer_id: PeerId, socket: SeatSocket | None) -> None:
        """Forget the seat and, once the store has, let go of the socket the decision was checked against, none when
        this process held no socket for the seat: then the seat is woken, for the process that does. The socket is
        never looked up again, so one a resume bound meanwhile stays."""
        self.edit(SeatForgotten(peer_id))
        self.forgotten[peer_id] = socket

    def attach_socket(self, peer_id: PeerId, socket: SeatSocket) -> None:
        """Make the socket the one that serves the seat, once the edits have committed."""
        self.sockets[peer_id] = socket


@dataclass(frozen=True)
class Committed:
    """A change the store has committed: the seats it logged frames for, which are still to be woken, the log a broken
    write of them is written with, none to raise it, and what the features still have to hear of its edits."""

    woken: tuple[PeerId, ...]
    log_broken_write: Callable[[BaseException], None] | None = None
    hearings: tuple[Callable[[], Awaitable[None]], ...] = ()

    async def tell_features(self) -> None:
        for hearing in self.hearings:
            await hearing()


class LiveSeats(Protocol):
    """The seats whose sockets this process holds."""

    def connection_of(self, peer_id: PeerId) -> HTTPConnection:
        """The connection that serves the seat now, carrying its sign-in; the seat's socket is held here."""


class WorkRoom(Protocol):
    """The room a work was dispatched in, which the work's results re-enter."""

    @property
    def room_id(self) -> str:
        """The room's id."""

    async def view(self) -> RoomView | NoRoom:
        """The room's view now; a room that has ended is the view of no room."""

    async def apply[Outcome, Gone](
        self, hook: Callable[[RoomView, Transition], Outcome], *, gone: Gone
    ) -> Outcome | Gone:
        """Apply the hook to the room's view now as one transition, commit it and wake its seats; a room that has
        ended answers `gone`, commits nothing and does not run the hook."""


class Calls:
    """This process's calls as the transitions see them: the store's records, the sockets this process holds for its
    seats, the deadlines it times and the sections the features keep in each room. A commit writes the store first; the
    process's own effects (sockets, deadlines, sections, the callbacks that tell the features) follow it."""

    def __init__(
        self,
        store: CallStore,
        deadlines: Deadlines,
        on_room_ended: Callable[[str], None],
        on_seat_changed: Callable[[PeerId], Awaitable[None]],
        on_places_changed: Callable[[str], None],
        on_seat_woken: Callable[[PeerId], Coroutine[None, None, None]],
    ) -> None:
        self._store = store
        self._deadlines = deadlines
        self._on_room_ended = on_room_ended
        self._on_seat_changed = on_seat_changed
        self._on_places_changed = on_places_changed
        self._seats = Seats(store)
        self._seat_wakes = SeatWakes(store.wakes, self._seats, on_seat_woken, failure_fields)
        self._sections: dict[str, dict[str, object]] = {}
        self._unwritten_seqs: dict[PeerId, tuple[int, asyncio.Task[object] | None]] = {}

    @property
    def seats(self) -> Seats:
        return self._seats

    @property
    def seat_wakes(self) -> SeatWakes:
        return self._seat_wakes

    @property
    def store(self) -> CallStore:
        return self._store

    def action(self, room_id: str | None) -> contextlib.AbstractAsyncContextManager[None]:
        """Run the decisions and commits of one room, one at a time within this process."""
        return self._store.action(room_id)

    async def load(self, room_id: str | None) -> RoomView | NoRoom:
        """The room's view now; an ended room or none is the view of no room. A listed seat without a record has left
        since the room was read, so the room is read again; one that is still listed is the store's fault."""
        room = None if room_id is None else await self._store.find_room(room_id)
        while room is not None:
            try:
                return await self._view_of(room)
            except CommitRefusedError:
                latest = await self._store.find_room_again(room.room_id)
                if latest is not None and set(room.participant_ids) <= set(latest.participant_ids):
                    raise
                room = latest
        return NoRoom()

    async def _view_of(self, room: Room) -> RoomView:
        members = tuple(PeerId(peer_id) for peer_id in room.participant_ids)
        records = dict(
            zip(members, await asyncio.gather(*(self._store.record_of(peer_id) for peer_id in members)), strict=True)
        )
        return RoomView(
            room_id=room.room_id,
            members=members,
            hosts=frozenset(peer_id for peer_id in members if room.is_hosted_by(records[peer_id].account)),
            names=MappingProxyType({peer_id: records[peer_id].account.name for peer_id in members}),
            accounts=MappingProxyType({peer_id: records[peer_id].account.id for peer_id in members}),
            parked=frozenset(peer_id for peer_id in members if records[peer_id].park is not None),
            elsewhere=frozenset(
                peer_id for peer_id in members if records[peer_id].generation != self._store.generation
            ),
            has_free_place=room.has_free_place_for_agent(self._store.place_limit),
            agent_accounts=MappingProxyType(room.agent_accounts),
            sections=MappingProxyType(dict(self._sections.get(room.room_id, {}))),
        )

    async def room_of(self, peer_id: PeerId) -> str | None:
        return await self._store.room_of(peer_id)

    async def load_seat(self, peer_id: PeerId) -> RoomView | NoRoom:
        """The view of the room the seat sits in; a seat in no call, one that left while it was read included, sees no
        room."""
        view = await self.load(await self._store.room_of(peer_id))
        return view if peer_id in view.members else NoRoom()

    def receive(self, peer_id: PeerId, seq: int) -> None:
        """Note the seq of the browser's frame about to be applied. Only a commit made by the task that handles the
        frame writes it, after the frame's edits applied, so a frame is never counted received without its effect and
        another seat's commit never takes it. A frame that changes nothing is settled by `settle_received`."""
        self._unwritten_seqs[peer_id] = (seq, asyncio.current_task())

    async def settle_received(self, peer_id: PeerId) -> None:
        """Commit the seq of a frame that no commit has written, which changed nothing."""
        if peer_id in self._unwritten_seqs:
            await self.commit_edits(CoreTransition())

    async def _write(
        self, change: StoreChange, edits: Sequence[Edit] = (), places: RoomPlaces | None = None
    ) -> tuple[PeerId, ...]:
        """Write the change's edits, agent places and frames, and name the seats to wake. The seq of the browser frame
        this task handles is written once the edits applied, so a refused edit leaves it to the commit that tells the
        browser of the refusal."""
        forgotten = {edit.peer_id for edit in edits if isinstance(edit, SeatForgotten)}
        received = self._received_by_this_task()
        woken = await self._store.commit(
            Commit(
                edits=tuple(edits),
                frames=tuple(change.outbound()),
                places=places,
                acting=change.acting,
                received={peer_id: seq for peer_id, seq in received.items() if peer_id not in forgotten},
            )
        )
        for peer_id in received:
            self._unwritten_seqs.pop(peer_id, None)
        return woken

    async def commit_in_room(self, room_id: str, change: Change) -> tuple[PeerId, ...]:
        """Write the change's agent places, sections and frames in the room, and name the seats to wake."""
        places = RoomPlaces(room_id, tuple(change.taken()), tuple(change.released_agents))
        write = partial(self._write, change, places=places)
        # A commit that only frees places is a difference, not a decision: against another process's change it is
        # applied to the room read again, without running the hook again.
        if places.released and not places.taken:
            woken = await self._store.deciding(room_id, write)
        else:
            woken = await write()
        if change.written():
            self._sections.setdefault(room_id, {}).update(change.written())
        if places.taken or places.released:
            self._on_places_changed(room_id)
        return woken

    async def commit_beside(self, change: StoreChange) -> tuple[PeerId, ...]:
        """Write the frames of a change beside any room, and name the seats to wake."""
        return await self._write(change)

    async def commit_core(self, transition: CoreTransition) -> Committed:
        """Commit a transition of the call core, leaving the features to be told and the seats it sent to to be
        woken."""
        edits = tuple(transition.edits)
        resumed_from_park = await self._parked_before_takeover(edits)
        woken = await self._write(transition, edits)
        for peer_id, socket in transition.sockets.items():
            socket.generation = self._store.generation
            self._seats.attach(peer_id, socket)
        heard = [self._follow(edit, resumed_from_park, transition.forgotten) for edit in edits]
        unheld = (peer_id for peer_id, socket in transition.forgotten.items() if socket is None)
        return Committed(
            (*woken, *unheld), transition.log_broken_write, tuple(hearing for hearing in heard if hearing is not None)
        )

    async def _parked_before_takeover(self, edits: Sequence[Edit]) -> dict[PeerId, bool]:
        return {
            edit.peer_id: (await self._store.record_of(edit.peer_id)).park is not None
            for edit in edits
            if isinstance(edit, SeatTakenOver)
        }

    def _received_by_this_task(self) -> dict[PeerId, int]:
        handling = asyncio.current_task()
        return {peer_id: seq for peer_id, (seq, task) in self._unwritten_seqs.items() if task is handling}

    async def commit_edits(self, transition: CoreTransition) -> None:
        """Commit a transition of the call core that sends nothing and of which no feature hears: an opened or
        forgotten seat, or a received seq alone."""
        await self.commit_core(transition)

    def _follow(
        self, edit: Edit, resumed_from_park: Mapping[PeerId, bool], forgotten: Mapping[PeerId, SeatSocket | None]
    ) -> Callable[[], Awaitable[None]] | None:
        """Carry out what this process does itself once the store holds the edit, its sockets and deadlines, and answer
        what the features have to hear of it."""
        match edit:
            case SeatForgotten(peer_id):
                self._unwritten_seqs.pop(peer_id, None)
                self._seats.detach(peer_id, forgotten[peer_id])
                self._deadlines.cancel(DeadlineKind.RESUME_WINDOW, peer_id)
            case SeatParked(peer_id, _):
                self._deadlines.set(DeadlineKind.RESUME_WINDOW, peer_id, RESUME_WINDOW_SECONDS)
                return partial(self._on_seat_changed, peer_id)
            case SeatTakenOver(peer_id, _):
                self._deadlines.cancel(DeadlineKind.RESUME_WINDOW, peer_id)
                if resumed_from_park[peer_id]:
                    return partial(self._on_seat_changed, peer_id)
            case ParticipantRemoved(_, peer_id):
                return partial(self._on_seat_changed, peer_id)
            case RoomEnded(room_id, _):
                self._deadlines.cancel(DeadlineKind.HOST_GRACE, room_id)
                return partial(self._tell_room_ended, room_id)
            case HostGraceStarted(room_id, _, deadline):
                self._deadlines.set(DeadlineKind.HOST_GRACE, room_id, deadline - self._deadlines.now())
            case HostGraceCleared(room_id):
                self._deadlines.cancel(DeadlineKind.HOST_GRACE, room_id)
        return None

    async def _tell_room_ended(self, room_id: str) -> None:
        self._on_room_ended(room_id)

    @contextlib.asynccontextmanager
    async def waking(self) -> AsyncIterator[list[Committed]]:
        """Yield the list the block puts its commits into, and wake their seats together as the block ends, failed or
        not."""
        committed: list[Committed] = []
        try:
            yield committed
        finally:
            await self.wake_committed(committed)

    async def wake_committed(self, committed: Sequence[Committed]) -> None:
        """Wake the seats of transitions committed together once every one of them is logged, so a frame of one
        supersedes the other's before any is written. A broken write raises unless each transition names the log it
        is written with."""
        woken = tuple(dict.fromkeys(peer_id for each in committed for peer_id in each.woken))
        broken_writes = await self.wake(woken)
        logs = [each.log_broken_write for each in committed]
        if not broken_writes:
            return
        first = logs[0]
        if first is None or None in logs:
            raise broken_writes[0]
        for error in broken_writes:
            first(error)

    async def wake(self, peer_ids: tuple[PeerId, ...]) -> list[Exception]:
        """Wake the seats other processes serve, then write the logged frames of those served here to their sockets,
        and name the writes that broke. The publishes come first: the Redis client bounds their time, and nothing bounds
        a write to a browser that stalls."""
        unpublished = await self._seat_wakes.publish([each for each in peer_ids if self._seats.find(each) is None])
        broken_writes: list[Exception] = []
        for peer_id in peer_ids:
            delivered = False
            while not delivered:
                try:
                    await self._seats.deliver(peer_id)
                    delivered = True
                except Exception as error:  # A broken write has used up its frame, so the next try writes the next one.
                    broken_writes.append(error)
        if unpublished is not None:
            raise unpublished
        return broken_writes

    def rooms_with_sections(self) -> tuple[str, ...]:
        """The rooms whose sections this process holds, those a person has left included."""
        return tuple(self._sections)

    def end(self, room_id: str) -> None:
        """Drop the sections of a room that has ended."""
        self._sections.pop(room_id, None)

    def end_all(self) -> None:
        """Drop every room's sections, as the process's calls end."""
        self._sections.clear()


@dataclass(eq=False)
class _RunningWork:
    room_id: str
    task: asyncio.Task[None]


class Worker(Protocol):
    """What runs the work a feature's transitions dispatch."""

    @property
    def name(self) -> str:
        """The feature's name."""

    async def run_work(self, work: Work, live_seats: LiveSeats, room: WorkRoom) -> None:
        """As `TransitionFeature.run_work`."""

    def stop_work(self, key: str) -> None:
        """As `TransitionFeature.stop_work`."""


class FeatureTransitions:
    """One feature's transitions: each loads a room's view, applies a hook to it and commits what the hook changed,
    and the work they dispatch runs here, where the seats' sockets are held."""

    def __init__(self, worker: Worker, store: Calls, live_seats: LiveSeats) -> None:
        self._worker = worker
        self._store = store
        self._live_seats = live_seats
        self._works: dict[str, _RunningWork] = {}
        self._steps = OwnTurns()

    async def view(self, room_id: str | None) -> RoomView | NoRoom:
        """The room's view now; an ended room or none is the view of no room."""
        return await self._store.load(room_id)

    async def seat_view(self, peer_id: PeerId) -> RoomView | NoRoom:
        """The view of the room the seat sits in; a seat in no call sees no room."""
        return await self._store.load_seat(peer_id)

    def is_working(self, key: str) -> bool:
        """Whether the work of that key runs."""
        return key in self._works

    async def apply[Outcome, Gone](
        self, room_id: str, hook: Callable[[RoomView, Transition], Outcome], *, gone: Gone
    ) -> Outcome | Gone:
        """Apply the hook to the room's view now as one transition, commit it and wake its seats; a room that has ended
        answers `gone`, commits nothing and does not run the hook."""
        [outcome] = await self.apply_each([room_id], hook, gone=gone)
        return outcome

    async def apply_each[Outcome, Gone](
        self, room_ids: Sequence[str], hook: Callable[[RoomView, Transition], Outcome], *, gone: Gone
    ) -> list[Outcome | Gone]:
        """Apply the hook to each room's view as one transition per room, and commit every one of them before any seat
        is woken; a room that has ended answers `gone`."""
        async with self._store.waking() as committed:
            return [await self._transit(room_id, hook, gone, committed) for room_id in room_ids]

    async def apply_for_seat[Outcome, Gone](
        self, peer_id: PeerId, hook: Callable[[RoomView, Transition], Outcome], *, gone: Gone
    ) -> Outcome | Gone:
        """Apply the hook to the view of the room the seat sits in as one transition for that seat, commit it and wake
        its seats; a seat in no call, or whose room has ended, answers `gone` and commits nothing."""
        async with self._store.waking() as committed:
            return await self._transit(await self._store.room_of(peer_id), hook, gone, committed, peer_id)

    async def beside_rooms(self, peer_id: PeerId, hook: Callable[[SendingChange], bool]) -> bool:
        """Apply the hook to a change of the seat `peer_id`, which sits in no call, commit it and wake the seats it sent
        to; it writes beside any room, also when it sends nothing, so the seat's frame is counted received."""
        async with self._store.waking() as committed, self._store.action(None):
            change = SendingChange(acting=peer_id)
            outcome = hook(change)
            committed.append(Committed(await self._store.commit_beside(change), change.log_broken_write))
            return outcome

    async def _transit[Outcome, Gone](
        self,
        room_id: str | None,
        hook: Callable[[RoomView, Transition], Outcome],
        gone: Gone,
        committed: list[Committed],
        acting: PeerId | None = None,
    ) -> Outcome | Gone:
        """Load the room under its action and apply the hook as one transition, committing it into `committed`; a room
        that has ended, or none, answers `gone` and commits nothing."""
        async with self._store.action(room_id):
            view = await self._store.load(room_id)
            if isinstance(view, NoRoom):
                return gone
            transition = Transition(acting=acting)
            outcome = hook(view, transition)
            await self.commit(view, transition, committed)
            return outcome

    async def change(self, view: RoomView | NoRoom, change: Change) -> None:
        """Commit the change in the view's room, or beside any room when it has ended, then run its effects and its
        changes of other rooms; it cannot send, so no seat waits to be woken."""
        if isinstance(view, RoomView):
            await self._store.commit_in_room(view.room_id, change)
        else:
            await self._store.commit_beside(change)
        self._run_effects(change)
        await self._commit_in_rooms(change)

    async def change_now(self, room_id: str, hook: Callable[[RoomView | NoRoom, Change], None]) -> None:
        """Apply the hook to the room's view now and commit its change before anything suspends; it cannot send, so no
        seat waits to be woken."""
        async with self._store.action(room_id):
            view = await self._store.load(room_id)
            change = Change()
            hook(view, change)
            await self.change(view, change)

    async def commit(self, view: RoomView, transition: Transition, committed: list[Committed]) -> None:
        """Commit the transition into `committed` the moment the store holds it, then run its effects, start and stop
        its work, commit its changes of other rooms and each hook it follows with into `committed` too, so a later
        step's failure, an effect's included, leaves the seats of every commit already made to be woken. Only a
        feature's commit runs the effects, work, in-room changes and followers; the call core's own commits have
        none."""
        committed.append(
            Committed(await self._store.commit_in_room(view.room_id, transition), transition.log_broken_write)
        )
        self._run_effects(transition)
        self._start_and_stop_work(view, transition)
        await self._commit_in_rooms(transition)
        for follower in transition.followers:
            followed = await self._store.load(view.room_id)
            if isinstance(followed, RoomView):
                following = Transition()
                follower(followed, following)
                await self.commit(followed, following, committed)

    def _run_effects(self, change: Change) -> None:
        for effect in change.after_commits:
            effect()

    async def _commit_in_rooms(self, change: Change) -> None:
        for room_id, hook in change.in_rooms:
            await self.change_now(room_id, hook)

    def _start_and_stop_work(self, view: RoomView, transition: Transition) -> None:
        for key in transition.stopped:
            if key in self._works:
                self._worker.stop_work(key)
        for work in transition.dispatched:
            if work.seat in view.elsewhere:
                continue
            task = asyncio.create_task(self._work(work, _WorkRoom(self, view.room_id)), name=work.key)
            self._works[work.key] = _RunningWork(view.room_id, task)

    async def _work(self, work: Work, room: _WorkRoom) -> None:
        try:
            await self._worker.run_work(work, self._live_seats, room)
        except Exception as error:
            logger.error("feature_work.failed", feature=self._worker.name, **failure_fields(error))
        finally:
            del self._works[work.key]

    def in_own_turn(self, step: Coroutine[None, None, None], log_failure: Callable[[BaseException], None]) -> None:
        """Run a step of the feature, such as a transition whose seats are woken, in a turn of its own, so its caller
        never waits on a seat's write; `log_failure` logs a step that fails, with `failure_fields`, and the shutdown
        cancels a step that still runs."""
        self._steps.start(step, log_failure)

    def cancel(self, key: str) -> None:
        """Cancel the work of that key, which runs, for a worker whose work ends only so."""
        self._works[key].task.cancel()

    def room_ended(self, room_id: str) -> None:
        """Drop the sections of a room that has ended and stop its work."""
        self._store.end(room_id)
        for key, running in tuple(self._works.items()):
            if running.room_id == room_id:
                self._worker.stop_work(key)

    async def shut_down(self) -> None:
        """Stop the work and the steps and wait until they have ended."""
        self._steps.cancel()
        await self._steps.wait()
        while self._works:
            for key in tuple(self._works):
                self._worker.stop_work(key)
            await asyncio.wait([running.task for running in self._works.values()])


@dataclass(frozen=True)
class _WorkRoom:
    transitions: FeatureTransitions
    room_id: str

    async def view(self) -> RoomView | NoRoom:
        return await self.transitions.view(self.room_id)

    async def apply[Outcome, Gone](
        self, hook: Callable[[RoomView, Transition], Outcome], *, gone: Gone
    ) -> Outcome | Gone:
        return await self.transitions.apply(self.room_id, hook, gone=gone)
