"""The keys frame follows the agents that join a call and leave it, over HopIn's real composition of participation and
the stage: each path that takes or frees an agent's place ends in a keys frame for every seat that remains."""

import pytest

from hopin.agent.tools import JOIN_CALL
from hopin.participation.vocabulary import ParticipationSignal
from hopin.stage.feature import StageFeature
from hopin.stage.person_key import person_key
from hopin.stage.vocabulary import StageSignal
from tests.participation.support.scene_ends import lease_ends, leaves, sent_away
from tests.stage.support.tables import SKAT, TABLE_ID, TABLE_LINK
from tests.support.dialed_call import join_arguments, serving_dialed_call
from tests.support.issuer import build_issuer
from tests.support.own_account_scene import Scene
from tests.support.people_export import erase, people_token
from tests.support.sign_in_settings import TEST_ISSUER, TEST_PEOPLE_REALM

pytestmark = pytest.mark.integration

AGENT_SUBJECT = "agent-subject"
KEYS = StageSignal.STAGE_KEYS.value


@pytest.fixture
def staged_call(sign_in_settings):
    """HopIn with participation and the stage, which shows the tables of one app."""
    sign_in = sign_in_settings()
    with serving_dialed_call(
        sign_in,
        build_issuer(sign_in),
        more_call_features=(StageFeature((SKAT,)),),
        realm=TEST_PEOPLE_REALM,
    ) as call:
        yield call


@pytest.fixture
def scene(staged_call):
    return Scene(staged_call)


def agent_key():
    return person_key(SKAT.name, TEST_ISSUER, AGENT_SUBJECT, TABLE_ID)


def listed_agents(seat):
    """The agents of the next keys frame the seat is sent."""
    return seat.frame_of_type(KEYS)["agents"]


@pytest.fixture
def attached(scene):
    """The scene with its owner's agent invited, its owner's table attached and the keys of its seats read, which list
    no agent yet."""
    scene.owner.adds_the_offered_agent()
    scene.owner.send({"type": StageSignal.STAGE_ATTACH.value, "link": TABLE_LINK})
    assert [listed_agents(scene.owner), listed_agents(scene.member)] == [[], []]
    return scene


def listed_with_the_agent(agent_id):
    return [{"agent_id": agent_id, "key": agent_key()}]


def account_is_erased(scene):
    erase(scene.call.client, AGENT_SUBJECT, people_token(scene.call.issuer))


FREEING_PATHS = {
    "the_agent_leaves": leaves,
    "the_sponsor_sends_it_away": sent_away,
    "its_lease_ends": lease_ends,
    "its_account_is_erased": account_is_erased,
}


class TestAnAgentOfItsOwnAccountIsKeyed:
    def test_an_accept_sends_each_seat_the_agents_key(self, attached):
        """ST-29."""
        agent_id = attached.agent_accepts()

        assert [listed_agents(attached.owner), listed_agents(attached.member)] == [listed_with_the_agent(agent_id)] * 2

    @pytest.mark.parametrize("frees", FREEING_PATHS.values(), ids=FREEING_PATHS.keys())
    def test_a_place_freed_sends_each_seat_the_keys_without_the_agent(self, attached, frees):
        """ST-29."""
        attached.agent_id = attached.agent_accepts()
        listed_agents(attached.owner)
        listed_agents(attached.member)

        frees(attached)

        assert [listed_agents(attached.owner), listed_agents(attached.member)] == [[], []]

    def test_the_sponsors_leave_sends_each_remaining_seat_the_keys_without_the_agent_after_its_tile_left(
        self, attached
    ):
        """ST-29."""
        attached.agent_accepts()
        listed_agents(attached.member)

        attached.owner.drop(1000)

        attached.member.frame_of_type(ParticipationSignal.AGENT_LEFT.value)
        assert listed_agents(attached.member) == []


def test_a_persons_own_agent_is_listed_in_no_keys_frame(staged_call):
    """ST-29: A person's own agent has no account of its own, so a seat that joins after it is sent none."""
    account, _login, host = staged_call.seated()
    host.send({"type": StageSignal.STAGE_ATTACH.value, "link": TABLE_LINK})
    staged_call.call(staged_call.token(account), JOIN_CALL, join_arguments(host))
    _, other_login = staged_call.member()

    late = staged_call.seat(other_login, host.room_id)

    assert listed_agents(late) == []
