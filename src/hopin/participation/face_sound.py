"""What an agent with an open video session says, fed to the session for its face to speak, and cleared there at a stop
and a hold. This is the sentence clock: it answers a start and a resume at once or once the first frame of the sentence,
or of its rest, left, and keeps, for each agent with an open session, its chain, its one feeding task, one playout
number and the one start or resume that waits.

A start begins a chain, the sentences handed to the session in the floor's order, while a seat watches the face; a
sentence that enters behind a handed one joins it while a seat watches, and a clear ends it. A start while nobody
watches hands over nothing: the chain goes on with what it holds if that sentence was handed over, and is cleared if
not. A resume while a seat watches begins a chain with the rest of the held sentence at its head and the waiting ones
behind it, and hands over nothing while nobody watches. A start and a resume wait while a seat watches and the service
has not said that the first frame left, at most FACE_START_BOUND_SECONDS from the later of the start or resume and the
first sample to be sent; past that the session ends. A wait ends with the chain, whatever ends that. The feeding task is
the session's only writer: it reads each sentence's stored sound, skips its header and, of a rest, the samples before
it, and sends the samples no further ahead of the playout than half the session's limit. A clear cancels the task and
starts one that sends the clear before anything handed since."""

import asyncio
import logging
import secrets
from contextlib import suppress
from dataclasses import dataclass, field
from enum import Enum, StrEnum, auto
from functools import partial
from itertools import takewhile
from typing import TYPE_CHECKING, Final

import structlog
from logline import StepTimer

from hopin.participation.sentence_sound import BYTES_PER_SAMPLE
from hopin.participation.video_looks import SentenceStarted
from hopin.participation.vocabulary import VideoFailure
from hopin.participation.voice import VoiceBrokenError
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from hopin.participation.participants import DialedAgent
    from hopin.participation.speaking_queue import QueuedSentence
    from hopin.participation.video_looks import SentencePlayback, VideoSession
    from hopin.signaling.scheduler import Deadlines

WIRE_ID_BYTES: Final = 16
FEEDING_TASK: Final = "face_sound"
"""The name of an agent's feeding task, which lives as long as its chain waits for room."""
RATE_NOT_TAKEN: Final = "rate_not_taken"
"""The reason of the line of a sentence whose sound has a rate the session does not take."""
FACE_START_BOUND_SECONDS: Final = 1.5
"""How long a watched start or resume waits at most for the word that the first frame left, from the later of the start
or resume and the first sample to be sent."""
BOUNDING_TASK: Final = "face_start"
"""The name of the task of a waiting start or resume, which sets its bound once the first sample to be sent is held."""

logger: structlog.stdlib.BoundLogger = structlog.get_logger()
_STEPS: Final = logging.getLogger(__name__)


class _ClearAt(Enum):
    """When the clear a hold owes goes out; a start, a resume or a drop that comes first sends it."""

    WORD_END = auto()
    STOPPED = auto()


class _Answered(StrEnum):
    """What answered a waiting start or resume; each but the first and the last is the reason its line names."""

    STARTED = "started"
    START_LATE = VideoFailure.START_LATE.value
    SESSION_ENDED = "session_ended"
    NO_SOUND = "no_sound"
    VOIDED = "voided"
    """A stop, a hold or an end made the question void."""


@dataclass
class _Handed:
    """A sentence of a chain: the sentence while sound of it is left to send, the sample of its sound it is sent from,
    the id its sound went out under, none while none did, the seconds of it sent, and whether the service said that its
    first and its last frame left."""

    sentence: QueuedSentence | None
    first_sample: int = 0
    wire_id: str | None = None
    sent: float = 0.0
    started: bool = False
    stopped: bool = False

    @property
    def passed_over(self) -> bool:
        """Whether the chain is past it and nothing of it went out."""
        return self.sentence is None and self.wire_id is None


@dataclass
class _Chain:
    """The sentences handed to the session since its last clear, by their voice's id in the floor's order, the one the
    last start or resume asked for, the clear a hold owes, and the playout: the moment the sent sound of those whose
    first frame the service said left has played. What was sent of the others has not played."""

    handed: dict[str, _Handed] = field(default_factory=dict)
    asked: str = ""
    clear_at: _ClearAt | None = None
    plays_until: float = 0.0

    def ahead(self, rate: int, now: float) -> int:
        """The samples of the sent sound that have not played at `now`."""
        not_started = sum(handed.sent for handed in self.handed.values() if not handed.started)
        return round((max(self.plays_until - now, 0.0) + not_started) * rate)

    def sent(self, handed: _Handed, seconds: float, now: float) -> None:
        handed.sent += seconds
        if handed.started:
            self.plays_until = max(self.plays_until, now) + seconds

    def started(self, handed: _Handed, now: float) -> None:
        """The service said that the first frame of `handed` left, so everything before it has played."""
        handed.started = True
        self.plays_until = now + handed.sent

    def stopped_before(self, voice_id: str) -> bool:
        """Whether the service plays nothing of what went to it before the sentence of that voice."""
        before = takewhile(lambda item: item[0] != voice_id, self.handed.items())
        went_out = [handed for _, handed in before if handed.wire_id is not None]
        return not went_out or went_out[-1].stopped

    def next_to_send(self) -> tuple[_Handed, QueuedSentence] | None:
        return next(((handed, handed.sentence) for handed in self.handed.values() if handed.sentence is not None), None)


@dataclass(frozen=True)
class _Wait:
    """The start or resume that waits for the word that the sentence's first frame left: that sentence, the answer, its
    line and the task that sets its bound."""

    head: _Handed
    answer: asyncio.Future[None]
    line: StepTimer
    bounding: asyncio.Task[None]


async def _sound_from(sentence: QueuedSentence, first_sample: int) -> AsyncIterator[bytes]:
    """The sentence's stored sound from its sample `first_sample` on, without its header."""
    left_out = sentence.sound_format.header_bytes + first_sample * BYTES_PER_SAMPLE
    async for chunk in sentence.voice.read():
        skipped = min(left_out, len(chunk))
        left_out -= skipped
        yield chunk[skipped:]


class _Feed:
    """What one agent's open session is fed."""

    def __init__(
        self, agent: DialedAgent, session: VideoSession, watched: Callable[[], bool], deadlines: Deadlines
    ) -> None:
        self._agent = agent
        self._session = session
        self._watched = watched
        self._deadlines = deadlines
        self._chain: _Chain | None = None
        self._clear_due = False
        self._task: asyncio.Task[None] | None = None
        self._wait: _Wait | None = None
        self._room_changed = asyncio.Event()
        self._rate_reported = False
        session.listen(self._heard)

    def start(self, waiting: tuple[QueuedSentence, ...]) -> asyncio.Future[None] | None:
        """Hand over what the turn of the first of `waiting` asks for; none when it starts now."""
        self.clear_if_owed()
        watched = self._watched()
        head = waiting[0]
        if (chain := self._chain) is None:
            if not watched:
                return None
            chain = self._chain = _Chain()
        elif not watched and head.voice.id not in chain.handed:
            self.clear()
            return None
        previous_stopped = chain.stopped_before(head.voice.id)
        still_waits = {sentence.voice.id for sentence in waiting}
        # One that played at both ends, or had nothing to send, is heard of no more.
        chain.handed = {
            voice_id: handed
            for voice_id, handed in chain.handed.items()
            if voice_id in still_waits or not (handed.stopped or handed.passed_over)
        }
        chain.asked = head.voice.id
        if not watched:
            return None
        self._hand(chain, waiting)
        handed = chain.handed[head.voice.id]
        if handed.started or handed.passed_over:
            return None
        return self._await_first_frame(head, handed, previous_stopped=previous_stopped, resumed=False)

    def resume(
        self, sentence: QueuedSentence, from_seconds: float, waiting: tuple[QueuedSentence, ...]
    ) -> asyncio.Future[None] | None:
        """Hand over the rest of the held sentence from `from_seconds` on, then `waiting`, if a seat watches; none when
        it goes on now."""
        self.clear_if_owed()
        if not self._watched():
            return None
        chain = self._chain = _Chain(asked=sentence.voice.id)
        rest = self._add(chain, sentence, round(from_seconds * sentence.sound_format.sample_rate))
        self._hand(chain, waiting)
        if rest.passed_over:
            return None
        return self._await_first_frame(sentence, rest, previous_stopped=True, resumed=True)

    def entered(self, waiting: tuple[QueuedSentence, ...], sentence: QueuedSentence) -> None:
        chain = self._chain
        if chain is None or chain.clear_at is not None or not self._watched():
            return
        # Ahead of the first waiting one is the sentence the last start or resume asked for, which the chain holds.
        before = waiting.index(sentence)
        if before == 0 or waiting[before - 1].voice.id in chain.handed:
            self._hand(chain, (sentence,))

    def hold(self, seconds_until_stop: float | None) -> None:
        if (chain := self._chain) is None:
            return
        if seconds_until_stop is None:
            asked = chain.handed[chain.asked]
            if not (asked.stopped or asked.passed_over):
                chain.clear_at = _ClearAt.STOPPED
                return
        elif seconds_until_stop > 0:
            chain.clear_at = _ClearAt.WORD_END
            self._deadlines.set(DeadlineKind.FACE_CLEAR, self._agent.agent_id, seconds_until_stop)
            return
        self.clear()

    def clear_if_owed(self) -> None:
        if self._chain is not None and self._chain.clear_at is not None:
            self.clear()

    def drop(self, sentence: QueuedSentence) -> None:
        if (chain := self._chain) is None:
            return
        handed = chain.handed.get(sentence.voice.id)
        if chain.clear_at is not None or (handed is not None and not handed.passed_over):
            self.clear()

    def clear(self) -> None:
        """End the chain, and have a new task send the clear before anything else."""
        self.close(_Answered.VOIDED)
        self._clear_due = True
        self._ensure_feeding()

    def close(self, answered: _Answered) -> None:
        """End the chain, the task that fed it and the waiting start or resume, `answered` saying why."""
        self._answer(answered)
        self._chain = None
        self._deadlines.cancel(DeadlineKind.FACE_CLEAR, self._agent.agent_id)
        self._deadlines.cancel(DeadlineKind.FACE_ROOM, self._agent.agent_id)
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def room_due(self) -> None:
        self._room_changed.set()

    def start_late(self) -> None:
        """The bound of the wait passed: the sentence starts or goes on without a face, and the session ends."""
        self._answer(_Answered.START_LATE)
        self._session.end(VideoFailure.START_LATE)

    def _await_first_frame(
        self, head: QueuedSentence, handed: _Handed, *, previous_stopped: bool, resumed: bool
    ) -> asyncio.Future[None]:
        loop = asyncio.get_running_loop()
        line = StepTimer(
            "face_start.ended",
            _STEPS,
            room_ref=room_reference(self._agent.room_id),
            agent_id=self._agent.agent_id,
            previous_stopped=previous_stopped,
            resumed=resumed,
        )
        bounding = loop.create_task(self._bound_once_held(head, handed.first_sample), name=BOUNDING_TASK)
        self._wait = _Wait(handed, loop.create_future(), line, bounding)
        return self._wait.answer

    async def _bound_once_held(self, head: QueuedSentence, first_sample: int) -> None:
        """Set the bound once a sample of the head to be sent is held, however far the feeding came; a head whose sound
        ended or broke off without one is answered at once."""
        held = 0
        with suppress(VoiceBrokenError):
            async for sound in _sound_from(head, first_sample):
                held += len(sound)
                if held >= BYTES_PER_SAMPLE:
                    self._deadlines.set(DeadlineKind.FACE_START, self._agent.agent_id, FACE_START_BOUND_SECONDS)
                    return
        self._answer(_Answered.NO_SOUND)

    def _answer(self, answered: _Answered) -> None:
        """Answer the waiting start or resume, if one waits: its bound is over and its line is written."""
        if (wait := self._wait) is None:
            return
        self._wait = None
        wait.bounding.cancel()
        self._deadlines.cancel(DeadlineKind.FACE_START, self._agent.agent_id)
        wait.answer.set_result(None)
        match answered:
            case _Answered.STARTED:
                wait.line.end()
            case _Answered.VOIDED:
                wait.line.end_cancelled()
            case _:
                wait.line.refuse(answered.value)
                wait.line.end()

    def _hand(self, chain: _Chain, waiting: tuple[QueuedSentence, ...]) -> None:
        for sentence in waiting:
            if sentence.voice.id not in chain.handed:
                self._add(chain, sentence)
        self._ensure_feeding()

    def _add(self, chain: _Chain, sentence: QueuedSentence, first_sample: int = 0) -> _Handed:
        """Put the sentence, to be sent from its sample `first_sample` on, behind those the chain holds."""
        handed = _Handed(sentence if self._takes(sentence) else None, first_sample)
        chain.handed[sentence.voice.id] = handed
        return handed

    def _takes(self, sentence: QueuedSentence) -> bool:
        """Whether the session takes the rate of the sentence's sound; the first one it does not is logged."""
        if self._session.takes_rate(sentence.sound_format.sample_rate):
            return True
        if not self._rate_reported:
            self._rate_reported = True
            logger.warning(
                "video_sentence.skipped",
                room_ref=room_reference(self._agent.room_id),
                agent_id=self._agent.agent_id,
                reason=RATE_NOT_TAKEN,
            )
        return False

    def _heard(self, playback: SentencePlayback) -> None:
        if (chain := self._chain) is None:
            return
        handed = next((handed for handed in chain.handed.values() if handed.wire_id == playback.sentence_id), None)
        # The event of a sentence that a clear dropped, or one of a chain it ended.
        if handed is None:
            return
        if isinstance(playback, SentenceStarted):
            chain.started(handed, self._deadlines.now())
            self._room_changed.set()
            if self._wait is not None and self._wait.head is handed:
                self._answer(_Answered.STARTED)
            return
        handed.stopped = True
        if chain.clear_at is _ClearAt.STOPPED and handed is chain.handed[chain.asked]:
            self.clear()

    def _ensure_feeding(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._send(), name=FEEDING_TASK)

    async def _send(self) -> None:
        if self._clear_due:
            self._clear_due = False
            await self._session.clear_sentences()
        while (chain := self._chain) is not None and (unsent := chain.next_to_send()) is not None:
            await self._send_sentence(chain, *unsent)

    async def _send_sentence(self, chain: _Chain, handed: _Handed, sentence: QueuedSentence) -> None:
        """Send the sentence's samples, from the handed one's first on, as they arrive and as there is room, and its end
        after the last: it starts with its first sample, so one without any is never opened, and one whose voice broke
        off ends where it stands."""
        rate = sentence.sound_format.sample_rate
        sound = bytearray()
        with suppress(VoiceBrokenError):
            async for arrived in _sound_from(sentence, handed.first_sample):
                sound += arrived
                while samples := len(sound) // BYTES_PER_SAMPLE:
                    size = await self._room_for(chain, rate, samples) * BYTES_PER_SAMPLE
                    piece = bytes(sound[:size])
                    del sound[:size]
                    if handed.wire_id is None:
                        handed.wire_id = secrets.token_urlsafe(WIRE_ID_BYTES)
                        await self._session.start_sentence(handed.wire_id, rate, sentence.traceparent)
                    chain.sent(handed, size / BYTES_PER_SAMPLE / rate, self._deadlines.now())
                    await self._session.send_sound(piece)
        handed.sentence = None
        if handed.wire_id is not None:
            await self._session.end_sentence(handed.wire_id)

    async def _room_for(self, chain: _Chain, rate: int, samples: int) -> int:
        """How many of the `samples` may go now, once a good part of them may: the sent sound stays no further ahead
        of the playout than half the session's limit."""
        half = max(int(self._session.max_queued_audio_seconds / 2 * rate), 1)
        wanted = min(samples, max(half // 2, 1))
        while (room := half - chain.ahead(rate, self._deadlines.now())) < wanted:
            self._room_changed.clear()
            # Without started sound left to play, only the service's word makes room.
            if chain.plays_until > self._deadlines.now():
                self._deadlines.set(DeadlineKind.FACE_ROOM, self._agent.agent_id, (wanted - room) / rate)
            await self._room_changed.wait()
        return min(room, samples)


class FaceSound:
    """The sentence clock of the agents' speaking, which feeds the faces of those with an open video session."""

    def __init__(self, deadlines: Deadlines) -> None:
        self._deadlines = deadlines
        self._feeds: dict[str, _Feed] = {}
        for kind, act in (
            (DeadlineKind.FACE_CLEAR, _Feed.clear),
            (DeadlineKind.FACE_ROOM, _Feed.room_due),
            (DeadlineKind.FACE_START, _Feed.start_late),
        ):
            deadlines.register(kind, partial(self._due, act))

    def opened(self, agent: DialedAgent, session: VideoSession, watched: Callable[[], bool]) -> None:
        self._feeds[agent.agent_id] = _Feed(agent, session, watched, self._deadlines)

    def ended(self, agent: DialedAgent) -> None:
        """The agent's session ended: nothing more is kept for it and nothing is left running."""
        self._feeds.pop(agent.agent_id).close(_Answered.SESSION_ENDED)

    def start(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...]) -> asyncio.Future[None] | None:
        feed = self._feeds.get(agent.agent_id)
        return None if feed is None else feed.start(waiting)

    def entered(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...], sentence: QueuedSentence) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.entered(waiting, sentence)

    def resume(
        self, agent: DialedAgent, sentence: QueuedSentence, from_seconds: float, waiting: tuple[QueuedSentence, ...]
    ) -> asyncio.Future[None] | None:
        feed = self._feeds.get(agent.agent_id)
        return None if feed is None else feed.resume(sentence, from_seconds, waiting)

    def hold(self, agent: DialedAgent, seconds_until_stop: float | None) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.hold(seconds_until_stop)

    def drop(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.drop(sentence)

    async def _due(self, act: Callable[[_Feed], None], agent_id: str) -> None:
        act(self._feeds[agent_id])
