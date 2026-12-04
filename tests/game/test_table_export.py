import json
import secrets
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient
from webauth.admission import AppRole
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind

from hopin.agent.feature import GameFeature
from hopin.app import create_app
from hopin.config.constants import WEBSOCKET_PATH, SignalType
from hopin.game.vocabulary import GameSignal
from hopin.participation.voice import VoiceStore
from tests.game.support.fake_agent_backend import FakeAgentBackend, Succeeds
from tests.support.fake_issuer import FakeIssuer
from tests.support.in_thread_stores import in_thread_stores
from tests.support.page_build import fixture_page_build
from tests.support.people_export import ask, erase, people_token, read_archive, withheld_counts
from tests.support.sign_in_settings import TEST_PEOPLE_REALM, TEST_PUBLIC_ORIGIN
from tests.support.signed_in import handshake_headers, seed_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration


@pytest.fixture
def stores():
    return single_process_stores()


@pytest.fixture
def quiz_call(sign_in_settings, stores):
    """A HopIn whose issuer and agent backend are fakes, the backend answering the first run with `question`."""
    sign_in = sign_in_settings()
    issuer = FakeIssuer(sign_in)
    backend = FakeAgentBackend()
    question = f"Quizfrage {secrets.token_hex(8)}?"
    backend.answer_next(Succeeds(question))
    app = create_app(
        sign_in.settings,
        TEST_PEOPLE_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        issuer_transports=issuer.transports,
        identity=stores,
        call_features=(GameFeature(backend, VoiceStore()),),
    )
    with TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False) as client:
        yield client, issuer, installed_web_auth_config(app), question


def anna_in_a_started_quiz(client, issuer, config, stores, open_sockets):
    """Anna, who started a quiz in her call, with the three frames the start sent her read."""
    account = stores.accounts.create_for_subject("anna", "anna", AppRole.USER, kind=AccountKind.PERSON)
    anna = seed_member(stores, config, account=account, refresh_token=issuer.refresh_token_for("anna"))
    socket = open_sockets.enter_context(client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(anna)))
    socket.send_json({"type": SignalType.JOIN.value})
    room_id = socket.receive_json()["room_id"]
    socket.send_json({"type": GameSignal.GAME_START.value, "seq": 1})
    return room_id, [socket.receive_json() for _ in range(3)]


@pytest.fixture
def open_sockets():
    with ExitStack() as sockets:
        yield sockets


class TestExportAfterAGame:
    def test_holds_no_game_text_and_counts_the_game_frames_among_the_replay_frames(
        self, quiz_call, stores, open_sockets
    ):
        client, issuer, config, question = quiz_call
        _, game_frames = anna_in_a_started_quiz(client, issuer, config, stores, open_sockets)

        answer = ask(client, "anna", people_token(issuer))

        _, export = read_archive(answer.content)
        assert [frame["type"] for frame in game_frames] == ["game_phase", "game_line", "game_phase"]
        assert game_frames[1]["text"] == question
        assert question not in json.dumps(export, ensure_ascii=False)
        assert withheld_counts(export)["call_replay_frame"] == 1 + len(game_frames)

    def test_lists_the_running_quiz_the_person_holds_and_withholds_its_transcript(
        self, quiz_call, stores, open_sockets
    ):
        client, issuer, config, _ = quiz_call
        room_id, _ = anna_in_a_started_quiz(client, issuer, config, stores, open_sockets)

        _, export = read_archive(ask(client, "anna", people_token(issuer)).content)

        assert export["data"]["quizzes"] == [{"call_id": room_id, "answer": None, "correct": 0}]
        assert withheld_counts(export)["quiz_transcript"] == 1

    def test_an_erasure_takes_the_person_out_of_the_quiz_and_counts_it_under_the_call_that_ends_with_it(
        self, quiz_call, stores, open_sockets
    ):
        client, issuer, config, _ = quiz_call
        anna_in_a_started_quiz(client, issuer, config, stores, open_sockets)

        erased = erase(client, "anna", people_token(issuer)).json()

        assert {kind["kind"]: kind["count"] for kind in erased["kinds"]}["quiz_part"] == 1
        assert {(entry["kind"], entry["action"]): entry["count"] for entry in erased["affects_others"]} == {
            ("call", "end"): 0,
            ("quiz", "end"): 0,
        }
