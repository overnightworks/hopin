"""The game master through HopIn's real composition: sockets on `/ws`, a fake issuer and a fake agent backend."""

import asyncio
import json
import secrets
from urllib.parse import urlsplit

import pytest
from agents.turn import RejectionCode
from logline.testing import captured
from webauth.admission import AppRole
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind

from hopin.agent.feature import GameFeature
from hopin.app import create_app
from hopin.config.constants import WEBSOCKET_PATH, SignalType
from hopin.game.quiz import QUIZ_TOPICS, question_request
from hopin.game.vocabulary import GAME_RUN_DEADLINE_SECONDS, GamePhase, GameRefusal, GameSignal
from hopin.participation.voice import VoiceStore
from tests.game.support.call_world import IDLE, asked, phase, question, refused, serving_call
from tests.game.support.fake_agent_backend import FakeAgentBackend, Holds, Rejects, Succeeds, correct
from tests.game.support.quiz_texts import answers_in_reveal
from tests.game.support.world import StoreSpy, runs_ended, wait_in_a_worker
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, hold_grants, issuer_calls, refresh_token_for
from tests.support.log_fields import fields_of, is_logged
from tests.support.manual_scheduler import ManualScheduler
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import handshake_headers, signed_in_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration


@pytest.fixture
def call(sign_in_settings):
    sign_in = sign_in_settings()
    with serving_call(sign_in, build_issuer(sign_in), FakeAgentBackend()) as serving:
        yield serving


def line(text):
    return {"type": GameSignal.GAME_LINE.value, "text": text}


def is_a_mute(frame):
    return frame["type"] == SignalType.MEDIA_STATE.value and frame["audio"] is False


def revealed(starter, text):
    return [phase(GamePhase.THINKING, starter), line(text)]


def asked_next(starter, text):
    return [phase(GamePhase.THINKING, starter, 2), question(text, 2), phase(GamePhase.ANSWERING, starter, 2)]


def test_a_guests_start_puts_the_question_in_the_hosts_chat_too(call):
    """GM-01: A guests start puts the question in the hosts chat too."""
    host, guest, _ = call.host_and_guest()

    guest.start()

    assert host.frames(3) == asked(guest)
    assert guest.frames(3) == asked(guest)


def test_the_run_goes_out_for_the_starter_on_the_starters_own_grant_not_the_hosts(call):
    """GM-08: The run goes out for the starter on the starters own grant not the hosts."""
    host, guest, guest_member = call.host_and_guest()
    guest_refresh_token = call.stores.sessions.load(guest_member.session.session_id).refresh_token.get_secret_value()

    guest.start()
    host.frames(3)

    [run] = call.backend.runs
    assert run.principal.sub == guest_member.account.id
    assert call.refresh_tokens_granted() == [guest_refresh_token]


def test_a_second_start_while_the_run_is_held_is_refused_to_its_sender_alone(call):
    """GM-10: A second start while the run is held is refused to its sender alone."""
    host, guest, _ = call.host_and_guest()
    held = Holds()
    call.backend.answer_next(held)

    host.start()
    assert guest.frames(1) == [phase(GamePhase.THINKING, host)]
    assert held.started.wait()
    guest.start()
    assert guest.frames(1) == [refused(GameRefusal.ALREADY_ANSWERING)]
    held.release.set()

    assert host.frames(3) == asked(host)
    assert guest.frames(2) == asked(host)[1:]
    assert len(call.backend.runs) == 1


def test_an_account_without_ai_access_is_told_alone_and_the_others_thinking_turns_idle(call):
    host, guest, _ = call.host_and_guest()
    call.backend.answer_next(Rejects(RejectionCode.NOT_ENABLED))

    host.start()

    assert host.frames(3) == [phase(GamePhase.THINKING, host), refused(GameRefusal.NO_ACCESS), IDLE]
    assert guest.frames(2) == [phase(GamePhase.THINKING, host), IDLE]


def test_a_session_without_a_refresh_token_is_asked_to_sign_in_again_and_the_call_goes_on(call):
    """GM-12: A session without a refresh token is asked to sign in again and the call goes on."""
    host, guest, _ = call.host_and_guest(call.member(with_refresh_token=False))

    host.start()
    assert host.frames(3) == [phase(GamePhase.THINKING, host), refused(GameRefusal.SIGN_IN_AGAIN), IDLE]
    assert guest.frames(2) == [phase(GamePhase.THINKING, host), IDLE]
    host.mute()

    assert is_a_mute(guest.frames(1)[0])
    assert call.backend.runs == []


def test_a_store_failure_while_reading_the_groups_is_logged_by_its_type_alone_and_the_call_goes_on(call, monkeypatch):
    host, guest, _ = call.host_and_guest()
    detail = secrets.token_hex(8)

    def fail_to_store(*_arguments, **_keywords):
        raise ConnectionError(detail)

    monkeypatch.setattr(call.stores.sessions, "replace_refresh_token", fail_to_store)

    with captured("hopin") as logs:
        host.start()
        frames = host.frames(3)
    host.mute()

    assert frames == [phase(GamePhase.THINKING, host), refused(GameRefusal.UNAVAILABLE), IDLE]
    assert fields_of(logs.events("game_master.failed")) == [
        {"event": "game_master.failed", "level": "error", "error_type": "ConnectionError"}
    ]
    assert not is_logged(logs, detail)
    assert is_a_mute(guest.frames(3)[-1])
    assert call.backend.runs == []


def test_a_mute_during_a_held_run_reaches_the_others_and_never_the_agent(call):
    """GM-21: What people do beside the game during a held run reaches the others and never the agent."""
    host, guest, _ = call.host_and_guest()
    held = Holds()
    call.backend.answer_next(held, Succeeds("Lissabon."))

    host.start()
    assert host.frames(1) == [phase(GamePhase.THINKING, host)]
    assert held.started.wait()
    guest.mute()
    assert is_a_mute(host.frames(1)[0])
    held.release.set()
    guest.frames(3)
    host.reveal()
    host.frames(5)

    assert [run for run in call.backend.runs if SignalType.MEDIA_STATE.value in run.request.model_dump_json()] == []


def test_the_reveal_request_carries_each_given_answer_with_its_players_name_and_nothing_else_of_the_call(call):
    """GM-21, GM-26, GM-43: The reveal request carries each given answer with its players name
    and nothing else of the call."""
    host_member, guest_member, third_member = call.member(), call.member(), call.member()
    host, created = call.seat(host_member)
    guest, _ = call.seat(guest_member, created["room_id"])
    call.seat(third_member, created["room_id"])
    host.frames(2)
    guest.frames(1)
    call.backend.answer_next(
        Succeeds("Erste Frage?"), Succeeds("Lissabon.", verdicts=correct(1, 2)), Succeeds("Zweite Frage?")
    )

    host.start()
    guest.frames(3)
    host.answer("Tejo")
    until_the_first_answer = host.frames(4)
    assert until_the_first_answer[-1]["type"] == GameSignal.GAME_ANSWER_COUNT.value
    guest.answer("Mondego")
    through_the_answers = until_the_first_answer + host.frames(1)
    guest.mute()
    through_the_mute = through_the_answers + host.frames(1)
    assert [frame["type"] for frame in through_the_mute][-3:] == [
        GameSignal.GAME_ANSWER_COUNT.value,
        GameSignal.GAME_ANSWER_COUNT.value,
        SignalType.MEDIA_STATE.value,
    ]
    host.reveal()
    host.frames(5)

    second, third_run = (run.request for run in call.backend.runs[1:])
    [_, _, reveal] = second.turn.messages
    assert reveal.role.value == "user"
    assert answers_in_reveal(reveal.text) == [
        {"name": host_member.account.username, "antwort": "Tejo"},
        {"name": guest_member.account.username, "antwort": "Mondego"},
    ]
    assert [message.text for message in third_run.turn.messages][-3] == reveal.text
    for run in call.backend.runs:
        assert third_member.account.username not in run.request.model_dump_json()


def test_the_reveal_request_holds_the_quiz_so_far_and_an_empty_list_when_nobody_answered(call):
    host_member = call.member()
    host, guest, guest_member = call.host_and_guest(host_member)
    call.backend.answer_next(Succeeds("Erste Frage?"), Succeeds("Lissabon."), Succeeds("Zweite Frage?"))

    host.start()
    guest.frames(3)
    host.reveal()
    host.frames(8)

    first, second, third = (run.request for run in call.backend.runs)
    first_topic = next(topic for topic in QUIZ_TOPICS if second.turn.messages[0].text == question_request(topic))
    assert [(message.role.value, message.text) for message in second.turn.messages[:2]] == [
        ("user", question_request(first_topic)),
        ("assistant", "Erste Frage?"),
    ]
    assert answers_in_reveal(second.turn.messages[2].text) == []
    second_request = third.turn.messages[-1].text
    assert [message.text for message in third.turn.messages][-2] == "Lissabon."
    assert second_request != question_request(first_topic)
    assert any(second_request == question_request(topic) for topic in QUIZ_TOPICS)
    assert second.turn.system == first.turn.system
    assert second.turn.system.startswith("Du bist der Spielleiter")
    names = [host_member.account.username, guest_member.account.username]
    assert [name for name in names if name in second.model_dump_json()] == []


def test_each_chained_run_uses_the_refresh_token_the_run_before_it_rotated_in(call):
    """GM-20: Each chained run uses the refresh token the run before it rotated in."""
    _, guest, guest_member = call.host_and_guest()
    call.backend.answer_next(Succeeds("Erste Frage?"), Succeeds("Lissabon."), Succeeds("Zweite Frage?"))

    def stored_refresh_token():
        return call.stores.sessions.load(guest_member.session.session_id).refresh_token.get_secret_value()

    seeded = stored_refresh_token()
    guest.start()
    guest.frames(3)
    after_question = stored_refresh_token()
    guest.reveal()

    assert guest.frames(5) == [*revealed(guest, "Lissabon."), *asked_next(guest, "Zweite Frage?")]
    granted = call.refresh_tokens_granted()
    assert granted[:2] == [seeded, after_question]
    assert len(set(granted)) == 3
    assert stored_refresh_token() not in granted


def test_alone_in_the_call_the_host_gets_the_question(call):
    host, _ = call.seat(call.member())

    host.start()

    assert host.frames(3) == asked(host)


def socket_scope(member):
    """The scope of a socket handshake to `/ws`, as a server hands it to the app."""
    host = urlsplit(TEST_PUBLIC_ORIGIN).netloc
    headers = {"host": host, **handshake_headers(member)}
    return {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "scheme": "wss",
        "path": WEBSOCKET_PATH,
        "raw_path": WEBSOCKET_PATH.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
        "client": ("127.0.0.1", 50000),
        "server": (host, 443),
        "subprotocols": [],
        "state": {},
    }


class OneLoopServer:
    """One event loop serves the lifespan and the socket here, as the server's does; the test client
    would run each socket on a loop of its own, whose end cancels the run before a shutdown could."""

    def __init__(self, sign_in_settings):
        sign_in = sign_in_settings()
        self.issuer = build_issuer(sign_in)
        self.backend = FakeAgentBackend()
        self.scheduler = ManualScheduler()
        self._stores = single_process_stores()
        self.sessions = StoreSpy(self._stores.sessions)
        self._stores.sessions = self.sessions
        self.app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            issuer_calls=issuer_calls(self.issuer),
            identity=self._stores,
            scheduler=self.scheduler,
            call_features=(GameFeature(self.backend, VoiceStore()),),
        )
        self._to_app, self._from_app = asyncio.Queue(), asyncio.Queue()
        self._connection = None

    def _member(self):
        config = installed_web_auth_config(self.app)
        account = self._stores.accounts.create_for_subject(
            "subject-anna", "anna", role=AppRole.USER, kind=AccountKind.PERSON
        )
        return signed_in_member(
            self._stores, config, account=account, refresh_token=refresh_token_for(self.issuer, account.id)
        )

    async def start_a_quiz(self):
        scope = socket_scope(self._member())
        self._connection = asyncio.create_task(self.app(scope, self._to_app.get, self._from_app.put))
        await self._to_app.put({"type": "websocket.connect"})
        assert (await self._from_app.get())["type"] == "websocket.accept"
        await self._to_app.put({"type": "websocket.receive", "text": json.dumps({"type": SignalType.JOIN.value})})
        await self._from_app.get()
        game_start = {"type": GameSignal.GAME_START.value, "seq": 1}
        await self._to_app.put({"type": "websocket.receive", "text": json.dumps(game_start)})

    async def leave(self):
        await self._to_app.put({"type": "websocket.disconnect", "code": 1000})
        await self._connection


@pytest.mark.asyncio
async def test_shutting_down_mid_run_cancels_the_run_and_waits_for_it(sign_in_settings):
    server = OneLoopServer(sign_in_settings)
    held = Holds()
    server.backend.answer_next(held)

    with captured("hopin") as logs:
        async with server.app.router.lifespan_context(server.app):
            await server.start_a_quiz()
            await held.started.wait_async()
        runs = runs_ended(logs)
    [run] = server.backend.runs
    run_closed_at_shutdown = run.closed.is_set()
    await server.leave()

    assert run_closed_at_shutdown
    assert runs == [GameRefusal.UNAVAILABLE.value]


@pytest.mark.asyncio
async def test_the_run_deadline_during_a_held_refresh_grant_ends_the_run_unavailable_with_no_turn(sign_in_settings):
    server = OneLoopServer(sign_in_settings)
    hold = hold_grants(server.issuer, "refresh_token")

    with captured("hopin") as logs:
        async with server.app.router.lifespan_context(server.app):
            await server.start_a_quiz()
            await wait_in_a_worker(hold.parked)
            await server.scheduler.advance(GAME_RUN_DEADLINE_SECONDS)
            hold.release.set()
            await wait_in_a_worker(server.sessions.stored_refresh_token)
            await server.leave()
        runs = runs_ended(logs)

    assert runs == [GameRefusal.UNAVAILABLE.value]
    assert server.backend.runs == []


def test_stopping_the_app_closes_the_game_masters_backend_once(sign_in_settings):
    sign_in = sign_in_settings()
    backend = FakeAgentBackend()
    with serving_call(sign_in, build_issuer(sign_in), backend):
        assert backend.closes == 0
    assert backend.closes == 1
