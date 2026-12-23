from typing import TYPE_CHECKING, Any

import pytest
from design.words import text as kit_text
from playwright.sync_api import expect

from hopin.participation.jpeg import size_of
from hopin.participation.vocabulary import LOOK_MAX_PIXELS
from tests.e2e.support.dialed_agent import AGENT_TILE, REQUEST_SECONDS, SEE_SWITCH_ON_A_TILE, refusal_of, room_of_link
from tests.e2e.support.people import DESKTOP, FORM_FACTORS, PHONE, SHORTEST_PHONE

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.support.participation_scene import Scene

pytestmark = pytest.mark.e2e

CAMERA_BUTTON = "#videoBtn"
LOOK_MARK = AGENT_TILE + " .look-mark"
# The mark stands only while the look runs, so the page itself records whether it covers the avatar as it appears.
RECORD_WHETHER_THE_LOOK_MARK_COVERS_THE_AVATAR = """(selector) => {
    new MutationObserver((_, observer) => {
        const mark = document.querySelector(selector);
        if (mark === null) return;
        const over = mark.getBoundingClientRect();
        const under = mark.parentElement.querySelector(".av").getBoundingClientRect();
        window.lookMarkCoversAvatar = over.left <= under.left && over.right >= under.right
            && over.top <= under.top && over.bottom >= under.bottom;
        observer.disconnect();
    }).observe(document.body, { childList: true, subtree: true });
}"""


class Sponsor:
    """The owner of the agent a member added: the agent's see switch is theirs alone, and the agent looks at their
    camera."""

    def __init__(self, scene: Scene, keep_days: int | None = None) -> None:
        self.scene = scene
        self.page = scene.owner
        self.room = room_of_link(scene.link)
        scene.member_adds_and_the_agent_accepts(keep_days=keep_days)
        expect(self.switch).to_be_visible()

    @property
    def switch(self) -> Any:
        return self.page.locator(SEE_SWITCH_ON_A_TILE)

    def switch_on(self) -> None:
        self.switch.click()
        expect(self.switch).to_have_attribute("aria-checked", "true")

    def look(self) -> Any:
        return self.scene.agent.look_unawaited(self.room)


@pytest.fixture
def sponsor(scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]) -> Sponsor:
    return Sponsor(scene_of(form_factor))


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_switch_starts_off_on_the_sponsors_tile_of_the_agent_and_no_other_page_has_it(
    sponsor: Sponsor,
) -> None:
    """CALL-62, CALL-304: The see switch starts off, though the agent was added by another member, and only the sponsor
    has it."""
    expect(sponsor.switch).to_have_attribute("aria-checked", "false")
    for other in (sponsor.scene.host, sponsor.scene.member):
        expect(other.locator(AGENT_TILE)).to_have_count(1)
        expect(other.locator(SEE_SWITCH_ON_A_TILE)).to_have_count(0)


@pytest.mark.parametrize("form_factor", [DESKTOP])
def test_the_see_switchs_visible_label_is_whole_on_the_sponsors_tile(sponsor: Sponsor) -> None:
    """CALL-305: The sponsor's consent control reads whole on a large tile, its label never cut."""
    label = sponsor.switch.locator(".label")
    expect(label).to_be_visible()
    assert label.evaluate("element => element.scrollWidth <= element.clientWidth")


@pytest.mark.parametrize("form_factor", [PHONE])
def test_the_see_switch_on_a_small_tile_shows_its_symbol_only_and_keeps_its_name(sponsor: Sponsor) -> None:
    """CALL-487: On a phone's tile the sponsor's consent control is the compact switch, named in full."""
    expect(sponsor.switch).to_contain_class("compact")
    expect(sponsor.switch).to_have_accessible_name(
        kit_text("de", "hearing.seeSwitchName", agent=sponsor.scene.agent.name)
    )


@pytest.mark.parametrize("form_factor", [DESKTOP])
def test_a_look_without_consent_is_refused_and_the_sponsors_camera_is_not_read(sponsor: Sponsor) -> None:
    """CALL-63: With the switch off the agent's look is refused as not_allowed and no page shows a mark."""
    answer = sponsor.look().result(REQUEST_SECONDS)

    assert refusal_of(answer) == "not_allowed"
    for page in sponsor.scene.everyone:
        expect(page.locator(LOOK_MARK)).to_have_count(0)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_look_returns_one_jpeg_of_the_sponsors_camera_and_marks_the_agents_tile_on_every_page(
    sponsor: Sponsor,
) -> None:
    """CALL-63: With the switch on, a look is one JPEG within 1280 pixels and no text, and the agent's tile shows the
    mark on the pages of all three people, which takes the mark away again."""
    sponsor.switch_on()

    answer = sponsor.look()
    for page in sponsor.scene.everyone:
        expect(page.locator(LOOK_MARK)).to_have_count(1)
    result = answer.result(REQUEST_SECONDS)

    assert (result.is_error, result.content) == (False, "")
    assert result.image is not None
    width, height = size_of(result.image.content) or (0, 0)
    assert 0 < max(width, height) <= LOOK_MAX_PIXELS
    for page in sponsor.scene.everyone:
        expect(page.locator(LOOK_MARK)).to_have_count(0)


def test_call_486_on_a_low_tile_that_says_a_keep_period_the_look_mark_stays_over_the_avatar(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-486, CALL-63."""
    sponsor = Sponsor(scene_of(SHORTEST_PHONE), keep_days=30)
    sponsor.switch_on()
    sponsor.scene.host.evaluate(RECORD_WHETHER_THE_LOOK_MARK_COVERS_THE_AVATAR, LOOK_MARK)

    sponsor.look().result(REQUEST_SECONDS)

    sponsor.scene.host.wait_for_function("() => window.lookMarkCoversAvatar !== undefined")
    assert sponsor.scene.host.evaluate("window.lookMarkCoversAvatar") is True


@pytest.mark.parametrize("form_factor", [DESKTOP])
def test_turning_the_switch_off_again_refuses_the_next_look(sponsor: Sponsor) -> None:
    """CALL-300: The sponsor takes consent back with one press."""
    sponsor.switch_on()
    sponsor.switch.click()
    expect(sponsor.switch).to_have_attribute("aria-checked", "false")

    assert refusal_of(sponsor.look().result(REQUEST_SECONDS)) == "not_allowed"


@pytest.mark.parametrize("form_factor", [DESKTOP])
def test_a_look_while_the_sponsors_camera_is_off_is_refused_as_no_camera(sponsor: Sponsor) -> None:
    """CALL-63: The sponsor's browser answers that no camera is on, and no page shows a mark."""
    sponsor.switch_on()
    sponsor.page.click(CAMERA_BUTTON)
    expect(sponsor.page.locator(CAMERA_BUTTON)).to_have_attribute("aria-pressed", "true")

    answer = sponsor.look().result(REQUEST_SECONDS)

    assert refusal_of(answer) == "no_camera"
    expect(sponsor.page.locator(LOOK_MARK)).to_have_count(0)
