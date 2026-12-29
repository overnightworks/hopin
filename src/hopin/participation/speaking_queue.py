"""The queue of one agent's sentences: the sentences that wait, play or are held and the floor of the agents library
(`agents.floor`) that orders and holds them, with the time the playing sentence has played."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from agents.floor import Floor, HoldChoice, cut_line
from agents.member import ContinueSpeakingRefusal, SpeakRefusal

from hopin.participation.sentence_sound import MILLISECONDS_PER_SECOND, ArrivedSound, SoundMarks, milliseconds
from hopin.participation.vocabulary import (
    HOLD_STOP_BOUND_SECONDS,
    AgentRefusal,
    FigureMood,
    SpeakFallback,
    SpeakStarted,
    VoiceFailure,
)

if TYPE_CHECKING:
    import asyncio

    from logline import StepTimer

    from hopin.participation.participants import DialedAgent
    from hopin.participation.sentence_sound import SoundFormat
    from hopin.participation.voice import StoredVoice


type SpeakResult = SpeakStarted | AgentRefusal | SpeakRefusal | SpeakFallback
"""That a sentence started to play, that it was written instead, or why it never is said."""


@dataclass(frozen=True)
class QueuedSentence:
    """A sentence that waits or plays: its text, the mood its agent's figure shows while it plays, its sound's place in
    the store, which grows while `filling` reads the renderer's stream, how long the sound that has arrived plays, how
    long it plays or why its stream broke off once that is known (`ended`), the word marks that stream gathered, its
    speaker's answer, which is that it started, or why it never does, the format of its sound and the `traceparent` of
    the turn that spoke it."""

    text: str
    mood: FigureMood | None
    voice: StoredVoice
    sound: ArrivedSound = field(repr=False, compare=False)
    marks: SoundMarks = field(repr=False, compare=False)
    ended: asyncio.Future[int | VoiceFailure] = field(repr=False, compare=False)
    filling: asyncio.Task[None] = field(repr=False, compare=False)
    answer: asyncio.Future[SpeakResult] = field(repr=False, compare=False)
    sound_format: SoundFormat
    traceparent: str | None = field(repr=False, compare=False)

    @property
    def stream_length_ms(self) -> int | None:
        """How long its stream plays once it finished whole, none while it runs or after it broke off."""
        if not self.ended.done():
            return None
        length = self.ended.result()
        return None if isinstance(length, VoiceFailure) else length

    @property
    def stream_finished(self) -> bool:
        """Whether its stream finished whole."""
        return self.stream_length_ms is not None


@dataclass(frozen=True)
class WrittenSentence:
    """A sentence whose voice failed: it waits for its turn like a spoken one and is then written as a line."""

    text: str
    answer: asyncio.Future[SpeakResult] = field(repr=False, compare=False)


type WaitingSentence = QueuedSentence | WrittenSentence


type ContinueResult = AgentRefusal | ContinueSpeakingRefusal | None
"""What a `continue_speaking` answers: why it was refused, none when the held sentence's rest plays on."""


@dataclass(frozen=True)
class WaitingContinue:
    """The call of a `continue_speaking` whose choice waits for the talk-over to end: the hold it names, how it ends the
    hold (continued or finished) and the answer its caller awaits, given when the choice plays."""

    hold_id: str
    ending: HoldChoice
    answer: asyncio.Future[ContinueResult] = field(repr=False, compare=False)


@dataclass(frozen=True)
class WaitingSpeak:
    """The call of a `speak` naming the hold whose choice waits for the talk-over to end: the hold, how it ends the hold
    (answered, or said then continued with `keeps_queue`) and the sentence, which is the floor's reply."""

    hold_id: str
    ending: HoldChoice
    reply: WaitingSentence


type WaitingCall = WaitingContinue | WaitingSpeak


def spoken(sentence: WaitingSentence | None) -> QueuedSentence | None:
    """The sentence as the spoken one it is: a written sentence ends at its start, so one that plays or is held was
    voiced."""
    return cast("QueuedSentence | None", sentence)


def spoken_waiting(floor: Floor[WaitingSentence]) -> tuple[QueuedSentence, ...]:
    """The spoken sentences that wait for their turn on the floor, in the order they play."""
    return tuple(sentence for sentence in floor.waiting if isinstance(sentence, QueuedSentence))


@dataclass(frozen=True)
class PlayOut:
    """A sentence a hold lets play to its end, with the seconds its finished stream plays whole and those it has left
    when the hold arose."""

    sentence: QueuedSentence
    whole_seconds: float
    seconds_left: float


@dataclass(frozen=True)
class AskedResume:
    """The rest of the held sentence, whose resume the clock was asked for and has not answered: whether no seat heard a
    word of it, so it plays again from its start, and the answer of the continue, given when it goes on."""

    sentence: QueuedSentence
    replays: bool
    answer: asyncio.Future[ContinueResult] = field(repr=False, compare=False)


@dataclass
class SpeakingQueue:
    """One agent's sentences, kept from its first one until its speaking ends; the queue itself names that span. Its
    `floor` orders them and holds them. The playing or held sentence has played `played` seconds in the runs before the
    one that began at `resumed_at`, which none does while it is held. `hold_timer` is the step of the `agent_hold.ended`
    line of the hold that stands, which the end of the hold hands on. `silence` is the step of the `agent_silence.ended`
    line while the agent says nothing after a sentence that ended by itself. `stopping` is the id of a hold that arose
    over a playing sentence and is not placed yet: the floor states no id until it is. `finishing` is the play to its
    end that such a hold lets its sentence have, `played_out` says its end came, and `reported` that the seats reported
    before it did.
    `waiting_call` is the call of the one choice that waits for the talk-over, the floor's `choice_waits`.
    `asked_start` and `asked_resume` are the one start and the one resume the clock was asked for and has not answered,
    none once what was asked about is void."""

    agent: DialedAgent
    floor: Floor[WaitingSentence]
    hold_timer: StepTimer | None = None
    silence: StepTimer | None = None
    played: float = 0.0
    resumed_at: float | None = None
    stopping: str | None = None
    finishing: PlayOut | None = None
    played_out: bool = False
    reported: bool = False
    waiting_call: WaitingCall | None = None
    asked_start: asyncio.Future[None] | None = None
    asked_resume: AskedResume | None = None

    @property
    def hold_id(self) -> str | None:
        """The id of the hold that stops or stands over the queue, none while it is not held."""
        return self.floor.hold_id if self.stopping is None else self.stopping

    def played_at(self, now: float) -> float:
        """The seconds the playing sentence has played at `now`, on the clock of the deadlines, never more than the
        sound that has arrived of it plays: past that it has run dry and the seats wait for the rest."""
        played = self.played if self.resumed_at is None else self.played + now - self.resumed_at
        return played if (started := self.started) is None else min(played, started.sound.seconds)

    def sound_arrived(self, sentence: QueuedSentence, seconds: float, now: float) -> None:
        """A chunk that plays `seconds` arrived at `now` of the sentence's sound. While the sentence plays, the time
        its sound had run dry before it is none the sentence has played, for the seats play the chunk from its
        arrival."""
        if self.started is sentence and self.resumed_at is not None:
            self.played, self.resumed_at = self.played_at(now), now
        sentence.sound.seconds += seconds

    def freeze(self, now: float, *, at: float | None = None) -> None:
        """The playing sentence stops running: it keeps the seconds it has played at `now`, or `at` when its sound is
        due to stop there."""
        self.played = self.played_at(now) if at is None else at
        self.resumed_at = None

    def remainder(self, length_ms: int, now: float) -> float:
        """The seconds the playing sentence has left at `now` when its finished stream is `length_ms` long."""
        return length_ms / MILLISECONDS_PER_SECOND - self.played_at(now)

    def play_out(self, sentence: QueuedSentence, now: float) -> PlayOut | None:
        """The sentence's play to its end when a hold at `now` lets it, none when the hold stops it. It plays out when
        less than the stop bound remains to its last word's end, or to its stream's end while that word is not known,
        and when its next marked word end is its last word's; an unfinished stream leaves the remainder unknown, so it
        stops."""
        if (length_ms := sentence.stream_length_ms) is None:
            return None
        whole_seconds = length_ms / MILLISECONDS_PER_SECOND
        played = self.played_at(now)
        length_left = self.remainder(length_ms, now)
        last_end_ms = sentence.marks.last_end_ms(sentence.text, finished=sentence.stream_finished)
        spoken_left = length_left if last_end_ms is None else last_end_ms / MILLISECONDS_PER_SECOND - played
        next_is_last = last_end_ms is not None and last_end_ms == sentence.marks.next_end_ms(
            sentence.text, milliseconds(played)
        )
        return (
            PlayOut(sentence, whole_seconds, length_left)
            if spoken_left < HOLD_STOP_BOUND_SECONDS or next_is_last
            else None
        )

    @property
    def started(self) -> QueuedSentence | None:
        """The sentence that started and has not ended, the held one while a hold stands."""
        return spoken(self.floor.playing)

    def plays(self, sentence: QueuedSentence) -> bool:
        """Whether the sentence runs on, so that its end is timed and a break of its sound cuts it: it started, no hold
        keeps or stops it and its resume is not unanswered."""
        return self.floor.playing is sentence and not self.floor.holding and self.asked_resume is None

    @property
    def says_playing(self) -> bool:
        """Whether the agent's window says `playing`: a sentence runs on, or a hold still stops it or lets it finish,
        and no resume is unanswered."""
        return self.asked_resume is None and (self.floor.plays or self.finishing is not None)

    def line_of(self, sentence: QueuedSentence) -> str | None:
        """The line the sentence yields when it ends cut: the part every seat heard while a placed hold keeps it or its
        resume is unanswered, none when no seat heard a word, the whole text otherwise."""
        placed = self.floor.holding and self.stopping is None
        kept = (placed or self.asked_resume is not None) and self.floor.playing is sentence
        return cut_line(self.floor.place) if kept else sentence.text
