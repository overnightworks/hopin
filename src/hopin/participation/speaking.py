"""An agent's spoken sentences: one floor of the agents library (`agents.floor`) per joined agent, in memory only, which
orders them and holds them. Only one agent of a room speaks at a time, which the library's `begin_sentence` decides over
the floors of the room's agents. A sentence starts when the previous one has ended, its speaker is answered then, and
its sound is kept while it waits or plays and, once it played to its end, for a moment more. A sentence's sound grows as
its renderer streams it, so a sentence plays while it is rendered; it ends when its length has run out on the
scheduler's clock, counted from its start without the time its sound had run dry before a chunk, or when its stream
fails, which cuts it. A sentence whose voice failed before any sound takes its turn in the same order and is written as
a chat line instead. A stop cuts the playing sentence and drops every other one of the agent, those still being rendered
included. A hold keeps the playing sentence, if one plays, and the ones behind it from going on: no end is timed and no
sentence starts until a continue lets them go on, or a stop or a sentence that names the hold's id drops them. While a
sentence plays the hold arises Stopping and is placed once the seats report that their sound stopped or their report
bound passed, which is when the floor holds the agent and states where. The queue keeps the time its playing sentence
has played, which a continue counts the rest of its length from; a continue over a held sentence nobody heard a word of
plays it again from its start and counts its whole length. The sentence clock decides the moment a sentence starts or
resumes; what follows a later answer hangs on that answer, not on the call that asked, and an answer to a question a
hold, a stop or an end made void is ignored."""

import asyncio
import logging
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Final

import structlog
from agents.floor import (
    Drop,
    Floor,
    HoldChoice,
    HoldEnding,
    HoldStep,
    PlayOn,
    RenderTicket,
    Stale,
    begin_sentence,
)
from agents.member import (
    ContinueSpeakingRefusal,
    DroppedSpeaking,
    Interrupted,
    PlaceFloor,
    SpeakRefusal,
    StopSpeakingRefusal,
    hold_place,
)
from logline import StepTimer, current_traceparent

from hopin.participation.place_floor import PlaceFloors
from hopin.participation.sentence_sound import (
    ArrivedSound,
    RenderedSentence,
    SoundMarks,
    fill,
)
from hopin.participation.speaking_queue import (
    AskedResume,
    ContinueResult,
    PlayOut,
    QueuedSentence,
    SpeakingQueue,
    SpeakResult,
    WaitingCall,
    WaitingContinue,
    WaitingSentence,
    WaitingSpeak,
    WrittenSentence,
    spoken,
    spoken_waiting,
)
from hopin.participation.stopping import EmptyAudience, Stopping, StoppingCallbacks
from hopin.participation.vocabulary import (
    SENTENCES_WAITING_PER_AGENT,
    AgentRefusal,
    FigureMood,
    HoldEnd,
    NamedHold,
    SentenceEnd,
    SpeakFallback,
    SpeakStarted,
    VoiceFailure,
)
from hopin.participation.voice import PLAYED_VOICE_KEPT_SECONDS
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind
from hopin.utf8 import utf8_length

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from hopin.participation.participants import DialedAgent
    from hopin.participation.sentence_clock import SentenceClock
    from hopin.participation.voice import VoiceStore
    from hopin.signaling.frames import PeerId
    from hopin.signaling.scheduler import Deadlines

logger: structlog.stdlib.BoundLogger = structlog.get_logger()
_STEPS: Final = logging.getLogger(__name__)


def speak_timer(agent: DialedAgent, text: str, *, seq: int | None) -> StepTimer:
    """The timer of the `speak.ended` line of one sentence the agent's speaking asked for, started now; `seq` is the
    newest line of the agent's window when the sentence arrived, which the agent's last pulse told. The line ends at
    the sentence's first sound from speech. It runs in the trace of the `traceparent` the speak request carries, as a
    header or in its MCP `_meta`, so it joins the turn that sent the request; a speak without one runs in a trace of
    its own and joins no turn."""
    return StepTimer(
        "speak.ended",
        _STEPS,
        room_ref=room_reference(agent.room_id),
        agent_id=agent.agent_id,
        text_bytes=utf8_length(text),
        seq=seq,
    )


type StopResult = str | AgentRefusal | StopSpeakingRefusal | DroppedSpeaking
"""The text of the line a stop cut, or why nothing was cut: nothing played, waited or rendered, or only held, waiting
or rendered sentences were dropped."""

type Renderer = Callable[[str, tuple[str, ...]], Awaitable[RenderedSentence | VoiceFailure | None]]
"""Begins the sound of a sentence in the first of the voices its agent kept at accept that the speech service offers
(none kept for the configured voice) and answers with its first chunk; why the voice failed when it makes none; nothing
when the agent may not speak, which no failure of the voice explains."""


type CanBeAsked = Callable[[tuple[str, ...]], bool]
"""Whether speech can be asked for a sentence in the voices its agent kept at accept, as far as it is known without
asking: raises `VoiceRefusedError` when the voices refuse it, and no when no token is held to ask with."""


@dataclass(frozen=True)
class Voicing:
    """How an agent's sentence gets its sound while speaking is on: `render` makes it, and `can_be_asked` is what is
    known of it before the floor is taken."""

    render: Renderer
    can_be_asked: CanBeAsked


type VoicesOffered = Callable[[tuple[str, ...]], Awaitable[bool]]
"""Whether the speech service offers one of the voices an agent kept at accept, the configured one for none, ready
now."""


@dataclass(frozen=True)
class AgentHold:
    """The hold that stops or stands over an agent's queue: its id, the voice of the sentence it keeps, none when no
    sentence had started or a voice failure cut it, and the seconds that sentence has played when the hold is read,
    on the server's clock (a sentence that plays to its end keeps running until its end, then its whole length),
    whether that sentence plays to its end, and the milliseconds at which the words of its marks end by now, none when
    it plays to its end or nothing plays."""

    hold_id: str
    voice_id: str | None
    played_seconds: float
    plays_out: bool
    word_ends_ms: tuple[int, ...]


@dataclass(frozen=True)
class EndedHold:
    """A hold that ended and how: its id, the seconds its started sentence had played, none when no sentence had
    started, and the timer of its line, which the receiver ends."""

    id: str
    ending: HoldEnd
    played_seconds: float | None
    timer: StepTimer


class Turn(StrEnum):
    """What a person's turn tells the floor of an agent that hears them: it began, its voice lasted the bound, the
    words it has said so far, its finished line (which ends it), a finished line of an earlier item than the turn that
    stands (which ends nothing) or its end."""

    BEGAN = "began"
    LASTED = "lasted"
    WORDS = "words"
    LINE = "line"
    EARLIER_LINE = "earlier_line"
    ENDED = "ended"


class HoldChange(StrEnum):
    """What a person's turn did to the hold over an agent: nothing, a hold arose, a voice that began after a waiting
    choice voided it and a new hold stands at the same place, or the words of the hold's talk-over changed what the
    hold's window reads (its first word, which ends it being wordless, or a rise of its `worded_changes`)."""

    NONE = "none"
    ARISEN = "arisen"
    VOIDED = "voided"
    WORDS_HEARD = "words_heard"


class Speaking:
    """The floors of the joined agents' sentences. `start` shows a sentence that begins to play, `ended` tells the line
    of the playing one and how it ended, before the next one starts, and `write` posts a sentence that takes its turn as
    a line.
    `start` also says whether the sentence starts at once after a sentence that was continued into it. `hold_ended`
    tells that the hold over the agent's queue ended and how, after the line of the sentence it cut was shown, and
    `hold_placed` that a hold that was stopping its sentence is placed.
    `sound_ended` tells that the sound of a sentence that a hold kept ends at the seats, and `choice_played` that a
    continue or a wordless hold's going on played, with the sentence to play again from its start when no seat heard a
    word of it.
    `state_changed` tells that what an agent's speaking states changed, maybe with no line: the `place_floor` of one of
    the agents joined in a room, which `joined_in` gives, turned free, or a wait for the clock's answer to a resume
    ended.
    `in_own_turn` runs a step of an agent's queue, such as showing a started sentence, without holding its speaker's
    answer back behind a browser's blocked write; each step finds whether an end or a stop came first."""

    def __init__(
        self,
        voices: VoiceStore,
        deadlines: Deadlines,
        clock: SentenceClock,
        start: Callable[[DialedAgent, QueuedSentence, bool], Coroutine[None, None, None]],
        ended: Callable[[DialedAgent, str, SentenceEnd], None],
        write: Callable[[DialedAgent, str], Awaitable[None]],
        hold_ended: Callable[[DialedAgent, EndedHold], None],
        hold_placed: Callable[[DialedAgent], None],
        sound_ended: Callable[[DialedAgent], None],
        choice_played: Callable[[DialedAgent, QueuedSentence | None], Coroutine[None, None, None]],
        in_own_turn: Callable[[DialedAgent, Coroutine[None, None, None]], None],
        joined_in: Callable[[str], list[DialedAgent]],
        state_changed: Callable[[DialedAgent], None],
    ) -> None:
        self._voices = voices
        self._deadlines = deadlines
        self._clock = clock
        self._timed_ends: dict[str, QueuedSentence] = {}
        self._stopping = Stopping(deadlines, StoppingCallbacks(self._sized, ended, hold_placed))
        deadlines.register(DeadlineKind.SENTENCE_END, self._played)
        deadlines.register(DeadlineKind.HOLD_REPORTS, self._report_bound_passed)
        deadlines.register(DeadlineKind.VOICE_RELEASE, self._release_played)
        self._start = start
        self._ended = ended
        self._write = write
        self._hold_ended = hold_ended
        self._sound_ended = sound_ended
        self._choice_played = choice_played
        self._in_own_turn = in_own_turn
        self._state_changed = state_changed
        self._queues: dict[str, SpeakingQueue] = {}
        self._place_floors = PlaceFloors(lambda room_id: _floors_of(self._queues_in(room_id)), joined_in, state_changed)

    async def speak(
        self,
        agent: DialedAgent,
        text: str,
        render: Renderer,
        mood: FigureMood | None,
        interrupted: NamedHold | None = None,
        *,
        keeps_queue: bool = False,
    ) -> SpeakResult:
        """Begin the sentence's sound, which plays with `mood`, and keep it as it grows, starting the sentence at once
        when the agent is silent, else after the ones before it. While another agent of its room has the floor the
        sentence is refused `taken` and nothing changes, which is decided before anything is awaited. A sentence that
        names the hold over the agent's queue (`interrupted`) drops the held rest, cuts the held sentence that had
        started and starts, once its sound began and once no person of the hold's talk-over speaks; with `keeps_queue`
        the queued sentences play after it instead of being dropped. Answers when it starts that it plays, that it was
        written when its voice failed before any sound, or why it never does: no sound came for a reason that is no
        failure of the voice, a stop or a later choice dropped it while it was rendered or waited, or an end dropped the
        agent's queue meanwhile, which a rejoin or a resume does not undo. A stop or an end drops the sentence too, and
        a continue refuses it as no hold that stands."""
        queue = self._queues.get(agent.agent_id) or SpeakingQueue(agent, self._place_floors.new_floor(agent.room_id))
        ticket = self._begin_sentence(queue)
        if isinstance(ticket, SpeakRefusal):
            return ticket
        floor = queue.floor
        try:
            rendered = await render(text, agent.voices)
        finally:
            refusal = floor.render_ended(ticket, None if interrupted is None else interrupted.id)
        if rendered is None:
            return AgentRefusal.UNAVAILABLE
        dropped = AgentRefusal.GONE if self._queues.get(agent.agent_id) is not queue else refusal
        if dropped is not None:
            await _close(rendered)
            return dropped
        answer: asyncio.Future[SpeakResult] = asyncio.get_running_loop().create_future()
        if interrupted is None:
            sentence = self._sentence(queue, text, mood, rendered, answer)
            starts_at_once = _nothing_stands(floor)
            self._enter(agent, floor, sentence, reply=False)
            return await self._started_or_waiting(agent, queue, sentence, starts_at_once=starts_at_once)
        ending: HoldChoice = HoldEnding.SAID_THEN_CONTINUED if keeps_queue else HoldEnding.ANSWERED
        steps = floor.end_hold(ending, told_changes=interrupted.told_changes)
        if isinstance(steps, Stale):
            await _close(rendered)
            return SpeakRefusal.STALE
        self._void_waiting_call(queue)
        sentence = self._sentence(queue, text, mood, rendered, answer)
        if floor.choice_waits:
            queue.waiting_call = WaitingSpeak(interrupted.id, ending, sentence)
            floor.enter(sentence, reply=True)
            return await _answered_after_waiting(agent, answer)
        return await self._answered_the_hold(agent, queue, sentence, interrupted.id, ending, steps)

    def _begin_sentence(self, queue: SpeakingQueue) -> RenderTicket | SpeakRefusal:
        """The render of a sentence of the queue's agent begins unless another agent of its room has the floor; each
        hold that gives way to it ends as at its agent's stop, whose sound ends at every seat."""
        speaker = queue.agent
        room = self._queues_in(speaker.room_id) | {speaker.agent_id: queue}
        # A floor names no hold once it gave way.
        holds = {agent_id: other.hold_id for agent_id, other in room.items()}
        begun = begin_sentence(speaker.agent_id, _floors_of(room))
        _end_silence(queue, taken=begun is SpeakRefusal.TAKEN)
        if begun is SpeakRefusal.TAKEN:
            return begun
        self._queues[speaker.agent_id] = queue
        for agent_id, dropped in begun.dropped.items():
            self._end_stopped(room[agent_id], holds[agent_id], dropped)
            self._sound_ended(room[agent_id].agent)
        return begun.ticket

    def place_floor(self, agent: DialedAgent) -> PlaceFloor:
        """What `place_floor` states to the agent now."""
        return self._place_floors.stated_to(agent)

    def _queues_in(self, room_id: str) -> dict[str, SpeakingQueue]:
        return {agent_id: queue for agent_id, queue in self._queues.items() if queue.agent.room_id == room_id}

    async def _answered_the_hold(
        self,
        agent: DialedAgent,
        queue: SpeakingQueue,
        sentence: WaitingSentence,
        hold_id: str,
        ending: HoldChoice,
        steps: tuple[HoldStep[WaitingSentence], ...],
    ) -> SpeakResult:
        """The sentence that names the hold answers it at once: the held rest is dropped and the hold is over, and the
        sentence is entered as the reply, which with `keeps_queue` goes ahead of the queue; it starts at once, once
        nothing of the agent plays."""
        floor = queue.floor
        self._carry_out_choice(agent, queue, hold_id, ending, steps)
        floor.answer_goes_on()
        self._sound_ended(agent)
        starts_at_once = _nothing_stands(floor)
        self._enter(agent, floor, sentence, reply=True)
        if ending is HoldEnding.SAID_THEN_CONTINUED:
            floor.reply_ended()
        return await self._started_or_waiting(agent, queue, sentence, starts_at_once=starts_at_once)

    def _enter(
        self, agent: DialedAgent, floor: Floor[WaitingSentence], sentence: WaitingSentence, *, reply: bool
    ) -> None:
        """Enter the sentence on the floor, as a line or into the queue, and tell the clock."""
        floor.enter(sentence, reply=reply)
        self._clock.entered(agent, spoken_waiting(floor))

    async def _started_or_waiting(
        self, agent: DialedAgent, queue: SpeakingQueue, sentence: WaitingSentence, *, starts_at_once: bool
    ) -> SpeakResult:
        """The speaker's answer to an entered sentence: it starts at once, or when the ones before it have played."""
        if not (starts_at_once and self._may_start(agent, queue, sentence)):
            return await _answered_after_waiting(agent, sentence.answer)
        queue.floor.next_start()
        if isinstance(sentence, WrittenSentence):
            await self._written(agent, queue, sentence)
            if queue.floor.waiting:
                self._in_own_turn(agent, self._advance(agent, queue))
        else:
            self._in_own_turn(agent, self._begin(agent, queue, sentence))
        return await sentence.answer

    def _may_start(self, agent: DialedAgent, queue: SpeakingQueue, head: WaitingSentence) -> bool:
        """Whether the first waiting sentence starts now: a written one does, a spoken one when the clock says so. A
        later answer starts it, and nobody asks again while that question stands."""
        if isinstance(head, WrittenSentence):
            return True
        if queue.asked_start is not None:
            return False
        if (asked := self._clock.start(agent, spoken_waiting(queue.floor))) is None:
            return True
        queue.asked_start = asked
        asked.add_done_callback(partial(self._start_answered, agent, queue, head))
        return False

    def _start_answered(
        self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence, asked: asyncio.Future[None]
    ) -> None:
        if queue.asked_start is not asked:
            return
        queue.asked_start = None
        queue.floor.next_start()
        self._in_own_turn(agent, self._begin(agent, queue, sentence))

    def _sentence(
        self,
        queue: SpeakingQueue,
        text: str,
        mood: FigureMood | None,
        rendered: RenderedSentence | VoiceFailure,
        answer: asyncio.Future[SpeakResult],
    ) -> WaitingSentence:
        return (
            WrittenSentence(text, answer)
            if isinstance(rendered, VoiceFailure)
            else self._queued(queue, text, mood, rendered, answer)
        )

    def _queued(
        self,
        queue: SpeakingQueue,
        text: str,
        mood: FigureMood | None,
        rendered: RenderedSentence,
        answer: asyncio.Future[SpeakResult],
    ) -> QueuedSentence:
        voice = self._voices.open(queue.agent.room_id, queue.agent.agent_id)
        voice.append(rendered.first.audio)
        sound = ArrivedSound(rendered.first.seconds)
        ended: asyncio.Future[int | VoiceFailure] = asyncio.get_running_loop().create_future()
        marks = SoundMarks()
        filling = asyncio.ensure_future(
            fill(
                voice,
                ended,
                marks,
                rendered.rest,
                lambda seconds: queue.sound_arrived(sentence, seconds, self._deadlines.now()),
            )
        )
        sentence = QueuedSentence(
            text, mood, voice, sound, marks, ended, filling, answer, rendered.sound_format, current_traceparent()
        )
        return sentence

    def stop(self, agent: DialedAgent, interrupted: str | None = None, told_changes: int | None = None) -> StopResult:
        """Cut the sentence the agent plays, or the held one that had started, and drop every other sentence of it,
        rendered, waiting or held, each answered as stopped, which ends the hold; a continue that waits is answered as
        no hold that stands. The cut sentence's text, or that nothing but held, waiting or rendered sentences were
        dropped, or why nothing was cut: nothing plays, waits or renders, `interrupted` names a hold that does not
        stand, or `told_changes` is below the words' changes. The agent speaks again at its next sentence."""
        queue = self._queues.get(agent.agent_id)
        if queue is None:
            return StopSpeakingRefusal.NOTHING_PLAYING if interrupted is None else StopSpeakingRefusal.NOT_INTERRUPTED
        started = queue.started
        hold_id = queue.hold_id
        heard_text = None if started is None else started.text
        # The floor's hold is over while a resume is asked, and its place still says how far the sentence was heard.
        resume_waits = queue.asked_resume is not None
        place = queue.floor.place if resume_waits else hold_place(heard_text, None)
        stopped = queue.floor.stop(interrupted, place, told_changes)
        if isinstance(stopped, StopSpeakingRefusal):
            return stopped
        self._end_stopped(queue, hold_id, stopped)
        if resume_waits:
            self._state_changed(agent)
        return DroppedSpeaking(dropped=True) if stopped.cut is None else stopped.cut

    def _end_stopped(self, queue: SpeakingQueue, hold_id: str | None, stopped: Drop[WaitingSentence]) -> None:
        """Carry out what the floor dropped at a stop, the agent's own or that of a hold that gave way: the waiting
        calls are answered, the cut line enters and the hold `hold_id`, if one stood, ends as stopped. The started
        sentence's sound is gone with it, so the floor is told at once that it ended."""
        self._end_waiting_call(queue, ContinueSpeakingRefusal.NOT_INTERRUPTED)
        self._carry_out(queue.agent, queue, stopped)
        entered = self._stopping.settle_finishing(queue)
        self._hold_over(queue.agent, queue, hold_id, HoldEnd.STOPPED, started=stopped.sentence is not None or entered)

    def speak_refusal(self, agent: DialedAgent, interrupted: NamedHold | None) -> SpeakRefusal | None:
        """Why a sentence that names a hold, or none, is refused: the agent is held and the sentence names none, the
        hold it names does not stand, or its decision was told fewer words' changes than counted."""
        queue = self._queues.get(agent.agent_id)
        if interrupted is None:
            return None if queue is None else queue.floor.speak_refusal(None)
        if queue is None:
            return SpeakRefusal.NOT_INTERRUPTED
        return queue.floor.speak_refusal(interrupted.id, interrupted.told_changes)

    def current_hold(self, agent: DialedAgent) -> AgentHold | None:
        """The hold that stops or stands over the agent's queue, none while it is not held."""
        queue = self._queues.get(agent.agent_id)
        if queue is None or (hold_id := queue.hold_id) is None:
            return None
        sentence = queue.started if queue.finishing is None else queue.finishing.sentence
        voice_id = None if sentence is None else sentence.voice.id
        plays_out = queue.finishing is not None
        word_ends_ms = () if sentence is None or plays_out else sentence.marks.known_ends_ms(sentence.text)
        return AgentHold(hold_id, voice_id, queue.played_at(self._deadlines.now()), plays_out, word_ends_ms)

    def hold_of(self, agent: DialedAgent) -> Interrupted | None:
        """The hold that stands over the agent's queue with the place the floor states for it, and the count of the
        words' changes of its talk-over once a word was heard, none while it is not held or still stopping its
        sentence."""
        queue = self._queues.get(agent.agent_id)
        if queue is None or (hold_id := queue.floor.hold_id) is None:
            return None
        floor = queue.floor
        return Interrupted(
            id=hold_id,
            place=floor.place,
            wordless=floor.wordless,
            worded_changes=None if floor.wordless else floor.worded_changes or None,
        )

    def may_go_on(self, agent: DialedAgent, hold_id: str) -> bool:
        """Whether the hold `hold_id` stands, wordless, and the floor knows nobody who speaks."""
        queue = self._queues.get(agent.agent_id)
        return queue is not None and queue.floor.hold_id == hold_id and queue.floor.may_go_on

    def plays(self, agent: DialedAgent) -> bool:
        """Whether a sentence of the agent plays now: not one that waits, is held, waits for the clock to go on or is
        still being rendered."""
        queue = self._queues.get(agent.agent_id)
        return queue is not None and queue.asked_resume is None and (queue.floor.plays or queue.finishing is not None)

    def is_speaking(self, agent: DialedAgent) -> bool:
        """Whether a sentence of the agent plays, waits or is still being rendered, which counts as waiting."""
        queue = self._queues.get(agent.agent_id)
        return queue is not None and (
            queue.floor.playing is not None or bool(queue.floor.waiting) or queue.floor.renders > 0
        )

    def turn(self, agent: DialedAgent, key: PeerId, event: Turn, text: str = "") -> HoldChange:
        """Tell the agent's floor what a person's turn did, `text` being its words or its finished line; whether a hold
        arises with it, or voids the choice that waits and a new hold stands. A choice that waits plays in the step of
        the event that lets it. An agent that never spoke has no floor, and the people speaking then are counted when it
        has."""
        queue = self._queues.get(agent.agent_id)
        if queue is None:
            return HoldChange.NONE
        previous = queue.hold_id
        change = HoldChange.NONE
        if _hears(queue.floor, key, event, text):
            voids = queue.waiting_call is not None or queue.asked_resume is not None
            change = HoldChange.VOIDED if voids else HoldChange.ARISEN
        if change is HoldChange.VOIDED:
            self._void_waiting_call(queue)
            self._hold_over(agent, queue, previous, HoldEnd.VOIDED, started=queue.started is not None)
        if (call := queue.waiting_call) is not None and queue.floor.choice_may_play:
            self._play_waiting(agent, queue, call)
        return change

    def hold(self, agent: DialedAgent, hold_id: str) -> None:
        """A hold arises over the agent under `hold_id` (`Stopping.hold`): no waiting sentence starts until a continue
        lets them go on or a stop or a sentence that names the id drops them."""
        queue = self._queues[agent.agent_id]
        queue.asked_start = None
        self._clock.hold(agent, self._stopping.hold(queue, hold_id))

    def held_again(self, agent: DialedAgent, hold_id: str) -> None:
        """A voice that voided the waiting choice holds the agent again: the new hold at the same place is given its id
        (`Stopping.held_again`)."""
        self._stopping.held_again(self._queues[agent.agent_id], hold_id)
        self._clock.hold(agent, 0)

    def place(self, agent: DialedAgent, hold_id: str, heard: float | EmptyAudience | None) -> None:
        """The sound of the sentence the hold `hold_id` stops has stopped in every seat, or the report bound passed
        (`Stopping.place`)."""
        self._stopping.place(self._queues[agent.agent_id], hold_id, heard)

    async def _report_bound_passed(self, agent_id: str) -> None:  # NOSONAR(S7503) the deadlines await it
        self._stopping.report_bound_passed(self._queues[agent_id])

    async def continue_speaking(
        self, agent: DialedAgent, interrupted: NamedHold, *, finish: bool = False
    ) -> ContinueResult:
        """End the hold `interrupted` names: the held sentence that had started plays on, its end timed from the time it
        has played, then the queue, or with `finish` only its rest and the queue is dropped; the refusal when no such
        hold stands or its decision was told fewer words' changes than counted. The answer comes when the sentence
        plays, which waits while a person of the hold's talk-over speaks. A held sentence that no seat heard a word of
        plays again from its start, its end timed from its whole length, and is answered. When the sentence clock makes
        the held sentence wait, the answer comes at the clock's."""
        queue = self._queues.get(agent.agent_id)
        if queue is None:
            return ContinueSpeakingRefusal.NOT_INTERRUPTED
        ending: HoldChoice = HoldEnding.FINISHED if finish else HoldEnding.CONTINUED
        steps = queue.floor.continue_speaking(interrupted.id, finish=finish, told_changes=interrupted.told_changes)
        if isinstance(steps, ContinueSpeakingRefusal):
            return steps
        self._void_waiting_call(queue)
        if queue.floor.choice_waits:
            answer: asyncio.Future[ContinueResult] = asyncio.get_running_loop().create_future()
            queue.waiting_call = WaitingContinue(interrupted.id, ending, answer)
            return await answer
        outcome = self._carry_out_choice(agent, queue, interrupted.id, ending, steps)
        if isinstance(outcome, AskedResume):
            return await outcome.answer
        await self._choice_played(agent, outcome)
        return None

    async def go_on(self, agent: DialedAgent, hold_id: str) -> None:
        """End the wordless hold `hold_id`, which stands (`may_go_on`), as a continue does, and tell the seats."""
        queue = self._queues[agent.agent_id]
        steps = queue.floor.go_on()
        queue.floor.answer_goes_on()
        outcome = self._carry_out_choice(agent, queue, hold_id, HoldEnding.WENT_ON, steps)
        if not isinstance(outcome, AskedResume):
            await self._choice_played(agent, outcome)

    def _play_waiting(self, agent: DialedAgent, queue: SpeakingQueue, call: WaitingCall) -> None:
        """No person of the hold's talk-over speaks any more: the choice that waited plays, its call is answered, the
        hold is over, and the seats are told as for the choice."""
        queue.waiting_call = None
        steps = queue.floor.play_choice()
        # The held rest is timed only once no hold stands (`_sized`).
        queue.floor.answer_goes_on()
        if isinstance(call, WaitingContinue):
            outcome = self._carry_out_choice(agent, queue, call.hold_id, call.ending, steps, call.answer)
            if not isinstance(outcome, AskedResume):
                _resolve(call.answer, None)
                self._in_own_turn(agent, self._choice_played(agent, outcome))
            return
        self._sound_ended(agent)
        self._carry_out_choice(agent, queue, call.hold_id, call.ending, steps)
        if call.ending is HoldEnding.SAID_THEN_CONTINUED:
            queue.floor.reply_ended()

    def _carry_out_choice(
        self,
        agent: DialedAgent,
        queue: SpeakingQueue,
        hold_id: str,
        ending: HoldEnding,
        steps: tuple[HoldStep[WaitingSentence], ...],
        answer: asyncio.Future[ContinueResult] | None = None,
    ) -> QueuedSentence | AskedResume | None:
        """The hold `hold_id` ended with `ending` and the floor's `steps`: the sentences it drops are answered stopped
        and the held one it cuts enters its line; the held sentence that had started plays on, its end timed from the
        time it has played, then the queue; one that no seat heard a word of is answered, to play again from its
        start. When the clock makes the held sentence wait, the asked resume is returned, and `answer`, or else a new
        future, is what its continue awaits."""
        heard_to = queue.floor.place.heard_to
        dropped = next((step for step in steps if isinstance(step, Drop)), Drop(None, (), None))
        resumed = spoken(next((step.sentence for step in steps if isinstance(step, PlayOn)), None))
        self._carry_out(agent, queue, dropped)
        self._hold_over(
            agent, queue, hold_id, HoldEnd(ending), started=resumed is not None or dropped.sentence is not None
        )
        if resumed is None:
            if queue.floor.waiting:
                self._in_own_turn(agent, self._advance(agent, queue))
            return None
        replays = heard_to == 0
        if (asked := self._clock.resume(agent, resumed)) is None:
            self._resume(agent, queue, resumed, replays=replays)
            return resumed if replays else None
        question = AskedResume(resumed, replays, answer or asyncio.get_running_loop().create_future())
        queue.asked_resume = question
        asked.add_done_callback(lambda _answered: self._resume_answered(agent, queue, question))
        return question

    def _resume(self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence, *, replays: bool) -> None:
        """The held sentence goes on now, or plays again from its start, and its end is timed."""
        if replays:
            queue.played = 0.0
        queue.resumed_at = self._deadlines.now()
        self._sized(agent, queue, sentence)

    def _resume_answered(self, agent: DialedAgent, queue: SpeakingQueue, question: AskedResume) -> None:
        if queue.asked_resume is not question:
            return
        queue.asked_resume = None
        self._resume(agent, queue, question.sentence, replays=question.replays)
        self._state_changed(agent)
        _resolve(question.answer, None)
        self._in_own_turn(agent, self._choice_played(agent, question.sentence if question.replays else None))

    def _void_waiting_call(self, queue: SpeakingQueue) -> None:
        """The call that waited is void, because a later choice replaced it or a voice that began after it holds the
        agent again: it is answered as no hold that stands, and the sentence it entered as its reply is dropped. A
        resume the clock was asked for is void with it."""
        _void_asked_resume(queue, ContinueSpeakingRefusal.NOT_INTERRUPTED)
        call, queue.waiting_call = queue.waiting_call, None
        if isinstance(call, WaitingContinue):
            _resolve(call.answer, ContinueSpeakingRefusal.NOT_INTERRUPTED)
        elif call is not None:
            self._drop(queue.agent, call.reply, SpeakRefusal.NOT_INTERRUPTED)

    def _end_waiting_call(self, queue: SpeakingQueue, refusal: ContinueResult) -> None:
        """A stop or an end ends the hold: a continue that waited, for the talk-over or the clock, is answered with
        `refusal`, and what the clock was asked is void. A speak that waited is among the sentences the floor drops,
        which the stop or the end answers."""
        queue.asked_start = None
        _void_asked_resume(queue, refusal)
        call, queue.waiting_call = queue.waiting_call, None
        if isinstance(call, WaitingContinue):
            _resolve(call.answer, refusal)

    def _hold_over(
        self, agent: DialedAgent, queue: SpeakingQueue, hold_id: str | None, ending: HoldEnd, *, started: bool
    ) -> None:
        """The hold `hold_id` ended, if one stood or was stopping its sentence: its end is told, with the seconds its
        started sentence had played, and the seats' report bound is over."""
        if hold_id is None:
            return
        timer = self._stopping.over(queue, hold_id)
        self._hold_ended(agent, EndedHold(hold_id, ending, queue.played if started else None, timer))

    def _carry_out(self, agent: DialedAgent, queue: SpeakingQueue, dropped: Drop[WaitingSentence]) -> None:
        """Cut the started sentence and drop every waiting one, each answered stopped, as a stop or an answer to the
        hold decided; the sound of each is gone. The cut sentence enters the line the floor gives it, none when no seat
        heard a word."""
        self._deadlines.cancel(DeadlineKind.SENTENCE_END, agent.agent_id)
        for sentence in dropped.waiting:
            self._drop(agent, sentence, SpeakRefusal.STOPPED)
        if (cut := spoken(dropped.sentence)) is not None:
            self._discard(agent, cut)
            queue.floor.sentence_ended()
            if dropped.cut is not None:
                self._ended(agent, dropped.cut, SentenceEnd.CUT)

    def is_full(self, agent: DialedAgent) -> bool:
        """Whether as many sentences already wait behind the agent's playing one or are being rendered for its queue as
        it may keep."""
        queue = self._queues.get(agent.agent_id)
        return queue is not None and len(queue.floor.waiting) + queue.floor.renders >= SENTENCES_WAITING_PER_AGENT

    def speaks(self, agent: DialedAgent) -> bool:
        """Whether the agent's speaking has not ended since its first sentence."""
        return agent.agent_id in self._queues

    def stands(self, agent: DialedAgent, sentence: QueuedSentence) -> bool:
        """Whether the sentence is the one the agent's queue plays now or holds, no end or stop having dropped it."""
        queue = self._queues.get(agent.agent_id)
        return queue is not None and queue.floor.playing is sentence

    def end(self, agent: DialedAgent) -> bool:
        """The agent's removal, leave, pause, lease end or call end: drop its queue and its sounds at once, each
        sentence and each waiting continue answered as no active place; whether that leaves a sound standing at the
        seats, that of a sentence that had started or one a hold keeps paused."""
        queue = self._queues.get(agent.agent_id)
        self._timed_ends.pop(agent.agent_id, None)
        hold_id = None if queue is None else queue.hold_id
        sound_stands = queue is not None and (hold_id is not None or queue.started is not None)
        if queue is not None:
            self._deadlines.cancel(DeadlineKind.SENTENCE_END, agent.agent_id)
            started = queue.started
            self._drop_every_sentence(agent, queue)
            entered = self._stopping.settle_finishing(queue)
            self._hold_over(agent, queue, hold_id, HoldEnd.ENDED, started=started is not None or entered)
            # Only now, so that the other agents still read `taken` when the drop first calls the floor.
            del self._queues[agent.agent_id]
        for voice_id in self._voices.ids_of(agent.room_id, agent.agent_id):
            self._deadlines.cancel(DeadlineKind.VOICE_RELEASE, voice_id)
        self._voices.forget_speaker(agent.room_id, agent.agent_id)
        return sound_stands

    def _drop_every_sentence(self, agent: DialedAgent, queue: SpeakingQueue) -> None:
        """The queue's playing sentence ends cut and each waiting sentence and waiting continue is answered as no active
        place."""
        started = queue.started
        line = None if started is None else queue.line_of(started)
        dropped = queue.floor.stop(None, hold_place(None, None))
        for sentence in () if isinstance(dropped, StopSpeakingRefusal) else dropped.waiting:
            self._drop(agent, sentence, AgentRefusal.GONE)
        self._end_waiting_call(queue, AgentRefusal.GONE)
        if started is not None:
            self._discard(agent, started)
            if line is not None:
                self._ended(agent, line, SentenceEnd.CUT)

    def _begin(
        self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence, *, at_once: bool = False
    ) -> Coroutine[None, None, None]:
        """Answer the sentence's speaker now and set its end once its sound's length or failure is known; the returned
        announcement shows it. `at_once` says it starts the moment a sentence continued into it."""
        queue.played = 0.0
        queue.resumed_at = self._deadlines.now()
        _answer(sentence, SpeakStarted.SPOKEN)
        if sentence.ended.done():
            self._sized(agent, queue, sentence)
        else:
            sentence.ended.add_done_callback(lambda _ended: self._sized(agent, queue, sentence))
        return self._start(agent, sentence, at_once)

    def _sized(self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence) -> None:
        """A sound that came whole ends when its length has run out of the time the sentence has played; one that broke
        off ends, cut, at once; one whose length is not known yet is timed when it is. A held sentence's end is never
        timed, nor is that of one whose resume is unanswered: it enters cut when its sound breaks off, and the hold
        stands over the queue or the continue is answered. A sentence a stopping hold keeps ends no way before the hold
        is placed, which settles it."""
        if self._queues.get(agent.agent_id) is not queue or not sentence.ended.done() or queue.stopping is not None:
            return
        outcome = sentence.ended.result()
        asked = queue.asked_resume
        if queue.floor.playing is sentence and (queue.floor.holding or asked is not None):
            if isinstance(outcome, VoiceFailure):
                self._give_up_unheard(agent, queue, sentence)
            return
        if not queue.plays(sentence):
            return
        if isinstance(outcome, VoiceFailure):
            self._in_own_turn(agent, self._cut(agent, sentence))
            return
        remaining = queue.remainder(outcome, self._deadlines.now())
        self._timed_ends[agent.agent_id] = sentence
        self._deadlines.set(DeadlineKind.SENTENCE_END, agent.agent_id, max(remaining, 0))

    def _give_up_unheard(self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence) -> None:
        """The sound of the sentence that does not play broke off: it enters cut and is given up. A continue that waits
        for the clock is answered that it went on, its seats are told, and the queue goes on."""
        line = queue.line_of(sentence)
        asked, queue.asked_resume = queue.asked_resume, None
        queue.floor.sentence_ended()
        self._discard(agent, sentence)
        if asked is not None:
            _start_silence(queue)
        if line is not None:
            self._ended(agent, line, SentenceEnd.CUT)
        if asked is not None:
            self._state_changed(agent)
            _resolve(asked.answer, None)
            self._in_own_turn(agent, self._choice_played(agent, None))
            if queue.floor.waiting:
                self._in_own_turn(agent, self._advance(agent, queue))

    async def _played(self, agent_id: str) -> None:
        queue = self._queues[agent_id]
        if (play_out := queue.finishing) is not None:
            self._played_out(queue, play_out)
            return
        sentence = self._timed_ends.pop(agent_id)
        continues = any(isinstance(waiting, QueuedSentence) for waiting in queue.floor.waiting)
        await self._finish(queue.agent, queue, sentence, SentenceEnd.CONTINUED if continues else SentenceEnd.PLAYED)

    def _played_out(self, queue: SpeakingQueue, play_out: PlayOut) -> None:
        """The sentence a stopping hold lets play to its end ended: its sound is due to be released and the floor is
        told."""
        queue.played = play_out.whole_seconds
        queue.resumed_at = None
        self._release_later(play_out.sentence)
        queue.floor.sentence_ended()
        self._stopping.sentence_played_out(queue)

    async def _cut(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        queue = self._queues.get(agent.agent_id)
        if queue is None or not queue.plays(sentence):
            return
        self._clock.drop(agent, sentence)
        await self._finish(agent, queue, sentence, SentenceEnd.CUT)

    async def _finish(
        self, agent: DialedAgent, queue: SpeakingQueue, sentence: QueuedSentence, end: SentenceEnd
    ) -> None:
        if end is SentenceEnd.CUT:
            self._voices.release(sentence.voice.id)
        else:
            self._release_later(sentence)
        queue.floor.sentence_ended()
        _start_silence(queue)
        self._ended(agent, sentence.text, end)
        await self._advance(agent, queue, at_once=end is SentenceEnd.CONTINUED)

    def _release_later(self, sentence: QueuedSentence) -> None:
        """The sentence played to its end, so a seat that learns of it late still fetches its sound for a moment."""
        self._deadlines.set(DeadlineKind.VOICE_RELEASE, sentence.voice.id, PLAYED_VOICE_KEPT_SECONDS)

    async def _release_played(self, voice_id: str) -> None:  # NOSONAR(S7503) the deadlines await it
        self._voices.release(voice_id)

    def _drop(self, agent: DialedAgent, sentence: WaitingSentence, refusal: SpeakResult) -> None:
        """Drop the sentence's sound and answer its speaker `refusal`."""
        if isinstance(sentence, QueuedSentence):
            self._discard(agent, sentence)
        _answer(sentence, refusal)

    def _discard(self, agent: DialedAgent, sentence: QueuedSentence) -> None:
        """Give the sentence up before it played out: stop rendering it, drop its sound and tell the clock."""
        sentence.filling.cancel()
        self._voices.release(sentence.voice.id)
        self._clock.drop(agent, sentence)

    async def _advance(self, agent: DialedAgent, queue: SpeakingQueue, *, at_once: bool = False) -> None:
        """Take the waiting sentences in turn as the floor starts them: write each one whose voice failed and start the
        first that has a sound, unless an end or a stop dropped them meanwhile. `at_once` says the first sound starts
        the moment a sentence continued into it, which a written one between does not change."""
        while (
            self._queues.get(agent.agent_id) is queue
            and not queue.floor.holding
            and (waiting := queue.floor.waiting)
            and self._may_start(agent, queue, following := waiting[0])
        ):
            queue.floor.next_start()
            if isinstance(following, QueuedSentence):
                await self._begin(agent, queue, following, at_once=at_once)
                return
            await self._written(agent, queue, following)

    async def _written(self, agent: DialedAgent, queue: SpeakingQueue, sentence: WrittenSentence) -> None:
        """Post the sentence as a line, then answer its speaker; a write that fails fails the speaker's call instead,
        so the answer never claims a line that did not stand, and the queue goes on. The floor is told it ended at once,
        for no sound plays. `write` enters the line into the windows before it first awaits, so no window read says the
        place is free without it."""
        queue.floor.sentence_ended()
        _start_silence(queue)
        try:
            await self._write(agent, sentence.text)
        except Exception as failure:
            if not sentence.answer.done():
                sentence.answer.set_exception(failure)
            return
        _answer(sentence, SpeakFallback.WRITTEN)


def _void_asked_resume(queue: SpeakingQueue, refusal: ContinueResult) -> None:
    """The resume the clock was asked for is void: its continue is answered `refusal`."""
    asked, queue.asked_resume = queue.asked_resume, None
    if asked is not None:
        _resolve(asked.answer, refusal)


def _start_silence(queue: SpeakingQueue) -> None:
    """A sentence of the queue's agent ended by itself: it is silent from now on when nothing of it plays, waits,
    renders or is held."""
    if _nothing_stands(queue.floor) and not queue.floor.renders:
        queue.silence = StepTimer(
            "agent_silence.ended",
            _STEPS,
            room_ref=room_reference(queue.agent.room_id),
            agent_id=queue.agent.agent_id,
        )


def _end_silence(queue: SpeakingQueue, *, taken: bool) -> None:
    """The queue's agent asks for the floor, which ends its silence, if one runs: refused when the floor is `taken`, by
    another agent that began meanwhile."""
    silence, queue.silence = queue.silence, None
    if silence is None:
        return
    if taken:
        silence.refuse(SpeakRefusal.TAKEN.value)
    silence.end()


async def _close(rendered: RenderedSentence | VoiceFailure) -> None:
    """Close the stream of a sound no sentence will play."""
    if isinstance(rendered, RenderedSentence):
        await rendered.rest.aclose()


async def _answered_after_waiting(agent: DialedAgent, answer: asyncio.Future[SpeakResult]) -> SpeakResult:
    """The speaker's answer to a sentence that waits behind others, which its caller waits on."""
    with StepTimer(
        "sentence_wait.ended", _STEPS, room_ref=room_reference(agent.room_id), agent_id=agent.agent_id
    ) as step:
        result = await answer
        if isinstance(result, AgentRefusal | SpeakRefusal):
            step.refuse(result.value)
    return result


def _answer(sentence: WaitingSentence, answer: SpeakResult) -> None:
    """Tell the sentence's speaker, unless the speaker gave up waiting."""
    _resolve(sentence.answer, answer)


def _resolve[Answer](answer: asyncio.Future[Answer], value: Answer) -> None:
    """Give the caller's answer, unless the caller gave up waiting: its choice stands as if it still waited."""
    if not answer.done():
        answer.set_result(value)


def _floors_of(queues: dict[str, SpeakingQueue]) -> dict[str, Floor[WaitingSentence]]:
    return {agent_id: queue.floor for agent_id, queue in queues.items()}


def _nothing_stands(floor: Floor[WaitingSentence]) -> bool:
    """Whether nothing of the agent plays, waits or holds, so a sentence entered now starts at once."""
    return floor.playing is None and not floor.waiting and not floor.holding


def _hears(floor: Floor[WaitingSentence], key: PeerId, event: Turn, text: str) -> bool:
    """Tell the floor the person's turn event, the turn's end being the one no other case names; whether a hold arises
    with it, or a waiting choice is void."""
    match event:
        case Turn.BEGAN:
            floor.utterance_began(key)
        case Turn.LASTED:
            return floor.hear_partial(key, "")
        case Turn.WORDS:
            return floor.hear_partial(key, text)
        case Turn.LINE:
            floor.hear_finished(key, text, ends_utterance=True)
            floor.utterance_ended(key)
        case Turn.EARLIER_LINE:
            floor.hear_finished(key, text, ends_utterance=False)
        case _:
            floor.utterance_ended(key)
    return False
