"""What a process does for the calls of a generation that lost its lease: it frees them, once, by one path."""

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from logline.testing import captured
from redis.exceptions import RedisError
from tandem import Hold, Lapse, StoreError
from tandem.deadlines import Due

from hopin.config.constants import (
    COMMIT_ATTEMPTS,
    HOST_GRACE_CLAIM_SECONDS,
    HOST_GRACE_SECONDS,
    SERVER_ERROR_CLOSE_CODE,
    SignalType,
)
from hopin.signaling import call_owner, call_store, seat_wakes
from hopin.signaling.call_owner import CallOwner
from hopin.signaling.call_store import (
    Commit,
    CommitRefusedError,
    HostGraceCleared,
    HostGraceStarted,
    ParticipantRemoved,
    ProcessLease,
    RoomEnded,
    VersionConflictError,
)
from tests.signaling.support.browsers import clear_sent, connect, note_for, notes_heard, places_told
from tests.signaling.support.pods import (
    WAIT_SECONDS,
    happened,
    keys_of_generation,
    pod_pair,
    pods_over,
    serving,
    types_heard,
    wake_bus,
)
from tests.stores.support.call_redis import CALL_KEY_PATTERN
from tests.stores.support.real_redis import ON_FAKEREDIS_AND_REAL_REDIS
from tests.support.call_state import (
    agent_ids,
    editing,
    fail_next_commit,
    open_seat,
    redis_client,
    seat_of,
    strip_agent_accounts,
    take_agent_place,
)
from tests.support.manual_scheduler import ManualScheduler
from tests.support.signaling_fakes import PLACES_TOLD, RecordingFeature

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, ON_FAKEREDIS_AND_REAL_REDIS]


class HeldAnnouncement:
    """The routing of a process whose announcement of a leave waits, once the leave has committed, for a verdict."""

    def __init__(self, routing):
        self._routing = routing
        self.reached = asyncio.Event()
        self.verdict = asyncio.get_running_loop().create_future()

    def __getattr__(self, name):
        return getattr(self._routing, name)

    async def announce(self, departure):
        self.reached.set()
        await self.verdict


bus = pytest.fixture(wake_bus, name="bus")
pods = pytest_asyncio.fixture(pod_pair, name="pods")


@pytest.fixture
def survivors_feature():
    return RecordingFeature()


@pytest_asyncio.fixture
async def pods_with_a_listening_survivor(redis_server, scheduler, bus, survivors_feature):
    """Two processes whose second one carries a feature that records what the call core tells it."""
    async for pair in pods_over(redis_server, scheduler, scheduler, bus, second=(survivors_feature,)):
        yield pair


@pytest_asyncio.fixture
async def pods_on_their_own_clocks(redis_server, bus):
    """Two processes whose monotonic clocks read different times, as two machines' do."""
    async for pair in pods_over(redis_server, ManualScheduler(), ManualScheduler(), bus):
        yield pair


FAST_SECONDS = 0.01


@pytest.fixture
def quick_loops(monkeypatch):
    """The owner's lease renewal, lapse sweep and lease retry run within a few milliseconds, and a claimed lapse that is
    not handled comes back as quickly, so a test waits on what they do and not on their spans."""
    for span in ("CALL_LEASE_RENEWAL_SECONDS", "CALL_LAPSE_SWEEP_SECONDS", "CALL_LEASE_START_RETRY_SECONDS"):
        monkeypatch.setattr(call_owner, span, FAST_SECONDS)
    monkeypatch.setattr(seat_wakes, "CALL_LEASE_START_RETRY_SECONDS", FAST_SECONDS)
    monkeypatch.setattr(call_store, "CALL_LAPSE_CLAIM_SECONDS", FAST_SECONDS)


def after(owner, monkeypatch, name):
    """The event that is set whenever the owner's `name` has run, which it does for its loops and for a stop."""
    ran = asyncio.Event()
    original = getattr(owner, name)

    async def noting(*arguments):
        await original(*arguments)
        ran.set()

    monkeypatch.setattr(owner, name, noting)
    return ran


def lapse_of(holder, generation):
    """The lapse of a holder's generation, as the lease's queue hands it to whoever serves it."""
    return Lapse(holder, generation, Due(f"{generation}:{holder}", "claim"))


def waiting_to_move_past(lease, monkeypatch):
    """The event that is set once something waits for the lease to hold a generation other than the one it names."""
    waiting = asyncio.Event()
    moved_past = lease.moved_past

    async def noting(generation):
        waiting.set()
        await moved_past(generation)

    monkeypatch.setattr(lease, "moved_past", noting)
    return waiting


async def served_until_it_waits(owner, lapse, waiting):
    """The task that serves the lapse, once it waits for the lease to move on or has ended without waiting."""
    serving = asyncio.create_task(owner.serve_lapse(lapse))
    entered = asyncio.create_task(waiting.wait())
    await asyncio.wait({serving, entered}, timeout=WAIT_SECONDS, return_when=asyncio.FIRST_COMPLETED)
    entered.cancel()
    return serving


class TestTheLapseOfAGeneration:
    async def test_the_seats_of_a_lost_process_leave_and_the_room_hears_it_by_the_lapse(self, redis_server, pods):
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        clear_sent(host, guest)
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert types_heard(guest) == [SignalType.HOST_AWAY.value, SignalType.PARTICIPANT_LEFT.value]
        assert await surviving.process.store.held_by("host") == ()
        assert await keys_of_generation(redis_server, generation) == []

    async def test_a_room_whose_last_seat_left_by_the_lapse_is_deleted(self, pods):
        """CALL-14."""
        lost, surviving = pods
        host = await lost.link.join("host")
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert await surviving.process.store.find_room(host.room_id) is None

    async def test_every_seat_of_an_account_on_a_lost_process_is_freed_roomless_and_parked_included(self, pods):
        """CALL-42."""
        lost, surviving = pods
        roomless = await open_seat(lost.process.store, "account")
        joined = await lost.link.join("account")
        await joined.drop(1000)
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert (
            await surviving.process.store.find_record(roomless),
            await surviving.process.store.held_by("account"),
        ) == (
            None,
            (),
        )

    async def test_an_agent_place_taken_through_a_lost_process_is_free_after_the_lapse(self, pods):
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        await take_agent_place(lost.process.store, host.room_id, "agent")
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert agent_ids(await surviving.process.store.get_room(host.room_id)) == frozenset()
        assert guest.room_id == host.room_id

    async def test_a_place_stored_before_agent_accounts_existed_is_free_after_the_lapse(self, redis_server, pods):
        lost, surviving = pods
        host = await lost.link.join("host")
        await surviving.link.join("guest", host.room_id)
        await take_agent_place(lost.process.store, host.room_id, "agent", "agent-account")
        await strip_agent_accounts(redis_server, host.room_id)
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert agent_ids(await surviving.process.store.get_room(host.room_id)) == frozenset()

    async def test_the_features_of_the_surviving_process_hear_the_place_the_lapse_frees(
        self, pods_with_a_listening_survivor, survivors_feature
    ):
        """The lapse release is one of the paths that free a place: it runs every feature's hook on the view after."""
        lost, surviving = pods_with_a_listening_survivor
        host = await surviving.link.join("host")
        await take_agent_place(lost.process.store, host.room_id, "agent", "agent-account")
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)
        await host.socket.wait_until(lambda: types_heard(host).count(PLACES_TOLD) == 1)

        assert (survivors_feature.placed, places_told(host)) == ([(host.room_id, {})], [[]])

    async def test_a_room_in_grace_timed_by_the_lost_process_ends_at_its_lapse(self, pods):
        """CALL-01."""
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        leaving = (ParticipantRemoved(host.room_id, host.peer_id), HostGraceStarted(host.room_id, host.peer_id, 1.0))
        await lost.process.store.commit(Commit(edits=leaving))
        clear_sent(guest)
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert await surviving.process.store.find_room(host.room_id) is None
        assert SignalType.ROOM_CLOSED.value in types_heard(guest)

    async def test_a_parked_host_lost_with_its_process_keeps_the_room_the_whole_grace_the_survivor_times(
        self, pods_on_their_own_clocks
    ):
        """CALL-01."""
        lost, surviving = pods_on_their_own_clocks
        lost.scheduler.skip(1000)
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        await host.drop(1006)
        generation = lost.generation
        await lost.die()
        await surviving.owner.free(generation)

        await surviving.scheduler.advance(HOST_GRACE_SECONDS - 1)
        standing = await surviving.process.store.find_room(host.room_id) is not None
        await surviving.scheduler.advance(1)

        assert standing
        assert await surviving.process.store.find_room(host.room_id) is None
        assert SignalType.ROOM_CLOSED.value in types_heard(guest)

    async def test_a_host_back_on_another_process_keeps_the_room_when_the_old_grace_runs_out(self, pods):
        """CALL-01."""
        first, second = pods
        host = await first.link.join("host")
        await first.process.store.commit(Commit(edits=(HostGraceStarted(host.room_id, seat_of("gone"), 1.0),)))
        await second.process.store.commit(Commit(edits=(HostGraceCleared(host.room_id),)))

        await first.handler.routing.end_graced_room(host.room_id, first.generation)

        assert await first.process.store.find_room(host.room_id) is not None


class TestTheEndOfAGrace:
    @pytest.mark.parametrize(
        ("refusal", "times"),
        [
            pytest.param(RedisError(), 1, id="redis_fails"),
            pytest.param(VersionConflictError(), COMMIT_ATTEMPTS, id="conflicts_use_up_the_tries"),
        ],
    )
    async def test_call_01_an_end_whose_commit_failed_is_claimed_again_and_happens_once(
        self, pods, scheduler, monkeypatch, refusal, times
    ):
        first, second = pods
        host = await first.link.join("host")
        guest = await second.link.join("guest", host.room_id)
        await host.drop(1000)
        fail_next_commit(first.process.store, monkeypatch, when=editing(RoomEnded), error=refusal, times=times)

        await scheduler.advance(HOST_GRACE_SECONDS)
        standing = await first.process.store.find_room(host.room_id) is not None
        await scheduler.advance(HOST_GRACE_CLAIM_SECONDS)

        assert (standing, await first.process.store.find_room(host.room_id)) == (True, None)
        await second.handler.calls.seat_wakes.deliver(guest.peer_id)
        assert types_heard(guest).count(SignalType.ROOM_CLOSED.value) == 1

    async def test_call_06_a_guest_joining_on_another_process_hears_the_seconds_left_of_one_clock(
        self, pods_on_their_own_clocks
    ):
        first, second = pods_on_their_own_clocks
        first.scheduler.skip(1000)
        host = await first.link.join("host")
        await host.drop(1000)
        await second.scheduler.advance(20)

        guest = await second.link.join("guest", host.room_id)

        assert [frame["seconds_left"] for frame in guest.frames(SignalType.HOST_AWAY)] == [40]


class TestADepartureThePassedProcessNeverTold:
    async def test_the_room_hears_the_departure_once_at_the_lapse_and_the_seat_counts_nowhere(self, pods):
        """CALL-42."""
        lost, surviving = pods
        host = await surviving.link.join("host")
        guest = await lost.link.join("guest", host.room_id)
        clear_sent(host)
        await lost.process.store.commit(Commit(edits=(ParticipantRemoved(host.room_id, guest.peer_id),)))
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)
        await surviving.owner.free(generation)

        assert types_heard(host).count(SignalType.PARTICIPANT_LEFT.value) == 1

    async def test_a_departure_of_the_surviving_generation_in_the_same_room_is_not_told_by_the_lapse(self, pods):
        lost, surviving = pods
        host = await surviving.link.join("host")
        gone_with_the_lost = await lost.link.join("lost-guest", host.room_id)
        gone_with_the_survivor = await surviving.link.join("surviving-guest", host.room_id)
        clear_sent(host)
        for process, guest in ((lost, gone_with_the_lost), (surviving, gone_with_the_survivor)):
            await process.process.store.commit(Commit(edits=(ParticipantRemoved(host.room_id, guest.peer_id),)))
        generation = lost.generation
        await lost.die()

        await surviving.owner.free(generation)

        assert [frame["participant_id"] for frame in host.frames(SignalType.PARTICIPANT_LEFT)] == [
            gone_with_the_lost.peer_id
        ]


class TestTheSweepOfUnheldSeats:
    async def test_a_seat_no_socket_holds_is_freed_after_two_rounds_and_a_held_one_stays(self, pods):
        """CALL-42."""
        pod, _ = pods
        unheld = await open_seat(pod.process.store, "lost-reply")
        held = await pod.link.join("held")

        await pod.owner.sweep()
        after_one = await pod.process.store.find_record(unheld)
        await pod.owner.sweep()

        assert after_one is not None
        assert await pod.process.store.find_record(unheld) is None
        assert held.sockets[0].closed_with is None


class TestAStalledProcess:
    async def test_the_sockets_of_a_generation_it_no_longer_holds_close_with_a_server_error(self, pods):
        pod, _ = pods
        browser = await pod.link.join("host")
        pod.process.lease.held_as(Hold(generation="a-newer-generation"))

        await pod.owner.close_sockets_of_old_generations()

        assert browser.sockets[0].closed_with == SERVER_ERROR_CLOSE_CODE

    async def test_its_own_lapse_leaves_the_sockets_open_until_the_renewal_then_frees_the_seats_and_closes_them(
        self, pods, monkeypatch
    ):
        pod, _ = pods
        host = await pod.link.join("host")
        lease = pod.process.lease
        lapse = lapse_of(lease.holder, pod.generation)
        waiting = waiting_to_move_past(lease, monkeypatch)
        await pod.die()

        serving = await served_until_it_waits(pod.owner, lapse, waiting)
        open_before_the_renewal = host.sockets[0].closed_with
        renewal = await lease.leases.renew(lease.holder)
        lease.held_as(Hold(generation=renewal.generation))
        async with asyncio.timeout(WAIT_SECONDS):
            await serving
        newcomer = await pod.link.join("newcomer")

        assert (open_before_the_renewal, host.sockets[0].closed_with) == (None, SERVER_ERROR_CLOSE_CODE)
        assert await pod.process.store.find_record(host.peer_id) is None
        assert types_heard(newcomer) == [SignalType.ROOM_CREATED.value]

    async def test_its_own_lapse_served_before_it_holds_its_first_generation_waits_for_that(self, pods, monkeypatch):
        pod, _ = pods
        holder = pod.process.lease.holder
        lease = ProcessLease(pod.process.lease.leases, holder)
        waiting = waiting_to_move_past(lease, monkeypatch)
        owner = CallOwner(pod.handler, lease)

        serving = await served_until_it_waits(owner, lapse_of(holder, "a-generation-never-answered"), waiting)
        ended_before_the_first_generation = serving.done()
        lease.held_as(Hold(generation=pod.generation))
        async with asyncio.timeout(WAIT_SECONDS):
            await serving

        assert not ended_before_the_first_generation

    async def test_its_own_lapse_of_a_generation_it_moved_on_from_is_freed_at_once(self, pods):
        pod, _ = pods
        host = await pod.link.join("host")
        lapse = lapse_of(pod.process.lease.holder, pod.generation)
        await pod.die()
        renewal = await pod.process.lease.leases.renew(lapse.holder)
        pod.process.lease.held_as(Hold(generation=renewal.generation))

        async with asyncio.timeout(WAIT_SECONDS):
            await pod.owner.serve_lapse(lapse)

        assert await pod.process.store.find_record(host.peer_id) is None

    async def test_a_newcomer_who_joins_while_its_lease_is_ended_is_closed_with_a_server_error_and_logged(self, pods):
        pod, _ = pods
        await pod.die()

        with captured("hopin") as logs:
            newcomer = await connect(pod.link, "newcomer")

        assert newcomer.sockets[0].closed_with == SERVER_ERROR_CLOSE_CODE
        assert [line["event"] for line in logs.all() if line["level"] == "error"] == ["call_commit.failed"]


class TestALapseItsCommitRefused:
    async def test_it_closes_every_socket_of_the_lapsed_generation_though_each_leave_is_refused(self, pods):
        pod, _ = pods
        host = await pod.link.join("host")
        guest = await pod.link.join("guest", host.room_id)
        generation = pod.generation
        await pod.die()

        with pytest.raises(CommitRefusedError):
            await pod.owner.free(generation)

        assert [browser.sockets[0].closed_with for browser in (host, guest)] == [SERVER_ERROR_CLOSE_CODE] * 2


class TestALapseThatEndsAfterItsLeaveCommitted:
    @pytest.mark.parametrize(
        ("ending", "ended_with"),
        [
            pytest.param(
                lambda announcement, freeing: announcement.verdict.set_exception(StoreError("down")),
                StoreError,
                id="the announcement raises",
            ),
            pytest.param(
                lambda announcement, freeing: freeing.cancel(), asyncio.CancelledError, id="the lapse is cancelled"
            ),
        ],
    )
    async def test_it_closes_the_socket_of_a_seat_whose_leave_committed_before_the_lapse_ended(
        self, pods, ending, ended_with
    ):
        """A committed leave detaches the socket from the seats, so nothing but the lapse itself can still close it."""
        pod, other = pods
        host = await other.link.join("host")
        guest = await pod.link.join("guest", host.room_id)
        announcement = HeldAnnouncement(pod.handler.routing)
        owner = CallOwner(SimpleNamespace(calls=pod.handler.calls, routing=announcement), pod.process.lease)
        freeing = asyncio.create_task(owner.free(pod.generation))
        await happened(announcement.reached)

        ending(announcement, freeing)
        with pytest.raises(ended_with):
            await freeing

        assert guest.sockets[0].closed_with == SERVER_ERROR_CLOSE_CODE


class TestASeatItsLapseFreed:
    @pytest_asyncio.fixture
    async def lapsed(self, redis_server, pods):
        """A guest on a process whose lease lapsed, its seat freed by the other process, and the call's keys then."""
        lost, surviving = pods
        host = await surviving.link.join("host")
        guest = await lost.link.join("guest", host.room_id)
        generation = lost.generation
        await lost.die()
        await surviving.owner.free(generation)
        return host, guest, set(await redis_client(redis_server).keys(CALL_KEY_PATTERN))

    async def test_a_frame_from_it_is_refused_writes_no_key_and_closes_its_socket_with_a_server_error(
        self, redis_server, lapsed
    ):
        host, guest, keys_before = lapsed

        await guest.say({"type": SignalType.OFFER.value, "target": host.peer_id, "sdp": "late"})

        assert guest.socket.closed_with == SERVER_ERROR_CLOSE_CODE
        assert set(await redis_client(redis_server).keys(CALL_KEY_PATTERN)) == keys_before


class TestAGracefulStop:
    async def test_the_seats_of_the_stopping_process_leave_by_the_lapse_path_and_the_room_hears_once(self, pods):
        stopping, other = pods
        host = await other.link.join("host")
        guest = await stopping.link.join("guest", host.room_id)

        await stopping.owner.free(stopping.generation)

        told = await other.process.store.read_log(host.peer_id, 0)
        assert [entry.frame["type"] for entry in told.frames].count(SignalType.PARTICIPANT_LEFT.value) == 1
        assert await other.process.store.find_record(guest.peer_id) is None


@pytest.mark.usefixtures("quick_loops")
class TestAServingProcess:
    async def test_it_frees_the_seats_of_a_lost_process_by_the_lapse_it_serves(self, pods, monkeypatch):
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        clear_sent(guest)
        freed = after(surviving.owner, monkeypatch, "free")

        async with surviving.owner.serving():
            await lost.die()
            await happened(freed)

        assert (
            SignalType.PARTICIPANT_LEFT.value in types_heard(guest),
            await surviving.process.store.held_by("host"),
        ) == (
            True,
            (),
        )

    async def test_it_closes_the_sockets_of_its_old_generation_when_its_lease_lapsed_while_it_lived(
        self, pods, monkeypatch
    ):
        pod, _ = pods
        browser = await pod.link.join("host")
        closed = after(pod.owner, monkeypatch, "close_sockets_of_old_generations")

        async with pod.owner.serving():
            await pod.die()
            await happened(closed)

        assert browser.sockets[0].closed_with == SERVER_ERROR_CLOSE_CODE

    async def test_its_waiting_own_lapse_is_served_once_its_watch_sees_the_renewal(self, pods, monkeypatch):
        pod, _ = pods
        host = await pod.link.join("host")
        lease = pod.process.lease
        waiting = waiting_to_move_past(lease, monkeypatch)

        async with pod.owner.serving():
            serving = await served_until_it_waits(pod.owner, lapse_of(lease.holder, pod.generation), waiting)
            ended_before_the_renewal = serving.done()
            await pod.die()
            async with asyncio.timeout(WAIT_SECONDS):
                await serving

        assert not ended_before_the_renewal
        assert await pod.process.store.find_record(host.peer_id) is None

    async def test_it_goes_on_after_a_step_that_failed_and_logs_the_failure(self, pods, monkeypatch):
        pod, _ = pods
        monkeypatch.setattr(call_owner, "SESSION_RECHECK_SECONDS", FAST_SECONDS)
        sweeps = []
        second_sweep = asyncio.Event()

        async def sweep_failing_once():
            sweeps.append(None)
            if len(sweeps) == 1:
                raise RuntimeError("the sweep failed")
            second_sweep.set()

        monkeypatch.setattr(pod.owner, "sweep", sweep_failing_once)

        with captured("hopin") as logs:
            async with pod.owner.serving():
                await happened(second_sweep)

        assert [line["event"] for line in logs.all() if line["level"] == "error"] == ["call_owner.step_failed"]

    async def test_it_starts_while_redis_does_not_answer_and_serves_the_lapses_once_it_holds_its_lease(
        self, pods, monkeypatch
    ):
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        clear_sent(guest)
        freed = after(surviving.owner, monkeypatch, "free")
        leases = surviving.process.lease.leases
        keep = leases.kept
        tries = []

        def kept_after_a_refusal(holder, *, every):
            tries.append(holder)
            if len(tries) == 1:
                raise StoreError("redis does not answer")
            return keep(holder, every=every)

        monkeypatch.setattr(leases, "kept", kept_after_a_refusal)

        async with surviving.owner.serving():
            await lost.die()
            await happened(freed)

        assert SignalType.PARTICIPANT_LEFT.value in types_heard(guest)

    async def test_it_serves_the_lapses_of_a_lost_process_while_its_own_lease_is_refused(self, pods, monkeypatch):
        lost, surviving = pods
        host = await lost.link.join("host")
        guest = await surviving.link.join("guest", host.room_id)
        clear_sent(guest)
        freed = after(surviving.owner, monkeypatch, "free")

        def kept_refused(holder, *, every):
            raise StoreError("redis does not answer")

        monkeypatch.setattr(surviving.process.lease.leases, "kept", kept_refused)

        async with surviving.owner.serving():
            await lost.die()
            await happened(freed)

        assert (
            SignalType.PARTICIPANT_LEFT.value in types_heard(guest),
            await surviving.process.store.held_by("host"),
        ) == (True, ())

    async def test_a_failure_other_than_a_redis_that_does_not_answer_ends_its_start(self, pods, monkeypatch):
        pod, _ = pods

        def kept_failing(holder, *, every):
            raise RuntimeError("the lease is not usable")

        monkeypatch.setattr(pod.process.lease.leases, "kept", kept_failing)

        tasks_before = asyncio.all_tasks()
        serving = pod.owner.serving()

        with pytest.raises(RuntimeError, match="not usable"):
            async with serving:
                pytest.fail("the start went on")

        assert [task for task in asyncio.all_tasks() - tasks_before if not task.done()] == []


@pytest.mark.usefixtures("quick_loops")
class TestAStopAfterTheLapseServiceDied:
    async def test_a_stop_after_its_lapse_service_died_frees_its_own_generation_and_leaves_no_task(
        self, pods, monkeypatch
    ):
        stopping, other = pods
        host = await other.link.join("host")
        guest = await stopping.link.join("guest", host.room_id)

        lapse_service = asyncio.get_running_loop().create_future()

        async def failing(_handle, *, every):
            lapse_service.set_result(asyncio.current_task())
            raise RuntimeError("the lapse service failed")

        monkeypatch.setattr(stopping.process.lease.leases, "serve_lapses", failing)
        tasks_before = asyncio.all_tasks()

        async with stopping.owner.serving():
            async with asyncio.timeout(WAIT_SECONDS):
                await asyncio.wait({await lapse_service})
            assert not stopping.owner.alive

        told = await other.process.store.read_log(host.peer_id, 0)
        assert (
            [entry.frame["type"] for entry in told.frames].count(SignalType.PARTICIPANT_LEFT.value),
            await other.process.store.find_record(guest.peer_id),
            [task for task in asyncio.all_tasks() - tasks_before if not task.done()],
        ) == (1, None, [])


@pytest.mark.usefixtures("quick_loops")
class TestAStopCancelledWhileTheLapseServiceEnds:
    async def test_a_lifespan_cancelled_twice_during_the_lapse_service_end_still_frees_its_generation(
        self, pods, monkeypatch
    ):
        stopping, other = pods
        host = await other.link.join("host")
        guest = await stopping.link.join("guest", host.room_id)

        serving_lapses = asyncio.Event()
        ending = asyncio.Event()
        release = asyncio.Event()

        async def blocking(_handle, *, every):
            serving_lapses.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                ending.set()
                await release.wait()

        monkeypatch.setattr(stopping.process.lease.leases, "serve_lapses", blocking)
        tasks_before = asyncio.all_tasks()

        async def lifespan():
            async with stopping.owner.serving():
                await asyncio.Event().wait()

        lifespan_task = asyncio.create_task(lifespan())
        await happened(serving_lapses)
        lifespan_task.cancel()
        await happened(ending)
        lifespan_task.cancel()
        release.set()
        async with asyncio.timeout(WAIT_SECONDS):
            await asyncio.wait({lifespan_task})

        assert (
            await stopping.process.store.find_record(guest.peer_id),
            [task for task in asyncio.all_tasks() - tasks_before if not task.done()],
        ) == (None, [])


@pytest.mark.usefixtures("quick_loops")
class TestTheFollowingOfTheWakeChannel:
    async def test_a_following_not_confirmed_at_entry_is_entered_again_and_then_writes_what_was_missed(
        self, pods, monkeypatch
    ):
        pod, other = pods
        host = await pod.link.join("host")
        guest = await other.link.join("guest", host.room_id)
        await guest.say(note_for(host, "missed"))
        follow = pod.wakes.following
        attempts = []

        def unconfirmed_once(**following):
            attempts.append(following)
            if len(attempts) == 1:
                raise StoreError("the subscription was not confirmed", outage=True)
            return follow(**following)

        monkeypatch.setattr(pod.wakes, "following", unconfirmed_once)

        with captured("hopin") as logs:
            async with serving(pod):
                await host.socket.wait_until(lambda: notes_heard(host) == ["missed"])
                alive = pod.owner.alive

        assert alive
        assert [line["event"] for line in logs.all() if line["event"].startswith("seat_wakes.")] == [
            "seat_wakes.not_following"
        ]

    async def test_a_refused_following_is_logged_once_and_the_process_is_no_longer_live(self, pods, monkeypatch):
        pod, _ = pods
        pod.wakes.refuse()
        calls = pod.handler.calls
        follow = calls.seat_wakes.follow
        following = asyncio.get_running_loop().create_future()

        async def noting():
            following.set_result(asyncio.current_task())
            await follow()

        monkeypatch.setattr(calls.seat_wakes, "follow", noting)

        with captured("hopin") as logs:
            async with pod.owner.serving():
                async with asyncio.timeout(WAIT_SECONDS):
                    await asyncio.wait({await following})
                alive = pod.owner.alive

        assert not alive
        assert [line["event"] for line in logs.all() if line["level"] == "error"] == ["seat_wakes.stopped"]

    async def test_it_is_not_entered_before_the_lease_is_held(self, pods, monkeypatch):
        lost, surviving = pods
        host = await lost.link.join("host")
        await surviving.link.join("guest", host.room_id)
        freed = after(surviving.owner, monkeypatch, "free")
        followings = []
        monkeypatch.setattr(surviving.wakes, "following", lambda **following: followings.append(following))

        def kept_refused(holder, *, every):
            raise StoreError("redis does not answer")

        monkeypatch.setattr(surviving.process.lease.leases, "kept", kept_refused)

        async with surviving.owner.serving():
            await lost.die()
            await happened(freed)

        assert followings == []

    async def test_one_that_cannot_enter_holds_back_no_other_work_and_the_stop_leaves_no_task(self, pods, monkeypatch):
        stopping, lost = pods
        monkeypatch.setattr(call_owner, "SESSION_RECHECK_SECONDS", FAST_SECONDS)
        stopping.wakes.withhold_confirmation()
        host = await lost.link.join("host")
        await stopping.link.join("guest", host.room_id)
        freed = after(stopping.owner, monkeypatch, "free")
        swept = after(stopping.owner, monkeypatch, "sweep")
        closed = after(stopping.owner, monkeypatch, "close_sockets_of_old_generations")
        tasks_before = asyncio.all_tasks()

        async with stopping.owner.serving():
            await lost.die()
            await happened(freed)
            await happened(swept)
            await stopping.die()
            await happened(closed)
            newcomer = await stopping.link.join("newcomer")

        assert await stopping.process.store.find_record(newcomer.peer_id) is None
        running = asyncio.all_tasks() - tasks_before - set(stopping.link.tasks.values())
        assert [task for task in running if not task.done()] == []
