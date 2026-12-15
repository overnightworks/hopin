import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio
import structlog.testing
from agents.calling import ControlOutcome, ControlRowState
from agents.member import INVITATION_SECONDS, LEASE_SECONDS, DeclineInvitationRefusal

from hopin.config.constants import SESSION_RECHECK_SECONDS, SignalType
from hopin.participation.invitations import INVITATION_CLOSED_EVENT, TOLD_FOR
from hopin.participation.memberships import AGENT_ADDERS_GROUP
from hopin.participation.participants import DialedAgent
from hopin.participation.places import PlaceState
from hopin.participation.vocabulary import AgentRefusal, ParticipationSignal
from tests.participation.support.own_accounts import (
    AGENT,
    NAME,
    OWNER,
    WALL_CLOCK_SECONDS,
    acceptance_of,
    add_the_offered_agent,
    agent_calls,
    agent_calls_and_listens,
    agent_listens,
    agent_stops_listening,
    busy_decline_of,
    let_reads_finish,
    offers_sent_to,
    owner_and_member_offered_the_agent,
    rows_told_to,
)
from tests.participation.support.people import person_named
from tests.signaling.support.browsers import HeldClose, HeldWrite
from tests.support.signaling_fakes import ROOM_LIMIT, text_frame

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def members(groups_of_seat):
    groups_of_seat["guest"] = frozenset({AGENT_ADDERS_GROUP})


class Invited:
    """An agent invited into a call: the owner hosts it, a member added it, and the agent holds the invitation."""

    def __init__(self, owner, member, participation, standing):
        self.owner, self.member, self.participation = owner, member, participation
        self.agent = None
        self.standing = standing

    @property
    def invitation(self):
        return self.standing.invitation

    async def accept(self, *, invitation_id=None, epoch=None):
        invitation = self.invitation
        return await self.participation.accept(
            AGENT,
            acceptance_of(
                self.owner.room_id,
                invitation.invitation_id if invitation_id is None else invitation_id,
                invitation.epoch if epoch is None else epoch,
            ),
            None,
        )

    async def decline(self):
        return await self.participation.decline(
            AGENT, busy_decline_of(self.owner.room_id, self.invitation.invitation_id, self.invitation.epoch)
        )


@pytest_asyncio.fixture
async def invited(link, participation, listeners):
    owner, member = await owner_and_member_offered_the_agent(link, participation, listeners)
    return Invited(owner, member, participation, await add_the_offered_agent(participation, member))


def frames_of(browser, signal):
    return browser.frames(signal)


async def _owner_away(invited, link):
    await invited.owner.drop()


async def _owner_on_two_seats(invited, link):
    await link.join(OWNER, invited.owner.room_id)


async def _no_place_free(invited, link):
    for number in range(ROOM_LIMIT - 2):
        await link.join(f"person{number}", invited.owner.room_id)


class TestAnInvitation:
    async def test_it_stands_for_the_agent_with_an_epoch_and_the_time_it_ends(self, invited, changes):
        assert invited.standing.state is PlaceState.INVITED
        assert (invited.invitation.epoch, invited.invitation.expires_at) == (
            0,
            datetime.fromtimestamp(WALL_CLOCK_SECONDS + INVITATION_SECONDS, UTC),
        )
        await changes.settled()
        assert changes[-1:] == [(AGENT, (PlaceState.INVITED,))]

    async def test_accepting_it_puts_the_agent_in_the_call_under_its_name_and_everyone_sees_the_tile(self, invited):
        """CALL-269: The agent accepts the invitation and shows as a tile under its own name."""
        agent = await invited.accept()

        assert isinstance(agent, DialedAgent)
        assert (agent.name, agent.sponsor) == (NAME, invited.owner.peer_id)
        for browser in (invited.owner, invited.member):
            [joined] = frames_of(browser, ParticipationSignal.AGENT_JOINED)
            assert (joined["name"], joined["sponsor"]) == (NAME, OWNER)
        assert [standing.state for standing in await invited.participation.standings_of(AGENT)] == [PlaceState.ACTIVE]

    async def test_accepting_it_withdraws_the_offer_from_every_seat(self, invited):
        await invited.accept()

        assert offers_sent_to(invited.member) == []

    async def test_an_agent_whose_listen_has_ended_still_accepts_and_is_joined(self, invited, listeners):
        """CALL-51: An accept checks the agent's lease, not its listen."""
        await agent_stops_listening(invited.participation, listeners)
        await let_reads_finish()

        agent = await invited.accept()

        assert isinstance(agent, DialedAgent)
        assert [standing.state for standing in await invited.participation.standings_of(AGENT)] == [PlaceState.ACTIVE]

    async def test_it_cannot_be_accepted_twice(self, invited):
        await invited.accept()

        assert await invited.accept() is AgentRefusal.STALE_INVITATION

    @pytest.mark.parametrize(
        "mistake",
        [pytest.param({"invitation_id": "another"}, id="another id"), pytest.param({"epoch": 7}, id="another epoch")],
    )
    async def test_it_is_stale_for_an_id_or_an_epoch_that_is_not_its_own(self, invited, mistake):
        """CALL-272: An accept with another invitation or epoch changes nothing."""
        assert await invited.accept(**mistake) is AgentRefusal.STALE_INVITATION
        assert [standing.state for standing in await invited.participation.standings_of(AGENT)] == [PlaceState.INVITED]

    async def test_it_ends_after_its_lifetime_and_the_adder_may_add_again(
        self, invited, scheduler, participation, changes, listeners
    ):
        """CALL-52: The invitation lasts the library's INVITATION_SECONDS."""
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls_and_listens(participation, listeners)  # the agent keeps calling, so its lease holds
        await changes.settled()
        told = len(changes)
        await scheduler.advance(1)

        await changes.settled()
        assert await invited.participation.standings_of(AGENT) == ()
        assert offers_sent_to(invited.member)[0]["pending"] is False
        assert len(changes) > told

    async def test_its_expiry_tells_only_the_adder_that_nobody_answered_after_the_offers_list_the_agent_again(
        self, invited, scheduler, participation, listeners
    ):
        """CALL-276, CALL-277: An invitation that runs out tells the seat that made it, and no other, that nobody
        answered."""
        [offer] = offers_sent_to(invited.member)
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls_and_listens(participation, listeners)  # the agent keeps calling, so its lease holds
        await scheduler.advance(1)

        told = invited.member.frames(ParticipationSignal.AGENT_OFFERS, ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (
            [frame["type"] for frame in told[-2:]],
            told[-1].get("outcome"),
            told[-1].get("agent_key") == offer["agent_key"],
            told[-1].get("name") == offer["name"],
            invited.owner.frames(ParticipationSignal.AGENT_INVITATION_ENDED),
        ) == (
            [ParticipationSignal.AGENT_OFFERS.value, ParticipationSignal.AGENT_INVITATION_ENDED.value],
            ControlOutcome.NO_ANSWER.value,
            True,
            True,
            [],
        )

    async def test_its_expiry_tells_the_adder_even_when_its_agents_lease_ends_while_the_offers_go_out(
        self, invited, scheduler, participation
    ):
        [offer] = offers_sent_to(invited.member)
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls(participation)  # the lease now outlives the invitation
        held = HeldWrite(invited.member.socket, first_only=True)
        expiry = asyncio.create_task(scheduler.advance(1))
        await held.reached()

        await scheduler.advance(LEASE_SECONDS)
        held.release.set()
        await expiry

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (ended["outcome"], ended["agent_key"], ended["name"]) == (
            ControlOutcome.NO_ANSWER.value,
            offer["agent_key"],
            offer["name"],
        )

    async def test_it_ends_with_the_lease_of_the_agent_it_was_made_for(self, invited, scheduler):
        """CALL-278: An invitation that a lease end ends tells no seat."""
        await scheduler.advance(LEASE_SECONDS)

        assert (await invited.participation.standings_of(AGENT), offers_sent_to(invited.member)) == ((), [])
        assert invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED) == []

    @pytest.mark.parametrize("ending", ["accepted", "declined"])
    async def test_an_ended_invitation_leaves_no_deadline_of_its_own(self, invited, scheduler, ending):
        timers_before = scheduler.pending_timers()

        if ending == "accepted":
            await invited.accept()
        else:
            await invited.decline()

        assert [timer.delay for timer in timers_before if not timer.pending] == [INVITATION_SECONDS]

    async def test_it_is_stale_past_its_deadline_before_its_timer_ran(self, invited, scheduler):
        scheduler.skip(INVITATION_SECONDS)

        assert await invited.accept() is AgentRefusal.STALE_INVITATION

    async def test_it_is_withdrawn_when_the_owner_leaves_and_stays_stale_for_a_seat_that_takes_the_place(
        self, invited, link, changes
    ):
        """CALL-272, CALL-276: The invitation ends when the owner's seat leaves for good, and an accept after it is
        stale."""
        await changes.settled()
        told = len(changes)
        await invited.owner.drop(code=1000)
        await link.join(OWNER, invited.owner.room_id)

        await changes.settled()
        assert await invited.participation.standings_of(AGENT) == ()
        assert len(changes) > told
        assert await invited.accept() is AgentRefusal.STALE_INVITATION

    async def test_its_owner_leaving_tells_only_the_adder_the_owner_is_away_after_the_offers(self, invited):
        """CALL-276, CALL-277: An invitation whose agent's owner leaves before the agent joins ends at once and tells
        the seat that made it, and no other, that the owner is away."""
        [offer] = offers_sent_to(invited.member)

        await invited.owner.drop(code=1000)

        told = invited.member.frames(ParticipationSignal.AGENT_OFFERS, ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (
            [frame["type"] for frame in told[-2:]],
            told[-1].get("outcome"),
            told[-1].get("agent_key") == offer["agent_key"],
            told[-1].get("name") == offer["name"],
        ) == (
            [ParticipationSignal.AGENT_OFFERS.value, ParticipationSignal.AGENT_INVITATION_ENDED.value],
            ControlOutcome.OWNER_ABSENT.value,
            True,
            True,
        )

    async def test_its_owner_leaving_keeps_the_epoch_and_the_invitation_the_agent_held_is_stale(self, invited, link):
        """CALL-272 (CALLING-6): An owner's leaving ends the invitation without raising the epoch, so the old accept is
        stale by its missing invitation and a new invitation has the same epoch."""
        await invited.owner.drop(code=1000)
        await link.join(OWNER, invited.owner.room_id)
        await let_reads_finish()
        stale = await invited.accept()

        standing = await add_the_offered_agent(invited.participation, invited.member)

        assert (stale, standing.invitation.invitation_id != invited.invitation.invitation_id) == (
            AgentRefusal.STALE_INVITATION,
            True,
        )
        assert standing.invitation.epoch == invited.invitation.epoch

    async def test_its_timer_with_the_wall_clock_behind_waits_out_the_rest_and_ends_it_at_its_expiry(
        self, invited, scheduler, participation, listeners, wall_clock
    ):
        """CALL-268 (CALLING-6, 8): The invitation stands while the wall clock is before its expiry: a timer that fires
        with the wall clock behind arms again for the rest, and the invitation ends as no answer when it is reached."""
        wall_clock.step(-30)
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls_and_listens(participation, listeners)  # the agent keeps calling, so its lease holds
        await scheduler.advance(1)
        states_at_the_timer = [standing.state for standing in await participation.standings_of(AGENT)]
        ended_before = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        await scheduler.advance(29)

        await scheduler.advance(1)

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (states_at_the_timer, ended_before, ended["outcome"], await participation.standings_of(AGENT)) == (
            [PlaceState.INVITED],
            [],
            ControlOutcome.NO_ANSWER.value,
            (),
        )

    async def test_its_standing_keeps_the_expiry_it_was_opened_with_when_the_wall_clock_steps(
        self, invited, wall_clock
    ):
        """CALL-268: The standing shows the invitation's stored expiry."""
        wall_clock.step(-45)

        [standing] = await invited.participation.standings_of(AGENT)

        assert standing.invitation.expires_at == invited.invitation.expires_at

    async def test_a_wall_clock_that_steps_forward_lapses_it_for_the_accept_and_the_timer_still_tells_the_adder(
        self, invited, scheduler, participation, listeners, wall_clock
    ):
        """CALL-268 (CALLING-8): An invitation the wall clock has carried past its expiry is stale, and the inviter
        still hears that nobody answered."""
        wall_clock.step(INVITATION_SECONDS)
        accepted = await invited.accept()
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls_and_listens(participation, listeners)  # the agent keeps calling, so its lease holds

        await scheduler.advance(1)

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (accepted, ended["outcome"], await participation.standings_of(AGENT)) == (
            AgentRefusal.STALE_INVITATION,
            ControlOutcome.NO_ANSWER.value,
            (),
        )

    async def test_an_owner_leaving_after_the_wall_clock_lapsed_the_invitation_ends_it_with_no_answer(
        self, invited, wall_clock, participation
    ):
        """CALL-268 (CALLING-6, 8): An invitation the wall clock lapsed before its timer ran ends when its owner leaves,
        and the inviter hears no answer."""
        wall_clock.step(INVITATION_SECONDS)

        await invited.owner.drop(code=1000)

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (ended["outcome"], await participation.standings_of(AGENT)) == (ControlOutcome.NO_ANSWER.value, ())

    async def test_a_call_by_another_seat_after_the_wall_clock_lapsed_the_invitation_tells_the_adder_no_answer(
        self, invited, link, groups_of_seat, wall_clock
    ):
        """CALL-268 (CALLING-8): An invitation the wall clock lapsed before its timer ran ends with no answer to the
        seat that made it, even when another seat calls the agent first, and after the offers that follow."""
        groups_of_seat["second"] = frozenset({AGENT_ADDERS_GROUP})
        second = await link.join("second", invited.owner.room_id)
        await let_reads_finish()
        wall_clock.step(INVITATION_SECONDS)
        [offer] = offers_sent_to(invited.member)

        await second.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
        await let_reads_finish()

        told = invited.member.frames(ParticipationSignal.AGENT_OFFERS, ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (told[-1]["type"], told[-1].get("outcome")) == (
            ParticipationSignal.AGENT_INVITATION_ENDED.value,
            ControlOutcome.NO_ANSWER.value,
        )

    async def test_a_room_that_ends_while_its_owners_cleanup_is_pending_tells_the_adder_nothing(
        self, invited, scheduler
    ):
        """CALL-278: An invitation that the call's end ends tells no seat, even while the owner's away tell is
        pending."""
        invited.owner.socket.account = None
        closing = HeldClose(invited.owner.socket)
        ending = asyncio.create_task(scheduler.advance(SESSION_RECHECK_SECONDS))
        await closing.reached()

        [participation_host] = invited.owner.link.handler.features
        participation_host.room_ended(invited.owner.room_id)
        closing.release.set()
        await ending

        assert invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED) == []

    async def test_a_decline_ends_it_as_busy_for_the_adder_alone(self, invited):
        """CALL-274, CALL-277: A standing decline ends the invitation at once, tells the seat that made it, and no
        other, the outcome, and offers the agent again."""
        [offer] = offers_sent_to(invited.member)

        refusal = await invited.decline()

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (
            refusal,
            ended["outcome"],
            ended["agent_key"] == offer["agent_key"],
            ended["name"] == offer["name"],
            invited.owner.frames(ParticipationSignal.AGENT_INVITATION_ENDED),
            await invited.participation.standings_of(AGENT),
            offers_sent_to(invited.member)[0]["pending"],
        ) == (None, ControlOutcome.BUSY.value, True, True, [], (), False)

    async def test_a_decline_after_the_room_ended_is_stale(self, invited):
        await invited.owner.link.handler.erase(OWNER)

        assert await invited.decline() is DeclineInvitationRefusal.STALE_INVITATION

    async def test_its_timer_after_the_room_ended_closes_nothing_and_logs_nothing(self, invited, scheduler):
        await invited.owner.link.handler.erase(OWNER)

        with structlog.testing.capture_logs() as logs:
            await scheduler.advance(INVITATION_SECONDS)

        assert [entry["event"] for entry in logs if entry["event"] == INVITATION_CLOSED_EVENT] == []

    async def test_its_timer_waiting_for_the_room_while_an_accept_ends_it_ends_nothing_and_raises_nothing(
        self, invited, scheduler, call_store, wall_clock, participation, listeners
    ):
        """CALL-52: A timer that fell due before its invitation ended finds none when it gets the room."""
        wall_clock.step(-1)  # the accept finds the invitation open as the timer comes due
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls_and_listens(participation, listeners)  # the agent keeps calling, so its lease holds
        with structlog.testing.capture_logs() as logs:
            async with call_store.action(invited.owner.room_id):
                due = asyncio.create_task(scheduler.advance(1))
                await asyncio.sleep(0)  # the timer is due and waits for the room this task holds
                accepted = await invited.accept()
            await due

        assert (
            isinstance(accepted, DialedAgent),
            [entry["reason"] for entry in logs if entry["event"] == INVITATION_CLOSED_EVENT],
        ) == (True, ["accepted"])

    async def test_an_invitation_added_after_a_decline_has_the_epoch_of_the_declined_one(self, invited):
        old = invited.invitation
        [offer] = offers_sent_to(invited.member)
        await invited.decline()

        await invited.member.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
        await let_reads_finish()

        [standing] = await invited.participation.standings_of(AGENT)
        assert (standing.invitation.invitation_id != old.invitation_id, standing.invitation.epoch) == (True, old.epoch)

    async def test_a_decline_past_its_deadline_before_its_timer_ran_is_stale(self, invited, scheduler):
        scheduler.skip(INVITATION_SECONDS)

        assert await invited.decline() is DeclineInvitationRefusal.STALE_INVITATION

    @pytest.mark.parametrize(
        ("arrange", "refusal", "outcome"),
        [
            (_owner_away, AgentRefusal.SPONSOR_AWAY, ControlOutcome.OWNER_ABSENT),
            (_owner_on_two_seats, AgentRefusal.TWO_SEATS, ControlOutcome.OWNER_ABSENT),
            (_no_place_free, AgentRefusal.BUSY, ControlOutcome.BUSY),
        ],
        ids=["owner_away", "owner_on_two_seats", "no_place_free"],
    )
    async def test_an_accept_refused_for_the_call_ends_the_invitation_and_tells_the_adder_alone(
        self, invited, link, arrange, refusal, outcome
    ):
        """CALL-270, CALL-271 and CALL-277 (CALLING-7): An accept of a standing invitation that is refused as two_seats,
        sponsor_away or busy ends it as a decline does, tells the seat that made it, and no other, owner away for the
        first two and busy for the third, and still answers the agent the code."""
        [offer] = offers_sent_to(invited.member)
        await arrange(invited, link)

        answer = await invited.accept()

        [ended] = invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED)
        assert (
            answer,
            ended["outcome"],
            ended["agent_key"] == offer["agent_key"],
            invited.owner.frames(ParticipationSignal.AGENT_INVITATION_ENDED),
            await invited.participation.standings_of(AGENT),
        ) == (refusal, outcome.value, True, [], ())

    async def test_an_accept_that_is_stale_ends_nothing_and_tells_no_seat(self, invited):
        """CALL-272: A stale accept changes nothing."""
        answer = await invited.accept(epoch=invited.invitation.epoch + 1)

        assert (
            answer,
            invited.member.frames(ParticipationSignal.AGENT_INVITATION_ENDED),
            len(await invited.participation.standings_of(AGENT)),
        ) == (AgentRefusal.STALE_INVITATION, [], 1)

    async def test_accepting_it_while_the_owners_seat_sponsors_another_agent_joins_both(self, invited, participation):
        """CALL-51: A seat sponsors every agent of its owner the call has places for."""
        other = await participation.dial_in(person_named(OWNER), invited.owner.room_id, "Codex")

        agent = await invited.accept()

        assert (isinstance(agent, DialedAgent), agent.sponsor, other.sponsor) == (
            True,
            invited.owner.peer_id,
            invited.owner.peer_id,
        )

    async def test_it_stays_invited_while_its_owners_seat_parks_and_resumes_and_its_standing_signals_both(
        self, invited, changes
    ):
        await changes.settled()
        told = len(changes)

        await invited.owner.drop()
        await changes.settled()
        after_the_park = len(changes)
        states_while_parked = [standing.state for standing in await invited.participation.standings_of(AGENT)]
        await invited.owner.resume()

        await changes.settled()
        assert told < after_the_park < len(changes)
        assert states_while_parked == [PlaceState.INVITED]
        assert [standing.state for standing in await invited.participation.standings_of(AGENT)] == [PlaceState.INVITED]

    async def test_a_leave_on_an_invited_place_is_gone_and_the_invitation_stays(self, invited):
        assert await invited.participation.leave(AGENT, invited.owner.room_id) is AgentRefusal.GONE
        assert [standing.state for standing in await invited.participation.standings_of(AGENT)] == [PlaceState.INVITED]


ENDED_BUSY = (ControlRowState.ENDED.value, ControlOutcome.BUSY.value)
TOLD_SECONDS = TOLD_FOR.total_seconds()


def ended_rows_told_to(browser):
    """Every ended row of every `agent_offers` frame the browser was sent."""
    return [
        row
        for frame in browser.frames(ParticipationSignal.AGENT_OFFERS)
        for row in frame["offers"]
        if row["state"] == ControlRowState.ENDED.value
    ]


async def _stops_listening_then_declined(invited, *, listeners, **_):
    await agent_stops_listening(invited.participation, listeners)
    await invited.decline()


async def _called_first_by_another_seat(invited, *, link, groups_of_seat, wall_clock, **_):
    groups_of_seat["second"] = frozenset({AGENT_ADDERS_GROUP})
    second = await link.join("second", invited.owner.room_id)
    await let_reads_finish()
    wall_clock.step(INVITATION_SECONDS)
    [offer] = offers_sent_to(invited.member)
    await second.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
    await let_reads_finish()


def _adder_asks_again_once_its_groups_read_as(groups):
    async def arrange(invited, *, groups_of_seat, **_):
        await invited.decline()
        groups_of_seat["guest"] = groups
        [offer] = offers_sent_to(invited.member)
        await invited.member.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
        await let_reads_finish()

    return arrange


class TestTheEndedRowOfTheAdder:
    """What an adder's control shows of an invitation that ended without a seat: the calling standard's row with the
    outcome and whether the agent is called again, kept in the room for `TOLD_FOR` and told to the adder alone."""

    async def test_a_decline_lists_the_agent_ended_and_callable_for_the_adder_alone(self, invited):
        """CALL-277, CALL-279: The end is told as an ended row of the adder's offers frames, and to no other seat."""
        await invited.decline()

        assert (rows_told_to(invited.member), ended_rows_told_to(invited.owner)) == (
            [(*ENDED_BUSY, True)],
            [],
        )

    @pytest.mark.parametrize("arrange", [_no_place_free, _owner_away, _owner_on_two_seats])
    async def test_it_stays_listed_ended_while_the_offers_that_follow_list_it_so_though_no_call_is_offered(
        self, invited, link, arrange
    ):
        """CALL-279: An ended row stays while offers frames list it ended, also when the agent is not offered a call
        meanwhile."""
        await invited.decline()

        await arrange(invited, link)

        assert rows_told_to(invited.member) == [(*ENDED_BUSY, False)]

    async def test_it_is_listed_ended_for_the_told_window_and_then_the_agent_is_available_without_an_outcome(
        self, invited, scheduler
    ):
        """CALL-277: The end is told for 60 seconds."""
        await invited.decline()
        await scheduler.advance(TOLD_SECONDS - 1)
        within = rows_told_to(invited.member)

        await scheduler.advance(1)

        assert (within, rows_told_to(invited.member)) == (
            [(*ENDED_BUSY, True)],
            [(ControlRowState.AVAILABLE.value, None, True)],
        )

    async def test_its_deadline_with_the_wall_clock_behind_waits_out_the_rest_of_the_window(
        self, invited, scheduler, wall_clock
    ):
        """CALL-277: A deadline that fires with the wall clock behind arms again for the rest, and the row turns
        available when the window is over."""
        await invited.decline()
        wall_clock.step(-30)
        await scheduler.advance(TOLD_SECONDS)
        at_the_deadline = rows_told_to(invited.member)

        await scheduler.advance(30)

        assert (at_the_deadline, rows_told_to(invited.member)) == (
            [(*ENDED_BUSY, True)],
            [(ControlRowState.AVAILABLE.value, None, True)],
        )

    @pytest.mark.parametrize(
        "arrange",
        [
            pytest.param(_stops_listening_then_declined, id="the agent does not listen"),
            pytest.param(_called_first_by_another_seat, id="another seat called first"),
            pytest.param(_adder_asks_again_once_its_groups_read_as(frozenset()), id="the adder is no longer a member"),
            pytest.param(_adder_asks_again_once_its_groups_read_as(None), id="the read of the adder's groups failed"),
        ],
    )
    async def test_an_end_lists_no_row_for_the_adder_when(
        self, invited, link, groups_of_seat, wall_clock, listeners, arrange
    ):
        """CALL-277: An end is told only while the agent listens, the seat is a member and no newer invitation has
        replaced it."""
        await arrange(invited, link=link, groups_of_seat=groups_of_seat, wall_clock=wall_clock, listeners=listeners)

        assert rows_told_to(invited.member) == []

    async def test_an_agent_that_listens_again_inside_the_told_window_lists_the_end_again(
        self, invited, participation, listeners
    ):
        """CALL-277: The end is told for 60 seconds, also to an agent that listens again meanwhile."""
        await _stops_listening_then_declined(invited, listeners=listeners)

        await agent_listens(participation, listeners)

        assert rows_told_to(invited.member) == [(*ENDED_BUSY, True)]

    async def test_an_owner_away_end_stays_listed_ended_when_the_owner_is_back_meanwhile(self, invited, link):
        """CALL-281: An owner away row shows also when the owner is back meanwhile, and then the agent is called
        again."""
        owner_absent = ControlOutcome.OWNER_ABSENT.value
        await invited.owner.drop(code=1000)
        while_away = rows_told_to(invited.member)

        await link.join(OWNER, invited.owner.room_id)

        assert (while_away, rows_told_to(invited.member)) == (
            [(ControlRowState.ENDED.value, owner_absent, False)],
            [(ControlRowState.ENDED.value, owner_absent, True)],
        )


class TestAnAgentInTheCall:
    async def test_it_leaves_when_it_calls_leave_and_the_room_sees_the_tile_go(self, invited):
        await invited.accept()

        assert await invited.participation.leave(AGENT, invited.owner.room_id) is None
        assert await invited.participation.standings_of(AGENT) == ()
        assert len(frames_of(invited.member, ParticipationSignal.AGENT_LEFT)) == 1

    async def test_an_agent_accepted_again_after_it_left_is_a_tile_under_another_id(self, invited):
        await invited.accept()
        await invited.participation.leave(AGENT, invited.owner.room_id)
        standing = await add_the_offered_agent(invited.participation, invited.member)

        await Invited(invited.owner, invited.member, invited.participation, standing).accept()

        joined = frames_of(invited.member, ParticipationSignal.AGENT_JOINED)
        left = frames_of(invited.member, ParticipationSignal.AGENT_LEFT)
        assert joined[0]["agent_id"] == left[0]["agent_id"] != joined[1]["agent_id"]

    async def test_it_leaves_with_its_owners_seat_for_good_and_its_standing_signals(self, invited, changes):
        """CALL-273: The agent's place ends when the owner's seat leaves for good."""
        await invited.accept()
        await changes.settled()
        told = len(changes)

        await invited.owner.drop(code=1000)

        await changes.settled()
        assert (await invited.participation.standings_of(AGENT), len(changes) > told) == ((), True)
        assert len(frames_of(invited.member, ParticipationSignal.AGENT_LEFT)) == 1

    async def test_it_is_paused_while_its_owners_seat_is_parked_and_active_again_after_the_resume(
        self, invited, changes
    ):
        await invited.accept()
        await changes.settled()
        told = len(changes)

        await invited.owner.drop()
        paused = [standing.state for standing in await invited.participation.standings_of(AGENT)]
        await changes.settled()
        after_the_park = len(changes)
        await invited.owner.resume()
        active = [standing.state for standing in await invited.participation.standings_of(AGENT)]

        assert (paused, active) == ([PlaceState.PAUSED], [PlaceState.ACTIVE])
        await changes.settled()
        assert told < after_the_park < len(changes)

    async def test_its_place_ends_with_its_lease_and_the_room_sees_the_tile_go(self, invited, scheduler):
        """CALL-273: The agent's place ends when the agent stops calling for 120 seconds."""
        await invited.accept()

        await scheduler.advance(LEASE_SECONDS)

        assert await invited.participation.standings_of(AGENT) == ()
        assert len(frames_of(invited.member, ParticipationSignal.AGENT_LEFT)) == 1

    async def test_a_call_that_ends_leaves_no_standing(self, invited):
        """CALL-273: The agent's place ends when the call ends."""
        await invited.accept()

        await invited.owner.say({"type": SignalType.END_ROOM.value})

        assert await invited.participation.standings_of(AGENT) == ()

    async def test_a_removal_that_a_room_end_overtakes_tells_no_seat_of_the_ended_room(self, invited, link):
        await invited.accept()
        bystander = await link.join("bystander", invited.owner.room_id)
        held = HeldWrite(invited.member.socket)

        removal = asyncio.create_task(invited.participation.leave(AGENT, invited.owner.room_id))
        await held.reached()
        invited.owner.sent_count += 1
        invited.owner.socket.push(text_frame({"type": SignalType.END_ROOM.value}, seq=invited.owner.sent_count))
        await invited.owner.socket.wait_until(lambda: invited.owner.frames(SignalType.ROOM_CLOSED))
        held.release.set()
        await removal

        assert bystander.frames(ParticipationSignal.AGENT_LEFT) == []


class Transitions:
    """The changes of a standing, each as an action on an invited agent; `prepare` runs first and is not judged."""

    @staticmethod
    async def accepted(invited, scheduler):
        invited.agent = await invited.accept()

    @staticmethod
    async def parked(invited, scheduler):
        await Transitions.accepted(invited, scheduler)
        await invited.owner.drop()

    @staticmethod
    async def accept(invited, scheduler):
        await invited.accept()

    @staticmethod
    async def withdrawal(invited, scheduler):
        await invited.owner.drop(code=1000)

    @staticmethod
    async def expiry(invited, scheduler):
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls(invited.participation)  # the agent keeps calling, so its lease holds
        await scheduler.advance(1)

    @staticmethod
    async def parking(invited, scheduler):
        await invited.owner.drop()

    @staticmethod
    async def resuming(invited, scheduler):
        await invited.owner.resume()

    @staticmethod
    async def leaving(invited, scheduler):
        await invited.participation.leave(AGENT, invited.owner.room_id)

    @staticmethod
    async def host_removal(invited, scheduler):
        await invited.owner.say({"type": ParticipationSignal.AGENT_REMOVE.value, "agent_id": invited.agent.agent_id})

    @staticmethod
    async def room_end(invited, scheduler):
        await invited.owner.say({"type": SignalType.END_ROOM.value})

    @staticmethod
    async def lease_end(invited, scheduler):
        await scheduler.advance(LEASE_SECONDS)

    @staticmethod
    async def another_owner(invited, scheduler):
        await agent_calls(invited.participation, owner="another-owner")


T = Transitions
SIGNALLING_TRANSITIONS = {
    "accept": (None, T.accept, (PlaceState.ACTIVE,)),
    "withdrawal": (None, T.withdrawal, ()),
    "expiry": (None, T.expiry, ()),
    "parking": (T.accepted, T.parking, (PlaceState.PAUSED,)),
    "resuming": (T.parked, T.resuming, (PlaceState.ACTIVE,)),
    "leaving": (T.accepted, T.leaving, ()),
    "host_removal": (T.accepted, T.host_removal, ()),
    "room_end": (T.accepted, T.room_end, ()),
    "lease_end": (T.accepted, T.lease_end, ()),
    "another_owner": (T.accepted, T.another_owner, ()),
}


class TestTheStandingSignal:
    @pytest.mark.parametrize(
        ("prepare", "act", "states"), SIGNALLING_TRANSITIONS.values(), ids=SIGNALLING_TRANSITIONS.keys()
    )
    async def test_each_transition_signals_with_the_new_standing_already_readable(
        self, invited, scheduler, changes, prepare, act, states
    ):
        if prepare is not None:
            await prepare(invited, scheduler)
        await changes.settled()
        told = len(changes)

        await act(invited, scheduler)

        await changes.settled()
        assert [change.person for change in changes[told:]][-1:] == [AGENT]
        assert changes[-1].states == states
