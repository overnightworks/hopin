"""The worker that reads a sentence's sound stops reading once the sentence is stopped."""

import threading

import pytest

from hopin.agent.speaking import read_until_stopped

pytestmark = pytest.mark.integration


def test_call_60_a_stop_is_seen_at_the_next_item_which_is_not_handed_over():
    """CALL-60."""
    stopped = threading.Event()
    delivered: list[object] = []
    closed = []

    def stream():
        try:
            yield "first"
            stopped.set()
            yield "second"
            yield "third"
        finally:
            closed.append(True)

    read_until_stopped(stream(), delivered.append, stopped)

    assert (delivered, closed) == (["first"], [True])
