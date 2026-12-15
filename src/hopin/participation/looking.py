"""A look is one still picture of a sponsor's camera, asked of the sponsor's browser by a request id. The browser
answers in parts, each within a signaling frame, or with none; the picture is assembled in memory only while the
request waits, and is handed to the asker or dropped. No part and no picture is logged. One deadline bounds the whole
look: the request's write, the browser's answer and the showing of the look."""

import asyncio
import base64
import secrets
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from hopin.errors import InvalidMessageError
from hopin.participation.jpeg import size_of
from hopin.participation.vocabulary import (
    LOOK_ANSWER_SECONDS,
    LOOK_MAX_BYTES,
    LOOK_MAX_PARTS,
    LOOK_MAX_PIXELS,
    LOOK_PART_CHARACTERS,
    LookRefusal,
)
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from hopin.participation.participants import DialedAgent
    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import Transition

REQUEST_ID_BYTES: Final = 16

type Picture = bytes | LookRefusal
"""The JPEG a look yields, or why it yields none."""


@dataclass
class _Request:
    """A look in progress: the agent that asks, the browser's answer as it comes, and the parts of the picture that came
    so far. `running` is the look's work, which an end or the deadline cancels, leaving `refusal` as the reason."""

    agent: DialedAgent
    answer: asyncio.Future[Picture] = field(repr=False)
    parts: dict[int, str] = field(default_factory=dict, repr=False)
    count: int | None = None
    refusal: LookRefusal | None = None
    running: asyncio.Future[Picture] = field(init=False, repr=False)


@dataclass(frozen=True)
class LookPart:
    """One part of a picture's base64 text: its place among `count` parts."""

    index: int
    count: int
    data: str = field(repr=False)


@dataclass(frozen=True)
class LookAnswer:
    """A sponsor's browser's answer to a look request: a part of the picture, or none for the word that there is no
    camera."""

    request_id: str
    part: LookPart | None


def answer_in(frame: ForeignFrame, *, part: bool) -> LookAnswer:
    """The answer the frame carries, a part of the picture when `part` and else the word that there is none; an invalid
    message when it breaks the grammar."""
    request_id = frame.data.get("request_id")
    if not isinstance(request_id, str):
        raise InvalidMessageError("A look answer needs the request's id")
    if not part:
        return LookAnswer(request_id, None)
    index, count, data = (frame.data.get(name) for name in ("index", "count", "data"))
    if not (isinstance(index, int) and isinstance(count, int) and isinstance(data, str)):
        raise InvalidMessageError("A look part needs its index, the count of parts and its data")
    return LookAnswer(request_id, LookPart(index, count, data))


class Looking:
    """The looks that wait for their sponsor's browser. `ask` sends the request to the sponsor's seat."""

    def __init__(self, deadlines: Deadlines, ask: Callable[[DialedAgent, str], Awaitable[None]]) -> None:
        self._deadlines = deadlines
        deadlines.register(DeadlineKind.LOOK_ANSWER, self._stop)
        self._ask = ask
        self._requests: dict[str, _Request] = {}

    async def look(self, agent: DialedAgent, show: Callable[[], Awaitable[None]]) -> Picture:
        """Ask the agent's sponsor for a picture, wait for the browser's answer and `show` the look once a picture is
        there. The agent's end, the sponsor's turning its seeing off or the time running out stops the look at whatever
        step it is on and gives the refusal; so does the sponsor's browser, with none."""
        request_id = secrets.token_hex(REQUEST_ID_BYTES)
        request = _Request(agent, asyncio.get_running_loop().create_future())
        request.running = asyncio.ensure_future(self._run(request, request_id, show))
        self._requests[request_id] = request
        self._deadlines.set(DeadlineKind.LOOK_ANSWER, request_id, LOOK_ANSWER_SECONDS)
        try:
            await asyncio.wait({request.running})
        finally:
            self._deadlines.cancel(DeadlineKind.LOOK_ANSWER, request_id)
            request.running.cancel()
            request.parts.clear()
            del self._requests[request_id]
        return request.running.result() if request.refusal is None else request.refusal

    async def _run(self, request: _Request, request_id: str, show: Callable[[], Awaitable[None]]) -> Picture:
        await self._ask(request.agent, request_id)
        picture = await request.answer
        if isinstance(picture, bytes):
            await show()
        return picture

    def answered(self, sender: PeerId, answer: LookAnswer, transition: Transition) -> None:
        """Take a sponsor's answer, a part of the picture or the word that there is none, once the transition has
        committed; an answer to no waiting request, or from a seat that is not the agent's sponsor, is dropped. A part
        that breaks the bounds ends the request as unavailable."""
        request = self._requests.get(answer.request_id)
        if request is None or request.agent.sponsor != sender:
            return
        transition.after_commit(partial(self._take, request, answer.part))

    def _take(self, request: _Request, taken: LookPart | None) -> None:
        if taken is None:
            _answer(request, LookRefusal.NO_CAMERA)
        else:
            self._take_part(request, taken)

    def end(self, agent: DialedAgent, refusal: LookRefusal) -> None:
        """The agent's looks in progress get no picture: it ended, or its sponsor turned its seeing off."""
        for request in self._requests.values():
            if request.agent.agent_id == agent.agent_id:
                _stop_request(request, refusal)

    async def _stop(self, request_id: str) -> None:  # NOSONAR(S7503) the deadlines await it
        _stop_request(self._requests[request_id], LookRefusal.NO_ANSWER)

    def _take_part(self, request: _Request, taken: LookPart) -> None:
        if request.count not in (None, taken.count) or not 0 <= taken.index < taken.count <= LOOK_MAX_PARTS:
            _answer(request, LookRefusal.UNAVAILABLE)
            return
        if len(taken.data) > LOOK_PART_CHARACTERS or taken.index in request.parts:
            _answer(request, LookRefusal.UNAVAILABLE)
            return
        request.count = taken.count
        request.parts[taken.index] = taken.data
        if len(request.parts) == taken.count:
            _answer(request, _picture_of("".join(request.parts[position] for position in range(taken.count))))


def _answer(request: _Request, picture: Picture) -> None:
    if not request.answer.done():
        request.answer.set_result(picture)


def _stop_request(request: _Request, refusal: LookRefusal) -> None:
    """End the look's work and leave the refusal as its answer; the first reason stays."""
    request.refusal = refusal if request.refusal is None else request.refusal
    request.running.cancel()


def _picture_of(encoded: str) -> Picture:
    """The JPEG the base64 text carries when it is within the bounds of a look, else why there is none."""
    try:
        picture = base64.b64decode(encoded, validate=True)
    except ValueError:
        return LookRefusal.UNAVAILABLE
    size = size_of(picture)
    if size is None or len(picture) > LOOK_MAX_BYTES or not all(0 < side <= LOOK_MAX_PIXELS for side in size):
        return LookRefusal.UNAVAILABLE
    return picture
