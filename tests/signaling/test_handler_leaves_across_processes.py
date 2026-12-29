"""Seats of one room that leave, resume and come back on two processes at once: every seat that stays is told every
leave, and nothing of a call stays stored once its people are gone."""

import asyncio

import pytest
import pytest_asyncio

from hopin.config.constants import COMMIT_ATTEMPTS, HOST_GRACE_SECONDS, SignalType
from hopin.signaling.call_store import (
    CommitRefusedError,
    DepartureTold,
    ParticipantRemoved,
    RoomEnded,
    VersionConflictError,
    seat_key,
)
from tests.signaling.support.browsers import clear_sent, commit_places
from tests.signaling.support.pods import pods_over, serving, types_heard, wake_bus
from tests.stores.support.real_redis import ON_FAKEREDIS_AND_REAL_REDIS
from tests.support.call_state import agent_ids, carrying, editing, fail_next_commit, redis_client
from tests.support.log_fields import captured_logs, fields_of
from tests.support.signaling_fakes import (
    AGENT_LEFT,
    CommitGate,
    PlacingFeature,
    RecordingFeature,
    RoomGate,
    SeatReadGate,
    StagingFeature,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, ON_FAKEREDIS_AND_REAL_REDIS]

bus = pytest.fixture(wake_bus, name="bus")
logs = pytest.fixture(captured_logs, name="logs")


class FailingFeature(RecordingFeature):
    """A call feature whose `seat_changed` raises."""

    def seat_changed(self, view, peer_id, change):
        raise RuntimeError("the hook broke")


@pytest.fixture
def placing():
    """The feature of the first process."""
    return PlacingFeature()


@pytest.fixture
def first_features(placing):
    return (placing,)


@pytest_asyncio.fixture
async def pods(redis_server, scheduler, bus, first_features):
    async for pair in pods_over(
        redis_server, scheduler, scheduler, bus, first=first_features, second=(PlacingFeature(),)
    ):
        yield pair


@pytest_asyncio.fixture
async def call(pods):
    """The host and a first guest on the first process, a second guest on the second."""
    here, there = pods
    host = await here.link.join("host")
    first = await here.link.join("first", host.room_id)
    second = await there.link.join("second", host.room_id)
    clear_sent(host, first, second)
    return host, first, second


async def seated_apart(pods):
    """The host on the first process and a guest on the second."""
    here, there = pods
    host = await here.link.join("host")
    guest = await there.link.join("guest", host.room_id)
    clear_sent(host, guest)
    return host, guest


def errors(logs):
    return [line["event"] for line in logs.all() if line["level"] == "error"]


async def heard(pod, browser):
    """Write the browser everything logged for its seat, as the wake of its process does."""
    await pod.handler.calls.seat_wakes.deliver(browser.peer_id)


def frames_of(browser, frame_type):
    return [frame for socket in browser.sockets for frame in socket.sent if frame["type"] == frame_type]


def leaves_told(browser):
    return sorted(frame["participant_id"] for frame in frames_of(browser, SignalType.PARTICIPANT_LEFT.value))


async def assert_nothing_stays(pod, *accounts):
    store = pod.process.store
    assert [await store.held_by(account) for account in accounts] == [()] * len(accounts)
    assert await store.graces_of_generation(pod.generation) == ()
    assert await store.departures_of_generation(pod.generation) == ()


def releasing(commit):
    return bool(commit.places and commit.places.released)


def taking(commit):
    return bool(commit.places and commit.places.taken)


@pytest.mark.parametrize(
    ("edit", "answered"),
    [(DepartureTold, False), (ParticipantRemoved, True)],
    ids=["before-the-announcement-commits", "before-the-features-read-the-room"],
)
async def test_call_512_two_guests_leaving_at_once_are_each_told_once(pods, call, logs, monkeypatch, edit, answered):
    here, _ = pods
    host, first, second = call
    gate = CommitGate(here.process.store, monkeypatch, editing(edit), answered=answered)
    leaving = asyncio.create_task(first.drop(1000))
    await gate.until_held(1)

    await second.drop(1000)
    gate.open()
    await leaving

    await heard(here, host)
    assert (leaves_told(host), errors(logs)) == (sorted([first.peer_id, second.peer_id]), [])


async def test_call_01_a_host_leaving_with_a_guest_leaves_no_room_stored_after_the_grace(
    pods, scheduler, logs, monkeypatch
):
    here, _ = pods
    host, guest = await seated_apart(pods)
    gate = CommitGate(here.process.store, monkeypatch, editing(ParticipantRemoved), answered=True)
    leaving = asyncio.create_task(host.drop(1000))
    await gate.until_held(1)

    await guest.drop(1000)
    gate.open()
    await leaving
    await scheduler.advance(HOST_GRACE_SECONDS)

    assert await here.process.store.find_room(host.room_id) is None
    await assert_nothing_stays(here, "host", "guest")
    assert errors(logs) == []


async def the_leave_while_the_resume_reads_the_room(pods, host, guest, monkeypatch):
    _, there = pods
    gate = SeatReadGate(there.process.store, monkeypatch, host.peer_id, parks=1, answered=False)
    resuming = asyncio.create_task(guest.resume())
    await gate.until_held(1)
    await host.drop(1000)
    gate.open()
    await resuming


async def the_leave_before_the_resume(_pods, host, guest, _monkeypatch):
    await host.drop(1000)
    await guest.resume()


async def the_resume_before_the_features_read_the_room(pods, host, guest, monkeypatch):
    here, _ = pods
    gate = CommitGate(here.process.store, monkeypatch, editing(ParticipantRemoved), answered=True)
    leaving = asyncio.create_task(host.drop(1000))
    await gate.until_held(1)
    await guest.resume()
    gate.open()
    await leaving


@pytest.mark.parametrize(
    "arrange",
    [
        the_leave_while_the_resume_reads_the_room,
        the_leave_before_the_resume,
        the_resume_before_the_features_read_the_room,
    ],
)
async def test_call_10_a_seat_resumed_while_the_host_leaves_stands_and_hears_the_host_away_once(
    pods, scheduler, logs, monkeypatch, arrange
):
    here, there = pods
    host, guest = await seated_apart(pods)
    await guest.drop(1006)

    await arrange(pods, host, guest, monkeypatch)

    await heard(there, guest)
    assert there.seats.find(guest.peer_id).websocket is guest.socket
    assert (guest.socket.closed_with, len(frames_of(guest, SignalType.HOST_AWAY.value))) == (None, 1)
    await guest.drop(1000)
    await scheduler.advance(HOST_GRACE_SECONDS)
    assert await here.process.store.find_room(host.room_id) is None
    await assert_nothing_stays(here, "host", "guest")
    # The one line is the guest's own drop with 1006; a feature hook that failed would add to it.
    assert errors(logs) == ["websocket.failed"]


async def test_call_512_an_agents_place_is_freed_and_its_leave_told_once_while_another_guest_leaves(
    pods, call, placing, logs, monkeypatch
):
    here, _ = pods
    host, first, second = call
    await commit_places(here.link, host.room_id, take=[("agent", None)])
    placing.agents[first.peer_id] = ["agent"]
    gate = CommitGate(here.process.store, monkeypatch, releasing)
    leaving = asyncio.create_task(first.drop(1000))
    await gate.until_held(1)

    await second.drop(1000)
    gate.open()
    await leaving

    await heard(here, host)
    assert agent_ids(await here.process.store.get_room(host.room_id)) == frozenset()
    assert [frame["agent"] for frame in frames_of(host, AGENT_LEFT)] == ["agent"]
    assert leaves_told(host) == sorted([first.peer_id, second.peer_id])
    assert (placing.taken_out, errors(logs)) == ([first.peer_id], [])


async def test_call_512_a_departure_a_lapse_told_meanwhile_is_told_once(pods, call, logs, monkeypatch):
    here, there = pods
    host, first, _ = call
    gate = CommitGate(here.process.store, monkeypatch, editing(DepartureTold))
    leaving = asyncio.create_task(first.drop(1000))
    await gate.until_held(1)
    room = await there.process.store.get_room(host.room_id)

    await there.handler.routing.announce(room.departure_naming(first.peer_id))
    gate.open()
    await leaving

    await heard(here, host)
    assert (leaves_told(host), errors(logs)) == ([first.peer_id], [])


@pytest.mark.parametrize("answered", [False, True], ids=["before-the-announcement", "before-the-features-hear-it"])
async def test_call_512_a_call_that_ends_while_a_leave_is_told_is_no_error(pods, call, logs, monkeypatch, answered):
    here, there = pods
    host, first, _ = call
    gate = CommitGate(here.process.store, monkeypatch, editing(DepartureTold), answered=answered)
    leaving = asyncio.create_task(first.drop(1000))
    await gate.until_held(1)

    await there.handler.routing.end_room_unnamed(host.room_id)
    gate.open()
    await leaving

    await heard(here, host)
    assert (types_heard(host), errors(logs)) == ([SignalType.ROOM_CLOSED.value], [])


class TestAHookThatFollowsInARoomThatEndedMeanwhile:
    @pytest.fixture
    def first_features(self):
        return (StagingFeature(),)

    async def test_call_512_it_is_skipped_with_no_error(self, pods, logs, monkeypatch):
        here, there = pods
        host, guest = await seated_apart(pods)
        gate = CommitGate(here.process.store, monkeypatch, carrying("staged"), answered=True)
        chaining = asyncio.create_task(host.say({"type": "chain", "line": "kept"}))
        await gate.until_held(1)

        await there.handler.routing.end_room_unnamed(host.room_id)
        gate.open()
        await chaining

        await heard(there, guest)
        assert (frames_of(host, "chained"), frames_of(guest, "chained")) == ([], [])
        assert (host.socket.closed_with, errors(logs)) == (None, [])


async def test_call_512_a_departure_no_try_could_tell_is_told_when_its_process_is_lost(pods, call, logs, monkeypatch):
    here, there = pods
    host, first, second = call
    for _ in range(COMMIT_ATTEMPTS):
        fail_next_commit(here.process.store, monkeypatch, when=editing(DepartureTold), error=VersionConflictError())

    await first.drop(1000)

    assert errors(logs) == ["call_end.failed"]
    room = await there.process.store.get_room(host.room_id)
    assert room.departure_naming(first.peer_id) is not None
    generation = here.generation
    await here.die()
    await there.owner.free(generation)
    await heard(there, second)
    assert leaves_told(second) == sorted([host.peer_id, first.peer_id])


class TestAFeatureWhoseSeatChangeRaises:
    @pytest.fixture
    def first_features(self, placing):
        return (FailingFeature(name="failing"), placing)

    def failures(self, logs):
        return fields_of(logs.events("feature_hook.failed"), "timestamp")

    async def test_call_01_at_the_hosts_leave_the_leave_is_told_and_the_grace_is_timed(
        self, pods, scheduler, placing, logs
    ):
        here, there = pods
        host, guest = await seated_apart(pods)

        await host.drop(1000)

        await heard(there, guest)
        assert [(line["level"], line["error_type"]) for line in self.failures(logs)] == [("error", "RuntimeError")]
        assert placing.taken_out == [host.peer_id]
        assert types_heard(guest) == [SignalType.HOST_AWAY.value, SignalType.PARTICIPANT_LEFT.value]
        await scheduler.advance(HOST_GRACE_SECONDS)
        assert await here.process.store.find_room(host.room_id) is None

    async def test_call_10_at_a_park_and_a_resume_the_seat_goes_on(self, pods, placing, logs):
        here, _ = pods
        host = await here.link.join("host")
        await host.drop(1006)

        await host.resume()

        assert here.seats.find(host.peer_id).websocket is host.socket
        assert host.socket.closed_with is None
        assert [line["error_type"] for line in self.failures(logs)] == ["RuntimeError", "RuntimeError"]
        assert [(seat, parked) for seat, _, parked in placing.changed] == [(host.peer_id, True), (host.peer_id, False)]


async def test_a_transition_that_takes_a_place_and_meets_a_conflict_fails_loud(pods, call, monkeypatch):
    here, _ = pods
    host, _, _ = call
    fail_next_commit(here.process.store, monkeypatch, when=taking, error=VersionConflictError())

    with pytest.raises(VersionConflictError):
        await commit_places(here.link, host.room_id, take=[("agent", None)])

    assert agent_ids(await here.process.store.get_room(host.room_id)) == frozenset()


async def test_a_listed_seat_that_stays_without_a_record_fails_loud(redis_server, pods, call):
    here, _ = pods
    host, first, _ = call
    await redis_client(redis_server).delete(seat_key(first.peer_id))

    with pytest.raises(CommitRefusedError):
        await here.handler.calls.load(host.room_id)


async def the_return_before_the_end_takes_the_rooms_turn(pods, room_id, monkeypatch):
    here, there = pods
    return RoomGate(here.process.store, monkeypatch, room_id, parks=1), there.link.join("host", room_id)


async def the_return_before_the_end_commits(pods, room_id, monkeypatch):
    here, there = pods
    return CommitGate(here.process.store, monkeypatch, editing(RoomEnded)), there.link.join("host", room_id)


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
    assert await here.process.store.find_room(host.room_id) is not None
    assert frames_of(guest, SignalType.ROOM_CLOSED.value) == []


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


async def test_call_01_a_host_back_and_gone_again_has_the_whole_minute_from_the_second_leave(pods, scheduler):
    here, _ = pods
    host, _ = await seated_apart(pods)
    await host.drop(1000)
    await scheduler.advance(20)
    await back_and_gone_through_the_other_process(pods, host.room_id)

    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    standing = await here.process.store.find_room(host.room_id) is not None
    await scheduler.advance(1)

    assert (standing, await here.process.store.find_room(host.room_id)) == (True, None)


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

    standing = await here.process.store.find_room(host.room_id) is not None
    await scheduler.advance(HOST_GRACE_SECONDS)
    assert (standing, await here.process.store.find_room(host.room_id)) == (True, None)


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


@pytest.mark.parametrize("guests", [("guest",), ()], ids=["a-guest-on-the-other-process", "nobody-left"])
@pytest.mark.parametrize("leaving", [stops_cleanly_after_the_host_left, is_lost_after_the_host_left])
async def test_call_01_the_grace_outlives_the_process_that_saw_the_host_leave(pods, scheduler, leaving, guests):
    here, there = pods
    host = await here.link.join("host")
    seated = [await there.link.join(name, host.room_id) for name in guests]
    await leaving(pods, host)

    await scheduler.advance(HOST_GRACE_SECONDS - 1)
    standing = await there.process.store.find_room(host.room_id) is not None
    await scheduler.advance(1)

    assert (standing, await there.process.store.find_room(host.room_id)) == (True, None)
    for guest in seated:
        await heard(there, guest)
        assert len(frames_of(guest, SignalType.ROOM_CLOSED.value)) == 1
