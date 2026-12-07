import pytest
from fastapi.testclient import TestClient
from webauth.config import installed_web_auth_config

from hopin.app import create_app
from hopin.config.constants import ACCOUNT_CONSOLE_PATH, ACCOUNT_PATH
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import issuer_calls_at
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_ISSUER, TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import signed_in_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration


@pytest.fixture
def stores():
    return single_process_stores()


@pytest.fixture
def app(sign_in_settings, stores):
    settings = sign_in_settings().settings
    return create_app(
        settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        identity=stores,
        issuer_calls=issuer_calls_at(settings),
    )


@pytest.fixture
def browser(app):
    return TestClient(app, base_url=TEST_PUBLIC_ORIGIN)


class TestAccountRoute:
    def test_answers_a_signed_in_member_with_exactly_their_username(self, app, stores, browser):
        member = signed_in_member(stores, installed_web_auth_config(app))

        answer = browser.get(ACCOUNT_PATH, headers={"cookie": member.session.cookie_header})

        assert (answer.status_code, answer.json()) == (200, {"name": member.account.username})

    @pytest.mark.parametrize("session", ["absent", "ended"])
    def test_refuses_a_request_without_a_live_session_and_names_nobody(self, app, stores, browser, session):
        member = signed_in_member(stores, installed_web_auth_config(app))
        headers = {"accept": "application/json"}
        if session == "ended":
            stores.sessions.delete(member.session.session_id)
            headers["cookie"] = member.session.cookie_header

        answer = browser.get(ACCOUNT_PATH, headers=headers)

        assert answer.status_code == 401
        assert member.account.username not in answer.text


class TestAccountConsoleRoute:
    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    def test_sends_a_signed_in_member_to_the_issuers_account_console(self, app, stores, browser, method):
        member = signed_in_member(stores, installed_web_auth_config(app))

        answer = browser.request(
            method,
            ACCOUNT_CONSOLE_PATH,
            params={"next": "https://example.org"},
            headers={"cookie": member.session.cookie_header},
            follow_redirects=False,
        )

        assert (answer.status_code, answer.headers["location"]) == (303, f"{TEST_ISSUER}/account")
