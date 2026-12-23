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
async def session_ending_with(*failures: Exception, reader_gone: bool = True) -> AsyncIterator[None]:
    """A session whose transport answers once its reader has gone, or without `reader_gone` once its own writing end
    is closed, as a POST the client's cancelled call left behind does, and which raises `failures` beside what that
    answer raises."""
    send, receive = anyio.create_memory_object_stream[str](0)
    yield
    (receive if reader_gone else send).close()
    try:
        await send.send("the late answer")
    except (anyio.BrokenResourceError, anyio.ClosedResourceError) as late:
        if failures:
            raise ExceptionGroup("the session ended", [late, *failures]) from None
        raise


@pytest.mark.parametrize(
    "reader_gone",
    [pytest.param(True, id="the reader has gone"), pytest.param(False, id="the writing end is closed")],
)
def test_closing_takes_the_answer_that_lands_after_its_call_was_given_up(reader_gone: bool) -> None:
    PortalAgent(session_ending_with(reader_gone=reader_gone)).close()


def test_closing_takes_no_other_failure_of_the_session() -> None:
    agent = PortalAgent(session_ending_with(RuntimeError("a defect")))

    with pytest.raises(ExceptionGroup) as raised:
        agent.close()

    assert [type(failure) for failure in raised.value.exceptions] == [RuntimeError]
