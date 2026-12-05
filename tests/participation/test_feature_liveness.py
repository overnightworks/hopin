"""The liveness answer follows the agents' front: it fails while the front is dead and not otherwise."""

from http import HTTPStatus

import pytest
from agents.mcp_server.redis_place_store import RedisPlaceStore

from hopin.config.constants import HEALTH_LIVE_PATH, HEALTH_PATH
from tests.stores.support.waiting import wait_for

pytestmark = pytest.mark.integration


@pytest.fixture
def failing_lapse_service(monkeypatch):
    """The lapse service ends on an exception that is no store failure, which kills the front."""

    async def failing(_store, _lapsed, *, every):
        raise RuntimeError

    monkeypatch.setattr(RedisPlaceStore, "serve_stream_lapses", failing)


def status_of(call, path):
    return call.client.get(path).status_code


class TestTheLivenessOfTheAgentsFront:
    def test_a_live_front_answers_live(self, adding_call):
        assert status_of(adding_call, HEALTH_LIVE_PATH) == HTTPStatus.OK

    @pytest.mark.usefixtures("failing_lapse_service")
    def test_a_dead_front_answers_not_live_while_the_call_stays_ready(self, adding_call):
        wait_for(lambda: status_of(adding_call, HEALTH_LIVE_PATH) == HTTPStatus.SERVICE_UNAVAILABLE)

        assert status_of(adding_call, HEALTH_PATH) == HTTPStatus.OK
        agent_token = adding_call.agent_token(owner="owner-subject")
        assert adding_call.request(agent_token, "tools/list").status_code == HTTPStatus.SERVICE_UNAVAILABLE
