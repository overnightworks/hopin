"""A sentence's sound as it arrives from the speech service: its chunks, the marks of its words and sounds and how it
ended, and how far every seat heard it, read from the marks.

The marks are provider output, so a set whose word ends do not lie inside the text and rise, in code points and in time,
is read as no marks, and a voice sentence whose sounds pass a bound keeps none of them. A sentence's `heard_to` is never
estimated from time: it is stated only where the marks reach the played time. The sounds are what the agent said in
phonetic writing, so they reach no log, exception text or repr."""

import json
import math
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Final

import structlog

from hopin.participation.vocabulary import VoiceFailure

if TYPE_CHECKING:
    import asyncio
    from collections.abc import AsyncGenerator, Callable

    from hopin.participation.voice import StoredVoice

MILLISECONDS_PER_SECOND: Final = 1000
BYTES_PER_SAMPLE: Final = 2
"""The bytes of one sample of a sentence's sound, which is PCM16 mono."""
SOUND_IPA_MAX_CODE_POINTS: Final = 16
SOUNDS_MAX_PER_SENTENCE: Final = 4096

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


def milliseconds(seconds: float) -> int:
    return round(seconds * MILLISECONDS_PER_SECOND)


@dataclass(frozen=True)
class SoundChunk:
    """A chunk of the sound, and the seconds it adds to how long the sound that has arrived plays."""

    audio: bytes = field(repr=False)
    seconds: float


@dataclass(frozen=True)
class SoundLength:
    """The last piece of a sound that came whole: how long it plays."""

    duration_ms: int


@dataclass(frozen=True)
class WordEnd:
    """Where a marked word ends: the code points of the text up to its end, and the milliseconds from the sound's first
    sample."""

    end_char: int
    end_ms: int


@dataclass(frozen=True)
class SpokenSound:
    """A sound as IPA, and the seconds from the sentence's first sample at which it starts and ends."""

    ipa: str = field(repr=False)
    start: float
    end: float


@dataclass(frozen=True)
class VoiceSentenceMarks:
    """The marks of one voice sentence: where its words end, none where speech proved none, and its sounds, empty where
    speech timed none."""

    ends: tuple[WordEnd, ...] | None
    sounds: tuple[SpokenSound, ...] = field(default=(), repr=False)


type SoundPiece = SoundChunk | VoiceSentenceMarks | SoundLength | VoiceFailure
"""A chunk of the sound, or the marks of the voice sentence it completed, then exactly one last piece: its length when
the sound came whole, or why it broke off."""


@dataclass
class SoundMarks:
    """The word ends a sentence's sound has gathered so far, in order, and whether it marked at least one voice sentence
    and had the words of each proven."""

    ends: list[WordEnd] = field(default_factory=list)
    marked: bool = False
    proven: bool = True

    def add(self, marks: VoiceSentenceMarks) -> None:
        self.marked = True
        if marks.ends is None:
            self.proven = False
        else:
            self.ends.extend(marks.ends)

    def heard_to(self, text: str, played_ms: int, *, finished: bool) -> int | None:
        """The code points of `text` up to the end of the last word that ends by `played_ms`, 0 when no word does, and
        none when the marks cannot tell: they are not valid, or they stop before `played_ms` while the stream has not
        finished with every voice sentence proven. It stays below the text's length: a last word that ends the text
        gives the end of the word before it, or none when no word ends before it."""
        if not _rise_inside(self.ends, len(text)):
            return None
        reaches = bool(self.ends) and self.ends[-1].end_ms >= played_ms
        if not (reaches or self._whole(finished=finished)):
            return None
        reached = [end for end in self.ends if end.end_ms <= played_ms]
        if not reached:
            return 0
        if reached[-1].end_char < len(text):
            return reached[-1].end_char
        return reached[-2].end_char if len(reached) > 1 else None

    def known_ends_ms(self, text: str) -> tuple[int, ...]:
        """The milliseconds at which the marked words end, in order, none when the marks are not valid."""
        return tuple(end.end_ms for end in self.ends) if _rise_inside(self.ends, len(text)) else ()

    def next_end_ms(self, text: str, played_ms: int) -> int | None:
        """The first word end after `played_ms` the marks give so far, none when there is none."""
        return next((end_ms for end_ms in self.known_ends_ms(text) if end_ms > played_ms), None)

    def last_end_ms(self, text: str, *, finished: bool) -> int | None:
        """The end of the sentence's last word, known only once the stream has finished with every voice sentence
        marked and its words proven: none otherwise."""
        ends = self.known_ends_ms(text)
        return ends[-1] if ends and self._whole(finished=finished) else None

    def _whole(self, *, finished: bool) -> bool:
        """Whether the stream finished with every voice sentence marked and its words proven."""
        return finished and self.marked and self.proven


def _rise_inside(ends: list[WordEnd], length: int) -> bool:
    """Whether every end lies inside the text and each one is after the one before, in code points and in time."""
    previous = WordEnd(0, -1)
    for end in ends:
        if not 0 < end.end_char <= length or end.end_char <= previous.end_char or end.end_ms <= previous.end_ms:
            return False
        previous = end
    return True


@dataclass
class _KeptSounds:
    """The sounds kept of a sentence so far: how many they are and where the last one starts."""

    count: int = 0
    last_start: float = 0.0

    def keep(self, sounds: tuple[SpokenSound, ...]) -> bool:
        """Whether the sounds of one voice sentence are kept, all of them or none."""
        if not sounds or self.count + len(sounds) > SOUNDS_MAX_PER_SENTENCE:
            return False
        previous_start = self.last_start
        for sound in sounds:
            named = 0 < len(sound.ipa) <= SOUND_IPA_MAX_CODE_POINTS
            if not (named and previous_start <= sound.start <= sound.end < math.inf):
                return False
            previous_start = sound.start
        self.count += len(sounds)
        self.last_start = previous_start
        return True


def _line_of(sounds: tuple[SpokenSound, ...]) -> bytes:
    return f"{json.dumps([asdict(sound) for sound in sounds])}\n".encode("ascii")


@dataclass
class ArrivedSound:
    """How long the sound that has arrived of a sentence plays."""

    seconds: float = 0.0


@dataclass(frozen=True)
class SoundFormat:
    """What it takes to read a sentence's sound as samples: their rate, and the bytes of header before the first one."""

    sample_rate: int
    header_bytes: int


@dataclass(frozen=True)
class RenderedSentence:
    """A sentence whose sound has begun: its first chunk, the format of the sound, and the pieces after that chunk,
    which end with the sound's length or the failure that broke it off. Closing `rest` ends the rendering."""

    first: SoundChunk
    rest: AsyncGenerator[SoundPiece] = field(repr=False)
    sound_format: SoundFormat


async def fill(
    voice: StoredVoice,
    ended: asyncio.Future[int | VoiceFailure],
    marks: SoundMarks,
    pieces: AsyncGenerator[SoundPiece],
    arrived: Callable[[float], None],
) -> None:
    """Keep each chunk of the sound as it arrives, telling `arrived` how long it plays, its marks and the sounds of
    each voice sentence that pass the bounds, and settle how it ended: whole with its length, or broken off."""
    kept = _KeptSounds()
    try:
        async for piece in pieces:
            match piece:
                case SoundChunk(audio=audio, seconds=seconds):
                    voice.append(audio)
                    arrived(seconds)
                case VoiceSentenceMarks(sounds=sounds):
                    marks.add(piece)
                    if kept.keep(sounds):
                        voice.append_sounds(_line_of(sounds))
                case SoundLength(duration_ms=duration_ms):
                    voice.finish()
                    ended.set_result(duration_ms)
                case _:
                    voice.break_off()
                    ended.set_result(piece)
                    logger.info("voice_stream.broken", reason=piece.value)
    except Exception:
        logger.error("voice_stream.failed", reason=VoiceFailure.CUT.value)
        voice.break_off()
        ended.set_result(VoiceFailure.CUT)
