from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from logline.testing import captured

from hopin.agent.mcp import PLACE_SUBSCRIPTION_TIMED_OUT_EVENT, ParticipationFeature
from hopin.config.constants import HEALTH_PATH, LOGIN_PATH
from hopin.stores.redis import connect_shared_stores
from tests.stores.support.held_port import held_port
from tests.support.app_client import app_client
from tests.support.in_thread_stores import in_thread_stores
from tests.support.loopback_origin import LOCALHOST
from tests.support.sign_in_settings import TEST_REALM

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration

SHORT_SUBSCRIPTION_WAIT_SECONDS = 0.2
SHORT_SUBSCRIPTION_WAIT_MS = 200


@pytest.fixture
def unreachable_redis_url() -> Iterator[str]:
    with held_port() as port:
        yield f"redis://{LOCALHOST}:{port}"


@pytest.fixture
def served_without_redis(sign_in_settings, unreachable_redis_url):
    return app_client(
        sign_in_settings,
        shared_stores=connect_shared_stores(unreachable_redis_url),
        raise_server_exceptions=False,
    )


@pytest.fixture
def started_without_subscription(sign_in_settings, unreachable_redis_url):
    """A start whose agents' place subscription never comes up while the call state is served, entered as the
    `TestClient` it returns."""
    settings = sign_in_settings().settings
    return app_client(
        sign_in_settings,
        shared_stores=in_thread_stores(),
        call_features=(
            ParticipationFeature(
                settings.public_origin,
                redis=connect_shared_stores(unreachable_redis_url).async_redis,
                realm=TEST_REALM,
                subscription_wait_seconds=SHORT_SUBSCRIPTION_WAIT_SECONDS,
            ),
        ),
    )


class TestRedisDown:
    def test_a_budgeted_route_answers_503_with_a_retry_hint(self, served_without_redis):
        refused = served_without_redis.get(LOGIN_PATH)

        assert refused.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert "retry-after" in refused.headers

    def test_the_stores_do_not_answer(self, unreachable_redis_url):
        assert connect_shared_stores(unreachable_redis_url).answers() is False

    def test_health_answers_503(self, served_without_redis):
        assert served_without_redis.get(HEALTH_PATH).status_code == HTTPStatus.SERVICE_UNAVAILABLE

    def test_a_start_whose_place_subscription_never_comes_up_fails_and_logs_its_wait_once_through_the_real_logger(
        self, started_without_subscription
    ):
        with captured("hopin") as logs, pytest.raises(TimeoutError), started_without_subscription:
            pass

        (timed_out,) = logs.events(PLACE_SUBSCRIPTION_TIMED_OUT_EVENT)
        assert timed_out["wait_ms"] == SHORT_SUBSCRIPTION_WAIT_MS
