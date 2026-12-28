"""A call whose members sit on two processes: each process writes what the other committed for its seats as it is woken,
and ends the seats it holds whose call ended or that the store no longer has."""

import asyncio

import pytest
import pytest_asyncio
from logline.testing import captured
from tandem import StoreError

from hopin.config.constants import (
    RESUME_WINDOW_SECONDS,
    SEAT_CLOSED_BY_SERVER_CODE,
    SERVER_ERROR_CLOSE_CODE,
    SESSION_ENDED_CLOSE_CODE,
    SignalType,
)
from hopin.signaling.call_store import SeatForgotten
from tests.signaling.support.browsers import (
    clear_sent,
    note_for,
    notes_heard,
    resume_holding_the_first_replayed_frame,
)
from tests.signaling.support.pods import happened, pod_pair, serving, types_heard, wake_bus
from tests.support.call_state import editing, forgetting_only
from tests.support.log_fields import events_of
from tests.support.signaling_fakes import CommitGate, RoomGate, text_frame

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

bus = pytest.fixture(wake_bus, name="bus")
pods = pytest_asyncio.fixture(pod_pair, name="pods")


@pytest_asyncio.fixture
async def both_serving(pods):
    here, there = pods
    async with serving(here), serving(there):
        yield here, there


async def a_call(here, there):
    """A host on the first process and a guest on the second."""
    host = await here.link.join("host")
    guest = await there.link.join("guest", host.room_id)
    return host, guest


async def read(browser, signal_type):
    """Wait until the browser was written a frame of that type."""
    await browser.socket.wait_until(lambda: bool(browser.frames(signal_type)))
    return browser.frames(signal_type)[-1]


async def end_call(host):
    await host.say({"type": SignalType.END_ROOM.value})


class TestTheFramesOfOneProcessReachTheOther:
    async def test_call_512_a_join_is_read_by_the_members_of_the_other_process_with_no_reconnect(self, both_serving):
        here, there = both_serving

        host, guest = await a_call(here, there)

        assert (await read(guest, SignalType.EXISTING_PARTICIPANTS))["participants"] == [host.peer_id]
        assert (await read(host, SignalType.PARTICIPANT_JOINED))["participant_id"] == guest.peer_id

    async def test_call_512_descriptions_candidates_and_a_media_state_cross_in_order(self, both_serving):
        here, there = both_serving
        host, guest = await a_call(here, there)

        await guest.say({"type": SignalType.OFFER.value, "target": host.peer_id, "sdp": "the offer"})
        await guest.say(note_for(host, "from the guest"))
        await host.say({"type": SignalType.ANSWER.value, "target": guest.peer_id, "sdp": "the answer"})
        await host.say(note_for(guest, "from the host"))
        await guest.say({"type": SignalType.MEDIA_STATE.value, "audio": False, "video": True})

        assert (await read(host, SignalType.MEDIA_STATE))["audio"] is False
        assert [frame["sdp"] for frame in host.frames(SignalType.OFFER)] == ["the offer"]
        assert notes_heard(host) == ["from the guest"]
        await guest.socket.wait_until(lambda: notes_heard(guest) == ["from the host"])
        assert [frame["sdp"] for frame in guest.frames(SignalType.ANSWER)] == ["the answer"]


class TestAnEndOfACall:
    async def test_call_513_the_member_on_the_other_process_reads_the_end_and_its_seat_is_freed(self, both_serving):
        here, there = both_serving
        with captured("hopin") as logs:
            host, guest = await a_call(here, there)

            await end_call(host)
            await guest.socket.until_closed()

        assert (await read(guest, SignalType.ROOM_CLOSED))["host_name"] == "host"
        assert guest.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
        assert await there.process.store.held_by("guest") == ()
        assert await there.process.store.held_by("host") == ()
        assert events_of(logs).count("room.closed") == 1
        assert "session.expired" not in events_of(logs)

    async def test_call_513_a_member_parked_on_the_other_process_reads_the_end_at_its_resume(self, both_serving):
        here, there = both_serving
        host, guest = await a_call(here, there)
        await guest.drop()

        await end_call(host)
        await guest.resume()
        await guest.socket.until_closed()

        assert len(guest.frames(SignalType.ROOM_CLOSED)) == 1
        assert guest.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
        assert await there.process.store.find_record(guest.peer_id) is None

    async def test_call_513_a_member_parked_there_that_never_resumes_is_freed_at_its_window_s_end(
        self, both_serving, scheduler
    ):
        here, there = both_serving
        host, guest = await a_call(here, there)
        await guest.drop()

        await end_call(host)
        await scheduler.advance(RESUME_WINDOW_SECONDS)

        assert await there.process.store.find_record(guest.peer_id) is None

    async def test_call_513_a_leave_that_met_a_resume_does_nothing_and_the_resumed_socket_reads_the_end(
        self, both_serving, monkeypatch
    ):
        here, there = both_serving
        host, guest = await a_call(here, there)
        leave = CommitGate(there.process.store, monkeypatch, forgetting_only)
        host.socket.push(text_frame({"type": SignalType.END_ROOM.value}, seq=host.sent_count + 1))
        await leave.until_held(1)
        clear_sent(guest)
        replay = await resume_holding_the_first_replayed_frame(there.link, guest)
        await replay.reached.wait()

        leave.open()
        replay.release.set()
        await guest.socket.until_closed()

        assert len(guest.frames(SignalType.ROOM_CLOSED)) == 1
        assert guest.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
        assert await there.process.store.find_record(guest.peer_id) is None


async def remove_from(here, peer_id):
    """The first process removes a seat whose socket the second holds, as an erasure does."""
    await here.handler.routing.handle_disconnect(peer_id, None)


def the_sign_in_ends(there, socket, monkeypatch):
    socket.account = None


def the_session_check_fails(there, socket, monkeypatch):
    async def failing(_websocket):
        raise StoreError("the session store does not answer", outage=True)

    monkeypatch.setattr(there.resolver, "resolve", failing)


class TestASeatTheOtherProcessRemoves:
    @pytest.mark.parametrize(
        ("arrange", "code"),
        [
            pytest.param(lambda there, socket, monkeypatch: None, SERVER_ERROR_CLOSE_CODE, id="a live sign-in"),
            pytest.param(the_sign_in_ends, SESSION_ENDED_CLOSE_CODE, id="an ended sign-in"),
            pytest.param(the_session_check_fails, SERVER_ERROR_CLOSE_CODE, id="a failing check"),
        ],
    )
    async def test_call_514_its_connection_closes_at_once_and_serves_nothing_more(
        self, both_serving, monkeypatch, arrange, code
    ):
        here, there = both_serving
        host, guest = await a_call(here, there)
        arrange(there, guest.socket, monkeypatch)

        await remove_from(here, guest.peer_id)
        await guest.socket.until_closed()
        clear_sent(host)
        await guest.say(note_for(host, "too late"))

        assert guest.socket.closed_with == code
        assert types_heard(host) == []

    async def test_call_514_a_parked_one_is_let_go_at_once_with_no_check_of_its_sign_in(
        self, both_serving, monkeypatch
    ):
        here, there = both_serving
        _, guest = await a_call(here, there)
        await guest.drop()
        the_session_check_fails(there, guest.socket, monkeypatch)
        let_go = asyncio.Event()
        detach = there.seats.detach

        def noting(peer_id, socket):
            detach(peer_id, socket)
            let_go.set()

        monkeypatch.setattr(there.seats, "detach", noting)

        with captured("hopin") as logs:
            await remove_from(here, guest.peer_id)
            await happened(let_go)

        assert there.seats.find(guest.peer_id) is None
        assert "session.check_failed" not in events_of(logs)

    async def test_call_515_a_parked_one_whose_wake_was_lost_is_let_go_at_its_window_s_end(self, pods, scheduler):
        here, there = pods
        _, guest = await a_call(here, there)
        await guest.drop()

        await remove_from(here, guest.peer_id)
        held_before_the_window_ended = there.seats.find(guest.peer_id) is not None
        await scheduler.advance(RESUME_WINDOW_SECONDS)

        assert (held_before_the_window_ended, there.seats.find(guest.peer_id)) == (True, None)

    async def test_call_514_a_resume_that_overtook_the_window_s_leave_is_closed_when_the_wake_arrives(
        self, both_serving, scheduler, monkeypatch
    ):
        here, there = both_serving
        host, guest = await a_call(here, there)
        await guest.drop()
        expiry = RoomGate(there.process.store, monkeypatch, host.room_id, parks=1)
        expiring = asyncio.create_task(scheduler.advance(RESUME_WINDOW_SECONDS))
        await expiry.until_held(1)
        await guest.resume()
        wake = here.wakes.hold_publishes()
        removal = CommitGate(here.process.store, monkeypatch, editing(SeatForgotten), answered=True)
        removing = asyncio.create_task(remove_from(here, guest.peer_id))
        await removal.until_held(1)
        removal.open()

        expiry.open()
        await expiring
        open_before_the_wake = guest.socket.closed_with
        wake.release()
        await removing
        await guest.socket.until_closed()

        assert (open_before_the_wake, guest.socket.closed_with) == (None, SERVER_ERROR_CLOSE_CODE)
