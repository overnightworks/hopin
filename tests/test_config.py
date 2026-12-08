import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from hopin.config.constants import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_PARTICIPANTS_PER_ROOM,
    MIN_PARTICIPANTS_PER_ROOM,
    ROOM_ID_LENGTH,
    STUN_SERVER_URL,
    SignalType,
    TurnProvider,
)
from hopin.config.settings import ServerSettings

pytestmark = pytest.mark.integration

REQUIRED_SETTINGS = [
    "oidc_issuer",
    "oidc_client_secret_file",
    "public_origin",
    "session_secret_file",
    "redis_url",
    "database_url",
    "database_password_file",
]


class TestConstants:
    def test_default_port_is_8080(self):
        assert DEFAULT_PORT == 8080

    def test_room_id_length_is_8(self):
        assert ROOM_ID_LENGTH == 8

    def test_max_participants_per_room_is_6(self):
        assert MAX_PARTICIPANTS_PER_ROOM == 6

    def test_stun_server_defaults_to_cloudflare(self):
        assert STUN_SERVER_URL == "stun:stun.cloudflare.com:3478"


class TestSignalType:
    def test_all_signal_types_are_strings(self):
        for signal_type in SignalType:
            assert isinstance(signal_type.value, str)

    def test_contains_required_types(self):
        required = {"offer", "answer", "ice_candidate", "join", "error"}
        actual = {s.value for s in SignalType}
        assert required.issubset(actual)

    def test_contains_participant_types(self):
        required = {"participant_joined", "participant_left", "existing_participants"}
        actual = {s.value for s in SignalType}
        assert required.issubset(actual)

    def test_contains_lock_types(self):
        required = {"lock_room", "unlock_room", "room_locked", "room_unlocked"}
        actual = {s.value for s in SignalType}
        assert required.issubset(actual)


class TestServerSettings:
    def test_defaults(self, sign_in_settings):
        settings = sign_in_settings().settings
        assert settings.host == DEFAULT_HOST
        assert settings.port == DEFAULT_PORT
        assert settings.stun_server == STUN_SERVER_URL
        assert settings.max_participants_per_room == MAX_PARTICIPANTS_PER_ROOM
        assert settings.trusted_proxies == ""
        assert settings.turn_provider is TurnProvider.OFF
        assert settings.turn_key_id_file is None
        assert settings.turn_api_token_file is None

    def test_override_via_environment(self, sign_in_settings):
        sign_in = sign_in_settings()
        env = {
            **sign_in.environment,
            "HOPIN_HOST": "127.0.0.1",
            "HOPIN_PORT": "9090",
            "HOPIN_MAX_PARTICIPANTS_PER_ROOM": "3",
            "HOPIN_STUN_SERVER": "stun:stun.example.test:3478",
            "HOPIN_TRUSTED_PROXIES": "10.0.0.0/8,127.0.0.1",
        }
        with patch.dict(os.environ, env):
            settings = ServerSettings()
            assert settings.host == "127.0.0.1"
            assert settings.port == 9090
            assert settings.max_participants_per_room == 3
            assert settings.stun_server == "stun:stun.example.test:3478"
            assert settings.trusted_proxies == "10.0.0.0/8,127.0.0.1"
            assert settings.oidc_issuer == sign_in.settings.oidc_issuer
            assert settings.public_origin == sign_in.settings.public_origin
            assert settings.oidc_client_secret_file == sign_in.settings.oidc_client_secret_file
            assert settings.session_secret_file == sign_in.settings.session_secret_file

    @pytest.mark.parametrize("limit", [MIN_PARTICIPANTS_PER_ROOM, MAX_PARTICIPANTS_PER_ROOM])
    def test_participant_limit_at_the_ends_of_the_range_is_accepted(self, sign_in_settings, limit):
        assert sign_in_settings(max_participants_per_room=limit).settings.max_participants_per_room == limit

    @pytest.mark.parametrize("limit", [MIN_PARTICIPANTS_PER_ROOM - 1, MAX_PARTICIPANTS_PER_ROOM + 1])
    def test_participant_limit_outside_the_range_is_refused(self, sign_in_settings, limit):
        with pytest.raises(ValidationError, match="max_participants_per_room"):
            sign_in_settings(max_participants_per_room=limit)

    @pytest.mark.parametrize("setting", REQUIRED_SETTINGS)
    def test_missing_required_setting_is_refused_by_name(self, sign_in_settings, setting):
        with pytest.raises(ValidationError, match=setting):
            sign_in_settings(**{setting: None})

    @pytest.mark.parametrize(
        "origin",
        [
            "https://hopin.test.invalid",
            "https://hopin.test.invalid:8443",
            "https://HopIn.test.invalid",
            "https://[::1]:8443",
        ],
    )
    def test_public_origin_of_a_host_and_an_optional_port_is_accepted(self, sign_in_settings, origin):
        assert sign_in_settings(public_origin=origin).settings.public_origin == origin

    @pytest.mark.parametrize(
        ("setting", "value"),
        [
            ("oidc_issuer", "https://issuer.test.invalid/realms/test/"),
            ("public_origin", "http://hopin.test.invalid"),
            ("public_origin", "https://hopin.test.invalid/"),
            ("public_origin", "https://hopin.test.invalid/apps/hopin"),
            ("public_origin", "https://hopin.test.invalid?query"),
            ("public_origin", "https://hopin.test.invalid#fragment"),
            ("public_origin", "https://user@hopin.test.invalid"),
            ("public_origin", "https://hopin.test.invalid:"),
            ("public_origin", "https://hopin.test.invalid:not-a-port"),
            ("public_origin", "https://hop_in.test.invalid"),
            ("public_origin", "https://höpin.test.invalid"),
            ("public_origin", "https://\u212a.test.invalid"),
            ("public_origin", "https://hopin.test.invalid\\x"),
            ("public_origin", "https://[fe80::1%25eth0]"),
            ("oidc_client_secret_file", "relative/client-secret"),
            ("session_secret_file", "relative/session-secret"),
            ("redis_url", "http://redis.test.invalid:6379"),
            ("database_password_file", "relative/database-password"),
            ("database_url", "mysql://hopin@postgres.test.invalid/hopin"),
            ("database_url", "postgresql://hopin@postgres.test.invalid:not-a-port/hopin"),
            ("database_url", "postgresql://hopin@postgres.test.invalid:/hopin"),
            ("database_url", "postgresql://postgres.test.invalid/hopin"),
            ("database_url", "postgresql://hopin@postgres.test.invalid"),
            ("database_url", "postgresql://hopin:sentinel-password@postgres.test.invalid/hopin"),
            ("database_url", "postgresql://hopin:@postgres.test.invalid/hopin"),
            ("database_url", "postgresql://hopin@postgres.test.invalid/hopin?host=other.test.invalid"),
            ("database_url", "postgresql://hopin@postgres.test.invalid/hopin#?host=other.test.invalid"),
        ],
    )
    def test_malformed_setting_is_refused_by_name_and_never_by_value(self, sign_in_settings, setting, value):
        with pytest.raises(ValidationError, match=setting) as refusal:
            sign_in_settings(**{setting: value})
        assert value not in str(refusal.value)

    def test_turn_on_with_both_key_files_is_accepted(self, sign_in_settings, tmp_path):
        settings = sign_in_settings(
            turn_provider="cloudflare", turn_key_id_file=tmp_path / "key-id", turn_api_token_file=tmp_path / "token"
        ).settings
        assert settings.turn_provider is TurnProvider.CLOUDFLARE

    @pytest.mark.parametrize(
        ("given", "named"),
        [
            ({"turn_key_id_file": "/key-id"}, ["HOPIN_TURN_API_TOKEN_FILE"]),
            ({"turn_api_token_file": "/token"}, ["HOPIN_TURN_KEY_ID_FILE"]),
            ({}, ["HOPIN_TURN_KEY_ID_FILE", "HOPIN_TURN_API_TOKEN_FILE"]),
        ],
    )
    def test_turn_on_without_a_key_file_is_refused_naming_each_missing_setting(self, sign_in_settings, given, named):
        with pytest.raises(ValidationError) as refusal:
            sign_in_settings(turn_provider="cloudflare", **given)
        message = str(refusal.value)
        assert all(setting in message for setting in named)
        assert all(path not in message for path in given.values())

    @pytest.mark.parametrize("value", ["bogus", "on", "true"])
    def test_a_turn_provider_that_is_not_listed_is_refused_naming_its_setting(self, sign_in_settings, value):
        with pytest.raises(ValidationError, match="turn_provider"):
            sign_in_settings(turn_provider=value)
