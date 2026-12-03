import io
import json
import secrets
import time
import zipfile
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
import structlog.testing
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect
from webauth.admission import AppRole
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind
from webauth.sessions import new_session_id

from hopin.agent.tools import JOIN_CALL
from hopin.app import create_app
from hopin.config.constants import (
    ACCOUNT_PATH,
    AUTH_CALLBACK_PATH,
    AUTH_START_PATH,
    HEALTH_PATH,
    HOME_PATH,
    NO_ACCESS_PATH,
    SESSION_ENDED_CLOSE_CODE,
    WEBSOCKET_PATH,
    RoomClosedReason,
    SignalType,
)
from hopin.config.web_policy import RETURN_TO_QUERY_PARAMETER
from tests.support.dialed_call import join_arguments
from tests.support.fake_issuer import FakeIssuer
from tests.support.in_thread_stores import in_thread_stores
from tests.support.page_build import fixture_page_build
from tests.support.people_export import ask, erase, export_path, read_archive, withheld_counts
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import handshake_headers, new_id_token, seed_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration

WITHHELD_KINDS = ["session_id", "refresh_token", "id_token", "resume_token", "call_replay_frame"]
ZERO_WITHHELD = [
    {"kind": kind, "count": 0, "reason": reason}
    for kind, reason in zip(WITHHELD_KINDS, ["secret", "secret", "secret", "secret", "others"], strict=True)
]


@pytest.fixture
def stores():
    return single_process_stores()


class SettableWallClock:
    """The real wall clock until a test sets a reading."""

    def __init__(self):
        self.seconds = None

    def __call__(self):
        return time.time() if self.seconds is None else self.seconds


@pytest.fixture
def wall_clock():
    return SettableWallClock()


@pytest.fixture
def app(sign_in_settings, stores, wall_clock):
    return create_app(
        sign_in_settings().settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        identity=stores,
        wall_clock=wall_clock,
    )


@pytest.fixture
def client(app):
    with TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False) as shared_portal_client:
        yield shared_portal_client


@pytest.fixture
def config(app):
    return installed_web_auth_config(app)


@pytest.fixture
def person(stores, config):
    """A signed-in person whose subject is the label; a role other than a member's makes them an admin."""

    def make(subject, role=None):
        account = stores.accounts.create_for_subject(
            subject, subject, AppRole.USER if role is None else role, kind=AccountKind.PERSON
        )
        return seed_member(stores, config, account=account)

    return make


@pytest.fixture
def admin(person):
    return person("olga", role=AppRole.ADMIN)


def stored_state_of_anna(stores, scene):
    """Everything stored about anna: her account, her collection and each complete session, secrets revealed."""
    sessions = []
    for session_id in scene.session_ids:
        stored = stores.sessions.load(session_id)
        refresh_token = None if stored.refresh_token is None else stored.refresh_token.get_secret_value()
        sessions.append((stored.id, stored.user, stored.created_at, stored.expires_at, refresh_token))
    return stores.accounts.get("anna"), stores.sessions.summaries_for_user("anna"), sessions


@dataclass
class Scene:
    """Anna hosts a call with ben in it and has two sessions, one of them with a refresh token."""

    room_id: str
    refresh_token: str
    session_ids: list[str]
    session_times: list[tuple[datetime, datetime]]
    ben_subject: str
    anna_frames_held: int
    sensitive: list[str] = field(repr=False)


def an_older_session(stores, anna, refresh_token, id_token):
    """A session of anna's that began an hour before her current one and ends two hours before it."""
    return stores.sessions.create(
        "anna",
        session_id=new_session_id(),
        now=anna.session.created_at - timedelta(hours=1),
        expires_at=anna.session.expires_at - timedelta(hours=2),
        refresh_token=SecretStr(refresh_token),
        id_token=id_token,
        account_language=None,
    )


@pytest.fixture
def scene(client, stores, person):
    anna = person("anna")
    ben_subject = f"ben-{secrets.token_hex(4)}"
    ben = person(ben_subject)
    refresh_token = secrets.token_urlsafe()
    older_id_token = new_id_token()
    older = an_older_session(stores, anna, refresh_token, older_id_token)
    with ExitStack() as open_sockets:
        anna_socket = open_sockets.enter_context(
            client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(anna))
        )
        anna_socket.send_json({"type": SignalType.JOIN.value})
        created = anna_socket.receive_json()
        ben_socket = open_sockets.enter_context(
            client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(ben))
        )
        ben_socket.send_json({"type": SignalType.JOIN.value, "room_id": created["room_id"]})
        ben_seat = ben_socket.receive_json()
        frames_to_anna = [created, anna_socket.receive_json()]
        anna_socket.send_json({"type": SignalType.MEDIA_STATE.value, "audio": True, "video": False, "seq": 1})
        ben_socket.receive_json()
        ben_socket.send_json({"type": SignalType.MEDIA_STATE.value, "audio": False, "video": True, "seq": 1})
        frames_to_anna.append(anna_socket.receive_json())
        yield Scene(
            room_id=created["room_id"],
            refresh_token=refresh_token,
            session_ids=[anna.session.id, older.id],
            session_times=[
                (older.created_at, anna.session.expires_at - timedelta(hours=2)),
                (anna.session.created_at, anna.session.expires_at),
            ],
            ben_subject=ben_subject,
            anna_frames_held=len(frames_to_anna),
            sensitive=[
                anna.session.id,
                older.id,
                refresh_token,
                anna.session.id_token.get_secret_value(),
                older_id_token.get_secret_value(),
                created["resume_token"],
                created["participant_id"],
                ben_seat["resume_token"],
                ben_seat["participant_id"],
                ben_subject,
            ],
        )


class TestExportOfAPerson:
    def test_answers_a_zip_of_export_json_listing_the_account_sessions_and_seats(self, client, admin, scene):
        answer = ask(client, "anna", admin)

        names, export = read_archive(answer.content)
        assert answer.status_code == 200
        assert answer.headers["content-type"] == "application/zip"
        assert answer.headers["content-disposition"] == 'attachment; filename="hopin-person-export.zip"'
        assert names == ["export.json"]
        assert list(export) == ["people_export", "app", "subject", "exported_at", "data", "files", "withheld"]
        assert (export["people_export"], export["app"], export["subject"], export["files"]) == (1, "hopin", "anna", [])
        assert export["data"]["account"] == {"name": "anna", "role": AppRole.USER}
        assert export["data"]["sessions"] == [
            {
                "started_at": started.isoformat().replace("+00:00", "Z"),
                "expires_at": expires.isoformat().replace("+00:00", "Z"),
            }
            for started, expires in scene.session_times
        ]
        assert export["data"]["seats"] == [{"call_id": scene.room_id, "host": True}]
        assert export["withheld"] == [
            {"kind": "session_id", "count": 2, "reason": "secret"},
            {"kind": "refresh_token", "count": 1, "reason": "secret"},
            {"kind": "id_token", "count": 2, "reason": "secret"},
            {"kind": "resume_token", "count": 1, "reason": "secret"},
            {"kind": "call_replay_frame", "count": scene.anna_frames_held, "reason": "others"},
        ]

    def test_counts_only_the_sessions_that_hold_an_id_token(self, client, stores, admin, person):
        anna = person("anna")
        stores.sessions.create(
            "anna",
            session_id=new_session_id(),
            now=anna.session.created_at,
            expires_at=anna.session.expires_at,
            refresh_token=None,
            id_token=None,
            account_language=None,
        )

        _, export = read_archive(ask(client, "anna", admin).content)

        withheld = {entry["kind"]: entry["count"] for entry in export["withheld"]}
        assert (withheld["session_id"], withheld["id_token"]) == (2, 1)

    def test_lists_the_sessions_oldest_first(self, client, admin, scene):
        _, export = read_archive(ask(client, "anna", admin).content)

        started = [entry["started_at"] for entry in export["data"]["sessions"]]
        assert len(set(started)) == 2
        assert started == sorted(started)

    def test_stamps_the_export_with_the_configured_clock_in_whole_seconds(self, client, admin, config, wall_clock):
        export_time = int(config.wall_clock()) + 90
        wall_clock.seconds = export_time + 0.75

        _, export = read_archive(ask(client, "anna", admin).content)

        assert export["exported_at"] == datetime.fromtimestamp(export_time, UTC).isoformat().replace("+00:00", "Z")

    def test_holds_neither_a_secret_nor_another_persons_data(self, client, admin, scene):
        answer = ask(client, "anna", admin)

        with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
            text = archive.read("export.json").decode()
        leaked = [value for value in scene.sensitive if value in text or value.encode() in answer.content]
        assert leaked == []

    def test_holds_only_the_rows_and_seats_of_the_subject_asked_for(self, client, admin, scene):
        _, ben_export = read_archive(ask(client, scene.ben_subject, admin).content)
        _, other_case = read_archive(ask(client, "Anna", admin).content)

        assert ben_export["data"]["account"]["name"] == scene.ben_subject
        assert len(ben_export["data"]["sessions"]) == 1
        assert ben_export["data"]["seats"] == [{"call_id": scene.room_id, "host": False}]
        assert withheld_counts(ben_export)["session_id"] == 1
        assert other_case["subject"] == "Anna"
        assert other_case["data"] == {"account": None, "sessions": [], "seats": []}

    def test_lists_one_seat_for_each_socket_with_the_host_flag_of_its_room(self, client, admin, person):
        anna, ben = person("anna"), person("ben")
        with ExitStack() as open_sockets:
            sockets = [
                open_sockets.enter_context(client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(member)))
                for member in (anna, anna, anna, ben)
            ]
            sockets[0].send_json({"type": SignalType.JOIN.value})
            sockets[0].receive_json()
            sockets[3].send_json({"type": SignalType.JOIN.value})
            guest_room = sockets[3].receive_json()["room_id"]
            sockets[1].send_json({"type": SignalType.JOIN.value, "room_id": guest_room})
            sockets[1].receive_json()

            _, export = read_archive(ask(client, "anna", admin).content)

        seats = export["data"]["seats"]
        hosted = [seat for seat in seats if seat["host"]]
        assert len(seats) == 3
        assert len(hosted) == 1
        assert hosted[0]["call_id"] not in {None, guest_room}
        assert {"call_id": guest_room, "host": False} in seats
        assert {"call_id": None, "host": False} in seats
        assert withheld_counts(export)["resume_token"] == 3

    def test_lists_the_account_of_a_person_with_no_session(self, client, admin, stores):
        stores.accounts.create_for_subject("anna", "anna", AppRole.USER, kind=AccountKind.PERSON)

        _, export = read_archive(ask(client, "anna", admin).content)

        assert export["data"] == {"account": {"name": "anna", "role": AppRole.USER}, "sessions": [], "seats": []}
        assert export["withheld"] == ZERO_WITHHELD

    def test_answers_an_empty_export_for_an_unknown_subject_and_creates_nothing(self, client, admin, stores):
        with structlog.testing.capture_logs() as logs:
            answer = ask(client, "ghost", admin)

        _, export = read_archive(answer.content)
        assert answer.status_code == 200
        assert export["subject"] == "ghost"
        assert export["data"] == {"account": None, "sessions": [], "seats": []}
        assert export["withheld"] == []
        assert export["files"] == []
        assert stores.accounts.get("ghost") is None
        assert "ghost" not in json.dumps(logs)

    def test_answers_the_head_of_the_export_without_a_body(self, client, admin, scene):
        got, head = ask(client, "anna", admin), ask(client, "anna", admin, method="HEAD")

        assert head.status_code == 200
        assert head.headers["content-type"] == got.headers["content-type"]
        assert head.headers["content-disposition"] == got.headers["content-disposition"]
        assert head.content == b""


class TestWhoMayExport:
    def test_refuses_a_member_who_is_not_an_admin_without_naming_the_person(self, client, person, scene):
        member = person("mallory")

        answer = ask(client, "anna", member)

        assert answer.status_code == 403
        assert "anna" not in answer.text
        assert ask(client, "anna", member, method="HEAD").status_code == 403

    def test_refuses_an_admin_who_became_a_member_at_her_next_sign_in(self, client, admin, stores):
        assert ask(client, "anna", admin).status_code == 200
        stores.accounts.set_role("olga", AppRole.USER)

        assert ask(client, "anna", admin).status_code == 403

    @pytest.mark.parametrize(
        ("accept", "status"), [("text/html", 302), ("application/json", 401)], ids=["navigation", "api call"]
    )
    def test_refuses_a_request_without_a_session_before_the_route(self, client, scene, accept, status):
        answer = ask(client, "anna", headers={"accept": accept})

        assert answer.status_code == status
        assert "anna" not in answer.text
        if status == 302:
            location = urlsplit(answer.headers["location"])
            assert location.path == AUTH_START_PATH
            assert parse_qs(location.query)[RETURN_TO_QUERY_PARAMETER] == [export_path("anna")]

    @pytest.mark.parametrize(
        ("method", "subject_path"),
        [("POST", export_path("anna")), ("DELETE", export_path("anna")), ("POST", "/api/admin/people/anna")],
        ids=["POST on the export", "DELETE on the export", "POST on the person"],
    )
    def test_offers_no_way_to_change_a_person_but_by_erasing_one(
        self, client, admin, scene, stores, method, subject_path
    ):
        before = stored_state_of_anna(stores, scene)

        answer = client.request(
            method,
            subject_path,
            headers={**handshake_headers(admin, origin=TEST_PUBLIC_ORIGIN)},
        )

        assert answer.status_code in {404, 405}
        assert stored_state_of_anna(stores, scene) == before
        assert len(before[2]) == 2


def erasure_body(subject, *, dry_run=False, account=0, sessions=0, seats=0, calls=0):
    return {
        "people_erasure": 1,
        "app": "hopin",
        "subject": subject,
        "dry_run": dry_run,
        "kinds": [
            {"kind": "account", "count": account},
            {"kind": "session", "count": sessions},
            {"kind": "seat", "count": seats},
        ],
        "affects_others": [{"kind": "call", "count": calls, "action": "end"}],
    }


def api_call_status(client, member):
    return client.get(
        ACCOUNT_PATH, headers={**handshake_headers(member, origin=None), "accept": "application/json"}
    ).status_code


@pytest.fixture
def two_sessions(stores, person):
    """Anna with an account and two sessions, and no seat."""
    anna = person("anna")
    an_older_session(stores, anna, secrets.token_urlsafe(), new_id_token())
    return anna


@pytest.fixture
def open_sockets():
    with ExitStack() as sockets:
        yield sockets


@pytest.fixture
def call_of(client, open_sockets):
    """Seats the host and then the guest in one call, with every frame of the joining read; returns both sockets."""

    def seat(host, guest):
        host_socket = open_sockets.enter_context(
            client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(host))
        )
        host_socket.send_json({"type": SignalType.JOIN.value})
        room_id = host_socket.receive_json()["room_id"]
        guest_socket = open_sockets.enter_context(
            client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(guest))
        )
        guest_socket.send_json({"type": SignalType.JOIN.value, "room_id": room_id})
        guest_socket.receive_json()
        host_socket.receive_json()
        return host_socket, guest_socket

    return seat


class TestErasureOfAPerson:
    def test_a_real_run_answers_what_it_removed_and_the_cookie_is_refused_after(
        self, client, admin, stores, two_sessions
    ):
        assert api_call_status(client, two_sessions) == 200

        answer = erase(client, "anna", admin)

        assert answer.status_code == 200
        assert answer.headers["cache-control"] == "no-store"
        assert answer.json() == erasure_body("anna", account=1, sessions=2)
        assert (stores.accounts.get("anna"), stores.sessions.summaries_for_user("anna")) == (None, ())
        assert api_call_status(client, two_sessions) == 401

    def test_a_dry_run_answers_the_same_counts_and_changes_nothing(self, client, admin, stores, two_sessions):
        answer = erase(client, "anna", admin, dry_run=True)

        assert answer.status_code == 200
        assert answer.headers["cache-control"] == "no-store"
        assert answer.json() == erasure_body("anna", dry_run=True, account=1, sessions=2)
        assert stores.accounts.get("anna") is not None
        assert len(stores.sessions.summaries_for_user("anna")) == 2
        assert api_call_status(client, two_sessions) == 200

    def test_an_unknown_subject_answers_zeros_and_creates_nothing(self, client, admin, stores):
        with structlog.testing.capture_logs() as logs:
            answer = erase(client, "ghost", admin)

        assert (answer.status_code, answer.json()) == (200, erasure_body("ghost"))
        assert stores.accounts.get("ghost") is None
        assert "ghost" not in json.dumps(logs)

    def test_a_second_run_answers_zeros(self, client, admin, two_sessions):
        erase(client, "anna", admin)

        assert erase(client, "anna", admin).json() == erasure_body("anna")

    def test_leaves_another_persons_rows_alone(self, client, admin, stores, two_sessions, person):
        person("ben")

        erase(client, "anna", admin)

        assert stores.accounts.get("ben") is not None
        assert len(stores.sessions.summaries_for_user("ben")) == 1

    def test_the_export_after_a_real_run_is_empty(self, client, admin, two_sessions):
        erase(client, "anna", admin)

        _, export = read_archive(ask(client, "anna", admin).content)

        assert export["data"] == {"account": None, "sessions": [], "seats": []}

    def test_logs_one_line_with_the_counts_and_never_the_subject(self, client, admin, two_sessions):
        with structlog.testing.capture_logs() as logs:
            erase(client, "anna", admin)

        [erased] = [line for line in logs if line["event"] == "person.erased"]
        assert (erased["dry_run"], erased["accounts"], erased["sessions"]) == (False, 1, 2)
        assert "anna" not in json.dumps(logs)

    def test_a_guest_seat_is_closed_as_a_session_end_and_the_call_hears_it_left(self, client, admin, person, call_of):
        host_socket, guest_socket = call_of(person("ben"), person("anna"))

        answer = erase(client, "anna", admin)

        assert answer.json() == erasure_body("anna", account=1, sessions=1, seats=1)
        assert host_socket.receive_json()["type"] == SignalType.PARTICIPANT_LEFT.value
        with pytest.raises(WebSocketDisconnect) as closed:
            guest_socket.receive_json()
        assert closed.value.code == SESSION_ENDED_CLOSE_CODE

    def test_a_hosted_call_ends_at_once_for_everyone_without_the_hosts_name(self, client, admin, person, call_of):
        _, guest_socket = call_of(person("anna"), person("ben"))

        answer = erase(client, "anna", admin)

        assert answer.json() == erasure_body("anna", account=1, sessions=1, seats=1, calls=1)
        closed = guest_socket.receive_json()
        assert (closed["type"], closed["reason"], closed["host_name"]) == (
            SignalType.ROOM_CLOSED.value,
            RoomClosedReason.ENDED.value,
            "",
        )

    def test_a_dry_run_counts_the_seat_and_the_call_and_leaves_both_running(self, client, admin, person, call_of):
        host_socket, guest_socket = call_of(person("anna"), person("ben"))

        answer = erase(client, "anna", admin, dry_run=True)
        host_socket.send_json({"type": SignalType.MEDIA_STATE.value, "audio": True, "video": False, "seq": 1})

        assert answer.json() == erasure_body("anna", dry_run=True, account=1, sessions=1, seats=1, calls=1)
        assert guest_socket.receive_json()["type"] == SignalType.MEDIA_STATE.value

    def test_the_own_mcp_token_of_an_erased_person_is_refused(self, dialed_call):
        account, _, seat = dialed_call.seated()
        _, olga = dialed_call.member(role=AppRole.ADMIN)
        token = dialed_call.token(account)
        assert dialed_call.call(token, JOIN_CALL, join_arguments(seat)).status == 200

        erased = erase(dialed_call.client, account.id, olga)

        assert erased.status_code == 200
        assert dialed_call.call(token, JOIN_CALL, join_arguments(seat)).status == 403


class TestWhoMayErase:
    @pytest.mark.parametrize(
        ("caller", "status"),
        [
            pytest.param(lambda client, person, scene: erase(client, "anna", person("mallory")), 403, id="a member"),
            pytest.param(
                lambda client, person, scene: erase(client, "anna", headers={"accept": "application/json"}),
                401,
                id="no session for an api call",
            ),
            pytest.param(
                lambda client, person, scene: erase(client, "anna", headers={"accept": "text/html"}),
                302,
                id="no session for a navigation",
            ),
            pytest.param(
                lambda client, person, scene: erase(
                    client, "anna", person("olga", role=AppRole.ADMIN), origin="https://page.test.invalid"
                ),
                403,
                id="a page of another site",
            ),
        ],
    )
    def test_a_refused_caller_changes_nothing_and_is_told_nothing(self, client, person, scene, stores, caller, status):
        before = stored_state_of_anna(stores, scene)

        answer = caller(client, person, scene)

        assert answer.status_code == status
        assert "anna" not in answer.text
        assert "people_erasure" not in answer.text
        assert stored_state_of_anna(stores, scene) == before
        assert answer.headers["cache-control"] == "no-store"


class TestCaching:
    @pytest.mark.parametrize(
        "request_of",
        [
            lambda client, admin, member: ask(client, "anna", admin),
            lambda client, admin, member: ask(client, "anna", member),
            lambda client, admin, member: ask(client, "anna", headers={"accept": "application/json"}),
            lambda client, admin, member: ask(client, "anna", headers={"accept": "text/html"}),
        ],
        ids=["200", "403", "401", "302"],
    )
    def test_every_answer_of_the_path_is_no_store(self, client, admin, person, request_of):
        assert request_of(client, admin, person("mallory")).headers["cache-control"] == "no-store"

    def test_other_pages_keep_their_cache_rules(self, client, admin):
        home = client.get(HOME_PATH, headers=handshake_headers(admin, origin=None))
        health = client.get(HEALTH_PATH)

        assert home.headers["cache-control"] == "no-cache"
        assert "no-store" not in health.headers.get("cache-control", "")


@pytest.fixture
def issuer_browser(sign_in_settings, stores):
    sign_in = sign_in_settings()
    issuer = FakeIssuer(sign_in)
    app = create_app(
        sign_in.settings,
        TEST_REALM,
        page_build=fixture_page_build(),
        shared_stores=in_thread_stores(),
        issuer_transports=issuer.transports,
        identity=stores,
    )

    def sign_in_with(groups):
        browser = TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False)
        start = browser.get(AUTH_START_PATH)
        query = issuer.authorize(
            start.headers["location"], subject=secrets.token_hex(8), groups=groups, username="olga"
        )
        return browser, browser.get(f"{AUTH_CALLBACK_PATH}?{query}")

    return sign_in_with


class TestAdminGroup:
    @pytest.mark.parametrize("group", [str(TEST_REALM.admin_group), f"{TEST_REALM.admin_group}/team"])
    def test_an_admin_group_member_exports_after_signing_in(self, issuer_browser, group):
        browser, _ = issuer_browser([group])

        assert browser.get(export_path("anna")).status_code == 200

    @pytest.mark.parametrize("group", [str(TEST_REALM.login_group), f"{TEST_REALM.login_group}/administrators"])
    def test_a_member_outside_the_admin_group_is_refused(self, issuer_browser, group):
        browser, _ = issuer_browser([group])

        assert browser.get(export_path("anna")).status_code == 403

    def test_a_group_that_only_shares_the_login_groups_text_is_not_let_in(self, issuer_browser):
        _, callback = issuer_browser([f"{TEST_REALM.login_group}x/admin"])

        assert callback.headers["location"] == NO_ACCESS_PATH
