from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import Page, expect

from hopin.words import text
from tests.e2e.stage.stage_page import (
    BACKDROP_COLOR,
    FRAME,
    OTHER_TILE,
    REMOVE_TABLE,
    TABLE_ID,
    TAG_VIDEOS,
    VIDEO_PLAYING,
    VIDEOS_ARE_THE_TAGGED_ONES,
    chairs_of,
    expect_in_the_strip,
    expect_last_placed,
    expect_no_table,
    expect_placed,
    expect_table_on_stage,
    expect_tile_at_chair,
    pixel_at,
    show_table,
    table_link,
)
from tests.e2e.support.calls import join_by_link, open_call, wait_until_in_the_call
from tests.e2e.support.dialed_agent import (
    EAR_MARK_PILL,
    EAR_MARKS,
    OWN_TILE,
    box_of,
    ear_mark,
    offset_in,
    person_name_on,
    share_area,
)
from tests.e2e.support.media import (
    MEDIA_FLOWING_TIMEOUT_MILLISECONDS,
    SCREEN_TILE,
    share_the_screen,
    wait_for_peer_count,
)
from tests.e2e.support.people import DESKTOP, FORM_FACTORS
from tests.support.sign_in_settings import TEST_ISSUER

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.stage.stub_skat import StubSkat
    from tests.e2e.support.dialed_agent import Agent
    from tests.e2e.support.server import RunningServer
    from tests.support.signed_in import SignedInMember

    SeatedCall = Callable[..., tuple[Page, Page, str, list[str]]]

pytestmark = pytest.mark.e2e

PLACED_OTHER = f"{OTHER_TILE}.placed"
UNPLACED_OTHER = f"{OTHER_TILE}:not(.placed)"
MUTE_MARK = ".name .muted"
ROUND_CHAIR = "50%"
RECT_CHAIR = "16px"
# What the placed tile shows in place of its video, so that the pixel under a chair names the layer it comes from.
TILE_LAYER_COLOR = (255, 0, 255)
# A constructed sheet, because the page's policy refuses a style element.
PAINT_TILE_LAYER = """(rules) => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(rules);
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
}"""
TILE_LAYER_RULES = f"""{OWN_TILE} {{ background: rgb{TILE_LAYER_COLOR} !important; }}
{OWN_TILE} > * {{ visibility: hidden !important; }}"""
# The stub page's own controls and reports lie over its chairs on a phone; the backdrop is all that is left to see.
HIDE_STUB_CONTENT = """(body) => body.querySelectorAll(":scope > :not(#backdrop)").forEach((element) => {
    element.style.visibility = "hidden";
})"""
# A plate the app's page draws across a chair's lower edge, over the tile.
PLATE_COLOR = (255, 128, 0)
PLATE_HEIGHT = 24
DRAW_PLATE = """(body, [box, height, color]) => {
    const plate = document.createElement("div");
    plate.id = "plate";
    plate.style.cssText = `position: fixed; left: ${box.x + box.w / 4}px; top: ${box.y + box.h - height / 2}px; ` +
        `width: ${box.w / 2}px; height: ${height}px; background: rgb(${color.join(",")});`;
    body.append(plate);
}"""
ELEMENT_AT_POINT = "([x, y]) => document.elementFromPoint(x, y)?.tagName"


@pytest.fixture
def seated_call(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    stub_skat: StubSkat,
    page_errors: list[str],
    member_of: Callable[[Page], SignedInMember],
) -> SeatedCall:
    """Opens a call of two, seats both at the stub table's first two chairs (host, then guest), shows the table on
    both stages and answers the host, the guest, the invite link and the two person keys."""

    def seat(form_factor: dict[str, Any]) -> tuple[Page, Page, str, list[str]]:
        host, guest, invite_link = open_call(open_person, e2e_server.base_url, page_errors, form_factor)
        accounts = [member_of(person).account.id for person in (host, guest)]
        keys = stub_skat.seat_keys(TABLE_ID, TEST_ISSUER, *accounts)
        show_table(host, table_link(stub_skat))
        for person in (host, guest):
            expect_table_on_stage(person, stub_skat)
        return host, guest, invite_link, keys

    return seat


def radius_of(tile: Any) -> str:
    return tile.evaluate("(element) => getComputedStyle(element).borderTopLeftRadius")


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_each_players_tile_sits_in_its_chair_with_the_chairs_shape_and_a_bystander_stays_in_the_strip(
    seated_call: SeatedCall, open_person: Callable[..., Page], form_factor: dict[str, Any]
) -> None:
    """ST-24, ST-27."""
    host, guest, invite_link, keys = seated_call(form_factor)
    bystander = open_person(**form_factor)
    join_by_link(bystander, invite_link)
    wait_for_peer_count(host, 2)
    wait_for_peer_count(guest, 2)

    for person, own_chair, other_chair in ((host, 0, 1), (guest, 1, 0)):
        expect_placed(person.locator(OWN_TILE))
        expect_placed(person.locator(PLACED_OTHER))
        expect_tile_at_chair(person, OWN_TILE, own_chair)
        expect_tile_at_chair(person, PLACED_OTHER, other_chair)
        radii = {0: ROUND_CHAIR, 1: RECT_CHAIR}
        assert [radius_of(person.locator(OWN_TILE)), radius_of(person.locator(PLACED_OTHER))] == [
            radii[own_chair],
            radii[other_chair],
        ]
        expect(person.locator(UNPLACED_OTHER)).to_have_count(1)
        frame = person.locator(FRAME).bounding_box()
        bystander_tile = person.locator(UNPLACED_OTHER).bounding_box()
        assert frame is not None
        assert bystander_tile is not None
        assert bystander_tile["y"] + bystander_tile["height"] <= frame["y"], "the bystander's tile is not in the strip"
        chair = chairs_of(person)[own_chair]["box"]
        point = [frame["x"] + chair["x"] + chair["w"] / 2, frame["y"] + chair["y"] + chair["h"] / 2]
        assert person.evaluate(ELEMENT_AT_POINT, point) == "IFRAME", "a tap on a chair misses the app's page"
    expect_last_placed(host, keys)
    expect_last_placed(guest, keys)
    expect_in_the_strip(bystander.locator(OWN_TILE))


@pytest.mark.parametrize("color_scheme", ["light", "dark"])
@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_video_shows_through_the_chairs_cut_out_and_nowhere_else_in_either_theme(
    seated_call: SeatedCall, form_factor: dict[str, Any], color_scheme: str
) -> None:
    """ST-24, ST-26."""
    host, _guest, _invite_link, _keys = seated_call({**form_factor, "color_scheme": color_scheme})
    expect_placed(host.locator(OWN_TILE))
    expect_tile_at_chair(host, OWN_TILE, 0)
    host.evaluate(PAINT_TILE_LAYER, TILE_LAYER_RULES)
    host.frame_locator(FRAME).locator("body").evaluate(HIDE_STUB_CONTENT)
    frame = host.locator(FRAME).bounding_box()
    assert frame is not None
    chair = chairs_of(host)[0]["box"]
    between = chairs_of(host)[1]["box"]

    through_a_chair = pixel_at(host, frame["x"] + chair["x"] + chair["w"] / 2, frame["y"] + chair["y"] + chair["h"] / 2)
    behind_the_backdrop = pixel_at(
        host, frame["x"] + (chair["x"] + chair["w"] + between["x"]) / 2, frame["y"] + chair["y"] + 4
    )

    assert behind_the_backdrop == BACKDROP_COLOR
    assert through_a_chair == TILE_LAYER_COLOR


def test_a_key_the_next_seats_drops_a_new_hello_and_a_detach_put_the_tile_back_without_restarting_its_video(
    seated_call: SeatedCall, e2e_server: RunningServer, stub_skat: StubSkat, member_of: Callable[[Page], SignedInMember]
) -> None:
    """ST-23, ST-25."""
    host, guest, _invite_link, keys = seated_call(DESKTOP)
    expect_placed(host.locator(PLACED_OTHER))
    host.evaluate(TAG_VIDEOS)
    accounts = [member_of(person).account.id for person in (host, guest)]
    post_seats = host.frame_locator(FRAME).locator("#post-seats")
    greet_again = host.frame_locator(FRAME).locator("#again")

    stub_skat.seat_keys(TABLE_ID, TEST_ISSUER, accounts[0])
    post_seats.click()
    expect_in_the_strip(host.locator(OTHER_TILE))
    expect_placed(host.locator(OWN_TILE))

    stub_skat.seat_keys(TABLE_ID, TEST_ISSUER, *accounts)
    post_seats.click()
    expect_placed(host.locator(OTHER_TILE))

    del stub_skat.keys_by_table[TABLE_ID]
    greet_again.click()
    expect_in_the_strip(host.locator(OTHER_TILE))
    expect_in_the_strip(host.locator(OWN_TILE))

    stub_skat.keys_by_table[TABLE_ID] = keys
    greet_again.click()
    expect_placed(host.locator(OTHER_TILE))
    host.click(REMOVE_TABLE)
    expect_no_table(host)
    expect_in_the_strip(host.locator(OTHER_TILE))
    expect_in_the_strip(host.locator(OWN_TILE))

    assert host.evaluate(VIDEOS_ARE_THE_TAGGED_ONES)
    assert host.eval_on_selector(f"{OTHER_TILE} video", VIDEO_PLAYING)


def test_placed_names_the_keys_after_a_seat_with_a_listed_key_joins_and_after_a_placed_seat_leaves(
    seated_call: SeatedCall,
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    stub_skat: StubSkat,
    member_of: Callable[[Page], SignedInMember],
) -> None:
    """ST-27."""
    host, guest, invite_link, keys = seated_call(DESKTOP)
    expect_last_placed(host, keys)
    late = open_person(**DESKTOP, username="late")
    accounts = [member_of(person).account.id for person in (host, guest)]
    everyone = stub_skat.seat_keys(TABLE_ID, TEST_ISSUER, *accounts, member_of(late).account.id)

    join_by_link(late, invite_link)
    wait_until_in_the_call(late)
    host.frame_locator(FRAME).locator("#post-seats").click()
    expect_last_placed(host, everyone)

    late.click("#leaveBtn")

    expect_last_placed(host, keys)


def test_a_chair_tile_shows_the_mute_mark_and_the_camera_off_state_and_no_name(
    seated_call: SeatedCall,
) -> None:
    """CALL-233."""
    host, guest, _invite_link, _keys = seated_call(DESKTOP)
    for tile in (host.locator(OWN_TILE), host.locator(PLACED_OTHER)):
        expect_placed(tile)
        expect(tile.locator(".name")).not_to_be_visible()

    guest.click("#muteBtn")
    guest.click("#videoBtn")
    host.click("#muteBtn")

    other = host.locator(PLACED_OTHER)
    expect(other.locator(MUTE_MARK)).to_be_visible(timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)
    expect(other.locator(".name-text")).not_to_be_visible()
    expect(other.locator(".vid.off:not(.hidden)")).to_be_visible(timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)
    expect(host.locator(OWN_TILE).locator(MUTE_MARK)).to_be_visible()
    expect(host.locator(OWN_TILE).locator(".name")).to_have_text("", use_inner_text=True)


CHAIR_INSET_FRACTION = 0.12


@pytest.mark.parametrize("hearing_on", [pytest.param(True, id="hearing-on")])
def test_at_a_chair_the_ear_mark_is_only_the_ear_top_left_apart_from_the_mute_mark_and_a_tap_on_it_reaches_the_table(
    seated_call: SeatedCall, agent_of: Callable[[Page], Agent]
) -> None:
    """CALL-366, CALL-368, CALL-374, ST-26: A chair tile shows the agent's ear mark as only its ear in its top left
    corner, clear of the mute mark in the other corner, and a tap on the mark reaches the app's page; a person's own
    agent's mark carries the no-access reason from the dial-in."""
    host, guest, _invite_link, _keys = seated_call(DESKTOP)
    agent_of(host).dial_in("Claude")
    host.click("#muteBtn")
    tile = guest.locator(PLACED_OTHER)
    expect(tile.locator(MUTE_MARK)).to_be_visible(timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)

    mark = ear_mark(tile, "Claude", person_name_on(tile), reason=text("de", "tile.notHearingNoAccess"))

    expect(mark).to_be_visible()
    expect(tile.locator(EAR_MARK_PILL)).to_have_count(0)
    across, down = offset_in(mark, tile)
    assert (across, down) == pytest.approx(
        (box_of(tile)["width"] * CHAIR_INSET_FRACTION, box_of(tile)["height"] * CHAIR_INSET_FRACTION), abs=2
    )
    assert share_area(box_of(mark), box_of(tile.locator(MUTE_MARK))) == 0
    centre = [box_of(mark)["x"] + box_of(mark)["width"] / 2, box_of(mark)["y"] + box_of(mark)["height"] / 2]
    assert guest.evaluate(ELEMENT_AT_POINT, centre) == "IFRAME"
    expect(host.locator(OWN_TILE).locator(EAR_MARKS)).to_have_count(1)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_chair_tile_whose_camera_is_off_stays_under_what_the_apps_page_draws_at_the_chair(
    seated_call: SeatedCall, form_factor: dict[str, Any]
) -> None:
    """CALL-233."""
    host, guest, _invite_link, _keys = seated_call(form_factor)
    guest.click("#videoBtn")
    expect(host.locator(PLACED_OTHER).locator(".vid.off:not(.hidden)")).to_be_visible(
        timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS
    )
    chair = chairs_of(host)[1]["box"]
    stub_body = host.frame_locator(FRAME).locator("body")
    stub_body.evaluate(HIDE_STUB_CONTENT)
    stub_body.evaluate(DRAW_PLATE, [chair, PLATE_HEIGHT, PLATE_COLOR])
    frame = host.locator(FRAME).bounding_box()
    assert frame is not None

    on_the_plate = pixel_at(host, frame["x"] + chair["x"] + chair["w"] / 2, frame["y"] + chair["y"] + chair["h"] - 6)

    assert on_the_plate == PLATE_COLOR


def test_a_screen_share_splitting_the_stage_leaves_each_tile_at_its_chair(seated_call: SeatedCall) -> None:
    """ST-28."""
    host, guest, _invite_link, _keys = seated_call(DESKTOP)
    expect_placed(host.locator(PLACED_OTHER))
    expect_tile_at_chair(host, OWN_TILE, 0)
    expect_tile_at_chair(host, PLACED_OTHER, 1)

    share_the_screen(guest)
    expect(host.locator(SCREEN_TILE)).to_have_count(1, timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)

    expect_tile_at_chair(host, OWN_TILE, 0)
    expect_tile_at_chair(host, PLACED_OTHER, 1)
