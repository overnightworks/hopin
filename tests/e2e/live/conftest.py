from typing import TYPE_CHECKING, Any

import pytest

from tests.e2e.support.media import FAKE_MEDIA_BROWSER_ARGS, MEDIA_PERMISSIONS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from playwright.sync_api import Browser, BrowserContext, Page


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("live", "journeys against a deployed origin")
    group.addoption("--origin", help="the deployed origin the journeys run against, without a trailing slash")
    group.addoption("--storage-state", help="a Playwright storage state holding the signed-in person's cookies")


@pytest.fixture(scope="session")
def base_url(pytestconfig: pytest.Config) -> str:
    origin = pytestconfig.getoption("--origin")
    if not origin:
        pytest.fail("a live journey needs --origin")
    return str(origin)


@pytest.fixture(scope="session")
def storage_state_path(pytestconfig: pytest.Config) -> str:
    path = pytestconfig.getoption("--storage-state")
    if not path:
        pytest.fail("a live journey needs --storage-state")
    return str(path)


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict[str, Any]) -> dict[str, Any]:
    # The fake devices stand in for the camera and microphone the operator's PC may lack; no certificate error is
    # waived, since a deployed origin with a bad certificate is a failure.
    return {**browser_type_launch_args, "args": FAKE_MEDIA_BROWSER_ARGS}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    return {**browser_context_args, "permissions": MEDIA_PERMISSIONS, "ignore_https_errors": False, "locale": "de-DE"}


@pytest.fixture
def open_person(
    browser: Browser, browser_context_args: dict[str, Any], storage_state_path: str
) -> Iterator[Callable[..., Page]]:
    """Opens a page of the person the storage state signs in, with the e2e suite's opener's shape."""
    contexts: list[BrowserContext] = []

    def open_page(**device_options: Any) -> Page:
        context = browser.new_context(**{**browser_context_args, "storage_state": storage_state_path, **device_options})
        contexts.append(context)
        return context.new_page()

    yield open_page
    for context in contexts:
        context.close()
