import asyncio

import pytest

from hopin.config.constants import RESUME_WINDOW_SECONDS, SESSION_RECHECK_SECONDS, ErrorReason, SignalType
from hopin.participation.participants import DialedAgent
from hopin.participation.vocabulary import (
    AGENT_NAME_MAX_CHARACTERS,
    AgentRefusal,
    FigureFraming,
    FigureGesture,
    ParticipationSignal,
)
from hopin.signaling.transition import RoomView, Transition
from tests.participation.support.people import person_named, room_of
from tests.signaling.support.browsers import SETTLE_TIMEOUT_SECONDS, HeldClose, Hold, host_and_guest
from tests.support.call_state import agent_ids, call_store_over

pytestmark = pytest.mark.integration

NAME = "Claude"


def agent_frames(browser, signal):
    return [frame for socket in browser.sockets for frame in socket.sent if frame["type"] == signal.value]


def without_seq(frames):
    return [{key: value for key, value in frame.items() if key != "seq"} for frame in frames]


async def dial(participation, browser, name=NAME):
    return await participation.dial_in(person_named(browser.name), room_of(browser), name)


@pytest.mark.asyncio
class TestJoiningOneLiveSeat:
    async def test_call_48_an_agent_joins_the_call_its_person_sits_in_and_everyone_sees_its_tile(
        self, link, participation
    ):
        """CALL-48: An agent joins the call its person sits in, and the room's seats are told of its tile."""
        host, guest = await host_and_guest(link)

        agent = await dial(participation, guest)

        assert isinstance(agent, DialedAgent)
        expected = {
            "type": ParticipationSignal.AGENT_JOINED.value,
            "agent_id": agent.agent_id,
            "name": NAME,
            "sponsor": "guest",
        }
        for browser in (host, guest):
            assert without_seq(agent_frames(browser, ParticipationSignal.AGENT_JOINED)) == [expected]

    async def test_call_48_a_person_without_a_seat_in_the_room_gets_no_seat(self, link, participation):
        """CALL-48: A person with no seat in the room is refused with no_seat."""
        host = await link.join("host")
        await link.join("stranger")

        assert await participation.dial_in(person_named("stranger"), room_of(host), NAME) is AgentRefusal.NO_SEAT

    async def test_call_48_a_person_with_two_seats_in_the_room_gets_two_seats(self, link, participation):
        """CALL-48: A person with two seats in the room is refused with two_seats."""
        host = await link.join("host")
        await link.join("host", room_of(host))

        assert await dial(participation, host) is AgentRefusal.TWO_SEATS

    async def test_call_48_the_seats_of_one_person_in_two_rooms_hold_two_independent_agents(self, link, participation):
        """CALL-48: One person's seats in two rooms hold two agents with two ids."""
        first = await link.join("host")
        second = await link.join("host")

        agents = [await dial(participation, first), await dial(participation, second)]

        assert agents[0].agent_id != agents[1].agent_id
        assert [agent.room_id for agent in agents] == [room_of(first), room_of(second)]

    async def test_call_48_a_repeat_dial_in_returns_the_same_agent_under_its_first_name_and_tells_nobody_again(
        self, link, participation
    ):
        """CALL-48: A repeat dial-in returns the same agent id and keeps the first name."""
        host = await link.join("host")

        first = await dial(participation, host, "First")
        again = await dial(participation, host, "Second")

        assert (again.agent_id, again.name) == (first.agent_id, "First")
        assert len(agent_frames(host, ParticipationSignal.AGENT_JOINED)) == 1

    async def test_call_48_a_late_joiner_sees_the_agents_already_in_the_room(self, link, participation):
        """CALL-48: A late joiner is told of the agents already in the room."""
        host = await link.join("host")
        agent = await dial(participation, host)

        late = await link.join("late", room_of(host))

        [joined] = agent_frames(late, ParticipationSignal.AGENT_JOINED)
        assert (joined["agent_id"], joined["name"], joined["sponsor"]) == (agent.agent_id, NAME, "host")

    async def test_a_seat_told_with_a_view_of_no_room_still_takes_its_agents_with_it_when_it_leaves(
        self, link, participation
    ):
        """A seat shown a view without a room keeps the room it sat in, so its departure still ends its agents."""
        host, guest = await host_and_guest(link)
        await dial(participation, host)
        participation.seat_joined(RoomView(), host.peer_id, Transition())

        await host.drop(code=1000)

        assert len(agent_frames(guest, ParticipationSignal.AGENT_LEFT)) == 1

    async def test_call_48_a_parked_seat_keeps_its_agent_whose_calls_answer_sponsor_away_until_it_resumes(
        self, link, participation
    ):
        """CALL-48: A parked seat keeps its agent; calls answer sponsor_away, and after the resume they work."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)

        await guest.drop()
        parked = [await dial(participation, guest), await participation.leave(person_named("guest"), room_of(guest))]
        await guest.resume()
        resumed = await participation.leave(person_named("guest"), room_of(guest))

        assert parked == [AgentRefusal.SPONSOR_AWAY, AgentRefusal.SPONSOR_AWAY]
        assert resumed is None
        assert agent_frames(host, ParticipationSignal.AGENT_LEFT) != []

    @pytest.mark.parametrize("reason", ["no_figure", "left"])
    async def test_call_64_a_gesture_of_an_agent_without_an_active_place_or_figure_is_refused(
        self, link, participation, reason
    ):
        """CALL-64: A gesture is refused while the agent shows no figure or has left."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        person, room_id = person_named("guest"), room_of(guest)
        if reason == "left":
            await participation.leave(person, room_id)

        refused = await participation.figures.gesture(person, room_id, FigureGesture.WAVE)

        assert refused is AgentRefusal.GONE
        assert agent_frames(host, ParticipationSignal.AGENT_GESTURE) == []

    @pytest.mark.parametrize("reason", ["no_figure", "left"])
    async def test_call_77_a_framing_of_an_agent_without_an_active_place_or_figure_is_refused(
        self, link, participation, reason
    ):
        """CALL-77: A framing is refused while the agent shows no figure or has left."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        person, room_id = person_named("guest"), room_of(guest)
        if reason == "left":
            await participation.leave(person, room_id)

        refused = await participation.figures.frame(person, room_id, FigureFraming.FACE)

        assert refused is AgentRefusal.GONE
        assert agent_frames(host, ParticipationSignal.AGENT_FRAMING) == []

    @pytest.mark.parametrize(
        "ending",
        [
            pytest.param("leaves", id="a leave"),
            pytest.param("grace", id="a grace that ran out"),
            pytest.param("session", id="an ended session"),
            pytest.param("refused_resume", id="a resume that is refused"),
        ],
    )
    async def test_call_48_the_agent_leaves_when_its_seat_leaves_for_good(self, link, participation, scheduler, ending):
        """CALL-48: The agent leaves when its seat leaves for good, and every seat is told once."""
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)

        match ending:
            case "leaves":
                await guest.drop(code=1000)
            case "grace":
                await guest.drop()
                await scheduler.advance(RESUME_WINDOW_SECONDS)
            case "session":
                guest.socket.account = None
                await scheduler.advance(SESSION_RECHECK_SECONDS)
                await guest.drop()
            case "refused_resume":
                await guest.drop()
                await guest.resume(sent_floor=1)

        assert [frame["agent_id"] for frame in agent_frames(host, ParticipationSignal.AGENT_LEFT)] == [agent.agent_id]
        assert await participation.leave(person_named("guest"), room_of(guest)) is AgentRefusal.GONE

    async def test_call_48_a_call_made_while_its_seat_is_leaving_finds_the_agent_gone(
        self, link, participation, scheduler
    ):
        """CALL-48: A call that meets an agent whose seat has just left is answered gone."""
        _host, guest = await host_and_guest(link)
        await dial(participation, guest)
        guest.socket.account = None
        closing = HeldClose(guest.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()

        answered = await participation.leave(person_named("guest"), room_of(guest))

        closing.release.set()
        await ending
        assert answered is AgentRefusal.GONE

    async def test_call_48_a_leaving_seats_agent_takes_no_slot_while_its_cleanup_is_pending_and_its_tile_leaves(
        self, link, participation, scheduler
    ):
        """CALL-48: The agent frees its slot when its seat leaves; its tile leaves for everyone after the cleanup."""
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)
        guest.socket.account = None
        closing = HeldClose(guest.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()

        late = await link.join("late", room_of(host))
        both_slots_free = [isinstance(await dial(participation, seat), DialedAgent) for seat in (host, late)]
        tile_gone_early = agent_frames(host, ParticipationSignal.AGENT_LEFT)
        closing.release.set()
        await ending

        assert (both_slots_free, tile_gone_early) == ([True, True], [])
        assert [frame["agent_id"] for frame in agent_frames(host, ParticipationSignal.AGENT_LEFT)] == [agent.agent_id]

    async def test_call_48_a_leave_by_room_takes_the_live_agent_while_the_old_seats_agent_is_cleaned_up(
        self, link, participation, scheduler
    ):
        """CALL-48: While a seat is leaving, a replacement seat's agent is the one a leave by room takes out."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        guest.socket.account = None
        closing = HeldClose(guest.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()
        replacement = await link.join("guest", room_of(host))
        live = await dial(participation, replacement)

        answered = await participation.leave(person_named("guest"), room_of(host))
        left = [frame["agent_id"] for frame in agent_frames(host, ParticipationSignal.AGENT_LEFT)]

        closing.release.set()
        await ending
        assert (answered, left) == (None, [live.agent_id])

    async def test_call_48_a_late_joiner_is_not_shown_an_agent_whose_seat_is_leaving(
        self, link, participation, scheduler
    ):
        """CALL-48: A seat that joins while an agent's seat is leaving is shown no tile for it."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        guest.socket.account = None
        closing = HeldClose(guest.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()

        late = await link.join("late", room_of(host))

        closing.release.set()
        await ending
        assert agent_frames(late, ParticipationSignal.AGENT_JOINED) == []

    async def test_call_48_a_join_still_being_announced_does_not_show_the_tile_of_an_agent_that_left(
        self, link, participation
    ):
        """CALL-48: Seats not yet told of an agent are never told once it has left."""
        host, guest = await host_and_guest(link)
        slow = await link.join("slow", room_of(host))
        last = await link.join("last", room_of(host))
        slow_write = Hold()
        send_text = slow.socket.send_text

        async def hold_the_tile_only(text):
            if ParticipationSignal.AGENT_JOINED.value in text:
                await slow_write.hold()
            await send_text(text)

        slow.socket.send_text = hold_the_tile_only
        last_told_of_the_leaving = asyncio.Event()
        last_send_text = last.socket.send_text

        async def note_the_leaving(text):
            await last_send_text(text)
            if ParticipationSignal.AGENT_LEFT.value in text:
                last_told_of_the_leaving.set()

        last.socket.send_text = note_the_leaving
        dialing = asyncio.create_task(dial(participation, guest))
        await slow_write.reached()
        leaving = asyncio.create_task(guest.drop(code=1000))
        await asyncio.wait_for(last_told_of_the_leaving.wait(), timeout=SETTLE_TIMEOUT_SECONDS)

        slow_write.release.set()
        await asyncio.gather(dialing, leaving)

        assert agent_frames(last, ParticipationSignal.AGENT_JOINED) == []

    async def test_call_48_a_join_being_announced_skips_the_agent_of_a_sponsor_that_left_meanwhile(
        self, link, participation
    ):
        """CALL-48: A seat joining while an agent's sponsor leaves for good is told of the other agents only."""
        host, guest = await host_and_guest(link)
        host_agent = await dial(participation, host)
        await dial(participation, guest)
        late_write = Hold()
        open_socket = link.open

        async def open_with_held_tile(account, **socket_options):
            socket = await open_socket(account, **socket_options)
            send_text = socket.send_text

            async def hold_the_tile_only(text):
                if ParticipationSignal.AGENT_JOINED.value in text:
                    await late_write.hold()
                await send_text(text)

            socket.send_text = hold_the_tile_only
            return socket

        link.open = open_with_held_tile
        joining = asyncio.create_task(link.join("late", room_of(host)))
        await late_write.reached()
        await guest.drop(code=1000)
        late_write.release.set()
        late = await joining

        assert [frame["agent_id"] for frame in agent_frames(late, ParticipationSignal.AGENT_JOINED)] == [
            host_agent.agent_id
        ]

    async def test_call_48_a_seat_that_resumes_within_its_window_keeps_its_agent(self, link, participation, scheduler):
        """CALL-48: A seat that resumes inside its window keeps its agent, and nobody is told it left."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)

        await guest.drop()
        await scheduler.advance(RESUME_WINDOW_SECONDS - 1)
        await guest.resume()

        assert agent_frames(host, ParticipationSignal.AGENT_LEFT) == []

    async def test_call_48_the_rooms_end_drops_its_agents_and_sends_nothing(self, link, participation):
        """CALL-48: The room's end drops its agents without an agent_left frame."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)

        await host.say({"type": SignalType.END_ROOM.value})

        assert agent_frames(guest, ParticipationSignal.AGENT_LEFT) == []
        assert await participation.leave(person_named("guest"), room_of(guest)) is AgentRefusal.GONE

    async def test_call_48_a_room_that_ends_while_a_seats_cleanup_is_pending_sends_no_agent_left(
        self, link, participation, scheduler
    ):
        """CALL-48: The room's end settles a departing seat's agents without a frame or an error."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        guest.socket.account = None
        closing = HeldClose(guest.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()

        await host.say({"type": SignalType.END_ROOM.value})
        closing.release.set()
        await ending

        assert agent_frames(host, ParticipationSignal.AGENT_LEFT) == []


@pytest.mark.asyncio
class TestFramesOnlyTheServerSends:
    @pytest.mark.parametrize("signal", [ParticipationSignal.AGENT_JOINED, ParticipationSignal.AGENT_LEFT])
    async def test_a_browser_that_sends_one_is_refused_as_an_unknown_type(self, link, participation, signal):
        host = await link.join("host")

        await host.say({"type": signal.value, "agent_id": "x"})

        assert [frame["message"] for frame in host.frames(SignalType.ERROR)] == [f"Unknown signal type: {signal.value}"]


@pytest.mark.asyncio
class TestTheAgentsName:
    @pytest.mark.parametrize(
        "name",
        [
            pytest.param("", id="none"),
            pytest.param("   ", id="a blank"),
            pytest.param("x" * (AGENT_NAME_MAX_CHARACTERS + 1), id="over the limit"),
            pytest.param("bad\x00name", id="a control character"),
            pytest.param("bad\nname", id="a line break"),
        ],
    )
    async def test_call_50_a_name_that_is_no_name_is_refused_and_no_tile_shows(self, link, participation, name):
        """CALL-50: A name that is blank, too long or holds a control character is refused with bad_name."""
        host = await link.join("host")

        assert await dial(participation, host, name) is AgentRefusal.BAD_NAME
        assert agent_frames(host, ParticipationSignal.AGENT_JOINED) == []

    @pytest.mark.parametrize(
        ("given", "shown"),
        [
            pytest.param("  Claude  ", "Claude", id="trimmed"),
            pytest.param("x" * AGENT_NAME_MAX_CHARACTERS, "x" * AGENT_NAME_MAX_CHARACTERS, id="at the limit"),
            pytest.param("Host", "Host", id="named like a person"),
        ],
    )
    async def test_call_50_the_agent_shows_under_the_name_its_sponsor_gave_with_the_sponsors_name(
        self, link, participation, given, shown
    ):
        """CALL-50: The agent shows under the name its sponsor gave it, with its sponsor's name beside it."""
        host = await link.join("host")

        await dial(participation, host, given)

        [joined] = agent_frames(host, ParticipationSignal.AGENT_JOINED)
        assert (joined["name"], joined["sponsor"]) == (shown, "host")


CALL_PLACES = 6


@pytest.mark.asyncio
class TestAgentsTakePlaces:
    @pytest.fixture
    def call_store(self, redis_server):
        return call_store_over(redis_server, place_limit=CALL_PLACES)

    async def test_call_47_a_third_agent_joins_while_the_call_has_free_places(self, link, participation):
        """CALL-47: A call holds as many agents as it has places left; there is no limit of its own for agents."""
        people = [await link.join("first")]
        people += [await link.join(name, room_of(people[0])) for name in ("second", "third")]

        outcomes = [await dial(participation, person) for person in people]

        assert all(isinstance(outcome, DialedAgent) for outcome in outcomes)

    async def test_call_47_a_full_call_refuses_an_agent_and_a_person_alike(self, link, participation):
        """CALL-47: When people and joined agents fill the call's places, an agent and a person are both refused."""
        people = [await link.join("first")]
        people += [await link.join(name, room_of(people[0])) for name in ("second", "third", "fourth")]
        for person in people[:2]:
            await dial(participation, person)

        agent_outcome = await dial(participation, people[2])
        latecomer = await link.join("latecomer", room_of(people[0]))

        assert agent_outcome is AgentRefusal.BUSY
        assert [frame["reason"] for frame in latecomer.frames(SignalType.ERROR)] == [ErrorReason.FULL.value]

    async def test_call_47_a_place_an_agent_leaves_admits_a_person_and_an_agent_again(self, link, participation):
        """CALL-47: A place freed by a leaving agent is open to the next agent or person."""
        people = [await link.join("first")]
        people += [await link.join(name, room_of(people[0])) for name in ("second", "third", "fourth")]
        for person in people[:2]:
            await dial(participation, person)
        assert await dial(participation, people[2]) is AgentRefusal.BUSY

        await participation.leave(person_named("first"), room_of(people[0]))

        assert isinstance(await dial(participation, people[2]), DialedAgent)
        assert await dial(participation, people[3]) is AgentRefusal.BUSY
        await participation.leave(person_named("second"), room_of(people[0]))
        latecomer = await link.join("latecomer", room_of(people[0]))
        assert latecomer.frames(SignalType.ERROR) == []

    async def test_call_47_the_places_of_a_seat_that_left_and_of_its_agent_are_free_to_joins_racing_the_leave(
        self, link, participation, call_store
    ):
        """CALL-47: A place freed by a leaving agent is open to the next join, also one racing the leave."""
        people = [await link.join("first")]
        people += [await link.join(name, room_of(people[0])) for name in ("second", "third", "fourth")]
        for person in people[:2]:
            await dial(participation, person)

        leaving = asyncio.create_task(people[1].drop(1000))
        latecomers = [link.join(name, room_of(people[0])) for name in ("fifth", "sixth")]
        joined = await asyncio.gather(*latecomers)
        await leaving

        assert [latecomer.frames(SignalType.ERROR) for latecomer in joined] == [[], []]
        assert len(agent_ids(await call_store.get_room(room_of(people[0])))) == 1


@pytest.mark.asyncio
class TestWhoMayCall:
    async def test_another_persons_agent_in_the_room_is_not_reached_and_it_stays(self, link, participation):
        host, guest = await host_and_guest(link)
        await dial(participation, host)

        assert await participation.leave(person_named("guest"), room_of(guest)) is AgentRefusal.GONE
        assert agent_frames(guest, ParticipationSignal.AGENT_LEFT) == []

    async def test_an_unknown_room_is_gone(self, link, participation):
        assert await participation.leave(person_named("host"), "no-such-room") is AgentRefusal.GONE

    async def test_a_leave_by_its_own_person_takes_the_tile_from_every_seat(self, link, participation):
        host, guest = await host_and_guest(link)
        await dial(participation, guest)

        assert await participation.leave(person_named("guest"), room_of(guest)) is None

        assert [len(agent_frames(browser, ParticipationSignal.AGENT_LEFT)) for browser in (host, guest)] == [1, 1]
