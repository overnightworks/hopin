import secrets

import pytest
from agents.calling import row_key
from agents.member import LEASE_SECONDS, STANDING_URI

from hopin.participation.feature import RowKeys
from hopin.participation.vocabulary import ParticipationSignal
from tests.support.dialed_call import serving_dialed_call
from tests.support.issuer import build_issuer
from tests.support.own_account_scene import Scene
from tests.support.sign_in_settings import build_sign_in_settings

pytestmark = pytest.mark.integration

OFFERS = ParticipationSignal.AGENT_OFFERS.value


def key_offered_by_a_process_started_on(sign_in):
    """The key the owner's agent is offered under by a process whose settings are these."""
    with serving_dialed_call(sign_in, build_issuer(sign_in)) as call:
        return Scene(call).key_of_offer()


def here_row_of(browser):
    """The here row of the next offers frame that lists one."""
    while not (rows := browser.frame_of_type(OFFERS)["here"]):
        pass
    [row] = rows
    return row


def settings_in(tmp_path, process, **overrides):
    """The sign-in settings of a process of its own, whose secret files lie in a directory of their own."""
    directory = tmp_path / process
    directory.mkdir()
    return build_sign_in_settings(directory, **overrides)


def test_two_processes_built_from_one_session_secret_offer_the_agent_under_one_key(tmp_path):
    """CALL-323: Processes that read one session secret offer the agent under one key."""
    first = settings_in(tmp_path, "first")
    second = settings_in(tmp_path, "second", session_secret_file=first.settings.session_secret_file)

    assert key_offered_by_a_process_started_on(first) == key_offered_by_a_process_started_on(second)


def test_another_session_secret_offers_another_key(tmp_path):
    """CALL-323: Another session secret offers the agent under another key."""
    first = settings_in(tmp_path, "first")
    second = settings_in(tmp_path, "second")

    assert key_offered_by_a_process_started_on(first) != key_offered_by_a_process_started_on(second)


def test_agents_of_two_accounts_are_offered_under_two_keys(scene):
    """CALL-323: Each agent's row key is over its own account, so two accounts' agents are offered under two keys."""
    scene.offer_second_agent()

    assert scene.key_of_offer_named(scene.agent_name) != scene.key_of_offer_named(scene.second_agent_name)


def test_a_new_registration_keeps_the_agents_key(scene):
    """CALL-323: The agent keeps its key across a new registration."""
    first = scene.key_of_offer()
    scene.call.pass_time(LEASE_SECONDS)
    scene.call.standing(scene.token)
    scene.call.listen(scene.token, [STANDING_URI])

    assert scene.key_of_offer() == first


def test_the_here_row_keeps_the_key_the_agent_was_offered_under(scene):
    """CALL-323: The agent keeps its key in its here row."""
    offered = scene.key_of_offer()
    scene.add(offered)
    scene.until_pending()
    scene.agent_accepts()

    assert here_row_of(scene.owner)["agent_key"] == offered


@pytest.mark.parametrize("show", [repr, str], ids=["repr", "str"])
def test_the_row_key_function_shows_no_part_of_its_signing_key(show):
    """CALL-323: Printing the function that computes row keys never prints the signing key."""
    signing_key = secrets.token_bytes(32)

    shown = show(RowKeys(signing_key))

    assert repr(signing_key) not in shown
    assert repr(signing_key)[2:-1] not in shown
    assert signing_key.hex() not in shown


def test_the_row_key_function_computes_the_row_key_of_its_signing_key_and_subject():
    """CALL-323: A row key through the function is the row key of the signing key and the subject."""
    signing_key = secrets.token_bytes(32)

    assert RowKeys(signing_key)("subject-1") == row_key(signing_key, "subject-1")
