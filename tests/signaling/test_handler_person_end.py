"""What the handler counts of one person and ends for them when the person is erased."""

import pytest
import pytest_asyncio

from hopin.config.constants import RESUME_WINDOW_SECONDS, ErrorReason, RoomClosedReason, SignalType
from hopin.signaling.features import PersonPart
from hopin.signaling.handler import SignalingHandler
from tests.signaling.support.browsers import Link, host_and_guest
from tests.support.call_state import open_seat, take_agent_place
from tests.support.signaling_fakes import ReachedFeature, SocketAccountResolver, StagingFeature, account_named

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest_asyncio.fixture
async def link(handler):
    link = Link(handler)
    yield link
    await link.close_all()


@pytest_asyncio.fixture
async def staging_link(call_store, scheduler, deadlines):
    """A link to a handler whose only feature keeps a section in the room and has no hook for a person's data."""
    handler = SignalingHandler(call_store, SocketAccountResolver(), scheduler, deadlines, (StagingFeature(),))
    link = Link(handler)
    yield link
    await link.close_all()


def held(holdings):
    """What the call side holds of a person: the seats and the hosted calls others take part in."""
    return len(holdings.seats), holdings.calls


class TestWhatAPersonHolds:
    @pytest.mark.parametrize(
        ("subject", "expected"),
        [
            pytest.param("guest", (1, 0), id="a guest seat counts as a seat and no call"),
            pytest.param("host", (1, 1), id="a hosted call with a guest counts as a call"),
            pytest.param("stranger", (0, 0), id="a person with no seat holds nothing"),
        ],
    )
    async def test_a_person_holds_what_the_call_gives_them(self, link, handler, subject, expected):
        await host_and_guest(link)

        assert held(await handler.holdings_of(subject)) == expected

    async def test_a_hosted_call_with_a_joined_agent_counts_as_a_call(self, link, handler, call_store):
        host = await link.join("host")
        await take_agent_place(call_store, host.room_id, "agent-seat")

        assert held(await handler.holdings_of("host")) == (1, 1)

    async def test_a_host_alone_in_a_call_changes_nothing_for_others(self, link, handler):
        await link.join("host")

        assert held(await handler.holdings_of("host")) == (1, 0)

    async def test_lists_each_seat_with_its_call_its_host_flag_and_the_frames_it_holds(self, link, handler):
        host, guest = await host_and_guest(link)

        [seat] = (await handler.holdings_of("guest")).seats
        [hosted] = (await handler.holdings_of("host")).seats

        assert (seat.call_id, seat.host, seat.replay_frames) == (host.room_id, False, len(guest.socket.sent))
        assert (hosted.call_id, hosted.host) == (host.room_id, True)

    async def test_lists_a_seat_that_has_not_joined_a_call_without_a_call_id(self, link, handler):
        await link.open(account_named("anna"))

        assert [(seat.call_id, seat.host) for seat in (await handler.holdings_of("anna")).seats] == [(None, False)]

    async def test_lists_a_parked_seat_until_its_window_ends(self, link, handler, scheduler):
        _, guest = await host_and_guest(link)
        await guest.drop()

        assert held(await handler.holdings_of("guest")) == (1, 0)

        await scheduler.advance(RESUME_WINDOW_SECONDS)

        assert held(await handler.holdings_of("guest")) == (0, 0)


class TestEndingWhatAPersonHolds:
    async def test_a_call_whose_host_is_in_grace_ends_at_once_and_counts(self, link, handler, call_store):
        host, guest = await host_and_guest(link)
        await host.drop(1000)
        assert held(await handler.holdings_of("host")) == (0, 1)

        holdings = await handler.erase("host")

        assert held(holdings) == (0, 1)
        assert [frame["reason"] for frame in guest.frames(SignalType.ROOM_CLOSED)] == [RoomClosedReason.ENDED.value]
        assert (await call_store.find_room(host.room_id)) is None

    async def test_a_host_alone_in_grace_loses_the_call_and_changes_nothing_for_others(self, link, handler, call_store):
        host = await link.join("host")
        await host.drop(1000)

        holdings = await handler.erase("host")

        assert held(holdings) == (0, 0)
        assert (await call_store.find_room(host.room_id)) is None

    async def test_the_unnamed_end_of_a_call_that_has_ended_tells_nobody_again(self, link, handler):
        host, guest = await host_and_guest(link)
        await handler.routing.end_room_unnamed(host.room_id)

        await handler.routing.end_room_unnamed(host.room_id)

        assert len(guest.frames(SignalType.ROOM_CLOSED)) == 1

    async def test_a_seat_no_socket_of_this_process_holds_is_gone(self, handler, call_store):
        await open_seat(call_store, "person")

        holdings = await handler.erase("person")

        assert (held(holdings), await call_store.held_by("person")) == ((1, 0), ())

    async def test_a_parked_seat_is_gone_and_cannot_be_resumed(self, link, handler):
        host, guest = await host_and_guest(link)
        await guest.drop()

        holdings = await handler.erase("guest")
        await guest.resume()

        assert held(holdings) == (1, 0)
        assert [frame["participant_id"] for frame in host.frames(SignalType.PARTICIPANT_LEFT)] == [guest.peer_id]
        assert guest.frames(SignalType.RESUMED) == []
        assert guest.frames(SignalType.ERROR)[0]["reason"] == ErrorReason.RESUME_REFUSED.value

    async def test_a_person_with_no_seat_ends_nothing(self, link, handler, call_store):
        host, guest = await host_and_guest(link)

        holdings = await handler.erase("stranger")

        assert held(holdings) == (0, 0)
        assert (await call_store.find_room(host.room_id)) is not None
        assert guest.socket.closed_with is None

    async def test_every_call_the_person_hosts_ends(self, link, handler, call_store):
        first, second = await link.join("host"), await link.join("host")
        guest = await link.join("guest", first.room_id)

        holdings = await handler.erase("host")

        assert held(holdings) == (2, 1)
        assert [(await call_store.find_room(room_id)) for room_id in (first.room_id, second.room_id)] == [None, None]
        assert guest.frames(SignalType.ROOM_CLOSED) != []

    async def test_a_second_end_finds_nothing(self, link, handler):
        await host_and_guest(link)
        await handler.erase("host")

        assert held(await handler.erase("host")) == (0, 0)

    async def test_a_feature_without_a_hook_for_a_person_holds_nothing_of_them_in_a_room_with_its_section(
        self, staging_link
    ):
        host = await staging_link.join("host")
        await host.say({"type": "stage", "line": "kept"})

        holdings = await staging_link.handler.erase("host")

        assert holdings.features == PersonPart()


@pytest_asyncio.fixture
async def reached():
    return ReachedFeature()


@pytest_asyncio.fixture
async def reached_link(call_store, scheduler, deadlines, reached):
    """A link to a handler whose only feature records how the call core reaches it for a person."""
    handler = SignalingHandler(call_store, SocketAccountResolver(), scheduler, deadlines, (reached,))
    link = Link(handler)
    yield link
    await link.close_all()


class TestWhatAFeatureIsAskedFor:
    async def test_a_feature_forgets_the_account_after_its_seats_have_gone_and_a_dry_run_never_asks(
        self, reached_link, reached
    ):
        await host_and_guest(reached_link)

        await reached_link.handler.holdings_of("guest")
        asked_by_a_dry_run = list(reached.forgotten)
        await reached_link.handler.erase("guest")

        assert (asked_by_a_dry_run, reached.forgotten) == ([], [("guest", 1)])

    async def test_a_room_that_ended_after_the_room_list_is_read_as_the_view_of_no_room_once_per_run(
        self, reached_link, reached
    ):
        host, _ = await host_and_guest(reached_link)
        reached.rooms = ("ended-room", host.room_id)

        await reached_link.handler.holdings_of("guest")
        read_by_a_dry_run = list(reached.reached)
        reached.reached.clear()
        await reached_link.handler.erase("guest")

        assert (read_by_a_dry_run, reached.reached) == (
            [("person_part", None), ("person_part", host.room_id)],
            [("person_part", None), ("take_out", host.room_id)],
        )
