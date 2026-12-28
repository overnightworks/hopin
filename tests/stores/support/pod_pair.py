"""Two `hopin serve` processes with their own ports against one Redis, the way two pods of a deployment run."""

import contextlib
import http.client
import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from logline.testing import parse_lines

from tests.support.game_environment import GAME_ENVIRONMENT
from tests.support.page_build import FIXTURE_DIRECTORY
from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from logline.testing import LogLine

LOCALHOST = "127.0.0.1"
LAUNCHER = Path(__file__).parent / "serve_hopin.py"
SOURCE_DIRECTORY = Path(__file__).parents[3] / "src"
# The cap ends a pod that outlives its test, even when pytest dies without its teardown.
KILL_AFTER_SECONDS = 10
RUN_CAP_SECONDS = 300
START_WAIT_SECONDS = 60
REQUEST_WAIT_SECONDS = 10
DIE_WITH_PYTEST = ["setpriv", "--pdeathsig", "TERM", "timeout", "-k", str(KILL_AFTER_SECONDS), str(RUN_CAP_SECONDS)]


@contextlib.contextmanager
def held_port() -> Iterator[int]:
    """A port that no other pick of a free port gets until the exit. Nothing answers on it until a caller that names
    it listens there with `SO_REUSEADDR` set, as asyncio's servers and `socket.create_server` do."""
    # Linux lets such a listener bind beside a bound socket that never listens, and never picks that socket's port.
    with socket.socket() as holder:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind((LOCALHOST, 0))
        yield holder.getsockname()[1]


@dataclass(frozen=True)
class Pod:
    port: int
    process: subprocess.Popen[bytes]
    log: Path

    def answer(self, path: str, *, method: str = "GET", headers: Mapping[str, str] | None = None) -> tuple[int, bytes]:
        """The status and body of a request from this machine's address, redirects unfollowed."""
        connection = http.client.HTTPConnection(LOCALHOST, self.port, timeout=REQUEST_WAIT_SECONDS)
        try:
            connection.request(method, path, headers={"Host": urlsplit(TEST_PUBLIC_ORIGIN).netloc, **(headers or {})})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def lines_of(self, event: str) -> list[LogLine]:
        """The lines of the event the server wrote, as it wrote them; a line that is no JSON, such as a traceback, is
        skipped."""
        return [line for line in parse_lines(self.log.read_text(), strict=False) if line.get("event") == event]

    def signal_server(self, signal_name: str) -> None:
        """A signal to the server's process, not to the wrapper that caps it."""
        subprocess.run(["pkill", f"-{signal_name}", "-P", str(self.process.pid)], check=True)

    def kill(self) -> None:
        """End the server with no chance to say goodbye."""
        self.signal_server("KILL")
        self.process.wait()

    def status(self, path: str, *, method: str = "GET", headers: Mapping[str, str] | None = None) -> int:
        return self.answer(path, method=method, headers=headers)[0]

    def wait_until_serving(self, health_path: str) -> None:
        def health() -> int | None:
            if self.process.poll() is not None:
                raise RuntimeError(f"hopin serve exited with {self.process.returncode}:\n{self.log_tail()}")
            with contextlib.suppress(OSError):
                return self.status(health_path)
            return None

        try:
            wait_for(health, lambda status: status == http.HTTPStatus.OK, START_WAIT_SECONDS)
        except AssertionError as failure:
            raise RuntimeError(
                f"hopin serve did not answer in {START_WAIT_SECONDS} s ({failure}):\n{self.log_tail()}"
            ) from failure

    def log_tail(self) -> str:
        return self.log.read_text()[-2000:]


def _stop(pod: Pod) -> None:
    pod.process.terminate()
    try:
        pod.process.wait(KILL_AFTER_SECONDS * 2)
    except subprocess.TimeoutExpired:
        pod.process.kill()
        pod.process.wait()


@contextlib.contextmanager
def _running_pod(
    environment: dict[str, str], directory: Path, name: str, launcher_options: Sequence[str] = ()
) -> Iterator[Pod]:
    """`hopin serve` on a port that is held until the server has ended."""
    with held_port() as port:
        log = directory / f"{name}.log"
        process = subprocess.Popen(
            [*DIE_WITH_PYTEST, sys.executable, str(LAUNCHER), str(FIXTURE_DIRECTORY), *launcher_options],
            env={**environment, "HOPIN_HOST": LOCALHOST, "HOPIN_PORT": str(port)},
            stdout=log.open("wb"),
            stderr=subprocess.STDOUT,
        )
        pod = Pod(port, process, log)
        try:
            yield pod
        finally:
            _stop(pod)


def _pod_environment(sign_in_environment: dict[str, str], redis_url: str) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(SOURCE_DIRECTORY),
        **sign_in_environment,
        **GAME_ENVIRONMENT,
        "HOPIN_REDIS_URL": redis_url,
    }


@contextlib.contextmanager
def starting_pod(
    sign_in_environment: dict[str, str],
    redis_url: str,
    directory: Path,
    subscription_wait_seconds: float | None = None,
    name: str = "starting",
) -> Iterator[Pod]:
    """A pod that has been started, whether or not it answers yet; it is stopped on exit. Its log is `<name>.log`.

    `subscription_wait_seconds` replaces production's wait for the first subscription of agents' wakes.
    """
    options = () if subscription_wait_seconds is None else (str(subscription_wait_seconds),)
    with _running_pod(_pod_environment(sign_in_environment, redis_url), directory, name, options) as pod:
        yield pod


@contextlib.contextmanager
def serving_pod_pair(
    sign_in_environment: dict[str, str], redis_url: str, directory: Path, health_path: str
) -> Iterator[tuple[Pod, Pod]]:
    """Both pods answer `health_path` on entry; both are stopped on exit, whatever happens inside."""
    environment = _pod_environment(sign_in_environment, redis_url)
    with ExitStack() as started:
        first, second = (
            started.enter_context(_running_pod(environment, directory, name)) for name in ("first", "second")
        )
        for pod in (first, second):
            pod.wait_until_serving(health_path)
        yield first, second
