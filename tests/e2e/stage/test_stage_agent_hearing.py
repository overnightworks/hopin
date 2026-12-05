from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.stage.stage_page import expect_table_on_stage, show_table, table_link
from tests.e2e.support.calls import open_call
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    AGENT_LISTEN_SWITCH,
    AGENT_SEE_SWITCH,
    AGENT_TILE,
    TOLERANCE_PIXELS,
    lies_inside,
    share_area,
)
from tests.e2e.support.people import FORM_FACTORS, PHONE

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.stage.stub_skat import StubSkat
    from tests.e2e.support.dialed_agent import Agent
    from tests.e2e.support.server import RunningServer

pytestmark = pytest.mark.e2e

SWITCH = AGENT_HEARING_SWITCH
TRACK = SWITCH + ' >> span[aria-hidden="true"]'
SEE_TRACK = AGENT_SEE_SWITCH + ' >> span[aria-hidden="true"]'
SEE_ICON = AGENT_SEE_SWITCH + " >> .icon svg"
CHIP_INSET_PIXELS = 8
WHOLE_CHIP_FITS_FROM_PIXELS = 97
MIN_TARGET_PIXELS = 24


@pytest.fixture
def e2e_server(skat_hearing_server: RunningServer) -> RunningServer:
    return skat_hearing_server


def box_of(selector: str, page: Page) -> dict[str, float]:
    box = page.locator(selector).bounding_box()
    assert box is not None
    return box


LAYOUT_SETTLED_SCRIPT = """([tileSelector, fitsFrom]) => {
    const tile = document.querySelector(tileSelector);
    const chips = tile && tile.querySelector(".hear-set");
    return chips !== null && (tile.clientWidth < fitsFrom) === chips.classList.contains("narrow");
}"""


def wait_for_chips_to_follow_the_tile_width(host: Page) -> None:
    """The chips switch layout a frame after their tile changes width; a box read in between is of the old layout."""
    host.wait_for_function(LAYOUT_SETTLED_SCRIPT, arg=[AGENT_TILE, WHOLE_CHIP_FITS_FROM_PIXELS])


@pytest.fixture
def host_with_a_table_and_an_agent(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    stub_skat: StubSkat,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
) -> Page:
    host, _guest, _ = open_call(open_person, e2e_server.base_url, page_errors, form_factor)
    agent_of(host).dial_in("Claude")
    show_table(host, table_link(stub_skat))
    expect_table_on_stage(host, stub_skat)
    wait_for_chips_to_follow_the_tile_width(host)
    return host


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_switch_stays_on_a_strip_tile_while_a_table_shows_and_still_answers_a_press(
    host_with_a_table_and_an_agent: Page,
) -> None:
    """CALL-296, CALL-297, CALL-298, CALL-314 and CALL-315: The switch is never hidden on a strip tile: its track lies
    wholly inside the tile, the whole chip does too where the tile has the room, and a press is answered."""
    host = host_with_a_table_and_an_agent
    switch = host.locator(SWITCH)
    expect(switch).to_be_visible()
    tile_box = box_of(AGENT_TILE, host)
    track_box = box_of(TRACK, host)
    assert lies_inside(track_box, tile_box)
    narrow = tile_box["width"] < WHOLE_CHIP_FITS_FROM_PIXELS
    expect(host.locator(AGENT_LISTEN_SWITCH)).to_have_count(1)
    listen_box = box_of(AGENT_LISTEN_SWITCH, host)
    assert lies_inside(listen_box, tile_box)
    assert share_area(listen_box, box_of(AGENT_SEE_SWITCH, host)) == 0
    assert share_area(listen_box, track_box) == 0
    hearing_box = box_of(SWITCH, host)
    assert lies_inside(hearing_box, tile_box)
    assert share_area(hearing_box, box_of(AGENT_SEE_SWITCH, host)) == 0
    assert share_area(hearing_box, listen_box) == 0
    if not narrow:
        chip_box = box_of(SWITCH, host)
        assert chip_box["x"] - tile_box["x"] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
        assert chip_box["y"] - tile_box["y"] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
        assert lies_inside(chip_box, tile_box)
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "true")


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_see_switch_stays_on_a_strip_tile_while_a_table_shows_and_the_sponsor_can_turn_it_off(
    host_with_a_table_and_an_agent: Page,
) -> None:
    """CALL-306, CALL-307: The sponsor can always withdraw the consent: on a strip tile the see switch's track lies
    wholly inside the tile, clear of the hearing switch, and a press turns it on and off again. Its eye icon shows on
    the switch, so a sighted sponsor tells it from the hearing switch."""
    host = host_with_a_table_and_an_agent
    see_switch = host.locator(AGENT_SEE_SWITCH)
    expect(see_switch).to_be_visible()
    tile_box = box_of(AGENT_TILE, host)
    see_box = box_of(SEE_TRACK, host)
    assert lies_inside(see_box, tile_box)
    assert share_area(see_box, box_of(TRACK, host)) == 0
    expect(host.locator(SEE_ICON)).to_be_visible()
    icon_box = box_of(SEE_ICON, host)
    assert lies_inside(icon_box, tile_box)
    assert lies_inside(icon_box, box_of(AGENT_SEE_SWITCH, host))
    see_switch.click()
    expect(see_switch).to_have_attribute("aria-checked", "true")
    see_switch.click()
    expect(see_switch).to_have_attribute("aria-checked", "false")


PRESSABLE_SQUARE_SCRIPT = """(switchElement, tileSelector) => {
    const tile = document.querySelector(tileSelector).getBoundingClientRect();
    const columns = Math.floor(tile.width);
    const rows = Math.floor(tile.height);
    let previous = new Array(columns + 1).fill(0);
    let largest = 0;
    for (let row = 1; row <= rows; row++) {
        const current = new Array(columns + 1).fill(0);
        for (let column = 1; column <= columns; column++) {
            const hit = document.elementFromPoint(tile.x + column - 0.5, tile.y + row - 0.5);
            if (hit && switchElement.contains(hit)) {
                current[column] = 1 + Math.min(previous[column], current[column - 1], previous[column - 1]);
                largest = Math.max(largest, current[column]);
            }
        }
        previous = current;
    }
    return largest;
}"""


@pytest.mark.parametrize("form_factor", [pytest.param(PHONE, id="phone")])
def test_each_switch_on_a_strip_tile_is_a_touch_target_and_toggles_on_a_tap(
    host_with_a_table_and_an_agent: Page,
) -> None:
    """CALL-299, CALL-308: Under a coarse pointer a press lands on each switch of a strip tile over a square of at least
    24 by 24 px inside the tile that belongs to no other switch, and a tap turns it on or off."""
    host = host_with_a_table_and_an_agent
    for selector in (AGENT_HEARING_SWITCH, AGENT_SEE_SWITCH, AGENT_LISTEN_SWITCH):
        switch = host.locator(selector)
        assert switch.evaluate(PRESSABLE_SQUARE_SCRIPT, AGENT_TILE) >= MIN_TARGET_PIXELS
        before = switch.get_attribute("aria-checked") or ""
        switch.tap()
        expect(switch).not_to_have_attribute("aria-checked", before)
        switch.tap()
        expect(switch).to_have_attribute("aria-checked", before)
