from contextlib import ExitStack
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from logline.testing import captured
from webauth.config import installed_web_auth_config

from hopin.app import create_app
from hopin.config.constants import SESSION_RECHECK_SECONDS, WEBSOCKET_PATH
from tests.signaling.support.flow import number_frames_after_the_first
from tests.signaling.support.served_sessions import ServedSessions
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import issuer_calls_at
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_REALM
from tests.support.signed_in import SignedInMember, handshake_headers, signed_in_member
from tests.support.stores import single_process_stores

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture
def stores():
    return single_process_stores()


@pytest.fixture
def app(sign_in_settings, stores, scheduler):
    settings = sign_in_settings(max_participants_per_room=3).settings
    return create_app(
        settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        identity=stores,
        issuer_calls=issuer_calls_at(settings),
        scheduler=scheduler,
    )


@pytest.fixture
def served_sessions(app):
    return ServedSessions(app)


@pytest.fixture
def client(served_sessions):
    with TestClient(served_sessions) as shared_portal_client:
        yield shared_portal_client


@pytest.fixture
def seed(app, stores) -> Callable[..., SignedInMember]:
    config = installed_web_auth_config(app)
    return lambda **options: signed_in_member(stores, config, **options)


@pytest.fixture
def member_named(seed) -> Callable[[str], SignedInMember]:
    """The same label is the same member, so a reload or a second socket stays the same account."""
    members: dict[str, SignedInMember] = {}

    def member(label: str) -> SignedInMember:
        if label not in members:
            members[label] = seed()
        return members[label]

    return member


@pytest.fixture
def tick(client, scheduler) -> Callable[[], None]:
    """Run the session checks that fall due one `SESSION_RECHECK_SECONDS` on, on the server's own loop."""
    return lambda: client.portal.call(scheduler.advance, SESSION_RECHECK_SECONDS)


@pytest.fixture
def logs(client):
    with captured("hopin") as stream:
        yield stream


@pytest.fixture
def connect(client, member_named):
    with ExitStack() as sessions:
        yield lambda account: number_frames_after_the_first(
            sessions.enter_context(
                client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(member_named(account)))
            )
        )
