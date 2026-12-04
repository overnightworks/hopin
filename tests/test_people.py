import io
import logging
import secrets
import time
import zipfile
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta

import pytest
from fakeredis import FakeServer
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect
from webauth.admission import AppRole
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind
from webauth.sessions import new_session_id

from hopin.agent.feature import GameFeature
from hopin.agent.tools import JOIN_CALL
from hopin.app import create_app
from hopin.config.constants import (
    ACCOUNT_PATH,
    SESSION_ENDED_CLOSE_CODE,
    WEBSOCKET_PATH,
    RoomClosedReason,
    SignalType,
)
from hopin.participation.voice import VoiceStore
from hopin.people import HopinHoldings
from tests.game.support.fake_agent_backend import FakeAgentBackend
from tests.support.dialed_call import join_arguments, serving_dialed_call
from tests.support.fake_issuer import FakeIssuer
from tests.support.in_thread_stores import in_thread_stores
from tests.support.page_build import fixture_page_build
from tests.support.people_export import ask, bearer, erase, people_token, read_archive, withheld_counts
from tests.support.sign_in_settings import TEST_PEOPLE_REALM, TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.signed_in import handshake_headers, new_id_token, seed_member
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration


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
def redis_server():
    return FakeServer()


@pytest.fixture
def issuer(sign_in_settings):
    return FakeIssuer(sign_in_settings())


@pytest.fixture
def app_with(sign_in_settings, issuer, stores, wall_clock, redis_server):
    """Builds the app over the test's issuer and stores, with the game as the call's one feature unless told else."""

    def build(realm=TEST_PEOPLE_REALM, call_features=None):
        features = (GameFeature(FakeAgentBackend(), VoiceStore()),) if call_features is None else call_features
        return create_app(
            sign_in_settings().settings,
            realm,
            page_build=fixture_page_build(),
            shared_stores=in_thread_stores(redis_server=redis_server),
            issuer_transports=issuer.transports,
            identity=stores,
            wall_clock=wall_clock,
            call_features=features,
        )

    return build


def served(app):
    return TestClient(app, base_url=TEST_PUBLIC_ORIGIN, follow_redirects=False, raise_server_exceptions=False)


@pytest.fixture
def app(app_with):
    return app_with()


@pytest.fixture
def client(app):
    with served(app) as shared_portal_client:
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
def token(issuer):
    """The access token of the people client from an admin: what platform's people command carries."""
    return people_token(issuer)


def an_older_session(stores, anna, refresh_token, id_token):
    """A session of anna's that began an hour before her current one and ends two hours before it."""
    return stores.sessions.create(
        "anna",
        session_id=new_session_id(),
        now=anna.session.created_at - timedelta(hours=1),
        expires_at=anna.session.expires_at - timedelta(hours=2),
        refresh_token=SecretStr(refresh_token),
        id_token=id_token,
        account_language="de",
    )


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


@pytest.fixture
def two_sessions(stores, person):
    """Anna with an account and two sessions, one with a refresh token, and no seat."""
    anna = person("anna")
    an_older_session(stores, anna, secrets.token_urlsafe(), new_id_token())
    return anna


def api_call_status(client, member):
    return client.get(
        ACCOUNT_PATH, headers={**handshake_headers(member, origin=None), "accept": "application/json"}
    ).status_code


def erasure_body(subject, *, dry_run=False, account=0, sessions=0, seats=0, calls=0):
    return {
        "people_erasure": 1,
        "app": "test",
        "subject": subject,
        "dry_run": dry_run,
        "kinds": [
            {"kind": "session", "count": sessions},
            {"kind": "account", "count": account},
            {"kind": "seat", "count": seats},
            {"kind": "quiz_part", "count": 0},
        ],
        "affects_others": [
            {"kind": "call", "count": calls, "action": "end"},
            {"kind": "quiz", "count": 0, "action": "end"},
        ],
    }


class TestWhoMayCall:
    def test_without_the_people_client_neither_route_exists_for_an_admin_browser_or_a_token(
        self, app_with, stores, issuer, person
    ):
        stores.accounts.create_for_subject("anna", "anna", AppRole.USER, kind=AccountKind.PERSON)
        admin = person("olga", role=AppRole.ADMIN)
        with served(app_with(realm=TEST_REALM)) as client:
            browser = {**handshake_headers(admin, origin=None), "accept": "application/json"}
            calls = [
                ask(client, "anna", headers=browser),
                erase(client, "anna", headers=browser),
                ask(client, "anna", people_token(issuer)),
                erase(client, "anna", people_token(issuer)),
            ]

        assert {call.status_code for call in calls} <= {401, 403, 404}
        assert stores.account_of("anna") is not None

    def test_the_token_of_the_people_client_from_an_admin_exports_and_erases(self, client, stores, token, person):
        person("anna")

        exported = ask(client, "anna", token)
        erased = erase(client, "anna", token)

        assert (exported.status_code, erased.status_code) == (200, 200)
        assert stores.account_of("anna") is None

    def test_an_admins_signed_in_cookie_alone_gets_401_and_changes_nothing(self, client, stores, person):
        person("anna")
        admin = person("olga", role=AppRole.ADMIN)
        browser = {**handshake_headers(admin, origin=None), "accept": "application/json"}

        answers = [ask(client, "anna", headers=browser), erase(client, "anna", headers=browser)]

        assert [answer.status_code for answer in answers] == [401, 401]
        assert stores.account_of("anna") is not None

    def test_the_routes_answer_without_any_call_feature_serving_a_resource(self, app_with, stores, issuer, person):
        person("anna")
        with served(app_with(call_features=())) as client:
            answer = erase(client, "anna", people_token(issuer))

        assert (answer.status_code, stores.account_of("anna")) == (200, None)

    @pytest.mark.parametrize(
        ("minted", "status"),
        [
            pytest.param({"authorized_party": "another-client"}, 401, id="a token of another client"),
            pytest.param({"groups": (str(TEST_REALM.login_group),)}, 403, id="a member who is not an admin"),
        ],
    )
    def test_the_configured_client_and_group_decide_and_a_refusal_is_no_store(
        self, client, stores, issuer, person, minted, status
    ):
        person("anna")
        refused_token = people_token(issuer, **minted)

        answers = [ask(client, "anna", refused_token), erase(client, "anna", refused_token)]

        assert [answer.status_code for answer in answers] == [status, status]
        assert [answer.headers["cache-control"] for answer in answers] == ["no-store", "no-store"]
        assert stores.account_of("anna") is not None


@pytest.fixture
def scene(client, stores, person):
    """Anna hosts a call with ben in it and has two sessions, one of them with a refresh token."""
    anna = person("anna")
    ben = person("ben")
    older = an_older_session(stores, anna, secrets.token_urlsafe(), new_id_token())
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
        anna_frames = [created, anna_socket.receive_json()]
        yield {
            "room_id": created["room_id"],
            "sessions": [(older.created_at, older.expires_at), (anna.session.created_at, anna.session.expires_at)],
            "anna_frames": len(anna_frames),
            "sensitive": [
                anna.session.id,
                older.id,
                anna.session.id_token.get_secret_value(),
                created["resume_token"],
                created["participant_id"],
                ben_seat["resume_token"],
                ben_seat["participant_id"],
            ],
        }


def rfc3339(instant):
    return instant.isoformat().replace("+00:00", "Z")


class TestExportOfAPerson:
    def test_answers_a_zip_of_export_json_listing_the_account_sessions_and_seats(self, client, token, scene):
        answer = ask(client, "anna", token)

        names, export = read_archive(answer.content)
        assert (answer.status_code, answer.headers["content-type"], names) == (200, "application/zip", ["export.json"])
        assert (export["people_export"], export["app"], export["subject"], export["files"]) == (1, "test", "anna", [])
        assert export["data"]["account"] == {"name": "anna", "role": AppRole.USER}
        assert export["data"]["seats"] == [{"call_id": scene["room_id"], "host": True}]
        assert [
            (entry["started_at"], entry["expires_at"], entry["account_language"])
            for entry in export["data"]["sessions"]
        ] == [
            (rfc3339(started), rfc3339(expires), language)
            for (started, expires), language in zip(scene["sessions"], ["de", None], strict=True)
        ]
        assert export["withheld"] == [
            {"kind": "resume_token", "count": 1, "reason": "secret"},
            {"kind": "call_replay_frame", "count": scene["anna_frames"], "reason": "others"},
            {"kind": "session_id", "count": 2, "reason": "secret"},
            {"kind": "refresh_token", "count": 1, "reason": "secret"},
            {"kind": "id_token", "count": 2, "reason": "secret"},
        ]

    def test_holds_no_secret_and_withholds_a_kind_only_above_zero(self, client, stores, token, scene):
        answer = ask(client, "anna", token)

        with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
            text = archive.read("export.json").decode()
        assert [value for value in scene["sensitive"] if value in text or value.encode() in answer.content] == []
        stores.accounts.create_for_subject("carl", "carl", AppRole.USER, kind=AccountKind.PERSON)
        _, bare = read_archive(ask(client, "carl", token).content)
        assert (bare["data"], bare["withheld"]) == ({"account": {"name": "carl", "role": AppRole.USER}}, [])

    def test_stamps_the_export_with_the_configured_clock_in_whole_seconds(self, client, token, config, wall_clock):
        export_time = int(config.wall_clock()) + 90
        wall_clock.seconds = export_time + 0.75

        _, export = read_archive(ask(client, "anna", token).content)

        assert export["exported_at"] == rfc3339(datetime.fromtimestamp(export_time, UTC))

    def test_lists_one_seat_for_each_socket_with_the_host_flag_of_its_room(self, client, token, person, open_sockets):
        anna, ben = person("anna"), person("ben")
        sockets = [
            open_sockets.enter_context(client.websocket_connect(WEBSOCKET_PATH, headers=handshake_headers(member)))
            for member in (anna, anna, ben)
        ]
        sockets[0].send_json({"type": SignalType.JOIN.value})
        sockets[0].receive_json()
        sockets[2].send_json({"type": SignalType.JOIN.value})
        guest_room = sockets[2].receive_json()["room_id"]
        sockets[1].send_json({"type": SignalType.JOIN.value, "room_id": guest_room})
        sockets[1].receive_json()

        _, export = read_archive(ask(client, "anna", token).content)

        assert len(export["data"]["seats"]) == 2
        assert {"call_id": guest_room, "host": False} in export["data"]["seats"]
        assert withheld_counts(export)["resume_token"] == 2

    def test_an_unknown_subject_exports_nothing_and_creates_no_account(self, client, stores, token):
        answer = ask(client, "ghost", token)

        _, export = read_archive(answer.content)
        assert (answer.status_code, export["data"], export["withheld"], export["files"]) == (200, {}, [], [])
        assert stores.account_of("ghost") is None

    def test_answers_the_head_of_the_export_with_405_and_no_body(self, client, token, scene):
        head = ask(client, "anna", token, method="HEAD")

        assert (head.status_code, head.content) == (405, b"")


class TestErasureOfAPerson:
    def test_a_real_run_answers_what_it_removed_and_the_cookie_is_refused_after(
        self, client, stores, token, two_sessions
    ):
        assert api_call_status(client, two_sessions) == 200

        answer = erase(client, "anna", token)

        assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-store")
        assert answer.json() == erasure_body("anna", account=1, sessions=2)
        assert (stores.account_of("anna"), stores.sessions.summaries_for_user("anna")) == (None, ())
        assert api_call_status(client, two_sessions) == 401

    def test_a_dry_run_counts_what_a_real_run_would_changes_nothing_and_a_second_answers_the_same(
        self, client, stores, token, person, call_of, two_sessions
    ):
        host_socket, _ = call_of(person("ben"), two_sessions)

        counts = [erase(client, "anna", token, dry_run=True) for _ in range(2)]

        assert [answer.json() for answer in counts] == [
            erasure_body("anna", dry_run=True, account=1, sessions=2, seats=1)
        ] * 2
        assert stores.account_of("anna") is not None
        assert api_call_status(client, two_sessions) == 200
        host_socket.send_json({"type": SignalType.MEDIA_STATE.value, "audio": True, "video": False, "seq": 1})

    def test_a_real_run_answers_the_counts_of_the_dry_run_and_leaves_an_empty_export_and_zeros(
        self, client, token, person, call_of, two_sessions
    ):
        call_of(two_sessions, person("ben"))
        counted = erase(client, "anna", token, dry_run=True).json()

        erased = erase(client, "anna", token)

        assert erased.json() == {**counted, "dry_run": False}
        assert read_archive(ask(client, "anna", token).content)[1]["data"] == {}
        assert erase(client, "anna", token, dry_run=True).json() == erasure_body("anna", dry_run=True)

    def test_an_unknown_subject_answers_zeros_and_creates_nothing(self, client, stores, token):
        answer = erase(client, "ghost", token)

        assert (answer.status_code, answer.json()) == (200, erasure_body("ghost"))
        assert stores.account_of("ghost") is None

    def test_leaves_another_persons_rows_alone(self, client, stores, token, two_sessions, person):
        person("ben")

        erase(client, "anna", token)

        assert (stores.account_of("ben") is not None, len(stores.sessions.summaries_for_user("ben"))) == (True, 1)

    def test_a_guest_seat_is_closed_as_a_session_end_and_the_call_hears_it_left(self, client, token, person, call_of):
        host_socket, guest_socket = call_of(person("ben"), person("anna"))

        answer = erase(client, "anna", token)

        assert answer.json() == erasure_body("anna", account=1, sessions=1, seats=1)
        assert host_socket.receive_json()["type"] == SignalType.PARTICIPANT_LEFT.value
        with pytest.raises(WebSocketDisconnect) as closed:
            guest_socket.receive_json()
        assert closed.value.code == SESSION_ENDED_CLOSE_CODE

    def test_a_hosted_call_ends_at_once_for_everyone_without_the_hosts_name(self, client, token, person, call_of):
        _, guest_socket = call_of(person("anna"), person("ben"))

        answer = erase(client, "anna", token)

        assert answer.json() == erasure_body("anna", account=1, sessions=1, seats=1, calls=1)
        closed = guest_socket.receive_json()
        assert (closed["type"], closed["reason"], closed["host_name"]) == (
            SignalType.ROOM_CLOSED.value,
            RoomClosedReason.ENDED.value,
            "",
        )

    def test_the_erasure_never_answers_409_and_stop_work_yields_nothing(self, client, token, two_sessions):
        with HopinHoldings(None, None).stop_work("anna") as busy:
            assert busy == ()

        assert erase(client, "anna", token).status_code == 200

    def test_the_own_mcp_token_of_an_erased_person_is_refused(self, sign_in_settings):
        sign_in = sign_in_settings()
        with serving_dialed_call(sign_in, FakeIssuer(sign_in), realm=TEST_PEOPLE_REALM) as dialed_call:
            account, _, seat = dialed_call.seated()
            token = dialed_call.token(account)
            assert dialed_call.call(token, JOIN_CALL, join_arguments(seat)).status == 200

            erased = erase(dialed_call.client, account.id, people_token(dialed_call.issuer))

            assert erased.status_code == 200
            assert dialed_call.call(token, JOIN_CALL, join_arguments(seat)).status == 403


class TestACallStoreThatIsLost:
    def test_an_export_and_a_dry_run_answer_503_with_a_retry_hint_and_change_nothing(
        self, client, stores, redis_server, token, two_sessions
    ):
        redis_server.connected = False

        answers = [ask(client, "anna", token), erase(client, "anna", token, dry_run=True)]

        assert [answer.status_code for answer in answers] == [503, 503]
        assert all("retry-after" in answer.headers for answer in answers)
        assert stores.account_of("anna") is not None

    def test_a_loss_after_the_account_went_answers_500_and_a_repeat_finishes_the_erasure(
        self, client, stores, redis_server, token, person, call_of, monkeypatch
    ):
        call_of(person("ben"), person("anna"))
        delete_account = stores.delete_account

        def delete_and_lose_the_store(subject):
            deleted = delete_account(subject)
            redis_server.connected = False
            return deleted

        monkeypatch.setattr(stores, "delete_account", delete_and_lose_the_store)

        lost = erase(client, "anna", token)
        monkeypatch.undo()
        redis_server.connected = True
        repeated = erase(client, "anna", token)

        assert lost.status_code == 500
        assert stores.account_of("anna") is None
        assert (repeated.status_code, repeated.json()) == (200, erasure_body("anna", seats=1))


class TestWhatTheCallsWrite:
    @pytest.mark.parametrize(
        ("event", "call"),
        [
            pytest.param("people_export.ended", lambda client, token: ask(client, "anna", token), id="an export"),
            pytest.param("people_erasure.ended", lambda client, token: erase(client, "anna", token), id="an erasure"),
            pytest.param(
                "people_erasure.ended",
                lambda client, token: erase(client, "anna", token, dry_run=True),
                id="a dry run",
            ),
        ],
    )
    def test_each_call_writes_webauths_one_line_and_no_line_carries_the_subject(
        self, client, token, two_sessions, caplog, event, call
    ):
        with caplog.at_level(logging.DEBUG):
            call(client, token)

        written = [record for record in caplog.records if not record.name.startswith("httpx")]
        text = " ".join(record.getMessage() + str(record.__dict__) for record in written)
        assert [record for record in written if event in record.getMessage()] != []
        assert "person.erased" not in text
        assert "anna" not in text
        assert bearer(token)["authorization"] not in text
