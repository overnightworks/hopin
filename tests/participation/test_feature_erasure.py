"""What an erasure of an account does with the lines said under it in the joined agents' chat windows: it counts them,
lists them in the export and takes them out, at participation's real feature and the real handler."""

from collections import Counter

import pytest
import pytest_asyncio

from hopin.config.constants import SignalType
from hopin.participation.memberships import AGENT_ADDERS_GROUP
from hopin.participation.vocabulary import AgentRefusal, ParticipationSignal
from tests.participation.support.hearing_scene import heard
from tests.participation.support.own_accounts import (
    AGENT,
    NAME,
    acceptance_of,
    agent_calls_and_listens,
    let_reads_finish,
    offers_sent_to,
)
from tests.participation.support.people import person_named, room_of
from tests.participation.support.speaking import LONG, SENTENCE_MS, speak, waiting_to_speak
from tests.signaling.support.browsers import host_and_guest
from tests.support.dialed_call import serving_dialed_call
from tests.support.fake_issuer import FakeIssuer
from tests.support.people_export import ask, counted, erase, people_token, read_archive
from tests.support.sign_in_settings import TEST_PEOPLE_REALM
from tests.support.signaling_fakes import StagingFeature, WitnessFeatureBuilder

pytestmark = [pytest.mark.integration, pytest.mark.hears]

OWNER = "olga"
ADD_ADDER = {OWNER: frozenset({AGENT_ADDERS_GROUP})}


def chat(text):
    return {"type": ParticipationSignal.LINE_FOR_AGENTS.value, "text": text}


async def dial(participation, browser, name="Claude"):
    return await participation.dial_in(person_named(browser.name), room_of(browser), name)


def window_of(participation, browser):
    return participation.read_window(person_named(browser.name), room_of(browser))


def texts(participation, browser):
    return [line.text for line in window_of(participation, browser).lines]


def lines_listed(holdings):
    """The export's `chat_lines` as (text, kind, spoken), in the order they stand."""
    return [(entry["text"], entry["kind"], entry["spoken"]) for entry in holdings.features.data.get("chat_lines", ())]


def withheld_of(holdings):
    return {(entry.kind, entry.reason.value): entry.count for entry in holdings.features.withheld}


def the_persons_lines(count, windows=0):
    return {"chat_line": count}, {("chat_window", "redact"): windows}


@pytest.fixture(autouse=True)
def members(groups_of_seat):
    groups_of_seat.update(ADD_ADDER)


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
        assert counted(holdings) == the_persons_lines(4, windows=1)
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


@pytest_asyncio.fixture
async def owned_agent(link, participation, listeners):
    """A call of a host and the owner, in which the owner added their agent that has an account of its own; the agent is
    joined, bound to the owner's seat."""
    host = await link.join("host")
    owner = await link.join(OWNER, room_of(host))
    await agent_calls_and_listens(participation, listeners, owner=OWNER)
    await let_reads_finish()
    [offer] = offers_sent_to(owner)
    await owner.say({"type": ParticipationSignal.AGENT_ADD.value, "agent_key": offer["agent_key"]})
    await let_reads_finish()
    [standing] = await participation.standings_of(AGENT)
    invitation = standing.invitation
    await participation.accept(AGENT, acceptance_of(room_of(host), invitation.invitation_id, invitation.epoch), None)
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

        assert counted(holdings) == the_persons_lines(1)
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

        assert counted(holdings) == the_persons_lines(1, windows=1)
        [kept] = window_of(participation, host).lines
        assert (kept.text, kept.name) == ("owned agent line", NAME)

    async def test_call_244_the_erasure_of_the_agents_own_account_takes_its_lines_out_of_every_window(
        self, handler, participation, owned_agent
    ):
        """CALL-244: An agent with an account of its own is a target; its lines leave every window, its own included,
        and only other people's windows count as kept; its place stays."""
        host, owner = owned_agent
        await dial(participation, host, "Salieri")
        await owner.say(chat("olga line"))
        await participation.say(AGENT, room_of(host), "owned agent line")

        holdings = await handler.holdings_of(AGENT.subject)
        await handler.erase(AGENT.subject)

        assert counted(holdings) == the_persons_lines(1, windows=1)
        assert texts(participation, host) == ["olga line"]
        assert [line.text for line in participation.read_window(AGENT, room_of(host)).lines] == ["olga line"]

    async def test_call_244_the_erased_agents_waiting_sentence_is_not_refused_while_its_place_stays(
        self, handler, participation, owned_agent, scheduler
    ):
        """CALL-244: An agent with an account of its own that stays joined keeps speaking: its sentence waiting behind
        the playing one is not answered as gone and starts once the playing one ends."""
        host, _ = owned_agent
        await speak(participation, "playing", who=AGENT, room_id=room_of(host))
        waiting = await waiting_to_speak(participation, "waiting", who=AGENT, room_id=room_of(host))

        await handler.erase(AGENT.subject)
        await scheduler.advance(SENTENCE_MS / 1000)

        assert await waiting is not AgentRefusal.GONE


@pytest.fixture
def adding_call(sign_in_settings):
    """HopIn with participation and a feature that keeps a section in the room, as the quiz does."""
    sign_in = sign_in_settings()
    with serving_dialed_call(
        sign_in,
        FakeIssuer(sign_in),
        more_call_features=(WitnessFeatureBuilder(StagingFeature()),),
        realm=TEST_PEOPLE_REALM,
    ) as call:
        yield call


def said_by(member, owner, text):
    """The member's line for the agents, once the server has taken it: the owner hears the media state sent after it."""
    member.send(chat(text))
    member.send({"type": SignalType.MEDIA_STATE.value, "audio": True, "video": True})
    owner.frame_of_type(SignalType.MEDIA_STATE.value)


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
            said_by(member, owner, text)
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
