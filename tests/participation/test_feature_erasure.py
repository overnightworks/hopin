"""What an erasure of an account does with the lines said under it in the joined agents' chat windows: it counts them,
lists them in the export and takes them out, at participation's real feature and the real handler."""

import asyncio
import threading
from collections import Counter
from typing import NamedTuple

import pytest
import pytest_asyncio
from agents.member import LEASE_SECONDS, DeclineInvitationRefusal
from logline.testing import captured

from hopin.participation.participants import DialedAgent
from hopin.participation.vocabulary import AgentRefusal, ParticipationSignal
from hopin.signaling.scheduler import DeadlineKind
from tests.participation.support.figure_scene import accept_with
from tests.participation.support.hearing_scene import heard
from tests.participation.support.own_accounts import (
    AGENT,
    NAME,
    HeldRead,
    acceptance_of,
    agent_calls_and_listens,
    busy_decline_of,
    ended_rows_told_to,
    let_reads_finish,
    let_reads_start,
    offers_sent_to,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import LONG, SENTENCE_MS, speak, waiting_to_speak
from tests.participation.support.video_scene import (
    ENDED_EVENT,
    FIRST,
    VIDEO_SCOPE,
    AtThePeopleRoutesWithVideo,
    accepted,
    exchanges_for,
    held_back,
    two_openings_on_one_exchange,
)
from tests.participation.support.windows import chat, dial, said, window_of
from tests.signaling.support.browsers import host_and_guest
from tests.support.people_export import ask, counted, erase, exported, people_token, read_archive, withheld_counts
from tests.support.sign_in_settings import TEST_PEOPLE_REALM
from tests.support.signaling_fakes import RoomGate, StagingFeature

pytestmark = [pytest.mark.integration, pytest.mark.hears]

OWNER = "olga"


def texts(participation, browser):
    return [line.text for line in window_of(participation, browser).lines]


def lines_listed(holdings):
    """The export's `chat_lines` as (text, kind, spoken), in the order they stand."""
    return [(entry["text"], entry["kind"], entry["spoken"]) for entry in holdings.features.data.get("chat_lines", ())]


def withheld_of(holdings):
    return {(entry.kind, entry.reason.value): entry.count for entry in holdings.features.withheld}


def the_persons_lines(count, windows=0, *, places=0, registrations=0, tokens=0, owned=0, owned_tokens=0):
    """What an erasure counts of an account: its lines and the windows that keep them, and the agent places, the
    registrations, the held hearing tokens and the owned registrations with their hearing tokens the participation
    holds."""
    return (
        {"chat_line": count, "agent_place": places, "agent_registration": registrations, "hearing_token": tokens},
        {
            ("chat_window", "redact"): windows,
            ("agent_owner", "redact"): owned,
            ("hearing_token", "redact"): owned_tokens,
        },
    )


def deadlines_naming_the_agent(deadlines):
    return {kind for kind, key in deadlines.pending_keys if AGENT.subject in key}


@pytest.mark.asyncio
class TestTheLinesOfAPersonInOtherPeoplesWindows:
    async def test_call_244_a_dry_run_counts_the_lines_and_the_windows_that_hold_them_and_changes_nothing(
        self, link, handler, participation, window_changes
    ):
        """CALL-244: An erasure counts each line once and each window that held one as redact; a dry run changes
        nothing, an erasure takes the person's lines out and every other line keeps its seq."""
        host, guest = await host_and_guest(link)
        olga = await link.join(OWNER, room_of(host))
        for browser in (host, guest):
            await dial(participation, browser)
        for speaker, text in [(olga, "one"), (host, "between"), (olga, "two")]:
            await speaker.say(chat(text))
        window_changes.clear()

        dry = await handler.holdings_of(OWNER)
        assert (counted(dry), texts(participation, guest), window_changes) == (
            the_persons_lines(2, windows=2),
            ["one", "between", "two"],
            [],
        )
        erased = await handler.erase(OWNER)
        after = await handler.holdings_of(OWNER)

        assert counted(erased) == the_persons_lines(2, windows=2)
        for browser in (host, guest):
            read = window_of(participation, browser)
            assert [(line.seq, line.text) for line in read.lines] == [(2, "between")]
            assert read.starts_at == 2
        assert counted(after) == the_persons_lines(0)

    async def test_call_244_a_person_who_left_the_room_still_has_their_lines_counted_and_taken_out(
        self, link, handler, participation
    ):
        """CALL-244: The windows are reached in a room with no section of any feature, and for a person who left."""
        host, guest = await host_and_guest(link)
        await dial(participation, host)
        await guest.say(chat("bye"))
        await guest.drop(code=1000)

        dry = await handler.holdings_of("guest")
        await handler.erase("guest")

        assert counted(dry) == the_persons_lines(1, windows=1)
        assert texts(participation, host) == []

    async def test_call_244_a_hosting_person_ends_the_call_with_the_windows_and_counts_no_window_as_kept(
        self, link, handler, participation
    ):
        """CALL-244: A call the erasure ends counts the lines and no chat_window redact; the call counts as ended."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest)
        await host.say(chat("one"))

        holdings = await handler.holdings_of("host")
        await handler.erase("host")

        assert (counted(holdings), holdings.calls) == (the_persons_lines(1), 1)
        assert participation.read_window(person_named("guest"), room_of(guest)) is None

    async def test_call_244_an_agent_whose_window_lost_a_line_is_told_once(
        self, link, handler, participation, window_changes
    ):
        """CALL-244: Every change tells the agent whose window changed once."""
        host, guest = await host_and_guest(link)
        third = await link.join("third", room_of(host))
        for browser in (host, third):
            await dial(participation, browser)
        for text in ("one", "two"):
            await guest.say(chat(text))
        window_changes.clear()

        await handler.erase("guest")

        told = Counter(window_changes)
        assert [told[person_named(browser.name), room_of(host)] for browser in (host, third)] == [1, 1]


@pytest.mark.asyncio
class TestTheAgentsOfThePerson:
    async def test_call_244_the_persons_own_agents_lines_are_the_persons_in_every_window(
        self, link, handler, participation, scheduler
    ):
        """CALL-244: Its written lines and spoken sentences, and the person's own, count under chat_line, leave its own
        window and every other, and are listed with kind agent; the person's lines are not its own."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest, "Mozart")
        await dial(participation, host, "Salieri")
        await guest.say(chat("written"))
        await participation.say(person_named("guest"), room_of(guest), "agent writes")
        await speak(participation, "agent speaks", who=person_named("guest"), room_id=room_of(guest))
        await scheduler.advance(SENTENCE_MS / 1000)
        await heard(participation, guest.peer_id, "person speaks")
        await host.say(chat("host line"))
        written_by_the_person = window_of(participation, guest).lines[0]

        holdings = await handler.holdings_of("guest")
        await handler.erase("guest")

        assert written_by_the_person.own is False
        assert counted(holdings) == the_persons_lines(4, windows=1, places=1)
        assert lines_listed(holdings) == [
            ("written", "person", False),
            ("agent writes", "agent", False),
            ("agent speaks", "agent", True),
            ("person speaks", "person", True),
        ]
        assert texts(participation, host) == ["host line"]
        assert participation.read_window(person_named("guest"), room_of(guest)) is None

    async def test_call_244_a_sentence_the_persons_own_agent_is_speaking_leaves_no_line_in_any_window(
        self, link, handler, participation
    ):
        """CALL-244: The agent's playing sentence, cut by the erasure, enters no window of another person's agent and
        leaves nothing for a second dry run to count."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest, "Mozart")
        await dial(participation, host, "Salieri")
        await speak(participation, "agent speaks", render=LONG, who=person_named("guest"), room_id=room_of(guest))

        await handler.erase("guest")
        after = await handler.holdings_of("guest")

        assert (texts(participation, host), counted(after)) == ([], the_persons_lines(0))

    async def test_call_244_the_export_withholds_the_other_accounts_lines_of_the_persons_own_agents_window(
        self, link, handler, participation
    ):
        """CALL-244: The lines of other accounts that a window held under the account holds are withheld, each once, and
        none of them is listed."""
        host, guest = await host_and_guest(link)
        await dial(participation, guest, "Mozart")
        await dial(participation, host, "Salieri")
        await participation.say(person_named("guest"), room_of(guest), "mozart line")
        await host.say(chat("first"))
        await host.say(chat("second"))
        await participation.say(person_named("host"), room_of(host), "salieri line")

        holdings = await handler.holdings_of("guest")

        assert (withheld_of(holdings), lines_listed(holdings)) == (
            {("chat_line", "others"): 3},
            [("mozart line", "agent", False)],
        )

    async def test_call_244_lines_said_in_two_rooms_are_listed_once_each_by_room_in_the_order_said(
        self, link, handler, participation
    ):
        """CALL-244: The export lists each line once with its call, a call's lines together in the order said, and
        never another person's line; after the erasure nothing is left."""
        host_a = await link.join("host-a")
        host_b = await link.join("host-b")
        guest_a = await link.join("guest", room_of(host_a))
        guest_b = await link.join("guest", room_of(host_b))
        await dial(participation, host_a)
        await dial(participation, host_b)
        for browser, text in [(guest_a, "a1"), (guest_b, "b1"), (host_a, "not mine"), (guest_a, "a2"), (guest_b, "b2")]:
            await browser.say(chat(text))

        holdings = await handler.holdings_of("guest")
        await handler.erase("guest")
        after = await handler.holdings_of("guest")

        entries = holdings.features.data["chat_lines"]
        assert [(entry["call_id"], entry["text"]) for entry in entries] == [
            (room_of(host_a), "a1"),
            (room_of(host_a), "a2"),
            (room_of(host_b), "b1"),
            (room_of(host_b), "b2"),
        ]
        assert (counted(holdings), counted(after), dict(after.features.data)) == (
            the_persons_lines(4, windows=2),
            the_persons_lines(0),
            {},
        )


async def invite(participation, owner):
    """The owner adds the agent from its seat; the invitation that stands in the owner's call once the read is done."""
    [offer] = offers_sent_to(owner)
    await owner.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
    await let_reads_finish()
    [standing] = [item for item in await participation.standings_of(AGENT) if item.room_id == room_of(owner)]
    return standing.invitation


async def accept(participation, owner, invitation):
    return await participation.accept(
        AGENT, acceptance_of(room_of(owner), invitation.invitation_id, invitation.epoch), None
    )


@pytest_asyncio.fixture
async def listening_agent(link, participation, listeners):
    """A call of a host and the owner, in which the owner's agent that has an account of its own is registered and
    listens on its standing, so the owner is offered it."""
    host = await link.join("host")
    owner = await link.join(OWNER, room_of(host))
    await agent_calls_and_listens(participation, listeners, owner=OWNER)
    await let_reads_finish()
    return host, owner


@pytest_asyncio.fixture
async def owned_agent(participation, listening_agent):
    """The listening agent, added by the owner and joined, bound to the owner's seat."""
    host, owner = listening_agent
    await accept(participation, owner, await invite(participation, owner))
    return host, owner


@pytest.mark.asyncio
class TestAnAgentWithAnAccountOfItsOwn:
    async def test_call_244_the_owners_lines_in_its_window_count_as_the_owners_and_its_window_goes_with_the_seat(
        self, handler, participation, owned_agent
    ):
        """CALL-244: An agent bound to the person's seat holds the person's lines under chat_line and never under
        redact, and loses its place with the seat."""
        host, owner = owned_agent
        await owner.say(chat("mine"))

        holdings = await handler.holdings_of(OWNER)
        await handler.erase(OWNER)

        assert counted(holdings) == the_persons_lines(1, owned=1)
        assert participation.read_window(AGENT, room_of(host)) is None

    async def test_call_244_the_agents_own_lines_stay_under_its_name_when_its_owner_is_erased(
        self, handler, participation, owned_agent
    ):
        """CALL-244: A line of an agent with an account of its own is that account's, also when the person owns it."""
        host, owner = owned_agent
        await dial(participation, host, "Salieri")
        await dial(participation, owner, "Olga's own")
        await participation.say(person_named(OWNER), room_of(host), "own agent line")
        await participation.say(AGENT, room_of(host), "owned agent line")

        holdings = await handler.holdings_of(OWNER)
        await handler.erase(OWNER)

        assert counted(holdings) == the_persons_lines(1, windows=1, places=1, owned=1)
        [kept] = window_of(participation, host).lines
        assert (kept.text, kept.name) == ("owned agent line", NAME)

    async def test_call_244_the_erasure_of_the_agents_own_account_takes_its_lines_out_of_every_window(
        self, handler, participation, owned_agent
    ):
        """CALL-244: An agent with an account of its own is a target; its lines leave every window, and only other
        people's windows count as kept."""
        host, owner = owned_agent
        await dial(participation, host, "Salieri")
        await owner.say(chat("olga line"))
        await participation.say(AGENT, room_of(host), "owned agent line")

        holdings = await handler.holdings_of(AGENT.subject)
        await handler.erase(AGENT.subject)

        assert counted(holdings) == the_persons_lines(1, windows=1, places=1, registrations=1)
        assert texts(participation, host) == ["olga line"]


class TheAgentInTwoCalls(NamedTuple):
    host: object
    owner_where_joined: object
    owner_where_invited: object


@pytest_asyncio.fixture
async def agent_in_two_calls(link, participation, listeners):
    """The owner's agent that has an account of its own, joined in one call and invited to another."""
    host = await link.join("host-a")
    owner_where_joined = await link.join(OWNER, room_of(host))
    owner_where_invited = await link.join(OWNER, room_of(await link.join("host-b")))
    await agent_calls_and_listens(participation, listeners, owner=OWNER)
    await let_reads_finish()
    await accept(participation, owner_where_joined, await invite(participation, owner_where_joined))
    await invite(participation, owner_where_invited)
    return TheAgentInTwoCalls(host, owner_where_joined, owner_where_invited)


@pytest.mark.asyncio
class TestTheAgentStateAnErasureTakesOut:
    async def test_call_250_its_invitation_in_one_call_and_its_tile_in_another_end_with_its_speech_and_window(
        self, handler, participation, deadlines, agent_in_two_calls
    ):
        """CALL-250, CALL-251 and CALL-278: An erasure ends every place held under the account as a lease end does,
        in every call, and stops its speech before the lines leave; a dry run counts one place per call, then none."""
        host, _, owner_where_invited = agent_in_two_calls
        room_id = room_of(host)
        await dial(participation, host, "Salieri")
        await speak(participation, "playing", render=LONG, who=AGENT, room_id=room_id)
        waiting = await waiting_to_speak(participation, "waiting", who=AGENT, room_id=room_id)

        dry = await handler.holdings_of(AGENT.subject)
        await handler.erase(AGENT.subject)
        after = await handler.holdings_of(AGENT.subject)

        assert counted(dry) == the_persons_lines(0, places=2, registrations=1)
        assert await waiting is AgentRefusal.GONE
        assert (await participation.standings_of(AGENT), participation.read_window(AGENT, room_id)) == ((), None)
        assert (texts(participation, host), len(host.frames(ParticipationSignal.AGENT_LEFT))) == ([], 1)
        assert (counted(after), offers_sent_to(owner_where_invited)) == (the_persons_lines(0), [])
        assert ended_rows_told_to(owner_where_invited) == []
        assert deadlines_naming_the_agent(deadlines) == set()

    async def test_call_251_a_call_that_holds_only_an_epoch_of_the_account_is_counted_and_the_epoch_dropped(
        self, link, handler, participation
    ):
        """CALL-251: A place that ended leaves its epoch, which a dry run counts in its call and an erasure drops."""
        _, guest = await host_and_guest(link)
        await dial(participation, guest)
        await participation.leave(person_named("guest"), room_of(guest))
        await guest.drop(code=1000)

        dry = await handler.holdings_of("guest")
        await handler.erase("guest")

        assert (counted(dry), counted(await handler.holdings_of("guest"))) == (
            the_persons_lines(0, places=1),
            the_persons_lines(0),
        )

    async def test_call_250_the_persons_own_agent_leaves_before_its_seat_does_and_the_room_is_told_once(
        self, link, handler, participation
    ):
        """CALL-250: The person's own agent is held under the account, so it ends in the room pass; its tile leaves
        once for the others."""
        host, guest = await host_and_guest(link)
        mozart = await dial(participation, guest, "Mozart")

        dry = await handler.holdings_of("guest")
        await handler.erase("guest")

        assert counted(dry) == the_persons_lines(0, places=1)
        assert [frame["agent_id"] for frame in host.frames(ParticipationSignal.AGENT_LEFT)] == [mozart.agent_id]
        assert counted(await handler.holdings_of("guest")) == the_persons_lines(0)

    async def test_call_250_an_old_accept_and_an_old_decline_are_stale_after_the_drop_and_a_new_invitation_is_accepted(
        self, handler, participation, listeners, listening_agent
    ):
        """CALL-250: Invitation ids are fresh, so dropping the epoch lets no older accept or decline through."""
        _, owner = listening_agent
        old = await invite(participation, owner)
        room_id = room_of(owner)

        await handler.erase(AGENT.subject)
        await agent_calls_and_listens(participation, listeners, owner=OWNER)
        await let_reads_finish()
        new = await invite(participation, owner)
        declined = await participation.decline(AGENT, busy_decline_of(room_id, old.invitation_id, old.epoch))
        accepted_old = await accept(participation, owner, old)
        accepted_new = await accept(participation, owner, new)

        assert (declined, accepted_old, isinstance(accepted_new, DialedAgent)) == (
            DeclineInvitationRefusal.STALE_INVITATION,
            AgentRefusal.STALE_INVITATION,
            True,
        )

    async def test_call_250_an_erasure_ends_the_deadline_that_keeps_a_declined_invitations_outcome(
        self, handler, participation, deadlines, listening_agent
    ):
        """CALL-250: No deadline names an erased account, also the one that keeps an ended call for its inviter."""
        _, owner = listening_agent
        declined = await invite(participation, owner)
        await participation.decline(AGENT, busy_decline_of(room_of(owner), declined.invitation_id, declined.epoch))
        kept = deadlines_naming_the_agent(deadlines)

        await handler.erase(AGENT.subject)

        assert (DeadlineKind.INVITATION in kept, deadlines_naming_the_agent(deadlines)) == (True, set())

    async def test_call_252_a_registration_in_no_call_is_counted_and_ends_with_its_deadlines_and_its_offer(
        self, handler, deadlines, listening_agent
    ):
        """CALL-252: The erasure ends the account's registration and its lease; the call's next offers no longer list
        it."""
        _, owner = listening_agent
        before = (len(offers_sent_to(owner)), deadlines_naming_the_agent(deadlines))

        dry = await handler.holdings_of(AGENT.subject)
        await handler.erase(AGENT.subject)

        assert (before, counted(dry)) == ((1, {DeadlineKind.LEASE}), the_persons_lines(0, registrations=1))
        assert (counted(await handler.holdings_of(AGENT.subject)), offers_sent_to(owner)) == (
            the_persons_lines(0),
            [],
        )
        assert deadlines_naming_the_agent(deadlines) == set()

    async def test_call_252_a_token_held_after_the_lease_lapsed_is_counted_and_dropped(self, handler, held_hearing):
        """CALL-252: A hearing token outlives its agent's registration; the erasure counts and drops it."""
        held_hearing.accounts.add(AGENT.subject)

        dry = await handler.holdings_of(AGENT.subject)
        await handler.erase(AGENT.subject)

        assert (counted(dry), counted(await handler.holdings_of(AGENT.subject)), held_hearing.accounts) == (
            the_persons_lines(0, tokens=1),
            the_persons_lines(0),
            set(),
        )

    async def test_call_252_the_erasure_of_an_owner_ends_the_registration_and_hearing_token_it_owns_and_its_tile_leaves(
        self, handler, participation, owned_agent, held_hearing
    ):
        """CALL-252: A registration that names the account as owner, and its hearing token, are counted as redact and
        end."""
        host, _ = owned_agent
        held_hearing.accounts.add(AGENT.subject)

        dry = await handler.holdings_of(OWNER)
        await handler.erase(OWNER)

        assert counted(dry) == the_persons_lines(0, owned=1, owned_tokens=1)
        assert (
            counted(await handler.holdings_of(OWNER)),
            participation.is_live_agent(AGENT),
            held_hearing.accounts,
        ) == (the_persons_lines(0), False, set())
        assert len(host.frames(ParticipationSignal.AGENT_LEFT)) == 1

    async def test_call_250_an_add_whose_read_lands_between_the_room_pass_and_forget_ends_in_forget(
        self, handler, participation, deadlines, listening_agent, groups_of_seat, group_reads
    ):
        """CALL-250: What lands after the room pass, an invitation its deadline and its epoch included, ends when
        the process pass runs."""
        _, owner = listening_agent
        [offer] = offers_sent_to(owner)
        read = groups_of_seat[OWNER] = HeldRead()
        reads = len(group_reads)
        await owner.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
        await let_reads_start(group_reads, reads + 1)
        [host] = handler.features
        await host.take_out(AGENT.subject, frozenset())
        read.set()
        await let_reads_finish()
        invited = await participation.standings_of(AGENT)

        await host.forget(AGENT.subject)

        assert len(invited) == 1
        assert (
            await participation.standings_of(AGENT),
            counted(await handler.holdings_of(AGENT.subject)),
            deadlines_naming_the_agent(deadlines),
        ) == ((), the_persons_lines(0), set())


@pytest.mark.asyncio
class TestAnEndThatOverlapsAnother:
    async def test_call_250_a_lease_end_that_commits_after_the_room_pass_finds_no_place_and_changes_nothing(
        self, handler, scheduler, call_store, monkeypatch, owned_agent
    ):
        """CALL-250: A lease end whose room list was read before the room pass commits after it: the room is told
        once that the tile left, and no epoch row comes back."""
        host, _ = owned_agent
        gate = RoomGate(call_store, monkeypatch, room_of(host), parks=2)
        erasing = asyncio.create_task(handler.erase(AGENT.subject))
        await gate.until_held(1)
        leasing = asyncio.create_task(scheduler.advance(LEASE_SECONDS))
        await gate.until_held(2)

        gate.open()
        await asyncio.gather(erasing, leasing)

        assert len(host.frames(ParticipationSignal.AGENT_LEFT)) == 1
        assert counted(await handler.holdings_of(AGENT.subject)) == the_persons_lines(0)

    async def test_call_52_a_lease_end_whose_call_ended_after_its_room_list_leaves_no_place_or_epoch(
        self, handler, participation, scheduler, call_store, monkeypatch, owned_agent
    ):
        """CALL-273: A call that ends between a lease end's room list and its transition raises nothing."""
        host, _ = owned_agent
        gate = RoomGate(call_store, monkeypatch, room_of(host), parks=1)
        leasing = asyncio.create_task(scheduler.advance(LEASE_SECONDS))
        await gate.until_held(1)
        await handler.routing.end_room_unnamed(room_of(host))

        gate.open()
        await leasing

        assert (await participation.standings_of(AGENT), counted(await handler.holdings_of(AGENT.subject))) == (
            (),
            the_persons_lines(0),
        )

    async def test_call_52_an_owner_whose_seat_leaves_in_the_window_of_a_lease_end_leaves_no_invitation(
        self, handler, participation, scheduler, call_store, monkeypatch, listening_agent
    ):
        """CALL-277: The registration is gone while its lease end commits; the owner's departure ends the invitation
        and tells nobody."""
        host, owner = listening_agent
        await invite(participation, owner)
        gate = RoomGate(call_store, monkeypatch, room_of(host), parks=1)
        leasing = asyncio.create_task(scheduler.advance(LEASE_SECONDS))
        await gate.until_held(1)

        await owner.drop(code=1000)
        gate.open()
        await leasing

        assert await participation.standings_of(AGENT) == ()
        assert ended_rows_told_to(owner) == []

    async def test_call_52_an_invitation_that_lapses_in_the_window_of_a_lease_end_ends_with_no_tell(
        self, handler, participation, scheduler, call_store, monkeypatch, listening_agent
    ):
        """CALL-277: The invitation's inviter hears nothing of an invitation whose agent has no registration."""
        host, owner = listening_agent
        await scheduler.advance(10)
        await invite(participation, owner)
        gate = RoomGate(call_store, monkeypatch, room_of(host), parks=1)
        leasing = asyncio.create_task(scheduler.advance(LEASE_SECONDS - 10))
        await gate.until_held(1)

        await scheduler.advance(10)
        gate.open()
        await leasing

        assert await participation.standings_of(AGENT) == ()
        assert ended_rows_told_to(owner) == []


@pytest.fixture
def realm():
    return TEST_PEOPLE_REALM


@pytest.fixture
def call_feature():
    """A feature that keeps a section in the room, as the quiz does."""
    return StagingFeature()


def counts_of(answer):
    return (
        {kind["kind"]: kind["count"] for kind in answer["kinds"]},
        {(entry["kind"], entry["action"]): entry["count"] for entry in answer["affects_others"]},
    )


class TestARoomThatHoldsASectionToo:
    def test_call_244_a_room_with_a_section_and_windows_is_reached_once(self, joined_agent):
        """CALL-244: Each line counts and is listed once, and the erasure takes it out, over the real people routes."""
        call, owner, member = joined_agent.call, joined_agent.owner, joined_agent.member
        owner.send({"type": "stage", "line": "kept"})
        owner.frame_of_type("staged")
        for text in ("first", "second"):
            said(member, owner, text)
        subject = joined_agent.member_account.id
        token = people_token(call.issuer)

        dry = erase(call.client, subject, token, dry_run=True).json()
        _, export = read_archive(ask(call.client, subject, token).content)
        erased = erase(call.client, subject, token).json()
        after = erase(call.client, subject, token, dry_run=True).json()

        assert counts_of(dry)[0]["chat_line"] == counts_of(erased)[0]["chat_line"] == 2
        assert counts_of(dry)[1][("chat_window", "redact")] == 1
        assert [entry["text"] for entry in export["data"]["chat_lines"]] == ["first", "second"]
        assert joined_agent.entries() == []
        assert counts_of(after)[0]["chat_line"] == 0


@pytest.mark.hears_through_unreachable_speech
class TestTheHearingTokenOfAnOwnedAgent:
    def test_call_252_a_dry_run_of_the_owner_counts_the_token_of_its_agent_as_redact(self, joined_agent):
        """CALL-252: The hearing token of a registration that names the account as owner is counted as redact."""
        call = joined_agent.call

        dry = erase(call.client, joined_agent.owner_subject, people_token(call.issuer), dry_run=True).json()

        assert counts_of(dry)[1][("hearing_token", "redact")] == 1

    def test_call_252_the_erasure_of_the_owner_ends_the_token_of_its_agent_at_once(self, joined_agent):
        """CALL-252: The erasure of the owner ends the hearing token of every agent registration that names it as
        owner, so the agent's export holds no token afterwards."""
        call, agent = joined_agent.call, joined_agent.agent_subject
        before = withheld_counts(exported(call.client, agent, people_token(call.issuer)))

        erased = erase(call.client, joined_agent.owner_subject, people_token(call.issuer)).json()
        after = withheld_counts(exported(call.client, agent, people_token(call.issuer)))

        assert (before["hearing_token"], counts_of(erased)[1][("hearing_token", "redact")]) == (1, 1)
        assert "hearing_token" not in after


class TestTheKeptVideoTokenAndAnErasure(AtThePeopleRoutesWithVideo):
    @pytest.fixture
    def lines(self):
        with captured("hopin") as stream:
            yield stream

    def test_call_490_dry_runs_count_the_agents_token_and_as_redact_that_of_an_owners_agent(self, scene):
        """CALL-490."""
        accepted(scene, [FIRST])
        token = people_token(scene.call.issuer)

        agents = erase(scene.call.client, scene.agent_subject, token, dry_run=True).json()
        owners = erase(scene.call.client, scene.owner_subject, token, dry_run=True).json()

        assert (counts_of(agents)[0]["video_token"], counts_of(owners)[1][("video_token", "redact")]) == (1, 1)

    @pytest.mark.parametrize("erased", ["agent_subject", "owner_subject"], ids=["the-agent", "the-owner"])
    def test_call_490_an_erasure_with_a_session_open_ends_it_and_drops_the_token(
        self, scene, fake_video, lines, erased
    ):
        """CALL-490."""
        accepted(scene, [FIRST])
        session = fake_video.sessions.wait_for(1)
        session.wait_for_update()

        erase(scene.call.client, getattr(scene, erased), people_token(scene.call.issuer))

        session.wait_until_closed()
        assert lines.wait_for(ENDED_EVENT, timeout=10)
        export = exported(scene.call.client, scene.agent_subject, people_token(scene.call.issuer))
        assert ([line["outcome"] for line in lines.events(ENDED_EVENT)], "video_token" in withheld_counts(export)) == (
            ["ok"],
            False,
        )

    @pytest.mark.parametrize(("held_step", "upgrades"), [("exchange", 0), ("upgrade", 1)])
    def test_call_490_an_erasure_while_the_session_opens_keeps_nothing_and_the_opening_ends_ok(
        self, scene, fake_video, lines, held_step, upgrades
    ):
        """CALL-490."""
        release, asked = held_back(held_step, scene.call, fake_video)
        assert not accept_with(scene, looks=[FIRST]).is_error
        opening = threading.Thread(target=scene.call.pass_time, args=(0,))
        opening.start()
        assert asked.wait(10)

        erase(scene.call.client, scene.agent_subject, people_token(scene.call.issuer))
        release()
        opening.join(10)

        for session in fake_video.sessions:
            session.wait_until_closed()
        export = exported(scene.call.client, scene.agent_subject, people_token(scene.call.issuer))
        assert (
            [line["outcome"] for line in lines.events(ENDED_EVENT)],
            fake_video.upgrades,
            "video_token" in withheld_counts(export),
        ) == (["ok"], upgrades, False)

    def test_call_490_an_opening_that_waits_on_the_exchange_when_the_agent_is_erased_exchanges_nothing(
        self, scene, fake_video, lines, openings_started
    ):
        """CALL-490."""
        go_on = two_openings_on_one_exchange(scene, [FIRST], openings_started)

        erase(scene.call.client, scene.agent_subject, people_token(scene.call.issuer))
        go_on()

        export = exported(scene.call.client, scene.agent_subject, people_token(scene.call.issuer))
        assert (
            len(exchanges_for(scene.call, VIDEO_SCOPE)),
            fake_video.upgrades,
            [line["outcome"] for line in lines.events(ENDED_EVENT)],
            "video_token" in withheld_counts(export),
        ) == (1, 0, ["ok", "ok"], False)
