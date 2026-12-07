"""Run every step of a list, so one step's failure never skips the steps after it."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable


async def run_every_step(
    steps: Iterable[Callable[[], Awaitable[None]]], log_later_failure: Callable[[Exception], None]
) -> None:
    """Await each step, hand every failure after the first to `log_later_failure`, and raise the first one once the
    last step has run. Only an `Exception` is kept, so a cancellation stops the steps at once."""
    first_failure: Exception | None = None
    for step in steps:
        try:
            await step()
        except Exception as failure:
            if first_failure is None:
                first_failure = failure
            else:
                log_later_failure(failure)
    if first_failure is not None:
        raise first_failure
