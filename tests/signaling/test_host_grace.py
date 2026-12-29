"""The end of a host's grace: any process that holds its lease ends the call once the minute is over, on the one clock
of the Redis they share."""

import asyncio
import contextlib

import pytest
import pytest_asyncio
from logline.testing import captured
from redis.exceptions import RedisError
from tandem import StoreError

from hopin.config.constants import (
    COMMIT_ATTEMPTS,
    HOST_GRACE_CLAIM_SECONDS,
    HOST_GRACE_SECONDS,
    SignalType,
)
from hopin.signaling import call_owner
from hopin.signaling.call_store import RoomEnded, VersionConflictError
from tests.signaling.support.pods import (
    Pod,
    after,
    frames_of,
    happened,
    heard,
    pod_pair,
    pods_over,
    seated_apart,
    serving,
    types_heard,
    wake_bus,
)
from tests.stores.support.real_redis import ON_FAKEREDIS_AND_REAL_REDIS
from tests.support.call_state import editing, fail_next_commit, redis_client
from tests.support.manual_scheduler import ManualScheduler
from tests.support.signaling_fakes import CommitGate, RoomGate

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

FAST_SECONDS = 0.01
ROOM_CLOSED = SignalType.ROOM_CLOSED.value

bus = pytest.fixture(wake_bus, name="bus")
pods = pytest_asyncio.fixture(pod_pair, name="pods")


@pytest_asyncio.fixture
async def pods_on_their_own_clocks(redis_server, redis_clock, bus):
    """Two processes whose monotonic clocks read different times, as two machines' do, over one Redis clock."""
    first, second = ManualScheduler(redis_clock), ManualScheduler(redis_clock)
    async for pair in pods_over(redis_server, first, second, bus, redis_clock=redis_clock):
        yield pair


@pytest.fixture
def quick_graces(monkeypatch):
    """A serving process looks for due graces every few milliseconds, so a test waits on what it does, not its span."""
    monkeypatch.setattr(call_owner, "HOST_GRACE_SWEEP_SECONDS", FAST_SECONDS)


async def standing(pod, room_id):
    return await pod.process.store.find_room(room_id) is not None


async def stored_graces(server, store):
    """The rooms whose grace is stored as due or claimed."""
    redis = redis_client(server)
    keys = store.graces.keys
    return [room.decode() for name in (keys.due, keys.claimed) for room in await redis.zrange(name, 0, -1)]


async def reads_the_end(browser):
    await browser.socket.wait_until(lambda: ROOM_CLOSED in types_heard(browser))


async def stops_cleanly_after_the_host_left(pods, host):
    here, _ = pods
    async with serving(here):
        await host.drop(1000)


async def is_lost_after_the_host_left(pods, host):
    here, there = pods
    await host.drop(1000)
    generation = here.generation
    await here.die()
    await there.owner.free(generation)


@ON_FAKEREDIS_AND_REAL_REDIS
@pytest.mark.parametrize("guests", [("guest",), ()], ids=["a-guest-on-the-other-process", "nobody-left"])
@pytest.mark.parametrize("leaving", [stops_cleanly_after_the_host_left, is_lost_after_the_host_left])
async def test_call_01_the_grace_outlives_the_process_that_saw_the_host_leave(pods, scheduler, leaving, guests):
    here, there = pods
    host = await here.link.join("host")
    seated = [await there.link.join(name, host.room_id) for name in guests]
    await leaving(pods, host)

    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    stood = await standing(there, host.room_id)
    await scheduler.advance(1)

    assert (stood, await standing(there, host.room_id)) == (True, False)
    for guest in seated:
        await heard(there, guest)
        assert len(frames_of(guest, ROOM_CLOSED)) == 1


@ON_FAKEREDIS_AND_REAL_REDIS
@pytest.mark.usefixtures("quick_graces")
async def test_call_01_two_processes_serving_one_due_grace_end_the_call_once(pods, scheduler):
    here, there = pods
    host = await here.link.join("host")
    guests = [await here.link.join("first", host.room_id), await there.link.join("second", host.room_id)]
    await host.drop(1000)

    async with serving(here), serving(there):
        await scheduler.advance(HOST_GRACE_SECONDS)
        for guest in guests:
            await reads_the_end(guest)

    assert [len(frames_of(guest, ROOM_CLOSED)) for guest in guests] == [1, 1]


async def test_call_01_a_claim_that_ran_out_and_ends_beside_the_next_one_ends_the_call_once(
    pods, scheduler, redis_clock
):
    here, there = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)
    here.leave_the_clock()
    there.leave_the_clock()
    await scheduler.advance(HOST_GRACE_SECONDS)
    [due] = await here.process.store.graces.claim_due(limit=1)

    await asyncio.gather(here.handler.routing.end_due_grace(due), there.handler.routing.end_due_grace(due))
    for pod in pods:
        await pod.handler.routing.finish_grace_ends()

    await heard(there, guest)
    assert len(frames_of(guest, ROOM_CLOSED)) == 1


@ON_FAKEREDIS_AND_REAL_REDIS
async def test_call_01_a_host_back_through_the_other_process_keeps_the_call_on_both(pods, scheduler):
    here, there = pods
    host = await here.link.join("host")
    guests = [await here.link.join("first", host.room_id), await there.link.join("second", host.room_id)]
    await host.drop(1000)
    await scheduler.advance(30)
    await there.link.join("host", host.room_id)

    await scheduler.advance(HOST_GRACE_SECONDS)

    assert (await standing(here, host.room_id), await standing(there, host.room_id)) == (True, True)
    assert [frames_of(guest, ROOM_CLOSED) for guest in guests] == [[], []]


async def back_and_gone_through_the_other_process(pods, room_id):
    _, there = pods
    back = await there.link.join("host", room_id)
    await back.drop(1000)


async def back_through_both_processes_and_gone_from_the_first_last(pods, room_id):
    here, there = pods
    back_there = await there.link.join("host", room_id)
    back_here = await here.link.join("host", room_id)
    await back_there.drop(1000)
    await back_here.drop(1000)


@ON_FAKEREDIS_AND_REAL_REDIS
async def test_call_01_a_host_back_and_gone_again_has_the_whole_minute_from_the_second_leave(pods, scheduler):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1000)
    await scheduler.advance(20)
    await back_and_gone_through_the_other_process(pods, host.room_id)

    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    stood = await standing(here, host.room_id)
    await scheduler.advance(1)

    assert (stood, await standing(here, host.room_id)) == (True, False)


@ON_FAKEREDIS_AND_REAL_REDIS
@pytest.mark.parametrize(
    "returning", [back_and_gone_through_the_other_process, back_through_both_processes_and_gone_from_the_first_last]
)
async def test_call_01_a_grace_started_while_the_first_one_is_ending_keeps_its_own_minute(
    pods, scheduler, monkeypatch, returning
):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1000)
    gate = RoomGate(here.process.store, monkeypatch, host.room_id, parks=1)
    ending = asyncio.create_task(scheduler.advance(HOST_GRACE_SECONDS))
    await gate.until_held(1)
    await returning(pods, host.room_id)

    gate.open()
    await ending

    stood = await standing(here, host.room_id)
    await scheduler.advance(HOST_GRACE_SECONDS)
    assert (stood, await standing(here, host.room_id)) == (True, False)


async def the_return_before_the_end_takes_the_rooms_turn(pods, room_id, monkeypatch):
    here, there = pods
    return RoomGate(here.process.store, monkeypatch, room_id, parks=1), there.link.join("host", room_id)


async def the_return_before_the_end_commits(pods, room_id, monkeypatch):
    here, there = pods
    return CommitGate(here.process.store, monkeypatch, editing(RoomEnded)), there.link.join("host", room_id)


@ON_FAKEREDIS_AND_REAL_REDIS
@pytest.mark.parametrize("arrange", [the_return_before_the_end_takes_the_rooms_turn, the_return_before_the_end_commits])
async def test_call_01_a_host_back_as_the_grace_runs_out_keeps_the_call(pods, scheduler, monkeypatch, arrange):
    here, there = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)
    gate, returning = await arrange(pods, host.room_id, monkeypatch)
    ending = asyncio.create_task(scheduler.advance(HOST_GRACE_SECONDS))
    await gate.until_held(1)

    await returning
    gate.open()
    await ending

    await heard(there, guest)
    assert await standing(here, host.room_id) is True
    assert frames_of(guest, ROOM_CLOSED) == []


@pytest.mark.parametrize(
    ("refusal", "times"),
    [
        pytest.param(RedisError(), 1, id="redis_fails"),
        pytest.param(VersionConflictError(), COMMIT_ATTEMPTS, id="conflicts_use_up_the_tries"),
    ],
)
async def test_call_01_an_end_whose_commit_failed_is_claimed_again_and_happens_once(
    pods, scheduler, monkeypatch, refusal, times
):
    here, there = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)
    fail_next_commit(here.process.store, monkeypatch, when=editing(RoomEnded), error=refusal, times=times)

    await scheduler.advance(HOST_GRACE_SECONDS)
    stood = await standing(here, host.room_id)
    await scheduler.advance(HOST_GRACE_CLAIM_SECONDS)

    assert (stood, await standing(here, host.room_id)) == (True, False)
    await heard(there, guest)
    assert len(frames_of(guest, ROOM_CLOSED)) == 1


async def test_call_01_a_process_that_dies_holding_the_claim_leaves_the_end_to_the_other(pods, scheduler, monkeypatch):
    here, there = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)
    gate = RoomGate(here.process.store, monkeypatch, host.room_id, parks=1)
    ending = asyncio.create_task(scheduler.advance(HOST_GRACE_SECONDS))
    await gate.until_held(1)
    await here.die()
    gate.open()
    await ending

    await scheduler.advance(HOST_GRACE_CLAIM_SECONDS - 1)
    stood = await standing(there, host.room_id)
    await scheduler.advance(1)

    assert (stood, await standing(there, host.room_id)) == (True, False)
    await heard(there, guest)
    assert len(frames_of(guest, ROOM_CLOSED)) == 1


async def test_call_06_a_guest_joining_on_another_process_hears_the_seconds_left_of_one_clock(
    pods_on_their_own_clocks,
):
    here, there = pods_on_their_own_clocks
    here.scheduler.skip(1000)
    host = await here.link.join("host")
    await host.drop(1000)
    await there.scheduler.advance(20)

    guest = await there.link.join("guest", host.room_id)

    assert [frame["seconds_left"] for frame in guest.frames(SignalType.HOST_AWAY)] == [40]


async def test_call_06_a_guest_joining_past_the_minute_of_a_grace_no_process_has_ended_hears_no_seconds_left(
    pods, scheduler
):
    here, there = pods
    host = await here.link.join("host")
    await host.drop(1000)
    here.leave_the_clock()
    there.leave_the_clock()
    await scheduler.advance(HOST_GRACE_SECONDS + 1)

    guest = await there.link.join("guest", host.room_id)

    assert [frame["seconds_left"] for frame in guest.frames(SignalType.HOST_AWAY)] == [0]


@pytest.mark.parametrize(
    ("closing_code", "left_of_the_minute"),
    [
        pytest.param(1006, HOST_GRACE_SECONDS - 10, id="parked_from_its_drop"),
        pytest.param(None, HOST_GRACE_SECONDS, id="connected_from_the_leave"),
    ],
)
async def test_call_11_the_minute_of_a_host_lost_with_its_process_counts(
    pods_on_their_own_clocks, closing_code, left_of_the_minute
):
    """CALL-01, CALL-11."""
    lost, surviving = pods_on_their_own_clocks
    host = await lost.link.join("host")
    guest = await surviving.link.join("guest", host.room_id)
    if closing_code is not None:
        await host.drop(closing_code)
    await surviving.scheduler.advance(10)
    generation = lost.generation
    await lost.die()
    await surviving.owner.free(generation)

    await surviving.scheduler.advance(left_of_the_minute - 1)
    stood = await standing(surviving, host.room_id)
    await surviving.scheduler.advance(1)

    assert (stood, await standing(surviving, host.room_id)) == (True, False)
    await heard(surviving, guest)
    assert len(frames_of(guest, ROOM_CLOSED)) == 1


async def test_call_11_a_parked_hosts_minute_counts_from_its_drop_not_from_the_end_of_its_window(pods, scheduler):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1006)

    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    stood = await standing(here, host.room_id)
    await scheduler.advance(1)

    assert (stood, await standing(here, host.room_id)) == (True, False)


async def the_host_returns_and_ends_the_call(pods, host, _guest):
    _, there = pods
    back = await there.link.join("host", host.room_id)
    await back.say({"type": SignalType.END_ROOM.value})


async def an_erasure_ends_the_call(pods, host, _guest):
    _, there = pods
    await there.handler.routing.end_room_unnamed(host.room_id)


async def a_lapse_takes_the_last_seat(pods, _host, _guest):
    here, there = pods
    generation = there.generation
    await there.die()
    await here.owner.free(generation)


@pytest.mark.parametrize(
    "ending", [the_host_returns_and_ends_the_call, an_erasure_ends_the_call, a_lapse_takes_the_last_seat]
)
async def test_call_01_a_room_that_ends_during_its_grace_leaves_no_due_time(pods, redis_server, ending):
    here, _ = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)

    await ending(pods, host, guest)

    assert await standing(here, host.room_id) is False
    assert await stored_graces(redis_server, here.process.store) == []


async def test_call_01_the_last_guest_leaving_during_the_grace_keeps_the_room_and_its_due_time(
    pods, scheduler, redis_server
):
    here, _ = pods
    host, guest = await seated_apart(pods)
    await host.drop(1000)

    await guest.drop(1000)

    assert await stored_graces(redis_server, here.process.store) == [host.room_id]
    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    stood = await standing(here, host.room_id)
    await scheduler.advance(1)
    assert (stood, await standing(here, host.room_id)) == (True, False)


async def test_call_01_a_grace_due_exactly_now_ends_the_call(pods, scheduler):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1000)

    await scheduler.advance(HOST_GRACE_SECONDS - 0.001)
    stood = await standing(here, host.room_id)
    await scheduler.advance(0.001)

    assert (stood, await standing(here, host.room_id)) == (True, False)


async def test_call_01_a_redis_clock_that_steps_back_after_the_claim_still_ends_the_call(
    pods, scheduler, redis_clock, monkeypatch
):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1000)
    gate = RoomGate(here.process.store, monkeypatch, host.room_id, parks=1)
    ending = asyncio.create_task(scheduler.advance(HOST_GRACE_SECONDS))
    await gate.until_held(1)
    redis_clock.step_back(2)
    gate.open()
    await ending

    await scheduler.advance(1.999)
    stood = await standing(here, host.room_id)
    await scheduler.advance(0.001)

    assert (stood, await standing(here, host.room_id)) == (True, False)


@pytest.mark.usefixtures("quick_graces")
async def test_call_01_no_grace_ends_without_a_lease_and_the_next_process_ends_what_is_due(
    pods, redis_server, scheduler, bus, monkeypatch
):
    here, there = pods
    host = await here.link.join("host")
    await host.drop(1000)
    await here.die()
    there.leave_the_clock()
    lapse_served = after(there.owner, monkeypatch, "free")

    def kept_refused(holder, *, every):
        raise StoreError("redis does not answer")

    monkeypatch.setattr(there.process.lease.leases, "kept", kept_refused)
    monkeypatch.setattr(call_owner, "CALL_LEASE_START_RETRY_SECONDS", FAST_SECONDS)
    await scheduler.advance(HOST_GRACE_SECONDS)
    async with there.owner.serving():
        await happened(lapse_served)
    stood = await standing(there, host.room_id)

    fresh = Pod(redis_server, scheduler, bus)
    ended = after(fresh.handler.routing, monkeypatch, "end_due_grace")
    async with serving(fresh):
        await happened(ended)

    assert (stood, await standing(fresh, host.room_id)) == (True, False)


@pytest.mark.usefixtures("quick_graces")
async def test_call_01_a_serving_of_the_due_graces_that_ends_by_itself_makes_the_process_not_live(pods, monkeypatch):
    pod, _ = pods
    ended = asyncio.Event()

    async def serving_ends(*_arguments, **_options):
        ended.set()
        raise RuntimeError("the serving broke")

    monkeypatch.setattr(pod.process.store.graces, "serve_due", serving_ends)

    with captured("hopin") as logs:
        async with pod.owner.serving():
            await happened(ended)
            await asyncio.sleep(0)
            alive = pod.owner.alive

    assert not alive
    assert [line["event"] for line in logs.all() if line["level"] == "error"] == ["host_grace_service.stopped"]


@pytest.mark.usefixtures("quick_graces")
@pytest.mark.parametrize("apart", [False, True], ids=["on-one-process", "on-two-processes"])
async def test_call_513_a_guest_whose_socket_stalls_delays_no_other_calls_end(pods, scheduler, apart):
    here, there = pods
    stalled_host = await here.link.join("host")
    stalled_guest = await here.link.join("guest", stalled_host.room_id)
    other_host = await here.link.join("other-host")
    other_guest = await (there if apart else here).link.join("other-guest", other_host.room_id)
    await stalled_host.drop(1000)
    await scheduler.advance(1)
    await other_host.drop(1000)
    stall = asyncio.Event()
    stalled_guest.socket.send_gate = stall
    if not apart:
        there.leave_the_clock()

    async with serving(here), serving(there) if apart else contextlib.nullcontext():
        await scheduler.advance(HOST_GRACE_SECONDS)
        await reads_the_end(other_guest)
        stalled_still = ROOM_CLOSED not in types_heard(stalled_guest)
        stall.set()

    assert stalled_still


@pytest.mark.usefixtures("quick_graces")
async def test_call_513_a_stop_during_an_ends_commit_waits_for_the_end_before_it_frees_its_seats(
    pods, scheduler, monkeypatch
):
    here, there = pods
    host = await here.link.join("host")
    guest_here = await here.link.join("first", host.room_id)
    guest_there = await there.link.join("second", host.room_id)
    await host.drop(1000)
    monkeypatch.setattr(there.process.store.graces, "serve_due", lambda *_arguments, **_options: asyncio.Event().wait())
    serves, stopping, stop_waits = asyncio.Event(), asyncio.Event(), asyncio.Event()
    finish, free = here.handler.routing.finish_grace_ends, here.owner.free
    heard_when_freed = []

    async def noting_the_wait():
        stop_waits.set()
        await finish()

    async def noting_the_free(generation):
        heard_when_freed.append(ROOM_CLOSED in types_heard(guest_here))
        await free(generation)

    monkeypatch.setattr(here.handler.routing, "finish_grace_ends", noting_the_wait)
    monkeypatch.setattr(here.owner, "free", noting_the_free)
    gate = CommitGate(here.process.store, monkeypatch, editing(RoomEnded), answered=True)

    async def serve_until_told_to_stop():
        async with serving(here):
            serves.set()
            await stopping.wait()

    async with serving(there):
        running = asyncio.create_task(serve_until_told_to_stop())
        await happened(serves)
        await scheduler.advance(HOST_GRACE_SECONDS)
        await gate.until_held(1)
        stopping.set()
        await happened(stop_waits)
        gate.open()
        await running
        await reads_the_end(guest_there)

    assert heard_when_freed == [True]
