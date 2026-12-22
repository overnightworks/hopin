from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI, Request
from webauth.config import web_auth_config
from webauth.dependencies import (
    ConnectionRefusal,
    admit_session,
    request_language,
    request_theme,
    session_id_from_request,
)
from webauth.policies import SecurityHeadersPolicy, default_content_security_policy
from webauth.web_auth import WebAuthStores

from hopin.app import load_pages
from hopin.auth.sign_in import (
    build_sign_in_configs,
    build_web_auth,
    create_pages_router,
    words_logout_button_label,
)
from hopin.web.languages import APP_LANGUAGES
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_harness import WHO_AM_I_PATH, SignInHarness
from tests.support.sign_in_settings import TEST_REALM
from tests.support.stores import single_process_stores

if TYPE_CHECKING:
    from collections.abc import Callable

    from webauth.languages import AppLanguages
    from webauth.ports import AuditSink
    from webauth.testing import FakeIssuer

    from hopin.stores.identity import IdentityStores


@pytest.fixture
def make_harness(sign_in_settings) -> Callable[..., SignInHarness]:
    def make(
        *,
        stores_of: Callable[[AuditSink | None], IdentityStores] = single_process_stores,
        key_set_of: FakeIssuer | None = None,
        windows_line_ending: bool = False,
        client_secret: str | None = None,
        audit: AuditSink | None = None,
        languages: AppLanguages = APP_LANGUAGES,
        logout_button_label: Callable[[str], str] = words_logout_button_label,
    ) -> SignInHarness:
        sign_in = sign_in_settings()
        if client_secret is not None:
            sign_in = replace(sign_in, client_secret=client_secret)
        sign_in.settings.oidc_client_secret_file.write_text(
            sign_in.client_secret + ("\r\n" if windows_line_ending else "\n")
        )
        issuer = build_issuer(sign_in)
        calls = issuer_calls(issuer)
        configs = build_sign_in_configs(sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits, calls)
        if key_set_of is not None:
            calls = replace(calls, fetch_key_set=key_set_of.fetch_key_set)
        stores = stores_of(audit)
        accounts, sessions = stores.accounts, stores.sessions
        app = FastAPI()
        session_transaction = stores.session_transaction
        _, sign_in_pages = load_pages(fixture_page_build(), languages, request_language, request_theme)
        web_auth = build_web_auth(
            configs,
            WebAuthStores(sign_in=stores.sign_in_transaction, sessions=session_transaction),
            sign_in_pages,
            languages,
            request_language,
            SecurityHeadersPolicy(content_security_policy=default_content_security_policy()),
            calls,
            logout_button_label=logout_button_label,
        )
        app.include_router(create_pages_router(sign_in_pages))

        @app.get(WHO_AM_I_PATH)
        def who_am_i(request: Request) -> dict[str, object]:
            config = web_auth_config(request)
            session_id = session_id_from_request(request, config)
            if session_id is None:
                return {"user": None}
            admitted = admit_session(session_id, sessions=sessions, config=config)
            if isinstance(admitted, ConnectionRefusal):
                return {"user": None}
            return {"user": {"id": admitted.id, "username": admitted.username}, "session_id": session_id}

        web_auth.install(app, bearer=None, people=None)
        return SignInHarness(sign_in, issuer, accounts, sessions, configs.web_auth, app, stores.sign_in_transaction)

    return make


@pytest.fixture
def harness(make_harness) -> SignInHarness:
    return make_harness()
