"""An agent with an account of its own, added by someone in the owner's callers group, at HopIn's `/mcp` and `/ws`."""

import asyncio
import json
import re

import pytest
from agents.calling import ControlOutcome, ControlRefusal
from agents.mcp_server.listen import ResourceChanges
from agents.mcp_wire import CALL_META_KEY
from agents.member import (
    ACCEPT_INVITATION_TOOL,
    DECLINE_INVITATION_TOOL,
    STANDING_URI,
    CallMeta,
    PlaceRef,
    RelayedCallRefusal,
    place_window_uri,
)
from logline.testing import captured

from hopin.agent.issuer_error import GROUP_READ_STEP
from hopin.agent.mcp import OFFERS_RECOMPUTE_TASK_NAME, PLACE_SIGNAL_FAILED_EVENT, PLACE_SIGNAL_TASK_NAME
from hopin.config.constants import MAX_PARTICIPANTS_PER_ROOM
from hopin.participation.feature import Participation
from hopin.participation.vocabulary import AgentRefusal, ParticipationSignal
from tests.signaling.support.browsers import SETTLE_TIMEOUT_SECONDS
from tests.support.agent_speak import speak
from tests.support.dialed_call import accept_arguments, decline_arguments
from tests.support.issuer import grant_groups
from tests.support.own_account_scene import STANDING_NOT_CHANGED

pytestmark = pytest.mark.integration

RECOMPUTE_FAILED_EVENT = "agent_offers_recompute.failed"

OFFERS = ParticipationSignal.AGENT_OFFERS.value
JOINED = ParticipationSignal.AGENT_JOINED.value
REFUSED = ParticipationSignal.AGENT_REFUSED.value


class TestAddingTheAgent:
    def test_a_member_adds_the_agent_it_accepts_and_every_seat_sees_its_tile_under_its_name(self, scene):
        scene.invite()

        [standing] = scene.standings()
        accepted = scene.accept(standing)

        assert (standing["state"], standing["place"]["id"]) == ("invited", scene.owner.room_id)
        assert accepted.outcome == {"room": scene.owner.room_id, "name": scene.agent_name}
        joined = scene.owner.frame_of_type(JOINED)
        assert joined["name"] == scene.agent_name
        assert [item["state"] for item in scene.standings()] == ["active"]

    def test_an_early_pending_offers_frame_does_not_stand_for_an_invitation_that_is_not_open(self, scene, monkeypatch):
        # The one forced seam: the server cannot send a pending frame before the invitation opens, so the wait for it
        # returns at once, as an early frame would.
        monkeypatch.setattr(type(scene.member), "until_offer_pending", lambda seat, agent_name=None: None)

        with pytest.raises(AssertionError, match=re.escape(STANDING_NOT_CHANGED)):
            scene.add_awaiting_invitation("a key no offer holds", timeout_seconds=0.1)

    def test_no_frame_a_seat_receives_carries_the_agents_username(self, scene):
        scene.invite()
        scene.accept(scene.standings()[0])

        scene.member.frame_of_type(JOINED)

        assert scene.agent_username not in json.dumps(scene.member.received)

    def test_an_add_of_a_member_the_issuer_no_longer_holds_in_the_group_is_not_adder(self, scene):
        key = scene.key_of_offer()
        grant_groups(scene.call.issuer, scene.member_account.id, ())

        scene.add(key)

        assert scene.member.frame_of_type(REFUSED)["reason"] == ControlRefusal.NOT_ALLOWED.value
        assert scene.standings() == []

    def test_an_add_while_the_issuer_refuses_the_groups_is_unavailable(self, scene):
        key = scene.key_of_offer()
        scene.call.issuer.end_sso_session()

        scene.add(key)

        assert scene.member.frame_of_type(REFUSED)["reason"] == ControlRefusal.TRY_AGAIN.value

    def test_a_group_read_the_issuer_refuses_logs_the_closed_reason_of_its_refusal(self, scene):
        key = scene.key_of_offer()
        scene.call.issuer.end_sso_session()

        with captured("hopin") as logs:
            scene.add(key)
            scene.member.frame_of_type(REFUSED)

        assert {line["reason"] for line in logs.all() if line["event"] == GROUP_READ_STEP} == {"sign-in-again"}

    def test_a_seat_outside_the_group_is_offered_nothing_and_its_forged_add_is_refused(self, scene_of):
        scene = scene_of(member_groups=("/apps/hopin",))
        key = scene.owner.frame_of_type(OFFERS)["offers"][0]["agent_key"]

        scene.add(key)

        assert scene.member.frame_of_type(REFUSED)["reason"] == ControlRefusal.NOT_ALLOWED.value
        assert OFFERS not in [frame["type"] for frame in scene.member.received]
        assert scene.standings() == []

    def test_a_persons_own_agent_is_refused_own_account_only_even_for_a_standing_invitation(self, scene):
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(
            scene.call.token(scene.member_account), ACCEPT_INVITATION_TOOL, accept_arguments(standing)
        )

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": AgentRefusal.OWN_ACCOUNT_ONLY.value})


STALE_ARGUMENTS = {
    "another_place_kind": lambda valid: {**valid, "place": {**valid["place"], "kind": "quiz"}},
    "another_invitation_id": lambda valid: {**valid, "invitation": "another"},
    "another_epoch": lambda valid: {**valid, "epoch": valid["epoch"] + 1},
}


class TestAcceptingInTheSharedShape:
    @pytest.mark.parametrize("stale", STALE_ARGUMENTS.values(), ids=STALE_ARGUMENTS.keys())
    def test_arguments_that_do_not_match_the_invitation_answer_stale_invitation_and_leave_it_open(self, scene, stale):
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(scene.token, ACCEPT_INVITATION_TOOL, stale(accept_arguments(standing)))

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": AgentRefusal.STALE_INVITATION.value})
        assert [item["state"] for item in scene.standings()] == ["invited"]

    @pytest.mark.parametrize(
        "named", [{"keep_days": 7}, {}], ids=["the_named_keep_period", "none_where_the_accept_named_none"]
    )
    def test_call_486_the_seats_those_joining_later_too_are_told_the_keep_period_the_accept_named(self, scene, named):
        """CALL-486."""
        scene.invite()
        assert not scene.accept(scene.standings()[0], **named).is_error

        told = [scene.owner.frame_of_type(JOINED), scene.join_member(()).frame_of_type(JOINED)]

        assert [{key: frame[key] for key in frame if key == "keep_days"} for frame in told] == [named, named]


SECRET = "secret-value"
MALFORMED = (
    pytest.param(lambda valid: {**valid, "voice": SECRET}, "[key]", id="a_forbidden_key"),
    pytest.param(lambda valid: {**valid, "epoch": SECRET}, "epoch", id="a_bad_epoch"),
    pytest.param(lambda valid: {**valid, "place": {**valid["place"], "id": 5}}, "place.id", id="a_bad_place_id"),
)


@pytest.mark.parametrize(
    ("tool", "arguments_of"),
    [(ACCEPT_INVITATION_TOOL, accept_arguments), (DECLINE_INVITATION_TOOL, decline_arguments)],
    ids=["accept", "decline"],
)
class TestAMalformedInvitationCall:
    """An accept or a decline whose arguments the agents contract refuses."""

    @pytest.mark.parametrize(("malform", "path"), MALFORMED)
    def test_it_is_a_tool_error_naming_the_field_path_and_no_value_or_refusal_code(
        self, scene, tool, arguments_of, malform, path
    ):
        """CALL-282, CALL-283."""
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(scene.token, tool, malform(arguments_of(standing)))

        assert (dialed.is_error, dialed.outcome) == (True, None)
        assert path in dialed.text
        assert SECRET not in dialed.text
        assert [item["state"] for item in scene.standings()] == ["invited"]

    def test_a_correct_call_after_it_is_answered(self, scene, tool, arguments_of):
        """CALL-283."""
        scene.invite()
        [standing] = scene.standings()
        scene.call.call(scene.token, tool, {**arguments_of(standing), "epoch": SECRET})

        dialed = scene.call.call(scene.token, tool, arguments_of(standing))

        assert not dialed.is_error


def _another_epoch(scene, arguments, seat_changes):
    return {**arguments, "epoch": arguments["epoch"] + 1}


def _owner_on_two_seats(scene, arguments, seat_changes):
    scene.call.seat(scene.owner_login, scene.owner.room_id)
    return arguments


def _owner_away(scene, arguments, seat_changes):
    scene.owner_parks(seat_changes)
    return arguments


def _call_with_no_place_free(scene, arguments, seat_changes):
    for _ in range(MAX_PARTICIPANTS_PER_ROOM - 2):  # the owner and the member already sit in the call
        scene.call.seat(scene.call.member()[1], scene.owner.room_id)
    return arguments


ACCEPT_REFUSALS = {
    "stale_invitation": _another_epoch,
    "two_seats": _owner_on_two_seats,
    "sponsor_away": _owner_away,
    "busy": _call_with_no_place_free,
}


class TestRefusingTheAcceptance:
    @pytest.mark.parametrize("code", ACCEPT_REFUSALS.keys())
    def test_an_acceptance_the_call_refuses_answers_the_refusal_of_the_wire(self, scene, seat_changes, code):
        scene.invite()
        [standing] = scene.standings()
        arguments = ACCEPT_REFUSALS[code](scene, accept_arguments(standing), seat_changes)

        dialed = scene.call.call(scene.token, ACCEPT_INVITATION_TOOL, arguments)

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": code})


class TestDecliningTheInvitation:
    def test_a_busy_decline_ends_the_invitation_and_tells_only_the_adder_that_the_agent_is_busy(self, scene):
        """CALL-274, CALL-277: A decline ends the invitation at once and tells the person who called busy as an ended
        row of its offers."""
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(scene.token, DECLINE_INVITATION_TOOL, decline_arguments(standing))

        ended = scene.member.until_offer_ended()
        assert (dialed.is_error, ended["outcome"], scene.standings()) == (False, ControlOutcome.BUSY.value, [])
        assert scene.owner.ended_rows_received() == []

    def test_a_declined_agent_is_offered_to_the_adder_again_and_can_be_invited_anew(self, scene):
        scene.invite()
        scene.call.call(scene.token, DECLINE_INVITATION_TOOL, decline_arguments(scene.standings()[0]))

        scene.invite()

        assert [item["state"] for item in scene.standings()] == ["invited"]

    @pytest.mark.parametrize("stale", STALE_ARGUMENTS.values(), ids=STALE_ARGUMENTS.keys())
    def test_a_decline_that_does_not_match_the_invitation_is_refused_stale_and_leaves_it_open(self, scene, stale):
        """CALL-275: A decline of an invitation that is not the agent's or no longer stands changes nothing."""
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(scene.token, DECLINE_INVITATION_TOOL, stale(decline_arguments(standing)))

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": AgentRefusal.STALE_INVITATION.value})
        assert [item["state"] for item in scene.standings()] == ["invited"]

    def test_a_decline_after_the_agent_joined_is_stale_and_leaves_its_tile(self, scene):
        scene.invite()
        [standing] = scene.standings()
        scene.accept(standing)

        dialed = scene.call.call(scene.token, DECLINE_INVITATION_TOOL, decline_arguments(standing))

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": AgentRefusal.STALE_INVITATION.value})
        assert [item["state"] for item in scene.standings()] == ["active"]

    def test_a_persons_own_agent_is_refused_own_account_only_even_for_a_standing_invitation(self, scene):
        scene.invite()
        [standing] = scene.standings()

        dialed = scene.call.call(
            scene.call.token(scene.member_account), DECLINE_INVITATION_TOOL, decline_arguments(standing)
        )

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": AgentRefusal.OWN_ACCOUNT_ONLY.value})


FOREIGN_URIS = {
    "a_place_window": place_window_uri(PlaceRef(kind="call", id="room")),
    "a_foreign_uri": "member://elsewhere",
    "a_non_canonical_spelling": f"{STANDING_URI}/",
}


class TestTheStandingResource:
    def test_the_agent_lists_exactly_the_standing_and_reads_its_invited_place(self, scene):
        scene.invite()

        listed = scene.call.request(scene.token, "resources/list").json()["result"]["resources"]

        assert [resource["uri"] for resource in listed] == [STANDING_URI]
        [standing] = scene.standings()
        assert (standing["state"], standing["place"]) == ("invited", {"kind": "call", "id": scene.owner.room_id})

    def test_the_standing_of_an_agent_whose_owners_seat_is_parked_reads_as_paused(self, scene, seat_changes):
        scene.invite()
        [standing] = scene.standings()
        scene.accept(standing)

        scene.owner_parks(seat_changes)

        assert [item["state"] for item in scene.standings()] == ["paused"]

    def test_another_agents_read_shows_none_of_its_places(self, scene):
        scene.invite()
        other = scene.call.agent_token(owner="another-owner", subject="another-agent")

        assert scene.call.standing(other) == []

    @pytest.mark.parametrize("uri", FOREIGN_URIS.values(), ids=FOREIGN_URIS.keys())
    def test_any_other_uri_answers_the_unknown_resource_error_and_echoes_nothing(self, scene, uri):
        answer = scene.call.request(scene.token, "resources/read", {"uri": uri}, routing_name=uri)

        error = answer.json()["error"]
        assert (error["message"], uri in answer.text) == ("Unknown resource", False)


RELAYED_CALL = {CALL_META_KEY: CallMeta(told_present=()).model_dump(mode="json")}
"""What a runner sends in a relayed call's `_meta`: a call that concerns no one."""

REFERENCED_CALL = {CALL_META_KEY: CallMeta(told_present=(), reference="turn-1").model_dump(mode="json")}
"""The same call with the runner's own name for what its words were built from."""


@pytest.mark.speaks_through_fake_speech
class TestARelayedCall:
    @pytest.mark.parametrize(
        "meta",
        [pytest.param(RELAYED_CALL, id="no reference"), pytest.param(REFERENCED_CALL, id="a reference")],
    )
    def test_a_speak_carrying_call_meta_from_an_agent_account_passes_the_guard(self, joined_agent, meta):
        dialed = speak(joined_agent, meta=meta)

        assert (dialed.is_error, dialed.outcome) == (False, {"spoken": True})

    def test_the_same_call_from_a_persons_own_agent_is_refused_as_no_agent_account(self, joined_agent):
        own_agent = joined_agent.call.token(joined_agent.owner_account)

        dialed = speak(joined_agent, token=own_agent, meta=RELAYED_CALL)

        assert (dialed.is_error, dialed.outcome) == (True, {"refused": RelayedCallRefusal.NOT_AN_AGENT_ACCOUNT.value})


def _running(task_name):
    return [task for task in asyncio.all_tasks() if task.get_name() == task_name]


async def let_tasks_end(task_name):
    """Wait until every task of that name that a change started has ended. A failed one returns its error here, and
    hopin has logged it by then: its done callback runs before the gather resumes."""
    async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
        while running := _running(task_name):
            await asyncio.gather(*running, return_exceptions=True)


class TestTheOffersAfterAListenChange:
    def test_a_recompute_that_fails_after_a_listen_change_is_logged_by_hopin_once_it_ends(self, scene, monkeypatch):
        async def fail(_participation):
            raise RuntimeError("the offers cannot be computed")

        other = scene.call.agent_token(owner=scene.owner_subject, subject="other-agent", agent_name="Codex")
        scene.call.standing(other)
        monkeypatch.setattr(Participation, "listening_changed", fail)
        with captured("hopin") as logs:
            scene.call.listen(other, [STANDING_URI])
            scene.call.client.portal.call(let_tasks_end, OFFERS_RECOMPUTE_TASK_NAME)

        assert RECOMPUTE_FAILED_EVENT in [entry["event"] for entry in logs.all()]


class TestAPlaceSignalThatFails:
    def test_a_signal_that_fails_beyond_the_store_is_logged_by_hopin_once_it_ends(self, scene, monkeypatch):
        async def fail(_changes, _principal, _uri):
            raise RuntimeError("the signal cannot be sent")

        monkeypatch.setattr(ResourceChanges, "changed", fail)
        with captured("hopin") as logs:
            scene.add(scene.key_of_offer())  # the wake it would await is the signal that fails
            scene.until_pending()
            scene.call.client.portal.call(let_tasks_end, PLACE_SIGNAL_TASK_NAME)

        assert PLACE_SIGNAL_FAILED_EVENT in [entry["event"] for entry in logs.all()]
