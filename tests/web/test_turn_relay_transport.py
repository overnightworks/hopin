import json
import secrets
import socket
import time
import traceback
from typing import TYPE_CHECKING

import pytest
import urllib3
from pydantic import SecretStr

from hopin.web.ice_servers import TurnRelayFailure, TurnRelayUnavailableError
from hopin.web.turn_relay import CloudflareTurnRelay, TurnAnswer, post_over_https
from tests.support.loopback_origin import (
    ARRIVAL_CAP_SECONDS,
    LOCALHOST,
    Origin,
    http_response,
    malformed_header_line,
    negative_chunk_answer,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

pytestmark = pytest.mark.integration

KEY_PATH = "/v1/turn/keys/{key_id}/credentials/generate-ice-servers"
SHORT_TIMEOUT = urllib3.Timeout(connect=2, read=ARRIVAL_CAP_SECONDS)
PROVIDER_BODY = json.dumps(
    {
        "iceServers": [
            {"urls": ["stun:stun.example.test:3478"]},
            {"urls": ["turn:turn.example.test:3478"], "username": "user", "credential": "secret"},
        ]
    }
).encode()


@pytest.fixture
def origin() -> Iterator[Origin]:
    loopback = Origin()
    yield loopback
    loopback.close()


def unique_key_path() -> tuple[str, str]:
    key_id = secrets.token_hex(16)
    return key_id, KEY_PATH.format(key_id=key_id)


def post(url: str, token: str, timeout: urllib3.Timeout = SHORT_TIMEOUT) -> TurnAnswer:
    return post_over_https(url, headers={"Authorization": f"Bearer {token}"}, body=b'{"ttl": 43200}', timeout=timeout)


def relay_toward(url: str, key_id: str, token: str) -> CloudflareTurnRelay:
    def post_to_the_origin(_url, *, headers, body, timeout):
        return post_over_https(url, headers=headers, body=body, timeout=timeout)

    return CloudflareTurnRelay(key_id=key_id, api_token=SecretStr(token), post=post_to_the_origin)


def failure_of(call: Callable[[], object]) -> TurnRelayUnavailableError:
    with pytest.raises(TurnRelayUnavailableError) as failure:
        call()
    return failure.value


def rendered_traceback(error: BaseException) -> str:
    return "".join(traceback.format_exception(error))


class TestTransport:
    def test_a_2xx_answer_comes_back_with_its_status_and_body_and_the_origin_saw_one_post(self, origin, server_log):
        key_id, path = unique_key_path()
        token = secrets.token_urlsafe(32)
        url = origin.serve(path, http_response("201 Created", PROVIDER_BODY))

        servers = relay_toward(url, key_id, token).relay_servers()

        [(method, seen_path, headers, body)] = origin.requests
        assert (method, seen_path, headers["Authorization"], body) == (
            "POST",
            path,
            f"Bearer {token}",
            b'{"ttl": 43200}',
        )
        assert [server.urls for server in servers] == [["turn:turn.example.test:3478"]]
        for secret in (key_id, token):
            server_log.assert_no_secret(secret)

    def test_the_status_and_body_come_back_unchanged(self, origin):
        url = origin.serve("/answer", http_response("201 Created", b"body"))
        assert post(url, "token") == TurnAnswer(201, b"body")

    @pytest.mark.parametrize(
        ("status_line", "reason"),
        [
            pytest.param("401 Unauthorized", TurnRelayFailure.REFUSED, id="401-is-a-refused-key"),
            pytest.param("403 Forbidden", TurnRelayFailure.REFUSED, id="403-is-a-refused-key"),
            pytest.param("404 Not Found", TurnRelayFailure.REFUSED, id="404-is-a-refused-key"),
            pytest.param("429 Too Many Requests", TurnRelayFailure.NOT_OK, id="429-is-not-ok"),
            pytest.param("500 Internal Server Error", TurnRelayFailure.NOT_OK, id="500-is-not-ok"),
            pytest.param("503 Service Unavailable", TurnRelayFailure.NOT_OK, id="503-is-not-ok"),
        ],
    )
    def test_a_status_outside_2xx_ends_with_its_reason_after_one_request(self, origin, status_line, reason):
        key_id, path = unique_key_path()
        url = origin.serve(path, http_response(status_line, b""))

        error = failure_of(relay_toward(url, key_id, "token").relay_servers)

        assert (error.reason, len(origin.requests)) == (reason, 1)

    def test_a_redirect_is_not_ok_and_not_followed(self, origin):
        key_id, path = unique_key_path()
        url = origin.serve(path, http_response("302 Found", b"", extra_header=b"Location: /second\r\n"))
        origin.serve("/second", http_response("200 OK", b""))

        error = failure_of(relay_toward(url, key_id, "token").relay_servers)

        assert (error.reason, origin.paths_requested()) == (TurnRelayFailure.NOT_OK, [path])

    def test_an_origin_that_never_answers_times_out_within_the_read_timeout(self, origin):
        url = origin.serve("/silent", http_response("200 OK", b""), held=True)
        started = time.monotonic()

        error = failure_of(lambda: post(url, "token", urllib3.Timeout(connect=2, read=0.3)))

        assert error.reason is TurnRelayFailure.TIMED_OUT
        assert time.monotonic() - started < ARRIVAL_CAP_SECONDS

    def test_nothing_listening_is_unreachable_after_one_attempt(self):
        with socket.socket() as unused:
            unused.bind((LOCALHOST, 0))
            port = unused.getsockname()[1]
        assert failure_of(lambda: post(f"http://{LOCALHOST}:{port}/x", "token")).reason is TurnRelayFailure.UNREACHABLE

    def test_an_origin_that_closes_mid_body_is_a_failure(self, origin):
        url = origin.serve("/cut", http_response("200 OK", b"short", declared_length=100))
        assert failure_of(lambda: post(url, "token")).reason in set(TurnRelayFailure)


class TestNothingSecretIsWritten:
    @pytest.mark.parametrize(
        ("answer", "reason"),
        [
            pytest.param(
                lambda text: http_response("401 Unauthorized", b"", extra_header=f"X-Why: {text}\r\n".encode()),
                TurnRelayFailure.REFUSED,
                id="refused",
            ),
            pytest.param(
                lambda text: http_response(
                    "500 Internal Server Error", b"", extra_header=f"X-Why: {text}\r\n".encode()
                ),
                TurnRelayFailure.NOT_OK,
                id="not-ok",
            ),
            pytest.param(
                lambda text: http_response("302 Found", b"", extra_header=f"Location: /{text}\r\n".encode()),
                TurnRelayFailure.NOT_OK,
                id="redirected",
            ),
            pytest.param(
                lambda text: http_response("200 OK", b"{}", extra_header=malformed_header_line(text)),
                TurnRelayFailure.MALFORMED,
                id="malformed-header-line",
            ),
            pytest.param(
                lambda text: http_response(
                    "200 OK", b"short", extra_header=malformed_header_line(text), declared_length=100
                ),
                TurnRelayFailure.UNREACHABLE,
                id="cut-short",
            ),
            pytest.param(
                lambda text: negative_chunk_answer(f"X-Why: {text}\r\n".encode()),
                TurnRelayFailure.UNREACHABLE,
                id="negative-chunk-size",
            ),
        ],
    )
    def test_a_call_that_goes_wrong_puts_no_secret_in_a_line_or_its_failure(self, origin, server_log, answer, reason):
        key_id, path = unique_key_path()
        token = secrets.token_urlsafe(32)
        header_text = secrets.token_hex(8)
        url = origin.serve(path, answer(header_text))

        error = failure_of(relay_toward(url, key_id, token).relay_servers)

        assert error.reason is reason
        for secret in (key_id, token, header_text):
            server_log.assert_no_secret(secret)
            assert secret not in rendered_traceback(error)
