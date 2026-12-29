"""What an agent with an open video session says, fed to the session for its face to speak, and cleared there at a stop
and a hold. This is the sentence clock: it answers every start and resume at once, and keeps, for each agent with an
open session, its chain, its one feeding task and one playout number.

A start begins a chain, the sentences handed to the session in the floor's order, while a seat watches the face; a
sentence that enters behind a handed one joins it while a seat watches, and a clear ends it. A start while nobody
watches hands over nothing: the chain goes on with what it holds if that sentence was handed over, and is cleared if
not. The feeding task is the session's only writer: it reads each sentence's stored sound from its first byte, skips
its header and sends the samples no further ahead of the playout than half the session's limit. A clear cancels the
task and starts one that sends the clear before anything handed since."""

import asyncio
import secrets
from contextlib import suppress
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING, Final

import structlog

from hopin.participation.sentence_sound import BYTES_PER_SAMPLE
from hopin.participation.video_looks import SentenceStarted
from hopin.participation.voice import VoiceBrokenError
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Callable

    from hopin.participation.participants import DialedAgent
    from hopin.participation.speaking_queue import QueuedSentence
    from hopin.participation.video_looks import SentencePlayback, VideoSession
    from hopin.signaling.scheduler import Deadlines

WIRE_ID_BYTES: Final = 16
FEEDING_TASK: Final = "face_sound"
"""The name of an agent's feeding task, which lives as long as its chain waits for room."""
RATE_NOT_TAKEN: Final = "rate_not_taken"
"""The reason of the line of a sentence whose sound has a rate the session does not take."""

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


class _ClearAt(Enum):
    """When the clear a hold owes goes out; a start, a resume or a drop that comes first sends it."""

    WORD_END = auto()
    STOPPED = auto()


@dataclass
class _Handed:
    """A sentence of a chain: the sentence while sound of it is left to send, the id its sound went out under, none
    while none did, and whether the service said that its last frame left."""

    sentence: QueuedSentence | None
    wire_id: str | None = None
    stopped: bool = False

    @property
    def passed_over(self) -> bool:
        """Whether the chain is past it and nothing of it went out."""
        return self.sentence is None and self.wire_id is None


@dataclass
class _Chain:
    """The sentences handed to the session since its last clear, by their voice's id in the floor's order, the one the
    last start asked for, the clear a hold owes, and the playout: the seconds sent before the service said that a first
    frame left, then the moment the last sent sample has played."""

    handed: dict[str, _Handed] = field(default_factory=dict)
    asked: str = ""
    clear_at: _ClearAt | None = None
    unplayed: float = 0.0
    plays_until: float | None = None

    def ahead(self, now: float) -> float:
        """The seconds of the sent sound that have not played at `now`; none of them plays before a first frame left."""
        return self.unplayed if self.plays_until is None else max(self.plays_until - now, 0.0)

    def sent(self, seconds: float, now: float) -> None:
        if self.plays_until is None:
            self.unplayed += seconds
        else:
            self.plays_until = max(self.plays_until, now) + seconds

    def started(self, now: float) -> None:
        if self.plays_until is None:
            self.plays_until = now + self.unplayed

    def next_to_send(self) -> tuple[_Handed, QueuedSentence] | None:
        return next(((handed, handed.sentence) for handed in self.handed.values() if handed.sentence is not None), None)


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
        self._room_changed = asyncio.Event()
        self._rate_reported = False
        session.listen(self._heard)

    def start(self, waiting: tuple[QueuedSentence, ...]) -> None:
        self.clear_if_owed()
        watched = self._watched()
        if (chain := self._chain) is None:
            if not watched:
                return
            chain = self._chain = _Chain()
        elif not watched and waiting[0].voice.id not in chain.handed:
            self.clear()
            return
        still_waits = {sentence.voice.id for sentence in waiting}
        # One that played at both ends, or had nothing to send, is heard of no more.
        chain.handed = {
            voice_id: handed
            for voice_id, handed in chain.handed.items()
            if voice_id in still_waits or not (handed.stopped or handed.passed_over)
        }
        chain.asked = waiting[0].voice.id
        if watched:
            self._hand(chain, waiting)

    def entered(self, waiting: tuple[QueuedSentence, ...], sentence: QueuedSentence) -> None:
        chain = self._chain
        if chain is None or chain.clear_at is not None or not self._watched():
            return
        # Ahead of the first waiting one is the sentence the last start asked for, which the chain holds.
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
        self.close()
        self._clear_due = True
        self._ensure_feeding()

    def close(self) -> None:
        """End the chain and the task that fed it."""
        self._chain = None
        self._deadlines.cancel(DeadlineKind.FACE_CLEAR, self._agent.agent_id)
        self._deadlines.cancel(DeadlineKind.FACE_ROOM, self._agent.agent_id)
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def room_due(self) -> None:
        self._room_changed.set()

    def _hand(self, chain: _Chain, waiting: tuple[QueuedSentence, ...]) -> None:
        for sentence in waiting:
            if sentence.voice.id not in chain.handed:
                chain.handed[sentence.voice.id] = _Handed(sentence if self._takes(sentence) else None)
        self._ensure_feeding()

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
            chain.started(self._deadlines.now())
            self._room_changed.set()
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
        """Send the sentence's samples as they arrive and as there is room, and its end after the last: it starts with
        its first sample, so one without any is never opened, and one whose voice broke off ends where it stands."""
        rate = sentence.sound_format.sample_rate
        header_left = sentence.sound_format.header_bytes
        sound = bytearray()
        with suppress(VoiceBrokenError):
            async for chunk in sentence.voice.read():
                skipped = min(header_left, len(chunk))
                header_left -= skipped
                sound += chunk[skipped:]
                while samples := len(sound) // BYTES_PER_SAMPLE:
                    size = await self._room_for(chain, rate, samples) * BYTES_PER_SAMPLE
                    piece = bytes(sound[:size])
                    del sound[:size]
                    if handed.wire_id is None:
                        handed.wire_id = secrets.token_urlsafe(WIRE_ID_BYTES)
                        await self._session.start_sentence(handed.wire_id, rate, sentence.traceparent)
                    chain.sent(size / BYTES_PER_SAMPLE / rate, self._deadlines.now())
                    await self._session.send_sound(piece)
        handed.sentence = None
        if handed.wire_id is not None:
            await self._session.end_sentence(handed.wire_id)

    async def _room_for(self, chain: _Chain, rate: int, samples: int) -> int:
        """How many of the `samples` may go now, once a good part of them may: the sent sound stays no further ahead of
        the playout than half the session's limit."""
        half = max(int(self._session.max_queued_audio_seconds / 2 * rate), 1)
        wanted = min(samples, max(half // 2, 1))
        while (room := half - round(chain.ahead(self._deadlines.now()) * rate)) < wanted:
            self._room_changed.clear()
            if chain.plays_until is not None:
                self._deadlines.set(DeadlineKind.FACE_ROOM, self._agent.agent_id, (wanted - room) / rate)
            await self._room_changed.wait()
        return min(room, samples)


class FaceSound:
    """The sentence clock of the agents' speaking, which feeds the faces of those with an open video session."""

    def __init__(self, deadlines: Deadlines) -> None:
        self._deadlines = deadlines
        self._feeds: dict[str, _Feed] = {}
        deadlines.register(DeadlineKind.FACE_CLEAR, self._clear_due)
        deadlines.register(DeadlineKind.FACE_ROOM, self._room_due)

    def opened(self, agent: DialedAgent, session: VideoSession, watched: Callable[[], bool]) -> None:
        self._feeds[agent.agent_id] = _Feed(agent, session, watched, self._deadlines)

    def ended(self, agent: DialedAgent) -> None:
        """The agent's session ended: nothing more is kept for it and nothing is left running."""
        self._feeds.pop(agent.agent_id).close()

    def start(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...]) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.start(waiting)

    def entered(self, agent: DialedAgent, waiting: tuple[QueuedSentence, ...], sentence: QueuedSentence) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.entered(waiting, sentence)

    def resume(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        del sentence
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.clear_if_owed()

    def hold(self, agent: DialedAgent, seconds_until_stop: float | None) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.hold(seconds_until_stop)

    def drop(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        if (feed := self._feeds.get(agent.agent_id)) is not None:
            feed.drop(sentence)

    async def _clear_due(self, agent_id: str) -> None:  # NOSONAR(S7503) the deadlines await it
        self._feeds[agent_id].clear()

    async def _room_due(self, agent_id: str) -> None:  # NOSONAR(S7503) the deadlines await it
        self._feeds[agent_id].room_due()
