"""Waiting until the event loop has nothing left to run, for a test about a step that nothing announces: that it
happened, or that it did not."""

import asyncio

from tests.support.manual_scheduler import ARRIVAL_CAP_SECONDS


async def until_every_other_task_is_blocked():
    """Wait until no other task can run without something from outside: the test, a timer or a thread.

    Every task step and every future's wake-up is scheduled through the loop's `call_soon`, and what was scheduled
    before this task yields runs before it goes on. So a turn of the loop in which nothing else was scheduled leaves
    nothing to run. A task that keeps yielding is never blocked, and the wait fails.
    """
    loop = asyncio.get_running_loop()
    call_soon = loop.call_soon
    scheduled = 0

    def counted(callback, *args, context=None):
        nonlocal scheduled
        scheduled += 1
        return call_soon(callback, *args, context=context)

    loop.call_soon = counted
    try:
        async with asyncio.timeout(ARRIVAL_CAP_SECONDS):
            while True:
                before = scheduled
                await asyncio.sleep(0)
                # One of them is this task's own wake-up.
                if scheduled == before + 1:
                    return
    except TimeoutError:
        raise AssertionError("another task never stopped running") from None
    finally:
        loop.call_soon = call_soon
