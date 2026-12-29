"""The hold on a page's clock, which `page.clock.install()` opens to the test."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page

# The browser refuses a pause in its past, so the pause lies this far ahead of the test's own time.
PAUSE_LEAD = timedelta(seconds=5)


def hold_the_page_clock(person: Page) -> None:
    """The page's clock, and with it every timer and animation frame, stands until the test advances it."""
    person.clock.pause_at(datetime.now(tz=UTC) + PAUSE_LEAD)
