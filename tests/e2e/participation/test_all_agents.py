"""The block for all agents in "Mehr", as each seat's browser shows it."""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Locator, Page, expect

from hopin.agent.tools import LEAVE_CALL
from hopin.words import text
from tests.e2e.support.calls import more_legal_links, open_more
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    AGENT_LISTEN_SWITCH,
    AGENT_SEE_SWITCH,
    OFFER,
    OWNER_USERNAME,
    PERSON_TILE,
    ear_mark,
    room_of_link,
)
from tests.e2e.support.page_assertions import BOX_OF_SETTLED
from tests.e2e.support.people import FORM_FACTORS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from tests.e2e.support.dialed_agent import OwnAccountAgent
    from tests.e2e.support.participation_scene import Scene


pytestmark = [pytest.mark.e2e, pytest.mark.speaking]

LOW_PHONE = {"viewport": {"width": 390, "height": 600}, "is_mobile": True, "has_touch": True}
# Lower than the sheet of a call with two agents, which therefore scrolls.
LOWER_THAN_THE_SHEET = {**LOW_PHONE, "viewport": {"width": 390, "height": 400}}


def block_of(person: Page) -> Locator:
    return open_more(person).locator("#allAgents")


def heading(person: Page, agents: int) -> Locator:
    return block_of(person).get_by_role("heading", name=text("de", "allAgents.heading", n=str(agents)), exact=True)


def row(person: Page, title_key: str) -> Locator:
    return block_of(person).get_by_role("group", name=text("de", title_key), exact=True)


def part(person: Page, title_key: str, label_key: str) -> Locator:
    return row(person, title_key).get_by_role("button", name=text("de", label_key), exact=True)


def expect_each(switches: Locator, checked: str) -> None:
    expect(switches).to_have_count(2)
    for switch in switches.all():
        expect(switch).to_have_attribute("aria-checked", checked)


@pytest.fixture
def two_agents_call(
    scene_of: Callable[..., Scene],
    own_account_agent: OwnAccountAgent,
    second_own_account_agent: OwnAccountAgent,
) -> Callable[..., Scene]:
    """A call whose member added both of the owner's agents, so the owner sponsors them and hears them with its
    switches off."""

    def build(form_factor: dict[str, Any]) -> Scene:
        scene = scene_of(form_factor)
        scene.member_adds_and_accepts(own_account_agent)
        scene.member_adds_and_accepts(second_own_account_agent)
        return scene

    return build


def test_the_block_comes_with_the_second_agent_and_goes_with_it_also_for_a_seat_that_may_send_nobody_away(
    scene_of: Callable[..., Scene],
    own_account_agent: OwnAccountAgent,
    second_own_account_agent: OwnAccountAgent,
) -> None:
    """CALL-535, CALL-539: A person who joined by the link, sponsors no agent and may send none away sees the block from
    the second agent on, with no seeing row, until only one agent is left."""
    scene = scene_of(FORM_FACTORS[0].values[0])
    guest = scene.person_joins_late()
    scene.member_adds_and_accepts(own_account_agent)
    expect(guest.locator(AGENT_HEARING_SWITCH)).to_have_count(1)
    expect(block_of(guest).get_by_role("heading")).to_have_count(0)

    scene.member_adds_and_accepts(second_own_account_agent)

    expect(heading(guest, 2)).to_be_visible()
    expect(row(guest, "allAgents.hearingTitle")).to_be_visible()
    expect(row(guest, "allAgents.listeningTitle")).to_be_visible()
    expect(row(guest, "allAgents.seeingTitle")).to_have_count(0)
    expect(open_more(guest).locator(OFFER)).to_have_count(0)

    own_account_agent.call(LEAVE_CALL, {"room": room_of_link(scene.link)})

    expect(block_of(guest).get_by_role("heading")).to_have_count(0)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_one_press_of_each_row_sets_this_persons_switch_for_every_agent_and_nobody_elses(
    two_agents_call: Callable[..., Scene],
    own_account_agent: OwnAccountAgent,
    second_own_account_agent: OwnAccountAgent,
    form_factor: dict[str, Any],
) -> None:
    """CALL-536, CALL-537: One press in each row sets the owner's switch on every agent tile, "Mehr" stays open, and
    another person's switches stay as they were while their page marks that both agents hear the owner."""
    scene = two_agents_call(form_factor)
    owner, host = scene.owner, scene.host
    expect_each(host.locator(AGENT_HEARING_SWITCH), "false")
    presses = [
        ("allAgents.hearingTitle", "allAgents.onButton", AGENT_HEARING_SWITCH, "true"),
        ("allAgents.seeingTitle", "allAgents.onButton", AGENT_SEE_SWITCH, "true"),
        ("allAgents.listeningTitle", "allAgents.offButton", AGENT_LISTEN_SWITCH, "false"),
    ]

    for title_key, label_key, _, _ in presses:
        part(owner, title_key, label_key).click()

    expect(owner.locator("#moreMenu")).to_be_visible()
    for title_key, label_key, switches, checked in presses:
        expect_each(owner.locator(switches), checked)
        expect(part(owner, title_key, label_key)).to_have_attribute("aria-pressed", "true")
    owner_tile = host.locator(PERSON_TILE).filter(has_text=OWNER_USERNAME)
    for agent in (own_account_agent, second_own_account_agent):
        expect(ear_mark(owner_tile, agent.name, OWNER_USERNAME)).to_be_visible()
    expect_each(host.locator(AGENT_HEARING_SWITCH), "false")
    expect_each(host.locator(AGENT_LISTEN_SWITCH), "true")
    expect(host.locator(AGENT_SEE_SWITCH)).to_have_count(0)


def test_more_is_as_wide_as_the_invite_popover_while_the_block_shows_on_a_desktop(
    two_agents_call: Callable[..., Scene],
) -> None:
    """CALL-535: With the block in it, the desktop "Mehr" has the invite popover's width, for its rows' two parts."""
    owner = two_agents_call(FORM_FACTORS[0].values[0]).owner
    open_more(owner)
    more_width = owner.evaluate(BOX_OF_SETTLED, "#moreMenu")["width"]
    owner.keyboard.press("Escape")

    owner.click("#inviteBtn")

    assert owner.evaluate(BOX_OF_SETTLED, "#inviteMenu")["width"] == pytest.approx(more_width)


@pytest.mark.parametrize("phone", [LOW_PHONE, LOWER_THAN_THE_SHEET], ids=["600", "400"])
@pytest.mark.parametrize("seat", ["owner", "host"])
def test_every_part_of_more_is_reachable_on_a_low_phone(
    two_agents_call: Callable[..., Scene], seat: str, phone: dict[str, Any]
) -> None:
    """CALL-536: On a low phone the sheet stays inside the call and every part of each row, what stands above them and
    the legal links below them take a press."""
    scene = two_agents_call(phone)
    person = scene.owner if seat == "owner" else scene.host
    open_more(person)

    box = person.evaluate(BOX_OF_SETTLED, "#moreMenu")

    assert box["top"] >= 0
    assert box["bottom"] <= phone["viewport"]["height"]
    for button in block_of(person).get_by_role("button").all():
        button.click(trial=True)
    more_legal_links(person).click(trial=True)
    if seat == "host":
        person.locator("#lockBtn").click(trial=True)
