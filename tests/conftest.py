import contextlib
import socket
from contextlib import ExitStack
from contextvars import ContextVar
from functools import partial
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio
from logline.testing import captured, configured
from speech_client.testing import health_offering
from speech_client.wire import HEALTH_PATH, VoiceId

from hopin.config.settings import RealmSettings, ServerSettings
from hopin.main import build_application, main, run_uvicorn, uvicorn_options
from hopin.signaling.call_store import CallStore
from hopin.signaling.handler import SignalingHandler
from hopin.signaling.scheduler import InMemoryDeadlines
from tests.signaling.support.browsers import Link
from tests.support.call_state import call_store_over
from tests.support.dialed_call import serving_dialed_call
from tests.support.game_environment import set_game_environment  # game
from tests.support.in_thread_stores import in_thread_stores
from tests.support.issuer import build_issuer, issuer_calls_at
from tests.support.loopback_origin import Origin
from tests.support.manual_scheduler import ManualScheduler
from tests.support.page_build import fixture_page_build
from tests.support.redis_clock import RedisClock
from tests.support.sign_in_settings import SignInSettings, build_sign_in_settings
from tests.support.signaling_fakes import SocketAccountResolver
from tests.support.speech_origin import health_answer, running_speech_service
from tests.support.stores import single_process_stores

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from logline.testing import LogStream


# The fixtures of the shared-stores harness, offered to every test.
pytest_plugins = [
    "tests.stores.support.postgres_identity",
    "tests.stores.support.real_redis",
    "tests.stores.support.served_pods",
]


fake_speech = pytest.fixture(running_speech_service, name="fake_speech")


@pytest.fixture
def raw_speech_origin():
    """A speech origin that offers every voice and answers with whatever bytes a test scripts, for what the fake speech
    service cannot say: an answer off the wire, a held health read, a held refusal and a speak held before any byte."""
    origin = Origin()
    origin.serve(HEALTH_PATH, health_answer(health_offering(VoiceId)))
    yield origin
    origin.close()


@pytest.fixture
def sign_in_settings(tmp_path: Path) -> Callable[..., SignInSettings]:
    return partial(build_sign_in_settings, tmp_path)


@pytest.fixture
def open_sockets() -> Iterator[ExitStack]:
    """The websockets a test opened, closed when it ends."""
    with ExitStack() as sockets:
        yield sockets


@pytest.fixture
def logging_restored() -> Iterator[None]:
    """A test that runs `hopin.main.main` leaves the process's logging as it found it."""
    with configured("hopin"):
        yield


@pytest.fixture
def serve_refusal(
    sign_in_settings: Callable[..., SignInSettings], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., None]:
    """Asserts `hopin serve` (or another command) refuses in one line naming the setting and never its value."""

    def assert_refused(setting: str, value: str | None, expected_line: str, command: str = "serve") -> None:
        sign_in = sign_in_settings()
        for name, environment_value in sign_in.environment.items():
            monkeypatch.setenv(name, environment_value)
        if value is None:
            monkeypatch.delenv(setting)
        else:
            monkeypatch.setenv(setting, value)

        with pytest.raises(SystemExit) as refusal:
            main([command], issuer_calls=issuer_calls_at(sign_in.settings))

        assert refusal.value.code == 1
        lines = capsys.readouterr().err.splitlines()
        assert len(lines) == 1
        assert expected_line in lines[0]
        assert "sentinel" not in lines[0]

    return assert_refused


@pytest.fixture
def game_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The settings environment a test needs when the game master is part of the build."""
    set_game_environment(monkeypatch)  # game


@pytest.fixture
def start_on_taken_port(sign_in_settings, monkeypatch: pytest.MonkeyPatch) -> Callable[[], SystemExit]:
    """Starts the server on a port another socket holds and returns the exit uvicorn refuses it with."""
    for name, value in sign_in_settings().environment.items():
        monkeypatch.setenv(name, value)

    def start() -> SystemExit:
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            monkeypatch.setenv("HOPIN_HOST", "127.0.0.1")
            monkeypatch.setenv("HOPIN_PORT", str(taken.getsockname()[1]))
            settings = ServerSettings()
            application = build_application(
                settings,
                RealmSettings(),
                fixture_page_build(),
                in_thread_stores(),
                single_process_stores(),
                issuer_calls_at(settings),
            )
            with pytest.raises(SystemExit) as refusal:
                run_uvicorn(application, uvicorn_options(settings))
        return refusal.value

    return start


@pytest.fixture
def call_store(redis_server):
    """The call store of the test's one process."""
    return call_store_over(redis_server)


@pytest.fixture
def room_actions(monkeypatch):
    """Says whether the running task is inside a room's action or was started inside one, for every action taken from
    here on; a test names it before the fixtures that build its call."""
    inside = ContextVar("inside_a_room_action", default=False)
    original = CallStore.action

    @contextlib.asynccontextmanager
    async def marked(store, room_id):
        async with original(store, room_id):
            token = inside.set(True)
            try:
                yield
            finally:
                inside.reset(token)

    monkeypatch.setattr(CallStore, "action", marked)
    return inside


@pytest.fixture
def scheduler():
    return ManualScheduler()


@pytest.fixture
def redis_clock(redis_server, scheduler, monkeypatch):
    """The Redis TIME that moves with the test's scheduler; only a test that names it has one."""
    clock = RedisClock(redis_server, monkeypatch)
    scheduler.redis_clock = clock
    return clock


@pytest.fixture
def deadlines(scheduler):
    return InMemoryDeadlines(scheduler)


@pytest.fixture
def features():
    """The call features the `handler` carries; a test module names its own."""
    return ()


@pytest.fixture
def handler(call_store, scheduler, deadlines, redis_clock, features):
    handler = SignalingHandler(call_store, SocketAccountResolver(), scheduler, deadlines, features)
    redis_clock.take_part(handler)
    return handler


@pytest_asyncio.fixture
async def link(handler):
    link = Link(handler)
    yield link
    await link.close_all()


@pytest.fixture
def dialed_call(sign_in_settings: Callable[..., SignInSettings]):
    """HopIn with participation and a fake issuer, and the means to seat people and call its MCP endpoint."""
    sign_in = sign_in_settings()
    with serving_dialed_call(sign_in, build_issuer(sign_in)) as call:
        yield call


@pytest.fixture
def server_log() -> Iterator[LogStream]:
    """Every line written while the test runs, under the logging `hopin serve` configures, at `LOG_LEVEL=debug`, which
    writes the most."""
    with captured("hopin", level="debug") as lines:
        yield lines
