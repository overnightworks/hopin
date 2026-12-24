"""An agent's drawn figure on a person's page: the figure every file of it serves and the page clock held over it."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from tests.e2e.support.dialed_agent import AGENT_TILE
from tests.participation.support.figures import figure_url

if TYPE_CHECKING:
    from playwright.sync_api import Page

FIGURE_FILES = Path(__file__).parents[1] / "participation" / "figure_files"
# The figure is figure's conformant synthetic one, with green arms; it passes figure v0.8.0's own checks.
DRAWABLE = (FIGURE_FILES / "drawable.vrm").read_bytes()
DRAWABLE_URL = figure_url("drawable.vrm")
WAIT_FOR_THE_FIGURE_MILLISECONDS = 30_000
# The held page clock advances by a step to each picture.
STEP_MILLISECONDS = 100
CLOCK_LEAD_MILLISECONDS = 5_000


def hold_the_page_clock(person: Page) -> None:
    """The page's clock, and with it the figure's animation, stands until the test advances it."""
    person.clock.pause_at(timedelta(milliseconds=CLOCK_LEAD_MILLISECONDS) + datetime.now(tz=UTC))


def held_once_drawn(person: Page) -> None:
    """Holds the page clock, then waits for the person's tile to show the figure drawn: a figure whose frames run in
    real time ends as too slow when a loaded machine draws every browser's figure at once, and a wait that sees the
    drawn state late finds the figure ended."""
    hold_the_page_clock(person)
    expect(person.locator(AGENT_TILE).locator(".vid")).to_have_attribute(
        "data-figure", "drawn", timeout=WAIT_FOR_THE_FIGURE_MILLISECONDS
    )
