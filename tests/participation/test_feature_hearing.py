"""Whom a joined agent may hear, at participation's real feature and handler and the agents library's real record."""

import asyncio

import pytest
import pytest_asyncio
from agents.mcp_server import Caller as FrontCaller
from agents.member import INVITATION_SECONDS, LEASE_SECONDS, PlaceRef, Sense, place_window_uri
from agents.tools import Principal
from logline.testing import captured
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError

from hopin.agent.hearing import MemberHearingRecord
from hopin.agent.mcp import MemberResources
from hopin.agent.tools import CALL_KIND
from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.chat_window import LINES_PER_WINDOW, LineKind, WindowLine
from hopin.participation.feature import OFFERS_FAILED_EVENT
from hopin.participation.hearing import Hearing, HearingHandle
from hopin.participation.offers import Offers
from hopin.participation.vocabulary import HearingFailure, HearingRefusal, ParticipationSignal, ServiceBusy
from hopin.signaling.call_store import CommitRefusedError, seat_key
from hopin.signaling.scheduler import DeadlineKind
from tests.participation.support.ends import (
    end_by_the_host,
    leave_by_the_agent,
    leave_by_the_sponsor,
    remove_by_the_host,
    shut_down,
)
from tests.participation.support.hearing_scene import heard
from tests.participation.support.own_accounts import (
    AGENT,
    OWNER,
    acceptance_of_standing,
    add_the_offered_agent,
    join_as_offered,
    let_reads_finish,
    owner_and_member_offered_the_agent,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import LONG, announced_since, speak, talked_over_record, talks_over
from tests.participation.support.windows import dial
from tests.signaling.support.browsers import host_and_guest, sent_frames
from tests.support.call_state import redis_client
from tests.support.signaling_fakes import RoomReadGate, SeatReadGate

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.hears,
    pytest.mark.usefixtures("guest_may_call_the_owners_agents"),
]

GUEST = person_named("guest")
HOST = person_named("host")


def switch(agent_id, *, on):
    return {"type": ParticipationSignal.AGENT_HEARING.value, "agent_id": agent_id, "on": on}


def hearing_frames(browser):
    return [(frame["agent_id"], frame["on"]) for frame in browser.frames(ParticipationSignal.AGENT_HEARING)]


def capture_closed(closed, capture=None):
    """The frame in which a seat's page says its hearing capture stays closed, or runs again; a page loaded before the
    captures were numbered names none."""
    named = {} if capture is None else {"capture": capture}
    return {"type": ParticipationSignal.HEARING_CAPTURE.value, "closed": closed, **named}


def heard_seats(browser):
    """The seats each `heard_seats` frame the browser was sent marks, as the frames name them, in order."""
    return [frame["seats"] for frame in browser.frames(ParticipationSignal.HEARD_SEATS)]


def partial_words(participation, room_id):
    """The words the guest's agent shows of the people talking over it, by the shown name in the order they began."""
    return talked_over_record(participation, GUEST, room_id)[2]


def lines_of(participation, person, room_id):
    return participation.read_window(person, room_id).lines


@pytest.fixture
def recorded(member_hearing):
    return RecordedEnds(MemberHearingRecord(member_hearing))


@pytest.fixture
def hearing(recorded, hears):
    return Hearing(recorded, enabled=hears)


def hearers(member_hearing, room_id, seat):
    """The agents the record says hear the seat."""
    return {
        principal.sub for principal in member_hearing.sensing(PlaceRef(kind=CALL_KIND, id=room_id), seat, Sense.HEARING)
    }


async def open_hearing(participation, account, seat, *, holding=lambda agent: True, capture=None):
    """The sound session of the seat, opened as the route opens it: `holding` says which agents hold a token."""
    return await participation.open_hearing(account, seat, holding, capture)


@pytest_asyncio.fixture
async def dialed(link, participation):
    """A call of a host and a guest, with the guest's own agent dialed in."""
    host, guest = await host_and_guest(link)
    agent = await dial(participation, guest)
    return host, guest, agent


@pytest_asyncio.fixture(params=["the_sponsor", "a_seat_that_does_not_sponsor_the_agent"])
async def heard_seat(request, dialed):
    """The account and browser of a seat the dialed agent hears: its sponsor, which hears it by default, or the host,
    whose own switch is turned on."""
    host, guest, agent = dialed
    if request.param == "the_sponsor":
        return GUEST, guest
    await host.say(switch(agent.agent_id, on=True))
    return HOST, host


@pytest_asyncio.fixture
async def invitation_of(link, participation, listeners):
    """An agent with an account of its own, offered to the call of its owner (the host seat) and a member, who adds
    it; the result accepts the invitation."""
    owner, member = await owner_and_member_offered_the_agent(link, participation, listeners)

    async def add_by(adder_name):
        adder = {OWNER: owner, "guest": member}[adder_name]
        standing = await add_the_offered_agent(participation, adder)
        return owner, member, await participation.accept(AGENT, acceptance_of_standing(adder.room_id, standing), None)

    return add_by


@pytest_asyncio.fixture
async def invited_by_the_member(link, participation, listeners):
    """The member has added the owner's agent, and its invitation waits for the agent to accept."""
    owner, member = await owner_and_member_offered_the_agent(link, participation, listeners)
    return owner, member, await add_the_offered_agent(participation, member)


class TestTheDefault:
    async def test_call_284_the_seat_that_dialed_the_agent_in_starts_on_and_every_other_seat_is_told_off(
        self, link, participation
    ):
        """CALL-57, CALL-284: Every seat has the agent's hearing switch, and it starts on for the seat that dialed the
        agent in and off for every other seat."""
        host, guest = await host_and_guest(link)

        agent = await dial(participation, guest)

        assert (hearing_frames(guest), hearing_frames(host)) == ([(agent.agent_id, True)], [(agent.agent_id, False)])
        assert isinstance(await open_hearing(participation, GUEST, guest.peer_id), HearingHandle)
        assert await open_hearing(participation, HOST, host.peer_id) is HearingRefusal.NOBODY_HEARS

    @pytest.mark.parametrize(
        ("adder", "owner_on"),
        [
            pytest.param(OWNER, True, id="the_owner_who_added_it"),
            pytest.param("guest", False, id="a_member_who_added_it"),
        ],
    )
    async def test_call_284_the_switch_starts_on_for_the_seat_that_added_the_agent_and_off_for_the_other(
        self, invitation_of, participation, adder, owner_on
    ):
        """CALL-284: The switch starts on for the seat that sent the invitation and off for the other seat, whether
        that is the sponsor that accepted it or a member."""
        owner, member, agent = await invitation_of(adder)

        assert (hearing_frames(owner), hearing_frames(member)) == (
            [(agent.agent_id, owner_on)],
            [(agent.agent_id, not owner_on)],
        )
        assert [
            isinstance(await open_hearing(participation, person_named(name), seat.peer_id), HearingHandle)
            for name, seat in ((OWNER, owner), ("guest", member))
        ] == [owner_on, not owner_on]

    async def test_call_284_every_switch_starts_off_when_the_inviter_left_before_the_accept(
        self, participation, invited_by_the_member, recorded
    ):
        """CALL-284: When the seat that sent the invitation has left by the accept, every seat starts off, and nothing
        is recorded for the seat that went."""
        owner, member, standing = invited_by_the_member
        await member.drop(1000)

        agent = await participation.accept(AGENT, acceptance_of_standing(owner.room_id, standing), None)

        assert hearing_frames(owner) == [(agent.agent_id, False)]
        assert recorded.decisions == []
        assert await open_hearing(participation, person_named(OWNER), owner.peer_id) is HearingRefusal.NOBODY_HEARS

    async def test_call_284_an_inviter_parked_at_the_accept_starts_on_and_finds_its_switch_on_at_resume(
        self, participation, invited_by_the_member
    ):
        """CALL-284, CALL-388: A seat that sent the invitation and is parked at the accept is still in the call: its
        switch starts on, and its page is told at its resume."""
        owner, member, standing = invited_by_the_member
        await member.drop()

        agent = await participation.accept(AGENT, acceptance_of_standing(owner.room_id, standing), None)
        assert await open_hearing(participation, person_named("guest"), member.peer_id) is HearingRefusal.SEAT_AWAY
        await member.resume()
        await member.accept_resumption()

        assert hearing_frames(member) == [(agent.agent_id, True)]
        assert isinstance(await open_hearing(participation, person_named("guest"), member.peer_id), HearingHandle)

    @pytest.mark.parametrize("between", ["the_other_seat_presses", "the_calling_seat_leaves", "the_call_lapses"])
    async def test_call_284_the_switch_starts_on_only_at_the_seat_that_called_not_at_its_persons_other_seat(
        self, link, participation, wall_clock, invited_by_the_member, between
    ):
        """CALL-284: The person's other seat never starts on for the call their first seat made, and a call made again
        from the other seat, after the first one lapsed, starts on there."""
        owner, member, standing = invited_by_the_member
        second = await link.join("guest", owner.room_id)
        await let_reads_finish()
        match between:
            case "the_other_seat_presses":
                standing = await add_the_offered_agent(participation, second)
                starts = [(member, True), (second, False)]
            case "the_calling_seat_leaves":
                await member.drop(1000)
                starts = [(second, False)]
            case "the_call_lapses":
                wall_clock.step(INVITATION_SECONDS)
                standing = await add_the_offered_agent(participation, second)
                starts = [(member, False), (second, True)]

        agent = await participation.accept(AGENT, acceptance_of_standing(owner.room_id, standing), None)

        assert [hearing_frames(seat) for seat, _ in starts] == [[(agent.agent_id, on)] for _, on in starts]

    @pytest.mark.parametrize("adder", [OWNER, "guest"], ids=["the_sponsor", "another_member"])
    async def test_call_286_a_join_records_the_bringers_on_and_nothing_for_any_other_seat(
        self, invitation_of, recorded, adder
    ):
        """CALL-286, CALL-287: The default of a switch reaches the record as one decision, on, for the seat that
        brought the agent; no seat's off is recorded."""
        await invitation_of(adder)

        assert recorded.decisions == [True]


class TestEverySeatsSwitch:
    async def test_call_285_a_seat_that_does_not_sponsor_the_agent_sets_its_own_switch_and_is_answered_alone(
        self, participation, dialed
    ):
        """CALL-57, CALL-285: A seat's hearing frame sets that seat's own switch, and the answer goes to that seat
        alone."""
        host, guest, agent = dialed

        await host.say(switch(agent.agent_id, on=True))

        assert (hearing_frames(host), hearing_frames(guest)) == (
            [(agent.agent_id, False), (agent.agent_id, True)],
            [(agent.agent_id, True)],
        )
        assert isinstance(await open_hearing(participation, HOST, host.peer_id), HearingHandle)

    async def test_call_285_a_repeated_on_keeps_the_first_time(self, participation, scheduler, dialed):
        """CALL-285: A seat that turns its switch on again keeps the moment of the first on, so a sentence begun
        between the two is heard."""
        host, _guest, agent = dialed
        scheduler.skip(10)
        await host.say(switch(agent.agent_id, on=True))
        scheduler.skip(10)
        await host.say(switch(agent.agent_id, on=True))

        await heard(participation, host.peer_id, "began between the two", began_at=15.0)

        assert [line.text for line in lines_of(participation, GUEST, room_of(host))] == ["began between the two"]

    async def test_call_287_288_a_sentence_reaches_only_the_agents_its_seat_allowed(self, participation, link):
        """CALL-287: Each seat allows its own agent, and a sentence reaches only the agent whose switch for that seat
        is on."""
        host, guest = await host_and_guest(link)
        by_guest = await dial(participation, guest)
        by_host = await dial(participation, host)
        await host.say(switch(by_guest.agent_id, on=True))
        await guest.say(switch(by_host.agent_id, on=True))
        await guest.say(switch(by_guest.agent_id, on=False))

        await heard(participation, host.peer_id, "from the host", began_at=0.0)
        await heard(participation, guest.peer_id, "from the guest", began_at=0.0)

        assert [[line.text for line in lines_of(participation, person, room_of(host))] for person in (GUEST, HOST)] == [
            ["from the host"],
            ["from the host", "from the guest"],
        ]

    async def test_call_387_a_seat_that_joins_later_is_told_off_for_each_joined_agent(self, link, dialed):
        """CALL-387, CALL-388: A seat that joins later, a second tab of the bringer's account included, is told off
        for each joined agent."""
        host, guest, agent = dialed

        second_tab = await link.join("guest", room_of(host))
        late = await link.join("late", room_of(host))

        assert hearing_frames(second_tab) == [(agent.agent_id, False)]
        assert hearing_frames(late) == [(agent.agent_id, False)]
        assert hearing_frames(guest) == [(agent.agent_id, True)]

    async def test_call_388_a_person_who_rejoins_is_a_new_seat_and_starts_off(self, link, dialed):
        """CALL-388: A seat that left for good and joins again is a new seat; its switch starts off."""
        host, guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))
        await host.drop(1000)

        rejoined = await link.join("host", guest.room_id)

        assert hearing_frames(rejoined) == [(agent.agent_id, False)]

    async def test_call_388_a_non_sponsor_seat_that_parks_and_resumes_keeps_its_switch(self, participation, dialed):
        """CALL-388: A parked seat is no end: after its resume its switch is still on."""
        host, _guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))

        await host.drop()
        await host.resume()
        await host.accept_resumption()

        assert isinstance(await open_hearing(participation, HOST, host.peer_id), HearingHandle)

    async def test_call_388_a_re_added_agent_starts_on_for_its_new_bringer_alone(self, participation, dialed):
        """CALL-388: An agent that left and joins again starts as CALL-284 says, whatever the seats chose before."""
        host, guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))
        await participation.leave(GUEST, room_of(host))

        again = await dial(participation, guest)

        assert (again.agent_id != agent.agent_id, hearing_frames(guest)[-1], hearing_frames(host)[-1]) == (
            True,
            (again.agent_id, True),
            (again.agent_id, False),
        )

    async def test_call_389_switching_off_deletes_nothing_already_heard(self, participation, dialed):
        """CALL-389: A seat that turns its switch off is heard no more from then on; what the agent heard stays."""
        host, _guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))
        await heard(participation, host.peer_id, "before", began_at=0.0)

        await host.say(switch(agent.agent_id, on=False))
        await heard(participation, host.peer_id, "after", began_at=0.0)

        assert [line.text for line in lines_of(participation, GUEST, room_of(host))] == ["before"]

    async def test_call_389_no_seat_is_sent_the_text_an_agent_heard(self, participation, dialed):
        """CALL-389: A heard sentence reaches no browser, whoever spoke it."""
        host, guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))

        await heard(participation, host.peer_id, "a secret sentence", began_at=0.0)

        assert all("a secret sentence" not in "".join(map(str, sent_frames(browser))) for browser in (host, guest))

    async def test_call_105_a_seat_that_does_not_sponsor_the_agent_takes_its_own_partial_away_by_its_switch(
        self, participation, hops, call
    ):
        """CALL-57, CALL-105: A seat's words go with its turn when it switches the agent's hearing off, whoever
        sponsors the agent, and another seat's turn is not touched."""
        host, guest, mozart, _ = call
        room_id = room_of(host)
        await host.say(switch(mozart.agent_id, on=True))
        await speak(participation, room_id=room_id, render=LONG)
        for seat, words in ((guest, "from the guest"), (host, "from the host")):
            await talks_over(participation, hops, room_id, seat.peer_id)
            participation.speech.words_heard(room_id, seat.peer_id, words)
        before = partial_words(participation, room_id)

        await host.say(switch(mozart.agent_id, on=False))

        assert (before, partial_words(participation, room_id)) == (
            [("guest", "from the guest"), ("host", "from the host")],
            [("guest", "from the guest")],
        )


class TestTheEarMark:
    async def test_call_359_at_an_agents_join_every_seat_is_told_only_the_heard_seats_and_agent_ids(
        self, invitation_of
    ):
        """CALL-361: Every seat is told each heard seat with the ids of the agents that hear it, and no token, sound or
        text."""
        owner, member, agent = await invitation_of(OWNER)

        marked = [{"seat": owner.peer_id, "agent_ids": [agent.agent_id], "not_hearing": None}]
        assert [
            [
                {key: value for key, value in frame.items() if key != "seq"}
                for frame in browser.frames(ParticipationSignal.HEARD_SEATS)
            ]
            for browser in (owner, member)
        ] == [[{"type": "heard_seats", "seats": marked}]] * 2

    async def test_call_359_an_agent_another_member_added_marks_only_the_adding_members_seat(self, invitation_of):
        """CALL-360, CALL-284: An agent marks the seat that brought it and no seat whose switch starts off."""
        owner, member, agent = await invitation_of("guest")

        marked = [{"seat": member.peer_id, "agent_ids": [agent.agent_id], "not_hearing": None}]
        assert (newest_seats(owner), newest_seats(member)) == (marked, marked)

    async def test_call_359_a_parked_seat_is_marked_by_nobody_until_it_resumes(self, link, invitation_of):
        """CALL-362: The mark goes with the seat's park and comes back with its resume."""
        owner, member, agent = await invitation_of(OWNER)
        known = asyncio.all_tasks()

        await owner.drop()
        await announced_since(known)

        parked = heard_seats(member)[-1]
        known = asyncio.all_tasks()
        await owner.resume()
        await owner.accept_resumption()
        await announced_since(known | set(link.tasks.values()))
        assert (parked, heard_seats(member)[-1]) == (
            [],
            [{"seat": owner.peer_id, "agent_ids": [agent.agent_id], "not_hearing": None}],
        )

    async def test_call_359_another_seat_of_the_same_account_carries_no_mark(self, link, invitation_of):
        """CALL-360: The record is the seat's, so the account's other seat is never marked."""
        owner, _member, agent = await invitation_of(OWNER)

        other = await link.join(OWNER, owner.room_id)

        assert heard_seats(other)[-1] == [{"seat": owner.peer_id, "agent_ids": [agent.agent_id], "not_hearing": None}]

    @pytest.mark.parametrize("on", [False, True], ids=["off", "back_on"])
    async def test_call_359_the_sponsors_switch_takes_the_mark_from_every_seat_and_gives_it_back(
        self, invitation_of, on
    ):
        """CALL-362: A mark goes at once with the switch off and comes back with it on."""
        owner, member, agent = await invitation_of(OWNER)
        await owner.say(switch(agent.agent_id, on=False))

        await owner.say(switch(agent.agent_id, on=on))

        expected = [{"seat": owner.peer_id, "agent_ids": [agent.agent_id], "not_hearing": None}] if on else []
        assert (heard_seats(member)[-2:], heard_seats(owner)[-1]) == ([[], expected], expected)


def _logged_with_the_errors_type_alone(logs, event, message):
    [failure] = logs.events(event)
    return (failure["error_type"], "exception" in failure, message in str(failure))


async def test_a_failed_telling_of_the_marks_is_logged_with_the_errors_type_alone(
    redis_server, participation, invitation_of
):
    """The call store the telling reads the room from is unreachable: the failure is logged by its type, and the report
    that started the telling is not interrupted."""
    owner, _member, _agent = await invitation_of(OWNER)
    handle = await _opened_for(participation, owner)
    redis_server.connected = False
    client = redis_client(redis_server)
    with pytest.raises(RedisConnectionError) as refusal:
        await client.get("any")

    with captured("hopin") as logs:
        await reported(participation.hop_failed, handle, HearingFailure.FAILED)

    assert _logged_with_the_errors_type_alone(logs, "ear_marks.failed", str(refusal.value)) == (
        "ConnectionError",
        False,
        False,
    )


async def test_a_failed_telling_of_the_offers_after_a_seat_change_is_logged_with_the_errors_type_alone(
    dialed, monkeypatch
):
    _host, guest, _agent = dialed

    def fail(*_args, **_kwargs):
        raise RuntimeError("the failure carries the record")

    monkeypatch.setattr(Offers, "send", fail)
    known = asyncio.all_tasks()
    with captured("hopin") as logs:
        await guest.drop()
        await announced_since(known)

    assert _logged_with_the_errors_type_alone(logs, OFFERS_FAILED_EVENT, "the failure carries the record") == (
        "RuntimeError",
        False,
        False,
    )


class TestTheSwitch:
    @pytest.mark.parametrize("on", [False, True], ids=["off", "back_on"])
    async def test_call_57_the_sponsor_switches_the_agent_and_is_answered_with_the_record(
        self, participation, dialed, on
    ):
        """CALL-285: A switch frame from the sponsor sets the switch and is answered with the server's record."""
        _host, guest, agent = dialed
        await guest.say(switch(agent.agent_id, on=False))

        await guest.say(switch(agent.agent_id, on=on))

        assert hearing_frames(guest)[1:] == [(agent.agent_id, False), (agent.agent_id, on)]
        assert isinstance(await open_hearing(participation, GUEST, guest.peer_id), HearingHandle) is on

    async def test_call_57_pausing_the_agent_does_not_end_hearing_but_ends_the_sound_of_the_parked_seat(
        self, participation, dialed
    ):
        """CALL-290, CALL-293: A parked seat is not an end: its sound ends, its switch stays, and it hears on after a
        resume."""
        _host, guest, _agent = dialed
        handle = await open_hearing(participation, GUEST, guest.peer_id)

        await guest.drop()

        assert handle.ended.is_set()
        assert await open_hearing(participation, GUEST, guest.peer_id) is HearingRefusal.SEAT_AWAY
        await guest.resume()
        await guest.accept_resumption()
        assert isinstance(await open_hearing(participation, GUEST, guest.peer_id), HearingHandle)


@pytest_asyncio.fixture
async def both(participation, invitation_of):
    """An owner's seat with two joined agents it sponsors, both hearing it: the added agent and the owner's own."""
    owner, _member, added = await invitation_of(OWNER)
    own = await dial(participation, owner)
    return owner, added, own


@pytest_asyncio.fixture
async def served(participation, both):
    """The sound session of the owner's seat, served by the added agent, which holds the token."""
    owner, added, _own = both
    return await open_hearing(
        participation, person_named(OWNER), owner.peer_id, holding=lambda agent: agent == added.person
    )


async def _switched_off(_participation, owner, agent):
    await owner.say(switch(agent.agent_id, on=False))


async def _left(participation, owner, agent):
    await participation.leave(agent.person, owner.room_id)


AN_AGENT_ENDS_HEARING = pytest.mark.parametrize("stops_hearing", [_switched_off, _left], ids=["switch_off", "leave"])


async def reported(report, *arguments):
    """Report a hop's end or opening to participation and wait for the telling of the seats that follows it, which
    runs in a task the report starts."""
    known = asyncio.all_tasks()
    report(*arguments)
    await announced_since(known)


async def advanced(scheduler, seconds):
    """Move the clock on and wait for the tellings the deadlines that fell due started."""
    known = asyncio.all_tasks()
    await scheduler.advance(seconds)
    await announced_since(known)


def newest_seats(browser):
    return heard_seats(browser)[-1]


def a_seat(owner, agents, state):
    return {"seat": owner.peer_id, "agent_ids": [agent.agent_id for agent in agents], "not_hearing": state}


async def _persons_own_agent_alone(link, participation, invitation_of):
    host, guest = await host_and_guest(link)
    agent = await dial(participation, guest)
    return (host, guest), guest, [agent]


async def _beside_an_own_account_agent(link, participation, invitation_of):
    owner, member, added = await invitation_of(OWNER)
    return (owner, member), owner, [added, await dial(participation, owner)]


async def _opened_for(participation, owner, capture=None):
    return await open_hearing(participation, person_named(OWNER), owner.peer_id, capture=capture)


async def _replaced_by_a_newer_hop(participation, owner, _handle):
    await _opened_for(participation, owner)


async def _ended_with_its_session(_participation, _owner, handle):
    handle.ended.set()


async def _failed_hop(participation, owner):
    await reported(participation.hop_failed, await _opened_for(participation, owner), HearingFailure.FAILED)


async def _reported_closed(_participation, owner):
    await owner.say(capture_closed(closed=True))


async def _switched_on(_participation, _listeners, owner, agent):
    await owner.say(switch(agent.agent_id, on=True))
    return agent


async def _lease_ran_out(_participation, scheduler, _owner, _agent):
    await scheduler.advance(LEASE_SECONDS)


async def _switched_off_in_time(participation, _scheduler, owner, agent):
    await _switched_off(participation, owner, agent)


async def _left_in_time(participation, _scheduler, owner, agent):
    await _left(participation, owner, agent)


async def _added_again(participation, listeners, owner, _agent):
    """The owner adds the agent anew, which calls and listens again, and the agent accepts."""
    return await join_as_offered(participation, listeners, owner)


class TestNotHearing:
    """A seat's hop that ends not heard, on an agent with an account of its own: a person's own agent would show the
    derived state of CALL-374 and hide the recorded one."""

    @pytest.mark.parametrize(
        "adder",
        [OWNER, "guest"],
        ids=["the_sponsor", "a_seat_that_does_not_sponsor_the_agent"],
    )
    @pytest.mark.parametrize(
        ("report", "state"),
        [
            (HearingFailure.FAILED, HearingFailure.FAILED),
            (HearingFailure.NO_ACCESS, HearingFailure.NO_ACCESS),
            (ServiceBusy(2), HearingFailure.BUSY),
        ],
        ids=["failed", "no_access", "busy"],
    )
    async def test_call_371_a_seat_not_heard_is_told_to_every_seat_with_only_its_state_token(
        self, participation, invitation_of, adder, report, state
    ):
        """CALL-368, CALL-371, CALL-372: Every seat is told the seat's state as one closed token, and no token, sound
        or text, whether or not the agent is the seat's sponsor."""
        owner, member, agent = await invitation_of(adder)
        seat = {OWNER: owner, "guest": member}[adder]
        handle = await open_hearing(participation, person_named(adder), seat.peer_id)

        await reported(participation.hop_failed, handle, report)

        assert [
            {key: value for key, value in browser.frames(ParticipationSignal.HEARD_SEATS)[-1].items() if key != "seq"}
            for browser in (owner, member)
        ] == [{"type": "heard_seats", "seats": [a_seat(seat, [agent], state)]}] * 2

    async def test_call_372_a_busy_seat_clears_at_its_retry_after_and_not_before(
        self, scheduler, participation, invitation_of
    ):
        """CALL-372: The state `busy` clears at the service's Retry-After; a new busy starts a new wait."""
        owner, member, agent = await invitation_of(OWNER)
        first = await _opened_for(participation, owner)
        await reported(participation.hop_failed, first, ServiceBusy(2))
        await advanced(scheduler, 1)
        assert newest_seats(owner) == [a_seat(owner, [agent], HearingFailure.BUSY)]

        second = await _opened_for(participation, owner)
        await reported(participation.hop_failed, second, ServiceBusy(2))
        await advanced(scheduler, 1.5)
        assert newest_seats(member) == [a_seat(owner, [agent], HearingFailure.BUSY)]

        await advanced(scheduler, 1)
        cleared = [newest_seats(owner), newest_seats(member)]
        assert cleared == [[a_seat(owner, [agent], None)]] * 2

    @pytest.mark.parametrize(
        "no_longer_current", [_replaced_by_a_newer_hop, _ended_with_its_session], ids=["replaced", "session_ended"]
    )
    async def test_call_375_a_hop_no_longer_current_changes_nothing(
        self, participation, invitation_of, no_longer_current
    ):
        """CALL-375: Only the seat's current hop counts: not one a newer hop replaced, nor one whose session ended."""
        owner, member, _agent = await invitation_of(OWNER)
        handle = await _opened_for(participation, owner)
        await no_longer_current(participation, owner, handle)
        told = (heard_seats(owner), heard_seats(member))

        await reported(participation.hop_failed, handle, HearingFailure.FAILED)

        after = (heard_seats(owner), heard_seats(member))
        assert after == told

    async def test_call_373_a_state_stands_until_the_seats_next_hop_opens(self, participation, invitation_of):
        """CALL-373: A hop refused at the token check leaves a state standing, as `no_access`; the next hop that passes
        the check clears it."""
        owner, _member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner), HearingFailure.FAILED)
        told = len(heard_seats(owner))

        await reported(participation.hop_failed, await _opened_for(participation, owner), HearingFailure.NO_ACCESS)
        refused = heard_seats(owner)[told:]
        await reported(participation.hop_opened, await _opened_for(participation, owner))

        assert [seats[0]["not_hearing"] for seats in refused] == [HearingFailure.NO_ACCESS]
        assert newest_seats(owner) == [a_seat(owner, [agent], None)]

    async def test_call_373_a_parked_seat_keeps_its_state_and_its_wait(
        self, scheduler, link, participation, invitation_of
    ):
        """CALL-373: A park keeps the seat's state and its wait: the state is told again at the resume and clears at the
        Retry-After."""
        owner, member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner), ServiceBusy(5))
        known = asyncio.all_tasks()
        await owner.drop()
        await announced_since(known)

        known = asyncio.all_tasks()
        await owner.resume()
        await owner.accept_resumption()
        await announced_since(known | set(link.tasks.values()))
        resumed = newest_seats(member)
        await advanced(scheduler, 5)

        assert (resumed, newest_seats(member)) == (
            [a_seat(owner, [agent], HearingFailure.BUSY)],
            [a_seat(owner, [agent], None)],
        )

    @pytest.mark.parametrize(
        "ends", [leave_by_the_sponsor, end_by_the_host, shut_down], ids=["leave", "end", "shutdown"]
    )
    async def test_call_373_the_seats_leave_and_the_calls_end_drop_the_state_and_its_wait(
        self, scheduler, participation, invitation_of, ends
    ):
        """CALL-373: The seat's leave and the call's end drop the state and its wait."""
        owner, _member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner), ServiceBusy(41))
        assert [timer for timer in scheduler.pending_timers() if timer.delay == 41] != []

        await ends(participation, owner, owner, agent)

        assert [timer for timer in scheduler.pending_timers() if timer.delay == 41] == []

    async def test_call_369_an_earlier_busys_wait_never_clears_a_later_state(
        self, scheduler, participation, invitation_of
    ):
        """CALL-369: A hop's end other than busy replaces a busy state, and the wait of that busy never clears it."""
        owner, _member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner), ServiceBusy(2))
        await reported(participation.hop_failed, await _opened_for(participation, owner), HearingFailure.NO_ACCESS)
        told = len(heard_seats(owner))

        await advanced(scheduler, 3)

        assert (len(heard_seats(owner)), newest_seats(owner)) == (
            told,
            [a_seat(owner, [agent], HearingFailure.NO_ACCESS)],
        )

    @pytest.mark.parametrize(
        "adder",
        [OWNER, "guest"],
        ids=["the_sponsor", "a_seat_that_does_not_sponsor_the_agent"],
    )
    async def test_call_381_a_seat_whose_page_leaves_its_capture_closed_is_told_failed_to_every_seat_until_it_streams(
        self, invitation_of, adder
    ):
        """CALL-381: The seat's marks show `failed` in every seat after its page reports the capture closed, and
        plain after it reports a capture that streams."""
        owner, member, agent = await invitation_of(adder)
        seat = {OWNER: owner, "guest": member}[adder]

        await seat.say(capture_closed(closed=True))
        closed = [newest_seats(browser) for browser in (owner, member)]
        await seat.say(capture_closed(closed=False))

        assert closed == [[a_seat(seat, [agent], HearingFailure.FAILED)]] * 2
        assert [newest_seats(browser) for browser in (owner, member)] == [[a_seat(seat, [agent], None)]] * 2

    async def test_call_381_a_repeated_report_tells_no_seat_again(self, invitation_of):
        """CALL-381: A seat is told again only when its shown state changes."""
        owner, member, _agent = await invitation_of(OWNER)
        await owner.say(capture_closed(closed=True))
        told = (len(heard_seats(owner)), len(heard_seats(member)))

        await owner.say(capture_closed(closed=True))
        await owner.say(capture_closed(closed=False))
        await owner.say(capture_closed(closed=False))

        assert (len(heard_seats(owner)), len(heard_seats(member))) == (told[0] + 1, told[1] + 1)

    async def test_call_382_a_state_the_hop_left_shows_before_the_report_and_the_hops_opening_leaves_the_report(
        self, participation, invitation_of
    ):
        """CALL-382: The state the server recorded for the seat shows before the page's report; a hop that opens
        drops the state and never the report."""
        owner, member, agent = await invitation_of(OWNER)
        await owner.say(capture_closed(closed=True))
        await reported(participation.hop_failed, await _opened_for(participation, owner), HearingFailure.NO_ACCESS)
        recorded_state = newest_seats(member)

        await reported(participation.hop_opened, await _opened_for(participation, owner))

        assert recorded_state == [a_seat(owner, [agent], HearingFailure.NO_ACCESS)]
        assert newest_seats(member) == [a_seat(owner, [agent], HearingFailure.FAILED)]

    @pytest.mark.parametrize(
        ("reports_before", "reports_during_the_wait", "after_the_wait"),
        [(True, False, None), (True, True, HearingFailure.FAILED), (False, True, HearingFailure.FAILED)],
        ids=["an_earlier_report_is_dropped", "a_report_after_the_refusal_shows", "a_first_report_in_the_wait_shows"],
    )
    async def test_call_372_381_a_busy_refusal_drops_an_earlier_report_and_keeps_a_later_one(
        self, scheduler, participation, invitation_of, reports_before, reports_during_the_wait, after_the_wait
    ):
        """CALL-372, CALL-381, CALL-382: A busy refusal drops the report the seat's page made before it, so the seat
        shows heard again at the Retry-After; a report made after the refusal shows only once the wait is over."""
        owner, member, agent = await invitation_of(OWNER)
        if reports_before:
            await owner.say(capture_closed(closed=True))
        await reported(participation.hop_failed, await _opened_for(participation, owner), ServiceBusy(5))
        refused = newest_seats(member)
        if reports_during_the_wait:
            await owner.say(capture_closed(closed=True))
        during_the_wait = [refused, newest_seats(member)]

        await advanced(scheduler, 5)

        assert during_the_wait == [[a_seat(owner, [agent], HearingFailure.BUSY)]] * 2
        assert [newest_seats(browser) for browser in (owner, member)] == [[a_seat(owner, [agent], after_the_wait)]] * 2

    @pytest.mark.parametrize(
        ("reported_capture", "before_the_refusal", "after_the_wait"),
        [
            (1, True, None),
            (2, True, HearingFailure.FAILED),
            (3, True, HearingFailure.FAILED),
            (1, False, None),
            (3, False, HearingFailure.FAILED),
        ],
        ids=[
            "an_older_captures_report_before_it_is_dropped",
            "the_refused_captures_own_report_before_it_stands",
            "a_newer_captures_report_before_it_stands",
            "an_older_captures_report_after_it_is_dropped",
            "a_newer_captures_report_after_it_shows_once_the_wait_is_over",
        ],
    )
    async def test_call_474_a_busy_refusal_drops_only_the_report_of_an_older_capture(
        self, scheduler, participation, invitation_of, reported_capture, before_the_refusal, after_the_wait
    ):
        """CALL-372, CALL-474: The seat's second capture is refused busy; only the report of a capture older than it
        says nothing."""
        owner, member, agent = await invitation_of(OWNER)
        report = capture_closed(closed=True, capture=reported_capture)
        if before_the_refusal:
            await owner.say(report)
        await reported(participation.hop_failed, await _opened_for(participation, owner, 2), ServiceBusy(5))
        if not before_the_refusal:
            await owner.say(report)
        during_the_wait = newest_seats(member)

        await advanced(scheduler, 5)

        assert during_the_wait == [a_seat(owner, [agent], HearingFailure.BUSY)]
        assert newest_seats(member) == [a_seat(owner, [agent], after_the_wait)]

    @pytest.mark.parametrize("report_first", [True, False], ids=["report_then_opening", "opening_then_report"])
    async def test_call_475_a_capture_that_fails_after_its_hop_opened_leaves_the_busy_standing_until_its_wait_is_over(
        self, scheduler, participation, invitation_of, report_first
    ):
        """CALL-372, CALL-475: A newer capture's hop clears the busy look, and the page's report that this very capture
        stays closed brings it back, whichever reaches the server first."""
        owner, member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner, 1), ServiceBusy(5))
        report = capture_closed(closed=True, capture=2)
        if report_first:
            await owner.say(report)
        await reported(participation.hop_opened, await _opened_for(participation, owner, 2))
        if not report_first:
            await owner.say(report)
        during_the_wait = newest_seats(member)

        await advanced(scheduler, 5)

        assert during_the_wait == [a_seat(owner, [agent], HearingFailure.BUSY)]
        assert newest_seats(member) == [a_seat(owner, [agent], HearingFailure.FAILED)]

    async def test_call_475_a_newer_captures_opening_hop_clears_the_busy_look(self, participation, invitation_of):
        """CALL-475: With no report of it, the hop of a newer capture ends the busy look."""
        owner, member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner, 1), ServiceBusy(5))

        await reported(participation.hop_opened, await _opened_for(participation, owner, 2))

        assert newest_seats(member) == [a_seat(owner, [agent], None)]

    async def test_call_381_475_an_older_captures_report_shows_once_a_newer_hop_ends_the_busy_look(
        self, participation, invitation_of
    ):
        """CALL-381, CALL-475: A report the page has not taken back still shows after a newer hop ends the busy look."""
        owner, member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner, 1), ServiceBusy(5))
        await owner.say(capture_closed(closed=True, capture=2))

        await reported(participation.hop_opened, await _opened_for(participation, owner, 3))

        assert newest_seats(member) == [a_seat(owner, [agent], HearingFailure.FAILED)]

    async def test_call_382_374_the_derived_no_access_shows_before_the_report(self, link, participation, invitation_of):
        """CALL-374, CALL-382: A seat only persons' own agents hear shows `no_access` whatever its page reports."""
        watchers, guest, agents = await _persons_own_agent_alone(link, participation, invitation_of)

        await guest.say(capture_closed(closed=True))

        assert [newest_seats(watcher) for watcher in watchers] == [
            [a_seat(guest, agents, HearingFailure.NO_ACCESS)]
        ] * 2

    async def test_call_382_a_parked_seat_keeps_its_report(self, link, participation, invitation_of):
        """CALL-382: A park keeps the report, which every seat is told again at the resume."""
        owner, member, agent = await invitation_of(OWNER)
        await owner.say(capture_closed(closed=True))
        known = asyncio.all_tasks()
        await owner.drop()
        await announced_since(known)

        known = asyncio.all_tasks()
        await owner.resume()
        await owner.accept_resumption()
        await announced_since(known | set(link.tasks.values()))

        assert newest_seats(member) == [a_seat(owner, [agent], HearingFailure.FAILED)]

    async def test_call_383_a_report_from_a_seat_nobody_hears_is_dropped_and_the_seat_starts_clean_once_heard(
        self, invitation_of
    ):
        """CALL-383: The server keeps a report only while an agent hears the reporting seat, and a seat that gets its
        first hearer later starts with none."""
        owner, member, agent = await invitation_of(OWNER)
        told = (heard_seats(owner), heard_seats(member))

        await member.say(capture_closed(closed=True))
        dropped = (heard_seats(owner), heard_seats(member))
        await member.say(switch(agent.agent_id, on=True))

        assert dropped == told
        assert newest_seats(owner) == [a_seat(owner, [agent], None), a_seat(member, [agent], None)]

    async def test_call_383_a_report_changes_only_the_seat_that_sent_it(self, invitation_of):
        """CALL-383: A seat's report is its own: no other seat's marks change."""
        owner, member, agent = await invitation_of(OWNER)
        await member.say(switch(agent.agent_id, on=True))

        await member.say(capture_closed(closed=True))

        assert [newest_seats(browser) for browser in (owner, member)] == [
            [a_seat(owner, [agent], None), a_seat(member, [agent], HearingFailure.FAILED)]
        ] * 2

    async def test_call_375_a_hop_whose_session_ends_before_its_turn_runs_changes_nothing(
        self, participation, invitation_of
    ):
        """CALL-375: The seat's current hop counts when the write is made, not when the hop reported its end."""
        owner, member, _agent = await invitation_of(OWNER)
        handle = await _opened_for(participation, owner)
        told = (heard_seats(owner), heard_seats(member))

        known = asyncio.all_tasks()
        participation.hop_failed(handle, HearingFailure.FAILED)
        handle.ended.set()
        await announced_since(known)

        after = (heard_seats(owner), heard_seats(member))
        assert after == told

    async def test_call_375_a_hop_that_opens_after_its_session_ended_leaves_the_state_standing(
        self, participation, invitation_of
    ):
        """CALL-375: An opening of a hop that is no longer the seat's current one drops no state."""
        owner, _member, agent = await invitation_of(OWNER)
        await _failed_hop(participation, owner)
        handle = await _opened_for(participation, owner)

        known = asyncio.all_tasks()
        participation.hop_opened(handle)
        handle.ended.set()
        await announced_since(known)

        assert newest_seats(owner) == [a_seat(owner, [agent], HearingFailure.FAILED)]

    async def test_call_373_a_second_hearer_of_the_seat_leaves_the_state_standing(self, participation, invitation_of):
        """CALL-373: A state stands until nobody hears the seat, so an agent that joins while another one hears the seat
        brings no clean start."""
        owner, _member, added = await invitation_of(OWNER)
        await _failed_hop(participation, owner)

        own = await dial(participation, owner)

        assert newest_seats(owner) == [a_seat(owner, [added, own], HearingFailure.FAILED)]

    async def test_call_372_a_busy_wait_that_falls_due_after_its_seat_left_does_nothing(
        self, scheduler, deadlines, dialed
    ):
        """CALL-372, CALL-373: A wait that reaches a seat that has left changes and tells nothing."""
        host, guest, _agent = dialed
        await guest.drop(1000)
        told = heard_seats(host)

        deadlines.set(DeadlineKind.HEARING_BUSY, guest.peer_id, 1)
        await advanced(scheduler, 1)

        assert heard_seats(host) == told

    @pytest.mark.parametrize(
        "leaves_behind",
        [
            pytest.param(_failed_hop, id="a_failed_hop"),
            pytest.param(_reported_closed, id="a_report"),
        ],
    )
    @pytest.mark.parametrize(
        ("loses_its_hearer", "regains_a_hearer"),
        [
            pytest.param(_switched_off_in_time, _switched_on, id="switch_off_then_switch_on"),
            pytest.param(_left_in_time, _added_again, id="leave_then_a_join"),
            pytest.param(_lease_ran_out, _added_again, id="lease_end_then_a_join"),
        ],
    )
    async def test_call_373_a_seat_that_gets_a_hearer_again_meets_neither_the_state_nor_the_report_it_left(
        self, participation, scheduler, listeners, invitation_of, leaves_behind, loses_its_hearer, regains_a_hearer
    ):
        """CALL-373: A state or report stands until nobody hears the seat: its first hearer after that finds none,
        whether it comes by a switch or by an agent's join."""
        owner, member, agent = await invitation_of(OWNER)
        await leaves_behind(participation, owner)
        await loses_its_hearer(participation, scheduler, owner, agent)

        returned = await regains_a_hearer(participation, listeners, owner, agent)

        assert [newest_seats(browser) for browser in (owner, member)] == [[a_seat(owner, [returned], None)]] * 2

    async def test_call_372_a_busy_whose_telling_breaks_a_seats_write_still_clears_at_its_retry_after(
        self, scheduler, participation, invitation_of
    ):
        """CALL-372: The wait is set with the busy it clears, so a seat's write that breaks while the busy is told
        leaves the wait standing."""
        owner, member, agent = await invitation_of(OWNER)
        handle = await _opened_for(participation, owner)

        send_text = member.socket.send_text
        broken = []

        async def write_that_breaks_once(text):
            if not broken:
                broken.append(text)
                raise RuntimeError("a write that broke")
            await send_text(text)

        member.socket.send_text = write_that_breaks_once
        with captured("hopin"):
            await reported(participation.hop_failed, handle, ServiceBusy(2))
        await advanced(scheduler, 2)

        assert newest_seats(owner) == [a_seat(owner, [agent], None)]

    async def test_call_372_an_older_wait_leaves_a_newer_busy_until_its_own_retry_after(
        self, scheduler, participation, invitation_of
    ):
        """CALL-372: A busy clears at the time its own Retry-After names, whichever wait finds it."""
        owner, _member, agent = await invitation_of(OWNER)
        await reported(participation.hop_failed, await _opened_for(participation, owner), ServiceBusy(2))
        newer = await _opened_for(participation, owner)
        known = asyncio.all_tasks()
        participation.hop_opened(newer)
        participation.hop_failed(newer, ServiceBusy(5))
        await scheduler.advance(2)
        await announced_since(known)
        shown_at_the_older_end = newest_seats(owner)

        await advanced(scheduler, 4)
        shown_before_its_own = newest_seats(owner)
        await advanced(scheduler, 1)

        busy = [a_seat(owner, [agent], HearingFailure.BUSY)]
        assert (shown_at_the_older_end, shown_before_its_own) == (busy, busy)
        assert newest_seats(owner) == [a_seat(owner, [agent], None)]

    @pytest.mark.parametrize(
        ("arrangement", "state"),
        [
            pytest.param(_persons_own_agent_alone, HearingFailure.NO_ACCESS, id="a_persons_own_agent_alone"),
            pytest.param(_beside_an_own_account_agent, None, id="beside_an_own_account_agent"),
        ],
    )
    async def test_call_374_a_seat_heard_only_by_agents_without_an_account_shows_no_access_before_any_hop(
        self, link, participation, invitation_of, arrangement, state
    ):
        """CALL-374: A seat only persons' own agents hear shows `no_access` from the start; one an agent with an account
        of its own also hears does not."""
        watchers, owner, agents = await arrangement(link, participation, invitation_of)

        assert [newest_seats(watcher) for watcher in watchers] == [[a_seat(owner, agents, state)]] * 2

    async def test_call_374_the_derived_no_access_wins_over_a_state_the_seats_hops_left(
        self, participation, invitation_of
    ):
        """CALL-374: The seat's frame names one state, and the one derived from the agents that hear it wins."""
        owner, member, added = await invitation_of(OWNER)
        own = await dial(participation, owner)
        served = await open_hearing(
            participation, person_named(OWNER), owner.peer_id, holding=lambda agent: agent == added.person
        )
        await reported(participation.hop_failed, served, ServiceBusy(2))
        assert newest_seats(owner) == [a_seat(owner, [added, own], HearingFailure.BUSY)]

        await owner.say(switch(added.agent_id, on=False))

        assert [newest_seats(browser) for browser in (owner, member)] == [
            [a_seat(owner, [own], HearingFailure.NO_ACCESS)]
        ] * 2


class TestTwoAgentsOfOneSponsor:
    async def test_call_57_a_sentence_reaches_each_agent_whose_switch_is_on(self, participation, both):
        """CALL-288: With both switches on, a heard sentence joins the window of each agent."""
        owner, added, own = both

        await heard(participation, owner.peer_id, "to both", began_at=0.0)

        assert [
            [line.text for line in lines_of(participation, agent.person, owner.room_id)] for agent in (added, own)
        ] == [["to both"], ["to both"]]

    async def test_call_57_a_sentence_reaches_only_the_agent_whose_switch_stays_on(self, participation, both):
        """CALL-287: Turning one switch off stops that agent hearing and leaves the other."""
        owner, added, own = both
        await owner.say(switch(own.agent_id, on=False))

        await heard(participation, owner.peer_id, "to one", began_at=0.0)

        assert [
            [line.text for line in lines_of(participation, agent.person, owner.room_id)] for agent in (added, own)
        ] == [["to one"], []]

    async def test_call_57_the_handle_is_served_by_an_agent_holding_a_token(self, participation, both):
        """CALL-58: The sound session names one hearing agent, the one that holds a token."""
        owner, added, own = both

        handles = [
            await open_hearing(
                participation, person_named(OWNER), owner.peer_id, holding=lambda agent, held=held: agent == held
            )
            for held in (added.person, own.person)
        ]

        assert [handle.agent for handle in handles] == [added.person, own.person]

    @AN_AGENT_ENDS_HEARING
    async def test_call_57_the_handle_goes_on_when_the_agent_not_serving_it_stops_hearing(
        self, participation, both, served, stops_hearing
    ):
        """CALL-291: The handle ends only with the agent that serves it; the other's switch or leave leaves it open."""
        owner, _added, own = both

        await stops_hearing(participation, owner, own)

        assert served.ended.is_set() is False

    @AN_AGENT_ENDS_HEARING
    async def test_call_57_the_handle_ends_when_the_agent_serving_it_stops_hearing_and_the_other_still_hears(
        self, participation, both, served, stops_hearing
    ):
        """CALL-291: Turning the serving agent off or its leave ends the handle; a new one is served by the other."""
        owner, added, own = both

        await stops_hearing(participation, owner, added)

        assert served.ended.is_set()
        assert (await open_hearing(participation, person_named(OWNER), owner.peer_id)).agent == own.person

    async def test_call_57_the_handle_ends_with_the_last_switch_that_goes_off(self, participation, both):
        owner, added, own = both
        handle = await open_hearing(participation, person_named(OWNER), owner.peer_id)

        await owner.say(switch(added.agent_id, on=False))
        await owner.say(switch(own.agent_id, on=False))

        assert handle.ended.is_set()
        assert await open_hearing(participation, person_named(OWNER), owner.peer_id) is HearingRefusal.NOBODY_HEARS


class TestTheSoundOfASeatThatDoesNotSponsorTheAgent:
    async def test_call_291_a_session_is_served_by_an_agent_that_hears_the_seat(self, participation, dialed):
        """CALL-291: A seat's sound runs under the token of the agent that hears it, whoever sponsors that agent."""
        host, _guest, agent = dialed
        await host.say(switch(agent.agent_id, on=True))

        handle = await open_hearing(participation, HOST, host.peer_id)

        assert handle.agent == agent.person

    async def test_call_291_a_session_goes_on_when_the_seat_switches_off_an_agent_that_does_not_serve_it(
        self, participation, link
    ):
        """CALL-291: Only the seat's switch for the serving agent ends the session; its switch for another agent
        leaves it open."""
        host, guest = await host_and_guest(link)
        by_guest = await dial(participation, guest)
        by_host = await dial(participation, host)
        await host.say(switch(by_guest.agent_id, on=True))
        await host.say(switch(by_host.agent_id, on=True))
        handle = await open_hearing(participation, HOST, host.peer_id, holding=lambda agent: agent == by_host.person)

        await host.say(switch(by_guest.agent_id, on=False))

        assert handle.ended.is_set() is False


class TestTheGate:
    async def test_call_57_a_handle_names_the_account_and_has_an_end_event(self, participation, dialed):
        """CALL-289: A seat that its account holds, in its room, which a joined agent hears, gets a handle."""
        _host, guest, _agent = dialed

        handle = await open_hearing(participation, GUEST, guest.peer_id)

        assert (handle.account, handle.seat, handle.ended.is_set()) == (GUEST, guest.peer_id, False)

    async def test_call_57_a_handle_names_the_joined_agent_that_hears_the_seat(self, participation, invitation_of):
        """CALL-291: The handle names the person of the joined agent, which for an agent with an account of its own
        is not the account that holds the seat."""
        owner, _member, _agent = await invitation_of(OWNER)

        handle = await open_hearing(participation, person_named(OWNER), owner.peer_id)

        assert handle.agent == AGENT

    @pytest.mark.parametrize(
        ("account", "seat_of"),
        [
            pytest.param(HOST, lambda guest: guest.peer_id, id="another_account"),
            pytest.param(GUEST, lambda guest: "unknown-seat", id="a_seat_that_does_not_exist"),
        ],
    )
    async def test_call_57_a_seat_its_account_does_not_hold_in_a_room_is_refused(
        self, participation, dialed, account, seat_of
    ):
        """CALL-289: A seat that the account does not hold, or that sits in no room, gets no handle."""
        _host, guest, _agent = dialed

        assert await open_hearing(participation, account, seat_of(guest)) is HearingRefusal.NO_SEAT

    async def test_call_57_a_seat_no_joined_agent_hears_is_refused(self, link, participation):
        """CALL-289: A seat with no joined agent that hears it gets no handle."""
        _host, guest = await host_and_guest(link)

        assert await open_hearing(participation, GUEST, guest.peer_id) is HearingRefusal.NOBODY_HEARS

    async def test_call_57_a_seat_with_its_switch_off_is_refused_and_its_handle_ends(
        self, participation, dialed, heard_seat
    ):
        """CALL-290, CALL-291: Switching the last agent that hears the seat off ends the seat's handle, whoever
        sponsors the agent."""
        _host, _guest, agent = dialed
        account, seat = heard_seat
        handle = await open_hearing(participation, account, seat.peer_id)

        await seat.say(switch(agent.agent_id, on=False))

        assert handle.ended.is_set()
        assert await open_hearing(participation, account, seat.peer_id) is HearingRefusal.NOBODY_HEARS

    async def test_call_57_a_seat_has_one_handle_and_a_newer_one_ends_the_older_first(self, participation, dialed):
        """CALL-289: A seat has at most one handle; opening another ends the older one."""
        _host, guest, _agent = dialed
        older = await open_hearing(participation, GUEST, guest.peer_id)

        newer = await open_hearing(participation, GUEST, guest.peer_id)

        assert (older.ended.is_set(), newer.ended.is_set()) == (True, False)


class TestWhatIsHeard:
    async def test_call_57_a_heard_sentence_is_a_spoken_person_line_under_the_seats_shown_name(
        self, participation, window_changes, dialed
    ):
        """CALL-288: A heard sentence joins the window of the hearing agent as a spoken line of kind person under the
        name the call shows for the seat, and the window change is signalled."""
        host, guest, _agent = dialed

        await heard(participation, guest.peer_id, "hello there", began_at=0.0)

        assert lines_of(participation, GUEST, room_of(host)) == (
            WindowLine(1, LineKind.PERSON, "guest", "hello there", own=False, spoken=True),
        )
        assert window_changes == [(GUEST, room_of(host))]

    async def test_call_57_the_agent_reads_a_heard_sentence_as_a_spoken_entry_of_its_window(
        self, participation, dialed
    ):
        """CALL-288: The agent's read of the call's window marks a heard line spoken and not its own."""
        host, guest, _agent = dialed
        await host.say({"type": ParticipationSignal.LINE_FOR_AGENTS.value, "text": "written"})
        await heard(participation, guest.peer_id, "said aloud", began_at=0.0)
        resources = MemberResources(lambda: participation)

        window = await resources.read(
            FrontCaller(Principal(iss=GUEST.issuer, sub=GUEST.subject)),
            place_window_uri(PlaceRef(kind=CALL_KIND, id=room_of(host))),
        )

        assert [(entry.text, entry.kind, entry.own, entry.spoken) for entry in window.entries] == [
            ("written", "person", False, False),
            ("said aloud", "person", False, True),
        ]

    async def test_call_57_only_the_agent_that_hears_the_seat_gets_the_line(self, link, participation):
        """CALL-288: A line goes to the window of each agent that hears the seat and to no other."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        await dial(participation, host)

        await heard(participation, guest.peer_id, "from the guest", began_at=0.0)

        assert [line.text for line in lines_of(participation, GUEST, room_of(host))] == ["from the guest"]
        assert lines_of(participation, HOST, room_of(host)) == ()

    @pytest.mark.parametrize("text", ["", "   ", "\n\t", "\ud800"], ids=["empty", "spaces", "whitespace", "surrogate"])
    async def test_call_57_a_sentence_with_no_text_appends_nothing(self, participation, window_changes, dialed, text):
        """CALL-288: An empty sentence, or one that does not encode, appends nothing and signals nothing."""
        host, guest, _agent = dialed

        await heard(participation, guest.peer_id, text, began_at=0.0)

        assert (lines_of(participation, GUEST, room_of(host)), window_changes) == ((), [])

    @pytest.mark.parametrize("began_at", [float("nan"), float("inf"), float("-inf")])
    async def test_call_57_a_sentence_that_began_at_no_moment_fails_loudly(self, participation, dialed, began_at):
        """CALL-287: Only a refused text is dropped quietly; a start that is no moment is HopIn's own defect."""
        _host, guest, _agent = dialed

        with pytest.raises(ValidationError):
            await heard(participation, guest.peer_id, "a sentence", began_at=began_at)

    async def test_call_57_a_switch_on_in_the_middle_of_a_sentence_loses_it(
        self, participation, scheduler, invitation_of
    ):
        """CALL-287: A sentence that began before the switch was turned on is not heard; one that began at it is."""
        owner, _member, agent = await invitation_of("guest")
        scheduler.skip(10)
        await owner.say(switch(agent.agent_id, on=True))

        await heard(participation, owner.peer_id, "began before", began_at=9.0)
        await heard(participation, owner.peer_id, "began at the switch", began_at=10.0)

        assert [line.text for line in lines_of(participation, AGENT, owner.room_id)] == ["began at the switch"]

    async def test_call_57_a_sentence_of_a_seat_that_left_is_not_heard(self, participation, window_changes, dialed):
        """CALL-292: A sentence that finishes after its seat left appends nothing."""
        _host, guest, _agent = dialed
        await guest.drop(1000)

        await heard(participation, guest.peer_id, "too late", began_at=0.0)

        assert window_changes == []

    async def test_call_57_nothing_is_appended_after_the_switch_goes_off(self, participation, dialed):
        """CALL-287: A sentence that finishes after the switch went off is not heard, whenever it began."""
        host, guest, agent = dialed
        await guest.say(switch(agent.agent_id, on=False))

        await heard(participation, guest.peer_id, "too late", began_at=0.0)

        assert lines_of(participation, GUEST, room_of(host)) == ()

    async def test_call_57_the_windows_bounds_hold_with_spoken_lines(self, participation, dialed):
        """CALL-288: Spoken lines are held within the window's bound of the newest lines."""
        host, guest, _agent = dialed

        for number in range(LINES_PER_WINDOW + 1):
            await heard(participation, guest.peer_id, f"line {number}", began_at=0.0)

        window = participation.read_window(GUEST, room_of(host))
        assert (len(window.lines), window.starts_at) == (LINES_PER_WINDOW, 2)


class RecordedEnds:
    """The record behind the port, with the decisions and ends participation reports to it, in order."""

    def __init__(self, record):
        self.reported = []
        self.decisions = []
        self._record = record

    def __getattr__(self, name):
        return getattr(self._record, name)

    def allow(self, room_id, seat, agent, sense, *, allowed):
        self.decisions.append(allowed)
        self._record.allow(room_id, seat, agent, sense, allowed=allowed)

    def member_ended(self, room_id, agent):
        self.reported.append("member_ended")
        self._record.member_ended(room_id, agent)

    def speaker_ended(self, room_id, seat):
        self.reported.append("speaker_ended")
        self._record.speaker_ended(room_id, seat)

    def place_ended(self, room_id):
        self.reported.append("place_ended")
        self._record.place_ended(room_id)


class TestTheEnds:
    @pytest.mark.parametrize(
        ("end", "reported"),
        [
            pytest.param(leave_by_the_agent, ["member_ended"], id="leave"),
            pytest.param(remove_by_the_host, ["member_ended"], id="removal"),
            pytest.param(leave_by_the_sponsor, ["speaker_ended", "member_ended"], id="the_sponsors_seat_leaving"),
            pytest.param(end_by_the_host, ["place_ended"], id="the_rooms_end"),
            pytest.param(shut_down, ["place_ended"], id="shutdown"),
        ],
    )
    async def test_call_57_every_exit_path_reports_its_end_to_the_record(
        self, participation, recorded, dialed, end, reported
    ):
        """CALL-286, CALL-292: The agent's leave or removal reports `member_ended`, the seat's leaving for good
        `speaker_ended`, the call's end and shutdown `place_ended`."""
        host, guest, agent = dialed

        await end(participation, host, guest, agent)

        assert recorded.reported == reported

    @pytest.mark.parametrize(
        "end",
        [
            pytest.param(leave_by_the_agent, id="leave"),
            pytest.param(remove_by_the_host, id="removal"),
            pytest.param(leave_by_the_sponsor, id="the_sponsors_seat_leaving"),
            pytest.param(end_by_the_host, id="the_rooms_end"),
            pytest.param(shut_down, id="shutdown"),
        ],
    )
    async def test_call_57_every_exit_path_ends_hearing_at_once_and_the_handle_with_it(
        self, participation, member_hearing, dialed, heard_seat, end
    ):
        """CALL-290, CALL-291, CALL-292, CALL-388: Leave, removal, the sponsor's leaving, the call's end and shutdown
        each end the record's entries and the handle of a seat the agent hears, its sponsor or not, at once."""
        host, guest, agent = dialed
        account, seat = heard_seat
        handle = await open_hearing(participation, account, seat.peer_id)

        await end(participation, host, guest, agent)

        assert hearers(member_hearing, room_of(host), seat.peer_id) == set()
        assert handle.ended.is_set()

    @pytest.mark.parametrize(
        "agent_end",
        [pytest.param(leave_by_the_agent, id="leave"), pytest.param(remove_by_the_host, id="removal")],
    )
    async def test_call_57_a_seat_leaving_for_good_after_its_agent_ended_still_reports_its_end(
        self, participation, recorded, dialed, agent_end
    ):
        """CALL-292: The seat's permanent leaving reports `speaker_ended` though no joined agent is left to sponsor."""
        host, guest, agent = dialed
        await agent_end(participation, host, guest, agent)

        await leave_by_the_sponsor(participation, host, guest, agent)

        assert recorded.reported == ["member_ended", "speaker_ended"]

    @pytest.mark.parametrize("adder", [OWNER, "guest"], ids=["the_sponsor", "a_seat_that_does_not_sponsor_the_agent"])
    async def test_call_57_the_end_of_an_agents_lease_ends_hearing_at_once(
        self, participation, scheduler, member_hearing, invitation_of, adder
    ):
        """CALL-291, CALL-292: An agent whose lease runs out stops hearing at once, and the handle of the seat that it
        serves ends, whoever sponsors the agent."""
        owner, member, _agent = await invitation_of(adder)
        seat = {OWNER: owner, "guest": member}[adder]
        handle = await open_hearing(participation, person_named(adder), seat.peer_id)

        await scheduler.advance(LEASE_SECONDS)

        assert hearers(member_hearing, owner.room_id, seat.peer_id) == set()
        assert handle.ended.is_set()

    async def test_call_57_a_rejoined_agent_hears_only_what_began_after_its_new_join(
        self, participation, scheduler, dialed
    ):
        """CALL-293: After a leave and a rejoin, a sentence that began before the rejoin is not heard."""
        host, guest, _agent = dialed
        await participation.leave(GUEST, room_of(host))
        scheduler.skip(10)
        await dial(participation, guest)

        await heard(participation, guest.peer_id, "before the rejoin", began_at=5.0)
        await heard(participation, guest.peer_id, "after the rejoin", began_at=10.0)

        assert [line.text for line in lines_of(participation, GUEST, room_of(host))] == ["after the rejoin"]


class TestTheSettingOff:
    @pytest.fixture
    def hears(self):
        return False

    async def test_call_57_the_switch_frame_is_refused_and_nothing_is_told_or_heard(
        self, link, participation, window_changes
    ):
        """CALL-294: With the setting off the switch frame is refused as unknown and no agent hears anyone."""
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)

        await guest.say(switch(agent.agent_id, on=True))

        assert [frame["reason"] for frame in guest.frames(SignalType.ERROR)] == [ErrorReason.INVALID_MESSAGE.value]
        assert hearing_frames(guest) == []
        assert await open_hearing(participation, GUEST, guest.peer_id) is HearingRefusal.NOBODY_HEARS
        await heard(participation, guest.peer_id, "hello", began_at=0.0)
        assert (lines_of(participation, GUEST, room_of(host)), window_changes) == ((), [])

    async def test_call_383_the_capture_report_is_refused_as_unknown(self, link, participation):
        """CALL-294, CALL-383: With the setting off the frame in which a page reports its capture is refused as
        unknown."""
        _host, guest = await host_and_guest(link)
        await dial(participation, guest)

        await guest.say(capture_closed(closed=True))

        assert [frame["reason"] for frame in guest.frames(SignalType.ERROR)] == [ErrorReason.INVALID_MESSAGE.value]

    async def test_call_359_with_hearing_off_no_seat_is_told_a_mark(self, link, participation):
        """CALL-294, CALL-360: With the setting off no seat is told a mark."""
        host, guest = await host_and_guest(link)

        await dial(participation, guest)

        assert (heard_seats(host), heard_seats(guest)) == ([], [])

    async def test_call_57_a_switch_turned_on_by_any_caller_records_nothing(
        self, link, participation, hearing, member_hearing
    ):
        """CALL-294: With the setting off no switch is ever turned on, whoever asks for it."""
        host, guest = await host_and_guest(link)
        agent = await dial(participation, guest)

        hearing.switch(agent, guest.peer_id, on=True)

        assert hearers(member_hearing, room_of(host), guest.peer_id) == set()


@pytest_asyncio.fixture
async def three_seats(link, participation):
    """A call of a host, a guest with their own agent dialed in, and a third seat."""
    host, guest = await host_and_guest(link)
    third = await link.join("third", room_of(host))
    agent = await dial(participation, guest)
    return host, guest, third, agent


async def held_at(gate, reading):
    """The read, running and held at the gate."""
    task = asyncio.create_task(reading)
    await gate.until_held(1)
    return task


def talked_over_names(participation, person, room_id):
    record = talked_over_record(participation, person, room_id)
    return None if record is None else [name for name, _ in record[2]]


class TestASeatThatLeavesWhileTheRoomIsRead:
    async def test_call_500_two_others_leave_one_during_each_round_and_the_sentence_is_heard(
        self, participation, call_store, monkeypatch, three_seats
    ):
        """CALL-500."""
        host, guest, third, _ = three_seats
        room_id = room_of(guest)
        first = SeatReadGate(call_store, monkeypatch, host.peer_id, parks=1, answered=False)
        hearing_it = await held_at(first, heard(participation, guest.peer_id, "Guten Tag"))

        await host.drop(1000)
        second = SeatReadGate(call_store, monkeypatch, third.peer_id, parks=1, answered=False)
        first.open()
        await second.until_held(1)
        await third.drop(1000)
        second.open()
        await hearing_it

        assert [line.text for line in lines_of(participation, GUEST, room_id)] == ["Guten Tag"]

    async def test_call_500_a_hearing_session_opens(self, participation, call_store, monkeypatch, three_seats):
        """CALL-500."""
        host, guest, *_ = three_seats
        gate = SeatReadGate(call_store, monkeypatch, host.peer_id, parks=1, answered=False)
        opening = await held_at(gate, open_hearing(participation, GUEST, guest.peer_id))

        await host.drop(1000)
        gate.open()

        assert isinstance(await opening, HearingHandle)

    async def test_call_500_a_voice_that_lasted_is_told(self, participation, call_store, monkeypatch, three_seats):
        """CALL-500."""
        host, guest, *_ = three_seats
        room_id = room_of(guest)
        await speak(participation, "Eins", room_id=room_id, render=LONG)
        participation.person_started(await open_hearing(participation, GUEST, guest.peer_id))
        gate = SeatReadGate(call_store, monkeypatch, host.peer_id, parks=1, answered=False)
        telling = await held_at(gate, participation.voice_lasted(room_id, guest.peer_id))

        await host.drop(1000)
        gate.open()
        await telling

        assert talked_over_names(participation, GUEST, room_id) == ["guest"]

    async def test_call_500_an_agent_that_left_with_its_sponsor_and_served_nothing_is_not_told_and_the_other_is(
        self, participation, call_store, monkeypatch, three_seats
    ):
        """CALL-500."""
        host, guest, third, _ = three_seats
        room_id = room_of(guest)
        theirs = await dial(participation, host, "Salieri")
        await guest.say(switch(theirs.agent_id, on=True))
        await speak(participation, "Eins", room_id=room_id, render=LONG)
        session = await open_hearing(participation, GUEST, guest.peer_id, holding=lambda agent: agent == GUEST)
        participation.person_started(session)
        gate = SeatReadGate(call_store, monkeypatch, third.peer_id, parks=1, answered=False)
        telling = await held_at(gate, participation.voice_lasted(room_id, guest.peer_id))

        await host.drop(1000)
        gate.open()
        await telling

        assert (talked_over_names(participation, GUEST, room_id), session.ended.is_set()) == (["guest"], False)

    @pytest.mark.parametrize(
        "reading",
        [
            pytest.param(
                lambda participation, room_id, seat: heard(participation, seat, "Guten Tag"), id="a-finished-sentence"
            ),
            pytest.param(
                lambda participation, room_id, seat: participation.voice_lasted(room_id, seat), id="a-lasted-voice"
            ),
        ],
    )
    async def test_call_500_a_room_that_ends_while_it_is_read_raises_nothing(
        self, participation, call_store, monkeypatch, three_seats, reading
    ):
        """CALL-500."""
        host, guest, *_ = three_seats
        gate = SeatReadGate(call_store, monkeypatch, host.peer_id, parks=1, answered=False)
        task = await held_at(gate, reading(participation, room_of(guest), guest.peer_id))

        await host.say({"type": SignalType.END_ROOM.value})
        gate.open()

        assert await task is None

    @pytest.mark.parametrize(
        "gate_of",
        [
            pytest.param(
                lambda call_store, monkeypatch, speaker: RoomReadGate(
                    call_store, monkeypatch, room_of(speaker), parks=1
                ),
                id="before-the-room-is-read",
            ),
            pytest.param(
                lambda call_store, monkeypatch, speaker: SeatReadGate(
                    call_store, monkeypatch, speaker.peer_id, parks=1, answered=False
                ),
                id="before-their-record-is-read",
            ),
        ],
    )
    @pytest.mark.parametrize(
        "reading",
        [
            pytest.param(
                lambda participation, room_id, seat: heard(participation, seat, "Guten Tag"), id="a-finished-sentence"
            ),
            pytest.param(
                lambda participation, room_id, seat: participation.voice_lasted(room_id, seat), id="a-lasted-voice"
            ),
        ],
    )
    async def test_call_500_a_speaker_who_left_is_neither_written_nor_told(
        self, participation, call_store, monkeypatch, three_seats, reading, gate_of
    ):
        """CALL-500."""
        host, guest, _, agent = three_seats
        room_id = room_of(guest)
        await host.say(switch(agent.agent_id, on=True))
        await speak(participation, "Eins", room_id=room_id, render=LONG)
        participation.person_started(await open_hearing(participation, HOST, host.peer_id))
        lines_before = lines_of(participation, GUEST, room_id)
        gate = gate_of(call_store, monkeypatch, host)
        task = await held_at(gate, reading(participation, room_id, host.peer_id))

        await host.drop(1000)
        gate.open()
        await task

        assert (lines_of(participation, GUEST, room_id), talked_over_names(participation, GUEST, room_id)) == (
            lines_before,
            None,
        )

    @pytest.mark.parametrize(
        ("break_the_store", "raised"),
        [
            pytest.param(
                lambda redis, monkeypatch, call_store, seat: redis.delete(seat_key(seat)),
                CommitRefusedError,
                id="a-listed-seat-that-stays-listed-has-no-record",
            ),
            pytest.param(
                lambda redis, monkeypatch, call_store, seat: refuses_to_answer(monkeypatch, call_store),
                RedisConnectionError,
                id="the-store-does-not-answer",
            ),
        ],
    )
    async def test_call_500_a_fault_of_the_store_raises(
        self, participation, call_store, redis_server, monkeypatch, three_seats, break_the_store, raised
    ):
        """CALL-500."""
        host, guest, *_ = three_seats
        await break_the_store(redis_client(redis_server), monkeypatch, call_store, host.peer_id)

        with pytest.raises(raised):
            await heard(participation, guest.peer_id, "Guten Tag")


async def refuses_to_answer(monkeypatch, call_store):
    async def refuse(peer_id):
        raise RedisConnectionError("refused")

    monkeypatch.setattr(call_store, "record_of", refuse)
