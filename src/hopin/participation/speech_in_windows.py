"""What the joined agents' windows say of speech: an agent's sentence enters them once it has been said or cut, and
people talking over a sentence of the agent stand in its window as a record until their turns end.

The record is the agents library's talked-over record. HopIn opens it for each agent that hears a person whose voice
has lasted the bound, when the person's turn began while a sentence of that agent played or waited, or while it was
held, and a sentence plays or waits or the agent is held still. It updates the record with the words heard once the
voice has lasted and removes it with the last person's turn. The agent's speaking owns the hold and whether a sentence
plays, and a read of the window takes both from it; the turns of the people the agent hears reach its speaking through
one callback, which says whether a hold arose. Every change tells the agent whose window changed once.

A line enters each agent's window as `line.entered` (room reference, agent id, the window's `seq`, and `kind`: `heard`
for the sound of a sentence, `written` for a chat line or an agent's written line), and the agent is handed the change
as `pulse.sent`, which ends at the hand-off to the agents library's listen stream: the library writes the pulse to the
stream and owns that time. A heard line carries the `item_id` of the transcript that speech sent, and a written one
none. Each line enters with the `traceparent` current at that moment, the session's outside a turn, and the agent
reads it on the line's `PlaceEntry`, so the turn the line wakes continues its trace. A voice that was lost and is
available again writes `agent_voice.returned` once per return, as `agent_voice.lost` writes the loss.

While a window states its agent's voice unavailable, the speech service is asked at a fixed interval whether a voice of
the agent is offered again, and the window turns available once it is, with no sentence needed; with no such window
nothing is asked.
"""

import itertools
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Final

import structlog
from logline import current_traceparent

from hopin.errors import InvalidMessageError
from hopin.participation.chat_window import LineKind, Saying
from hopin.participation.line_budget import full_budget, spent_on_a_line
from hopin.participation.participants import DialedAgent
from hopin.participation.speaking import HoldChange, Turn, speak_timer
from hopin.participation.text import clean_line
from hopin.participation.vocabulary import (
    NO_VOICE_REASON,
    VOICE_RECOVERY_SECONDS,
    AgentRefusal,
    SentenceEnd,
    SpeakFailure,
    VoiceFailure,
    VoiceRefusedError,
)
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind
from hopin.signaling.transition import RoomView

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from logline import StepTimer

    from hopin.participation.chat_window import ChatWindow
    from hopin.participation.hearing import Hearing, HearingHandle
    from hopin.participation.line_budget import LineBudget
    from hopin.participation.memberships import SeatViews
    from hopin.participation.person import Person
    from hopin.participation.places import Places
    from hopin.participation.sentence_sound import RenderedSentence
    from hopin.participation.speaking import CanBeAsked, Renderer, VoicesOffered
    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import NoRoom, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

WINDOW_RECOVERY_KEY: Final = "voices"


type TurnHeard = Callable[[DialedAgent, PeerId, Turn, str], HoldChange]
"""Tells an agent's speaking what a person's turn did, its words or finished line as the text; what that did to the
agent's hold."""


class EntryKind(StrEnum):
    """How a line reached a window: a sentence a person said aloud, or a line someone wrote."""

    HEARD = "heard"
    WRITTEN = "written"


def _note_rendering(step: StepTimer, rendered: RenderedSentence | VoiceFailure | None) -> None:
    """End the speak step for what the render made: its first sound, the failure of the voice, or no voice to ask."""
    if rendered is None:
        step.refuse(NO_VOICE_REASON)
    elif isinstance(rendered, VoiceFailure):
        step.refuse(rendered.value)
    else:
        step.first_output()


@dataclass(frozen=True)
class PersonLine:
    """The text a person wrote for the agents of the call."""

    text: str


def line_in(frame: ForeignFrame) -> PersonLine:
    """The line the frame carries."""
    text = frame.data.get("text")
    if not isinstance(text, str):
        raise InvalidMessageError("A line for agents needs its text")
    return PersonLine(text)


class SpeechInWindows:
    """Writes speech into the windows of the agents joined in a room, the seats under the names the call shows and the
    accounts that hold them, which `seat_view` reads; each line is one saying, numbered in the order the process made
    them and shared by every window it enters. `on_window_changed` tells an agent its window changed."""

    def __init__(
        self,
        places: Places,
        hearing: Hearing,
        seat_views: SeatViews,
        seat_view: Callable[[PeerId], Awaitable[RoomView | NoRoom]],
        on_window_changed: Callable[[Person, str], None],
        deadlines: Deadlines,
    ) -> None:
        self._places = places
        self._hearing = hearing
        self._seat_views = seat_views
        self._seat_view = seat_view
        self._sayings = itertools.count(1)
        self._on_window_changed = on_window_changed
        self._deadlines = deadlines
        deadlines.register(DeadlineKind.WINDOW_RECOVERY, self._ask_whether_voices_are_back)
        self._recovery_offers: dict[str, VoicesOffered] = {}
        self._speaking_seats: dict[str, dict[PeerId, HearingHandle]] = {}
        self._turn: TurnHeard

    def hear_turns_through(self, turn: TurnHeard) -> None:
        """Hand the turns of the people an agent hears to `turn`, the agent's speaking, which says what a turn did to
        the agent's hold."""
        self._turn = turn

    def person_line(self, peer_id: PeerId, said: PersonLine, view: RoomView, transition: Transition) -> None:
        """Add a person's line to the window of every agent joined in the sender's room, under the name the call shows,
        once the transition has committed; a line beyond the limits, or one nobody reads, is dropped."""
        line = clean_line(said.text)
        if line is None:
            return
        now = self._deadlines.now()
        budget = spent_on_a_line(self._seat_views.read(peer_id, view.room_id).line_budget or full_budget(now), now)
        if budget is None:
            return
        transition.after_commit(
            partial(self._keep_budget, peer_id, view.room_id, budget),
            partial(
                self.line_said,
                view.room_id,
                LineKind.PERSON,
                view.name_of(peer_id),
                line,
                account=view.accounts[peer_id],
            ),
        )

    def _keep_budget(self, peer_id: PeerId, room_id: str, budget: LineBudget) -> None:
        self._seat_views.of(peer_id, room_id).line_budget = budget

    def line_said(
        self, room_id: str, kind: LineKind, name: str, text: str, *, account: str, by: Person | None = None
    ) -> None:
        """Add a written line said under the account to each joined agent's window in the room and tell the agent; an
        agent's line is its own in the window of the agent that holds that account, and `by` names an agent with an
        account of its own that wrote it."""
        saying = self._saying(room_id, account, kind, text, spoken=False, by=by)
        for person, window in self._places.windows_in(room_id).items():
            if window.append(saying, name, own=saying.is_own_to(person.subject), traceparent=current_traceparent()):
                self._line_entered(person, room_id, window, EntryKind.WRITTEN)
                self._on_window_changed(person, room_id)
                self._pulse_sent(person, room_id, window)

    def _saying(
        self, room_id: str, account: str, kind: LineKind, text: str, *, spoken: bool, by: Person | None = None
    ) -> Saying:
        return Saying(next(self._sayings), account, room_id, text, kind, spoken, by)

    @contextmanager
    def speak_step(self, agent: DialedAgent, text: str) -> Iterator[StepTimer]:
        """The `speak.ended` timer of a sentence the agent's speaking asked for, with the `seq` its window has now; its
        line is written in the trace of the call that carries the sentence."""
        window = self._places.window_of(agent.person, agent.room_id)
        with speak_timer(agent, text, seq=None if window is None else window.last_seq) as step:
            yield step

    def watching_voice(self, agent: DialedAgent, render: Renderer, offered: VoicesOffered | None) -> Renderer:
        """The renderer, and every sound or failure of the agent's voice it makes shown in the agent's window: a
        failure turns the voice unavailable and logs that once until a sound, or `offered` saying that a voice of the
        agent is back, turns it available again. A sentence that was refused for a reason that is no failure of the
        voice changes nothing."""

        async def watched(text: str, voices: tuple[str, ...]) -> RenderedSentence | VoiceFailure | None:
            rendered: RenderedSentence | VoiceFailure | None = None
            refused: VoiceRefusedError | None = None
            with self.speak_step(agent, text) as step:
                try:
                    rendered = await render(text, voices)
                except VoiceRefusedError as refusal:
                    refused = refusal
                    step.refuse(refusal.reason)
                else:
                    _note_rendering(step, rendered)
            if refused is not None:
                raise refused
            if rendered is not None:
                self._voice_rendered(agent, rendered, offered)
            return rendered

        return watched

    def speak_refused(self, agent: DialedAgent, text: str, failure: SpeakFailure) -> AgentRefusal:
        """Answer `unavailable` for a sentence never rendered, its closed cause on its speak line and nothing else."""
        self._log_refused_speak(agent, text, failure.value)
        return AgentRefusal.UNAVAILABLE

    def voice_can_be_asked(self, agent: DialedAgent, text: str, can_be_asked: CanBeAsked) -> bool:
        """Whether speech can be asked for the agent's sentence; a refusal known now writes the speak line the
        rendering would write."""
        try:
            asked = can_be_asked(agent.voices)
        except VoiceRefusedError as refusal:
            self._log_refused_speak(agent, text, refusal.reason)
            raise
        if not asked:
            self._log_refused_speak(agent, text, NO_VOICE_REASON)
        return asked

    def _log_refused_speak(self, agent: DialedAgent, text: str, reason: str) -> None:
        with self.speak_step(agent, text) as step:
            step.refuse(reason)

    def stop_recovery(self) -> None:
        """Stop asking whether a voice is back."""
        self._deadlines.cancel(DeadlineKind.WINDOW_RECOVERY, WINDOW_RECOVERY_KEY)
        self._recovery_offers.clear()

    def _voice_rendered(
        self, agent: DialedAgent, rendered: RenderedSentence | VoiceFailure, offered: VoicesOffered | None
    ) -> None:
        window = self._places.window_of(agent.person, agent.room_id)
        if window is None:
            return
        if isinstance(rendered, VoiceFailure):
            turned = window.voice_failed()
            if turned:
                logger.info(
                    "agent_voice.lost",
                    reason=rendered.value,
                    room_ref=room_reference(agent.room_id),
                    agent_id=agent.agent_id,
                )
            if offered is not None:
                self._ask_again_later(offered)
        else:
            turned = window.voice_worked()
            if turned:
                self._voice_returned(agent)
        if turned:
            self._on_window_changed(agent.person, agent.room_id)

    @staticmethod
    def _voice_returned(agent: DialedAgent) -> None:
        logger.info("agent_voice.returned", room_ref=room_reference(agent.room_id), agent_id=agent.agent_id)

    def _ask_again_later(self, offered: VoicesOffered) -> None:
        if WINDOW_RECOVERY_KEY not in self._recovery_offers:
            self._recovery_offers[WINDOW_RECOVERY_KEY] = offered
            self._deadlines.set(DeadlineKind.WINDOW_RECOVERY, WINDOW_RECOVERY_KEY, VOICE_RECOVERY_SECONDS)

    async def _ask_whether_voices_are_back(self, key: str) -> None:  # NOSONAR(S7503) the deadlines await it
        offered = self._recovery_offers.pop(key)
        for agent in self._places.joined():
            window = self._places.window_of(agent.person, agent.room_id)
            if window and window.voice_unavailable and await offered(agent.voices) and window.voice_worked():
                self._voice_returned(agent)
                self._on_window_changed(agent.person, agent.room_id)
        if any(window.voice_unavailable for window in self._windows()):
            self._ask_again_later(offered)

    def _windows(self) -> list[ChatWindow]:
        windows = (self._places.window_of(agent.person, agent.room_id) for agent in self._places.joined())
        return [window for window in windows if window is not None]

    def sentence_started(self, agent: DialedAgent, *, at_once: bool) -> None:
        """A sentence of the agent plays: the record that stands says so, unless the sentence starts at once after one
        that was continued into it, which kept the record saying a sentence plays."""
        window = self._places.window_of(agent.person, agent.room_id)
        if window is not None and window.has_record and not at_once:
            self._on_window_changed(agent.person, agent.room_id)

    def sentence_ended(self, agent: DialedAgent, line: str, end: SentenceEnd) -> None:
        """A sentence of the agent was said to its end or cut: its `line`, the whole sentence or the part every seat
        heard, enters every window in the room as a spoken line, the agent's own as its own, in one change of each
        window."""
        saying = self._saying(
            agent.room_id, agent.person.subject, LineKind.AGENT, line, spoken=True, by=agent.own_account_person
        )
        for person, window in self._places.windows_in(agent.room_id).items():
            changed = window.append(
                saying,
                agent.name,
                own=saying.is_own_to(person.subject),
                cut=end is SentenceEnd.CUT,
                continues=end is SentenceEnd.CONTINUED,
                traceparent=current_traceparent(),
            )
            if changed:
                self._on_window_changed(person, agent.room_id)

    def person_said(
        self, view: RoomView, seat: PeerId, text: str, began_at: float, item_id: str, *, ends_turn: bool
    ) -> None:
        """A sentence the seat said, which began at `began_at` and which the speech service knows as `item_id`, enters
        the window of each agent that hears the seat under the name the call shows. The line replaces the seat's words
        in the record: when `ends_turn` they go with the seat; a sentence of an earlier item than the seat's turn that
        stands leaves that turn in the record with no words."""
        room_id = view.room_id
        heard = self._hearing.heard(room_id, seat, view.name_of(seat), text, began_at)
        if heard is None:
            return
        saying = self._saying(room_id, view.accounts[seat], heard.kind, heard.text, spoken=True)
        for person, joined in self._places.joined_places_in(room_id).items():
            window = joined.window
            hears = person in heard.hearers
            holds_words = (
                hears
                and self._turn(joined.agent, seat, Turn.LINE if ends_turn else Turn.EARLIER_LINE, heard.text)
                is HoldChange.WORDS_HEARD
            )
            appended = hears and window.append(
                saying, heard.name, own=saying.is_own_to(person.subject), traceparent=current_traceparent()
            )
            words_replaced = window.turn_ended(seat) if ends_turn else window.hear_partial(seat, "")
            if appended:
                self._line_entered(person, room_id, window, EntryKind.HEARD, item_id)
            if words_replaced or appended or holds_words:
                self._on_window_changed(person, room_id)
            if appended:
                self._pulse_sent(person, room_id, window)

    def _line_entered(
        self, person: Person, room_id: str, window: ChatWindow, kind: EntryKind, item_id: str | None = None
    ) -> None:
        logger.info(
            "line.entered",
            room_ref=room_reference(room_id),
            agent_id=self._agent_id_of(person, room_id),
            seq=window.last_seq,
            kind=kind,
            item_id=item_id,
        )

    def _pulse_sent(self, person: Person, room_id: str, window: ChatWindow) -> None:
        logger.info("pulse.sent", agent_id=self._agent_id_of(person, room_id), seq=window.last_seq)

    def _agent_id_of(self, person: Person, room_id: str) -> str | None:
        agent = self._places.get(person, room_id)
        return agent.agent_id if isinstance(agent, DialedAgent) else None

    def person_started(self, hop: HearingHandle, opens: Callable[[DialedAgent], bool]) -> None:
        """A person starts speaking on the hop: each agent that hears the seat is told the turn began, and whether it
        began over the agent, `opens` saying that a sentence of the agent plays or waits or it is held. Only the voice's
        lasting holds and opens a record (`voice_lasted`). The turn stands, for every agent in the room, until
        `turn_ended` of this hop, the one that began it."""
        room_id, seat = hop.room_id, hop.seat
        self._speaking_seats.setdefault(room_id, {})[seat] = hop
        for person in self._hearing.hearers(room_id, seat):
            joined = self._places.joined_at(person, room_id)
            joined.window.turn_began(seat, over=opens(joined.agent))
            self._turn(joined.agent, seat, Turn.BEGAN, "")

    async def voice_lasted(self, room_id: str, seat: PeerId, opens: Callable[[DialedAgent], bool]) -> None:
        """A person's voice has lasted the bound: each agent that hears the seat is talked over, a new record opening
        only when `opens` says a sentence of the agent plays or waits or it is held now and the turn began over it. The
        agent's speaking holds it and tells the seats (`AgentSpeech._turn`)."""
        view = await self._seat_view(seat)
        if not isinstance(view, RoomView):
            return
        name = view.name_of(seat)
        for person in self._hearing.hearers(room_id, seat):
            joined = self._places.joined_at(person, room_id)
            if joined.window.voice_lasted(seat, name, opens=opens(joined.agent)):
                self._on_window_changed(person, room_id)
            self._turn(joined.agent, seat, Turn.LASTED, "")

    def state_changed(self, agent: DialedAgent) -> None:
        """What the agent's speaking states changed with no line: its hold was placed or ended, or the place turned free
        for it. Its window changed, which now says whether it is held, whether its sentence plays and whether another
        agent has the floor."""
        if self._places.window_of(agent.person, agent.room_id) is not None:
            self._on_window_changed(agent.person, agent.room_id)

    def words_heard(self, room_id: str, seat: PeerId, text: str) -> None:
        """The words the seat has said so far in its turn, once its voice has lasted the bound: before, they reach
        neither the agent's floor nor its record."""
        hearers = self._hearing.hearers(room_id, seat)
        for person, joined in self._places.joined_places_in(room_id).items():
            if person not in hearers or not joined.window.has_lasted(seat):
                continue
            holds_words = self._turn(joined.agent, seat, Turn.WORDS, text) is HoldChange.WORDS_HEARD
            if joined.window.hear_partial(seat, text) or holds_words:
                self._on_window_changed(person, room_id)

    def hearing_switched(self, agent: DialedAgent, seat: PeerId, *, on: bool) -> None:
        """The seat switched the agent's hearing: when off, the seat's turn ends for the agent and its words leave its
        window at once."""
        if on:
            return
        self._turn(agent, seat, Turn.ENDED, "")
        window = self._places.window_of(agent.person, agent.room_id)
        if window is not None and window.turn_ended(seat):
            self._on_window_changed(agent.person, agent.room_id)

    def turn_ended(self, hop: HearingHandle) -> None:
        """The hop's turn ended, or the hop can be heard no more: the seat's words leave every window in the room. A
        turn a newer hop of the seat began stands."""
        room_id, seat = hop.room_id, hop.seat
        seats = self._speaking_seats.get(room_id, {})
        if seats.get(seat, hop) is not hop:
            return
        seats.pop(seat, None)
        if not seats:
            self._speaking_seats.pop(room_id, None)
        for person, joined in self._places.joined_places_in(room_id).items():
            self._turn(joined.agent, seat, Turn.ENDED, "")
            if joined.window.turn_ended(seat):
                self._on_window_changed(person, room_id)

    def may_go_on(self, agent: DialedAgent) -> bool:
        """Whether nobody speaks over the agent now: no person it hears has a turn that stands, whenever that turn
        began; a record of people talking over it stands only while such a turn does."""
        seats = self._speaking_seats.get(agent.room_id, ())
        return not any(agent.person in self._hearing.hearers(agent.room_id, seat) for seat in seats)
