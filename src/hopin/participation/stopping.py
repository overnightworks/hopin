"""The Stopping phase of a hold over an agent's playing sentence, and the placement that ends it. A hold that arises
over a playing sentence stops the sentence at its next marked word end, or lets it play to its end when little of it is
left; the hold is placed once the seats report that their sound stopped or their report bound passed, which is when the
floor holds the agent and states where. This module alone writes the queue's `stopping`, `finishing`, `played_out`,
`reported` and `hold_timer` and sets or cancels the report bound's deadline."""

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from agents.member import hold_place
from logline import StepTimer

from hopin.participation.sentence_sound import MILLISECONDS_PER_SECOND, milliseconds
from hopin.participation.vocabulary import HOLD_REPORT_BOUND_SECONDS, SentenceEnd
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Callable

    from hopin.participation.participants import DialedAgent
    from hopin.participation.speaking_queue import QueuedSentence, SpeakingQueue
    from hopin.signaling.scheduler import Deadlines

_STEPS: Final = logging.getLogger(__name__)


class EmptyAudience(StrEnum):
    """What the seats' reports leave of the audience of a held sentence when every seat reported that it played none of
    it, a value of its own, not 0.0 seconds, which against a sentence without marks would read as none."""

    EMPTY = "empty"


@dataclass(frozen=True)
class StoppingCallbacks:
    """What the Stopping phase tells its caller: `sized` times a sentence the placed hold leaves playing, `ended` enters
    the line of a sentence a hold let play to its end, and `hold_placed` tells that a hold that was stopping its
    sentence is placed."""

    sized: Callable[[DialedAgent, SpeakingQueue, QueuedSentence], None]
    ended: Callable[[DialedAgent, str, SentenceEnd], None]
    hold_placed: Callable[[DialedAgent], None]


class Stopping:
    """The Stopping phase of the holds over the agents' queues."""

    def __init__(self, deadlines: Deadlines, callbacks: StoppingCallbacks) -> None:
        self._deadlines = deadlines
        self._callbacks = callbacks

    def hold(self, queue: SpeakingQueue, hold_id: str) -> float | None:
        """A hold arises over the queue under `hold_id`: the playing sentence stops, keeping the time it has played, and
        its end is no longer timed. The hold is placed at once when no sentence plays; else the agent is stopping until
        `place` or the report bound places it, and the floor states no hold until then. A sentence with less than the
        stop bound left, or whose next marked word end is its last's, plays to its end first, its end timed from its
        finished stream, which is read once, here, and keeps running meanwhile; any other stops at its next marked word
        end. Answers in how many seconds the sound stops: 0 when nothing plays, none when the sentence plays to its
        end."""
        agent = queue.agent
        now = self._deadlines.now()
        self._deadlines.cancel(DeadlineKind.SENTENCE_END, agent.agent_id)
        queue.hold_timer = _hold_timer(agent, hold_id)
        if (started := queue.started) is None:
            queue.freeze(now)
            queue.floor.sound_stopped_at(hold_place(None, None), hold_id)
            return 0
        queue.stopping = hold_id
        if (play_out := queue.play_out(started, now)) is not None:
            queue.finishing = play_out
            self._deadlines.set(DeadlineKind.SENTENCE_END, agent.agent_id, max(play_out.seconds_left, 0))
            return None
        return self._stop_at_word_end(queue, started, now)

    def held_again(self, queue: SpeakingQueue, hold_id: str) -> None:
        """A person's voice voided the choice that waited: the floor stands a new hold at the same place, and the id is
        given to it, its timer started."""
        queue.hold_timer = _hold_timer(queue.agent, hold_id)
        queue.floor.sound_stopped_at(queue.floor.place, hold_id)

    def _stop_at_word_end(self, queue: SpeakingQueue, sentence: QueuedSentence, now: float) -> float:
        """The sentence's sound is due to stop at its next marked word end after the time played, which the queue keeps
        as the time played, or at once without one. The seats' report bound counts from there. Answers the seconds until
        then."""
        played = queue.played_at(now)
        end_ms = sentence.marks.next_end_ms(sentence.text, milliseconds(played))
        if end_ms is None:
            queue.freeze(now)
            until_stop = 0.0
        else:
            queue.freeze(now, at=end_ms / MILLISECONDS_PER_SECOND)
            until_stop = queue.played - played
        self._deadlines.set(DeadlineKind.HOLD_REPORTS, queue.agent.agent_id, until_stop + HOLD_REPORT_BOUND_SECONDS)
        return until_stop

    def report_bound_passed(self, queue: SpeakingQueue) -> None:
        """The report bound of the hold the queue is stopping its sentence under passed: it is placed with no report."""
        self.place(queue, queue.stopping, None)

    def place(self, queue: SpeakingQueue, hold_id: str | None, heard: float | EmptyAudience | None) -> None:
        """The sound of the sentence the hold `hold_id` stops has stopped in every seat, or the report bound passed: the
        floor holds the agent in the sentence, whose sound is kept as it is, and the window tells the agent in one
        change that it is held and no sentence plays, and how far every seat heard the sentence: `heard` is the
        smallest seconds a seat that played it reported, `EmptyAudience.EMPTY` when no seat played any of it, and none
        when HopIn cannot tell, which states no `heard_to`. A sentence a voice failure ended meanwhile enters its
        line now, and so does one that played to its end, whole, with the hold placed between sentences, whatever
        `heard` says. Reports that arrive before such a sentence has ended are only noted, and its end places the
        hold. Nothing happens when the hold is not stopping the agent's sentence."""
        if hold_id is None or queue.stopping != hold_id:
            return
        if queue.finishing is not None and not queue.played_out:
            queue.reported = True
            return
        self._place(queue, heard)

    def _place(self, queue: SpeakingQueue, heard: float | EmptyAudience | None) -> None:
        started = None if queue.finishing is not None else queue.started
        place = hold_place(None, None) if started is None else hold_place(started.text, _heard_to(started, heard))
        hold_id = queue.stopping
        queue.stopping = None
        self._deadlines.cancel(DeadlineKind.HOLD_REPORTS, queue.agent.agent_id)
        queue.floor.sound_stopped_at(place, hold_id)
        if started is None:
            self.settle_finishing(queue)
        else:
            self._callbacks.sized(queue.agent, queue, started)
        self._callbacks.hold_placed(queue.agent)

    def sentence_played_out(self, queue: SpeakingQueue) -> None:
        """The sentence a stopping hold lets play to its end ended: its line waits for the placement, which comes now if
        the seats reported before, else when they do or the report bound counted from now passes."""
        queue.played_out = True
        if queue.reported:
            self._place(queue, None)
        else:
            self._deadlines.set(DeadlineKind.HOLD_REPORTS, queue.agent.agent_id, HOLD_REPORT_BOUND_SECONDS)

    def settle_finishing(self, queue: SpeakingQueue) -> bool:
        """The hold ends or is placed, so the sentence it let play to its end is settled: one that played out enters its
        line whole and uncut, one still playing keeps the seconds it has played. Whether a line entered."""
        play_out = queue.finishing
        if play_out is None:
            return False
        entered = queue.played_out
        if entered:
            self._callbacks.ended(queue.agent, play_out.sentence.text, SentenceEnd.PLAYED)
        else:
            queue.freeze(self._deadlines.now())
        queue.finishing = None
        queue.played_out = False
        queue.reported = False
        return entered

    def over(self, queue: SpeakingQueue, hold_id: str) -> StepTimer:
        """The hold `hold_id` over the queue ended, or was stopping its sentence: the seats' report bound is over; the
        timer of its `agent_hold.ended` line, started now when `hold` did not start one."""
        queue.stopping = None
        self._deadlines.cancel(DeadlineKind.HOLD_REPORTS, queue.agent.agent_id)
        timer, queue.hold_timer = queue.hold_timer, None
        return timer or _hold_timer(queue.agent, hold_id)


def _hold_timer(agent: DialedAgent, hold_id: str) -> StepTimer:
    return StepTimer(
        "agent_hold.ended",
        _STEPS,
        room_ref=room_reference(agent.room_id),
        agent_id=agent.agent_id,
        hold_id=hold_id,
    )


def _heard_to(sentence: QueuedSentence, heard: float | EmptyAudience | None) -> int | None:
    """How many code points of the sentence every seat heard: 0 when no seat played any of it, whatever its marks; else
    what its marks give at the smallest played time of the seats that did, none when `heard` is none or the marks cannot
    tell."""
    if heard is None:
        return None
    if heard is EmptyAudience.EMPTY:
        return 0
    return sentence.marks.heard_to(sentence.text, milliseconds(heard), finished=sentence.stream_finished)
