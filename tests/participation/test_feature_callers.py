"""Who may call and send away an owner's agent, at HopIn's real `/mcp` and `/ws` with two owners: every act is a frame
the seat's own socket sends, whether or not its page shows a button for it."""

import pytest
from agents.calling import ControlRefusal, callers_group

from hopin.participation.vocabulary import ParticipationSignal
from tests.support.callers import callers_of
from tests.support.own_account_scene import OWNER_SUBJECT, SECOND_OWNER_SUBJECT

pytestmark = pytest.mark.integration

ADD = ParticipationSignal.AGENT_ADD.value
LEFT = ParticipationSignal.AGENT_LEFT.value
OFFERS = ParticipationSignal.AGENT_OFFERS.value
REFUSED = ParticipationSignal.AGENT_REFUSED.value
REMOVE = ParticipationSignal.AGENT_REMOVE.value


def the_owner(scene):
    return scene.owner


def the_second_owner(scene):
    return scene.second_owner


def the_owners_caller(scene):
    return scene.member


def a_person_holding(*groups):
    def join(scene):
        return scene.join_member(groups)

    return join


def a_holder_of_both_owners_groups(scene):
    return scene.join_member(callers_of(OWNER_SUBJECT) | callers_of(SECOND_OWNER_SUBJECT))


def agent_of_the_first_owner(scene):
    return scene.owner, scene.token, scene.agent_name


def agent_of_the_second_owner(scene):
    return scene.second_owner, scene.second_token, scene.second_agent_name


@pytest.fixture
def two_owners(scene_of):
    """A call a third person hosts, with two owners and their agents and a holder of the first owner's group."""
    scene = scene_of(hosted_by_another=True)
    scene.join_second_owner()
    return scene


def add(seat, key):
    seat.send({"type": ADD, "agent_key": key})


def send_away(seat, agent_id):
    seat.send({"type": REMOVE, "agent_id": agent_id})


def states_of(scene, token):
    return [standing["state"] for standing in scene.call.standing(token)]


def keys_listed_to(seat):
    """The row keys every offers frame the seat has read listed, offered or here."""
    return {
        row["agent_key"]
        for frame in seat.received
        if frame["type"] == OFFERS
        for row in frame["offers"] + frame["here"]
    }


@pytest.mark.parametrize(
    ("sender_of", "target_of"),
    [
        pytest.param(the_owner, agent_of_the_second_owner, id="rows-2-23-an-owner-at-the-other-owners-agent"),
        pytest.param(the_second_owner, agent_of_the_first_owner, id="rows-24-22-the-other-owner-at-this-owners-agent"),
        pytest.param(the_owners_caller, agent_of_the_second_owner, id="rows-4-5-a-holder-of-the-other-owners-group"),
        pytest.param(a_person_holding(), agent_of_the_first_owner, id="row-6-no-group"),
        pytest.param(
            a_person_holding(callers_group(OWNER_SUBJECT).rpartition("/")[0]),
            agent_of_the_first_owner,
            id="row-7-the-parent-group-alone",
        ),
        pytest.param(
            a_person_holding(f"{callers_group(OWNER_SUBJECT)}/sub"),
            agent_of_the_first_owner,
            id="row-8-a-subgroup-alone",
        ),
        pytest.param(a_person_holding("/apps/hopin"), agent_of_the_first_owner, id="row-9-an-unrelated-group"),
    ],
)
def test_a_crafted_add_and_send_away_of_who_holds_no_right_over_the_agent_are_refused(two_owners, sender_of, target_of):
    """CALL-444, CALL-447: who is neither the owner nor in exactly the owner's callers group calls and sends away
    nothing."""
    scene = two_owners
    sender = sender_of(scene)
    owner_seat, token, name = target_of(scene)
    key = scene.key_offered_to(owner_seat, name)

    add(sender, key)

    assert sender.frame_of_type(REFUSED)["reason"] == ControlRefusal.NOT_ALLOWED.value
    assert states_of(scene, token) == []

    agent_id = scene.brings_in(owner_seat, token, key, name)
    send_away(sender, agent_id)

    assert sender.frame_of_type(REFUSED)["reason"] == ControlRefusal.NOT_ALLOWED.value
    assert states_of(scene, token) == ["active"]
    assert key not in keys_listed_to(sender)


@pytest.mark.parametrize(
    ("sender_of", "target_of"),
    [
        pytest.param(the_owner, agent_of_the_first_owner, id="row-1-the-owner-without-any-group"),
        pytest.param(the_second_owner, agent_of_the_second_owner, id="row-1-the-other-owner-without-any-group"),
        pytest.param(the_owners_caller, agent_of_the_first_owner, id="row-3-a-holder-of-the-owners-group"),
        pytest.param(a_holder_of_both_owners_groups, agent_of_the_first_owner, id="row-19-both-groups-first-agent"),
        pytest.param(a_holder_of_both_owners_groups, agent_of_the_second_owner, id="row-19-both-groups-second-agent"),
    ],
)
def test_the_owner_and_a_holder_of_that_owners_group_call_the_agent_and_send_it_away(two_owners, sender_of, target_of):
    """CALL-444: the owner without any group, and a holder of that owner's group."""
    scene = two_owners
    sender = sender_of(scene)
    _, token, name = target_of(scene)

    agent_id = scene.brings_in(sender, token, scene.key_offered_to(sender, name), name)
    send_away(sender, agent_id)

    assert sender.frame_of_type(LEFT)["agent_id"] == agent_id
    assert states_of(scene, token) == []


def test_the_host_sends_an_agent_away_and_may_not_call_it(two_owners):
    scene = two_owners
    key = scene.key_offered_to(scene.owner, scene.agent_name)

    add(scene.host, key)

    assert scene.host.frame_of_type(REFUSED)["reason"] == ControlRefusal.NOT_ALLOWED.value

    agent_id = scene.brings_in(scene.owner, scene.token, key, scene.agent_name)
    send_away(scene.host, agent_id)

    assert scene.host.frame_of_type(LEFT)["agent_id"] == agent_id
    assert states_of(scene, scene.token) == []


def test_the_owner_calls_their_agent_while_no_read_of_groups_succeeds(scene):
    """CALL-348, CALL-450: the owner needs no group, so an ended sign-in still leaves them their call."""
    key = scene.key_offered_to(scene.owner, scene.agent_name)
    scene.call.issuer.end_sso_session()

    add(scene.owner, key)
    scene.owner.until_offer_pending(scene.agent_name)

    assert states_of(scene, scene.token) == ["invited"]


def test_an_agent_whose_owner_id_holds_a_slash_fails_its_own_request_and_nobody_elses_join(scene):
    """CALL-444: an owner id that holds a slash names no single callers group."""
    slashed = scene.call.agent_token(owner="subject/owner", subject="slashed-agent", agent_name="Haydn")

    with pytest.raises(ValueError, match="owner id"):
        scene.call.standing(slashed)

    later = scene.join_member(callers_of(OWNER_SUBJECT))
    assert scene.key_offered_to(later, scene.agent_name)
