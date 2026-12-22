"""The game master's surroundings in one place: a fake issuer, a fake agent backend, the stores and a starter."""

import asyncio
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from agents.config import AgentConfig, ChatGateway
from fastapi import FastAPI
from starlette.requests import HTTPConnection
from webauth.admission import AppRole
from webauth.dependencies import request_language, request_theme
from webauth.languages import AppLanguages
from webauth.policies import SecurityHeadersPolicy, default_content_security_policy
from webauth.ports import AccountKind
from webauth.web_auth import WebAuthStores

from hopin.agent.backend import QuizGameMaster, StarterPerson
from hopin.agent.settings import AgentSettings
from hopin.app import load_pages
from hopin.auth.sign_in import build_sign_in_configs, build_web_auth
from hopin.game.quiz import QUIZ_TOPICS, Speaker, Turn, question_request
from hopin.web.languages import APP_LANGUAGES
from tests.game.support.fake_agent_backend import FakeAgentBackend
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls, refresh_token_for
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_REALM
from tests.support.signed_in import signed_in_member
from tests.support.stores import InThreadIdentity, session_transaction_of, single_process_stores

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.testing import FakeIssuer
    from webauth.testing.single_process_stores import SingleProcessSessionStore

    from tests.support.sign_in_settings import SignInSettings

WAIT_CAP_SECONDS = 10
API_GROUP = "/services/scenario/api"
# A quiz's first run: it asks for the first question.
OPENING = (Turn(Speaker.HOPIN, question_request(QUIZ_TOPICS[0])),)
# An app offering a second language, so a starter's own language differs from the default.
OFFERING_GERMAN_AND_ENGLISH = AppLanguages(offered=("de", "en"), default="de")


class StoreSpy:
    """The session store, signalling each stored refresh token, so a test can wait for a worker's write."""

    def __init__(self, sessions: SingleProcessSessionStore) -> None:
        self._sessions = sessions
        self.stored_refresh_token = threading.Event()

    def __getattr__(self, name):
        return getattr(self._sessions, name)

    def replace_refresh_token(self, session_id, *, refresh_token):
        stored = self._sessions.replace_refresh_token(session_id, refresh_token=refresh_token)
        self.stored_refresh_token.set()
        return stored


@dataclass
class World:
    issuer: FakeIssuer
    backend: FakeAgentBackend
    stores: InThreadIdentity
    sessions: StoreSpy
    relying_party: object
    web_auth: object
    app: FastAPI

    @property
    def game_master(self):
        return QuizGameMaster(self.backend, self.starter_person)

    @property
    def starter_person(self):
        return StarterPerson(self.relying_party, session_transaction_of(self.sessions), self.web_auth, request_language)

    def starter(self, name="anna", *, with_refresh_token=True, role=None, account_language=None):
        """A socket's connection carrying the session cookie of a member, whose account has `account_language` as
        its language tag, and the member."""
        account = self.stores.accounts.create_for_subject(
            f"subject-{name}", name, role=role or AppRole.USER, kind=AccountKind.PERSON
        )
        refresh_token = refresh_token_for(self.issuer, account.id) if with_refresh_token else None
        member = signed_in_member(
            self.stores, self.web_auth, account=account, refresh_token=refresh_token, account_language=account_language
        )
        return self.connection_with(member.session.cookie_header), member

    def connection_with(self, cookie):
        headers = [] if cookie is None else [(b"cookie", cookie.encode())]
        return HTTPConnection({"type": "websocket", "app": self.app, "headers": headers})


def build_world(sign_in: SignInSettings, languages: AppLanguages = APP_LANGUAGES) -> World:
    issuer = build_issuer(sign_in)
    calls = issuer_calls(issuer)
    configs = build_sign_in_configs(sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits, calls)
    stores = single_process_stores()
    sessions = StoreSpy(stores.sessions)
    _, sign_in_pages = load_pages(fixture_page_build(), languages, request_language, request_theme)
    auth = build_web_auth(
        configs,
        WebAuthStores(sign_in=stores.transaction, sessions=session_transaction_of(sessions)),
        sign_in_pages,
        languages,
        request_language,
        SecurityHeadersPolicy(content_security_policy=default_content_security_policy()),
        calls,
    )
    app = FastAPI()
    auth.install(app, bearer=None, people=None)
    return World(issuer, FakeAgentBackend(), stores, sessions, auth.relying_party, configs.web_auth, app)


async def wait_in_a_worker(event):
    assert await asyncio.to_thread(event.wait, WAIT_CAP_SECONDS)


async def cancelled(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def agent_settings(key_file: Path) -> AgentSettings:
    gateway = ChatGateway(origin="http://gateway.test:4000", key_file=key_file)
    return AgentSettings(agent=AgentConfig(gateway=gateway, api_group=API_GROUP))


def runs_ended(logs) -> list[str]:
    """How each game master run ended, as its line says: the reason of a run that showed no line, else its outcome."""
    return [line.get("reason", line["outcome"]) for line in logs.events("game_master_run.ended")]
