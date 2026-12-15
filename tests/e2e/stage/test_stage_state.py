from typing import TYPE_CHECKING, Any

import pytest

from hopin.stage.vocabulary import STATE_MAX_BYTES
from tests.e2e.stage.stage_page import (
    FRAME,
    REMOVE_TABLE,
    expect_no_table,
    expect_table_on_stage,
    post_from_frame,
    roles_of,
    show_table,
    states_of,
    table_link,
)
from tests.e2e.support.calls import join_by_link, leave_the_call
from tests.e2e.support.media import poll_until

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from tests.e2e.stage.stub_skat import StubSkat
    from tests.e2e.support.mesh_pair import ConnectedPair

pytestmark = pytest.mark.e2e

# A page's clock is paused, so a test runs it by one pace of the state a round.
PACE_MS = 100
SONG = {"type": "state", "state": "song 3 playing"}


def state_of(text: str) -> dict[str, str]:
    return {"type": "state", "state": text}


def expect_roles(person: Page, *drives: bool) -> None:
    """The stub table of the person has been told exactly these roles, in order."""

    def told() -> list[bool]:
        return [role["drives"] for role in roles_of(person)]

    poll_until(person, told, lambda roles: len(roles) >= len(drives), f"the frame was not told {len(drives)} roles")
    assert told() == list(drives)


def run_the_pace_until(people: tuple[Page, ...], person: Page, count: int) -> list[dict[str, Any]]:
    """Run the clocks of the pages, a pace at a time, until the person's frame has had `count` states, then two paces
    more, so that a state that was to come after them has come."""

    def measure() -> list[dict[str, Any]]:
        for each in people:
            each.clock.run_for(PACE_MS)
        return states_of(person)

    poll_until(person, measure, lambda states: len(states) >= count, f"the frame never had {count} states")
    for _ in range(2):
        for each in people:
            each.clock.run_for(PACE_MS)
    return states_of(person)


def greet_again(person: Page) -> None:
    """The stub table of the person says `ready` once more, which the call answers with a `hello` and the role."""
    person.frame_locator(FRAME).locator("#again").click()


@pytest.fixture
def table_shown(connected_pair: ConnectedPair, stub_skat: StubSkat) -> ConnectedPair:
    """The host brought a table that both stages show, and both frames have been told their role."""
    show_table(connected_pair.host, table_link(stub_skat))
    for person in (connected_pair.host, connected_pair.guest):
        expect_table_on_stage(person, stub_skat)
    expect_roles(connected_pair.host, True)
    expect_roles(connected_pair.guest, False)
    return connected_pair


def test_the_openers_state_reaches_the_other_seats_frame_with_its_age_and_not_its_own(
    table_shown: ConnectedPair,
) -> None:
    """ST-30, ST-33, ST-35."""
    host, guest = table_shown.host, table_shown.guest

    post_from_frame(host, SONG)

    [relayed] = run_the_pace_until((host, guest), guest, 1)
    assert (relayed["state"], isinstance(relayed["age_ms"], int), relayed["age_ms"] >= 0) == (
        SONG["state"],
        True,
        True,
    )
    # Messages from the call to one window arrive in order: a state to the host's frame would stand before this role.
    greet_again(host)
    expect_roles(host, True, True)
    assert states_of(host) == []


def test_a_burst_of_states_arrives_as_fewer_ending_with_the_last(table_shown: ConnectedPair) -> None:
    """ST-31, ST-33, ST-43."""
    host, guest = table_shown.host, table_shown.guest

    post_from_frame(host, *(state_of(f"step {step}") for step in range(5)))

    states = run_the_pace_until((host, guest), guest, 2)
    assert [state["state"] for state in states] == ["step 0", "step 4"]


def test_refused_forms_reach_no_frame_and_the_accepted_state_after_them_does(table_shown: ConnectedPair) -> None:
    """ST-30, ST-32, ST-37."""
    host, guest = table_shown.host, table_shown.guest
    largest = "é" * (STATE_MAX_BYTES // 2)

    post_from_frame(guest, state_of("posted in a seat that does not drive"))
    post_from_frame(
        host,
        {**state_of("with an age"), "age_ms": 0},
        {**state_of("for another table"), "table": "f" * 32},
        {**state_of("with an extra key"), "extra": 1},
        state_of(""),
        state_of("x" * (STATE_MAX_BYTES + 1)),
        state_of(largest),
    )

    states = run_the_pace_until((host, guest), guest, 1)
    assert [state["state"] for state in states] == [largest]
    assert states_of(host) == []


def test_a_seat_that_joins_later_gets_the_newest_state_with_the_age_it_has_by_then(
    table_shown: ConnectedPair, stub_skat: StubSkat, open_person: Callable[..., Page]
) -> None:
    """ST-34."""
    host, guest = table_shown.host, table_shown.guest
    post_from_frame(host, SONG)
    run_the_pace_until((host, guest), guest, 1)
    host.clock.run_for(1500)

    late = open_person()
    join_by_link(late, table_shown.invite_link)
    expect_table_on_stage(late, stub_skat)
    [relayed] = run_the_pace_until((host, guest), late, 1)

    assert (relayed["state"], relayed["age_ms"] >= 1500) == (SONG["state"], True)
    expect_roles(late, False)


def test_a_frame_that_reloads_is_given_the_state_again_with_a_larger_age(table_shown: ConnectedPair) -> None:
    """ST-33."""
    host, guest = table_shown.host, table_shown.guest
    post_from_frame(host, SONG)
    [first] = run_the_pace_until((host, guest), guest, 1)
    guest.clock.run_for(2000)

    guest.frame_locator(FRAME).locator("#reload").click()

    [again] = run_the_pace_until((host, guest), guest, 1)
    assert (again["state"], again["age_ms"] >= first["age_ms"] + 2000) == (SONG["state"], True)


def test_the_openers_last_state_arrives_after_its_socket_died_unnoticed_just_after_the_write(
    table_shown: ConnectedPair,
) -> None:
    """ST-38."""
    host, guest = table_shown.host, table_shown.guest
    host_tap = table_shown.host_tap
    host_tap.swallow_upstream = 1
    post_from_frame(host, SONG)

    with table_shown.socket_down(host):
        pass

    states = run_the_pace_until((host, guest), guest, 1)
    assert [state["state"] for state in states] == [SONG["state"]]
    assert [message["type"] for message in host_tap.upstream].count("stage_state") == 2


def test_a_table_attached_again_starts_without_the_state_of_the_one_before(
    table_shown: ConnectedPair, stub_skat: StubSkat
) -> None:
    """ST-36."""
    host, guest = table_shown.host, table_shown.guest
    post_from_frame(host, SONG)
    run_the_pace_until((host, guest), guest, 1)

    host.click(REMOVE_TABLE)
    expect_no_table(guest)
    show_table(host, table_link(stub_skat))
    expect_table_on_stage(guest, stub_skat)
    expect_roles(guest, False)
    post_from_frame(host, state_of("the new table's"))

    states = run_the_pace_until((host, guest), guest, 1)
    assert [state["state"] for state in states] == ["the new table's"]


def test_a_frame_is_given_no_state_once_the_seat_that_brought_the_table_has_left(
    connected_pair: ConnectedPair, stub_skat: StubSkat
) -> None:
    """ST-36, ST-46, ST-47."""
    host, guest = connected_pair.host, connected_pair.guest
    show_table(guest, table_link(stub_skat))
    for person in (host, guest):
        expect_table_on_stage(person, stub_skat)
    expect_roles(host, False)
    post_from_frame(guest, SONG)
    run_the_pace_until((host, guest), host, 1)

    leave_the_call(guest)
    host.frame_locator(FRAME).locator("#reload").click()
    expect_roles(host, False)
    greet_again(host)

    # The second role follows whatever the first hello brought, so a state of the one who left would stand before it.
    expect_roles(host, False, False)
    assert states_of(host) == []
