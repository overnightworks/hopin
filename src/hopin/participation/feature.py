import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Final, cast

import structlog
from agents.calling import (
    AcceptRefused,
    Ended,
    Invited,
    InviteRefusal,
    OpenInvitation,
    after_send_away,
    check_accept,
    check_decline,
    row_key,
)
from agents.member import DeclineInvitationRefusal

from hopin.participation.agent_speech import AgentSpeech
from hopin.participation.chat_window import LineKind, WindowRead
from hopin.participation.ear_marks import EarMarks
from hopin.participation.figures import Figure, FigureSource, judge_figure
from hopin.participation.frames import AgentLineFrame, AgentRefusedFrame, ParticipationFrame
from hopin.participation.group_reads import Adding, SendingAway
from hopin.participation.hold_reports import report_in
from hopin.participation.invitations import INVITATION_CLOSED_EVENT, Invitations
from hopin.participation.leases import Leases
from hopin.participation.looking import answer_in
from hopin.participation.memberships import Membership, SeatViews
from hopin.participation.offers import AddAsked, Offers, SendAwayAsked, add_in, send_away_in
from hopin.participation.participants import DialedAgent, DialOutcome, OwnAccount, Person
from hopin.participation.person_holdings import PersonHoldings
from hopin.participation.places import (
    AbandonedInvitation,
    InvitationStanding,
    Places,
    PlaceStanding,
    state_of,
)
from hopin.participation.seeing import Seeing
from hopin.participation.shown_figures import ShownFigures, figure_end_in
from hopin.participation.speech_in_windows import SpeechInWindows, line_in
from hopin.participation.switches import Switches, switch_in
from hopin.participation.telling import send_in_room, tell_joined, tell_left
from hopin.participation.text import clean_line, clean_name
from hopin.participation.video_looks import VideoLooks
from hopin.participation.vocabulary import (
    AGENT_ID_BYTES,
    FEATURE_NAME,
    FIGURE_MODULE,
    SIGNAL_TYPES,
    AgentRefusal,
    FigureMood,
    HearingRefusal,
    LookRefusal,
    NamedHold,
    ParticipationSignal,
    control_refusal_of,
)
from hopin.rooms.reference import room_reference
from hopin.signaling.features import TransitionFeature
from hopin.signaling.frames import PeerId
from hopin.signaling.transition import NoRoom, RoomView

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from agents.calling import BookEntry
    from agents.member import AcceptInvitationArguments, DeclineInvitationArguments

    from hopin.participation.figures import FigureVerdict
    from hopin.participation.group_reads import GroupsOf, GroupsRead
    from hopin.participation.hearing import Hearing, HearingHandle
    from hopin.participation.held_hearing import HeldHearing
    from hopin.participation.live_agents import LiveAgent
    from hopin.participation.looking import LookAnswer, Picture
    from hopin.participation.places import Place
    from hopin.participation.speaking import Renderer, StopResult, VoicesOffered
    from hopin.participation.speaking_queue import ContinueResult, SpeakResult
    from hopin.participation.vocabulary import HopFailure
    from hopin.participation.voice import VoiceStore
    from hopin.signaling.features import PersonPart
    from hopin.signaling.frames import ForeignFrame
    from hopin.signaling.replay import Supersedes
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import (
        Change,
        FeatureTransitions,
        LiveSeats,
        SendingChange,
        Transition,
        Work,
        WorkRoom,
    )

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

OFFERS_FAILED_EVENT: Final = "agent_offers.failed"
"""The log event of a telling of the room's offers that failed after a seat parked or resumed."""


@dataclass(frozen=True)
class RowKeys:
    """The function from an account's subject to its agent's row key, over the session signing key; the key is no field
    of the repr, so printing or logging the function never prints it."""

    signing_key: bytes = field(repr=False)

    def __call__(self, subject: str) -> str:
        return row_key(self.signing_key, subject)


@dataclass(frozen=True)
class _FrameRow:
    """How participation takes the frames of one type: `parse` checks the frame's form once, an invalid message when it
    is none; `in_room` parses a frame of a seat in a call and hands it to its handler; `refused_outside` says a seat in
    no call is refused the agent as gone, where every other row drops what that seat sends."""

    parse: Callable[[ForeignFrame], object]
    in_room: Callable[[PeerId, ForeignFrame, RoomView, Transition], None]
    refused_outside: bool


def _frame_row[Asked](
    parse: Callable[[ForeignFrame], Asked],
    handle: Callable[[PeerId, Asked, RoomView, Transition], None],
    *,
    refused_outside: bool = False,
) -> _FrameRow:
    def in_room(peer_id: PeerId, frame: ForeignFrame, view: RoomView, transition: Transition) -> None:
        handle(peer_id, parse(frame), view, transition)

    return _FrameRow(parse, in_room, refused_outside)


class Participation(TransitionFeature):
    """The agents in calls: dialed in by a person's own agent or added by a member of the realm group of agent adders,
    whichever seat sponsors them; each takes a place of the call like a person."""

    def __init__(
        self,
        deadlines: Deadlines,
        lease_seconds: float,
        on_changed: Callable[[Person], None],
        on_window_changed: Callable[[Person, str], None],
        wall_clock: Callable[[], float],
        groups_of: GroupsOf,
        listens_to_standing: Callable[[Person], bool],
        figure_sources: Collection[FigureSource],
        hearing: Hearing,
        voices: VoiceStore,
        held_hearing: HeldHearing,
        row_key_of: Callable[[str], str],
    ) -> None:
        self._transitions: FeatureTransitions
        self._row_key_of = row_key_of
        self._on_changed = on_changed
        self._on_window_changed = on_window_changed
        self._wall_clock = wall_clock
        self._groups_of = groups_of
        self._figure_sources = figure_sources
        self._hearing = hearing
        self._held_hearing = held_hearing
        self._places = Places()
        self._seat_views = SeatViews()
        self._offers = Offers(self._places, listens_to_standing, self._is_working, self._seat_views, self._row_key)
        self.speech = SpeechInWindows(
            self._places, hearing, self._seat_views, self._seat_view, on_window_changed, deadlines
        )
        self.figures = ShownFigures(self._places, deadlines, self._active_agent, self._tell, self._recipients)
        self._agent_speech = AgentSpeech(
            voices, deadlines, self._places, self.speech, self.figures, self._write_line, self._tell_room
        )
        self._seeing = Seeing(hearing, self._places, deadlines, self._tell, self._recipients)
        self.video_looks = VideoLooks(self._places)
        self._ear_marks = EarMarks(self._places, hearing, deadlines)
        self._switches = Switches(self._places, hearing, self.speech, self._seeing, self._ear_marks)
        self._leases = Leases(
            deadlines,
            lease_seconds,
            self._places,
            on_changed,
            self._agent_ended,
            self._update_every_room_offers,
            self._row_key,
        )
        self._invitations = Invitations(deadlines, self._places, self._leases, on_changed, self._now, self._offer)
        self._holdings = PersonHoldings(
            self._places, self._leases, held_hearing, on_window_changed, on_changed, self._now
        )
        self._departed: dict[PeerId, list[DialedAgent]] = {}
        self._abandoned: dict[PeerId, list[AbandonedInvitation]] = {}
        self._frame_rows = self._frame_rows_of(hearing_enabled=hearing.enabled)

    def _frame_rows_of(self, *, hearing_enabled: bool) -> Mapping[str, _FrameRow]:
        """The rows of the frame types participation takes; the hearing switch has one only while the call lets agents
        hear, so a hearing frame is none of its types otherwise."""
        switch = _frame_row(switch_in, self._switches.on_frame, refused_outside=True)
        rows: dict[str, _FrameRow] = {
            ParticipationSignal.AGENT_REMOVE: _frame_row(send_away_in, self._on_send_away),
            ParticipationSignal.AGENT_ADD: _frame_row(add_in, self._on_add, refused_outside=True),
            ParticipationSignal.LINE_FOR_AGENTS: _frame_row(line_in, self.speech.person_line),
            ParticipationSignal.AGENT_SEEING: switch,
            ParticipationSignal.AGENT_FIGURE_ENDED: _frame_row(figure_end_in, self.figures.ended),
            ParticipationSignal.AGENT_HOLD_PLAYED: _frame_row(report_in, self._agent_speech.hold_reported),
            ParticipationSignal.AGENT_LOOK_PART: _frame_row(partial(answer_in, part=True), self._on_look_answer),
            ParticipationSignal.AGENT_LOOK_NONE: _frame_row(partial(answer_in, part=False), self._on_look_answer),
        }
        return {**rows, ParticipationSignal.AGENT_HEARING: switch} if hearing_enabled else rows

    @property
    def name(self) -> str:
        return FEATURE_NAME

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions
        self._ear_marks.attach(transitions)
        self._agent_speech.attach(transitions)
        self._leases.attach(transitions, self._invitations)
        self._invitations.attach(transitions)

    @property
    def browser_modules(self) -> tuple[str, ...]:
        return (FEATURE_NAME, FIGURE_MODULE) if self._figure_sources else (FEATURE_NAME,)

    @property
    def signal_types(self) -> Mapping[str, str]:
        return SIGNAL_TYPES

    async def dial_in(self, person: Person, room_id: str, name: str) -> DialOutcome:
        """Bind the person's agent to the person's one seat in the room; a repeat dial-in returns the same agent."""
        agent_name = clean_name(name)
        if agent_name is None:
            return AgentRefusal.BAD_NAME
        outcome, seated = await self._transitions.apply(
            room_id, partial(self._dial_in, person, agent_name), gone=(AgentRefusal.NO_SEAT, None)
        )
        if seated is not None:
            await logger.ainfo("agent.dialed_in", room_ref=room_reference(room_id), agent_id=seated.agent_id)
            await self._update_offers(room_id)
        return outcome

    def _dial_in(
        self, person: Person, agent_name: str, view: RoomView, transition: Transition
    ) -> tuple[DialOutcome, DialedAgent | None]:
        """The dial-in's outcome, and the agent when it seated a new one."""
        seats = view.seats_in(person.subject)
        if not seats:
            return AgentRefusal.NO_SEAT, None
        if len(seats) > 1:
            return AgentRefusal.TWO_SEATS, None
        [sponsor] = seats
        if view.is_parked(sponsor):
            return AgentRefusal.SPONSOR_AWAY, None
        existing = self._places.get(person, view.room_id)
        if isinstance(existing, DialedAgent) and existing.sponsor == sponsor:
            return existing, None
        agent = DialedAgent(secrets.token_hex(AGENT_ID_BYTES), agent_name, person, sponsor, view.room_id)
        if not view.has_free_place:
            return AgentRefusal.BUSY, None
        self._seat(view, agent, transition, bringer=sponsor)
        return agent, agent

    def _seat(self, view: RoomView, agent: DialedAgent, transition: Transition, *, bringer: PeerId | None) -> None:
        """Give the agent its place and tile once the transition has committed, and tell each seat its own switches;
        the bringer is the seat whose hearing switch starts on, none when it has left."""
        transition.take_agent_place(agent.agent_id, agent.account)
        transition.after_commit(
            partial(self._places.put, agent.person, agent.room_id, agent),
            partial(self._hearing.joined, agent, bringer),
            partial(self._on_changed, agent.person),
        )
        tell_joined(view, agent, self.figures.framing_of(agent), view.members, transition)
        transition.follow(partial(self._switches.tell_joined_agent, agent))

    async def leave(self, person: Person, room_id: str) -> AgentRefusal | None:
        """Take the person's agent out of the room's call; the refusal, or nothing when it is out. An open invitation
        is no place to leave."""
        refusal = await self._transitions.apply(room_id, partial(self._leave, person), gone=AgentRefusal.GONE)
        if refusal is None:
            await self._update_offers(room_id)
        return refusal

    def _leave(self, person: Person, view: RoomView, transition: Transition) -> AgentRefusal | None:
        agent = self._places.get(person, view.room_id)
        if not isinstance(agent, DialedAgent):
            return AgentRefusal.GONE
        if view.is_parked(agent.sponsor):
            return AgentRefusal.SPONSOR_AWAY
        transition.after_commit(partial(self._places.take_out, agent.person, agent.room_id))
        self._removed(view, agent, transition)
        return None

    async def say(self, person: Person, room_id: str, text: str) -> AgentRefusal | None:
        """Show the person's agent's line to every seat in the room; the refusal, or nothing when it was sent."""
        agent = self._places.get(person, room_id)
        if not isinstance(agent, DialedAgent):
            return AgentRefusal.GONE
        line = clean_line(text)
        if line is None:
            return AgentRefusal.BAD_LINE
        await self.figures.end_turn_state(agent)
        await self._write_line(agent, line)
        return None

    async def speak(
        self,
        person: Person,
        room_id: str,
        text: str,
        render: Renderer | None,
        offered: VoicesOffered | None = None,
        mood: FigureMood | None = None,
        interrupted: NamedHold | None = None,
        *,
        keeps_queue: bool = False,
    ) -> SpeakResult:
        """Queue the person's agent's sentence (`AgentSpeech.speak`); the refusal when it holds no active place."""
        agent = await self._active_agent(person, room_id)
        if isinstance(agent, AgentRefusal):
            return agent
        return await self._agent_speech.speak(agent, text, render, offered, mood, interrupted, keeps_queue=keeps_queue)

    async def stop_speaking(
        self, person: Person, room_id: str, interrupted: str | None = None, told_changes: int | None = None
    ) -> StopResult:
        """Cut the sentence the person's agent plays or holds, drop its others (`AgentSpeech.stop`); or why not."""
        agent = await self._active_agent(person, room_id)
        if isinstance(agent, AgentRefusal):
            return agent
        return await self._agent_speech.stop(agent, interrupted, told_changes)

    async def continue_speaking(
        self, person: Person, room_id: str, interrupted: NamedHold, *, finish: bool = False
    ) -> ContinueResult:
        """End the hold of the person's agent that `interrupted` names (`AgentSpeech.continue_speaking`); or why not."""
        agent = await self._active_agent(person, room_id)
        if isinstance(agent, AgentRefusal):
            return agent
        return await self._agent_speech.continue_speaking(agent, interrupted, finish=finish)

    def person_started(self, hop: HearingHandle) -> None:
        """A person starts speaking on the hop: each agent that hears the seat notes whether it speaks or is held; none
        is held before the voice lasts."""
        self._agent_speech.person_started(hop)

    async def voice_lasted(self, room_id: str, seat: PeerId) -> None:
        """A person's voice has lasted the bound: the windows say so, then each agent that hears and speaks is held."""
        await self._agent_speech.voice_lasted(room_id, seat)

    async def look(self, person: Person, room_id: str) -> Picture:
        """The JPEG of the camera of the person's agent's sponsor, which the sponsor's seeing switch lets it take; why
        there is none otherwise."""
        agent = await self._active_agent(person, room_id)
        if isinstance(agent, AgentRefusal):
            return LookRefusal.NOT_ACTIVE
        return await self._seeing.look(agent)

    async def holds_seat(self, account_id: str, room_id: str) -> bool:
        """Whether the account holds a seat in the room now, a parked one included."""
        return bool((await self._transitions.view(room_id)).seats_in(account_id))

    def window_rooms_of(self, person: Person) -> tuple[str, ...]:
        """The rooms where the person holds a joined agent, whose chat windows it may read."""
        return self._places.window_rooms_of(person)

    def read_window(self, person: Person, room_id: str) -> WindowRead | None:
        """The chat window of the person's joined agent in the room, or nothing when it holds none there."""
        if self._places.window_of(person, room_id) is None:
            return None
        joined = self._places.joined_at(person, room_id)
        return joined.window.read(
            interrupted=self._agent_speech.hold_of(joined.agent), playing=self._agent_speech.plays(joined.agent)
        )

    async def standings_of(self, person: Person) -> tuple[PlaceStanding, ...]:
        """Every place the person holds as it reads now; a place it was removed from is absent."""
        return (*[await self._standing_in(person, room, place) for room, place in self._places.of_person(person)],)

    async def open_hearing(
        self, account: Person, seat: PeerId, holds_token: Callable[[Person], bool]
    ) -> HearingHandle | HearingRefusal:
        """The sound session of a seat the account holds in a room, served by an agent that hears it and ending with
        that agent's hearing; refused for a seat the account lacks, one waiting to resume or one nobody hears."""
        view = await self._transitions.seat_view(seat)
        if isinstance(view, NoRoom) or seat not in view.seats_in(account.subject):
            return HearingRefusal.NO_SEAT
        return self._hearing.open(account, view, view.room_id, seat, holds_token)

    def hop_failed(self, handle: HearingHandle, failure: HopFailure) -> None:
        """The seat's hop ended not heard, or was refused at the token check: every seat is told why."""
        self._ear_marks.hop_failed(handle, failure)

    def hop_opened(self, handle: HearingHandle) -> None:
        """The seat's hop passed HopIn's token check and goes to the speech service."""
        self._ear_marks.hop_opened(handle)

    async def heard(self, seat: PeerId, text: str, began_at: float, item_id: str, *, ends_turn: bool) -> None:
        """Add a finished sentence the seat said, which began at `began_at` on the deadlines' clock and which the
        speech service knows as `item_id`, to the window of each joined agent that hears the seat, under the name the
        call shows for the seat. `ends_turn` says it is the sentence of the seat's newest item, which ends its turn."""
        if isinstance(view := await self._transitions.seat_view(seat), RoomView):
            await self.speech.person_said(view.room_id, seat, text, began_at, item_id, ends_turn=ends_turn)

    def is_live_agent(self, person: Person) -> bool:
        """Whether the person is an agent with an account of its own whose lease is registered."""
        return person in self._leases.agents.by_person

    async def accept(
        self,
        person: Person,
        accepted: AcceptInvitationArguments,
        figure: Figure | None,
        voices: tuple[str, ...] = (),
    ) -> DialOutcome:
        """Turn the agent's open invitation into its tile, bound to the owner's seat the invitation names; the tile
        shows the figure only when an allowed source holds it, and the agent keeps `voices` for its sentences."""
        room_id = accepted.place.id
        room_ref = room_reference(room_id)
        verdict = judge_figure(self._figure_sources, figure)
        outcome = await self._transitions.apply(
            room_id, partial(self._accept, person, accepted, verdict, voices), gone=AgentRefusal.STALE_INVITATION
        )
        if isinstance(outcome, DialedAgent):
            await logger.ainfo(INVITATION_CLOSED_EVENT, room_ref=room_ref, reason="accepted")
            await self.figures.log_refusals(room_id, verdict)
            await self._update_offers(room_id)
        elif outcome is not AgentRefusal.STALE_INVITATION:
            await logger.ainfo(INVITATION_CLOSED_EVENT, room_ref=room_ref, reason="refused")
        return outcome

    def _accept(
        self,
        person: Person,
        accepted: AcceptInvitationArguments,
        verdict: FigureVerdict,
        voices: tuple[str, ...],
        view: RoomView,
        transition: Transition,
    ) -> DialOutcome:
        live = self._leases.agents.by_person.get(person)
        room_id = view.room_id
        entry = self._places.entry(person, room_id)
        invitation = None if entry is None else entry.invitation
        if live is None or entry is None or invitation is None:
            return AgentRefusal.STALE_INVITATION
        facts = self._offers.accept_facts(view, live, invitation)
        decided = check_accept(entry, accepted, facts, now=self._now())
        if isinstance(decided, AcceptRefused):
            if decided.ended is not None:
                self._invitations.end(view, person, decided.ended, transition)
            return AgentRefusal(decided.refusal.value)
        sponsor = PeerId(invitation.bound_to)
        agent_id = secrets.token_hex(AGENT_ID_BYTES)
        agent = DialedAgent(agent_id, live.name, person, sponsor, room_id, verdict.shown, voices, invitation.owner)
        transition.after_commit(partial(self._invitations.close_with, person, room_id, decided.entry))
        inviter = PeerId(invitation.inviter)
        self._seat(view, agent, transition, bringer=inviter if view.room_of(inviter) == room_id else None)
        return agent

    async def decline(self, person: Person, declined: DeclineInvitationArguments) -> DeclineInvitationRefusal | None:
        """End the agent's standing invitation as its expiry does and tell the seat that made it the outcome of the
        reason; the refusal, or nothing when it ended. A decline seats nothing, so it needs no lease."""
        room_id = declined.place.id
        refusal = await self._transitions.apply(
            room_id, partial(self._decline, person, declined), gone=DeclineInvitationRefusal.STALE_INVITATION
        )
        if refusal is None:
            await logger.ainfo(INVITATION_CLOSED_EVENT, room_ref=room_reference(room_id), reason="declined")
        return refusal

    def _decline(
        self, person: Person, declined: DeclineInvitationArguments, view: RoomView, transition: Transition
    ) -> DeclineInvitationRefusal | None:
        decided = check_decline(self._places.entry(person, view.room_id), declined, now=self._now())
        if isinstance(decided, DeclineInvitationRefusal):
            return decided
        self._invitations.end(view, person, decided, transition)
        return None

    async def agent_called(self, person: Person, own_account: OwnAccount) -> None:
        """An admitted call of an agent with an account of its own: renew its lease, or register it. A lease that ran
        out or another owner ends the old registration first."""
        await self._leases.admit(person, own_account)

    async def listening_changed(self) -> None:
        """Some agent's listen on its standing started or ended: the offers of every room follow it, as a lease's start
        and end do."""
        await self._update_every_room_offers()

    def on_frame(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> bool:
        row = self._frame_rows.get(frame.signal_type)
        if row is None:
            return False
        row.in_room(peer_id, frame, view, transition)
        return True

    def on_frame_outside(self, peer_id: PeerId, frame: ForeignFrame, change: SendingChange) -> bool:
        """A seat in no call is refused an add and a switch of an agent as gone; every other frame it sends is dropped,
        and a frame that breaks its type's form is an invalid message as in a call."""
        row = self._frame_rows.get(frame.signal_type)
        if row is None:
            return False
        row.parse(frame)
        if row.refused_outside:
            change.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.GONE)).to_json())
        return True

    def _on_send_away(self, peer_id: PeerId, asked: SendAwayAsked, view: RoomView, transition: Transition) -> None:
        if agent := self._offers.on_send_away(peer_id, asked, view, transition, now=self._now()):
            self._send_away(view, agent, transition)

    def _on_add(self, peer_id: PeerId, asked: AddAsked, _view: RoomView, transition: Transition) -> None:
        self._offers.on_add(self._leases.agents, peer_id, asked, transition)

    def _on_look_answer(self, peer_id: PeerId, answer: LookAnswer, _view: RoomView, transition: Transition) -> None:
        self._seeing.answered(peer_id, answer, transition)

    def seat_joined(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """Show a seat that just joined the agents already in its room, and the agents it may add."""
        self._seat_views.joined(peer_id, view.room_id)
        for agent in self._places.joined_in(view.room_id):
            tell_joined(view, agent, self.figures.framing_of(agent), [peer_id], transition)
            self._switches.tell_hearing(agent, peer_id, transition)
            self.figures.tell_turn_state(agent, peer_id, transition)
            self._agent_speech.tell_held(view, transition, agent, peer_id)
        self._ear_marks.tell(view, transition, [peer_id])
        self._offer(view, transition)

    def seat_changed(self, view: RoomView | NoRoom, peer_id: PeerId, change: Change) -> None:
        """A seat that left its room ends its sound session and its unheard state at once and takes its places out in a
        change of that room, which holds its agents for `seat_left`; a seat that parked or resumed ends or lets its
        agents go on at once and tells the agents it sponsors."""
        bound = self._places.bound_to(peer_id)
        seat_room = self._seat_views.room_of(peer_id) if isinstance(view, NoRoom) else None
        if seat_room is not None:
            self._seat_views.left(peer_id)
            self._hearing.seat_ended(seat_room, peer_id)
            self._ear_marks.forget_unheard(seat_room)
            change.in_room(seat_room, partial(self._take_out_places_of_departed, peer_id, bound))
            return
        if view.is_parked(peer_id):
            self._hearing.end_sound(peer_id)
            for _, _, place in bound:
                if isinstance(place, DialedAgent):
                    self._agent_speech.park(place)
                    self._seeing.ended(place)
        if isinstance(view, RoomView):
            self._ear_marks.seat_changed(view)
            self._transitions.in_own_turn(self._update_offers(view.room_id), OFFERS_FAILED_EVENT)
        self._tell_sponsors(bound)

    def _tell_sponsors(self, bound: list[tuple[Person, str, Place]]) -> None:
        for person in {person for person, _, _ in bound}:
            self._on_changed(person)

    def _take_out_places_of_departed(
        self, peer_id: PeerId, bound: list[tuple[Person, str, Place]], view: RoomView | NoRoom, change: Change
    ) -> None:
        del view
        now = self._now()
        invitations = []
        for person, room_id, place in bound:
            if isinstance(place, OpenInvitation):
                if (abandoned := self._invitations.abandon(person, room_id, now, change)) is not None:
                    invitations.append(abandoned)
            else:
                change.after_commit(partial(self._places.take_out, person, room_id))
        if invitations:
            change.after_commit(partial(self._abandoned.__setitem__, peer_id, invitations))
        joined = [place for _, _, place in bound if isinstance(place, DialedAgent)]
        for agent in joined:
            self._agent_ended(agent, change)
        if joined:
            change.after_commit(partial(self._departed.__setitem__, peer_id, joined))
        change.after_commit(partial(self._tell_sponsors, bound))

    def seat_left(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """Announce the tiles of the agents the seat took with it and the agents the others may add now, then tell the
        seats that invited the owner's agents how their invitation ended."""
        self.figures.seat_left(peer_id)
        for agent in self._departed.pop(peer_id, []):
            tell_left(agent, view.members, transition)
        self._offer(view, transition)
        for invitation in self._abandoned.pop(peer_id, []):
            self._invitations.tell_abandoned(view, transition, invitation)

    def rooms_kept(self) -> tuple[str, ...]:
        return self._places.rooms_held()

    def person_part(self, view: RoomView | NoRoom, account: str, *, call_ends: bool) -> PersonPart:
        return self._holdings.part(view, account, call_ends=call_ends)

    def take_out(self, view: RoomView, account: str, transition: Transition, *, call_ends: bool) -> PersonPart:
        return self._holdings.take_out(view, account, transition, call_ends=call_ends)

    async def forget(self, account: str) -> None:
        """What the room take-outs left of the account on this process: the registrations of its own and of the agents
        it owns with their leases, every place still held under the account or by those agents, the epochs, the
        hearing token held for it; then the offers of every room, which no longer name the agents. It runs after the
        account's seats have gone, because an owner's seat that leaves reads the registration of its agent."""
        gone = self._leases.release(account)
        persons = dict.fromkeys(
            [*(agent.person for agent in gone), *(person for person, _ in self._places.places_under(account))]
        )
        for person in persons:
            await self._leases.end_places(person)
        for person, room_id in self._places.drop_epochs_of(account):
            self._invitations.drop(person, room_id)
        self._held_hearing.forget(account)
        await self._update_every_room_offers()

    def room_ended(self, room_id: str) -> None:
        """Drop the room's places and seats; the room's seats hear the end itself."""
        self._forget_seats_of_ended_room(room_id)
        holders = {person for person, held_room, _ in self._places.entries() if held_room == room_id}
        self._hearing.room_ended(room_id)
        self._ear_marks.forget_unheard(room_id)
        ended = self._places.joined_in(room_id)
        self._places.drop_room(room_id)
        for agent in ended:
            self._end_looks_and_voice(agent)
        for person in holders:
            self._on_changed(person)

    def _forget_seats_of_ended_room(self, room_id: str) -> None:
        for sponsor in [sponsor for sponsor, gone in self._departed.items() if gone[0].room_id == room_id]:
            del self._departed[sponsor]
        for sponsor in [sponsor for sponsor, gone in self._abandoned.items() if gone[0].room_id == room_id]:
            del self._abandoned[sponsor]
        self._seat_views.room_ended(room_id)

    async def shut_down(self) -> None:  # NOSONAR(S7503) the call core awaits a feature's shutdown
        for room_id in {agent.room_id for agent in self._places.joined()}:
            self._hearing.room_ended(room_id)
            self._ear_marks.forget_unheard(room_id)
        ended = self._places.joined()
        self._places.clear()
        self.speech.stop_recovery()
        for agent in ended:
            self._end_looks_and_voice(agent)
        self._departed.clear()
        self._abandoned.clear()
        self._seat_views.clear()
        self._leases.clear()

    async def run_work(self, work: Work, live_seats: LiveSeats, room: WorkRoom) -> None:
        """Read the groups of the seat's session and apply what the read found to the room. The read starts before
        anything awaits after the transition that dispatched it, so its seat still sits in the room."""
        read = cast("GroupsRead", work)  # the only work participation dispatches
        groups = await self._groups_of(live_seats.connection_of(read.seat))
        await room.apply(partial(self._groups_read, read, groups), gone=None)

    def stop_work(self, key: str) -> None:
        """A read waits on the issuer, so it ends only when cancelled."""
        self._transitions.cancel(key)

    def _groups_read(
        self, read: GroupsRead, groups: frozenset[str] | None, view: RoomView, transition: Transition
    ) -> None:
        """Keep the memberships a read found and let the act it was for decide on them, unless the seat has left
        meanwhile; a read for the offers asks for no act, so a failure retries at the next trigger."""
        if view.room_of(read.seat) is None:
            return
        membership = self._offers.keep(read, groups, view.room_id, transition)
        match read.act:
            case Adding() as adding:
                self._added(view, read.seat, adding, membership, transition)
            case SendingAway() as sending:
                self._sent_away(view, read.seat, sending, membership, transition)
            case _:
                transition.follow(partial(self._offer, read=False))

    def _added(
        self, view: RoomView, seat: PeerId, adding: Adding, membership: Membership, transition: Transition
    ) -> None:
        refusal: AgentRefusal | InviteRefusal | None
        lapsed: Ended | None = None
        if membership is Membership.FAILED:
            refusal = AgentRefusal.UNAVAILABLE
        else:
            now = self._now()
            lapsed = self._invitations.close_lapsed(view, adding.agent.person, now, transition)
            entry = lapsed.entry if lapsed is not None else self._places.entry(adding.agent.person, view.room_id)
            refusal = self._invite(
                view, seat, adding.agent, now, entry, transition, inviter_is_member=membership is Membership.MEMBER
            )
        transition.follow(partial(self._offered_then_told, seat, adding.agent.person, lapsed, refusal))

    def _offered_then_told(
        self,
        seat: PeerId,
        agent: Person,
        lapsed: Ended | None,
        refusal: AgentRefusal | InviteRefusal | None,
        view: RoomView,
        transition: Transition,
    ) -> None:
        """The final offers, then the end of an invitation the call replaced, which its inviter hears of after them,
        then the refusal, after which every offers frame a seat gets is a later one that clears it."""
        self._offer(view, transition)
        if lapsed is not None:
            self._invitations.tell_outcome(view, agent, lapsed, transition)
        self._refuse(seat, refusal, transition)

    def _sent_away(
        self, view: RoomView, seat: PeerId, sending: SendingAway, membership: Membership, transition: Transition
    ) -> None:
        """Send the agent away when the call as the read leaves it allows it, else the offers go before any refusal."""
        decided = self._offers.after_send_away_read(view, seat, sending.agent, membership, now=self._now())
        if isinstance(decided, DialedAgent):
            self._send_away(view, decided, transition)
            return
        transition.follow(partial(self._offered_then_refused, seat, decided))

    def _offered_then_refused(
        self, seat: PeerId, refusal: AgentRefusal | None, view: RoomView, transition: Transition
    ) -> None:
        self._offer(view, transition)
        self._refuse(seat, refusal, transition)

    @staticmethod
    def _refuse(seat: PeerId, refusal: AgentRefusal | InviteRefusal | None, transition: Transition) -> None:
        if refusal is not None:
            transition.send(seat, AgentRefusedFrame(control_refusal_of(refusal)).to_json())

    def _invite(
        self,
        view: RoomView,
        inviter: PeerId,
        live: LiveAgent,
        now: datetime,
        entry: BookEntry,
        transition: Transition,
        *,
        inviter_is_member: bool,
    ) -> AgentRefusal | InviteRefusal | None:
        """Call the agent as the calling standard decides on the facts of the call now and its row `entry`: the refusal,
        or nothing when an invitation stands. A repeated call by the seat that made the open invitation changes nothing;
        a new invitation is kept once the transition has committed."""
        decided = self._offers.call(
            view,
            inviter,
            live,
            self._leases.agents,
            entry=entry,
            inviter_is_member=inviter_is_member,
            invitation_id=secrets.token_hex(AGENT_ID_BYTES),
            now=now,
        )
        if not isinstance(decided, Invited):
            return decided
        if decided.entry != entry:
            transition.after_commit(
                partial(self._places.write, live.person, view.room_id, decided.entry),
                partial(self._invitations.arm, live.person, view.room_id, decided.invitation.expires_at, now),
                partial(self._on_changed, live.person),
                partial(logger.info, "agent.invited", room_ref=room_reference(view.room_id)),
            )
        return None

    async def _standing_in(self, person: Person, room_id: str, place: Place) -> PlaceStanding:
        state = state_of(place, await self._transitions.view(room_id))
        if isinstance(place, OpenInvitation):
            invitation = InvitationStanding(place.id, self._places.epoch_of(person, room_id), place.expires_at)
            return PlaceStanding(room_id, state, invitation)
        return PlaceStanding(room_id, state)

    async def _write_line(self, agent: DialedAgent, line: str) -> None:
        """Show the agent's written line to every joined agent's window and every seat in its room."""
        self.speech.line_said(agent.room_id, LineKind.AGENT, agent.name, line, account=agent.person.subject)
        await self._tell(
            agent.room_id, await self._recipients(agent.room_id), AgentLineFrame(agent.agent_id, agent.name, line)
        )

    async def _active_agent(self, person: Person, room_id: str) -> DialedAgent | AgentRefusal:
        """The person's agent in the room when it is joined and its sponsor's seat is connected, else why it is not."""
        agent = self._places.get(person, room_id)
        if not isinstance(agent, DialedAgent):
            return AgentRefusal.GONE
        return AgentRefusal.SPONSOR_AWAY if (await self._transitions.view(room_id)).is_parked(agent.sponsor) else agent

    def _agent_ended(self, agent: DialedAgent, change: Change) -> None:
        """The agent's removal, leave or lease end: it frees its place and, once the change has committed, hears and
        speaks nothing more."""
        change.release_agent_place(agent.agent_id)
        change.after_commit(
            partial(self._hearing.agent_ended, agent),
            partial(self._ear_marks.forget_unheard, agent.room_id),
            partial(self._end_looks_and_voice, agent),
        )

    def _end_looks_and_voice(self, agent: DialedAgent) -> None:
        self._agent_speech.end(agent)
        self._seeing.ended(agent)
        self.figures.agent_ended(agent)
        self.video_looks.agent_ended(agent)

    def _row_key(self, person: Person) -> str:
        """The key of the person's agent's row: the one rule that names a row by its account."""
        return self._row_key_of(person.subject)

    def _now(self) -> datetime:
        """The wall clock's time, which every decision of the calling standard reads."""
        return datetime.fromtimestamp(self._wall_clock(), UTC)

    def _is_working(self, key: str) -> bool:
        return self._transitions.is_working(key)

    async def _seat_view(self, seat: PeerId) -> RoomView | NoRoom:
        """The view of the room a seat sits in, which names the seat and its account."""
        return await self._transitions.seat_view(seat)

    async def _recipients(self, room_id: str) -> list[PeerId]:
        """The room's seats now, none once the room has ended."""
        return list((await self._transitions.view(room_id)).members)

    def _send_away(self, view: RoomView, agent: DialedAgent, transition: Transition) -> None:
        """Take the agent away as the calling standard's send-away decides, and tell every seat, offers included."""
        row = after_send_away(self._places.entry(agent.person, agent.room_id))
        transition.after_commit(partial(self._places.remove, agent.person, agent.room_id, row))
        self._removed(view, agent, transition)
        transition.follow(self._offer)

    def _removed(self, view: RoomView, agent: DialedAgent, transition: Transition) -> None:
        self._agent_ended(agent, transition)
        transition.after_commit(partial(self._on_changed, agent.person))
        tell_left(agent, view.members, transition)

    async def _tell_room(self, agent: DialedAgent, frame: ParticipationFrame, supersedes: Supersedes | None) -> None:
        """Send the frame to every seat in the agent's room."""
        send = partial(send_in_room, frame=frame, supersedes=supersedes)
        await self._transitions.apply(
            agent.room_id, lambda view, transition: send(view, transition, view.members), gone=None
        )

    async def _tell(
        self, room_id: str, peer_ids: Sequence[str], frame: ParticipationFrame, supersedes: Supersedes | None = None
    ) -> None:
        """Send to each seat that still sits in the room: a room that has ended gets nothing more."""
        seats = [PeerId(peer_id) for peer_id in peer_ids]
        await self._transitions.apply(
            room_id, partial(send_in_room, peer_ids=seats, frame=frame, supersedes=supersedes), gone=None
        )

    async def _update_every_room_offers(self) -> None:
        for room_id in self._seat_views.rooms():
            await self._update_offers(room_id)

    async def _update_offers(self, room_id: str, *, read: bool = True) -> None:
        await self._transitions.apply(room_id, partial(self._offer, read=read), gone=None)

    def _offer(self, view: RoomView, transition: Transition, *, read: bool = True) -> None:
        self._offers.send(view, transition, self._leases.agents, now=self._now(), read=read)
