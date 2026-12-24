import asyncio

import pytest
from agents.calling import ControlRefusal, ControlRowState, callers_group
from agents.member import INVITATION_SECONDS

from hopin.config.constants import ErrorReason, SignalType
from hopin.participation.vocabulary import ParticipationSignal
from tests.participation.support.own_accounts import (
    AGENT,
    NAME,
    OWNER,
    acceptance_of,
    agent_calls,
    agent_calls_and_listens,
    agent_listens,
    agent_stops_listening,
    control_shown_to,
    full_told_to,
    let_reads_finish,
    offers_sent_to,
)
from tests.participation.support.people import person_named
from tests.participation.support.speaking import announced_since
from tests.signaling.support.browsers import clear_sent
from tests.support.callers import callers_of
from tests.support.signaling_fakes import ROOM_LIMIT

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
def members(groups_of_seat):
    """The seat of `guest` belongs to the owner's callers group, the seat of `stranger` does not."""
    groups_of_seat["guest"] = callers_of(OWNER)
    groups_of_seat["stranger"] = frozenset({"/apps/hopin"})


async def owner_and_member(link):
    """The owner hosts a call that a member of the owner's callers group has joined."""
    owner = await link.join(OWNER)
    member = await link.join("guest", owner.room_id)
    return owner, member


def kinds_of_frames_sent_to(browser):
    frames = browser.frames(ParticipationSignal.AGENT_OFFERS, ParticipationSignal.AGENT_REFUSED)
    return [frame["type"] for frame in frames]


def refusals_sent_to(browser):
    return [frame["reason"] for frame in browser.frames(ParticipationSignal.AGENT_REFUSED)]


async def add(browser, key):
    await browser.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": key})
    await let_reads_finish()


class TestWhoIsOfferedTheAgent:
    @pytest.mark.usefixtures("members")
    async def test_a_member_of_the_owners_callers_group_is_offered_the_agent_while_its_owner_sits_in_the_call(
        self, link, participation, listeners
    ):
        """CALL-332: A seat of someone who may call the agent lists it as available while its owner sits in the call."""
        _owner, member = await owner_and_member(link)

        await agent_calls(participation)
        await agent_listens(participation, listeners)
        await let_reads_finish()

        [offer] = offers_sent_to(member)
        assert (offer["name"], offer["state"]) == (NAME, ControlRowState.AVAILABLE.value)

    @pytest.mark.usefixtures("members")
    async def test_an_agent_with_a_lease_and_no_listen_is_offered_to_nobody(self, link, participation):
        """CALL-335: An agent whose lease runs but which listens on no stream of its standing is offered to no seat."""
        _owner, member = await owner_and_member(link)

        await agent_calls(participation)
        await let_reads_finish()

        assert offers_sent_to(member) == []

    @pytest.mark.usefixtures("members")
    async def test_a_listen_that_ends_without_a_next_one_drops_the_offer_on_every_seat_that_showed_it(
        self, link, participation, listeners, groups_of_seat
    ):
        """CALL-51: A listen that ends without a next one drops the offer on every seat that showed it."""
        groups_of_seat["second"] = callers_of(OWNER)
        owner = await link.join(OWNER)
        first = await link.join("guest", owner.room_id)
        second = await link.join("second", owner.room_id)
        await agent_calls(participation)
        await agent_listens(participation, listeners)
        await let_reads_finish()
        assert [offer["name"] for offer in offers_sent_to(first) + offers_sent_to(second)] == [NAME, NAME]

        await agent_stops_listening(participation, listeners)
        await let_reads_finish()

        assert (offers_sent_to(first), offers_sent_to(second)) == ([], [])

    @pytest.mark.usefixtures("members")
    async def test_a_seat_outside_the_owners_callers_group_is_offered_nothing(self, link, participation, listeners):
        """CALL-332: A seat of someone who may not call the agent lists it nowhere."""
        owner = await link.join(OWNER)
        stranger = await link.join("stranger", owner.room_id)

        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()

        assert offers_sent_to(stranger) is None

    @pytest.mark.usefixtures("members")
    async def test_nobody_is_offered_the_agent_in_a_call_its_owner_is_not_in(self, link, participation, listeners):
        elsewhere = await link.join("guest")

        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()

        assert offers_sent_to(elsewhere) == []

    @pytest.mark.usefixtures("members")
    async def test_the_offer_goes_when_the_owner_leaves_the_call(self, link, participation, listeners):
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()

        await owner.drop(code=1000)

        assert offers_sent_to(member) == []

    @pytest.mark.parametrize(
        ("groups", "shown"),
        [
            pytest.param(callers_of(OWNER), True, id="a_holder_of_the_owners_group"),
            pytest.param(callers_of("another-owner"), True, id="a_holder_of_another_owners_group"),
            pytest.param(frozenset({callers_group(OWNER).rpartition("/")[0]}), None, id="the_parent_group_alone"),
            pytest.param(frozenset({f"{callers_group(OWNER)}/sub"}), None, id="a_subgroup_alone"),
            pytest.param(frozenset(), None, id="no_group"),
        ],
    )
    async def test_call_329_the_control_shows_to_the_host_and_a_holder_of_any_owners_group_with_no_agent_listed(
        self, link, groups_of_seat, groups, shown
    ):
        """CALL-329: The call's host and a holder of any owner's callers group are shown the control with no agent
        listed."""
        groups_of_seat["guest"] = groups
        host = await link.join("host")
        guest = await link.join("guest", host.room_id)
        await let_reads_finish()

        assert (control_shown_to(host), control_shown_to(guest)) == (True, shown)
        assert offers_sent_to(host) == []

    @pytest.mark.usefixtures("members")
    async def test_a_group_read_that_fails_offers_nothing_and_asks_again_at_the_next_offer_trigger(
        self, link, participation, groups_of_seat, group_reads, listeners
    ):
        owner = await link.join(OWNER)
        groups_of_seat["guest"] = None
        member = await link.join("guest", owner.room_id)
        await let_reads_finish()
        reads_before = group_reads.count("guest")
        offers_before = offers_sent_to(member)

        groups_of_seat["guest"] = callers_of(OWNER)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()

        assert (reads_before, offers_before, offers_sent_to(member)[0]["name"]) == (1, None, NAME)


async def arrange_non_member_with_owner_absent(link, owner, member, participation, listeners, groups_of_seat, offer):
    stranger = await link.join("stranger", owner.room_id)
    await owner.drop(code=1000)
    return stranger


async def arrange_not_listening_with_place_full(link, owner, member, participation, listeners, groups_of_seat, offer):
    await agent_stops_listening(participation, listeners)
    for number in range(ROOM_LIMIT - 2):
        await link.join(f"person{number}", owner.room_id)
    return member


async def arrange_other_invitation_with_owner_parked(
    link, owner, member, participation, listeners, groups_of_seat, offer
):
    groups_of_seat["second"] = callers_of(OWNER)
    second = await link.join("second", owner.room_id)
    await add(second, offer["agent_key"])
    await owner.drop()
    return member


@pytest.mark.usefixtures("members")
class TestAnAdd:
    async def test_an_add_of_a_non_member_is_not_adder_and_opens_no_invitation(self, link, participation, listeners):
        owner = await link.join(OWNER)
        member = await link.join("guest", owner.room_id)
        stranger = await link.join("stranger", owner.room_id)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)

        await add(stranger, offer["agent_key"])

        assert refusals_sent_to(stranger) == [ControlRefusal.NOT_ALLOWED.value]
        assert await participation.standings_of(AGENT) == ()

    async def test_an_add_of_a_seat_that_joined_the_group_after_an_earlier_read_is_accepted(
        self, link, participation, groups_of_seat, listeners
    ):
        owner = await link.join(OWNER)
        member = await link.join("guest", owner.room_id)
        stranger = await link.join("stranger", owner.room_id)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["stranger"] = callers_of(OWNER)

        await add(stranger, offer["agent_key"])

        assert (refusals_sent_to(stranger), len(await participation.standings_of(AGENT))) == ([], 1)

    async def test_an_add_of_an_agent_that_does_not_listen_is_refused_not_listening_and_opens_no_invitation(
        self, link, participation, listeners
    ):
        """CALL-336 (CALLING-1): An add of an agent that does not listen on its standing is refused."""
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await agent_stops_listening(participation, listeners)
        await let_reads_finish()

        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), await participation.standings_of(AGENT)) == (
            [ControlRefusal.AGENT_UNAVAILABLE.value],
            (),
        )

    async def test_an_add_opens_an_invitation_the_adder_sees_pending_and_no_other_member_is_offered(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-339 (CALLING-5): The caller's row shows the agent as inviting, and no other person is offered it
        meanwhile."""
        groups_of_seat["second"] = callers_of(OWNER)
        owner, member = await owner_and_member(link)
        second = await link.join("second", owner.room_id)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)

        await add(member, offer["agent_key"])

        assert [offers_sent_to(member)[0]["state"], offers_sent_to(second)] == [ControlRowState.INVITING.value, []]
        [standing] = await participation.standings_of(AGENT)
        assert standing.state.value == "invited"

    async def test_a_repeated_add_by_the_inviting_seat_returns_its_invitation_with_its_id_and_timer_and_no_refusal(
        self, link, participation, listeners, scheduler
    ):
        """CALL-338 (CALLING-6): A repeated add by the person who made the open invitation returns that invitation and
        changes nothing."""
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await add(member, offer["agent_key"])
        [standing] = await participation.standings_of(AGENT)
        timers = scheduler.pending_timers()

        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), await participation.standings_of(AGENT), scheduler.pending_timers()) == (
            [],
            (standing,),
            timers,
        )

    async def test_an_add_after_the_invitation_lapsed_opens_a_new_one_for_the_same_seat(
        self, link, participation, listeners, scheduler
    ):
        """CALL-51 (CALLING-6): An add after the invitation ran out opens a new invitation."""
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await add(member, offer["agent_key"])
        [first] = await participation.standings_of(AGENT)
        await scheduler.advance(INVITATION_SECONDS - 1)
        await agent_calls(participation)  # the agent keeps calling, so its lease holds
        await scheduler.advance(1)

        await add(member, offer["agent_key"])

        [second] = await participation.standings_of(AGENT)
        assert (refusals_sent_to(member), second.invitation.invitation_id != first.invitation.invitation_id) == (
            [],
            True,
        )

    async def test_an_add_of_an_agent_that_is_joined_is_refused_already_there(self, link, participation, listeners):
        """CALL-51 (CALLING-4): An add of an agent already in the call is refused."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await add(member, offer["agent_key"])
        [standing] = await participation.standings_of(AGENT)
        await participation.accept(
            AGENT, acceptance_of(owner.room_id, standing.invitation.invitation_id, standing.invitation.epoch), None
        )

        await add(member, offer["agent_key"])

        assert refusals_sent_to(member) == [ControlRefusal.AGENT_UNAVAILABLE.value]

    async def test_an_add_by_another_person_while_an_invitation_is_open_is_refused_invited_by_another(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-51 (CALLING-5): An add while another person's invitation is open is refused, and it stays."""
        groups_of_seat["second"] = callers_of(OWNER)
        owner, member = await owner_and_member(link)
        second = await link.join("second", owner.room_id)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await add(member, offer["agent_key"])
        [standing] = await participation.standings_of(AGENT)

        await add(second, offer["agent_key"])

        assert (refusals_sent_to(second), await participation.standings_of(AGENT)) == (
            [ControlRefusal.AGENT_UNAVAILABLE.value],
            (standing,),
        )

    async def test_the_callers_second_seat_adding_while_their_invitation_is_open_shares_it(
        self, link, participation, listeners
    ):
        """CALL-338, CALL-339 (CALLING-5): The person who called is the caller at each of their seats: a second seat's
        add meets their own invitation and changes nothing, and the row shows the agent as inviting at both."""
        owner = await link.join(OWNER)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(owner)
        await add(owner, offer["agent_key"])
        [standing] = await participation.standings_of(AGENT)
        second_seat = await link.join(OWNER, owner.room_id)
        await let_reads_finish()

        await add(second_seat, offer["agent_key"])

        assert (refusals_sent_to(second_seat), await participation.standings_of(AGENT)) == ([], (standing,))
        assert [offers_sent_to(seat)[0]["state"] for seat in (owner, second_seat)] == [
            ControlRowState.INVITING.value
        ] * 2

    async def test_an_add_while_the_owners_seat_sponsors_another_agent_opens_an_invitation(
        self, link, participation, listeners
    ):
        """CALL-333: A seat sponsors every agent of its owner the call has places for, so the other agent is offered."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await participation.dial_in(person_named(OWNER), owner.room_id, "Codex")
        await let_reads_finish()
        [offer] = offers_sent_to(member)

        await add(member, offer["agent_key"])

        assert (
            refusals_sent_to(member),
            [standing.state.value for standing in await participation.standings_of(AGENT)],
        ) == (
            [],
            ["invited"],
        )

    async def test_an_add_into_a_full_call_is_busy_and_the_offer_is_gone_and_the_call_is_told_full(
        self, link, participation, listeners
    ):
        """CALL-334, CALL-341: Place full is shown when no place of the call is free, for people and agents alike."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        for number in range(ROOM_LIMIT - 2):
            await link.join(f"person{number}", owner.room_id)

        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), offers_sent_to(member), full_told_to(member)) == (
            [ControlRefusal.PLACE_FULL.value],
            [],
            True,
        )

    async def test_a_call_with_free_places_is_not_told_full(self, link, participation, listeners):
        """CALL-51: Place full is not shown while a place of the call is free."""
        _owner, member = await owner_and_member(link)

        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()

        assert full_told_to(member) is False

    async def test_an_add_with_the_owner_on_two_seats_is_refused_owner_absent(self, link, participation, listeners):
        """CALL-326, CALL-341: An add by a seat while the owner holds two seats in the call is refused owner absent."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await link.join(OWNER, owner.room_id)

        await add(member, offer["agent_key"])

        assert refusals_sent_to(member) == [ControlRefusal.OWNER_ABSENT.value]

    async def test_an_add_of_the_row_shown_before_the_owners_seat_dropped_is_refused_owner_absent(
        self, link, participation, listeners
    ):
        """CALL-324: An add from a row shown just before the owner's seat waited to resume reads owner absent."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await owner.drop()

        await add(member, offer["agent_key"])

        assert refusals_sent_to(member) == [ControlRefusal.OWNER_ABSENT.value]

    async def test_the_offer_goes_while_the_owners_seat_waits_to_resume_and_returns_when_it_resumes(
        self, link, participation, listeners
    ):
        """CALL-324: While the owner's one seat waits to resume the agent is not listed; it is listed again when the
        seat resumes."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        known = asyncio.all_tasks()
        await owner.drop()
        await announced_since(known)
        waiting = offers_sent_to(member)
        known = asyncio.all_tasks()
        await owner.resume()
        await owner.accept_resumption()
        await announced_since(known | set(link.tasks.values()))

        assert (waiting, [offer["name"] for offer in offers_sent_to(member)]) == ([], [NAME])

    async def test_the_inviters_row_stays_inviting_when_the_owner_takes_a_second_seat(
        self, link, participation, listeners
    ):
        """CALL-325 (CALLING-5): The row of the person whose invitation is open stays inviting at each of their seats,
        whatever seats the owner holds."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await add(member, offer["agent_key"])

        await link.join(OWNER, owner.room_id)
        await let_reads_finish()

        assert [(each["name"], each["state"]) for each in offers_sent_to(member)] == [
            (NAME, ControlRowState.INVITING.value)
        ]

    async def test_an_add_while_the_owner_has_no_seat_is_refused_no_seat(self, link, participation, listeners):
        """CALL-332: An add while the agent's owner has no seat in the call is refused."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        await owner.drop(code=1000)

        await add(member, offer["agent_key"])

        assert refusals_sent_to(member) == [ControlRefusal.OWNER_ABSENT.value]

    @pytest.mark.parametrize(
        ("arrange", "refusal"),
        [
            pytest.param(
                arrange_non_member_with_owner_absent, ControlRefusal.NOT_ALLOWED, id="non_member_before_owner"
            ),
            pytest.param(
                arrange_not_listening_with_place_full, ControlRefusal.AGENT_UNAVAILABLE, id="listening_before_seat"
            ),
            pytest.param(
                arrange_other_invitation_with_owner_parked,
                ControlRefusal.AGENT_UNAVAILABLE,
                id="invitation_before_owner",
            ),
        ],
    )
    async def test_when_several_refusals_hold_the_first_in_the_standards_order_shows(
        self, link, participation, groups_of_seat, listeners, arrange, refusal
    ):
        """CALL-337, CALL-340, CALL-341 (CALLING-1 to 6): The adder's membership, the agent's listen and the open
        invitation of another seat come before the owner's seat and a free place, and the refused add carries that
        refusal's token."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)

        adder = await arrange(link, owner, member, participation, listeners, groups_of_seat, offer)
        await add(adder, offer["agent_key"])

        assert refusals_sent_to(adder) == [refusal.value]

    async def test_an_add_of_a_key_no_agent_holds_is_gone(self, link, participation):
        _owner, member = await owner_and_member(link)

        await add(member, "no-such-key")

        assert refusals_sent_to(member) == [ControlRefusal.AGENT_UNAVAILABLE.value]

    async def test_an_add_while_the_groups_cannot_be_read_is_unavailable_to_the_adder_alone(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-341, CALL-450: An add while the adder's groups cannot be read tells the adder alone to try again."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["guest"] = None

        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), refusals_sent_to(owner)) == ([ControlRefusal.TRY_AGAIN.value], [])

    async def test_the_row_stays_after_a_failed_read_so_the_next_press_calls(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-485, CALL-348, CALL-450: a failed read refuses each press and keeps the offer, which calls the agent
        once the read succeeds."""
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["guest"] = None

        await add(member, offer["agent_key"])
        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), offers_sent_to(member), await participation.standings_of(AGENT)) == (
            [ControlRefusal.TRY_AGAIN.value] * 2,
            [offer],
            (),
        )

        groups_of_seat["guest"] = callers_of(OWNER)
        await add(member, offer["agent_key"])

        [standing] = await participation.standings_of(AGENT)
        assert standing.invitation is not None

    async def test_the_next_read_after_a_failed_one_takes_the_offer_of_a_revoked_member(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-485: the groups a failed read leaves are due, and a read that finds the group gone takes the row."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["guest"] = None
        await add(member, offer["agent_key"])
        groups_of_seat["guest"] = frozenset()

        await link.join("stranger", owner.room_id)
        await let_reads_finish()

        assert offers_sent_to(member) == []

    async def test_an_add_after_the_member_left_the_group_is_not_adder_and_the_offer_goes(
        self, link, participation, groups_of_seat, listeners
    ):
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["guest"] = frozenset()

        await add(member, offer["agent_key"])

        assert (refusals_sent_to(member), offers_sent_to(member)) == ([ControlRefusal.NOT_ALLOWED.value], [])

    async def test_a_refused_add_that_changes_the_offers_sends_the_offers_before_the_refusal(
        self, link, participation, groups_of_seat, listeners
    ):
        """CALL-343: A refusal that changes the offers follows the offers frame, so a later offers frame is later."""
        _owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        groups_of_seat["guest"] = frozenset()
        clear_sent(member)

        await add(member, offer["agent_key"])

        assert kinds_of_frames_sent_to(member) == [
            ParticipationSignal.AGENT_OFFERS.value,
            ParticipationSignal.AGENT_REFUSED.value,
        ]

    async def test_a_refused_add_that_changes_no_offers_sends_only_the_refusal(self, link, participation, listeners):
        """CALL-51: A refusal that changes no offers is the only frame the add sends."""
        owner, member = await owner_and_member(link)
        await agent_calls_and_listens(participation, listeners)
        await let_reads_finish()
        [offer] = offers_sent_to(member)
        known = asyncio.all_tasks()
        await owner.drop()
        await announced_since(known)
        clear_sent(member)

        await add(member, offer["agent_key"])

        assert kinds_of_frames_sent_to(member) == [ParticipationSignal.AGENT_REFUSED.value]

    async def test_an_add_without_a_key_is_an_invalid_message(self, link, participation):
        _owner, member = await owner_and_member(link)

        await member.say({"type": ParticipationSignal.AGENT_ADD.value})

        assert member.frames(SignalType.ERROR)[-1]["reason"] == ErrorReason.INVALID_MESSAGE.value
