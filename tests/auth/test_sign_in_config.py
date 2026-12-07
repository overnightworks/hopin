import json
import secrets
import traceback
from typing import Any

import pytest
from webauth.config import installed_web_auth_config

from hopin.app import create_app
from hopin.auth.sign_in import SignInConfigurationError, build_sign_in_configs
from hopin.config.secret_files import StartRefusedError
from hopin.config.settings import RealmSettings, ServerSettings
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, discovery_document, issuer_calls, issuer_calls_at, issuer_calls_serving
from tests.support.page_build import fixture_page_build
from tests.support.sign_in_settings import TEST_REALM
from tests.support.stores import single_process_stores

pytestmark = pytest.mark.integration

SECRET_FILE_SETTINGS = ["oidc_client_secret_file", "session_secret_file"]
SESSION_LENGTH_SECONDS = 12 * 60 * 60


def corrupt_secret_file(settings, setting, state, sentinel):
    path = getattr(settings, setting)
    if state == "missing":
        path.unlink()
    elif state == "unreadable":
        path.unlink()
        path.mkdir()
    elif state == "empty":
        path.write_text("")
    elif state == "only a newline":
        path.write_text("\n")
    elif state == "not text":
        path.write_bytes(sentinel.encode() + b"\xff\xfe")


class TestSecretFiles:
    @pytest.mark.parametrize("setting", SECRET_FILE_SETTINGS)
    @pytest.mark.parametrize("state", ["missing", "unreadable", "empty", "only a newline", "not text"])
    def test_a_secret_file_that_cannot_be_used_stops_the_start_without_leaking_or_asking_the_issuer(
        self, sign_in_settings, capsys, setting, state
    ):
        sign_in = sign_in_settings()
        settings = sign_in.settings
        issuer = build_issuer(sign_in)
        sentinel = secrets.token_urlsafe(16)
        corrupt_secret_file(settings, setting, state, sentinel)

        rate_limits = in_thread_stores().rate_limits
        with pytest.raises(StartRefusedError, match=setting.upper()) as refusal:
            build_sign_in_configs(settings, TEST_REALM, (), rate_limits, issuer_calls(issuer))

        error = refusal.value
        assert error.__cause__ is None
        assert error.__suppress_context__ is True
        rendered = "".join(traceback.format_exception(error))
        assert sentinel not in rendered
        assert str(getattr(settings, setting)) not in rendered
        assert "Errno" not in rendered
        assert capsys.readouterr() == ("", "")
        assert issuer.provider_metadata_fetches == []

    def test_a_session_secret_of_31_characters_is_refused_naming_its_setting_without_asking_the_issuer(
        self, sign_in_settings
    ):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        sign_in.settings.session_secret_file.write_text(secrets.token_urlsafe(24)[:31])
        rate_limits = in_thread_stores().rate_limits
        with pytest.raises(SignInConfigurationError, match="HOPIN_SESSION_SECRET_FILE"):
            build_sign_in_configs(sign_in.settings, TEST_REALM, (), rate_limits, issuer_calls(issuer))
        assert issuer.provider_metadata_fetches == []

    def test_a_session_secret_of_32_characters_is_accepted(self, sign_in_settings):
        settings = sign_in_settings().settings
        settings.session_secret_file.write_text(secrets.token_urlsafe(24)[:32])
        build_sign_in_configs(settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(settings))

    def test_the_client_asks_for_the_sign_in_scopes_alone_without_a_feature(self, sign_in_settings):
        settings = sign_in_settings().settings
        configs = build_sign_in_configs(
            settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(settings)
        )
        assert configs.oidc_client.scopes == ("openid", "profile", "groups")

    def test_the_client_also_asks_for_the_scopes_a_feature_names(self, sign_in_settings):
        settings = sign_in_settings().settings
        configs = build_sign_in_configs(
            settings, TEST_REALM, ("feature-audience",), in_thread_stores().rate_limits, issuer_calls_at(settings)
        )
        assert configs.oidc_client.scopes == ("openid", "profile", "groups", "feature-audience")

    def test_a_server_variable_named_realm_changes_none_of_the_realm_names(self, sign_in_settings, monkeypatch):
        for name, value in sign_in_settings().environment.items():
            monkeypatch.setenv(name, value)
        elsewhere = {name: f"/elsewhere/{name}" for name in RealmSettings.model_fields}
        monkeypatch.setenv("HOPIN_REALM", json.dumps(elsewhere))

        configs = build_sign_in_configs(
            ServerSettings(), RealmSettings(), (), in_thread_stores().rate_limits, issuer_calls_at(ServerSettings())
        )

        assert configs.oidc_client.client_id == TEST_REALM.client_id
        assert (configs.groups.login_group, configs.groups.admin_group) == (
            TEST_REALM.login_group,
            TEST_REALM.admin_group,
        )

    def test_each_secret_loses_one_trailing_newline(self, sign_in_settings):
        sign_in = sign_in_settings()
        configs = build_sign_in_configs(
            sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(sign_in.settings)
        )
        assert configs.oidc_client.client_secret.get_secret_value() == sign_in.client_secret
        assert configs.web_auth.session_secret.get_secret_value() == sign_in.session_secret

    @pytest.mark.parametrize(
        ("ending", "expected_ending"),
        [
            ("\rinside\n", "\rinside"),
            (" \n", " "),
            ("\n\n", "\n"),
            (" ", " "),
            ("\r\n", "\r"),
        ],
    )
    def test_a_secret_file_keeps_everything_but_its_final_newline(self, sign_in_settings, ending, expected_ending):
        settings = sign_in_settings().settings
        secret = secrets.token_urlsafe(36)
        settings.oidc_client_secret_file.write_bytes((secret + ending).encode())
        settings.session_secret_file.write_bytes((secret + ending).encode())

        configs = build_sign_in_configs(
            settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(settings)
        )

        expected = secret + expected_ending
        assert configs.oidc_client.client_secret.get_secret_value() == expected
        assert configs.web_auth.session_secret.get_secret_value() == expected

    def test_no_representation_shows_a_secret_or_a_secret_file_path(self, sign_in_settings):
        sign_in = sign_in_settings()
        representations = repr(sign_in) + repr(sign_in.settings)
        for hidden in (
            sign_in.client_secret,
            sign_in.session_secret,
            str(sign_in.settings.oidc_client_secret_file),
            str(sign_in.settings.session_secret_file),
        ):
            assert hidden not in representations


class TestRefusedUrls:
    def test_an_http_issuer_stops_the_start_naming_the_issuer_setting_and_not_the_value_without_asking_the_issuer(
        self, sign_in_settings
    ):
        value = "http://issuer.test.invalid/realms/test"
        sign_in = sign_in_settings(oidc_issuer=value)
        issuer = build_issuer(sign_in)
        rate_limits = in_thread_stores().rate_limits
        with pytest.raises(SignInConfigurationError, match="HOPIN_OIDC_ISSUER is refused") as refusal:
            build_sign_in_configs(sign_in.settings, TEST_REALM, (), rate_limits, issuer_calls(issuer))
        assert "HOPIN_PUBLIC_ORIGIN" not in str(refusal.value)
        assert value not in str(refusal.value)
        assert issuer.provider_metadata_fetches == []


def document_with_other_paths(document: dict[str, Any]) -> dict[str, Any]:
    """The document with every endpoint at a path no hand-built client config would use."""
    return {
        name: f"{document['issuer']}/discovered/{name}" if name.endswith(("endpoint", "uri")) else value
        for name, value in document.items()
    }


class TestBuiltConfigs:
    def test_the_client_registers_the_callback_and_the_post_logout_page_under_the_public_origin(self, sign_in_settings):
        sign_in = sign_in_settings()
        client = build_sign_in_configs(
            sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits, issuer_calls_at(sign_in.settings)
        ).oidc_client
        origin = sign_in.settings.public_origin
        assert client.redirect_uri == f"{origin}/auth/callback"
        assert client.post_logout_redirect_uri == f"{origin}/login"
        assert client.client_id == TEST_REALM.client_id

    def test_the_client_endpoints_are_the_ones_the_issuers_discovery_document_names(self, sign_in_settings):
        sign_in = sign_in_settings()
        issuer = build_issuer(sign_in)
        calls = issuer_calls_serving(issuer, document_with_other_paths)

        client = build_sign_in_configs(
            sign_in.settings, TEST_REALM, (), in_thread_stores().rate_limits, calls
        ).oidc_client
        document = document_with_other_paths(discovery_document(issuer))
        assert client.issuer == sign_in.settings.oidc_issuer
        assert (client.authorization_endpoint, client.token_endpoint, client.jwks_url, client.end_session_endpoint) == (
            document["authorization_endpoint"],
            document["token_endpoint"],
            document["jwks_uri"],
            document["end_session_endpoint"],
        )

    def test_a_session_lasts_twelve_hours_in_a_secure_lax_cookie(self, sign_in_settings):
        settings = sign_in_settings().settings
        web_auth = installed_web_auth_config(
            create_app(
                settings,
                TEST_REALM,
                page_build=fixture_page_build(),
                shared_stores=in_thread_stores(),
                identity=single_process_stores(),
                issuer_calls=issuer_calls_at(settings),
            )
        )
        assert web_auth.session_lifetime.idle_seconds == SESSION_LENGTH_SECONDS
        assert web_auth.session_lifetime.absolute_max_age_seconds == SESSION_LENGTH_SECONDS
        assert web_auth.cookie_samesite == "lax"
        assert web_auth.cookie_secure is True

    def test_only_the_public_origins_host_is_admitted(self, sign_in_settings):
        settings = sign_in_settings(public_origin="https://HopIn.Test.invalid:8443").settings
        web_auth = installed_web_auth_config(
            create_app(
                settings,
                TEST_REALM,
                page_build=fixture_page_build(),
                shared_stores=in_thread_stores(),
                identity=single_process_stores(),
                issuer_calls=issuer_calls_at(settings),
            )
        )
        assert web_auth.allowed_hosts_exact == frozenset({"hopin.test.invalid:8443"})
