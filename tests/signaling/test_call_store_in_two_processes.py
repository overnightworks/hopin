"""Calls on two `hopin serve` processes over one Redis: a lost process's seats are freed by its lapse, and a call
reaches across the processes."""

import time
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from websockets.exceptions import ConnectionClosed

from hopin.config.constants import (
    CALL_LAPSE_SWEEP_SECONDS,
    CALL_LEASE_LASTS_SECONDS,
    CALL_LEASE_RENEWAL_SECONDS,
    HEALTH_PATH,
    HOST_GRACE_SECONDS,
    MAX_LIVE_SEATS_PER_ACCOUNT,
    SEAT_CLOSED_BY_SERVER_CODE,
    SERVER_ERROR_CLOSE_CODE,
    SESSION_ENDED_CLOSE_CODE,
    ErrorReason,
    ResumeRefusalCause,
    RoomClosedReason,
    SignalType,
)
from hopin.people import CALL_KIND, SEAT_KIND
from hopin.rooms.models import Account
from hopin.signaling.call_store import Commit, RoomPlaces
from tests.stores.support.call_client import Browser, candidate_to, heard, lock_round_trip, received
from tests.stores.support.call_redis import (
    call_state,
    keys_naming,
    room_record,
    seat_record,
    seats_held,
)
from tests.support.call_state import agent_ids, played_process, seat_in, seat_removed, take_agent_place
from tests.support.signed_in import signed_in_member
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable

    from logline.testing import LogLine
    from redis import Redis

    from tests.stores.support.call_client import SeatSocket
    from tests.stores.support.pod_pair import Pod
    from tests.support.call_state import Process
    from tests.support.signed_in import SignedInMember

pytestmark = [pytest.mark.shared_stores, pytest.mark.integration]

# The lease lapses `lasts` after its last renewal; the sweep that serves the lapse runs every few seconds after.
LAPSE_WAIT_SECONDS = CALL_LEASE_LASTS_SECONDS * 3
STOP_SECONDS = 20
OPEN_ATTEMPTS = 5
# A lapse is served by a sweep, and a process that has swept twice has had its chance to serve one.
SWEEPS_PASSED_SECONDS = CALL_LAPSE_SWEEP_SECONDS * 2 + 1
# One renewal moves a stalled process to its new generation, and the watcher looks once more each renewal.
WATCH_SECONDS = CALL_LEASE_RENEWAL_SECONDS * 2 + 2
# The grace runs out on Redis time, and a serving process looks for a due one every second.
GRACE_WAIT_SECONDS = HOST_GRACE_SECONDS + 3


@pytest.fixture
def member(pods, postgres_stores, web_auth_config) -> SignedInMember:
    return signed_in_member(postgres_stores, web_auth_config)


@pytest.fixture
def other_member(pods, postgres_stores, web_auth_config) -> SignedInMember:
    return signed_in_member(postgres_stores, web_auth_config)


@pytest.fixture
def third_member(pods, postgres_stores, web_auth_config) -> SignedInMember:
    return signed_in_member(postgres_stores, web_auth_config)


@pytest.fixture
def seat_on(page_on) -> Callable[[Pod, SignedInMember], SeatSocket]:
    def open_seat(pod: Pod, member: SignedInMember) -> SeatSocket:
        return page_on(pod, member).open()

    return open_seat


@pytest.fixture
def a_call(page_on) -> Callable[[Pod, SignedInMember, Pod, SignedInMember], tuple[Browser, Browser]]:
    """A call whose host sits on one pod and whose guest on another, each join handled to its end: a seat's join goes
    on after its reply, and a change from the other pod that meets it fails loud and closes the seat's socket."""

    def start(host_pod: Pod, host_member: SignedInMember, guest_pod: Pod, guest_member: SignedInMember):
        host, guest = page_on(host_pod, host_member), page_on(guest_pod, guest_member)
        host.join()
        host.socket.until_quiet()
        guest.join(host.room_id)
        guest.socket.until_quiet()
        return host, guest

    return start


def quietly_opened_seat(seat_on, pod: Pod, member: SignedInMember) -> SeatSocket:
    """A seat on the pod once its open met no other change of the account's seats: an open that meets one, such as
    a lost process's seats being freed, fails loud and closes its socket, which the page answers by reconnecting."""
    for _ in range(OPEN_ATTEMPTS):
        seat = seat_on(pod, member)
        try:
            seat.stays_quiet()
        except ConnectionClosed:
            continue
        return seat
    raise AssertionError(f"no seat opened in {OPEN_ATTEMPTS} attempts")


@pytest.fixture
def parked_seat_on(page_on, redis) -> Callable[[Pod, SignedInMember], Browser]:
    """A seat in a room whose connection broke, once the pod has parked it."""

    def park(pod: Pod, member: SignedInMember) -> Browser:
        page = page_on(pod, member)
        page.join()
        page.socket.drop()
        wait_for(lambda: (record := seat_record(redis, page.peer_id)) is not None and record.park is not None)
        return page

    return park


@pytest.fixture
def host_on_a_killed_pod(pods, page_on, member, redis) -> tuple[Browser, str]:
    """A host alone in a room on the first pod, the pod then killed; with the generation the host's seat had."""
    first, _ = pods
    host = page_on(first, member)
    host.join()
    generation = generation_of(redis, host)
    first.kill()
    return host, generation


def wait_for_the_lapse_to_be_served(redis: Redis, member: SignedInMember, host: Browser) -> None:
    wait_for(
        lambda: seats_held(redis, member.account.id) == 0 and room_record(redis, host.room_id) is None,
        seconds=LAPSE_WAIT_SECONDS,
    )


def generation_of(redis: Redis, page: Browser) -> str:
    """The process generation that owns the page's seat."""
    record = seat_record(redis, page.peer_id)
    assert record is not None
    return record.generation


def is_refused_as_too_many(seat: SeatSocket) -> bool:
    return not seat.stays_quiet()


def refusals_of_resume(pod: Pod) -> list[LogLine]:
    return pod.lines_of("resume.refused")


def account_of(member: SignedInMember) -> Account:
    return Account(id=member.account.id, name=member.account.username)


def counted(erased: dict) -> tuple[int, int]:
    """The seats and the calls an erasure counts."""
    return (
        next(entry["count"] for entry in erased["kinds"] if entry["kind"] == SEAT_KIND),
        next(entry["count"] for entry in erased["affects_others"] if entry["kind"] == CALL_KIND),
    )


class TestAProcessThatIsKilled:
    def test_call_42_after_its_lapse_the_other_process_opens_the_eight_seats_it_held_and_refuses_a_ninth(
        self, pods, member, other_member, seat_on, parked_seat_on, a_call, redis
    ):
        """CALL-42."""
        first, second = pods
        parked = parked_seat_on(first, member)  # a parked seat is held but counts toward no cap
        generation = generation_of(redis, parked)
        held: list[SeatSocket] = []
        for _ in range(MAX_LIVE_SEATS_PER_ACCOUNT):
            held.append(seat_on(first, member))
            assert held[-1].stays_quiet()
        assert is_refused_as_too_many(seat_on(second, member))
        _, lapse_witness = a_call(first, other_member, second, other_member)

        first.kill()
        lapse_witness.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value, LAPSE_WAIT_SECONDS)

        reopened = [quietly_opened_seat(seat_on, second, member) for _ in range(MAX_LIVE_SEATS_PER_ACCOUNT)]
        assert all(seat.stays_quiet() for seat in reopened)
        assert is_refused_as_too_many(seat_on(second, member))
        assert seats_held(redis, member.account.id) == MAX_LIVE_SEATS_PER_ACCOUNT
        assert keys_naming(redis, generation) == set()

    def test_call_14_call_01_the_room_of_a_lost_host_is_told_of_it_and_a_call_link_of_it_stays_served(
        self, pods, member, other_member, a_call, redis
    ):
        """CALL-14, CALL-01."""
        first, second = pods
        host, guest = a_call(first, member, second, member)
        generation = generation_of(redis, host)

        first.kill()

        left = guest.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value, LAPSE_WAIT_SECONDS)
        assert left["type"] == "participant_left"
        assert second.status(HEALTH_PATH) == HTTPStatus.OK
        assert keys_naming(redis, generation) == set()

    def test_call_14_a_room_whose_last_seat_was_on_a_lost_process_is_deleted_at_the_lapse_and_its_link_answers_expired(
        self, pods, member, other_member, page_on, redis, host_on_a_killed_pod
    ):
        """CALL-14."""
        _, second = pods
        host, generation = host_on_a_killed_pod

        wait_for_the_lapse_to_be_served(redis, member, host)

        old_link = page_on(second, other_member).open().join(host.room_id)
        assert old_link["reason"] == ErrorReason.NOT_FOUND.value
        assert keys_naming(redis, generation) == set()

    def test_call_01_the_guests_of_a_lost_host_see_it_gone_and_the_call_ends_after_its_whole_grace(
        self, pods, member, other_member, a_call
    ):
        """CALL-01."""
        first, second = pods
        _, guest = a_call(first, member, second, other_member)

        first.kill()
        guest.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value, LAPSE_WAIT_SECONDS)
        told_at = time.monotonic()
        closed = guest.socket.frame_of_type(SignalType.ROOM_CLOSED.value, GRACE_WAIT_SECONDS + HOST_GRACE_SECONDS)

        assert [frame["type"] for frame in guest.frames if frame["type"] in {"host_away", "participant_left"}] == [
            SignalType.HOST_AWAY.value,
            SignalType.PARTICIPANT_LEFT.value,
        ]
        assert closed["reason"] == RoomClosedReason.HOST_GONE.value
        # The lapse is no end: the room waits for the host the whole grace from the leave its survivor commits.
        assert time.monotonic() - told_at >= HOST_GRACE_SECONDS - CALL_LAPSE_SWEEP_SECONDS

    def test_a_restarted_process_answers_the_old_link_expired_once_the_old_lapse_is_served_and_starts_a_new_call(
        self, another_pod, page_on, member, other_member, redis, host_on_a_killed_pod
    ):
        host, _ = host_on_a_killed_pod
        restarted = another_pod()
        assert seats_held(redis, member.account.id) == 1  # it was ready before the old lapse was served
        wait_for_the_lapse_to_be_served(redis, member, host)

        old_link = page_on(restarted, other_member).open().join(host.room_id)
        assert old_link["reason"] == ErrorReason.NOT_FOUND.value
        assert page_on(restarted, member).join()["type"] == SignalType.ROOM_CREATED.value


class TestAProcessThatStartsBesideLiveOnes:
    def test_it_frees_none_of_the_seats_the_live_ones_hold(
        self, pods, another_pod, member, other_member, a_call, seat_on, redis
    ):
        first, second = pods
        _, guest = a_call(first, member, second, other_member)
        assert seat_on(first, member).stays_quiet()
        held = call_state(redis)

        another_pod()
        time.sleep(SWEEPS_PASSED_SECONDS)  # the lease's time is real: the new process has had its sweeps

        assert call_state(redis) == held
        guest.reconnect()  # the replay shows the log holds no departure
        assert received(guest, SignalType.PARTICIPANT_LEFT, "participant_id") == []

    def test_it_answers_ready_once_it_holds_its_lease_with_no_lapse_to_wait_for(self, pods, another_pod):
        assert another_pod().status(HEALTH_PATH) == HTTPStatus.OK


class TestAStoppedProcess:
    def test_a_graceful_stop_frees_its_seats_at_once_and_tells_the_room_of_the_leaver_once(
        self, pods, member, other_member, a_call, redis
    ):
        first, second = pods
        host, guest = a_call(second, member, first, other_member)

        first.process.terminate()
        first.process.wait(STOP_SECONDS)

        assert seats_held(redis, other_member.account.id) == 0
        host.reconnect()
        assert received(host, SignalType.PARTICIPANT_LEFT, "participant_id") == [guest.peer_id]
        assert (len(first.lines_of("participant.left")), second.lines_of("participant.left")) == (1, [])

    def test_call_01_the_call_of_a_host_who_left_a_stopped_process_ends_when_the_minute_is_over(
        self, pods, member, other_member, a_call, redis
    ):
        """CALL-01."""
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        left = time.monotonic()
        host.socket.close()
        wait_for(lambda: (room := room_record(redis, host.room_id)) is not None and room.grace)
        first.process.terminate()
        first.process.wait(STOP_SECONDS)
        closed = guest.socket.frame_of_type(SignalType.ROOM_CLOSED.value, GRACE_WAIT_SECONDS)

        assert closed["reason"] == RoomClosedReason.HOST_GONE.value
        assert time.monotonic() - left >= HOST_GRACE_SECONDS


class TestAProcessThatStalled:
    def test_the_seat_of_a_lapsed_lease_commits_nothing_and_its_socket_closes_when_the_process_wakes(
        self, pods, member, other_member, a_call, redis
    ):
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        first.signal_server("STOP")
        guest.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value, LAPSE_WAIT_SECONDS)
        kept = call_state(redis)
        host.say({"type": SignalType.LOCK_ROOM.value})  # it waits in the stopped process's socket until it wakes
        first.signal_server("CONT")

        assert host.socket.close_code(WATCH_SECONDS) == SERVER_ERROR_CLOSE_CODE
        assert call_state(redis) == kept


class TestASeatOfAnotherProcess:
    def test_before_a_seat_outlives_its_process_a_resume_of_it_on_another_process_is_refused(
        self, pods, member, other_member, a_call, redis
    ):
        first, second = pods
        host, _ = a_call(first, member, second, other_member)

        host.move_to(second)
        refused = host.resume()

        assert refused.frame_of_type(SignalType.ERROR.value)["reason"] == ErrorReason.RESUME_REFUSED.value
        assert [line["reason"] for line in refusals_of_resume(second)] == [ResumeRefusalCause.UNKNOWN_SEAT.value]
        assert seat_record(redis, host.peer_id) is not None

    def test_a_relay_from_a_seat_on_one_process_is_written_to_the_seat_on_the_other_and_a_seat_gone_gets_none(
        self, pods, member, other_member, a_call, redis
    ):
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        host.say(candidate_to(guest, "across"))
        assert guest.socket.frame_of_type(SignalType.ICE_CANDIDATE.value)["candidate"] == "across"

        guest.socket.close()
        wait_for(lambda: seat_record(redis, guest.peer_id) is None)
        host.say(candidate_to(guest, "nowhere"))
        host.say({"type": SignalType.UNLOCK_ROOM.value})
        host.socket.frame_of_type(SignalType.ROOM_UNLOCKED.value)
        assert seat_record(redis, guest.peer_id) is None
        assert keys_naming(redis, guest.peer_id) == set()


class TestACallAcrossProcesses:
    def test_call_512_a_join_relays_a_media_state_and_a_leave_reach_the_other_process_with_no_reconnect(
        self, pods, member, other_member, page_on
    ):
        """CALL-512."""
        first, second = pods
        host, guest = page_on(first, member), page_on(second, other_member)
        host.join()
        host.socket.until_quiet()

        existing = guest.join(host.room_id)
        assert (existing["type"], existing["participants"]) == (
            SignalType.EXISTING_PARTICIPANTS.value,
            [host.peer_id],
        )
        joined = host.socket.frame_of_type(SignalType.PARTICIPANT_JOINED.value)
        assert joined["participant_id"] == guest.peer_id
        guest.socket.until_quiet()  # a seat's join goes on after its reply

        guest.say({"type": SignalType.OFFER.value, "target": host.peer_id, "sdp": "the offer"})
        assert host.socket.frame_of_type(SignalType.OFFER.value)["sdp"] == "the offer"
        host.say({"type": SignalType.ANSWER.value, "target": guest.peer_id, "sdp": "the answer"})
        assert guest.socket.frame_of_type(SignalType.ANSWER.value)["sdp"] == "the answer"
        for text in ("one", "two"):
            guest.say(candidate_to(host, text))
            host.say(candidate_to(guest, text))
        assert [frame["candidate"] for frame in heard(host, SignalType.ICE_CANDIDATE, 2)] == ["one", "two"]
        assert [frame["candidate"] for frame in heard(guest, SignalType.ICE_CANDIDATE, 2)] == ["one", "two"]
        guest.say({"type": SignalType.MEDIA_STATE.value, "audio": False, "video": True})
        assert host.socket.frame_of_type(SignalType.MEDIA_STATE.value)["audio"] is False

        guest.socket.close()
        left = host.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value)
        assert left["participant_id"] == guest.peer_id

    def test_call_17_call_513_an_end_through_one_process_ends_the_call_for_the_member_on_the_other(
        self, pods, member, other_member, a_call, redis
    ):
        """CALL-17, CALL-513."""
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        host.say({"type": SignalType.END_ROOM.value})

        closed = guest.socket.frame_of_type(SignalType.ROOM_CLOSED.value)
        assert closed["host_name"] == member.account.username
        assert guest.socket.close_code() == SEAT_CLOSED_BY_SERVER_CODE
        wait_for(lambda: seat_record(redis, guest.peer_id) is None and seat_record(redis, host.peer_id) is None)
        wait_for(lambda: [len(pod.lines_of("room.closed")) for pod in pods] == [1, 0])
        assert [pod.lines_of("session.expired") for pod in pods] == [[], []]

    def test_call_513_a_stopped_process_lost_at_a_call_s_end_has_its_seat_freed_by_its_lapse(
        self, pods, member, other_member, a_call, redis
    ):
        first, second = pods
        host, guest = a_call(first, member, second, other_member)
        generation = generation_of(redis, guest)

        second.signal_server("STOP")
        host.say({"type": SignalType.END_ROOM.value})
        host.socket.frame_of_type(SignalType.ROOM_CLOSED.value)
        second.kill()

        wait_for(lambda: keys_naming(redis, generation) == set(), seconds=LAPSE_WAIT_SECONDS)
        assert keys_naming(redis, guest.peer_id) == set()
        wait_for(lambda: [len(pod.lines_of("room.closed")) for pod in pods] == [1, 0])


class TestAJoinAcrossProcesses:
    def test_call_14_a_member_joining_on_the_second_process_a_call_of_the_first_fails_no_work(
        self, pods, other_member, a_call
    ):
        """CALL-14: a seat the other process holds is no work of this one."""
        first, second = pods
        a_call(first, other_member, second, other_member)

        for pod in pods:
            assert "feature_work.failed" not in pod.log.read_text()

    def test_call_01_a_host_back_on_the_other_process_keeps_the_call_when_the_minute_of_its_leave_ends(
        self, pods, member, other_member, a_call, redis
    ):
        """CALL-01."""
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        left = time.monotonic()
        host.socket.close()
        wait_for(lambda: (room := room_record(redis, host.room_id)) is not None and room.grace and not room.departures)
        host.move_to(second)
        host.join(host.room_id)
        guest.socket.frame_of_type(SignalType.HOST_BACK.value)
        time.sleep(max(0.0, left + GRACE_WAIT_SECONDS - time.monotonic()))  # the grace's time is real

        lock_round_trip(host)
        guest.socket.until_quiet()
        assert (room := room_record(redis, host.room_id)) is not None
        assert room.grace is None
        assert SignalType.ROOM_CLOSED.value not in [frame["type"] for frame in guest.frames]
        assert [pod.lines_of("room.closed") for pod in pods] == [[], []]


class TestWhatALostProcessLeaves:
    def test_an_agent_place_taken_through_a_process_is_free_after_its_lapse_and_a_stale_release_frees_nothing(
        self, pods, member, other_member, a_call, redis, redis_url
    ):
        first, second = pods
        host, _ = a_call(first, member, second, other_member)

        async def take_and_release_stale(process: Process) -> frozenset[str]:
            await take_agent_place(process.store, host.room_id, "agent")
            await process.store.commit(Commit(places=RoomPlaces(host.room_id, released=("an-older-agent",))))
            return agent_ids(await process.store.get_room(host.room_id))

        lost, kept_by_stale_release = played_process(redis_url, take_and_release_stale)
        assert kept_by_stale_release == {"agent"}

        lost.lose()
        wait_for(lambda: not agent_ids(room_record(redis, host.room_id)), seconds=LAPSE_WAIT_SECONDS)
        assert keys_naming(redis, lost.generation) == set()

    def test_a_departure_its_process_never_announced_is_told_once_at_the_lapse_and_counts_nowhere(
        self, pods, member, other_member, third_member, people_app, a_call, page_on, seat_on, redis, redis_url
    ):
        first, second = pods
        host, guest = a_call(first, member, second, other_member)

        async def depart_untold(process: Process) -> str:
            peer_id = await seat_in(process.store, host.room_id, "leaver", account_of(third_member))
            await process.store.commit(seat_removed(host.room_id, peer_id))
            return peer_id

        lost, leaver = played_process(redis_url, depart_untold)

        assert seats_held(redis, third_member.account.id) == 0
        assert people_app.export(third_member.account.id)["data"].get("seats") is None
        ghost = page_on(first, third_member)
        ghost.peer_id, ghost.resume_token = leaver, "a-token"
        assert ghost.resume().frame_of_type(SignalType.ERROR.value)["reason"] == ErrorReason.RESUME_REFUSED.value
        assert [line["reason"] for line in refusals_of_resume(first)] == [ResumeRefusalCause.UNKNOWN_SEAT.value]
        ghost.socket.close()
        wait_for(lambda: seats_held(redis, third_member.account.id) == 0)  # the refused socket held a seat meanwhile
        assert all(seat_on(second, third_member).stays_quiet() for _ in range(MAX_LIVE_SEATS_PER_ACCOUNT))

        lost.lose()
        wait_for(lambda: not room_record(redis, host.room_id).departures, seconds=LAPSE_WAIT_SECONDS)
        host.reconnect()
        guest.reconnect()
        assert [received(page, SignalType.PARTICIPANT_LEFT, "participant_id") for page in (host, guest)] == [
            [leaver],
            [leaver],
        ]


class TestPersonDataAcrossProcesses:
    def test_export_dry_run_and_erase_count_and_remove_the_seats_and_hosted_calls_of_both_processes(
        self, pods, member, other_member, people_app, a_call, seat_on, redis
    ):
        first, second = pods
        subject = member.account.id
        host, guest = a_call(first, member, second, other_member)
        parked_elsewhere = seat_on(second, member)
        assert parked_elsewhere.stays_quiet()
        seats = people_app.export(subject)["data"]["seats"]
        assert sorted((seat["host"], seat["call_id"]) for seat in seats) == [(False, None), (True, host.room_id)]
        held = call_state(redis)

        dry_run = people_app.erase(subject, dry_run=True)
        assert (counted(dry_run), call_state(redis)) == ((2, 1), held)

        erased = people_app.erase(subject)
        assert counted(erased) == (2, 1)
        assert seats_held(redis, subject) == 0
        assert room_record(redis, host.room_id) is None
        assert guest.socket.frame_of_type(SignalType.ROOM_CLOSED.value)
        wait_for(lambda: seat_record(redis, guest.peer_id) is None)
        assert seats_held(redis, other_member.account.id) == 0
        assert parked_elsewhere.close_code() == SESSION_ENDED_CLOSE_CODE
        assert "seats" not in people_app.export(subject)["data"]

    def test_call_514_an_erased_guest_on_the_other_process_closes_as_a_session_end(
        self, pods, member, other_member, people_app, a_call, redis
    ):
        """CALL-514."""
        first, second = pods
        host, guest = a_call(first, other_member, second, member)

        people_app.erase(member.account.id)

        assert seat_record(redis, guest.peer_id) is None
        assert guest.socket.close_code() == SESSION_ENDED_CLOSE_CODE
        left = host.socket.frame_of_type(SignalType.PARTICIPANT_LEFT.value)
        assert left["participant_id"] == guest.peer_id
