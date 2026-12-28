import asyncio
import json
from contextvars import ContextVar

import pytest
from logline.testing import captured
from starlette.websockets import WebSocketDisconnect, WebSocketState

from hopin.config.constants import (
    RESUME_WINDOW_SECONDS,
    SEAT_CLOSED_BY_SERVER_CODE,
    SERVER_ERROR_CLOSE_CODE,
    SESSION_ENDED_CLOSE_CODE,
    SESSION_RECHECK_SECONDS,
    ErrorReason,
    SignalType,
)
from hopin.signaling.call_store import Commit, RoomEnded, SeatForgotten, SeatParked, SeatTakenOver
from tests.signaling.support.browsers import clear_sent, host_and_guest, resume_holding_the_first_replayed_frame
from tests.support.call_state import (
    call_store_over,
    editing,
    forgetting_only,
    process_over,
    room_closed_for,
    seat_removed,
)
from tests.support.log_fields import events_of
from tests.support.signaling_fakes import (
    CommitGate,
    EmptyLogReadGate,
    RoomGate,
    SeatRecordGate,
    account_named,
    disconnect_frame,
    text_frame,
)

ABNORMAL_CLOSE_CODE = 1006

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def fail_every_send_like_a_half_closed_socket(socket):
    """Starlette marks the socket disconnected when a write fails, before the receive loop reads the drop."""

    async def failing_send_text(text):
        socket.application_state = WebSocketState.DISCONNECTED
        raise WebSocketDisconnect(ABNORMAL_CLOSE_CODE)

    socket.send_text = failing_send_text


def offer_to(browser, sdp):
    return {"type": SignalType.OFFER.value, "target": browser.peer_id, "sdp": sdp}


def assert_resume_refused(browser):
    assert browser.frames(SignalType.RESUMED) == []
    assert browser.frames(SignalType.ERROR)[-1]["reason"] == ErrorReason.RESUME_REFUSED.value


class TestDropWithWriteInFlight:
    async def test_failed_send_before_the_drop_is_read_still_parks_the_seat_for_the_resume(self, link, scheduler):
        host, guest = await host_and_guest(link)
        fail_every_send_like_a_half_closed_socket(guest.socket)

        await host.say(offer_to(guest, "in flight"))
        await guest.drop(ABNORMAL_CLOSE_CODE)
        await scheduler.advance(RESUME_WINDOW_SECONDS - 1)
        await guest.resume()

        assert len(guest.frames(SignalType.RESUMED)) == 1


class TestServerClosesWhoseEchoIsLost:
    """The browser's close code can be lost. In each of these closes the server removes the seat, or hands it
    to the resuming socket, before it closes the socket, so a drop read for that socket finds no seat to park."""

    async def test_superseded_by_a_resume_leaves_the_seat_with_the_new_socket(self, link, call_store):
        host, guest = await host_and_guest(link)
        await guest.resume()
        old_socket = guest.sockets[0]

        old_socket.push(disconnect_frame(ABNORMAL_CLOSE_CODE))
        await link.tasks[old_socket]
        await host.say(offer_to(guest, "for the new socket"))

        assert len(await call_store.held_by(guest.name)) == 1
        assert [frame["sdp"] for frame in guest.socket.sent if frame["type"] == SignalType.OFFER.value] == [
            "for the new socket"
        ]

    async def test_session_ended_removes_the_seat_without_parking_it(self, link, scheduler, call_store):
        _host, guest = await host_and_guest(link)
        guest.socket.account = None

        await scheduler.advance(SESSION_RECHECK_SECONDS)
        await guest.drop(ABNORMAL_CLOSE_CODE)
        seats_after_the_drop = await call_store.held_by(guest.name)
        await guest.resume()

        assert seats_after_the_drop == ()
        assert_resume_refused(guest)

    async def test_room_ended_removes_every_seat_without_parking_it(self, link, call_store):
        host, guest = await host_and_guest(link)

        await host.say({"type": SignalType.END_ROOM.value})
        await guest.drop(ABNORMAL_CLOSE_CODE)
        seats_after_the_drop = await call_store.held_by(guest.name)
        await guest.resume()

        assert seats_after_the_drop == ()
        assert_resume_refused(guest)


class TestRoomEndRacingTheDrop:
    """The room's end writes its last frame through each seat before it removes the seat, but the room
    membership a park needs is gone before that first write."""

    async def test_drop_read_while_the_room_closed_frame_is_written_neither_parks_nor_lets_the_seat_resume(
        self, link, call_store
    ):
        host, guest = await host_and_guest(link)
        write = guest.socket.send_text
        during_the_room_end = {}

        async def drop_and_resume_after_the_room_closed_frame(text):
            await write(text)
            if json.loads(text)["type"] == SignalType.ROOM_CLOSED.value:
                await guest.drop(ABNORMAL_CLOSE_CODE)
                during_the_room_end["seats"] = await call_store.held_by(guest.name)
                await guest.resume()

        guest.socket.send_text = drop_and_resume_after_the_room_closed_frame
        await host.say({"type": SignalType.END_ROOM.value})

        assert during_the_room_end["seats"] == ()
        assert_resume_refused(guest)


@pytest.fixture
def process(redis_server):
    return process_over(redis_server)


@pytest.fixture
def call_store(process):
    return process.store


@pytest.fixture
def logs():
    with captured("hopin") as stream:
        yield stream


def sdps_heard(socket):
    return [frame["sdp"] for frame in socket.sent if frame["type"] == SignalType.OFFER.value]


def types_read(socket):
    return [frame["type"] for frame in socket.sent]


class TestAnActForASocketAResumeReplaced:
    """A leave, a park and the forget at a call's end act only for the socket they were started for."""

    async def test_a_session_end_still_deciding_leaves_the_seat_to_the_socket_that_resumed_it(
        self, link, scheduler, call_store, monkeypatch, logs
    ):
        host, guest = await host_and_guest(link)
        guest.socket.account = None
        gate = RoomGate(call_store, monkeypatch, host.room_id, parks=1)
        ticking = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await gate.until_held(1)

        await guest.resume()
        gate.open()
        await ticking
        await host.say(offer_to(guest, "after the end"))

        assert (guest.socket.closed_with, sdps_heard(guest.socket)) == (None, ["after the end"])
        assert host.frames(SignalType.PARTICIPANT_LEFT) == []
        assert "session.expired" not in events_of(logs)

    async def test_a_park_still_waiting_for_its_room_leaves_the_resumed_seat_live(
        self, link, call_store, monkeypatch, logs
    ):
        host, guest = await host_and_guest(link)
        dropped = guest.socket
        gate = RoomGate(call_store, monkeypatch, host.room_id, parks=1)
        dropped.push(disconnect_frame(ABNORMAL_CLOSE_CODE))
        await gate.until_held(1)

        await guest.resume()
        gate.open()
        await link.tasks[dropped]
        await host.say(offer_to(guest, "after the drop"))

        assert (await call_store.find_record(guest.peer_id)).park is None
        assert sdps_heard(guest.socket) == ["after the drop"]
        assert "seat.parked" not in events_of(logs)

    async def test_a_park_that_met_a_room_ended_elsewhere_leaves_the_resumed_seat_unparked(
        self, link, call_store, redis_server, monkeypatch, logs
    ):
        another_process = call_store_over(redis_server)
        host, guest = await host_and_guest(link)
        dropped = guest.socket
        gate = CommitGate(call_store, monkeypatch, editing(SeatParked))
        dropped.push(disconnect_frame(ABNORMAL_CLOSE_CODE))
        await gate.until_held(1)
        await another_process.commit(
            Commit(
                edits=(RoomEnded(host.room_id, (host.peer_id, guest.peer_id)),),
                frames=room_closed_for(guest.peer_id),
            )
        )

        await guest.resume()
        gate.open()
        await link.tasks[dropped]

        assert SignalType.ROOM_CLOSED.value in types_read(guest.socket)
        assert "seat.parked" not in events_of(logs)

    async def test_call_513_the_forget_at_a_call_s_end_leaves_a_resume_that_overtook_it_to_read_the_end(
        self, link, call_store, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        before_the_end = guest.received_seq
        gate = CommitGate(call_store, monkeypatch, forgetting_only)
        host.socket.push(text_frame({"type": SignalType.END_ROOM.value}, seq=host.sent_count + 1))
        await gate.until_held(1)

        await guest.resume(last_seq=before_the_end)
        gate.open()
        await link.settle(host.socket)
        await guest.socket.until_closed()

        assert SignalType.ROOM_CLOSED.value in types_read(guest.socket)
        assert guest.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
        assert await call_store.find_record(guest.peer_id) is None

    async def test_call_513_the_forget_at_a_call_s_end_leaves_out_a_seat_that_is_still_replaying(
        self, link, call_store
    ):
        host, guest = await host_and_guest(link)
        clear_sent(guest)
        replay = await resume_holding_the_first_replayed_frame(link, guest)
        await replay.reached.wait()

        await host.say({"type": SignalType.END_ROOM.value})
        replay.release.set()
        await guest.socket.until_closed()

        assert SignalType.ROOM_CLOSED.value in types_read(guest.socket)
        assert guest.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
        assert await call_store.find_record(guest.peer_id) is None

    async def test_the_forget_at_a_call_s_end_frees_a_seat_that_dropped_during_its_replay(self, link, call_store):
        host, guest = await host_and_guest(link)
        clear_sent(guest)
        resumed = await link.open(account_named(guest.name))
        send = resumed.send_text

        async def half_close_after_the_resumed_frame(text):
            if resumed.sent:
                fail_every_send_like_a_half_closed_socket(resumed)
                await resumed.send_text(text)
            await send(text)

        resumed.send_text = half_close_after_the_resumed_frame
        resumed.push(text_frame(guest.resume_frame()))
        await link.settle(resumed)
        resumed.push(disconnect_frame(ABNORMAL_CLOSE_CODE))
        await link.tasks[resumed]
        parked = (await call_store.find_record(guest.peer_id)).park

        await host.say({"type": SignalType.END_ROOM.value})

        assert parked is not None
        assert types_read(resumed) == [SignalType.RESUMED.value]
        assert await call_store.find_record(guest.peer_id) is None


class TestASeatThatEndsWhileItsResumeReplays:
    async def test_call_514_a_seat_removed_before_the_replay_s_last_read_closes_as_a_server_error(
        self, link, redis_server
    ):
        another_process = call_store_over(redis_server)
        host, guest = await host_and_guest(link)
        clear_sent(guest)
        replay = await resume_holding_the_first_replayed_frame(link, guest)
        await replay.reached.wait()

        await another_process.commit(seat_removed(host.room_id, guest.peer_id))
        replay.release.set()
        await guest.socket.until_closed()

        assert guest.socket.closed_with == SERVER_ERROR_CLOSE_CODE

    async def test_call_514_a_seat_removed_after_the_replay_s_last_read_closes_as_a_server_error(
        self, link, call_store, redis_server, monkeypatch
    ):
        another_process = call_store_over(redis_server)
        host, guest = await host_and_guest(link)
        gate = EmptyLogReadGate(call_store, monkeypatch, guest.peer_id)
        resumed = await link.open(account_named(guest.name))
        resumed.push(text_frame(guest.resume_frame()))
        await gate.until_held(1)

        await another_process.commit(seat_removed(host.room_id, guest.peer_id))
        gate.open()
        await resumed.until_closed()

        assert resumed.closed_with == SERVER_ERROR_CLOSE_CODE

    async def test_an_erasure_that_detached_the_replaying_socket_closed_it_as_a_session_end(self, link, handler):
        _, guest = await host_and_guest(link)
        clear_sent(guest)
        replay = await resume_holding_the_first_replayed_frame(link, guest)
        await replay.reached.wait()

        await handler.erase(guest.name)
        replay.release.set()
        await link.settle(guest.socket)

        assert guest.socket.closed_with == SESSION_ENDED_CLOSE_CODE

    async def test_call_514_a_replay_that_finds_the_record_an_erasure_just_forgot_closes_as_a_session_end(
        self, link, handler, call_store, monkeypatch
    ):
        _, guest = await host_and_guest(link)
        clear_sent(guest)
        replay = await resume_holding_the_first_replayed_frame(link, guest)
        await replay.reached.wait()
        gate = CommitGate(call_store, monkeypatch, editing(SeatForgotten), answered=True)
        guest.socket.account = None
        erasing = asyncio.create_task(handler.erase(guest.name))
        await gate.until_held(1)

        replay.release.set()
        await guest.socket.until_closed()
        gate.open()
        await erasing

        assert guest.socket.closed_with == SESSION_ENDED_CLOSE_CODE


class TestALeaveWhileAResumesReplyIsOnItsWay:
    async def test_call_513_a_window_that_ends_on_an_ended_room_closes_the_resumed_socket(
        self, link, scheduler, call_store, redis_server, monkeypatch
    ):
        another_process = call_store_over(redis_server)
        host, guest = await host_and_guest(link)
        await guest.drop(ABNORMAL_CLOSE_CODE)
        await another_process.commit(Commit(edits=(RoomEnded(host.room_id, (host.peer_id, guest.peer_id)),)))
        gate = CommitGate(call_store, monkeypatch, editing(SeatTakenOver), answered=True)
        resumed = await link.open(account_named(guest.name))
        resumed.push(text_frame(guest.resume_frame()))
        await gate.until_held(1)

        await scheduler.advance(RESUME_WINDOW_SECONDS)
        gate.open()
        await resumed.until_closed()

        assert resumed.closed_with == SERVER_ERROR_CLOSE_CODE

    async def test_call_513_a_forget_keeps_to_its_own_socket_when_the_reply_arrives_between_its_reads(
        self, link, handler, process, monkeypatch
    ):
        host, guest = await host_and_guest(link)
        # The resume commits between the call's closing commit and the forget, so it needs no turn of the room.
        closing = CommitGate(process.store, monkeypatch, editing(RoomEnded), answered=True)
        ending = asyncio.create_task(handler.routing.end_room_unnamed(host.room_id))
        await closing.until_held(1)
        reply = CommitGate(process.store, monkeypatch, editing(SeatTakenOver), answered=True)
        replay = await resume_holding_the_first_replayed_frame(link, host)
        await reply.until_held(1)
        second_read = SeatRecordGate(
            process.redis,
            monkeypatch,
            guest.peer_id,
            passes=0,
            answered=False,
            room_actions=ContextVar("no_read_passes_uncounted", default=False),
        )
        closing.open()
        await second_read.until_held(1)

        reply.open()
        await replay.reached.wait()
        second_read.open()
        await ending
        replay.release.set()
        await host.socket.until_closed()

        assert SignalType.ROOM_CLOSED.value in types_read(host.socket)
        assert host.socket.closed_with == SEAT_CLOSED_BY_SERVER_CODE
