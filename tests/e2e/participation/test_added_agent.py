import re
import secrets
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest
from agents.member import LISTEN_ALLOWANCE_SECONDS, StandingState
from design.words import text as kit_text
from playwright.sync_api import Page, expect

from hopin.words import text
from tests.e2e.support.calls import join_by_link, open_more, press_through_the_prejoin, record_page_errors
from tests.e2e.support.dialed_agent import (
    AGENT_NAME,
    AGENT_TILE,
    OWNER_SUBJECT,
    OWNER_USERNAME,
    OwnAccountAgent,
    send_away_button,
)
from tests.e2e.support.media import share_the_screen
from tests.e2e.support.participation_scene import INVITATION_WAKE_SECONDS
from tests.e2e.support.people import (
    DESKTOP,
    FORM_FACTORS,
    LARGE_DESKTOP,
    NARROW_PHONE,
    NARROW_SHORT_LANDSCAPE,
    NARROWER_SHORT_WINDOW,
    NARROWEST_PHONE,
    NARROWEST_SHORT_PHONE,
    PHONE,
    PHONE_LANDSCAPE,
    SHORT_PHONE,
    SHORT_PHONE_LANDSCAPE,
    SHORTEST_PHONE,
    SMALL_PHONE_LANDSCAPE,
    WIDE_LOW_TILES,
)
from tests.support.issuer import grant_groups

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests.e2e.support.participation_scene import Scene
    from tests.e2e.support.server import RunningServer

pytestmark = pytest.mark.e2e

LEAVE = "#leaveBtn"
END_SCREEN = "[data-screen=end]"
QUIET_SECONDS = 2
LAPSE_WITHIN_MILLISECONDS = (LISTEN_ALLOWANCE_SECONDS + 10) * 1000

# Whether the tile holds the name, the AI mark and the keep period.
CAPTION_STAYS_IN_THE_TILE = """(tile) => {
    const outer = tile.getBoundingClientRect();
    return [".name-text", ".ai-badge", ".keeps"].every((part) => {
        const box = tile.querySelector(part).getBoundingClientRect();
        return box.width > 1 && box.left >= outer.left && box.right <= outer.right
            && box.top >= outer.top && box.bottom <= outer.bottom;
    });
}"""

# Whether the caption shows all it holds; on a tile lower than the height named below, its end is cut.
CAPTION_IS_WHOLE = """(tile) => {
    const caption = tile.querySelector(".name");
    return caption.scrollHeight <= caption.clientHeight;
}"""
WHOLE_CAPTION_FROM_PIXELS = 120

# Whether the period leaves the name free, and the caption leaves the avatar and state dots free.
KEEPS_CLEAR_OF_THE_NAME_AND_STATE = """(tile) => {
    const box = (part) => tile.querySelector(part).getBoundingClientRect();
    const apart = (a, b) => a.left >= b.right || a.right <= b.left || a.top >= b.bottom || a.bottom <= b.top;
    const keeps = box(".keeps");
    return apart(keeps, box(".name-text"))
        && [".av", ".agent-activity"].every((part) => apart(box(".name"), box(part)));
}"""

# The parts of the tile's caption, avatar and state dots that one of its switches lies over, once the tile has settled.
SWITCHED_OVER = """(tile) => {
    const switches = [...tile.querySelectorAll(".hear-set [role=switch]")].map((each) => each.getBoundingClientRect());
    const under = (box) => switches.some((over) => over.left < box.right && box.left < over.right
        && over.top < box.bottom && box.top < over.bottom);
    return [".name-text", ".ai-badge", ".keeps", ".sponsor", ".turn-state", ".av", ".agent-activity"].filter((part) => {
        const box = tile.querySelector(part)?.getBoundingClientRect();
        return box !== undefined && box.width > 0 && under(box);
    });
}"""
NO_SWITCH_OVER_THE_NAME_AND_MARK = (
    f'(tile) => ({SWITCHED_OVER})(tile).every((part) => ![".name-text", ".ai-badge", ".keeps"].includes(part))'
)

# Whether the agent's avatar stands where a tile without a keep period has it.
AVATAR_IS_CENTRED = """(tile) => {
    const middle = (box) => box.top + box.height / 2;
    const avatar = tile.querySelector(".av").getBoundingClientRect();
    return Math.abs(middle(avatar) - middle(tile.getBoundingClientRect())) < 1;
}"""

# Whether the avatar lies whole in the tile, in the middle of its width.
AVATAR_STANDS_WHOLE_IN_THE_MIDDLE = """(tile) => {
    const outer = tile.getBoundingClientRect();
    const avatar = tile.querySelector(".av").getBoundingClientRect();
    return avatar.left >= outer.left && avatar.right <= outer.right
        && Math.abs((avatar.left + avatar.right) / 2 - (outer.left + outer.right) / 2) < 1;
}"""

# A tile measures itself after its first paint and places its switches then, a small one with this class.
ONE_ROW_OF_CHIPS = re.compile(r"\bchips-in-a-row\b")
SETTLE_TIMEOUT_MILLISECONDS = 5_000

# The kit shows an outcome for a few seconds before the row changes; the wait is a generous bound, not its duration.
OUTCOME_LAPSE_TIMEOUT_MILLISECONDS = 15_000


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_member_adds_the_owners_agent_its_tile_shows_the_name_and_the_mark_and_the_host_sends_it_away(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]
) -> None:
    """CALL-51: A holder of the owner's callers group adds the owner's agent; it shows with its name, the AI mark and
    its sponsor, and the host sends it away from its here row in More."""
    scene = scene_of(form_factor)

    scene.member_adds_and_the_agent_accepts()

    for person in scene.everyone:
        tile = person.locator(AGENT_TILE)
        expect(tile).to_have_count(1)
        expect(tile.locator(".name")).to_contain_text(scene.agent.name)
        expect(tile.locator(".ai-badge")).to_be_visible()
        expect(tile.locator(".sponsor")).to_have_text(OWNER_USERNAME)
    assert [standing.state for standing in scene.agent.standings()] == [StandingState.ACTIVE]

    open_more(scene.host)
    send_away_button(scene.host, scene.agent.name).click()

    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(0)
    assert scene.agent.standings() == ()


@pytest.mark.parametrize(
    "form_factor",
    [
        *FORM_FACTORS,
        pytest.param(SHORT_PHONE, id="low_tiles"),
        pytest.param(SHORTEST_PHONE, id="lowest_tiles"),
        pytest.param(SMALL_PHONE_LANDSCAPE, id="very_low_tiles"),
    ],
)
@pytest.mark.parametrize("keep_days", [30, None], ids=["named", "not_named"])
def test_call_486_the_tile_says_the_keep_period_the_accept_named_beside_the_mark_and_none_it_did_not(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any], keep_days: int | None
) -> None:
    """CALL-486: Every seat reads the named keep period beside the AI mark, clear of the agent's name, avatar and state
    dots, and one that joins later has it too. An accept that names none shows none."""
    scene = scene_of(form_factor)

    scene.member_adds_and_the_agent_accepts(keep_days=keep_days)

    sentence = None if keep_days is None else kit_text("de", "aiMark.keeps", count=keep_days)
    for person in scene.everyone:
        tile = person.locator(AGENT_TILE)
        expect(tile).to_have_count(1)
        if sentence is None:
            expect(tile.locator(".keeps")).to_have_count(0)
        else:
            expect(tile.locator(".keeps")).to_have_text(sentence)
            assert tile.evaluate(CAPTION_STAYS_IN_THE_TILE)
            assert tile.evaluate(KEEPS_CLEAR_OF_THE_NAME_AND_STATE)
    if sentence is not None:
        later = scene.person_joins_late().locator(AGENT_TILE)
        expect(later.locator(".keeps")).to_have_text(sentence)


@pytest.mark.speaking
@pytest.mark.parametrize(
    "form_factor",
    [
        pytest.param(NARROW_PHONE, id="narrow_phone"),
        pytest.param(PHONE, id="phone"),
        pytest.param(PHONE_LANDSCAPE, id="phone_landscape"),
        pytest.param(SHORT_PHONE_LANDSCAPE, id="short_phone_landscape"),
        pytest.param(SHORT_PHONE, id="low_tiles"),
        pytest.param(NARROWEST_PHONE, id="narrowest_phone"),
        pytest.param(NARROWEST_SHORT_PHONE, id="narrowest_low_tiles"),
        pytest.param(NARROWER_SHORT_WINDOW, id="name_without_room_for_the_mark"),
    ],
)
@pytest.mark.parametrize("stopped", ["budget_spent", None], ids=["stated", "unstated"])
@pytest.mark.parametrize("keep_days", [30, None], ids=["named", "not_named"])
def test_call_487_no_switch_lies_over_the_caption_or_the_symbol_of_a_small_tile(
    scene_of: Callable[..., Scene],
    form_factor: dict[str, Any],
    second_own_account_agent: OwnAccountAgent,
    stopped: str | None,
    keep_days: int | None,
) -> None:
    """CALL-487: With every switch a seat has, with a stated turn state and without one, the name, the AI mark, a named
    keep period, the sponsor, the state and the agent's symbol with its dots are all free, on the sponsor's seat and on
    the others."""
    scene = scene_of(form_factor, owner_adds=True)
    for agent in (scene.agent, second_own_account_agent):
        scene.member_adds_and_accepts(agent, keep_days=keep_days)
        if stopped is not None:
            agent.state_turn(stopped=stopped)

    for person in scene.everyone:
        tiles = person.locator(AGENT_TILE)
        expect(tiles).to_have_count(2)
        for tile in tiles.all():
            expect(tile.locator(".keeps")).to_be_visible(visible=keep_days is not None)
            expect(tile.locator(".turn-state")).to_be_visible(visible=stopped is not None)
            expect(tile.locator(".hear-set [role=switch]")).to_have_count(3 if person is scene.owner else 2)
            expect(tile).to_have_class(ONE_ROW_OF_CHIPS)
            assert tile.evaluate(SWITCHED_OVER) == []
            if tile.evaluate("(tile) => tile.clientHeight") >= WHOLE_CAPTION_FROM_PIXELS:
                assert tile.evaluate(CAPTION_IS_WHOLE)


def test_call_487_a_narrow_very_low_tile_holds_the_name_the_mark_and_the_keep_period_clear_of_its_switches(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-486, CALL-487: A tile this low has no room for the whole caption; the name, the AI mark and the keep period
    are inside it and no switch lies over them."""
    scene = scene_of(NARROW_SHORT_LANDSCAPE)

    scene.member_adds_and_the_agent_accepts(keep_days=30)

    for person in scene.everyone:
        tile = person.locator(AGENT_TILE)
        expect(tile.locator(".keeps")).to_have_text(kit_text("de", "aiMark.keeps", count=30))
        assert tile.evaluate(CAPTION_STAYS_IN_THE_TILE)
        handle = tile.element_handle()
        assert handle is not None
        person.wait_for_function(NO_SWITCH_OVER_THE_NAME_AND_MARK, arg=handle, timeout=SETTLE_TIMEOUT_MILLISECONDS)


@pytest.mark.speaking
def test_call_487_a_large_tile_that_names_a_keep_period_keeps_its_symbol_centred_and_clear_of_its_switches(
    scene_of: Callable[..., Scene], second_own_account_agent: OwnAccountAgent
) -> None:
    """CALL-486, CALL-487: A large tile has room for the caption with a keep period, so its symbol stays where a tile
    without one has it, with no switch over it, on the sponsor's seat and on the others."""
    scene = scene_of(LARGE_DESKTOP, owner_adds=True)
    for agent in (scene.agent, second_own_account_agent):
        scene.member_adds_and_accepts(agent, keep_days=30)

    for person in scene.everyone:
        tiles = person.locator(AGENT_TILE)
        expect(tiles).to_have_count(2)
        for tile in tiles.all():
            expect(tile.locator(".keeps")).to_be_visible()
            expect(tile.locator(".hear-set [role=switch]")).to_have_count(3 if person is scene.owner else 2)
            expect(tile).not_to_have_class(ONE_ROW_OF_CHIPS)
            assert tile.evaluate(AVATAR_IS_CENTRED)
            assert tile.evaluate(SWITCHED_OVER) == []


@pytest.mark.speaking
def test_call_486_a_wide_low_tile_that_names_a_keep_period_keeps_its_whole_symbol_in_the_middle(
    scene_of: Callable[..., Scene], second_own_account_agent: OwnAccountAgent
) -> None:
    """CALL-486, CALL-487: A wide low tile shows its chips in one row and has room for its symbol in its middle."""
    scene = scene_of(WIDE_LOW_TILES, owner_adds=True)
    for agent in (scene.agent, second_own_account_agent):
        scene.member_adds_and_accepts(agent, keep_days=30)

    for person in scene.everyone:
        tiles = person.locator(AGENT_TILE)
        expect(tiles).to_have_count(2)
        for tile in tiles.all():
            expect(tile.locator(".keeps")).to_be_visible()
            expect(tile).to_have_class(ONE_ROW_OF_CHIPS)
            assert tile.evaluate(AVATAR_STANDS_WHOLE_IN_THE_MIDDLE)


def test_call_486_a_tile_of_a_strip_draws_no_mark_and_holds_the_keep_period_in_its_title(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-486."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts(keep_days=30)
    tile = scene.member.locator(AGENT_TILE)
    expect(tile).not_to_have_attribute("title", re.compile(""))

    share_the_screen(scene.host)

    expect(tile).to_have_attribute("title", kit_text("de", "aiMark.keeps", count=30))
    expect(tile.locator(".keeps")).to_be_hidden()
    assert tile.evaluate(AVATAR_IS_CENTRED)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_the_offer_of_an_agent_speaks_the_kits_german_and_fits_the_page(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]
) -> None:
    """CALL-51: An agent's offer in More reads in the kit's German and does not overflow the page."""
    scene = scene_of(form_factor)
    scene.agent_listens()

    open_more(scene.member)

    offer = scene.offer_of_agent(scene.member)
    expect(offer.get_by_role("button")).to_have_accessible_name(
        kit_text("de", "agent.callLabel", name=scene.agent.name)
    )
    assert scene.member.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_a_listen_that_ends_without_a_next_one_drops_the_offer_of_the_seat_that_showed_it(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-51: An agent's offer ends once its last listen on the standing has ended and its allowance has passed."""
    scene = scene_of(DESKTOP)
    scene.agent_listens()
    open_more(scene.member)
    expect(scene.offer_of_agent(scene.member)).to_have_count(1)

    scene.agent.stop_listening()

    expect(scene.offer_of_agent(scene.member)).to_have_count(0, timeout=LAPSE_WITHIN_MILLISECONDS)


def test_another_agents_stream_is_not_woken_by_this_agents_invitation(
    scene_of: Callable[[dict[str, Any]], Scene], e2e_server: RunningServer
) -> None:
    """The stream of an agent of another owner stays asleep while this agent's invitation wakes this agent."""
    scene = scene_of(DESKTOP)
    bystander = OwnAccountAgent(e2e_server, "subject-another-owner", f"{AGENT_NAME}-{secrets.token_hex(3)}")
    try:
        bystander.listen()

        scene.member_adds_and_the_agent_accepts()

        assert not bystander.woken_within(QUIET_SECONDS)
        assert bystander.tools_notices() == 0
    finally:
        bystander.close()


def test_the_agent_leaves_when_its_owner_leaves_for_good(scene_of: Callable[[dict[str, Any]], Scene]) -> None:
    """CALL-51: The agent leaves with its owner's seat."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts()
    expect(scene.host.locator(AGENT_TILE)).to_have_count(1)

    scene.owner.click(LEAVE)

    for person in (scene.host, scene.member):
        expect(person.locator(AGENT_TILE)).to_have_count(0)
    assert scene.agent.standings() == ()


def test_an_agent_that_declines_as_busy_shows_the_busy_row_to_its_caller_and_not_to_the_owner(
    scene_of: Callable[[dict[str, Any]], Scene],
) -> None:
    """CALL-274, CALL-279: A decline ends the invitation at once and only the person who made it sees the kit's busy
    row; the owner's row offers the call."""
    scene = scene_of(DESKTOP)
    scene.member_adds(scene.agent)
    open_more(scene.owner)

    scene.agent.decline_busy(scene.agent.invitation_within(INVITATION_WAKE_SECONDS))

    expect(scene.offer_of_agent(scene.member)).to_contain_text(kit_text("de", "agent.busy"))
    expect(scene.offer_of_agent(scene.member).get_by_role("button")).to_have_count(0)
    owners_row = scene.offer_of_agent(scene.owner)
    expect(owners_row.get_by_role("button")).to_have_count(1)
    expect(owners_row).not_to_contain_text(kit_text("de", "agent.busy"))
    assert scene.agent.standings() == ()


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_an_invitation_whose_owner_left_before_the_agent_joined_shows_the_adder_the_owner_away_row(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]
) -> None:
    """CALL-281: An invitation whose owner leaves before the agent joins ends at once; the seat that made it sees the
    kit's owner-away row of that agent, and once the owner is back the row shows the call key."""
    scene = scene_of(form_factor)
    scene.member_adds(scene.agent)
    scene.owner.click(LEAVE)

    expect(scene.offer_of_agent(scene.member)).to_contain_text(kit_text("de", "agent.ownerAbsent"))
    scene.owner.locator(END_SCREEN).get_by_role("button", name=text("de", "end.rejoinButton")).click()
    press_through_the_prejoin(scene.owner)

    expect(scene.offer_of_agent(scene.member).get_by_role("button")).to_have_count(
        1, timeout=OUTCOME_LAPSE_TIMEOUT_MILLISECONDS
    )
    expect(scene.offer_of_agent(scene.member)).not_to_contain_text(kit_text("de", "agent.ownerAbsent"))
    assert scene.agent.standings() == ()


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_an_owner_away_row_of_an_agent_that_is_not_listed_goes_when_its_outcome_has_run_out(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]
) -> None:
    """CALL-280: After the kit's outcome has run out, the row of an agent the seat is not called again with shows no
    call key; the row goes."""
    scene = scene_of(form_factor)
    scene.member_adds(scene.agent)
    scene.owner.click(LEAVE)
    expect(scene.offer_of_agent(scene.member)).to_contain_text(kit_text("de", "agent.ownerAbsent"))

    expect(scene.offer_of_agent(scene.member)).to_have_count(0, timeout=OUTCOME_LAPSE_TIMEOUT_MILLISECONDS)


def test_a_member_in_no_callers_group_is_offered_no_add(
    scene_of: Callable[[dict[str, Any]], Scene], open_person: Callable[..., Page], page_errors: list[str]
) -> None:
    """CALL-51: A seat in no callers group shows no add, where the seat of the owner's callers group shows it."""
    scene = scene_of(DESKTOP)
    outsider = record_page_errors(open_person(**DESKTOP), page_errors)
    join_by_link(outsider, scene.link)

    scene.agent_listens()

    open_more(scene.member)
    expect(scene.offer_of_agent(scene.member)).to_have_count(1)
    open_more(outsider)
    expect(scene.offers_on(outsider)).to_have_count(0)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_refusal_after_the_callers_right_was_revoked_shows_alone_and_leaves_when_more_is_closed(
    scene_of: Callable[[dict[str, Any]], Scene],
    e2e_server: RunningServer,
    member_of: Callable[[Page], Any],
    form_factor: dict[str, Any],
) -> None:
    """CALL-330: A refused add on an empty list shows alone and leaves when the person closes More."""
    scene = scene_of(form_factor)
    scene.agent_listens()
    open_more(scene.member)
    # The offer shows once the read of the member's groups answered; a revocation before that read leaves no offer.
    expect(scene.offer_of_agent(scene.member)).to_have_count(1)
    grant_groups(e2e_server.issuer, member_of(scene.member).account.id, ())

    scene.offer_of_agent(scene.member).get_by_role("button").click()

    expect(scene.member.get_by_role("alert")).to_be_visible()
    expect(scene.offers_on(scene.member)).to_have_count(0)
    expect(scene.member.get_by_text(kit_text("de", "agent.empty"))).to_have_count(0)

    scene.member.keyboard.press("Escape")
    open_more(scene.member)
    expect(scene.member.get_by_role("alert")).to_have_count(0)
    expect(scene.offers_on(scene.member)).to_have_count(0)


def test_a_press_while_the_groups_cannot_be_read_keeps_the_row_for_the_next_press(
    scene_of: Callable[[dict[str, Any]], Scene], e2e_server: RunningServer
) -> None:
    """CALL-485, CALL-450: A call and a send-away refused while the groups cannot be read leave their row, which works
    once they can."""
    scene = scene_of(DESKTOP)
    scene.agent_listens()
    open_more(scene.member)
    call = scene.offer_of_agent(scene.member).get_by_role("button")
    expect(call).to_have_count(1)
    try_again = kit_text("de", "agent.tryAgain")

    with groups_unreadable(e2e_server):
        call.click()
        expect(scene.member.get_by_role("alert")).to_contain_text(try_again)
        expect(call).to_have_count(1)
    call.click()
    scene.agent.accept(scene.agent.invitation_within(INVITATION_WAKE_SECONDS))

    send_away = send_away_button(scene.member, scene.agent.name)
    expect(send_away).to_have_count(1)
    with groups_unreadable(e2e_server):
        send_away.click()
        expect(scene.member.get_by_role("alert")).to_contain_text(try_again)
        expect(send_away).to_have_count(1)
    send_away.click()

    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(0)


def test_a_refusal_leaves_when_the_offers_change_after_it(
    scene_of: Callable[[dict[str, Any]], Scene], e2e_server: RunningServer
) -> None:
    """CALL-342: A refused add stays until the person calls again, closes "Mehr" or an offers frame follows it."""
    scene = scene_of(DESKTOP)
    scene.agent_listens()
    open_more(scene.member)
    expect(scene.offer_of_agent(scene.member)).to_have_count(1)
    with groups_unreadable(e2e_server):
        scene.offer_of_agent(scene.member).get_by_role("button").click()
        expect(scene.member.get_by_role("alert")).to_be_visible()
    second = OwnAccountAgent(e2e_server, OWNER_SUBJECT, f"{AGENT_NAME}-{secrets.token_hex(3)}")
    try:
        second.listen()

        expect(scene.offers_on(scene.member).filter(has_text=second.name)).to_have_count(1)
        expect(scene.member.get_by_role("alert")).to_have_count(0)
    finally:
        second.close()


@contextmanager
def groups_unreadable(server: RunningServer) -> Iterator[None]:
    """Every read of a person's groups fails inside the block: the issuer has ended their sign-in sessions."""
    held_refresh_tokens = dict(server.issuer.refresh_tokens)
    server.issuer.end_sso_session()
    try:
        yield
    finally:
        server.issuer.refresh_tokens.update(held_refresh_tokens)


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_member_sends_the_owners_agent_away_and_an_outsider_sees_the_tile_and_no_here_row(
    scene_of: Callable[[dict[str, Any]], Scene], form_factor: dict[str, Any]
) -> None:
    """CALL-84, CALL-73: A holder of the owner's callers group sees the owner's agent as here in More and sends it
    away; a person outside the group sees its tile and no here row; the page does not overflow."""
    scene = scene_of(form_factor)
    scene.member_adds_and_the_agent_accepts()
    scene.member.keyboard.press("Escape")
    outsider = scene.person_joins_late()
    expect(outsider.locator(AGENT_TILE)).to_have_count(1)

    open_more(scene.member)
    expect(send_away_button(scene.member, scene.agent.name)).to_have_count(1)
    expect(scene.offers_on(outsider)).to_have_count(0)
    assert scene.member.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    send_away_button(scene.member, scene.agent.name).click()

    for person in (*scene.everyone, outsider):
        expect(person.locator(AGENT_TILE)).to_have_count(0)
    assert scene.agent.standings() == ()


@pytest.mark.parametrize("form_factor", FORM_FACTORS)
def test_a_member_whose_group_was_revoked_is_refused_above_the_rows_and_the_row_goes(
    scene_of: Callable[[dict[str, Any]], Scene],
    e2e_server: RunningServer,
    member_of: Callable[[Page], Any],
    form_factor: dict[str, Any],
) -> None:
    """CALL-350, CALL-356: A member whose right was revoked after the display still sees the here row;
    the press is refused with
    the kit's not-allowed sentence above the rows and no toast, the agent stays and the row goes with the next offers
    frame."""
    scene = scene_of(form_factor)
    scene.member_adds_and_the_agent_accepts()
    open_more(scene.member)
    send_away = send_away_button(scene.member, scene.agent.name)
    expect(send_away).to_have_count(1)
    grant_groups(e2e_server.issuer, member_of(scene.member).account.id, ())

    send_away.click()

    expect(scene.member.get_by_role("alert")).to_contain_text(kit_text("de", "agent.notAllowed"))
    expect(send_away).to_have_count(0)
    expect(scene.member.locator("#toasts")).to_be_empty()
    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(1)
    assert [standing.state for standing in scene.agent.standings()] == [StandingState.ACTIVE]
    assert scene.member.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_the_owner_sends_its_agent_away(scene_of: Callable[[dict[str, Any]], Scene]) -> None:
    """CALL-84: The owner, who holds no callers group, sends its agent away from its own seat."""
    scene = scene_of(DESKTOP)
    scene.member_adds_and_the_agent_accepts()

    open_more(scene.owner)
    send_away_button(scene.owner, scene.agent.name).click()

    for person in scene.everyone:
        expect(person.locator(AGENT_TILE)).to_have_count(0)
    assert scene.agent.standings() == ()
