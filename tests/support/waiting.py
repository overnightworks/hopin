"""Waiting for a condition that another thread or process brings about."""

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

WAIT_SECONDS = 20
POLL_SECONDS = 0.05


def wait_for[Observed](
    observe: Callable[[], Observed],
    holds: Callable[[Observed], bool] = bool,
    seconds: float = WAIT_SECONDS,
) -> Observed:
    """The observation once `holds` of it; the failure names the last observation."""
    deadline = time.monotonic() + seconds
    observed = observe()
    while not holds(observed):
        assert time.monotonic() < deadline, f"the condition did not come about; last observed: {observed!r}"
        time.sleep(POLL_SECONDS)
        observed = observe()
    return observed
