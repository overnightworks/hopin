import asyncio
from http import HTTPStatus

import pytest
from agents.mcp_server.redis_place_store import RedisPlaceStore
from agents.member import LEASE_SECONDS, STANDING_URI

from hopin.agent.tools import JOIN_CALL, LEAVE_CALL
from hopin.config.constants import HEALTH_LIVE_PATH
from tests.participation.support.own_accounts import AGENT, FRONT_REFUSALS, agent_calls_and_listens
from tests.stores.support.waiting import wait_for
from tests.support.dialed_call import join_arguments

pytestmark = pytest.mark.integration

ANOTHER_OWNER = "another-owner-subject"

RENEWING_REQUESTS = {
    "a_read": lambda call, token: call.standing(token),
    "a_list": lambda call, token: call.request(token, "resources/list"),
    "a_listen": lambda call, token: call.listen(token, [STANDING_URI]),
}


@pytest.fixture
def front_dies(monkeypatch):
    """What kills the agents' front from the test's thread: its lapse service ends on an exception once told to."""
    dies = asyncio.Event()
    loop_of_front = []
    serve = RedisPlaceStore.serve_stream_lapses

    async def failing_once_told(store, lapsed, *, every):
        loop_of_front.append(asyncio.get_running_loop())
        serving = asyncio.create_task(serve(store, lapsed, every=every))
        try:
            await dies.wait()
        finally:
            serving.cancel()
        raise RuntimeError

    monkeypatch.setattr(RedisPlaceStore, "serve_stream_lapses", failing_once_told)
    return lambda: loop_of_front[0].call_soon_threadsafe(dies.set)


@pytest.fixture
def joined(scene):
    """The scene with the agent accepted, so it holds an active place."""
    scene.invite()
    [standing] = scene.standings()
    scene.accept(standing)
    return scene


class TestTheLease:
    def test_a_lease_that_runs_out_ends_the_places_so_the_next_read_finds_none(self, joined):
        scene = joined

        scene.call.pass_time(LEASE_SECONDS)

        assert scene.standings() == []

    @pytest.mark.parametrize("renew", RENEWING_REQUESTS.values(), ids=RENEWING_REQUESTS.keys())
    def test_a_request_within_the_lease_renews_it_so_the_place_outlives_the_first_deadline(self, joined, renew):
        scene = joined
        scene.call.pass_time(LEASE_SECONDS - 1)
        renew(scene.call, scene.token)

        scene.call.pass_time(LEASE_SECONDS - 1)

        assert [item["state"] for item in scene.standings()] == ["active"]

    @pytest.mark.parametrize(("refuse", "status"), FRONT_REFUSALS.values(), ids=FRONT_REFUSALS.keys())
    def test_a_request_the_front_refuses_renews_no_lease_so_the_place_ends_at_the_first_deadline(
        self, joined, refuse, status
    ):
        """CALL-273: a place ends when the agent stops calling; a refused request is no call."""
        scene = joined
        scene.call.pass_time(LEASE_SECONDS - 1)
        assert refuse(scene.call, scene.token).status_code == status

        scene.call.pass_time(1)

        assert scene.standings() == []

    def test_a_request_while_the_front_is_dead_renews_no_lease_so_the_place_ends_at_the_first_deadline(
        self, front_dies, joined_agent
    ):
        """CALL-273: a place ends when the agent stops calling; a request a dead front answers is no call."""
        scene = joined_agent
        scene.call.pass_time(LEASE_SECONDS - 1)
        front_dies()
        wait_for(lambda: scene.call.client.get(HEALTH_LIVE_PATH).status_code == HTTPStatus.SERVICE_UNAVAILABLE)
        assert scene.call.request(scene.token, "tools/list").status_code == HTTPStatus.SERVICE_UNAVAILABLE

        scene.call.pass_time(1)

        assert scene.call.places_held_by(scene.agent_subject) == ()

    def test_a_call_with_another_owner_ends_the_old_registration_and_its_places(self, joined):
        scene = joined
        other_owner = scene.call.agent_token(owner=ANOTHER_OWNER, subject="agent-subject")

        assert scene.call.standing(other_owner) == []

    def test_a_call_after_the_deadline_but_before_the_timer_ran_ends_the_old_lease(self, joined):
        scene = joined
        scene.call.scheduler.skip(LEASE_SECONDS)

        assert scene.standings() == []

    def test_a_persons_own_agent_holds_no_lease(self, dialed_call):
        account, _, seat = dialed_call.seated()
        dialed_call.call(dialed_call.token(account), JOIN_CALL, join_arguments(seat))

        dialed_call.pass_time(LEASE_SECONDS)

        left = dialed_call.call(dialed_call.token(account), LEAVE_CALL, {"room": seat.room_id})
        assert left.outcome == {"left": True}


@pytest.mark.asyncio
class TestWhoIsLive:
    async def test_an_agent_is_live_from_its_first_call_until_its_lease_runs_out(
        self, participation, scheduler, listeners
    ):
        before = participation.is_live_agent(AGENT)
        await agent_calls_and_listens(participation, listeners)
        during = participation.is_live_agent(AGENT)

        await scheduler.advance(LEASE_SECONDS)

        assert (before, during, participation.is_live_agent(AGENT)) == (False, True, False)
