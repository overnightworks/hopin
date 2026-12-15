import json
import re
import struct
import zlib
from typing import TYPE_CHECKING, Any

from playwright.sync_api import Locator, Page, expect

from tests.e2e.support.calls import open_more
from tests.e2e.support.media import MEDIA_FLOWING_TIMEOUT_MILLISECONDS

if TYPE_CHECKING:
    from tests.e2e.stage.stub_skat import StubSkat

FRAME = ".stage-frame"
SURFACE = "#stage .surface"
STRIP_TILES = "#videoGrid .tile"
REMOVE_TABLE = "button.stage-remove"
SHOW_ITEM = "#stageShowBtn-skat"
LINK_FIELD = "#stageLink-skat"
TOASTS = "#toasts"
TABLE_ID = "0123456789abcdef0123456789abcdef"
VIDEO_PLAYING = "(video) => video.videoWidth > 0 && !video.paused"
TAG_VIDEOS = "() => { window.taggedVideos = [...document.querySelectorAll('#videoGrid video')]; }"
VIDEOS_ARE_THE_TAGGED_ONES = """() => {
    const now = [...document.querySelectorAll('#videoGrid video')];
    return now.length === window.taggedVideos.length && now.every((video) => window.taggedVideos.includes(video));
}"""


def table_link(stub: StubSkat, table_id: str = TABLE_ID) -> str:
    return f"{stub.origin}/t/{table_id}"


def show_table(person: Page, link: str) -> None:
    open_more(person).locator(SHOW_ITEM).click()
    person.fill(LINK_FIELD, link)
    person.press(LINK_FIELD, "Enter")


def expect_table_on_stage(person: Page, stub: StubSkat, table_id: str = TABLE_ID) -> None:
    expect(person.locator(FRAME)).to_have_attribute(
        "src", f"{table_link(stub, table_id)}?mode=call", timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS
    )


def expect_no_table(person: Page) -> None:
    expect(person.locator(FRAME)).to_have_count(0)


def hellos_of(person: Page) -> Locator:
    """The stub table's list of the `hello` messages that reached it from the call."""
    return person.frame_locator(FRAME).locator("#hellos")


def answer_every_ready_with_a_barrier(person: Page) -> None:
    """After the call's own answer to a `ready` (if it gives one), send the sender a `barrier`; messages from the
    call to one window arrive in order, so the barrier marks that nothing else is coming for that `ready`."""
    person.evaluate(
        """() => window.addEventListener("message", (event) => {
            if (event.data?.type === "ready") event.source.postMessage("barrier", "*");
        })"""
    )


def report_of(person: Page) -> Locator:
    return person.frame_locator(FRAME).locator("#report")


OTHER_TILE = "#videoGrid .tile:not(.self)"
PLACED = re.compile(r"\bplaced\b")
# The stub table's backdrop, which is opaque everywhere but at its chairs.
BACKDROP_COLOR = (0, 0, 200)
CHAIR_TIMEOUT_MILLISECONDS = MEDIA_FLOWING_TIMEOUT_MILLISECONDS


def chairs_of(person: Page) -> list[dict[str, Any]]:
    """The seats the stub table last posted, in its frame's own coordinates."""
    return json.loads(person.frame_locator(FRAME).locator("#seats").text_content() or "[]")


def expect_placed(tile: Locator) -> None:
    expect(tile).to_have_class(PLACED, timeout=CHAIR_TIMEOUT_MILLISECONDS)


def expect_in_the_strip(tile: Locator) -> None:
    expect(tile).not_to_have_class(PLACED, timeout=CHAIR_TIMEOUT_MILLISECONDS)


TILE_AT_CHAIR = """([tileSelector, frameSelector, box]) => {
    const tile = document.querySelector(tileSelector).getBoundingClientRect();
    const frame = document.querySelector(frameSelector).getBoundingClientRect();
    const near = (a, b) => Math.abs(a - b) <= 2;
    return near(tile.left, frame.left + box.x) && near(tile.top, frame.top + box.y)
        && near(tile.width, box.w) && near(tile.height, box.h);
}"""


def expect_tile_at_chair(person: Page, tile_selector: str, index: int) -> None:
    """The tile lies where chair `index` of the stub table is, as the person's page lays out the frame now."""
    person.wait_for_function(
        TILE_AT_CHAIR, arg=[tile_selector, FRAME, chairs_of(person)[index]["box"]], timeout=CHAIR_TIMEOUT_MILLISECONDS
    )


def expect_last_placed(person: Page, keys: list[str]) -> None:
    """The last `placed` the stub table received names exactly these keys, in this order."""
    message = {"v": 1, "type": "placed", "table": TABLE_ID, "keys": keys}
    suffix = json.dumps(message, separators=(",", ":")) + "]"
    expect(person.frame_locator(FRAME).locator("#placed")).to_have_text(
        re.compile(re.escape(suffix) + "$"), timeout=CHAIR_TIMEOUT_MILLISECONDS
    )


def pixel_at(person: Page, x: float, y: float) -> tuple[int, int, int]:
    """The colour the person sees at a point of the page: a one-pixel screenshot, its first pixel read from the PNG."""
    png = person.screenshot(clip={"x": x, "y": y, "width": 1, "height": 1})
    chunks, offset = {}, 8
    while offset < len(png):
        length, kind = struct.unpack(">I4s", png[offset : offset + 8])
        chunks[kind] = chunks.get(kind, b"") + png[offset + 8 : offset + 8 + length]
        offset += length + 12
    channels = {2: 3, 6: 4}[chunks[b"IHDR"][9]]
    row = zlib.decompress(chunks[b"IDAT"])[1 : 1 + channels]
    return row[0], row[1], row[2]


def _listed_in_the_frame(person: Page, list_id: str) -> list[dict[str, Any]]:
    return json.loads(person.frame_locator(FRAME).locator(list_id).text_content() or "[]")


def states_of(person: Page) -> list[dict[str, Any]]:
    """The `state` messages the stub table received from the call, in order."""
    return _listed_in_the_frame(person, "#states")


def roles_of(person: Page) -> list[dict[str, Any]]:
    """The `role` messages the stub table received from the call, in order."""
    return _listed_in_the_frame(person, "#roles")


def post_from_frame(person: Page, *messages: dict[str, Any]) -> None:
    """The stub table posts these messages to the call, each as `{v: 1, table, ...message}`, in one turn."""
    person.frame_locator(FRAME).locator("body").evaluate(
        "(_, messages) => messages.forEach((message) => window.postToCall(message))", list(messages)
    )
