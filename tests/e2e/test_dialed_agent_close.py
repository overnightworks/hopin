"""How the browser tests' scripted agent ends its session while an answer to a call it gave up is still landing."""

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
import pytest

from tests.e2e.support.dialed_agent import PortalAgent

pytestmark = pytest.mark.e2e

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@asynccontextmanager
async def session_ending_with(*failures: Exception) -> AsyncIterator[None]:
    """A session whose transport answers once its reader has gone, as a POST the client's cancelled call left behind
    does, and which raises `failures` beside what that answer raises."""
    send, receive = anyio.create_memory_object_stream[str](0)
    yield
    receive.close()
    try:
        await send.send("the late answer")
    except anyio.BrokenResourceError as late:
        if failures:
            raise ExceptionGroup("the session ended", [late, *failures]) from None
        raise


def test_closing_takes_the_answer_that_lands_after_its_call_was_given_up() -> None:
    PortalAgent(session_ending_with()).close()


def test_closing_takes_no_other_failure_of_the_session() -> None:
    agent = PortalAgent(session_ending_with(RuntimeError("a defect")))

    with pytest.raises(ExceptionGroup) as raised:
        agent.close()

    assert [type(failure) for failure in raised.value.exceptions] == [RuntimeError]
