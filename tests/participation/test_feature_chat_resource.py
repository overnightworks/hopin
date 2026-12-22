"""The chat window as a resource at HopIn's real `/mcp` and `/ws`."""

import json

import pytest
from agents.member import LEASE_SECONDS, STANDING_URI
from mcp_types import INVALID_PARAMS

from hopin.agent.tools import JOIN_CALL, LEAVE_CALL, SAY
from hopin.config.constants import SignalType
from tests.participation.support.hearing_scene import entries_of, hear_one_sentence
from tests.participation.support.windows import said
from tests.support.agent_speak import TEXT, speak_until_it_ends
from tests.support.dialed_call import join_arguments, window_uri
from tests.support.sign_in_settings import TEST_ISSUER

pytestmark = pytest.mark.integration

LONE_SURROGATE = "\ud800"


def window_of(answer):
    """The window a successful read answered, as its JSON."""
    return json.loads(answer["result"]["contents"][0]["text"])


def is_unknown_resource(answer):
    return answer.get("error", {}).get("code") == INVALID_PARAMS


@pytest.fixture
def own_agent(dialed_call):
    """A person's own agent, joined in its person's call: the person's account, its token and its seat."""
    account, _, seat = dialed_call.seated()
    token = dialed_call.token(account)
    dialed_call.call(token, JOIN_CALL, join_arguments(seat))
    return account, token, seat


@pytest.fixture
def joined(scene):
    """The scene with the owner's agent, which has an account of its own, accepted."""
    scene.invite()
    scene.accept(scene.standings()[0])
    return scene


class TestListingTheWindows:
    def test_call_54_an_agent_with_an_account_of_its_own_lists_its_standing_and_its_window(self, joined):
        assert set(joined.call.listed(joined.token)) == {STANDING_URI, window_uri(joined.owner.room_id)}

    def test_call_54_a_persons_own_agent_lists_its_window_alone(self, dialed_call, own_agent):
        _, token, seat = own_agent

        assert dialed_call.listed(token) == [window_uri(seat.room_id)]

    def test_call_54_a_person_holding_two_places_lists_two_windows(self, dialed_call):
        account, login, first = dialed_call.seated()
        second = dialed_call.seat(login)
        token = dialed_call.token(account)
        for seat in (first, second):
            dialed_call.call(token, JOIN_CALL, join_arguments(seat))

        assert dialed_call.listed(token) == sorted(window_uri(seat.room_id) for seat in (first, second))


class TestReadingAWindow:
    def test_call_54_a_read_holds_the_lines_said_after_the_join_with_their_names_and_own_marks(
        self, dialed_call, own_agent
    ):
        """CALL-54, CALL-87: The read answers the window with seq, kind, name, text and own."""
        _, token, seat = own_agent
        other = dialed_call.seat(dialed_call.member()[1], seat.room_id)
        said(other, seat, "hello")
        dialed_call.call(token, SAY, {"room": seat.room_id, "text": "hi back"})

        window = window_of(dialed_call.window(token, seat.room_id))

        assert [(line["seq"], line["kind"], line["text"], line["own"]) for line in window["entries"]] == [
            (1, "person", "hello", False),
            (2, "agent", "hi back", True),
        ]
        assert window["starts_at"] == 1

    def test_call_430_a_persons_own_agent_reads_no_account_of_any_speaker(self, dialed_call, own_agent):
        """CALL-430: A person's own agent reads no account: the window's read names the speakers by their shown names
        only."""
        owner, token, seat = own_agent
        other_account, other_login = dialed_call.member()
        other = dialed_call.seat(other_login, seat.room_id)
        said(other, seat, "hello")
        dialed_call.call(token, SAY, {"room": seat.room_id, "text": "hi back"})

        answer = dialed_call.window(token, seat.room_id)

        assert (owner.id in json.dumps(answer), other_account.id in json.dumps(answer)) == (False, False)

    def test_call_54_a_line_that_cannot_be_read_takes_no_seq_and_the_read_still_answers(self, dialed_call, own_agent):
        """CALL-54, CALL-89: An empty line or one that does not encode as UTF-8 is not held and takes no seq."""
        _, token, seat = own_agent
        other = dialed_call.seat(dialed_call.member()[1], seat.room_id)
        said(other, seat, f"broken {LONE_SURROGATE}")
        said(other, seat, "fine")

        window = window_of(dialed_call.window(token, seat.room_id))

        assert [(line["seq"], line["text"]) for line in window["entries"]] == [(1, "fine")]


def agent_party(subject):
    """The party a line of the agent account `subject` names."""
    return {"principal": {"iss": TEST_ISSUER, "sub": subject}, "kind": "agent"}


@pytest.fixture
def talked(sponsored, fake_speech):
    """A call of the owner and a member with two agents that have accounts of their own, Mozart and Leonardo, and the
    member's own agent, after everyone has said something: Mozart aloud and in writing, the owner aloud, the member in
    writing and the member's own agent in writing; `own_token` is the token of that own agent."""
    call = sponsored.call
    sponsored.add_second_agent()
    sponsored.own_token = call.token(sponsored.member_account)
    call.call(sponsored.own_token, JOIN_CALL, join_arguments(sponsored.member))
    speak_until_it_ends(sponsored)
    call.call(sponsored.token, SAY, {"room": sponsored.owner.room_id, "text": "Geschrieben von Mozart"})
    hear_one_sentence(sponsored, fake_speech, "Guten Tag")
    said(sponsored.member, sponsored.owner, "Getippt")
    call.call(sponsored.own_token, SAY, {"room": sponsored.member.room_id, "text": "Vom eigenen Agenten"})
    return sponsored


@pytest.mark.hears_through_fake_speech
@pytest.mark.speaks_through_speech_origin
class TestWhoALineNames:
    @pytest.mark.parametrize("reader", ["token", "second_token"], ids=["the agent itself", "another agent account"])
    def test_call_430_only_a_line_of_an_agent_with_an_account_of_its_own_names_it(self, talked, reader):
        """CALL-430: An agent account reads `by` on each spoken and written line of an agent with an account of its own,
        and on no line of a person or of a person's own agent."""
        entries = entries_of(talked, getattr(talked, reader))

        mozart = agent_party(talked.agent_subject)
        assert [(entry["text"], entry["spoken"], entry.get("by")) for entry in entries] == [
            (TEXT, True, mozart),
            ("Geschrieben von Mozart", False, mozart),
            ("Guten Tag", True, None),
            ("Getippt", False, None),
            ("Vom eigenen Agenten", False, None),
        ]

    def test_call_430_a_persons_own_agent_reads_no_line_naming_anyone(self, talked):
        """CALL-430: A reader that is no agent account reads no party of a line."""
        entries = entries_of(talked, talked.own_token, talked.member.room_id)

        assert [(entry["text"], "by" in entry) for entry in entries] == [
            (TEXT, False),
            ("Geschrieben von Mozart", False),
            ("Getippt", False),
            ("Vom eigenen Agenten", False),
        ]


class TestWhatIsNotReadable:
    def test_call_54_another_principals_room_is_an_unknown_resource(self, dialed_call, own_agent):
        _, _, seat = own_agent
        stranger = dialed_call.token(dialed_call.member()[0])

        assert is_unknown_resource(dialed_call.window(stranger, seat.room_id))

    def test_call_54_the_room_of_an_invited_agent_is_an_unknown_resource(self, scene):
        scene.invite()

        assert is_unknown_resource(scene.call.window(scene.token, scene.owner.room_id))

    def test_call_54_a_room_the_agent_left_is_an_unknown_resource(self, dialed_call, own_agent):
        _, token, seat = own_agent
        dialed_call.call(token, LEAVE_CALL, {"room": seat.room_id})

        assert is_unknown_resource(dialed_call.window(token, seat.room_id))

    def test_call_54_a_room_that_ended_is_an_unknown_resource(self, dialed_call, own_agent):
        _, token, seat = own_agent
        seat.send({"type": SignalType.END_ROOM.value})
        seat.frame_of_type(SignalType.ROOM_CLOSED.value)

        assert is_unknown_resource(dialed_call.window(token, seat.room_id))

    def test_call_54_a_lease_that_ran_out_takes_the_window_with_it(self, joined):
        joined.call.pass_time(LEASE_SECONDS)

        assert is_unknown_resource(joined.call.window(joined.token, joined.owner.room_id))

    def test_call_54_the_sponsor_of_an_agent_with_an_account_of_its_own_reads_nothing_through_it(self, scene):
        """CALL-54, CALL-91: A place belongs to the person whose agent it is, never to the person who sponsors it."""
        account = scene.owner_account
        own_token = scene.call.token(account)
        scene.call.call(own_token, JOIN_CALL, join_arguments(scene.owner))
        scene.call.call(own_token, LEAVE_CALL, {"room": scene.owner.room_id})
        scene.invite()
        scene.accept(scene.standings()[0])

        answers = [scene.call.window(token, scene.owner.room_id) for token in (own_token, scene.token)]

        assert [is_unknown_resource(answer) for answer in answers] == [True, False]
