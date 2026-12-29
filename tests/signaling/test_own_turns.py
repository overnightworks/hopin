"""The steps that run in turns of their own, and the wait until none of them runs."""

import asyncio
import signal

import pytest

from hopin.signaling.own_turns import OwnTurns
from tests.support.settling import until_every_other_task_is_blocked

pytestmark = pytest.mark.asyncio

STUCK_SECONDS = 5


@pytest.fixture
def a_spinning_loop_fails():
    """Fail a test whose event loop never yields: a timeout on that loop cannot fire, a signal interrupts it."""

    def stuck(_number, _frame):
        raise AssertionError("the event loop never yielded")

    before = signal.signal(signal.SIGALRM, stuck)
    signal.alarm(STUCK_SECONDS)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


async def test_drain_returns_when_a_step_has_ended_and_its_callback_has_not_run(a_spinning_loop_fails):
    turns = OwnTurns()
    failures: list[BaseException] = []
    release = asyncio.Event()
    error = RuntimeError("the step failed")

    async def step() -> None:
        await release.wait()
        raise error

    task = turns.start(step(), failures.append)
    await asyncio.sleep(0)
    release.set()
    # One pass wakes the step and the next ends it; its done callback waits for the one after.
    await asyncio.sleep(0)
    assert task.done()
    assert not failures

    await turns.drain()

    assert failures == [error]


async def test_drain_waits_for_a_step_started_while_it_waits():
    turns = OwnTurns()
    release_first, release_second = asyncio.Event(), asyncio.Event()

    async def step(release: asyncio.Event) -> None:
        await release.wait()

    turns.start(step(release_first), pytest.fail)
    drain = asyncio.create_task(turns.drain())
    await until_every_other_task_is_blocked()
    second = turns.start(step(release_second), pytest.fail)
    release_first.set()
    await until_every_other_task_is_blocked()
    assert not drain.done()

    release_second.set()
    await drain

    assert second.done()


async def test_a_cancelled_drain_leaves_the_steps_running():
    turns = OwnTurns()
    release = asyncio.Event()

    async def step() -> None:
        await release.wait()

    task = turns.start(step(), pytest.fail)
    drain = asyncio.create_task(turns.drain())
    await until_every_other_task_is_blocked()
    drain.cancel()
    with pytest.raises(asyncio.CancelledError):
        await drain

    release.set()
    await task
