from typing import TYPE_CHECKING

import pytest

from hopin.stage.feature import StageFeature
from tests.e2e.stage.stub_skat import StubSkat, running_stub_skat
from tests.e2e.support.server import RunningServer, loopback_sign_in, running_hopin

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(scope="session")
def stub_skat(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StubSkat]:
    with running_stub_skat(tmp_path_factory.mktemp("stub-skat-tls")) as stub:
        yield stub


@pytest.fixture(scope="session")
def skat_server(stub_skat: StubSkat, tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningServer]:
    """HopIn with Skat and participation wired into its calls, so a call may hold an agent; the stub serves tables."""
    with running_hopin(
        loopback_sign_in(tmp_path_factory.mktemp("skat-sign-in")),
        tmp_path_factory.mktemp("skat-tls"),
        StageFeature((stub_skat.app,)),
        participation=True,
    ) as server:
        yield server


@pytest.fixture(scope="session")
def skat_hearing_server(stub_skat: StubSkat, tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningServer]:
    """`skat_server` with the setting that lets agents hear on."""
    with running_hopin(
        loopback_sign_in(tmp_path_factory.mktemp("skat-hearing-sign-in")),
        tmp_path_factory.mktemp("skat-hearing-tls"),
        StageFeature((stub_skat.app,)),
        participation=True,
        hears=True,
    ) as server:
        yield server


@pytest.fixture
def hearing_on() -> bool:
    """Whether the call lets agents hear."""
    return False


@pytest.fixture
def e2e_server(hearing_on: bool, request: pytest.FixtureRequest) -> RunningServer:
    """The server a test runs against, started only when a test asks for it."""
    return request.getfixturevalue("skat_hearing_server" if hearing_on else "skat_server")


@pytest.fixture(autouse=True)
def no_chairs_left_behind(stub_skat: StubSkat) -> Iterator[None]:
    """The stub seats nobody at a table unless a test says so, and takes every seating back when it ends."""
    yield
    stub_skat.keys_by_table.clear()
