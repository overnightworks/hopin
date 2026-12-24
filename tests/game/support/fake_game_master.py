import asyncio
import contextlib
import json
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from hopin.game.quiz import REVEAL_REQUEST, Judgement, Verdict
from hopin.game.table import Line

if TYPE_CHECKING:
    from hopin.game.quiz import Turn

DEFAULT_QUESTION = "Wie heißt die Hauptstadt von Portugal?"


@dataclass(eq=False)
class HeldAsk:
    """One held call of the fake game master: it answers once released; its cancellation cleanup can be held too, and
    stays held however often the call is cancelled again."""

    hold_cleanup: bool = False
    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    cleanup_started: asyncio.Event = field(default_factory=asyncio.Event)
    cleanup_release: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(eq=False)
class AskCall:
    starter: object
    transcript: tuple[Turn, ...]
    cancelled: bool = False
    finished: bool = False


class FakeGameMaster:
    """Answers each call with the next scripted outcome, or raises it when it is an exception; a call can be held."""

    def __init__(self) -> None:
        self._outcomes: deque = deque()
        self._holds: deque[HeldAsk] = deque()
        self._issued_holds: list[HeldAsk] = []
        self.calls: list[AskCall] = []

    def answer_next(self, *outcomes) -> None:
        self._outcomes.extend(outcomes)

    def hold_next(self, *, hold_cleanup: bool = False) -> HeldAsk:
        held = HeldAsk(hold_cleanup=hold_cleanup)
        self._holds.append(held)
        self._issued_holds.append(held)
        return held

    def release_every_hold(self) -> None:
        """Let every held call and every held cleanup finish, so a teardown cannot wait on one forever."""
        for held in self._issued_holds:
            held.release.set()
            held.cleanup_release.set()

    async def aclose(self):
        pass

    async def ask(self, starter, transcript):
        call = AskCall(starter, transcript)
        self.calls.append(call)
        held = self._holds.popleft() if self._holds else None
        try:
            if held is not None:
                held.started.set()
                await held.release.wait()
            outcome = self._outcomes.popleft() if self._outcomes else Line(DEFAULT_QUESTION)
            if isinstance(outcome, BaseException):
                raise outcome
            return _judged_when_revealing(outcome, transcript)
        except asyncio.CancelledError:
            call.cancelled = True
            if held is not None and held.hold_cleanup:
                held.cleanup_started.set()
                await _wait_through_cancellation(held.cleanup_release)
            raise
        finally:
            call.finished = True


async def _wait_through_cancellation(release):
    while not release.is_set():
        with contextlib.suppress(asyncio.CancelledError):
            await release.wait()


def _judged_when_revealing(outcome, transcript):
    """A line scripted without verdicts for a reveal judges every given answer correct, as a plain script means."""
    request = transcript[-1].text
    if not isinstance(outcome, Line) or outcome.verdicts or not request.startswith(REVEAL_REQUEST):
        return outcome
    answers = json.loads(request.split("\n")[1])
    return replace(outcome, verdicts=tuple(Verdict(answer["nr"], Judgement.CORRECT) for answer in answers))
