"""A call store over the Redis of a test, under a process lease of its own; each store over a server is a process."""

import asyncio
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from fakeredis import FakeAsyncRedis, FakeServer
from redis.asyncio import Redis
from redis.exceptions import RedisError
from tandem import Hold
from tandem.testing import FakeWakeBus

from hopin.config.constants import RoomClosedReason
from hopin.rooms.models import Account, Room, SeatRecord, TakenPlace, hash_token
from hopin.signaling.call_format import room_key
from hopin.signaling.call_store import (
    CallStore,
    Commit,
    Edit,
    Outbound,
    ParticipantAdded,
    ParticipantRemoved,
    ProcessLease,
    RoomCreated,
    RoomEnded,
    RoomLockSet,
    RoomPlaces,
    SeatForgotten,
    SeatOpened,
    call_leases,
)
from hopin.signaling.frames import PeerId, RoomClosedFrame
from tests.support.signaling_fakes import ROOM_LIMIT

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import pytest
    from tandem.testing import FakeWakeChannel

# A test never waits for a lease to lapse; it ends one with `Leases.end`.
LEASE_LASTS = timedelta(hours=1)


def redis_client(server: FakeServer | str) -> Redis:
    """A client of the Redis a test's processes share: a fakeredis server, or the url of a real Redis."""
    return FakeAsyncRedis(server=server) if isinstance(server, FakeServer) else Redis.from_url(server)


async def _hold(server: FakeServer | str, holder: str) -> str:
    seeding = redis_client(server)
    try:
        return (await call_leases(seeding, LEASE_LASTS).renew(holder)).generation
    finally:
        await seeding.aclose()


def started_lease(server: FakeServer | str) -> ProcessLease:
    """The lease of a process that has started on the server and holds its calls; it starts on a loop of its own, so a
    test that runs a loop can start a process too."""
    holder = secrets.token_hex(8)
    lease = ProcessLease(call_leases(redis_client(server), LEASE_LASTS), holder)
    with ThreadPoolExecutor(max_workers=1) as seeding:
        lease.held_as(Hold(generation=seeding.submit(asyncio.run, _hold(server, holder)).result()))
    return lease


@dataclass(frozen=True)
class Process:
    """One process over a Redis: its store, the client the store reads with and the lease it commits under."""

    store: CallStore
    lease: ProcessLease
    redis: Redis


def process_over(
    server: FakeServer | str, *, place_limit: int = ROOM_LIMIT, wakes: FakeWakeChannel | None = None
) -> Process:
    """One more process over the server, which follows `wakes`, its pod of the test's wake bus; a test that wakes
    nobody gives none."""
    lease = started_lease(server)
    redis = redis_client(server)
    channel = wakes or FakeWakeBus().pod()
    return Process(CallStore(redis, lease, channel, place_limit=place_limit), lease, redis)


@dataclass(frozen=True)
class PlayedProcess:
    """A process that a test played over a real Redis: it is lost when its lease ends, as a kill's lapse ends it."""

    redis_url: str
    holder: str
    generation: str

    def lose(self) -> None:
        async def end() -> None:
            client = redis_client(self.redis_url)
            try:
                await call_leases(client, LEASE_LASTS).end(self.holder, self.generation)
            finally:
                await client.aclose()

        asyncio.run(end())


def played_process[Result](redis_url: str, act: Callable[[Process], Awaitable[Result]]) -> tuple[PlayedProcess, Result]:
    """Run `act` as one more process of the deployment, which holds a lease of its own and commits to the call store,
    and answer the process, whose commits stop with its loop, and what `act` answered."""

    async def run() -> tuple[PlayedProcess, Result]:
        process = process_over(redis_url)
        result = await act(process)
        return PlayedProcess(redis_url, process.lease.holder, process.lease.generation), result

    return asyncio.run(run())


def call_store_over(server: FakeServer | str, *, place_limit: int = ROOM_LIMIT) -> CallStore:
    """The call store of one more process over the server."""
    return process_over(server, place_limit=place_limit).store


def token_of(name: str) -> str:
    """The resume token of the seat `open_seat` opened for the account of that name."""
    return f"{name}-token"


async def open_seat(store: CallStore, name: str, account: Account | None = None) -> PeerId:
    """A seat of the account of that name, or of `account`, which no socket holds."""
    peer_id = seat_of(name)
    record = SeatRecord(account or Account(id=name, name=name), hash_token(token_of(name)), store.generation)
    await store.commit(Commit(edits=(SeatOpened(peer_id, record),)))
    return peer_id


async def host_room(store: CallStore, host: str) -> Room:
    """A room hosted by the account of that name, who sits in it with a seat no socket holds."""
    peer_id = await open_seat(store, host)
    room_id = await store.new_room_id()
    await store.commit(Commit(edits=(RoomCreated(room_id, peer_id),)))
    return await store.get_room(room_id)


def seat_of(name: str) -> PeerId:
    """The seat `host_room` and `seat_in` opened for the account of that name."""
    return PeerId(f"{name}-seat")


async def seat_in(store: CallStore, room_id: str, name: str, account: Account | None = None) -> PeerId:
    """A seat of the account of that name, or of `account`, which no socket holds, in the room."""
    peer_id = await open_seat(store, name, account)
    await store.commit(Commit(edits=(ParticipantAdded(room_id, peer_id),)))
    return peer_id


async def lock_room(store: CallStore, room_id: str, host_seat: PeerId) -> None:
    await store.commit(Commit(edits=(RoomLockSet(room_id, host_seat, locked=True),)))


async def end_room(store: CallStore, room_id: str) -> None:
    await store.commit(Commit(edits=(RoomEnded(room_id, ()),)))


async def take_agent_place(store: CallStore, room_id: str, agent_id: str, account: str | None = None) -> None:
    await store.commit(Commit(places=RoomPlaces(room_id, taken=(TakenPlace(agent_id, account),))))


def agent_ids(room: Room) -> frozenset[str]:
    return frozenset(place.agent_id for place in room.places)


async def strip_agent_accounts(server: FakeServer | str, room_id: str) -> None:
    """Rewrite the room's record as a release that kept no agent's account stored it."""
    redis = redis_client(server)
    stored = json.loads(await redis.hget(room_key(room_id), "d"))
    del stored["agent_accounts"]
    await redis.hset(room_key(room_id), "d", json.dumps(stored))


def seat_removed(room_id: str, peer_id: PeerId) -> Commit:
    """The commit that removes a seat from its room and the store."""
    return Commit(edits=(SeatForgotten(peer_id), ParticipantRemoved(room_id, peer_id)))


def room_closed_for(*peer_ids: PeerId) -> tuple[Outbound, ...]:
    """The end of the call that the host named "host" ended, as a commit logs it for those seats."""
    frame = RoomClosedFrame(reason=RoomClosedReason.ENDED, host_name="host", grace_seconds=None).to_json()
    return tuple(Outbound(peer_id, frame) for peer_id in peer_ids)


def carrying(frame_type: str) -> Callable[[Commit], bool]:
    """Whether a commit logs a frame of that type."""
    return lambda commit: any(outbound.frame["type"] == frame_type for outbound in commit.frames)


def forgetting_only(commit: Commit) -> bool:
    """Whether a commit only forgets seats, as the one that follows a call's end does."""
    return bool(commit.edits) and all(isinstance(edit, SeatForgotten) for edit in commit.edits)


def editing(edit_type: type[Edit]) -> Callable[[Commit], bool]:
    """Whether a commit makes an edit of that type."""
    return lambda commit: any(isinstance(edit, edit_type) for edit in commit.edits)


def fail_next_commit(
    store: CallStore,
    monkeypatch: pytest.MonkeyPatch,
    *,
    when: Callable[[Commit], bool] | None = None,
    error: Exception | None = None,
    times: int = 1,
) -> None:
    """Refuse the next `times` matching `CallStore.commit`s with `error` (a `RedisError` unless given) before they
    write anything, then commit as before: a store that refused or never received the commit, not one whose answer was
    lost."""
    original = store.commit
    refused = 0

    async def failing_commit(commit: Commit) -> tuple[PeerId, ...]:
        nonlocal refused
        if refused < times and (when is None or when(commit)):
            refused += 1
            raise error or RedisError()
        return await original(commit)

    monkeypatch.setattr(store, "commit", failing_commit)
