"""HopIn's render pass: each page once in each further language, at each standard size, checked by design's render pass
with HopIn's own catalog keys. No region is allowed to overflow."""

from typing import TYPE_CHECKING, get_args

import pytest
from design.testing import STANDARD_SIZES, assert_render_pass
from design.words import text as kit_text
from playwright.sync_api import Page, expect

from hopin.config.constants import LOGIN_PATH, NO_ACCESS_PATH
from hopin.config.web_policy import AUTH_CALLBACK_PATH
from hopin.words import LANGUAGES, SOURCE_LANGUAGE, WORDS, Key, text
from tests.e2e.support.calls import call_link_of, leave_the_call, press_through_the_prejoin, record_page_errors

if TYPE_CHECKING:
    from collections.abc import Callable

    from design.testing import Size

    from hopin.words import Language
    from tests.e2e.support.server import RunningServer

pytestmark = pytest.mark.e2e

FURTHER_LANGUAGES: list[Language] = [language for language in LANGUAGES if language != SOURCE_LANGUAGE]
CATALOG_KEYS: tuple[str, ...] = get_args(Key.__value__)
# The elements that show what people named: the senders of chat messages, the names on other people's, agents' and
# shared-screen tiles, and the owner an agent tile names. The chat's own notes and buttons stay compared.
USER_CONTENT: tuple[str, ...] = (".chat-sender", ".tile:not(.self) .name-text", ".tile .sponsor")
FORGED_CALLBACK = f"{AUTH_CALLBACK_PATH}?state=forged&code=x"


def assert_renders_in(person: Page, language: Language) -> None:
    assert_render_pass(person, language=language, keys=CATALOG_KEYS, words=WORDS, user_content=USER_CONTENT)


@pytest.mark.parametrize("language", FURTHER_LANGUAGES)
@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: str(size["width"]))
@pytest.mark.parametrize(
    ("path", "status", "kit_key"),
    [
        pytest.param(LOGIN_PATH, 200, "signIn.loggedOut", id="signed-out"),
        pytest.param(FORGED_CALLBACK, 403, "signIn.tryAgain", id="login-failed"),
        pytest.param(NO_ACCESS_PATH, 200, "signIn.noAccess", id="no-access"),
    ],
)
def test_each_sign_in_page_renders_in_the_language_the_browser_asks_for(
    open_person: Callable[..., Page],
    e2e_server: RunningServer,
    page_errors: list[str],
    size: Size,
    language: Language,
    path: str,
    status: int,
    kit_key: str,
) -> None:
    person = record_page_errors(open_person(signed_in=False, locale=language, viewport=size), page_errors)

    response = person.goto(f"{e2e_server.base_url}{path}")

    assert response is not None
    assert response.status == status
    expect(person.locator("body")).to_contain_text(kit_text(language, kit_key))
    assert_renders_in(person, language)


@pytest.mark.parametrize("language", FURTHER_LANGUAGES)
@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: str(size["width"]))
def test_the_home_prejoin_call_and_end_screens_render_in_the_language_the_browser_asks_for(
    open_person: Callable[..., Page],
    base_url: str,
    page_errors: list[str],
    size: Size,
    language: Language,
) -> None:
    person = record_page_errors(open_person(locale=language, viewport=size), page_errors)

    person.goto(f"{base_url}/")
    expect(person.locator("#homeStartBtn")).to_have_text(text(language, "home.startButton"))
    assert_renders_in(person, language)

    person.click("#homeStartBtn")
    expect(person.locator("[data-screen=prejoin]")).to_be_visible()
    assert_renders_in(person, language)

    press_through_the_prejoin(person)
    call_link_of(person)
    expect(person.locator("[data-screen=call]")).to_be_visible()
    assert_renders_in(person, language)

    leave_the_call(person, as_host=True)
    assert_renders_in(person, language)
