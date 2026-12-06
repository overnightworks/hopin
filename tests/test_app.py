import asyncio
import json
import secrets
import threading
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, NamedTuple

import pytest
import structlog
import structlog.testing
import tandem
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from logline import REQUEST_EVENT, WEBSOCKET_EVENT
from logline.testing import configured
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect
from webauth.admission import GroupPath
from webauth.config import WebAuthConfig, WebAuthSettingError, installed_web_auth_config
from webauth.dependencies import session_id_from_request
from webauth.ports import AccountKind, StoreUnavailableError
from webauth.postgres import SessionStoreError
from webauth.sessions import new_session_id
from webauth.web_auth import WebAuth

from hopin.app import create_app
from hopin.config.constants import (
    ACCOUNT_PATH,
    CALL_FEATURES_PATH,
    HEALTH_LIVE_PATH,
    HEALTH_PATH,
    SESSION_SWEEP_SECONDS,
    WEBSOCKET_PATH,
    SignalType,
)
from hopin.config.secret_files import StartRefusedError
from hopin.config.web_policy import AUTH_CALLBACK_PATH, AUTH_START_PATH
from tests.stores.support.waiting import wait_for
from tests.support.forwarded_clients import (
    FORWARDED_CLIENT_CASES,
    TRUSTED_PROXY,
    forwarding_headers,
    lines_of_event,
)
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls, person_claims
from tests.support.page_build import FIXTURE_SCRIPT_HASH, SIGN_IN_ICON, SIGN_IN_STYLESHEET, fixture_page_build
from tests.support.sign_in_settings import TEST_PEOPLE_REALM, TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signaling_fakes import RecordingFeature, WitnessFeatureBuilder
from tests.support.signed_in import cookie_header, handshake_headers, new_id_token, seed_member
from tests.support.stores import InThreadIdentity, single_process_stores

pytestmark = pytest.mark.integration

if TYPE_CHECKING:
    from collections.abc import Callable

    from hopin.config.settings import ServerSettings

SESSION_COOKIE = "__Host-session_id"


def signed_in_client(settings: ServerSettings) -> TestClient:
    stores = single_process_stores()
    app = create_app(
        settings, TEST_REALM, page_build=fixture_page_build(), shared_stores=in_thread_stores(), identity=stores
    )
    member = seed_member(stores, installed_web_auth_config(app))
    headers = {"cookie": cookie_header(member.set_cookie_headers)}
    return TestClient(app, base_url=TEST_PUBLIC_ORIGIN, headers=headers, follow_redirects=False)


class TestCreateApp:
    def test_returns_fastapi_application(self, sign_in_settings):
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )
        assert isinstance(app, FastAPI)

    def test_uses_provided_settings(self, sign_in_settings):
        app = create_app(
            sign_in_settings(port=9999).settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )
        assert app.state.settings.port == 9999

    def test_installs_the_web_auth_config_built_from_its_settings(self, sign_in_settings):
        sign_in = sign_in_settings()
        config = installed_web_auth_config(
            create_app(
                sign_in.settings,
                TEST_REALM,
                page_build=fixture_page_build(),
                shared_stores=in_thread_stores(),
                identity=single_process_stores(),
            )
        )
        assert isinstance(config, WebAuthConfig)
        assert config.session_secret.get_secret_value() == sign_in.session_secret

    def test_does_not_start_without_its_sign_in_files(self, sign_in_settings):
        settings = sign_in_settings().settings
        settings.session_secret_file.unlink()
        page_build = fixture_page_build()
        shared_stores = in_thread_stores()
        with pytest.raises(StartRefusedError, match="HOPIN_SESSION_SECRET_FILE"):
            create_app(
                settings,
                TEST_REALM,
                page_build=page_build,
                shared_stores=shared_stores,
                identity=single_process_stores(),
            )

    @staticmethod
    def start_with_login_group_outside_apps(sign_in_settings, realm):
        realm = realm.model_copy(
            update={"login_group": GroupPath("/teams/test"), "admin_group": GroupPath("/teams/test/admin")}
        )
        return create_app(
            sign_in_settings().settings,
            realm,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )

    def test_a_login_group_that_is_no_app_group_ends_the_start_in_one_line_while_the_people_client_is_set(
        self, sign_in_settings
    ):
        with pytest.raises(StartRefusedError) as refusal:
            self.start_with_login_group_outside_apps(sign_in_settings, TEST_PEOPLE_REALM)

        assert str(refusal.value) == (
            "REALM_LOGIN_GROUP must be a group path /apps/<name> while REALM_PEOPLE_CLIENT_ID is set"
        )

    def test_a_webauth_refusal_of_another_setting_than_the_login_group_ends_the_start_unchanged(
        self, sign_in_settings, monkeypatch
    ):
        def refuse_machine_paths(_self, _app, *, bearer, people):
            raise WebAuthSettingError("bearer.machine_paths", "must select both people routes")

        monkeypatch.setattr(WebAuth, "install", refuse_machine_paths)

        settings = sign_in_settings().settings
        page_build = fixture_page_build()
        shared_stores = in_thread_stores()
        identity = single_process_stores()

        with pytest.raises(WebAuthSettingError) as refusal:
            create_app(
                settings, TEST_PEOPLE_REALM, page_build=page_build, shared_stores=shared_stores, identity=identity
            )

        assert refusal.value.field == "bearer.machine_paths"

    def test_a_login_group_that_is_no_app_group_starts_without_the_people_client(self, sign_in_settings):
        assert isinstance(self.start_with_login_group_outside_apps(sign_in_settings, TEST_REALM), FastAPI)

    def test_does_not_start_with_two_call_features_serving_a_bearer_resource(self, sign_in_settings):
        class BearerFeature:
            sign_in_scopes: tuple[str, ...] = ()
            frame_sources: tuple[str, ...] = ()

            def __call__(self, **_: object) -> BearerFeature:
                return self

            factory = None
            router = APIRouter()
            bearer_resource = object()

        settings = sign_in_settings().settings
        page_build = fixture_page_build()
        call_features = (BearerFeature(), BearerFeature())
        shared_stores = in_thread_stores()

        with pytest.raises(StartRefusedError, match="bearer"):
            create_app(
                settings,
                TEST_REALM,
                page_build=page_build,
                shared_stores=shared_stores,
                call_features=call_features,
                identity=single_process_stores(),
            )

    def test_signs_a_member_in_through_the_issuer_it_is_given(self, sign_in_settings):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            issuer_calls=issuer_calls(issuer),
            identity=single_process_stores(),
        )
        browser = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        start = browser.get(AUTH_START_PATH)
        query = issuer.authorize(
            start.headers["location"],
            subject="subject",
            claims=person_claims(groups=[str(TEST_REALM.login_group)], username="alice"),
        )
        callback = browser.get(f"{AUTH_CALLBACK_PATH}?{query}")
        assert start.headers["location"].startswith(sign_in.settings.oidc_issuer)
        assert callback.status_code == 303
        assert any(raw.startswith(f"{SESSION_COOKIE}=") for raw in callback.headers.get_list("set-cookie"))

    def test_account_route_reads_the_sessions_the_sign_in_wrote(self, sign_in_settings):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            issuer_calls=issuer_calls(issuer),
            identity=single_process_stores(),
        )
        browser = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        start = browser.get(AUTH_START_PATH)
        query = issuer.authorize(
            start.headers["location"],
            subject="subject",
            claims=person_claims(groups=[str(TEST_REALM.login_group)], username="alice"),
        )
        browser.get(f"{AUTH_CALLBACK_PATH}?{query}")

        answer = browser.get(ACCOUNT_PATH)

        assert (answer.status_code, answer.json()) == (200, {"name": "alice"})

    def test_signs_members_in_to_the_stores_it_is_given(self, sign_in_settings):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        stores = single_process_stores()
        app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            issuer_calls=issuer_calls(issuer),
            identity=stores,
        )
        browser = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        start = browser.get(AUTH_START_PATH)
        query = issuer.authorize(
            start.headers["location"],
            subject="subject",
            claims=person_claims(groups=[str(TEST_REALM.login_group)], username="alice"),
        )
        browser.get(f"{AUTH_CALLBACK_PATH}?{query}")
        cookie = f"{SESSION_COOKIE}={browser.cookies[SESSION_COOKIE]}"
        session_id = session_id_from_request(
            Request({"type": "http", "headers": [(b"cookie", cookie.encode())]}), installed_web_auth_config(app)
        )
        assert session_id is not None
        session = stores.sessions.load(session_id)
        assert stores.accounts.get("subject") is not None
        assert session is not None
        assert session.user.id == "subject"

    def test_admits_the_member_the_sign_in_router_signed_in_to_its_pages(self, sign_in_settings):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        app = create_app(
            sign_in.settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            issuer_calls=issuer_calls(issuer),
            identity=single_process_stores(),
        )
        browser = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        start = browser.get(AUTH_START_PATH)
        query = issuer.authorize(
            start.headers["location"],
            subject="subject",
            claims=person_claims(groups=[str(TEST_REALM.login_group)], username="alice"),
        )
        callback = browser.get(f"{AUTH_CALLBACK_PATH}?{query}")
        handshake = {"origin": TEST_PUBLIC_ORIGIN, "cookie": cookie_header(callback.headers.get_list("set-cookie"))}
        with browser, browser.websocket_connect(WEBSOCKET_PATH, headers=handshake) as socket:
            socket.send_json({"type": SignalType.JOIN.value})
            room_id = socket.receive_json()["room_id"]
            for path in ["/", f"/c/{room_id}"]:
                response = browser.get(path, headers={"accept": "text/html"})
                assert (response.status_code, "location" in response.headers) == (200, False)

    def test_registers_routes(self, sign_in_settings):
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get(HEALTH_LIVE_PATH).status_code == 200

    def test_a_lapse_service_that_stops_says_so_and_turns_the_process_not_live_while_it_stays_ready(
        self, sign_in_settings, monkeypatch
    ):
        async def failing(_leases, _handle, *, every):
            raise RuntimeError

        monkeypatch.setattr(tandem.Leases, "serve_lapses", failing)
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )

        with structlog.testing.capture_logs() as logs, TestClient(app) as client:
            wait_for(lambda: client.get(HEALTH_LIVE_PATH).status_code == 503)

            assert client.get("/health").status_code == 200
        [stopped] = [entry for entry in logs if entry["event"] == "call_lapse_service.stopped"]
        assert stopped["log_level"] == "error"

    def test_serves_the_configured_stun_server_as_ice_servers(self, sign_in_settings):
        settings = sign_in_settings(stun_server="stun:stun.example.test:3478").settings
        response = signed_in_client(settings).get("/api/ice-servers")
        assert response.json() == {"iceServers": [{"urls": ["stun:stun.example.test:3478"]}]}

    def test_with_turn_off_it_serves_stun_only_and_reads_no_turn_file(self, sign_in_settings, tmp_path):
        settings = sign_in_settings(
            turn_key_id_file=tmp_path / "missing-key-id", turn_api_token_file=tmp_path / "missing-api-token"
        ).settings
        response = signed_in_client(settings).get("/api/ice-servers")
        assert response.json() == {"iceServers": [{"urls": [settings.stun_server]}]}

    @pytest.mark.parametrize(
        "path",
        ["/", SIGN_IN_STYLESHEET, SIGN_IN_ICON, CALL_FEATURES_PATH],
    )
    def test_serves_the_page_and_its_assets(self, sign_in_settings, path):
        assert signed_in_client(sign_in_settings().settings).get(path).status_code == 200

    def test_the_policy_admits_the_scripts_of_the_shell_by_their_hash(self, sign_in_settings):
        response = signed_in_client(sign_in_settings().settings).get("/health")

        assert f"script-src 'self' '{FIXTURE_SCRIPT_HASH}';" in response.headers["content-security-policy"]

    @pytest.mark.parametrize(
        ("frame_sources", "expected"),
        [
            ((), "frame-src 'none';"),
            (("https://framed.example",), "frame-src https://framed.example;"),
            (
                ("https://framed.example", "https://other.example"),
                "frame-src https://framed.example https://other.example;",
            ),
        ],
    )
    def test_the_policy_admits_exactly_the_origins_the_call_features_frame(
        self, sign_in_settings, frame_sources, expected
    ):
        features = (WitnessFeatureBuilder(RecordingFeature(), frame_sources=frame_sources),)
        settings = sign_in_settings().settings

        response = TestClient(
            create_app(
                settings,
                TEST_REALM,
                page_build=fixture_page_build(),
                shared_stores=in_thread_stores(),
                call_features=features,
                identity=single_process_stores(),
            ),
            base_url=TEST_PUBLIC_ORIGIN,
        ).get("/health")

        assert expected in response.headers["content-security-policy"]

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_generated_documentation_is_not_served(self, sign_in_settings, path):
        assert signed_in_client(sign_in_settings().settings).get(path).status_code == 404


WAIT_CAP_SECONDS = 5


class QueuingTimer:
    def __init__(self, callback):
        self.callback = callback
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class QueuingScheduler:
    """Holds timers until the test queues the callback as a task, whether or not the timer was cancelled."""

    def __init__(self):
        self.timer = None

    def call_later(self, _delay_seconds, callback):
        self.timer = QueuingTimer(callback)
        return self.timer

    def queue_due_callback(self):
        return asyncio.get_running_loop().create_task(self.timer.callback())


class TestExpiredSessionSweep:
    @pytest.fixture
    def swept(self, sign_in_settings, scheduler):
        stores = single_process_stores()
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=stores,
            scheduler=scheduler,
        )
        account = stores.accounts.create_for_subject("subject", "name", "user", kind=AccountKind.PERSON)
        now = datetime.now(UTC)
        created_at = now - timedelta(hours=2)
        expired = stores.sessions.create(
            account.id,
            session_id=new_session_id(),
            now=created_at,
            expires_at=now - timedelta(hours=1),
            refresh_token=None,
            id_token=new_id_token(),
            account_language=None,
        )
        live = stores.sessions.create(
            account.id,
            session_id=new_session_id(),
            now=created_at,
            expires_at=now + timedelta(hours=1),
            refresh_token=None,
            id_token=new_id_token(),
            account_language=None,
        )
        return app, stores.sessions, expired, live

    def test_the_lifespan_removes_expired_sessions_every_interval_and_keeps_live_ones(self, swept, scheduler):
        app, sessions, expired, live = swept
        with TestClient(app):
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
            assert [sessions.load(expired.id), sessions.load(live.id) is not None] == [None, True]

    def test_the_lifespan_sweeps_again_every_following_interval(self, swept, scheduler):
        app, sessions, _, _ = swept
        with TestClient(app):
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
            now = datetime.now(UTC)
            later = sessions.create(
                "subject",
                session_id=new_session_id(),
                now=now - timedelta(hours=2),
                expires_at=now - timedelta(hours=1),
                refresh_token=None,
                id_token=new_id_token(),
                account_language=None,
            )
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
            assert sessions.load(later.id) is None

    def test_the_lifespan_stops_a_sweep_that_is_still_running_at_shutdown(self, swept, scheduler, monkeypatch):
        app, sessions, _, _ = swept
        scan_started, scan_released = threading.Event(), threading.Event()
        scans = []
        delete_expired = sessions.delete_expired

        def held_scan(now):
            scans.append(now)
            scan_started.set()
            scan_released.wait()
            return delete_expired(now)

        monkeypatch.setattr(sessions, "delete_expired", held_scan)

        async def shut_down_during_the_scan():
            try:
                async with app.router.lifespan_context(app):
                    running = asyncio.create_task(scheduler.advance(SESSION_SWEEP_SECONDS))
                    await asyncio.to_thread(scan_started.wait, WAIT_CAP_SECONDS)
                    assert scan_started.is_set()
            finally:
                scan_released.set()
            await running
            timer_pending_after_the_scan = scheduler.has_pending_timer()
            await scheduler.advance(SESSION_SWEEP_SECONDS * 2)
            return timer_pending_after_the_scan

        timer_pending_after_the_scan = asyncio.run(shut_down_during_the_scan())
        assert (len(scans), timer_pending_after_the_scan, scheduler.has_pending_timer()) == (1, False, False)

    def test_a_sweep_queued_before_shutdown_removes_nothing_once_the_lifespan_has_stopped(self, sign_in_settings):
        stores = single_process_stores()
        scheduler = QueuingScheduler()
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=stores,
            scheduler=scheduler,
        )
        now = datetime.now(UTC)
        account = stores.accounts.create_for_subject("subject", "name", "user", kind=AccountKind.PERSON)
        expired = stores.sessions.create(
            account.id,
            session_id=new_session_id(),
            now=now - timedelta(hours=2),
            expires_at=now - timedelta(hours=1),
            refresh_token=None,
            id_token=new_id_token(),
            account_language=None,
        )

        async def shut_down_with_the_sweep_queued():
            async with app.router.lifespan_context(app):
                queued = scheduler.queue_due_callback()
            await queued

        asyncio.run(shut_down_with_the_sweep_queued())
        assert (stores.sessions.load(expired.id) is not None, scheduler.timer.cancelled) == (True, True)

    def test_the_lifespan_stops_the_sweep_at_shutdown(self, swept, scheduler):
        app, sessions, expired, _ = swept
        with TestClient(app):
            pass
        asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
        assert sessions.load(expired.id) is not None

    @pytest.mark.parametrize("failure", [SessionStoreError, StoreUnavailableError])
    def test_a_sweep_the_store_refuses_deletes_nothing_and_the_next_cycle_retries_it(
        self, swept, scheduler, monkeypatch, failure
    ):
        app, sessions, expired, _ = swept
        outage = [failure()]
        delete_expired = sessions.delete_expired

        def refused_once(now):
            if outage:
                raise outage.pop()
            return delete_expired(now)

        monkeypatch.setattr(sessions, "delete_expired", refused_once)
        with structlog.testing.capture_logs() as logs, TestClient(app):
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
            kept_while_refused = sessions.load(expired.id) is not None
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))

        assert (kept_while_refused, sessions.load(expired.id)) == (True, None)
        assert [entry["event"] for entry in logs if entry["event"] == "sessions.sweep_refused"] == [
            "sessions.sweep_refused"
        ]

    def test_a_sweep_that_removed_nothing_logs_nothing(self, swept, scheduler):
        app, sessions, expired, _ = swept
        sessions.delete(expired.id)
        with structlog.testing.capture_logs() as logs, TestClient(app):
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
        assert [entry["event"] for entry in logs if entry["event"] == "sessions.swept"] == []

    def test_a_sweep_that_removed_sessions_logs_only_the_count(self, swept, scheduler):
        app, *_ = swept
        with structlog.testing.capture_logs() as logs, TestClient(app):
            asyncio.run(scheduler.advance(SESSION_SWEEP_SECONDS))
        assert [entry for entry in logs if entry["event"] == "sessions.swept"] == [
            {"event": "sessions.swept", "log_level": "info", "removed_count": 1}
        ]


class ProxiedStack(NamedTuple):
    app: FastAPI
    stores: InThreadIdentity


@pytest.fixture
def proxied_stack(sign_in_settings) -> ProxiedStack:
    stores = single_process_stores()
    app = create_app(
        sign_in_settings(trusted_proxies=TRUSTED_PROXY).settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        identity=stores,
    )
    return ProxiedStack(app, stores)


@pytest.fixture
def proxied_client(proxied_stack) -> Callable[..., TestClient]:
    def client_from(peer: str, headers: dict[str, str] | None = None) -> TestClient:
        return TestClient(
            proxied_stack.app,
            base_url=TEST_PUBLIC_ORIGIN,
            follow_redirects=False,
            headers=headers or {},
            client=(peer, 50000),
        )

    return client_from


class TestRequestLine:
    def test_a_request_writes_one_json_line_with_its_route_and_without_its_path(self, sign_in_settings, capsys):
        app = create_app(
            sign_in_settings().settings,
            TEST_REALM,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(),
            identity=single_process_stores(),
        )
        probe = secrets.token_urlsafe(8)

        with configured("hopin"), TestClient(app, base_url=TEST_PUBLIC_ORIGIN) as client:
            client.get(f"{HEALTH_PATH}?probe={probe}")

        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        (request,) = [line for line in lines if line["event"] == REQUEST_EVENT]
        assert request["service"] == "hopin"
        assert request["route"] == HEALTH_PATH
        assert request["status"] == HTTPStatus.OK
        assert isinstance(request["duration_ms"], int | float)
        assert probe not in json.dumps(request)

    def test_a_trusted_proxy_makes_the_forwarded_client_the_address_and_the_admitted_person_the_sub(
        self, proxied_stack, proxied_client, capsys
    ):
        member = seed_member(proxied_stack.stores, installed_web_auth_config(proxied_stack.app))
        client = proxied_client(
            TRUSTED_PROXY,
            headers={"cookie": cookie_header(member.set_cookie_headers), "x-forwarded-for": "198.51.100.7"},
        )

        with configured("hopin"):
            client.get(ACCOUNT_PATH)

        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        (request,) = [line for line in lines if line["event"] == REQUEST_EVENT]
        assert request["ip"] == "198.51.100.7"
        assert request["sub"] == member.account.id

    @pytest.mark.parametrize(("peer", "forwarded_for", "client_address"), FORWARDED_CLIENT_CASES)
    def test_a_request_the_stack_answers_itself_names_the_client_the_proxies_resolve(
        self, proxied_client, capsys, peer, forwarded_for, client_address
    ):
        client = proxied_client(peer, headers=forwarding_headers(forwarded_for))

        with configured("hopin"):
            malformed = client.get("/%0a")

        (request,) = lines_of_event(capsys.readouterr().out, REQUEST_EVENT)
        assert malformed.status_code == HTTPStatus.BAD_REQUEST
        assert request["ip"] == client_address

    @pytest.mark.parametrize(("peer", "forwarded_for", "client_address"), FORWARDED_CLIENT_CASES)
    def test_a_refused_page_request_names_the_client_the_proxies_resolve(
        self, proxied_client, capsys, peer, forwarded_for, client_address
    ):
        client = proxied_client(peer, headers=forwarding_headers(forwarded_for))

        with configured("hopin"):
            client.get(ACCOUNT_PATH)

        (request,) = lines_of_event(capsys.readouterr().out, REQUEST_EVENT)
        assert request["ip"] == client_address
        assert request["sub"] is None

    @pytest.mark.parametrize(("peer", "forwarded_for", "client_address"), FORWARDED_CLIENT_CASES)
    def test_a_socket_session_names_its_person_and_the_client_the_proxies_resolve(
        self, proxied_stack, proxied_client, capsys, peer, forwarded_for, client_address
    ):
        member = seed_member(proxied_stack.stores, installed_web_auth_config(proxied_stack.app))
        headers = {**handshake_headers(member), **forwarding_headers(forwarded_for)}
        client = proxied_client(peer)

        with configured("hopin"), client, client.websocket_connect(WEBSOCKET_PATH, headers=headers) as socket:
            socket.send_text(json.dumps({"type": SignalType.JOIN.value}))
            socket.receive_json()

        (session,) = lines_of_event(capsys.readouterr().out, WEBSOCKET_EVENT)
        assert session["sub"] == member.account.id
        assert session["ip"] == client_address

    @pytest.mark.parametrize(("peer", "forwarded_for", "client_address"), FORWARDED_CLIENT_CASES)
    def test_a_refused_socket_upgrade_names_no_person_and_the_client_the_proxies_resolve(
        self, proxied_client, capsys, peer, forwarded_for, client_address
    ):
        client = proxied_client(peer)
        headers = {**handshake_headers(None), **forwarding_headers(forwarded_for)}

        with (
            configured("hopin"),
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(WEBSOCKET_PATH, headers=headers),
        ):
            pass

        (session,) = lines_of_event(capsys.readouterr().out, WEBSOCKET_EVENT)
        assert session["sub"] is None
        assert session["ip"] == client_address
