"""What a joined agent says aloud and how every seat of its room hears it: the agent's sentences in their queue
(`speaking.py`), the windows that say it (`speech_in_windows.py`) and the frames that tell the seats the agent's sound,
which are its voices, that a person holds it, that it goes on and that its sound ends. A hold over a playing sentence is
told to every seat at once and placed when the seats report their sound stopped (`hold_reports.py`)."""

from functools import partial
from typing import TYPE_CHECKING

import structlog
from agents.member import Interrupted, PlaceFloor, StopSpeakingRefusal

from hopin.participation.frames import (
    AgentContinuedFrame,
    AgentHeldFrame,
    AgentLineFrame,
    AgentStopFrame,
    AgentVoiceFrame,
)
from hopin.participation.hold_reports import HoldReport, HoldReports
from hopin.participation.sentence_sound import milliseconds
from hopin.participation.speaking import HoldChange, Speaking, StopResult, Turn
from hopin.participation.telling import send_in_room, voices_of
from hopin.participation.text import clean_line, one_line
from hopin.participation.vocabulary import AgentRefusal, NamedHold, SpeakFailure, VoiceRefusedError
from hopin.signaling.transition import failure_fields

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from hopin.participation.frames import ParticipationFrame
    from hopin.participation.hearing import HearingHandle
    from hopin.participation.participants import DialedAgent
    from hopin.participation.places import Places
    from hopin.participation.sentence_clock import SentenceClock
    from hopin.participation.sentence_sound import RenderedSentence
    from hopin.participation.shown_figures import ShownFigures
    from hopin.participation.speaking import AgentHold, EndedHold, VoicesOffered, Voicing
    from hopin.participation.speaking_queue import ContinueResult, QueuedSentence, SpeakResult
    from hopin.participation.speech_in_windows import SpeechInWindows
    from hopin.participation.vocabulary import FigureMood, VoiceFailure
    from hopin.participation.voice import VoiceStore
    from hopin.signaling.frames import PeerId
    from hopin.signaling.replay import Supersedes
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import FeatureTransitions, RoomView, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


def _tell_voice(agent: DialedAgent, sentence: QueuedSentence, view: RoomView, transition: Transition) -> None:
    """Tell every seat the voice of a sentence of the agent."""
    voice = AgentVoiceFrame(agent.agent_id, sentence.voice.id, sentence.mood)
    send_in_room(view, transition, view.members, voice, voices_of(agent))


def _held_frame(agent: DialedAgent, hold: AgentHold) -> AgentHeldFrame:
    return AgentHeldFrame(agent.agent_id, hold.hold_id, hold.plays_out, list(hold.word_ends_ms), hold.voice_id)


class AgentSpeech:
    """The speech of the agents of one participation. `write_line` posts a sentence whose voice failed as a chat line
    and `tell_room` sends a frame to every seat of an agent's room."""

    def __init__(
        self,
        voices: VoiceStore,
        deadlines: Deadlines,
        clock: SentenceClock,
        places: Places,
        speech: SpeechInWindows,
        figures: ShownFigures,
        write_line: Callable[[DialedAgent, str], Awaitable[None]],
        tell_room: Callable[[DialedAgent, ParticipationFrame, Supersedes | None], Awaitable[None]],
    ) -> None:
        self._places = places
        self._speech = speech
        self._figures = figures
        self._tell_room = tell_room
        self._transitions: FeatureTransitions
        self._speaking = Speaking(
            voices,
            deadlines,
            clock,
            self._sentence_started,
            speech.sentence_ended,
            write_line,
            self._hold_ended,
            self._hold_placed,
            self._sound_ended,
            self._tell_the_sound_goes_on,
            self._in_own_turn,
            places.joined_in,
            speech.state_changed,
        )
        self._reports = HoldReports(places, self._speaking.current_hold, self._speaking.place)
        speech.hear_turns_through(self._turn)

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    async def speak(
        self,
        agent: DialedAgent,
        text: str,
        voicing: Voicing | None,
        offered: VoicesOffered | None,
        mood: FigureMood | None,
        interrupted: NamedHold | None,
        *,
        keeps_queue: bool,
    ) -> SpeakResult:
        """Queue the agent's sentence, which plays with `mood`, behind its earlier ones once `voicing` made its sound,
        and answer that it plays when the sentence starts, not when it is queued; the refusal when the sentence cannot
        be spoken: no text, speaking off (no `voicing`), past the agent's waiting queue, no token to ask speech with,
        another agent of the room that has the floor, which changes nothing, or an end of its speaking meanwhile; a
        sound that could not be made is written as a line instead, and `offered` then says when the voice is back, which
        turns the window's voice available without a sentence. A held agent speaks only a sentence that names its hold
        as `interrupted`, and plays once no person of the hold's talk-over speaks. Any other speak ends the agent's
        thinking and its stated outcome."""
        if (refusal := self._speaking.speak_refusal(agent, interrupted)) is not None:
            return refusal
        sentence = clean_line(one_line(text))
        if sentence is None or voicing is None:
            failure = SpeakFailure.NO_TEXT if sentence is None else SpeakFailure.SPEAKING_OFF
            return await self._refuse_unspoken(agent, text, failure)
        if interrupted is None and self._speaking.is_full(agent):
            return await self._refuse_unspoken(agent, text, SpeakFailure.QUEUE_FULL)
        try:
            asked = self._speech.voice_can_be_asked(agent, text, voicing.can_be_asked)
        except VoiceRefusedError:
            await self._figures.end_turn_state(agent)
            raise
        if not asked:
            await self._figures.end_turn_state(agent)
            return AgentRefusal.UNAVAILABLE
        watched = self._speech.watching_voice(agent, voicing.render, offered)

        async def render_after_the_turn_state(
            text: str, voices: tuple[str, ...]
        ) -> RenderedSentence | VoiceFailure | None:
            await self._figures.end_turn_state(agent)
            return await watched(text, voices)

        return await self._speaking.speak(
            agent, sentence, render_after_the_turn_state, mood, interrupted, keeps_queue=keeps_queue
        )

    async def _refuse_unspoken(self, agent: DialedAgent, text: str, failure: SpeakFailure) -> AgentRefusal:
        """End the agent's thinking and its stated outcome, and answer that the sentence is never rendered."""
        await self._figures.end_turn_state(agent)
        return self._speech.speak_refused(agent, text, failure)

    async def stop(self, agent: DialedAgent, interrupted: str | None, told_changes: int | None) -> StopResult:
        """Cut the sentence the agent plays or holds in every seat and drop its others, which ends its hold and tells
        every seat the sound ends; the cut sentence's text, that only others were dropped, or why nothing was cut."""
        outcome = self._speaking.stop(agent, interrupted, told_changes)
        if not isinstance(outcome, StopSpeakingRefusal):
            await self._stop_sound(agent)
        return outcome

    async def continue_speaking(self, agent: DialedAgent, interrupted: NamedHold, *, finish: bool) -> ContinueResult:
        """End the hold `interrupted` names: the agent's held sentence goes on in every seat where it paused, then its
        queue, or, when no seat heard a word of it, plays again from its start in every seat; with `finish` its queue
        is dropped. The answer comes when it plays, which waits while a person of the hold's talk-over speaks; the
        refusal, or nothing when it goes on."""
        return await self._speaking.continue_speaking(agent, interrupted, finish=finish)

    def person_started(self, hop: HearingHandle) -> None:
        """A person starts speaking on the hop: each agent that hears the seat notes whether the turn began while it
        speaks or is held. Nothing holds an agent before the voice lasts (`voice_lasted`)."""
        self._speech.person_started(hop, self._is_speaking_or_held)

    async def voice_lasted(self, room_id: str, seat: PeerId) -> None:
        """A person's voice has lasted the bound: the windows say so, and each agent that hears the seat and speaks is
        held, which every seat is told (`_turn`)."""
        await self._speech.voice_lasted(room_id, seat, self._is_speaking_or_held)

    def hold_reported(self, peer_id: PeerId, report: HoldReport, view: RoomView, transition: Transition) -> None:
        """Keep what a seat reports of the hold on its player, which places a stopping hold once every seat told
        reported (`HoldReports.reported`)."""
        self._reports.reported(peer_id, report, view, transition)

    def hold_of(self, agent: DialedAgent) -> Interrupted | None:
        """The hold that stands over the agent and where it stopped it, none while it is not held."""
        return self._speaking.hold_of(agent)

    def place_floor(self, agent: DialedAgent) -> PlaceFloor:
        """Whether another agent of the agent's room has the floor."""
        return self._speaking.place_floor(agent)

    def plays(self, agent: DialedAgent) -> bool:
        """Whether a sentence of the agent plays now."""
        return self._speaking.plays(agent)

    def end(self, agent: DialedAgent) -> None:
        """The agent's removal, leave, lease end or call end, which closes its player in every seat."""
        self._speaking.end(agent)

    def park(self, agent: DialedAgent) -> None:
        """The agent's sponsor parked: its speaking ends, and a sound that stands ends in the seats that remain, whose
        player would otherwise play on while another agent speaks, or stay paused."""
        if self._speaking.end(agent):
            self._sound_ended(agent)

    def tell_held(self, view: RoomView, transition: Transition, agent: DialedAgent, peer_id: PeerId) -> None:
        """Tell a seat that joined that the agent is held or stopping, if it is; it is not waited for."""
        if (hold := self._speaking.current_hold(agent)) is not None:
            send_in_room(view, transition, [peer_id], _held_frame(agent, hold))

    def _turn(self, agent: DialedAgent, seat: PeerId, event: Turn, text: str) -> HoldChange:
        """A person's turn reaches the agent's floor; when a hold arises with it, the agent is held, or stopping its
        playing sentence, under the next id of its window, and a voice that began after the choice that waited voided
        it, a new hold stands at the same place under the next id; every seat is told the hold. A turn's end, or a line
        that ends one, may leave a wordless hold with nobody speaking, which then goes on. Whether the words of the turn
        changed what the hold's window reads."""
        before = self._speaking.hold_of(agent)
        change = self._speaking.turn(agent, seat, event, text)
        if change is not HoldChange.NONE:
            window = self._places.joined_at(agent.person, agent.room_id).window
            if change is HoldChange.ARISEN:
                self._speaking.hold(agent, window.new_hold_id())
            else:
                self._speaking.held_again(agent, window.new_hold_id())
            self._in_own_turn(agent, self._tell_held(agent, voiced=change is HoldChange.ARISEN))
            return change
        if event in {Turn.LINE, Turn.ENDED}:
            self._go_on_once_nobody_speaks(agent)
        after = self._speaking.hold_of(agent)
        return HoldChange.WORDS_HEARD if after is not None and after != before else HoldChange.NONE

    def _hold_placed(self, agent: DialedAgent) -> None:
        """The hold that was stopping the agent's sentence is placed: its window follows, and a wordless hold nobody
        speaks over goes on in a change of its own after that."""
        self._speech.state_changed(agent)
        self._go_on_once_nobody_speaks(agent)

    def _go_on_once_nobody_speaks(self, agent: DialedAgent) -> None:
        """Start, in a turn of its own, the going on of the wordless hold over the agent, when one stands."""
        hold = self._speaking.hold_of(agent)
        if hold is not None and hold.wordless:
            self._in_own_turn(agent, self._go_on(agent, hold.id))

    async def _go_on(self, agent: DialedAgent, hold_id: str) -> None:
        """The wordless hold goes on by itself when it still stands and nobody the agent hears speaks, as a continue
        would end it, and the window says which hold went on. Nothing awaits between the check and the end."""
        window = self._places.window_of(agent.person, agent.room_id)
        if window is None or not self._speaking.may_go_on(agent, hold_id) or not self._speech.may_go_on(agent):
            return
        window.hold_went_on(hold_id)
        await self._tell_the_sound_goes_on(agent, self._speaking.go_on(agent, hold_id))

    async def _tell_the_sound_goes_on(self, agent: DialedAgent, replay: QueuedSentence | None) -> None:
        """Tell every seat that the held sentence plays on, or, with a `replay`, that it plays again from its start."""
        if replay is None:
            await self._tell_room(agent, AgentContinuedFrame(agent.agent_id), None)
        else:
            await self._transitions.apply(agent.room_id, partial(self._tell_replay, agent, replay), gone=None)

    async def _stop_sound(self, agent: DialedAgent) -> None:
        """Tell every seat that the agent's sound ends, which also ends a pause of its player."""
        await self._tell_room(agent, AgentStopFrame(agent.agent_id), voices_of(agent))

    def _sound_ended(self, agent: DialedAgent) -> None:
        """The sound of a sentence the agent's queue gave up ends in every seat, before any voice announced next."""
        self._in_own_turn(agent, self._stop_sound(agent))

    async def _sentence_started(self, agent: DialedAgent, sentence: QueuedSentence, at_once: bool) -> None:
        """A sentence of the agent begins to play: in one transition it enters the call's chat as the agent's line and
        every seat is told its voice, also when a hold keeps it from playing, unless the agent's end came first; a stop
        that came first leaves the line without a voice."""
        await self._transitions.apply(
            agent.room_id, partial(self._announce_sentence, agent, sentence, at_once), gone=None
        )

    def _announce_sentence(
        self, agent: DialedAgent, sentence: QueuedSentence, at_once: bool, view: RoomView, transition: Transition
    ) -> None:
        if not self._speaking.speaks(agent):
            return
        standing = self._speaking.stands(agent, sentence)
        if standing and not self._is_held(agent):
            transition.after_commit(partial(self._speech.sentence_started, agent, at_once=at_once))
        send_in_room(view, transition, view.members, AgentLineFrame(agent.agent_id, agent.name, sentence.text))
        if standing:
            _tell_voice(agent, sentence, view, transition)

    def _hold_ended(self, agent: DialedAgent, hold: EndedHold) -> None:
        """The hold over the agent ended: its window follows, and its line is written with the seats' reports, which are
        then forgotten."""
        self._speech.state_changed(agent)
        hold.timer.reason(hold.ending.value)
        if hold.played_seconds is not None:
            hold.timer.add(played_ms=milliseconds(hold.played_seconds))
        hold.timer.add(**self._reports.counts(agent.agent_id, hold.id))
        hold.timer.end()
        self._reports.clear(agent.agent_id, hold.id)

    def _tell_replay(
        self, agent: DialedAgent, sentence: QueuedSentence, view: RoomView, transition: Transition
    ) -> None:
        """Tell every seat that the agent's sound ends and then its voice again, so the held sentence plays from its
        start, in one transition."""
        send_in_room(view, transition, view.members, AgentStopFrame(agent.agent_id), voices_of(agent))
        _tell_voice(agent, sentence, view, transition)

    async def _tell_held(self, agent: DialedAgent, *, voiced: bool) -> None:
        """Tell every seat the hold over the agent, unless it has gone: with the voice of the sentence it stops, or, for
        a hold that stands where the last one held, none, so the paused player stays where it held."""
        await self._transitions.apply(agent.room_id, partial(self._tell_hold, agent, voiced=voiced), gone=None)

    def _tell_hold(self, agent: DialedAgent, view: RoomView, transition: Transition, *, voiced: bool) -> None:
        if (hold := self._speaking.current_hold(agent)) is None:
            return
        transition.after_commit(partial(self._reports.told, agent.agent_id, hold.hold_id, view.members))
        frame = _held_frame(agent, hold) if voiced else AgentHeldFrame(agent.agent_id, hold.hold_id, False, [], None)
        send_in_room(view, transition, view.members, frame)

    def _is_held(self, agent: DialedAgent) -> bool:
        """Whether a hold stops or stands over the agent."""
        return self._speaking.current_hold(agent) is not None

    def _is_speaking_or_held(self, agent: DialedAgent) -> bool:
        return self._speaking.is_speaking(agent) or self._is_held(agent)

    def _in_own_turn(self, agent: DialedAgent, step: Coroutine[None, None, None]) -> None:
        self._transitions.in_own_turn(
            step,
            lambda error: logger.error("agent_announcement.failed", agent_id=agent.agent_id, **failure_fields(error)),
        )
