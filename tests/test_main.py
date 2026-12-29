import importlib
import pkgutil
import shutil
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pydantic_settings import BaseSettings
from starlette.websockets import WebSocketDisconnect
from uvicorn.config import STARTUP_FAILURE
from webauth.testing import FakeIssuer

import hopin
from hopin.config.constants import POLICY_VIOLATION_CLOSE_CODE, UVICORN_WEBSOCKET_IMPLEMENTATION
from hopin.config.settings import RealmSettings, ServerSettings
from hopin.main import SETTINGS_CLASSES, UvicornOptions, build_application, main, serve
from hopin.participation.vocabulary import HEARING_PATH
from hopin.words import SOURCE_LANGUAGE
from tests.support.dialed_call import METADATA_PATH
from tests.support.held_port import held_port
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls, issuer_calls_at, issuer_calls_serving
from tests.support.loopback_origin import LOCALHOST
from tests.support.page_build import FIXTURE_DIRECTORY, fixture_page_build
from tests.support.sign_in_settings import TEST_DATABASE_URL, TEST_ISSUER, TEST_PUBLIC_ORIGIN, TEST_REALM
from tests.support.stores import single_process_stores

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.web_auth import IssuerCalls


CLOSED_PORT_ISSUER_URL = "https://127.0.0.1:1/realms/test"
INSECURE_ISSUER_URL = "http://issuer.test.invalid/realms/test"


def all_subclasses(base: type) -> set[type]:
    direct = set(base.__subclasses__())
    return direct | {nested for subclass in direct for nested in all_subclasses(subclass)}


pytestmark = [pytest.mark.usefixtures("game_environment", "logging_restored"), pytest.mark.integration]


def missing_build(directory: Path) -> Path:
    return directory


def copied_fixture_build(directory: Path) -> Path:
    shutil.copytree(FIXTURE_DIRECTORY, directory)
    return directory


def shell_that_is_not_utf8(directory: Path) -> Path:
    (copied_fixture_build(directory) / "index.html").write_bytes(b"\xff")
    return directory


def sign_in_page_with_a_script(directory: Path) -> Path:
    page = copied_fixture_build(directory) / SOURCE_LANGUAGE / "login.html"
    page.write_text(page.read_text().replace("<h1>", "<script>window.x = 1;</script><h1>"))
    return directory


def calls_of_an_issuer_that_is_down(issuer: FakeIssuer) -> IssuerCalls:
    issuer.provider_metadata_down = True
    return issuer_calls(issuer)


def calls_of_an_issuer_of_another_realm(_issuer: FakeIssuer) -> IssuerCalls:
    return issuer_calls(FakeIssuer(issuer=f"{TEST_ISSUER}-elsewhere", client_id=TEST_REALM.client_id))


def calls_of_an_issuer_without_s256(issuer: FakeIssuer) -> IssuerCalls:
    return issuer_calls_serving(issuer, lambda document: {**document, "code_challenge_methods_supported": ["plain"]})


@pytest.fixture
def serve_over_test_stores(sign_in_settings, monkeypatch):
    """Serves the fixture build over in-thread stores and returns the options uvicorn would run with."""
    for name, value in sign_in_settings().environment.items():
        monkeypatch.setenv(name, value)

    def serve_and_record() -> UvicornOptions:
        started: list[UvicornOptions] = []
        settings = ServerSettings()
        serve(
            settings,
            RealmSettings(),
            fixture_page_build(),
            in_thread_stores(),
            single_process_stores(),
            issuer_calls_at(settings),
            run=lambda _application, options: started.append(options),
        )
        (options,) = started
        return options

    return serve_and_record


class TestMain:
    def test_starts_server_with_configured_host_and_port(self, monkeypatch, serve_over_test_stores):
        monkeypatch.setenv("HOPIN_HOST", "127.0.0.1")
        monkeypatch.setenv("HOPIN_PORT", "9090")
        options = serve_over_test_stores()
        assert options["host"] == "127.0.0.1"
        assert options["port"] == 9090

    def test_serves_websockets_with_the_sans_io_implementation(self, serve_over_test_stores):
        assert serve_over_test_stores()["ws"] == UVICORN_WEBSOCKET_IMPLEMENTATION

    def test_writes_no_access_line(self, serve_over_test_stores):
        assert serve_over_test_stores()["access_log"] is False

    def test_hands_the_application_and_its_options_to_uvicorn_which_refuses_a_taken_port(self, start_on_taken_port):
        assert start_on_taken_port().code == STARTUP_FAILURE

    def test_leaves_the_client_address_to_the_trusted_proxy_setting(self, serve_over_test_stores):
        assert serve_over_test_stores()["proxy_headers"] is False

    def test_serves_participation_at_the_mcp_endpoint_for_agents_to_dial_in(self, sign_in_settings, monkeypatch):
        for name, value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, value)
        settings = ServerSettings()
        served = TestClient(
            build_application(
                settings,
                RealmSettings(),
                fixture_page_build(),
                in_thread_stores(),
                single_process_stores(),
                issuer_calls_at(settings),
            ),
            base_url=TEST_PUBLIC_ORIGIN,
        )

        assert served.get(METADATA_PATH).status_code == 200
        assert served.post("/mcp").status_code == 401

    @pytest.mark.parametrize(
        ("hearing", "route_exists"), [("true", True), ("false", False)], ids=["hearing_on", "hearing_off"]
    )
    def test_serves_the_hearing_route_only_while_hearing_is_on(
        self, sign_in_settings, monkeypatch, hearing, route_exists
    ):
        for name, value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("HOPIN_SPEECH__ORIGIN", "http://speech.test:8090")
        monkeypatch.setenv("REALM_SPEECH_SCOPE", "scenario-audience")
        monkeypatch.setenv("HOPIN_SPEECH__HEARING", hearing)
        settings = ServerSettings()
        served = TestClient(
            build_application(
                settings,
                RealmSettings(),
                fixture_page_build(),
                in_thread_stores(),
                single_process_stores(),
                issuer_calls_at(settings),
            ),
            base_url=TEST_PUBLIC_ORIGIN,
        )

        with pytest.raises(WebSocketDisconnect) as refused, served.websocket_connect(f"{HEARING_PATH}/a-seat"):
            pass

        assert (refused.value.code == POLICY_VIOLATION_CLOSE_CODE) is route_exists

    @pytest.mark.parametrize("setting", ["HOPIN_SPEECH__HEARING", "HOPIN_SPEECH__SPEAKING"])
    def test_refuses_to_start_when_hearing_or_speaking_is_on_without_a_speech_service(
        self, sign_in_settings, monkeypatch, setting
    ):
        for name, value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv(setting, "true")
        page_build = fixture_page_build()
        shared_stores = in_thread_stores()
        settings = ServerSettings()

        with pytest.raises(ValidationError):
            build_application(
                settings, TEST_REALM, page_build, shared_stores, single_process_stores(), issuer_calls_at(settings)
            )

    @pytest.mark.parametrize(
        ("setting", "value", "expected_line"),
        [
            pytest.param("HOPIN_TRUSTED_PROXIES", "sentinel-proxy", "HOPIN_TRUSTED_PROXIES is refused", id="proxies"),
            pytest.param("HOPIN_FIGURE_SOURCES", "sentinel{", "HOPIN_FIGURE_SOURCES is malformed", id="not_json"),
            pytest.param("HOPIN_OIDC_CLIENT_SECRET_FILE", "/sentinel/none", "HOPIN_OIDC_CLIENT_SECRET_FILE", id="file"),
        ],
    )
    def test_ends_a_refusal_the_server_knows_in_one_line_without_a_traceback(
        self, sign_in_settings, monkeypatch, capsys, setting, value, expected_line
    ):
        for name, environment_value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, environment_value)
        monkeypatch.setenv(setting, value)

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], build_directory=FIXTURE_DIRECTORY, issuer_calls=issuer_calls_at(ServerSettings()))

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert expected_line in line
        assert "sentinel" not in line

    @pytest.mark.parametrize(
        ("break_the_build", "refused_file", "cause_fragment"),
        [
            pytest.param(missing_build, "index.html", "cannot be read", id="missing_build"),
            pytest.param(shell_that_is_not_utf8, "index.html", "UTF-8", id="shell_that_is_not_utf8"),
            pytest.param(
                sign_in_page_with_a_script, f"{SOURCE_LANGUAGE}/login.html", "script", id="sign_in_page_with_a_script"
            ),
        ],
    )
    def test_ends_a_build_the_page_shell_refuses_in_one_line_naming_the_file_the_cause_and_the_build_command(
        self, sign_in_settings, monkeypatch, tmp_path, capsys, break_the_build, refused_file, cause_fragment
    ):
        sign_in = sign_in_settings()
        for name, value in sign_in.environment.items():
            monkeypatch.setenv(name, value)
        broken_build = break_the_build(tmp_path / "build")
        issuer = build_issuer(sign_in)

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], build_directory=broken_build, issuer_calls=issuer_calls(issuer))

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert refused_file in line
        assert cause_fragment in line
        assert "make frontend" in line
        assert issuer.provider_metadata_fetches == []

    def test_ends_a_start_on_a_database_that_does_not_answer_in_one_line_naming_the_setting(
        self, sign_in_settings, monkeypatch, capsys
    ):
        with held_port() as port:
            url = f"postgresql://hopin@{LOCALHOST}:{port}/hopin"
            for name, value in sign_in_settings(database_url=url).environment.items():
                monkeypatch.setenv(name, value)

            with pytest.raises(SystemExit) as refusal:
                main(["serve"], build_directory=FIXTURE_DIRECTORY, issuer_calls=issuer_calls_at(ServerSettings()))

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert "HOPIN_DATABASE_URL" in line
        assert url not in line

    @pytest.mark.parametrize(
        "calls_of",
        [
            pytest.param(calls_of_an_issuer_that_is_down, id="unreachable"),
            pytest.param(calls_of_an_issuer_of_another_realm, id="document_names_another_issuer"),
            pytest.param(calls_of_an_issuer_without_s256, id="method_list_without_s256"),
        ],
    )
    def test_ends_a_start_whose_issuer_discovery_fails_in_one_line_naming_the_setting(
        self, sign_in_settings, monkeypatch, capsys, calls_of
    ):
        sign_in = sign_in_settings()
        for name, value in sign_in.environment.items():
            monkeypatch.setenv(name, value)

        issuer_calls_to_refuse = calls_of(build_issuer(sign_in))

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], build_directory=FIXTURE_DIRECTORY, issuer_calls=issuer_calls_to_refuse)

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert "HOPIN_OIDC_ISSUER" in line
        assert TEST_ISSUER not in line

    def test_ends_a_start_whose_issuer_refuses_the_connection_in_one_line_over_webauths_own_fetch(
        self, sign_in_settings, monkeypatch, capsys
    ):
        sign_in = sign_in_settings(oidc_issuer=CLOSED_PORT_ISSUER_URL)
        for name, value in sign_in.environment.items():
            monkeypatch.setenv(name, value)

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], build_directory=FIXTURE_DIRECTORY)

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert "HOPIN_OIDC_ISSUER" in line

    @pytest.mark.parametrize(
        ("overrides_in", "setting", "absent_strings"),
        [
            pytest.param(
                lambda _directory: {"oidc_issuer": INSECURE_ISSUER_URL},
                "HOPIN_OIDC_ISSUER",
                ("HOPIN_PUBLIC_ORIGIN", INSECURE_ISSUER_URL),
                id="http_issuer",
            ),
            pytest.param(
                lambda directory: {
                    "turn_provider": "cloudflare",
                    "turn_key_id_file": directory / "missing-key-id",
                    "turn_api_token_file": directory / "missing-api-token",
                },
                "HOPIN_TURN_KEY_ID_FILE",
                (),
                id="unreadable_turn_key_file",
            ),
        ],
    )
    def test_ends_a_start_refused_locally_in_one_line_naming_the_setting_before_asking_the_issuer_anything(
        self, sign_in_settings, monkeypatch, tmp_path, capsys, overrides_in, setting, absent_strings
    ):
        sign_in = sign_in_settings(**overrides_in(tmp_path))
        for name, value in sign_in.environment.items():
            monkeypatch.setenv(name, value)
        issuer = build_issuer(sign_in)

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], build_directory=FIXTURE_DIRECTORY, issuer_calls=issuer_calls(issuer))

        assert refusal.value.code == 1
        (line,) = capsys.readouterr().err.splitlines()
        assert setting in line
        assert all(absent not in line for absent in absent_strings)
        assert issuer.provider_metadata_fetches == []

    def test_keeps_the_traceback_of_an_error_it_does_not_know(self, sign_in_settings, monkeypatch):
        for name, value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, value)

        def fail(*_arguments, **_keywords):
            raise RuntimeError

        monkeypatch.setattr("hopin.main.serve_on_migrated_database", fail)

        with pytest.raises(RuntimeError):
            main(["serve"], build_directory=FIXTURE_DIRECTORY)

    def test_reads_every_settings_class_the_server_composes(self):
        for module in pkgutil.walk_packages(hopin.__path__, "hopin."):
            importlib.import_module(module.name)

        # A class another one extends is read as part of the class that extends it.
        assert set(SETTINGS_CLASSES) == {
            settings_class
            for settings_class in all_subclasses(BaseSettings)
            if settings_class.__module__.startswith("hopin.") and not settings_class.__subclasses__()
        }

    @pytest.mark.parametrize(
        ("sources", "starts"),
        [
            pytest.param('["https://figures.example.test/personas/"]', True, id="an allowed prefix starts"),
            pytest.param('["https://figures.example.test/personas"]', False, id="a malformed prefix refuses"),
        ],
    )
    def test_starts_only_with_well_formed_figure_sources(self, sources, starts, monkeypatch, serve_over_test_stores):
        monkeypatch.setenv("HOPIN_FIGURE_SOURCES", sources)

        if starts:
            serve_over_test_stores()
        else:
            with pytest.raises(ValidationError, match="figure_sources"):
                serve_over_test_stores()

    @pytest.mark.parametrize(
        ("setting", "value", "expected_line"),
        [
            pytest.param("HOPIN_REDIS_URL", None, "HOPIN_REDIS_URL is missing", id="missing_redis"),
            pytest.param("HOPIN_DATABASE_URL", None, "HOPIN_DATABASE_URL is missing", id="missing_database_url"),
            pytest.param(
                "HOPIN_DATABASE_URL",
                "postgresql://hopin:sentinel-password@postgres.test.invalid/hopin",
                "HOPIN_DATABASE_URL is malformed",
                id="database_url_with_a_password",
                marks=pytest.mark.shared_stores,
            ),
            pytest.param(
                "HOPIN_DATABASE_URL",
                "postgresql://hopin@postgres.test.invalid/hopin?sslpassword=sentinel-password",
                "HOPIN_DATABASE_URL is malformed",
                id="database_url_with_a_query",
                marks=pytest.mark.shared_stores,
            ),
            pytest.param("HOPIN_OIDC_ISSUER", None, "HOPIN_OIDC_ISSUER is missing", id="missing_issuer"),
            pytest.param(
                "HOPIN_PUBLIC_ORIGIN",
                "https://sentinel-origin.test/path",
                "HOPIN_PUBLIC_ORIGIN is malformed",
                id="malformed_origin",
            ),
            pytest.param(
                "HOPIN_FIGURE_SOURCES",
                '["https://sentinel-figures.test/personas"]',
                "HOPIN_FIGURE_SOURCES is malformed",
                id="malformed_figure_sources",
            ),
            pytest.param(
                "HOPIN_SPEECH__ORIGIN",
                "sentinel-speech",
                "HOPIN_SPEECH__ORIGIN must be",
                id="malformed_speech_origin",
            ),
            pytest.param(
                "REALM_SPEECH_SCOPE",
                "sentinel scope",
                "REALM_SPEECH_SCOPE is malformed",
                id="malformed_speech_scope",
            ),
            pytest.param(
                "HOPIN_TURN_PROVIDER",
                "cloudflare",
                "HOPIN_TURN_KEY_ID_FILE and HOPIN_TURN_API_TOKEN_FILE must be set when HOPIN_TURN_PROVIDER is",
                id="turn_without_key_files",
            ),
        ],
    )
    def test_refuses_a_missing_or_malformed_setting_in_one_line_naming_it_and_never_its_value(
        self, serve_refusal, setting, value, expected_line
    ):
        serve_refusal(setting, value, expected_line)

    @pytest.mark.parametrize(
        "key", [f"REALM_{name.upper()}" for name, field in RealmSettings.model_fields.items() if field.is_required()]
    )
    @pytest.mark.parametrize("value", [None, ""], ids=["missing", "empty"])
    def test_refuses_a_missing_or_empty_realm_key_in_one_line_naming_it(self, serve_refusal, key, value):
        serve_refusal(key, value, f"{key} is missing")

    @pytest.mark.parametrize(
        "key", [f"REALM_{name.upper()}" for name in ("login_group", "admin_group", "mcp_group", "agent_group")]
    )
    @pytest.mark.parametrize("value", ["sentinel-group", "/sentinel/", " /sentinel", "/sentinel /group"])
    def test_refuses_a_realm_group_that_is_no_group_path_in_one_line_naming_its_key(self, serve_refusal, key, value):
        serve_refusal(key, value, f"{key} is malformed")

    def test_refuses_an_admin_group_outside_the_login_group_in_one_line_naming_both_keys(self, serve_refusal):
        serve_refusal("REALM_ADMIN_GROUP", "/sentinel-elsewhere", "REALM_ADMIN_GROUP must lie below REALM_LOGIN_GROUP")

    def test_names_the_faulty_settings_of_every_class_in_one_refusal(self, sign_in_settings, monkeypatch, capsys):
        sign_in = sign_in_settings()
        for name, value in sign_in.environment.items():
            monkeypatch.setenv(name, value)
        monkeypatch.delenv("REALM_CLIENT_ID")
        monkeypatch.delenv("HOPIN_PUBLIC_ORIGIN")

        with pytest.raises(SystemExit) as refusal:
            main(["serve"], issuer_calls=issuer_calls_at(sign_in.settings))

        assert refusal.value.code == 1
        assert capsys.readouterr().err.splitlines() == ["REALM_CLIENT_ID is missing", "HOPIN_PUBLIC_ORIGIN is missing"]

    @pytest.mark.parametrize("arguments", [[], ["frobnicate"]])
    def test_refuses_without_a_command(self, arguments, capsys):
        with pytest.raises(SystemExit) as refusal:
            main(arguments)
        assert refusal.value.code != 0
        error = capsys.readouterr().err
        assert "serve" in error
        assert "migrate" in error

    @pytest.mark.shared_stores
    @pytest.mark.parametrize(
        ("setting", "value", "expected_line"),
        [
            pytest.param("HOPIN_DATABASE_URL", None, "HOPIN_DATABASE_URL is missing", id="missing_url"),
            pytest.param(
                "HOPIN_DATABASE_URL",
                "postgresql://hopin:sentinel-password@postgres.test.invalid/hopin",
                "HOPIN_DATABASE_URL is malformed",
                id="url_with_a_password",
            ),
            pytest.param(
                "HOPIN_DATABASE_URL",
                "postgresql://hopin@postgres.test.invalid/hopin?sslpassword=sentinel-password",
                "HOPIN_DATABASE_URL is malformed",
                id="url_with_a_query",
            ),
            pytest.param(
                "HOPIN_DATABASE_PASSWORD_FILE",
                None,
                "HOPIN_DATABASE_PASSWORD_FILE is missing",
                id="missing_password_file_setting",
            ),
            pytest.param(
                "HOPIN_DATABASE_PASSWORD_FILE",
                "/sentinel/absent/password",
                "HOPIN_DATABASE_PASSWORD_FILE names a file that cannot be read",
                id="absent_password_file",
            ),
        ],
    )
    def test_migrate_refuses_a_database_setting_in_one_line_naming_it_and_never_its_value(
        self, serve_refusal, setting, value, expected_line
    ):
        serve_refusal(setting, value, expected_line, command="migrate")

    @pytest.mark.shared_stores
    def test_migrate_refuses_an_empty_password_file(self, serve_refusal, tmp_path):
        empty = tmp_path / "empty-password"
        empty.write_bytes(b"")

        serve_refusal(
            "HOPIN_DATABASE_PASSWORD_FILE", str(empty), "HOPIN_DATABASE_PASSWORD_FILE names an empty file", "migrate"
        )

    def test_migrate_needs_no_setting_but_the_database_ones(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setenv("HOPIN_DATABASE_URL", TEST_DATABASE_URL)
        monkeypatch.setenv("HOPIN_DATABASE_PASSWORD_FILE", str(tmp_path / "absent"))

        with pytest.raises(SystemExit):
            main(["migrate"])

        (line,) = capsys.readouterr().err.splitlines()
        assert "HOPIN_DATABASE_PASSWORD_FILE" in line
