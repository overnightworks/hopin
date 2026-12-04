import json
import re
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING
from urllib.parse import quote, urlencode

import pytest
import structlog.testing
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webauth.config import WebAuthConfig, installed_web_auth_config
from webauth.languages import AppLanguages
from webauth.middleware.security_headers import STRICT_TRANSPORT_SECURITY
from webauth.policies import SecurityHeadersPolicy, default_content_security_policy
from webauth.ports import AccountEventKind
from webauth.web_auth import WebAuthStores

from hopin.app import create_app, load_pages
from hopin.auth.gate import session_gate
from hopin.auth.sign_in import SignInConfigs, build_sign_in_configs, build_web_auth
from hopin.config.constants import (
    ACCOUNT_CONSOLE_PATH,
    ACCOUNT_PATH,
    AUTH_CALLBACK_PATH,
    AUTH_START_PATH,
    BACKCHANNEL_LOGOUT_PATH,
    CALL_FEATURES_PATH,
    HEALTH_LIVE_PATH,
    HEALTH_PATH,
    ICE_SERVERS_PATH,
    LOGIN_PATH,
    LOGOUT_PATH,
    NO_ACCESS_PATH,
    PERMISSIONS_POLICY,
    WEBSOCKET_PATH,
    SignalType,
)
from hopin.web.request_language import APP_LANGUAGES
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls, person_claims
from tests.support.page_build import (
    FIXTURE_ANNOUNCER_HASH,
    FIXTURE_DIRECTORY,
    FIXTURE_SCRIPT_HASH,
    IMMUTABLE_FILE,
    SIGN_IN_FONT,
    SIGN_IN_ICON,
    SIGN_IN_STYLESHEET,
    SOURCE_LANGUAGE_DIRECTORY,
    VERSION_FILE,
    fixture_page_build,
)
from tests.support.sign_in_settings import (
    END_SESSION_URL,
    TEST_ISSUER,
    TEST_PUBLIC_ORIGIN,
    TEST_REALM,
    SignInSettings,
)
from tests.support.signed_in import SeededMember, cookie_header, handshake_headers, seed_member
from tests.support.stores import InThreadIdentity, session_transaction_of, single_process_stores

pytestmark = pytest.mark.integration

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


BROWSER_ACCEPT = {"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
FETCH_ACCEPT = {"accept": "application/json"}
LOOKALIKE_PATHS = [
    "/health/",
    "/HEALTH",
    f"{TEST_PUBLIC_ORIGIN}//health",
    "/auth/start/",
    "/auth/callback/x",
    "/login/",
    "/LOGIN",
    "/no-access/x",
    f"{SIGN_IN_ICON}/",
    f"{SIGN_IN_ICON}x",
    f"{SIGN_IN_STYLESHEET}/",
    f"{SIGN_IN_STYLESHEET}x",
    f"{SIGN_IN_FONT}/",
    f"{SIGN_IN_FONT}x",
    "/_app/immutable/assets/..%2Ffixture-font.woff2",
    "/_app/immutable/assets/..%2Fx.js",
    "/logout/",
    f"{BACKCHANNEL_LOGOUT_PATH}/",
    f"{BACKCHANNEL_LOGOUT_PATH}x",
    BACKCHANNEL_LOGOUT_PATH.upper(),
]
SIGN_IN_PAGES = {
    LOGIN_PATH: SOURCE_LANGUAGE_DIRECTORY / "login.html",
    NO_ACCESS_PATH: SOURCE_LANGUAGE_DIRECTORY / "no-access.html",
}
LOGIN_FAILED_PAGE = SOURCE_LANGUAGE_DIRECTORY / "login-failed.html"
FORM_POST = {"content-type": "application/x-www-form-urlencoded"}
SAME_ORIGIN_FORM_POST = {**FORM_POST, "origin": TEST_PUBLIC_ORIGIN}
JSON_POST = {"content-type": "application/json"}
CROSS_SITE_FORM_POST = {**FORM_POST, "origin": "https://evil.example"}
EXPECTED_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; base-uri 'self'; "
    f"script-src 'self' '{FIXTURE_SCRIPT_HASH}'; "
    f"style-src 'self' 'unsafe-hashes' '{FIXTURE_ANNOUNCER_HASH}'; "
    "connect-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self'; "
    "manifest-src 'self'; worker-src 'self'; frame-src 'none'; frame-ancestors 'none'; form-action 'self'"
)
IMMUTABLE_CACHE_CONTROL = "private, max-age=31536000, immutable"
ABSENT_FILE = "/_app/immutable/absent.js"
SESSION_LIFETIME = timedelta(hours=12)


class Application:
    """create_app over stores the test holds, reached through an https client like a browser's."""

    def __init__(self, sign_in: SignInSettings, languages: AppLanguages = APP_LANGUAGES, **options) -> None:
        self.stores = single_process_stores()
        self.issuer = build_issuer(sign_in)
        self.app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            languages=languages,
            shared_stores=in_thread_stores(),
            identity=self.stores,
            issuer_calls=issuer_calls(self.issuer),
            **options,
        )
        self.config = installed_web_auth_config(self.app)
        self.client = TestClient(self.app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)

    def __enter__(self) -> Application:
        """Starts the app, whose calls are served once it holds its lease."""
        self.client.__enter__()
        return self

    def __exit__(self, *exception: object) -> None:
        self.client.__exit__(*exception)

    def seed(self, **options) -> SeededMember:
        return seed_member(self.stores, self.config, **options)

    def request(self, method: str, path: str, member: SeededMember | None = None, *, body: bytes = b"", **headers: str):
        if member is not None:
            headers = {**headers, "cookie": cookie_header(member.set_cookie_headers)}
        return self.client.request(method, path, headers=headers, content=body)

    def post_logout_token(self, subject: str, **headers: str):
        """What the issuer's back-channel logout sends: a form post with no origin, cookie or fetch metadata."""
        body = urlencode({"logout_token": self.issuer.logout_token(subject)}).encode()
        url = f"http://hopin:8080{BACKCHANNEL_LOGOUT_PATH}"
        return self.request("POST", url, body=body, **{**FORM_POST, **headers})

    def get(self, path: str, member: SeededMember | None = None, **headers: str):
        return self.request("GET", path, member, **headers)


@pytest.fixture
def application(sign_in_settings: Callable[..., SignInSettings]) -> Iterator[Application]:
    with Application(sign_in_settings()) as started:
        yield started


@contextmanager
def hosted_room(application: Application, member: SeededMember) -> Iterator[str]:
    with application.client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(member)) as socket:
        socket.send_json({"type": SignalType.JOIN.value})
        yield str(socket.receive_json()["room_id"])


class TestSignedOut:
    def test_a_navigation_to_the_home_page_is_sent_through_the_sign_in(self, application):
        response = application.get("/", **BROWSER_ACCEPT)
        assert response.status_code == 302
        assert response.headers["location"] == "/auth/start?next=%2F"

    def test_a_navigation_to_a_call_link_is_sent_through_the_sign_in_and_back(self, application):
        response = application.get("/c/abc?x=1", **BROWSER_ACCEPT)
        assert response.status_code == 302
        assert response.headers["location"] == "/auth/start?next=%2Fc%2Fabc%3Fx%3D1"

    def test_a_navigation_to_the_account_console_is_sent_through_the_sign_in(self, application):
        response = application.get(ACCOUNT_CONSOLE_PATH, **BROWSER_ACCEPT)
        assert response.status_code == 302
        assert response.headers["location"] == "/auth/start?next=%2Faccount"

    @pytest.mark.parametrize(
        ("path", "headers"),
        [
            (ICE_SERVERS_PATH, FETCH_ACCEPT),
            (CALL_FEATURES_PATH, FETCH_ACCEPT),
            ("/", FETCH_ACCEPT),
            (ACCOUNT_PATH, FETCH_ACCEPT),
            (ACCOUNT_CONSOLE_PATH, FETCH_ACCEPT),
            (ICE_SERVERS_PATH, {"accept": "*/*"}),
        ],
    )
    def test_a_call_that_is_not_a_navigation_gets_401_and_no_location(self, application, path, headers):
        response = application.get(path, **headers)
        assert response.status_code == 401
        assert "location" not in response.headers

    def test_the_health_check_answers_only_its_status(self, application):
        assert application.get(HEALTH_PATH).json() == {"status": "ok"}
        assert application.client.head(HEALTH_PATH).status_code == 200

    def test_the_liveness_check_is_public(self, application):
        assert application.get(HEALTH_LIVE_PATH).json() == {"status": "ok"}

    def test_the_sign_in_start_is_public(self, application):
        response = application.get(AUTH_START_PATH, **BROWSER_ACCEPT)
        assert response.status_code == 303
        assert response.headers["location"].startswith(TEST_ISSUER)

    @pytest.mark.parametrize("path", [SIGN_IN_STYLESHEET, *SIGN_IN_PAGES])
    def test_the_sign_in_pages_and_their_stylesheets_are_public(self, application, path):
        assert application.get(path, **BROWSER_ACCEPT).status_code == 200

    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    @pytest.mark.parametrize(
        ("path", "content_type"),
        [
            (SIGN_IN_STYLESHEET, "text/css; charset=utf-8"),
            (SIGN_IN_FONT, "font/woff2"),
            (SIGN_IN_ICON, "image/svg+xml"),
        ],
        ids=["stylesheet", "font", "icon"],
    )
    def test_a_file_a_sign_in_page_names_is_public_with_its_type_and_kept_a_year(
        self, application, path, content_type, method
    ):
        response = application.request(method, path, None, **BROWSER_ACCEPT)

        assert (response.status_code, response.headers["content-type"], response.headers["cache-control"]) == (
            200,
            content_type,
            IMMUTABLE_CACHE_CONTROL,
        )

    @pytest.mark.parametrize("path", ["/", "/c/abc", "/c/new"])
    def test_the_sign_in_redirect_of_a_page_is_revalidated_every_time(self, application, path):
        response = application.get(path, **BROWSER_ACCEPT)

        assert (response.status_code, response.headers["cache-control"]) == (302, "no-cache")

    @pytest.mark.parametrize("path", SIGN_IN_PAGES)
    @pytest.mark.parametrize(("headers", "status"), [(FETCH_ACCEPT, 401), (BROWSER_ACCEPT, 302)], ids=["fetch", "form"])
    def test_a_post_to_a_sign_in_page_is_gated_never_answered_by_its_route(self, application, path, headers, status):
        response = application.request("POST", path, None, **SAME_ORIGIN_FORM_POST, **headers)

        assert response.status_code == status
        assert "cache-control" not in response.headers
        if status == 302:
            assert response.headers["location"] == f"/auth/start?next={quote(path, safe='')}"

    @pytest.mark.parametrize("path", LOOKALIKE_PATHS)
    def test_a_path_that_only_looks_like_a_public_path_is_gated(self, application, path):
        response = application.get(path, **BROWSER_ACCEPT)
        assert response.status_code in {302, 401}

    def test_a_foreign_host_header_changes_nothing_about_the_redirect(self, application):
        plain = application.get("/c/abc", **BROWSER_ACCEPT)
        foreign = application.get("/c/abc", **BROWSER_ACCEPT, host="evil.example")
        assert foreign.status_code == 302
        assert foreign.headers["location"] == plain.headers["location"]
        assert all("evil.example" not in value for value in foreign.headers.values())


class TestSignedIn:
    def test_a_member_reaches_every_page_and_the_ice_servers(self, application):
        member = application.seed()
        with hosted_room(application, member) as room_id:
            for path in ["/", f"/c/{room_id}", ICE_SERVERS_PATH, CALL_FEATURES_PATH]:
                assert application.get(path, member, **BROWSER_ACCEPT).status_code == 200, path

    def test_a_session_of_another_application_instance_is_refused(self, sign_in_settings):
        sign_in = sign_in_settings()
        first, second = Application(sign_in), Application(sign_in)
        member = first.seed()
        assert second.get("/", member, **BROWSER_ACCEPT).status_code == 302
        assert second.get(ICE_SERVERS_PATH, member, **FETCH_ACCEPT).status_code == 401


class TestSignInPages:
    @pytest.mark.parametrize("signed_in", [False, True])
    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    @pytest.mark.parametrize("path", SIGN_IN_PAGES)
    def test_the_page_is_the_same_static_page_for_everyone_and_never_redirects(
        self, application, path, method, signed_in
    ):
        member = application.seed() if signed_in else None

        response = application.request(method, path, member, **BROWSER_ACCEPT)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "location" not in response.headers
        assert response.content == (SIGN_IN_PAGES[path].read_bytes() if method == "GET" else b"")
        assert member is None or application.stores.sessions.load(member.session.id) is not None

    @pytest.mark.parametrize("signed_in", [False, True])
    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    @pytest.mark.parametrize("path", SIGN_IN_PAGES)
    def test_the_page_names_its_language_carries_its_etag_and_is_revalidated(
        self, application, path, method, signed_in
    ):
        member = application.seed() if signed_in else None

        response = application.request(method, path, member, **BROWSER_ACCEPT, **{"accept-language": "en"})

        assert (response.headers["content-language"], response.headers["cache-control"]) == ("en", "no-cache")
        assert "etag" in response.headers

    @pytest.mark.parametrize("path", SIGN_IN_PAGES)
    def test_a_post_by_a_member_is_the_routes_405_and_no_page(self, application, path):
        response = application.request("POST", path, application.seed(), **SAME_ORIGIN_FORM_POST, **FETCH_ACCEPT)

        assert response.status_code == 405
        assert "cache-control" not in response.headers

    @pytest.mark.parametrize("path", SIGN_IN_PAGES)
    def test_the_page_is_the_prerender_of_the_language_the_browser_asks_for_and_varies_by_it(self, application, path):
        response = application.request("GET", path, None, **BROWSER_ACCEPT, **{"accept-language": "en"})

        assert response.content == (FIXTURE_DIRECTORY / "en" / SIGN_IN_PAGES[path].name).read_bytes()
        assert {"accept-language", "cookie"} <= {tag.strip().lower() for tag in response.headers["vary"].split(",")}


class TestLogout:
    def cleared_cookie_paths(self, response):
        cleared = {}
        for raw in response.headers.get_list("set-cookie"):
            _, *attributes = raw.split("; ")
            if "max-age=0" in (attribute.lower() for attribute in attributes):
                path = next(a for a in attributes if a.lower().startswith("path="))
                cleared[raw.split("=", 1)[0]] = f"Path={path.split('=', 1)[1]}"
        return cleared

    def expected_cleared_paths(self, application):
        return {application.config.session_cookie_name: "Path=/"}

    def test_a_member_gets_the_end_session_page_and_loses_the_session_and_its_cookie(self, application):
        member = application.seed()

        response = application.request("POST", LOGOUT_PATH, member, **SAME_ORIGIN_FORM_POST)

        assert response.status_code == 200
        assert f'<form method="post" action="{END_SESSION_URL}">' in response.text
        assert response.headers["cache-control"] == "no-store"
        assert "form-action https://issuer.test.invalid" in response.headers["content-security-policy"]
        assert application.stores.sessions.load(member.session.id) is None
        assert self.cleared_cookie_paths(response) == self.expected_cleared_paths(application)

    @pytest.mark.parametrize("session", ["none", "deleted", "forged"])
    def test_a_person_without_a_usable_session_still_gets_the_end_session_page_and_cleared_cookies(
        self, application, session
    ):
        member = application.seed() if session == "deleted" else None
        if member is not None:
            application.stores.sessions.delete(member.session.id)
        headers = dict(SAME_ORIGIN_FORM_POST)
        if session == "forged":
            headers["cookie"] = f"{application.config.session_cookie_name}=forged"

        response = application.request("POST", LOGOUT_PATH, member, **headers)

        assert response.status_code == 200
        assert f'action="{END_SESSION_URL}"' in response.text
        assert "id_token_hint" not in response.text
        assert self.cleared_cookie_paths(response) == self.expected_cleared_paths(application)

    @pytest.mark.parametrize(
        "headers",
        [
            CROSS_SITE_FORM_POST,
            {**FORM_POST, "sec-fetch-site": "cross-site"},
            FORM_POST,
            JSON_POST,
            {**FORM_POST, "sec-fetch-site": "same-site", "origin": "https://evil.test.invalid"},
            {**FORM_POST, "referer": "https://evil.test.invalid/x"},
        ],
        ids=[
            "foreign-origin",
            "cross-site",
            "no-origin-evidence",
            "json-without-evidence",
            "sibling-subdomain",
            "referer-only",
        ],
    )
    def test_a_logout_another_site_triggers_is_refused_and_keeps_the_session(self, application, headers):
        member = application.seed()

        response = application.request("POST", LOGOUT_PATH, member, **headers)

        assert response.status_code == 403
        assert "location" not in response.headers
        assert self.cleared_cookie_paths(response) == {}
        assert application.stores.sessions.load(member.session.id) is not None

    def test_a_logout_the_browser_marks_same_origin_is_accepted_without_an_origin_header(self, application):
        member = application.seed()

        response = application.request("POST", LOGOUT_PATH, member, **FORM_POST, **{"sec-fetch-site": "same-origin"})

        assert response.status_code == 200
        assert application.stores.sessions.load(member.session.id) is None

    def test_a_get_is_not_a_logout(self, application):
        member = application.seed()

        response = application.get(LOGOUT_PATH, member, **BROWSER_ACCEPT)

        assert response.status_code == 405
        assert application.stores.sessions.load(member.session.id) is not None

    def test_a_get_signed_out_is_sent_through_the_sign_in(self, application):
        response = application.get(LOGOUT_PATH, **BROWSER_ACCEPT)

        assert response.status_code == 302
        assert response.headers["location"] == "/auth/start?next=%2Flogout"


class TestBackchannelLogout:
    def test_the_issuer_as_it_posts_ends_the_sessions_without_origin_cookie_or_fetch_metadata(self, application):
        member = application.seed()
        other_device = seed_member(application.stores, application.config, account=member.account)
        other_member = application.seed()

        with structlog.testing.capture_logs() as logs:
            response = application.post_logout_token(member.account.id, host="hopin:8080")

        assert response.status_code == 200
        assert application.stores.sessions.load(member.session.id) is None
        assert application.stores.sessions.load(other_device.session.id) is None
        assert application.stores.sessions.load(other_member.session.id) is not None
        ended = [log for log in logs if log.get("kind") == AccountEventKind.BACKCHANNEL_LOGOUT.value]
        assert [log["sub"] for log in ended] == [member.account.id]
        assert member.account.username not in json.dumps(logs)

    @pytest.mark.parametrize(
        "path", [f"{BACKCHANNEL_LOGOUT_PATH}/", f"{BACKCHANNEL_LOGOUT_PATH}x", BACKCHANNEL_LOGOUT_PATH.upper()]
    )
    def test_a_lookalike_path_is_not_exempt_from_the_origin_check(self, application, path):
        assert application.request("POST", path, **FORM_POST).status_code == 403

    def test_the_exemption_leaves_a_cross_site_logout_refused(self, application):
        assert application.request("POST", LOGOUT_PATH, **CROSS_SITE_FORM_POST).status_code == 403

    @pytest.mark.parametrize(
        "path", [f"{BACKCHANNEL_LOGOUT_PATH}x", f"{BACKCHANNEL_LOGOUT_PATH}/", BACKCHANNEL_LOGOUT_PATH.upper()]
    )
    def test_a_lookalike_path_is_not_public_for_a_post(self, application, path):
        response = application.request("POST", path, **{"sec-fetch-site": "same-origin"})
        assert response.status_code == 401
        assert "location" not in response.headers

    @pytest.mark.parametrize(
        ("headers", "status"), [(BROWSER_ACCEPT, 302), (FETCH_ACCEPT, 401)], ids=["navigation", "fetch"]
    )
    def test_a_get_is_gated_and_never_reaches_the_route(self, application, headers, status):
        response = application.get(BACKCHANNEL_LOGOUT_PATH, **headers)
        assert response.status_code == status
        if status == 401:
            assert "location" not in response.headers
        else:
            assert response.headers["location"].startswith(AUTH_START_PATH)

    def test_a_form_of_32_kib_is_accepted_and_one_byte_over_is_refused(self, application):
        padded = b"logout_token=" + b"a" * (32 * 1024 - len(b"logout_token="))
        accepted = application.request("POST", BACKCHANNEL_LOGOUT_PATH, body=padded, **FORM_POST)
        refused = application.request("POST", BACKCHANNEL_LOGOUT_PATH, body=padded + b"a", **FORM_POST)
        assert accepted.status_code == 400
        assert refused.status_code == 413

    def test_a_form_of_33_kib_to_the_path_is_refused(self, application):
        body = b"logout_token=" + b"a" * (33 * 1024)
        assert application.request("POST", BACKCHANNEL_LOGOUT_PATH, body=body, **FORM_POST).status_code == 413

    def test_every_other_path_takes_only_4_kib(self, application):
        over = b"a" * (5 * 1024)
        assert application.request("POST", LOGOUT_PATH, body=over, **SAME_ORIGIN_FORM_POST).status_code == 413

    def test_every_answer_of_the_path_is_not_cached(self, application):
        oversized = b"a" * (33 * 1024)
        answers = {
            200: application.post_logout_token("nobody"),
            400: application.request("POST", BACKCHANNEL_LOGOUT_PATH, **FORM_POST),
            413: application.request("POST", BACKCHANNEL_LOGOUT_PATH, body=oversized, **FORM_POST),
        }
        for status, response in answers.items():
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"

    def test_other_paths_keep_their_cache_headers(self, application):
        assert application.get(HEALTH_PATH).headers.get("cache-control") != "no-store"


GERMAN_ALONE = AppLanguages(offered=("de",), default="de")
LANG_ATTRIBUTE = re.compile(r'<html lang="([^"]*)"')


def page_language(response) -> str:
    match = LANG_ATTRIBUTE.search(response.text)
    assert match is not None
    return match.group(1)


class TestPageLanguage:
    @pytest.mark.parametrize("path", ["/", "/c/abc", "/login", "/no-access"])
    def test_every_built_page_is_answered_in_the_browsers_language_with_its_own_etag(self, application, path):
        member = application.seed()
        with hosted_room(application, member) as room_id:
            german = application.get(path.replace("abc", room_id), member, **{"accept-language": "de"})
            english = application.get(path.replace("abc", room_id), member, **{"accept-language": "en"})

        assert (page_language(german), page_language(english)) == ("de", "en")
        assert german.headers["etag"] != english.headers["etag"]

    def test_the_login_failed_page_is_answered_in_the_browsers_language(self, application):
        response = application.get(f"{AUTH_CALLBACK_PATH}?state=x", **{"accept-language": "en"})

        assert (response.status_code, page_language(response)) == (403, "en")

    def test_the_accounts_tag_beats_the_browsers_header(self, application):
        member = application.seed(account_language="en")

        response = application.get("/login", member, **{"accept-language": "de"})

        assert page_language(response) == "en"

    @pytest.mark.parametrize("header", ["fr", "xx-YY;q=1, fr;q=0.5", "not a header", None])
    def test_a_language_nobody_offers_is_answered_in_german(self, application, header):
        headers = {} if header is None else {"accept-language": header}

        assert page_language(application.get("/login", **headers)) == "de"

    def test_with_german_alone_every_request_is_answered_in_german(self, sign_in_settings):
        german_alone = Application(sign_in_settings(), GERMAN_ALONE)
        member = german_alone.seed(account_language="en")

        response = german_alone.get("/login", member, **{"accept-language": "en"})

        assert page_language(response) == "de"


class TestRevalidation:
    @pytest.mark.parametrize("path", ["/", "/c/abc", "/login", "/no-access", VERSION_FILE])
    def test_every_page_and_the_version_file_answers_no_cache_with_its_etag(self, application, path):
        member = application.seed()
        with hosted_room(application, member) as room_id:
            response = application.get(path.replace("abc", room_id), member, **BROWSER_ACCEPT)
        assert (response.headers["cache-control"], "etag" in response.headers) == ("no-cache", True)

    def test_the_admitted_callback_that_sets_the_session_cookie_is_never_stored(self, application):
        start = application.get(AUTH_START_PATH, **BROWSER_ACCEPT)
        query = application.issuer.authorize(
            start.headers["location"],
            subject="anna",
            claims=person_claims(groups=[str(TEST_REALM.login_group)], username="anna"),
        )

        callback = application.get(f"{AUTH_CALLBACK_PATH}?{query}", **BROWSER_ACCEPT)

        assert (callback.status_code, callback.headers["location"]) == (303, "/")
        assert callback.headers["cache-control"] == "no-store"
        assert start.headers["cache-control"] == "no-store"

    def test_a_refused_callback_answer_is_not_stored(self, application):
        response = application.get(AUTH_CALLBACK_PATH, **BROWSER_ACCEPT)
        assert (response.status_code, response.content) == (403, LOGIN_FAILED_PAGE.read_bytes())
        assert response.headers["cache-control"] == "no-store"


class TestSessionLifetime:
    def test_a_session_ends_after_twelve_hours(self, sign_in_settings):
        sign_in = sign_in_settings()
        stores = single_process_stores()
        now = [1_800_000_000.0]
        configs = build_sign_in_configs(sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits)
        config: WebAuthConfig = replace(configs.web_auth, wall_clock=lambda: now[0])
        member = seed_member(stores, config)
        app = FastAPI()

        @app.get("/")
        def home() -> str:
            return "home"

        install_gate(app, sign_in, replace(configs, web_auth=config), stores)

        client = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        headers = {**BROWSER_ACCEPT, "cookie": cookie_header(member.set_cookie_headers)}

        now[0] += SESSION_LIFETIME.total_seconds() - 1
        assert client.get("/", headers=headers).status_code == 200
        now[0] += 2
        assert client.get("/", headers=headers).status_code == 302


class TestPageBuildAssets:
    @pytest.mark.parametrize(
        ("headers", "status"), [(FETCH_ACCEPT, 401), (BROWSER_ACCEPT, 302)], ids=["fetch", "navigation"]
    )
    @pytest.mark.parametrize("path", [IMMUTABLE_FILE, VERSION_FILE, ABSENT_FILE], ids=["immutable", "version", "miss"])
    def test_a_signed_out_request_below_the_app_directory_is_gated_and_stored_for_no_long_time(
        self, application, path, headers, status
    ):
        response = application.get(path, **headers)

        assert response.status_code == status
        assert "max-age" not in response.headers.get("cache-control", "")

    def test_a_signed_in_fetch_of_an_immutable_file_is_kept_a_year_by_the_browser_alone(self, application):
        response = application.get(IMMUTABLE_FILE, application.seed(), **FETCH_ACCEPT)

        assert (response.status_code, response.headers["cache-control"]) == (200, IMMUTABLE_CACHE_CONTROL)

    def test_the_not_modified_answer_for_an_immutable_file_carries_the_same_cache_control(self, application):
        member = application.seed()
        etag = application.get(IMMUTABLE_FILE, member).headers["etag"]

        response = application.get(IMMUTABLE_FILE, member, **{"if-none-match": etag})

        assert (response.status_code, response.headers["cache-control"]) == (304, IMMUTABLE_CACHE_CONTROL)

    def test_a_signed_in_miss_below_the_app_directory_is_a_404_that_is_never_stored(self, application):
        response = application.get(ABSENT_FILE, application.seed(), **FETCH_ACCEPT)

        assert (response.status_code, response.headers["cache-control"]) == (404, "no-store")

    def test_the_version_file_is_revalidated_on_every_use(self, application):
        response = application.get(VERSION_FILE, application.seed(), **FETCH_ACCEPT)

        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache")

    def test_the_call_features_are_revalidated_on_every_use(self, application):
        response = application.get(CALL_FEATURES_PATH, application.seed(), **FETCH_ACCEPT)

        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache")


def install_gate(app: FastAPI, sign_in: SignInSettings, configs: SignInConfigs, stores: InThreadIdentity) -> None:
    _, sign_in_pages = load_pages(fixture_page_build(), APP_LANGUAGES, lambda _request: "de")
    web_auth = build_web_auth(
        configs,
        WebAuthStores(sign_in=stores.transaction, sessions=session_transaction_of(stores.sessions)),
        sign_in_pages,
        lambda _request: "de",
        SecurityHeadersPolicy(
            content_security_policy=default_content_security_policy(), permissions_policy=PERMISSIONS_POLICY
        ),
        issuer_calls(build_issuer(sign_in)),
        gate=session_gate(sign_in_pages.public_rule),
    )
    web_auth.install(app, bearer=None)


class TestSecurityHeaders:
    @pytest.mark.parametrize(
        ("method", "path", "signed_in", "headers", "status"),
        [
            ("GET", "/", False, BROWSER_ACCEPT, 302),
            ("GET", "/c/abc?x=1", False, BROWSER_ACCEPT, 302),
            ("GET", ICE_SERVERS_PATH, False, FETCH_ACCEPT, 401),
            ("GET", CALL_FEATURES_PATH, False, FETCH_ACCEPT, 401),
            ("GET", IMMUTABLE_FILE, False, FETCH_ACCEPT, 401),
            ("GET", "/", False, FETCH_ACCEPT, 401),
            ("GET", ACCOUNT_PATH, False, FETCH_ACCEPT, 401),
            ("GET", ACCOUNT_CONSOLE_PATH, False, BROWSER_ACCEPT, 302),
            ("GET", HEALTH_PATH, False, {}, 200),
            ("HEAD", HEALTH_PATH, False, {}, 200),
            ("GET", AUTH_START_PATH, False, BROWSER_ACCEPT, 303),
            ("GET", AUTH_CALLBACK_PATH, False, {}, 403),
            *[
                ("GET", path, False, BROWSER_ACCEPT, 200)
                for path in [*SIGN_IN_PAGES, SIGN_IN_STYLESHEET, SIGN_IN_FONT, SIGN_IN_ICON]
            ],
            ("POST", LOGOUT_PATH, False, CROSS_SITE_FORM_POST, 403),
            *[("GET", path, False, BROWSER_ACCEPT, 302) for path in LOOKALIKE_PATHS],
            ("GET", "/", True, BROWSER_ACCEPT, 200),
            ("GET", ACCOUNT_CONSOLE_PATH, True, BROWSER_ACCEPT, 303),
            ("GET", ICE_SERVERS_PATH, True, FETCH_ACCEPT, 200),
            ("GET", CALL_FEATURES_PATH, True, FETCH_ACCEPT, 200),
            ("GET", IMMUTABLE_FILE, True, FETCH_ACCEPT, 200),
            ("GET", "/c/{room}", True, BROWSER_ACCEPT, 200),
            ("GET", "/c/unknown", True, BROWSER_ACCEPT, 200),
        ],
    )
    def test_every_answer_carries_the_headers(self, application, method, path, signed_in, headers, status):
        member = application.seed() if signed_in else None
        with hosted_room(application, member) if member else nullcontext("") as room_id:
            response = application.request(method, path.format(room=room_id), member, **headers)
        assert response.status_code == status
        assert response.headers["content-security-policy"] == EXPECTED_CONTENT_SECURITY_POLICY
        assert response.headers["permissions-policy"] == PERMISSIONS_POLICY
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert "referrer-policy" in response.headers
        assert response.headers["strict-transport-security"] == STRICT_TRANSPORT_SECURITY
