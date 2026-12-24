"""What the export of an account lists and withholds of the agent places, registrations and held tokens participation
holds, asked at the real people routes of HopIn's real `/mcp` and `/ws`."""

import json
from datetime import datetime

import pytest
from agents.member import DECLINE_INVITATION_TOOL, INVITATION_SECONDS, LEASE_SECONDS
from speech_client.wire import VoiceId

from hopin.agent.speech_settings import SpeechService
from hopin.agent.tools import JOIN_CALL, LEAVE_CALL
from hopin.agent.video_settings import VideoService
from tests.participation.support.figure_scene import FILE, JOINED, ROOM, figure_look, room_of
from tests.participation.support.figures import SOURCE_PREFIX, figure_url, glb, ok
from tests.participation.support.hearing_scene import AUDIENCE_SCOPE
from tests.participation.support.video_scene import (
    FIRST,
    VIDEO_SCOPE,
    AtThePeopleRoutesWithVideo,
    accepted,
    accepts_in_a_second_call,
    exchanges_for,
)
from tests.support.dialed_call import decline_arguments, join_arguments
from tests.support.fake_turn import FakeTransport, provider_answer
from tests.support.people_export import ask, erase, exported, people_token, read_archive
from tests.support.sign_in_settings import TEST_PEOPLE_REALM

pytestmark = pytest.mark.integration

WAVE = "wave"
CLIP = glb(b"wave" * 8)
VOICES = (VoiceId.RYAN, VoiceId.THORSTEN)
EXPORT_TIME_IS_WHOLE_SECONDS = 1
PERSON = "subject-person"
AGENT_KEYS = ("agent_places", "agent_registrations", "owned_agents")


@pytest.fixture
def realm():
    return TEST_PEOPLE_REALM


@pytest.fixture
def sources():
    return [SOURCE_PREFIX]


def asked(call, subject):
    return ask(call.client, subject, people_token(call.issuer))


def export_of(call, subject):
    return exported(call.client, subject, people_token(call.issuer))


def seconds_after_export(export, time):
    """How long after the export's own time, which is in whole seconds, the time is."""
    return (datetime.fromisoformat(time) - datetime.fromisoformat(export["exported_at"])).total_seconds()


def is_whole_seconds(time):
    return datetime.fromisoformat(time).microsecond == 0


def withheld_of(export):
    return {(entry["kind"], entry["reason"]): entry["count"] for entry in export["withheld"]}


def places_of(export):
    return export["data"].get("agent_places", [])


class TestTheAgentPlaces:
    def test_call_320_an_invited_agent_lists_the_invitation_and_its_end_and_withholds_its_owners(self, scene):
        """CALL-320, CALL-322: The invitation lists its call, state, epoch and end, and names two owners: the agent's
        registration and the invitation."""
        scene.invite()

        export = export_of(scene.call, scene.agent_subject)

        [entry] = places_of(export)
        assert {key: value for key, value in entry.items() if key != "expires_at"} == {
            "call_id": scene.owner.room_id,
            "state": "invited",
            "epoch": 0,
        }
        assert (
            0 <= seconds_after_export(export, entry["expires_at"]) < INVITATION_SECONDS + EXPORT_TIME_IS_WHOLE_SECONDS
        )
        assert is_whole_seconds(entry["expires_at"])
        assert withheld_of(export)[("agent_owner", "others")] == 2

    @pytest.fixture
    def figure(self, figure_origin):
        """The URLs of the figure, a clip and a persona room the origin serves."""
        urls = {"url": figure_url(), "clip": figure_url("wave.vrma"), "room": figure_url("room.glb")}
        for url, body in [(urls["url"], FILE), (urls["clip"], CLIP), (urls["room"], ROOM)]:
            figure_origin.serve(url, ok(body))
        return urls

    @pytest.fixture
    def joined(self, scene, figure):
        """The member adds the agent, which accepts naming voices and a figure with a clip and a persona room."""
        scene.invite()
        look = figure_look(figure["url"], room=room_of(figure["room"]), clips={WAVE: (figure["clip"], CLIP)})
        assert not scene.accept(scene.standings()[0], looks=[look], voices=list(VOICES)).is_error
        scene.owner.frame_of_type(JOINED)
        return scene

    @pytest.mark.parametrize(
        ("then", "state", "epoch", "shown", "owners"),
        [
            pytest.param(lambda scene, seat_changes: None, "active", 0, True, 2, id="joined"),
            pytest.param(
                lambda scene, seat_changes: scene.owner_parks(seat_changes), "paused", 0, True, 2, id="paused"
            ),
            pytest.param(
                lambda scene, seat_changes: scene.call.call(scene.token, LEAVE_CALL, {"room": scene.owner.room_id}),
                "ended",
                1,
                False,
                1,
                id="left",
            ),
        ],
    )
    def test_call_320_a_place_lists_its_state_and_epoch_and_a_joined_agent_what_the_call_shows_of_it(
        self, joined, figure, seat_changes, then, state, epoch, shown, owners
    ):
        """CALL-320: A joined agent lists its name, voices, figure with clips and persona room, and no digest (the exact
        equality keeps every digest out); once it left only its epoch is listed, as `ended`. CALL-322: Only a place
        withholds its owner, so a row of an epoch alone adds none to the registration's."""
        then(joined, seat_changes)

        export = export_of(joined.call, joined.agent_subject)
        [entry] = places_of(export)

        assert entry == {"call_id": joined.owner.room_id, "state": state, "epoch": epoch} | (
            {
                "name": joined.agent_name,
                "voices": [*VOICES],
                "figure": {
                    "url": figure["url"],
                    "clips": [{"gesture": WAVE, "url": figure["clip"]}],
                    "persona_room": figure["room"],
                },
            }
            if shown
            else {}
        )
        assert withheld_of(export)[("agent_owner", "others")] == owners

    def test_call_320_an_agent_that_declined_an_invitation_lists_the_epoch_it_kept_as_ended(self, scene):
        """CALL-320, CALL-322: A decline keeps the epoch, so the row lists epoch 0 and no end, and it withholds no owner
        beyond the registration's."""
        scene.invite()
        scene.call.call(scene.token, DECLINE_INVITATION_TOOL, decline_arguments(scene.standings()[0]))

        export = export_of(scene.call, scene.agent_subject)

        [entry] = places_of(export)
        assert entry == {"call_id": scene.owner.room_id, "state": "ended", "epoch": 0}
        assert withheld_of(export)[("agent_owner", "others")] == 1

    def test_call_320_the_persons_own_agent_is_listed_and_the_dry_run_counts_as_many_places(self, adding_call):
        """CALL-320: A person's own agent, dialed on the person's token, is one entry of its export and one place of
        its dry run."""
        account, _, seat = adding_call.seated(subject=PERSON)
        adding_call.call(adding_call.token(account), JOIN_CALL, join_arguments(seat))

        export = export_of(adding_call, PERSON)
        dry = erase(adding_call.client, PERSON, people_token(adding_call.issuer), dry_run=True)

        assert [(entry["call_id"], entry["state"]) for entry in places_of(export)] == [(seat.room_id, "active")]
        assert {kind["kind"]: kind["count"] for kind in dry.json()["kinds"]}["agent_place"] == len(places_of(export))


class TestTheRegistrations:
    def test_call_321_an_agent_lists_its_registration_and_its_owner_lists_the_agents_name(self, scene):
        """CALL-321: The agent's export lists its name and when its lease ends; the owner's export lists only the
        name and no registration of its own."""
        agent = export_of(scene.call, scene.agent_subject)
        owner = export_of(scene.call, scene.owner_subject)

        [registration] = agent["data"]["agent_registrations"]
        assert {key: value for key, value in registration.items() if key != "lease_ends_at"} == {
            "name": scene.agent_name
        }
        assert (
            0
            <= seconds_after_export(agent, registration["lease_ends_at"])
            < LEASE_SECONDS + EXPORT_TIME_IS_WHOLE_SECONDS
        )
        assert is_whole_seconds(registration["lease_ends_at"])
        assert "owned_agents" not in agent["data"]
        assert (owner["data"]["owned_agents"], "agent_registrations" in owner["data"]) == (
            [{"name": scene.agent_name}],
            False,
        )


@pytest.mark.hears_through_unreachable_speech
class TestTheSecretsAndTheOthersAccounts:
    def test_call_322_the_agents_export_withholds_its_token_and_its_owners_and_holds_neither_value(
        self, person_token, joined_agent
    ):
        """CALL-322: The held token is withheld as `hearing_token` and the owner of the registration and of the place as
        `agent_owner`; the archive holds neither the token's value nor the owner's subject, and the owner's export
        withholds no owner."""
        answer = asked(joined_agent.call, joined_agent.agent_subject)
        export = read_archive(answer.content)[1]
        owner = export_of(joined_agent.call, joined_agent.owner_subject)

        assert withheld_of(export) == {("hearing_token", "secret"): 1, ("agent_owner", "others"): 2}
        assert [entry["kind"] for entry in export["withheld"]] == ["hearing_token", "agent_owner"]
        assert [value for value in (person_token, joined_agent.owner_subject) if value.encode() in answer.content] == []
        assert not [value for value in (person_token, joined_agent.owner_subject) if value in str(export)]
        assert "agent_owner" not in {kind for kind, _ in withheld_of(owner)}

    def test_call_320_an_erased_agent_account_lists_and_withholds_nothing_of_them(self, joined_agent):
        """CALL-320, CALL-321, CALL-322: After the erasure the agent's export holds none of the keys and withholds no
        kind."""
        erased = erase(joined_agent.call.client, joined_agent.agent_subject, people_token(joined_agent.call.issuer))

        export = export_of(joined_agent.call, joined_agent.agent_subject)

        assert erased.status_code == 200
        assert (set(export["data"]) & set(AGENT_KEYS), export["withheld"]) == (set(), [])


def video_counts(scene, subject):
    """What the export of the account withholds of video tokens and what a dry run of its erasure counts."""
    export = export_of(scene.call, subject)
    dry = erase(scene.call.client, subject, people_token(scene.call.issuer), dry_run=True).json()
    return (
        withheld_of(export).get(("video_token", "secret")),
        {kind["kind"]: kind["count"] for kind in dry["kinds"]}.get("video_token"),
    )


class TestTheKeptVideoToken(AtThePeopleRoutesWithVideo):
    def test_call_490_the_agents_export_withholds_its_video_token_and_holds_neither_value_nor_expiry(self, scene):
        """CALL-490."""
        video_token = accepted(scene, [FIRST])

        answer = asked(scene.call, scene.agent_subject)

        export = read_archive(answer.content)[1]
        [entry] = [entry for entry in export["withheld"] if entry["kind"] == "video_token"]
        archive_holds_it = video_token.encode() in answer.content or video_token in str(export)
        assert (entry, archive_holds_it) == ({"kind": "video_token", "reason": "secret", "count": 1}, False)

    def test_call_490_with_no_session_the_token_is_counted_as_none(self, scene):
        """CALL-490."""
        scene.invite()

        assert video_counts(scene, scene.agent_subject) == (None, 0)

    def test_call_490_the_export_counts_one_while_one_of_two_sessions_stays(self, scene, fake_video):
        """CALL-490."""
        accepted(scene, [FIRST])
        second_seat = accepts_in_a_second_call(scene, [FIRST])
        scene.call.pass_time(0)

        scene.call.call(scene.token, LEAVE_CALL, {"room": second_seat.room_id})
        fake_video.sessions.wait_for(2).wait_until_closed()

        assert video_counts(scene, scene.agent_subject) == (1, 1)


class TestNoVideoTokenIsKept(AtThePeopleRoutesWithVideo):
    @pytest.fixture
    def video_service(self, switched_off, fake_video):
        return None if switched_off == "video" else VideoService(fake_video.origin, VIDEO_SCOPE)

    @pytest.fixture
    def turn_provider(self, switched_off):
        return None if switched_off == "turn" else FakeTransport(body=json.dumps(provider_answer()).encode())

    @pytest.fixture
    def speaking_service(self, switched_off, fake_speech):
        if switched_off == "speaking":
            return None
        return SpeechService(fake_speech.origin, VoiceId.THORSTEN, AUDIENCE_SCOPE)

    @pytest.mark.parametrize("switched_off", ["video", "turn", "speaking"])
    def test_call_490_with_a_part_of_video_off_no_people_answer_names_the_token(self, scene):
        """CALL-490."""
        accepted(scene, [FIRST])
        token = people_token(scene.call.issuer)

        export = export_of(scene.call, scene.agent_subject)
        agents = erase(scene.call.client, scene.agent_subject, token, dry_run=True).json()
        owners = erase(scene.call.client, scene.owner_subject, token, dry_run=True).json()

        assert exchanges_for(scene.call, VIDEO_SCOPE) == []
        assert not any("video_token" in str(answer) for answer in (export, agents, owners))
