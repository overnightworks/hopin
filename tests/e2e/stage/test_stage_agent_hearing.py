from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import Page, expect

from hopin.words import text
from tests.e2e.stage.stage_page import expect_table_on_stage, show_table, table_link
from tests.e2e.support.calls import join, open_call
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    AGENT_LISTEN_SWITCH,
    AGENT_SEE_SWITCH,
    AGENT_TILE,
    CHIP_INSET_PIXELS,
    EAR_MARK_PILL,
    EAR_MARKS,
    PERSON_TILE,
    TOLERANCE_PIXELS,
    box_of,
    ear_mark,
    lies_inside,
    person_name_on,
    share_area,
)
from tests.e2e.support.people import DESKTOP, FORM_FACTORS, PHONE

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
WHOLE_CHIP_FITS_FROM_PIXELS = 97
MIN_TARGET_PIXELS = 24
CORNER_INSET_PIXELS = 2
REFLOW_PHONE = {"viewport": {"width": 320, "height": 568}, "is_mobile": True, "has_touch": True}
NARROW_WINDOW = {"viewport": PHONE["viewport"]}
IS_COMPACT = "chip => chip.classList.contains('compact')"
NO_ACCESS_REASON = text("de", "tile.notHearingNoAccess")


@pytest.fixture
def hearing_on() -> bool:
    return True


LAYOUT_SETTLED_SCRIPT = """([tileSelector, fitsFrom]) => {
    const tile = document.querySelector(tileSelector);
    const chips = tile && tile.querySelector(".hear-set");
    return chips !== null && (tile.clientWidth < fitsFrom) === chips.classList.contains("narrow");
}"""


def wait_for_chips_to_follow_the_tile_width(host: Page) -> None:
    """The chips switch layout a frame after their tile changes width; a box read in between is of the old layout."""
    host.wait_for_function(LAYOUT_SETTLED_SCRIPT, arg=[AGENT_TILE, WHOLE_CHIP_FITS_FROM_PIXELS])


@pytest.fixture
def call_with_an_agent(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
) -> tuple[Page, Page, str]:
    """The host, who is the agent's sponsor, a guest and the invite link, in a call the host dialled an agent into."""
    host, guest, invite_link = open_call(open_person, e2e_server.base_url, page_errors, form_factor)
    agent_of(host).dial_in("Claude")
    return host, guest, invite_link


def show_a_table(host: Page, guest: Page, stub_skat: StubSkat) -> None:
    show_table(host, table_link(stub_skat))
    for person in (host, guest):
        expect_table_on_stage(person, stub_skat)
        wait_for_chips_to_follow_the_tile_width(person)


@pytest.fixture
def host_with_a_table_and_an_agent(call_with_an_agent: tuple[Page, Page, str], stub_skat: StubSkat) -> Page:
    host, guest, _ = call_with_an_agent
    show_a_table(host, guest, stub_skat)
    return host


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_switch_stays_on_a_strip_tile_while_a_table_shows_and_still_answers_a_press(
    host_with_a_table_and_an_agent: Page,
) -> None:
    """CALL-296 and CALL-314: The switch is never hidden on a strip tile: its track lies
    wholly inside the tile, the whole chip does too where the tile has the room, and a press is answered."""
    host = host_with_a_table_and_an_agent
    switch = host.locator(SWITCH)
    expect(switch).to_be_visible()
    tile_box = box_of(host.locator(AGENT_TILE))
    track_box = box_of(host.locator(TRACK))
    assert lies_inside(track_box, tile_box)
    narrow = tile_box["width"] < WHOLE_CHIP_FITS_FROM_PIXELS
    expect(host.locator(AGENT_LISTEN_SWITCH)).to_have_count(1)
    listen_box = box_of(host.locator(AGENT_LISTEN_SWITCH))
    assert lies_inside(listen_box, tile_box)
    assert share_area(listen_box, box_of(host.locator(AGENT_SEE_SWITCH))) == 0
    assert share_area(listen_box, track_box) == 0
    hearing_box = box_of(host.locator(SWITCH))
    assert lies_inside(hearing_box, tile_box)
    assert share_area(hearing_box, box_of(host.locator(AGENT_SEE_SWITCH))) == 0
    assert share_area(hearing_box, listen_box) == 0
    if not narrow:
        chip_box = box_of(host.locator(SWITCH))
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
    tile_box = box_of(host.locator(AGENT_TILE))
    see_box = box_of(host.locator(SEE_TRACK))
    assert lies_inside(see_box, tile_box)
    assert share_area(see_box, box_of(host.locator(TRACK))) == 0
    expect(host.locator(SEE_ICON)).to_be_visible()
    icon_box = box_of(host.locator(SEE_ICON))
    assert lies_inside(icon_box, tile_box)
    assert lies_inside(icon_box, box_of(host.locator(AGENT_SEE_SWITCH)))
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
@pytest.mark.parametrize("hearing_on", [pytest.param(True, id="hearing-on"), pytest.param(False, id="hearing-off")])
def test_each_switch_on_a_strip_tile_is_a_touch_target_and_toggles_on_a_tap(
    host_with_a_table_and_an_agent: Page, hearing_on: bool
) -> None:
    """CALL-299, CALL-308: Under a coarse pointer a press lands on each switch of a strip tile over a square of at least
    24 by 24 px inside the tile that belongs to no other switch, and a tap turns it on or off."""
    host = host_with_a_table_and_an_agent
    expect(host.locator(AGENT_HEARING_SWITCH)).to_have_count(1 if hearing_on else 0)
    selectors = (AGENT_SEE_SWITCH, AGENT_LISTEN_SWITCH, *((AGENT_HEARING_SWITCH,) if hearing_on else ()))
    for selector in selectors:
        switch = host.locator(selector)
        assert switch.evaluate(PRESSABLE_SQUARE_SCRIPT, AGENT_TILE) >= MIN_TARGET_PIXELS
        before = switch.get_attribute("aria-checked") or ""
        switch.tap()
        expect(switch).not_to_have_attribute("aria-checked", before)
        switch.tap()
        expect(switch).to_have_attribute("aria-checked", before)


MARGIN_BOX_SCRIPT = """(element) => {
    const box = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    const [top, right, bottom, left] = ["Top", "Right", "Bottom", "Left"].map(
        (side) => parseFloat(style["margin" + side]),
    );
    return { x: box.x - left, y: box.y - top, width: box.width + left + right, height: box.height + top + bottom };
}"""

CHIP_SET_LAYOUT_SCRIPT = """(chipSet) => {
    const box = chipSet.getBoundingClientRect();
    const style = getComputedStyle(chipSet);
    const row = getComputedStyle(chipSet.querySelector(".hear-row"));
    return {
        top: box.top,
        contentWidth: chipSet.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
        setRowGap: parseFloat(style.rowGap),
        rowColumnGap: parseFloat(row.columnGap),
        rowRowGap: parseFloat(row.rowGap),
    };
}"""


def margin_box_of(selector: str, page: Page) -> dict[str, float]:
    """The chip's border box grown by its computed margins: a coarse pointer's touch margin lies outside the border box
    and adds to the gaps between chips."""
    return page.locator(selector).evaluate(MARGIN_BOX_SCRIPT)


def chip_set_layout(page: Page) -> dict[str, float]:
    return page.locator(f"{AGENT_TILE} .hear-set").evaluate(CHIP_SET_LAYOUT_SCRIPT)


def row_measures(page: Page) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """The chip set's layout and the margin boxes of the listen and see switches."""
    return (
        chip_set_layout(page),
        margin_box_of(AGENT_LISTEN_SWITCH, page),
        margin_box_of(AGENT_SEE_SWITCH, page),
    )


def horizontal_distance(first: dict[str, float], second: dict[str, float]) -> float:
    """The gap between two boxes standing side by side, in whichever order."""
    return max(second["x"] - (first["x"] + first["width"]), first["x"] - (second["x"] + second["width"]))


def assert_stands_in_the_corner(chip: dict[str, float], tile: dict[str, float], *edges: str) -> None:
    """The chip's border box is CORNER_INSET_PIXELS from each named edge of the tile."""
    gaps = {
        "left": chip["x"] - tile["x"],
        "top": chip["y"] - tile["y"],
        "right": tile["x"] + tile["width"] - chip["x"] - chip["width"],
        "bottom": tile["y"] + tile["height"] - chip["y"] - chip["height"],
    }
    for edge in edges:
        assert gaps[edge] == pytest.approx(CORNER_INSET_PIXELS, abs=TOLERANCE_PIXELS), edge


ONE_ROW_CASES = [
    pytest.param(DESKTOP, True, False, id="desktop"),
    pytest.param(PHONE, True, False, id="phone"),
    pytest.param(DESKTOP, True, True, id="desktop-strip"),
    pytest.param(PHONE, False, False, id="phone-hearing-off"),
]


@pytest.mark.parametrize(("form_factor", "hearing_on", "table_shown"), ONE_ROW_CASES)
def test_the_listen_chip_stands_in_one_row_with_the_see_switch_under_the_hearing_switch(
    call_with_an_agent: tuple[Page, Page, str], stub_skat: StubSkat, hearing_on: bool, table_shown: bool
) -> None:
    """CALL-305, CALL-313 and CALL-314: On a tile wide enough for a whole chip the listen chip is compact and stands in
    one row with the see switch, under the hearing switch where there is one; beside a shown surface it stays one
    row."""
    host, guest, _ = call_with_an_agent
    if table_shown:
        show_a_table(host, guest, stub_skat)
    expect(host.locator(AGENT_LISTEN_SWITCH)).to_be_visible()
    wait_for_chips_to_follow_the_tile_width(host)
    assert box_of(host.locator(AGENT_TILE))["width"] >= WHOLE_CHIP_FITS_FROM_PIXELS
    layout, listen, see = row_measures(host)
    assert listen["width"] + layout["rowColumnGap"] + see["width"] <= layout["contentWidth"] + TOLERANCE_PIXELS
    assert host.locator(AGENT_LISTEN_SWITCH).evaluate(IS_COMPACT)
    expect(host.locator(AGENT_HEARING_SWITCH)).to_have_count(1 if hearing_on else 0)
    above_the_row = (
        margin_box_of(AGENT_HEARING_SWITCH, host)["y"]
        + margin_box_of(AGENT_HEARING_SWITCH, host)["height"]
        + layout["setRowGap"]
        if hearing_on
        else layout["top"]
    )
    assert listen["y"] == pytest.approx(above_the_row, abs=TOLERANCE_PIXELS)
    assert see["y"] == pytest.approx(listen["y"], abs=TOLERANCE_PIXELS)
    assert horizontal_distance(listen, see) == pytest.approx(layout["rowColumnGap"], abs=TOLERANCE_PIXELS)


@pytest.mark.parametrize("form_factor", [pytest.param(REFLOW_PHONE, id="reflow-phone")])
def test_the_switches_of_a_small_tile_stand_compact_in_one_row_at_the_top(
    call_with_an_agent: tuple[Page, Page, str],
    open_person: Callable[..., Page],
    page_errors: list[str],
    form_factor: dict[str, Any],
) -> None:
    """CALL-487, CALL-308: On a tile too small for a labelled chip the sponsor's three switches are compact and stand
    side by side at the tile's top, none overlapping another, and under a coarse pointer each keeps a press area of at
    least 24 by 24 px."""
    host, _guest, invite_link = call_with_an_agent
    join(open_person, invite_link, form_factor, page_errors=page_errors)
    expect(host.locator("#stage .tile")).to_have_count(4)
    expect(host.locator(AGENT_LISTEN_SWITCH)).to_be_visible()
    wait_for_chips_to_follow_the_tile_width(host)
    tile = box_of(host.locator(AGENT_TILE))
    switches = [host.locator(each) for each in (AGENT_HEARING_SWITCH, AGENT_LISTEN_SWITCH, AGENT_SEE_SWITCH)]
    boxes = [box_of(each) for each in switches]
    for switch, box in zip(switches, boxes, strict=True):
        assert switch.evaluate(IS_COMPACT)
        assert lies_inside(box, tile)
        assert box["y"] == pytest.approx(boxes[0]["y"], abs=TOLERANCE_PIXELS)
        assert switch.evaluate(PRESSABLE_SQUARE_SCRIPT, AGENT_TILE) >= MIN_TARGET_PIXELS
    assert boxes[0]["y"] - tile["y"] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
    assert share_area(boxes[0], boxes[1]) == 0
    assert share_area(boxes[1], boxes[2]) == 0


def corner_cases() -> list[Any]:
    viewers = [
        ("sponsor", True, "sponsor-hearing-on"),
        ("sponsor", False, "sponsor-hearing-off"),
        ("guest", True, "guest"),
    ]
    devices = [("phone", PHONE), ("narrow-window", NARROW_WINDOW)]
    return [
        pytest.param(device, hearing_on, viewer, id=f"{device_id}-{viewer_id}")
        for device_id, device in devices
        for viewer, hearing_on, viewer_id in viewers
    ]


@pytest.mark.parametrize(("form_factor", "hearing_on", "viewer"), corner_cases())
def test_each_switch_stands_in_its_corner_of_a_narrow_strip_tile(
    call_with_an_agent: tuple[Page, Page, str], stub_skat: StubSkat, hearing_on: bool, viewer: str
) -> None:
    """CALL-297, CALL-298, CALL-305, CALL-314, CALL-315 and CALL-318: On a narrow strip tile a sponsor's chips are
    compact and stand lower left (listen), upper left (see) and, where the call lets agents hear, lower right
    (hearing), none overlapping; any other viewer's listen chip stands compact, upper left, and its hearing switch
    compact, lower right."""
    host, guest, _ = call_with_an_agent
    show_a_table(host, guest, stub_skat)
    page = host if viewer == "sponsor" else guest
    expect(page.locator(AGENT_LISTEN_SWITCH)).to_be_visible()
    tile = box_of(page.locator(AGENT_TILE))
    assert tile["width"] < WHOLE_CHIP_FITS_FROM_PIXELS
    listen_box = box_of(page.locator(AGENT_LISTEN_SWITCH))
    assert page.locator(AGENT_LISTEN_SWITCH).evaluate(IS_COMPACT)
    see_chips = page.locator(AGENT_SEE_SWITCH)
    hearing_chips = page.locator(AGENT_HEARING_SWITCH)
    if viewer == "guest":
        expect(page.locator(f"{AGENT_TILE} >> role=switch")).to_have_count(2)
        assert_stands_in_the_corner(listen_box, tile, "left", "top")
        assert hearing_chips.evaluate(IS_COMPACT)
        hearing_box = box_of(hearing_chips)
        assert_stands_in_the_corner(hearing_box, tile, "right", "bottom")
        assert share_area(hearing_box, listen_box) == 0
        return
    expect(see_chips).to_have_count(1)
    assert see_chips.evaluate(IS_COMPACT)
    see_box = box_of(page.locator(AGENT_SEE_SWITCH))
    assert_stands_in_the_corner(see_box, tile, "left", "top")
    assert_stands_in_the_corner(listen_box, tile, "left", "bottom")
    assert share_area(listen_box, see_box) == 0
    expect(hearing_chips).to_have_count(1 if hearing_on else 0)
    if not hearing_on:
        return
    assert hearing_chips.evaluate(IS_COMPACT)
    hearing_box = box_of(page.locator(AGENT_HEARING_SWITCH))
    assert_stands_in_the_corner(hearing_box, tile, "right", "bottom")
    assert share_area(hearing_box, listen_box) == 0
    assert share_area(hearing_box, see_box) == 0


@pytest.mark.parametrize("form_factor", [pytest.param(PHONE, id="phone")])
def test_the_ear_mark_on_a_narrow_strip_tile_is_only_the_ear_named_by_its_sentence(
    call_with_an_agent: tuple[Page, Page, str], stub_skat: StubSkat
) -> None:
    """CALL-365, CALL-368, CALL-374: On a strip tile under 97 px wide the ear mark is never hidden and is only its ear,
    whole inside the tile, with the sentence as its name, which for a person's own agent states why it is not heard."""
    host, guest, _ = call_with_an_agent
    show_a_table(host, guest, stub_skat)
    tile = guest.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
    expect(tile).to_have_count(1)
    assert box_of(tile)["width"] < WHOLE_CHIP_FITS_FROM_PIXELS

    mark = ear_mark(tile, "Claude", person_name_on(tile), reason=NO_ACCESS_REASON)

    expect(mark).to_be_visible()
    expect(tile.locator(EAR_MARK_PILL)).to_have_count(0)
    assert lies_inside(box_of(mark), box_of(tile))
