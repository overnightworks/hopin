import pytest
from starlette.websockets import WebSocket
from webauth.config import installed_web_auth_config

from hopin.app import create_app
from hopin.config.constants import WEBSOCKET_PATH
from hopin.rooms.models import Account
from hopin.signaling.identity import SessionIdentityResolver
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import issuer_calls_at
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import signed_in_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration


def handshake(app, headers: dict[str, str]) -> WebSocket:
    scope = {
        "type": "websocket",
        "app": app,
        "path": WEBSOCKET_PATH,
        "query_string": b"",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
    }
    return WebSocket(scope, receive=None, send=None)


class TestSessionIdentityResolver:
    @pytest.mark.asyncio
    async def test_resolve_answers_the_session_account_and_refuses_a_handshake_without_a_cookie(self, sign_in_settings):
        stores = single_process_stores()
        settings = sign_in_settings().settings
        app = create_app(
            settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=stores,
            issuer_calls=issuer_calls_at(settings),
        )
        member = signed_in_member(stores, installed_web_auth_config(app))
        resolver = SessionIdentityResolver()
        origin = {"origin": TEST_PUBLIC_ORIGIN}

        admitted = await resolver.resolve(handshake(app, {**origin, "cookie": member.session.cookie_header}))
        refused = await resolver.resolve(handshake(app, origin))

        assert admitted == Account(id=member.account.id, name=member.account.username)
        assert refused is None
