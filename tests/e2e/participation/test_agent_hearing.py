import re
from typing import TYPE_CHECKING, Any

import pytest
from design.words import text as kit_text
from playwright.sync_api import Locator, Page, expect

from hopin.words import text
from tests.e2e.support.calls import join, open_call, open_host, wait_until_in_the_call
from tests.e2e.support.dialed_agent import (
    AGENT_HEARING_SWITCH,
    AGENT_TILE,
    CHIP_INSET_PIXELS,
    EAR_MARKS,
    OWN_TILE,
    PERSON_TILE,
    TOLERANCE_PIXELS,
    assert_the_pill_is_whole_and_clear_of_the_chips,
    box_of,
    ear_mark,
    lies_inside,
    offset_in,
    person_name_on,
)
from tests.e2e.support.media import (
    MEDIA_FLOWING_TIMEOUT_MILLISECONDS,
    RECORD_PEER_CONNECTIONS,
    SCREEN_TILE,
    SHARE_THE_SCREEN_FROM_A_CANVAS,
    share_the_screen,
    wait_for_peer_count,
)
from tests.e2e.support.page_assertions import boxes_overlap
from tests.e2e.support.people import DESKTOP, FORM_FACTORS, PHONE

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.e2e.support.dialed_agent import Agent
    from tests.e2e.support.participation_scene import Scene
    from tests.e2e.support.server import RunningServer

pytestmark = [pytest.mark.e2e, pytest.mark.speaking]

SWITCH = AGENT_HEARING_SWITCH
SWITCH_NAME = kit_text("de", "hearing.agentMayHearMe")
DIALING_PERSON = 2
COMPACT_CHIP_MAXIMUM_WIDTH_PIXELS = 40
# A tile's width is measured after its first paint, and until then its chip is the compact one.
CHIP_WIDTH_SETTLED_SCRIPT = "([chip, maximum, compact]) => (chip.getBoundingClientRect().width <= maximum) === compact"
MINIMUM_NON_TEXT_CONTRAST = 3
CHANNELS = re.compile(r"[\d.]+")
# Each word of the reason lies on one line, so no word is cut in two.
WORDS_ON_ONE_LINE = """
(reason) => {
    const text = reason.firstChild;
    return [...text.data.matchAll(/\\S+/g)].every((word) => {
        const range = document.createRange();
        range.setStart(text, word.index);
        range.setEnd(text, word.index + word[0].length);
        return range.getClientRects().length === 1;
    });
}
"""
STYLE_COLORS = """
(chip) => {
    const track = chip.querySelector(':scope > [aria-hidden="true"]');
    const stage = getComputedStyle(document.getElementById("stage"));
    return [
        getComputedStyle(track).backgroundColor,
        getComputedStyle(chip).backgroundColor,
        stage.getPropertyValue("--stage"),
    ];
}
"""


def luminance(rgb: tuple[float, ...]) -> float:
    linear = [
        scaled / 12.92 if scaled <= 0.03928 else ((scaled + 0.055) / 1.055) ** 2.4
        for scaled in (channel / 255 for channel in rgb)
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: tuple[float, ...], second: tuple[float, ...]) -> float:
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def color_of(text: str) -> tuple[float, ...]:
    """The channels of a computed `rgb()`, `rgba()` or `#rrggbb` color; a color with an alpha keeps it last."""
    text = text.strip()
    if text.startswith("#"):
        return tuple(float(int(text[index : index + 2], 16)) for index in (1, 3, 5))
    return tuple(float(channel) for channel in CHANNELS.findall(text))


def over(front: tuple[float, ...], back: tuple[float, ...]) -> tuple[float, ...]:
    *rgb, alpha = front
    return tuple(alpha * channel + (1 - alpha) * behind for channel, behind in zip(rgb, back, strict=True))


def dial_in_by_the_third_person(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
    *scripts: str,
    muted: bool = False,
) -> tuple[Page, Page, Page]:
    """The third person's agent dials in; `muted` mutes the third person first, so no hop is ever opened."""
    host, guest, invite_link = open_call(open_person, e2e_server.base_url, page_errors, form_factor)
    sponsor = join(open_person, invite_link, form_factor, (RECORD_PEER_CONNECTIONS, *scripts), page_errors)
    wait_for_peer_count(sponsor, 2)
    if muted:
        sponsor.click("#muteBtn")
    agent_of(sponsor).dial_in(AGENT_NAME)
    return host, guest, sponsor


def wait_for_the_chip_to_settle(sponsor: Page, switch: Locator, *, chip_is_compact: bool) -> None:
    sponsor.wait_for_function(
        CHIP_WIDTH_SETTLED_SCRIPT, arg=[switch.element_handle(), COMPACT_CHIP_MAXIMUM_WIDTH_PIXELS, chip_is_compact]
    )


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
@pytest.mark.parametrize(
    "viewer",
    [pytest.param(0, id="the_host"), pytest.param(1, id="the_guest"), pytest.param(2, id="the_dialing_person")],
)
def test_every_person_sees_the_switch_where_the_picture_puts_it_and_only_the_dialing_person_sees_it_on(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
    viewer: int,
) -> None:
    """CALL-284, CALL-295, CALL-296: Every person sees the switch at the picture's place on the agent's tile, on only
    for the person whose agent it is."""
    page = dial_in_by_the_third_person(open_person, e2e_server, page_errors, agent_of, form_factor)[viewer]

    switch = page.get_by_role("switch", name=SWITCH_NAME)
    expect(switch).to_have_attribute("aria-checked", "true" if viewer == DIALING_PERSON else "false")
    tile_box = box_of(page.locator(AGENT_TILE))
    switch_box = box_of(switch)
    assert switch_box["x"] - tile_box["x"] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
    assert switch_box["y"] - tile_box["y"] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
    assert (
        switch_box["x"] + switch_box["width"]
        <= tile_box["x"] + tile_box["width"] - CHIP_INSET_PIXELS + TOLERANCE_PIXELS
    )
    assert_the_pill_is_whole_and_clear_of_the_chips(page, (SWITCH,), word_shown=False)


def test_a_press_is_answered_by_the_servers_record_which_the_switch_shows(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-285: A press asks the server; the switch shows the answer, both ways."""
    _host, _guest, sponsor = dial_in_by_the_third_person(open_person, e2e_server, page_errors, agent_of, DESKTOP)
    switch = sponsor.locator(SWITCH)

    switch.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "true")


@pytest.mark.parametrize(
    ("form_factor", "chip_is_compact"),
    [pytest.param(DESKTOP, False, id="desktop"), pytest.param(PHONE, True, id="phone")],
)
def test_the_hearing_chip_is_compact_on_a_phone_and_toggles_under_its_full_name_beside_the_whole_agent_name(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
    chip_is_compact: bool,
) -> None:
    """CALL-385: Where the chip's label would not fit the tile, the chip is its compact form under the same accessible
    name, it still toggles, and the caption shows the agent's whole name."""
    _host, _guest, sponsor = dial_in_by_the_third_person(open_person, e2e_server, page_errors, agent_of, form_factor)
    switch = sponsor.get_by_role("switch", name=kit_text("de", "hearing.hearSwitchName", agent=AGENT_NAME), exact=True)

    expect(switch).to_have_attribute("aria-checked", "true")
    wait_for_the_chip_to_settle(sponsor, switch, chip_is_compact=chip_is_compact)
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    wait_for_the_chip_to_settle(sponsor, switch, chip_is_compact=chip_is_compact)
    caption = sponsor.locator(AGENT_TILE).locator(".name-text")
    expect(caption).to_have_text(AGENT_NAME)
    assert caption.evaluate("(element) => element.scrollWidth <= element.clientWidth")


def test_every_person_sees_the_switch_and_only_the_member_who_added_the_agent_sees_it_on(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-284, CALL-295: The switch starts on for the member who added the agent and off for its owner and the
    host."""
    scene = scene_of(DESKTOP)

    scene.member_adds_and_the_agent_accepts()

    for person, checked in ((scene.owner, "false"), (scene.host, "false"), (scene.member, "true")):
        expect(person.locator(AGENT_TILE)).to_have_count(1)
        expect(person.locator(SWITCH)).to_have_attribute("aria-checked", checked)


def test_the_switch_stands_out_from_the_glass_over_a_dark_video(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-295: The switch's on state has at least 3:1 non-text contrast against its glass over a dark video, in the
    light theme too, where the app's own accent is dark."""
    _host, _guest, sponsor = dial_in_by_the_third_person(
        open_person, e2e_server, page_errors, agent_of, {**DESKTOP, "color_scheme": "light"}
    )
    expect(sponsor.locator(SWITCH)).to_have_attribute("aria-checked", "true")

    track, glass, stage = (color_of(text) for text in sponsor.locator(SWITCH).evaluate(STYLE_COLORS))

    assert contrast(track[:3], over(glass, stage)[:3]) >= MINIMUM_NON_TEXT_CONTRAST


AGENT_NAME = "Claude"
NO_ACCESS_REASON = text("de", "tile.notHearingNoAccess")


def the_ear_mark_on_the_heard_persons_tile(person: Page, agent_name: str, *, reason: str | None = None) -> Locator:
    """The ear mark of the agent on the one tile of another person that carries one, which `person` sees."""
    tile = person.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
    expect(tile).to_have_count(1)
    return ear_mark(tile, agent_name, person_name_on(tile), reason=reason)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_everyone_sees_the_ear_mark_on_the_heard_persons_tile_and_the_sponsor_on_their_own(
    scene_of: Callable[..., Scene],
    form_factor: dict[str, Any],
) -> None:
    """CALL-359, CALL-361, CALL-364: Every seat sees the agent's ear mark with its name on the tile of the person it
    hears, at the tile's top left, the heard person on their own tile as "hears you", and no agent's tile carries
    one."""
    scene = scene_of(form_factor, owner_adds=True)
    scene.member_adds_and_the_agent_accepts()
    name = scene.agent.name

    own = ear_mark(scene.owner.locator(OWN_TILE), name)
    expect(own).to_be_visible()
    assert offset_in(own, scene.owner.locator(OWN_TILE)) == pytest.approx(
        (CHIP_INSET_PIXELS,) * 2, abs=TOLERANCE_PIXELS
    )
    for other in (scene.host, scene.member):
        mark = the_ear_mark_on_the_heard_persons_tile(other, name)
        expect(mark).to_be_visible()
        tile = other.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
        assert offset_in(mark, tile)[0] == pytest.approx(CHIP_INSET_PIXELS, abs=TOLERANCE_PIXELS)
        expect(other.locator(OWN_TILE).locator(EAR_MARKS)).to_have_count(0)
    for person in scene.everyone:
        expect(person.locator(f"{AGENT_TILE} {EAR_MARKS}")).to_have_count(0)
        expect(person.locator(f"#stage {EAR_MARKS}")).to_have_count(1)


@pytest.mark.parametrize(
    ("form_factor", "agent_names", "icon_is_beside", "only_the_ear", "ears_wrap"),
    [
        pytest.param(PHONE, (AGENT_NAME,), False, False, False, id="phone"),
        # Two tiles side by side in this window are just wide enough for the reason's longest word, and one pixel
        # narrower in the next, which shows only the ear.
        pytest.param(
            {"viewport": {"width": 322, "height": 800}}, (AGENT_NAME,), False, False, False, id="narrowest-words"
        ),
        pytest.param(
            {"viewport": {"width": 320, "height": 800}}, (AGENT_NAME,), True, True, False, id="narrower-than-the-word"
        ),
        # Four tiles in this window are narrow enough that the longest reason would reach the icon beside it.
        pytest.param({"viewport": {"width": 700, "height": 600}}, (AGENT_NAME,), True, False, False, id="desktop"),
        # Four tiles in this window are too short for the reason between the icon and the name pill.
        pytest.param({"viewport": {"width": 667, "height": 375}}, (AGENT_NAME,), True, True, False, id="short-window"),
        # Stacked in a column, the ears of several marks would reach the name pill of a tile this short.
        pytest.param(
            {"viewport": {"width": 667, "height": 375}},
            (AGENT_NAME, "Mozart"),
            True,
            True,
            False,
            id="short-window-two-agents",
        ),
        # Six tiles on a folded phone's cover screen are too narrow for three ears in one row beside the icon.
        pytest.param(
            {"viewport": {"width": 280, "height": 653}, "is_mobile": True, "has_touch": True},
            (AGENT_NAME, "Mozart", "Haydn"),
            True,
            True,
            True,
            id="cover-screen-three-agents",
        ),
        # Six tiles in this window are wide, and too short for three reasons above the name pill.
        pytest.param(
            {"viewport": {"width": 1024, "height": 500}},
            (AGENT_NAME, "Mozart", "Haydn"),
            True,
            True,
            False,
            id="wide-short-window-three-agents",
        ),
    ],
)
def test_the_ear_mark_shares_no_area_with_the_quality_icon_or_the_name_pill(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
    form_factor: dict[str, Any],
    agent_names: tuple[str, ...],
    icon_is_beside: bool,
    only_the_ear: bool,
    ears_wrap: bool,
) -> None:
    """CALL-363, CALL-365, CALL-452, CALL-453, CALL-454, CALL-455, CALL-457: Each ear mark with its longest
    not-hearing reason, the connection-quality icon and the name pill of the same tile share no area and show whole;
    the mark stands beside the icon where the tile is wide, else below it, and is only its ear beside the icon where
    the tile is too short or too narrow for that, the ears wrapping where the width ends."""
    host, guest, sponsor = dial_in_by_the_third_person(
        open_person, e2e_server, page_errors, agent_of, form_factor, muted=True
    )
    # Each further mark on the heard person's tile is another person's agent, which they let hear them and its adder
    # does not.
    for adder, agent_name in zip((guest, host), agent_names[1:], strict=False):
        agent_of(adder).dial_in(agent_name)
        switch_name = kit_text("de", "hearing.hearSwitchName", agent=agent_name)
        for person in (adder, sponsor):
            person.get_by_role("switch", name=switch_name, exact=True).click()
    marks = [the_ear_mark_on_the_heard_persons_tile(host, name, reason=NO_ACCESS_REASON) for name in agent_names]
    tile = host.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
    column, icon, name = tile.locator(EAR_MARKS), tile.locator(".connection-quality"), tile.locator(".name")
    mark = marks[0]
    reason = mark.locator(".reason")
    for each in marks:
        expect(each).to_be_visible()
    expect(reason).to_have_count(0 if only_the_ear else 1)
    expect(icon).to_be_visible()

    assert not boxes_overlap(column, icon)
    assert not boxes_overlap(column, name)
    # The column's box holds its width even where the ears run past it, so each ear is judged by its own.
    assert not any(boxes_overlap(each, icon) for each in marks)
    assert (box_of(marks[-1])["y"] > box_of(marks[0])["y"]) == ears_wrap
    tile_box, column_box, icon_box = box_of(tile), box_of(column), box_of(icon)
    assert lies_inside(column_box, tile_box)
    assert all(lies_inside(box_of(each), tile_box) for each in marks)
    assert lies_inside(icon_box, tile_box)
    assert all(lies_inside(box_of(bar), icon_box) for bar in icon.locator(".quality-bar").all())
    if not only_the_ear:
        assert reason.evaluate(WORDS_ON_ONE_LINE)
    assert (column_box["y"] < icon_box["y"] + icon_box["height"]) == icon_is_beside
    if icon_is_beside:
        assert offset_in(mark, tile) == pytest.approx((CHIP_INSET_PIXELS,) * 2, abs=TOLERANCE_PIXELS)


def test_a_screen_share_of_the_heard_person_carries_no_ear_mark(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-364: The screen the heard person shares is a tile of its own, and it carries no mark, while the person's
    own tile keeps theirs."""
    host, guest, sponsor = dial_in_by_the_third_person(
        open_person, e2e_server, page_errors, agent_of, DESKTOP, SHARE_THE_SCREEN_FROM_A_CANVAS
    )

    share_the_screen(sponsor)

    for other in (host, guest):
        expect(other.locator(SCREEN_TILE)).to_have_count(1, timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)
        expect(other.locator(f"{SCREEN_TILE} {EAR_MARKS}")).to_have_count(0)
        expect(other.locator(f"#stage {EAR_MARKS}")).to_have_count(1)


def test_a_strip_tile_too_short_for_the_reason_shows_only_the_ear(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-365, CALL-455: Beside a shared screen a strip tile too short for the column with the reason shows only
    the ear, whole inside the tile."""
    host, _guest, sponsor = dial_in_by_the_third_person(
        open_person,
        e2e_server,
        page_errors,
        agent_of,
        {"viewport": {"width": 844, "height": 390}},
        SHARE_THE_SCREEN_FROM_A_CANVAS,
        muted=True,
    )

    share_the_screen(sponsor)

    expect(host.locator(SCREEN_TILE)).to_have_count(1, timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS)
    mark = the_ear_mark_on_the_heard_persons_tile(host, AGENT_NAME, reason=NO_ACCESS_REASON)
    expect(mark).to_be_visible()
    tile = host.locator(f"{PERSON_TILE}:has({EAR_MARKS})")
    expect(mark.locator(".reason")).to_have_count(0)
    assert lies_inside(box_of(mark), box_of(tile))


def test_the_ear_mark_stays_with_the_microphone_muted_and_leaves_and_returns_with_the_switch(
    scene_of: Callable[..., Scene],
) -> None:
    """CALL-360, CALL-362: A muted microphone keeps the mark in every seat; the switch off takes it from every seat at
    once and the switch on brings it back."""
    scene = scene_of(DESKTOP, owner_adds=True)
    scene.member_adds_and_the_agent_accepts()
    name = scene.agent.name
    marks = [ear_mark(scene.owner.locator(OWN_TILE), name)]
    marks += [the_ear_mark_on_the_heard_persons_tile(other, name) for other in (scene.host, scene.member)]

    scene.owner.keyboard.press("Escape")  # the adder's more menu is still open over the mute button
    scene.owner.click("#muteBtn")
    expect(scene.host.locator(f"{PERSON_TILE} .muted:not(.hidden)")).to_have_count(1)
    for mark in marks:
        expect(mark).to_be_visible()

    scene.owner.locator(SWITCH).click()
    for person in scene.everyone:
        expect(person.locator(f"#stage {EAR_MARKS}")).to_have_count(0)

    scene.owner.locator(SWITCH).click()
    for person in scene.everyone:
        expect(person.locator(f"#stage {EAR_MARKS}")).to_have_count(1)


def test_a_person_who_joins_later_sees_the_ear_mark(scene_of: Callable[..., Scene]) -> None:
    """CALL-361: A seat that joins after the agent was told the heard seats sees the mark on the heard person's tile."""
    scene = scene_of(DESKTOP, owner_adds=True)
    scene.member_adds_and_the_agent_accepts()
    late = scene.person_joins_late()
    wait_until_in_the_call(late)

    expect(the_ear_mark_on_the_heard_persons_tile(late, scene.agent.name)).to_be_visible()


def test_a_persons_own_agent_shows_not_hearing_from_its_dial_in_in_every_seat_and_on_its_sponsors_switch(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-368, CALL-370, CALL-374: A seat only a person's own agent hears shows the not-hearing look with the
    no-access reason from the dial-in on, on every mark and on the sponsor's switch. The sponsor's microphone is muted
    first, so no hop is ever opened: the look is the derived state, not a refused hop's."""
    host, guest, sponsor = dial_in_by_the_third_person(
        open_person, e2e_server, page_errors, agent_of, DESKTOP, muted=True
    )

    own = ear_mark(sponsor.locator(OWN_TILE), AGENT_NAME, reason=NO_ACCESS_REASON)
    expect(own).to_be_visible()
    for other in (host, guest):
        expect(the_ear_mark_on_the_heard_persons_tile(other, AGENT_NAME, reason=NO_ACCESS_REASON)).to_be_visible()
    switch = sponsor.locator(SWITCH)
    expect(switch).to_have_attribute("aria-checked", "true")
    expect(switch).to_have_accessible_description(kit_text("de", "hearing.switchNotHearing", reason=NO_ACCESS_REASON))


def test_the_own_tile_as_picture_in_picture_shows_no_ear_mark(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-364: On a phone where the sponsor is alone with the agent the own tile is the picture-in-picture window,
    and it carries no mark."""
    host, _invite_link = open_host(open_person, e2e_server.base_url, page_errors, PHONE)

    agent_of(host).dial_in(AGENT_NAME)

    expect(host.locator(AGENT_TILE)).to_have_count(1)
    expect(host.locator("#stage")).to_have_attribute("data-count", "2")
    marks = host.locator(OWN_TILE).locator(EAR_MARKS)
    expect(marks).to_have_count(1)
    expect(marks).to_be_hidden()


def test_on_a_phone_the_status_badge_leaves_the_agent_tiles_hearing_switch_clear_and_reachable(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    agent_of: Callable[[Page], Agent],
) -> None:
    """CALL-429: Where the agent tile fills a phone's stage, the call status badge and the hearing switch do not
    overlap, and the switch takes a press."""
    host, _invite_link = open_host(open_person, e2e_server.base_url, page_errors, PHONE)

    agent_of(host).dial_in(AGENT_NAME)

    expect(host.locator("#stage")).to_have_attribute("data-count", "2")
    switch = host.locator(SWITCH)
    expect(switch).to_be_visible()
    assert not boxes_overlap(host.locator("#status"), switch)
    switch.click(trial=True)
