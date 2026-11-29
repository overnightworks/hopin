from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from hopin.words import text
from tests.e2e.support.calls import open_host, wait_until_in_the_call
from tests.e2e.support.media import MEDIA_FLOWING_TIMEOUT_MILLISECONDS
from tests.e2e.support.people import DESKTOP

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

pytestmark = pytest.mark.live


def test_signed_in_person_starts_a_call_stands_in_it_and_leaves(
    open_person: Callable[..., Page], base_url: str, page_errors: list[str]
) -> None:
    host, _invite_link = open_host(open_person, base_url, page_errors, DESKTOP)
    wait_until_in_the_call(host)
    host.click("#leaveBtn")
    host.click("#leaveYes")

    end_screen = host.locator("[data-screen=end]")
    expect(end_screen.get_by_role("heading", name=text("de", "end.leftTitle"))).to_be_visible(
        timeout=MEDIA_FLOWING_TIMEOUT_MILLISECONDS
    )
