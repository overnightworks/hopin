"""The video sessions agents hold while they are joined, the viewers seats hold of their faces, and who may have one.

A session is one per agent at most, opened by the connector, kept until the agent's place ends and closed with it, and
each attempt writes one `video_session.ended` line. An attempt that ends for good, before a session opens or after it,
leaves the agent on the next look it can show; the connector opens no second session in that place. A session survives a
parked sponsor, which keeps the agent's place.

Every seat of the call is told the agent's video look, a path of HopIn's own, while its session is open, and that it is
gone once the session ended. A seat reports why its face ended, which is written at most once before the seat's first
start of a viewer of that agent and once per start.

A seat watches an agent's face from its report that the face is drawn, taken while it holds a viewer, until it reports
the face's end or that its page is hidden, or its viewer ends or is replaced, which its leaving, removal, park and the
session's end do. A hidden page reports the face drawn again once it is visible.

A seat holds one viewer per agent. A start is taken before the service is asked, and a newer start of the seat, the
seat's leaving, removal or park and the session's end each void it; only a start that still stands, of a seat that is
still admitted, keeps the viewer it was granted.

`VideoSession` is the port of an open session: its viewers and its end, which this module drives, and the sentences sent
to it with what the service says of their playback. Picture and sound of a session are not this module's: its
`SessionWatcher` is told each session that opens, with whether any seat watches it, and each that ends, and feeds it."""

import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final, Protocol

from logline import StepTimer

from hopin.participation.frames import AgentVideoFrame
from hopin.participation.participants import DialedAgent
from hopin.participation.telling import announce_in_own_turn, send_in_room
from hopin.participation.vocabulary import VIDEO_VIEWER_PATH, ParticipationSignal
from hopin.rooms.reference import room_reference
from hopin.signaling.call_store import COMMIT_FAILURES
from hopin.signaling.replay import Supersedes
from hopin.signaling.transition import NoRoom

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from hopin.participation.frame_rows import EndReported
    from hopin.participation.person import Person
    from hopin.participation.places import Places
    from hopin.participation.vocabulary import VideoEnd, VideoFailure
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import FeatureTransitions, RoomView, Transition

_STEPS: Final = logging.getLogger(__name__)


@dataclass(frozen=True)
class SentenceStarted:
    """A sentence's first frame left for the viewers."""

    sentence_id: str


@dataclass(frozen=True)
class SentenceStopped:
    """A sentence's last frame left; `audio_end_ms` is its whole sound."""

    sentence_id: str
    audio_end_ms: int


@dataclass(frozen=True)
class SentenceCleared:
    """A clear dropped the sentence; `audio_end_ms` is the part of its sound that had left."""

    sentence_id: str
    audio_end_ms: int


type SentencePlayback = SentenceStarted | SentenceStopped | SentenceCleared


class VideoSession(Protocol):
    """An open session on the video service.

    One writer awaits the sentence verbs in order. A verb on a session that is closed, or whose connection closes under
    it, ends quietly: the session reports its end by itself."""

    @property
    def session_id(self) -> str:
        """The service's id of the session."""

    def close(self) -> None:
        """Begin closing the session: the connection ends on the connector's own task, so this never blocks. A closed
        session is not closed again."""

    def end(self, failure: VideoFailure) -> None:
        """Close the session and report why it ended."""

    def end_viewer(self, viewer_id: str) -> Awaitable[None]:
        """Begin ending the service's viewer of that id, without blocking; the awaitable is done once the service has
        ended it, or once the session is closed because HopIn could not."""

    @property
    def max_queued_audio_seconds(self) -> float:
        """The seconds of sound the service holds queued at most, more than which end the session."""

    def takes_rate(self, rate: int) -> bool:
        """Whether a sentence may carry sound of that sample rate."""

    async def start_sentence(self, sentence_id: str, rate: int, traceparent: str | None = None) -> None:
        """Open a sentence of sound at a rate the session takes; one sentence is open at a time."""

    async def send_sound(self, pcm: bytes) -> None:
        """Send PCM16 little-endian mono of the open sentence."""

    async def end_sentence(self, sentence_id: str) -> None:
        """The open sentence has all its sound."""

    async def clear_sentences(self) -> None:
        """Drop the playing sentence and every queued one, the open one included."""

    def listen(self, listener: Callable[[SentencePlayback], None]) -> None:
        """Have `listener` hear each playback event of the service from now on."""


class SessionWatcher(Protocol):
    """Hears which agents have an open session."""

    def opened(self, agent: DialedAgent, session: VideoSession, watched: Callable[[], bool]) -> None:
        """The agent's session is open; `watched` says whether a seat watches its face at the moment it is asked."""

    def ended(self, agent: DialedAgent) -> None:
        """The agent's open session is over, for whatever reason."""


@dataclass(frozen=True)
class SeatViewer:
    """A viewer a seat holds: the id HopIn gave it, which the seat's page knows, and the service's own."""

    id: str
    service_id: str = field(repr=False)


@dataclass(frozen=True)
class Admission:
    """A seat of an account that may start or end a viewer of the agent's face now."""

    account: str
    agent: DialedAgent
    seat: PeerId
    session: VideoSession


@dataclass(frozen=True, eq=False)
class ViewerStart:
    """One start of a seat's viewer, and the end of the seat's older viewer still under way, if any."""

    admitted: Admission
    older_ended: Awaitable[None] | None


@dataclass
class _SeatWatch:
    """What one seat has of one agent's face."""

    start: ViewerStart | None = None
    viewer: SeatViewer | None = None
    ending: Awaitable[None] | None = None
    watching: bool = False
    """Whether the seat's page said that it draws the face of the viewer it holds, and not since that it is hidden."""


@dataclass
class _SeatReports:
    """How often a seat has started a viewer of an agent's face, and that count when its end was last written."""

    starts: int = 0
    written: int | None = None


@dataclass(frozen=True)
class _Held:
    session: VideoSession
    attempt: StepTimer
    watches: dict[PeerId, _SeatWatch] = field(default_factory=dict)

    def end_viewer_of(self, watch: _SeatWatch) -> None:
        """End the viewer the watch holds, if any."""
        if watch.viewer is not None:
            watch.ending = self.session.end_viewer(watch.viewer.service_id)
            watch.viewer = None
            watch.watching = False

    def watched(self) -> bool:
        return any(watch.watching for watch in self.watches.values())

    def viewing(self, seat: PeerId) -> _SeatWatch | None:
        """The seat's watch, while it holds a viewer."""
        watch = self.watches.get(seat)
        return None if watch is None or watch.viewer is None else watch


class VideoLooks:
    """The video sessions of the agents joined now and the viewers their faces have."""

    def __init__(
        self, places: Places, seat_view: Callable[[PeerId], Awaitable[RoomView | NoRoom]], watcher: SessionWatcher
    ) -> None:
        self._places = places
        self._seat_view = seat_view
        self._watcher = watcher
        self._held: dict[str, _Held] = {}
        # What each seat reported of an agent's face, by the agent's id, from the first session opened in the agent's
        # place until that place ends.
        self._reports: dict[str, dict[PeerId, _SeatReports]] = {}
        self._transitions: FeatureTransitions

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    def video_of(self, agent: DialedAgent) -> str | None:
        """The video look the seats show of the agent now: none while it has no open session."""
        return f"{VIDEO_VIEWER_PATH}/{agent.agent_id}" if agent.agent_id in self._held else None

    def joined(self, person: Person, room_id: str) -> DialedAgent | None:
        """The person's agent joined in the room now, or nothing."""
        place = self._places.get(person, room_id)
        return place if isinstance(place, DialedAgent) else None

    def holds_place(self, agent: DialedAgent) -> bool:
        """Whether the agent still holds the place it joined with; the same person's agent that joined again since
        holds another one."""
        current = self.joined(agent.person, agent.room_id)
        return current is not None and current.agent_id == agent.agent_id

    @staticmethod
    def attempt(agent: DialedAgent) -> StepTimer:
        """The `video_session.ended` line of a new attempt, started now and written once, when the attempt ends."""
        return StepTimer("video_session.ended", _STEPS, room_ref=room_reference(agent.room_id), agent_id=agent.agent_id)

    def refused(self, agent: DialedAgent, attempt: StepTimer, failure: VideoFailure) -> None:
        """The attempt ends for good: its line says `refused` for `failure`, unless the agent's place ended first and
        wrote it as `ok`. The agent stays on the next look it can show."""
        if (held := self._held.get(agent.agent_id)) is not None and held.attempt is attempt:
            del self._held[agent.agent_id]
            self._watcher.ended(agent)
            self._tell(agent)
        attempt.refuse(failure.value)
        attempt.end()

    def opened(self, agent: DialedAgent, session: VideoSession, attempt: StepTimer) -> None:
        """Keep the session the attempt opened for the agent; a session handed over after the agent's place ended, even
        when the same person's agent joined again since, is closed at once."""
        if not self.holds_place(agent):
            session.close()
            attempt.end()
            return
        held = self._held[agent.agent_id] = _Held(session, attempt)
        self._reports.setdefault(agent.agent_id, {})
        self._watcher.opened(agent, session, held.watched)
        self._tell(agent)

    def agent_ended(self, agent: DialedAgent) -> None:
        """The agent's removal, leave, lease end, call end or HopIn's shutdown: its session closes and its line says
        `ok`. The service ends the session's viewers with it."""
        self._reports.pop(agent.agent_id, None)
        held = self._held.pop(agent.agent_id, None)
        if held is not None:
            self._watcher.ended(agent)
            held.session.close()
            held.attempt.end()

    async def admit(self, account: str, agent_id: str, seat: PeerId) -> Admission | None:
        """The admission of a seat the account holds, not parked, in the call the agent is joined in, while the agent's
        session is open; nothing for anyone else, nor when the call's records cannot be read."""
        try:
            view = await self._seat_view(seat)
        except COMMIT_FAILURES:
            return None
        if isinstance(view, NoRoom) or seat not in view.seats_in(account) or view.is_parked(seat):
            return None
        agent = self._places.joined_agent(view.room_id, agent_id)
        held = self._held.get(agent_id)
        if agent is None or held is None:
            return None
        return Admission(account, agent, seat, held.session)

    def start(self, admitted: Admission) -> ViewerStart | None:
        """A new start of the seat's viewer, which ends the one the seat holds; nothing once the agent's session has
        ended."""
        held = self._held.get(admitted.agent.agent_id)
        if held is None:
            return None
        watch = held.watches.setdefault(admitted.seat, _SeatWatch())
        held.end_viewer_of(watch)
        watch.start = ViewerStart(admitted, watch.ending)
        self._reports[admitted.agent.agent_id].setdefault(admitted.seat, _SeatReports()).starts += 1
        return watch.start

    async def still_admitted(self, start: ViewerStart) -> bool:
        """Read the start's admission again: whether it holds and, with nothing between the read and this, the start
        still stands."""
        admitted = start.admitted
        if await self.admit(admitted.account, admitted.agent.agent_id, admitted.seat) is None:
            return False
        return self._held[admitted.agent.agent_id].watches[admitted.seat].start is start

    async def keep(self, start: ViewerStart, viewer: SeatViewer) -> bool:
        """Keep the granted viewer for the seat while its start is still admitted; whether it was kept."""
        if not await self.still_admitted(start):
            return False
        self._held[start.admitted.agent.agent_id].watches[start.admitted.seat].viewer = viewer
        return True

    def end_viewer(self, admitted: Admission, viewer_id: str) -> Awaitable[None] | None:
        """Begin ending the admitted seat's viewer of that id; nothing when the seat holds none under it."""
        held = self._held[admitted.agent.agent_id]
        watch = held.watches.get(admitted.seat)
        if watch is None or watch.viewer is None or watch.viewer.id != viewer_id:
            return None
        held.end_viewer_of(watch)
        return watch.ending

    def seat_gone(self, seat: PeerId) -> None:
        """The seat left, was removed or parked: its starts are void and its viewers end."""
        for held in self._held.values():
            if (watch := held.watches.get(seat)) is not None:
                watch.start = None
                held.end_viewer_of(watch)

    def shown(self, peer_id: PeerId, agent_id: str, view: RoomView, transition: Transition) -> None:
        """Take a seat's report that it draws the agent's face: once the transition has committed, the seat watches if
        it still holds a viewer of the agent's open session then. A report from a seat without one, or for an agent not
        joined in the seat's room, is dropped without an answer."""
        if self._places.joined_agent(view.room_id, agent_id) is not None and self._viewing(agent_id, peer_id):
            transition.after_commit(partial(self._watch, agent_id, peer_id, watching=True))

    def hidden(self, peer_id: PeerId, agent_id: str, view: RoomView, transition: Transition) -> None:
        """Take a seat's report that its page is hidden, so nobody sees the agent's face there: once the transition has
        committed, the seat stops watching and keeps its viewer. A report from a seat without one, or for an agent not
        joined in the seat's room, is dropped without an answer."""
        if self._places.joined_agent(view.room_id, agent_id) is not None:
            transition.after_commit(partial(self._watch, agent_id, peer_id, watching=False))

    def ended(self, peer_id: PeerId, reported: EndReported[VideoEnd], view: RoomView, transition: Transition) -> None:
        """Once the transition has committed, stop the seat's watch of the agent's face and write down the closed code
        the seat reports for why the video look ended. A report for an agent not joined in the seat's room or with no
        session opened in its place is dropped without an answer, and a further one since the seat's last start is not
        written down."""
        agent = self._places.joined_agent(view.room_id, reported.agent_id)
        seats = self._reports.get(reported.agent_id)
        if agent is None or seats is None:
            return
        transition.after_commit(partial(self._watch, agent.agent_id, peer_id, watching=False))
        seat = seats.get(peer_id, _SeatReports())
        if seat.written != seat.starts:
            transition.after_commit(partial(self._keep_report, agent, peer_id, seat.starts, reported.code))

    def seat_left(self, peer_id: PeerId) -> None:
        """Forget what the seat reported and started, so a seat that comes back does not grow what is kept."""
        for seats in self._reports.values():
            seats.pop(peer_id, None)

    def _viewing(self, agent_id: str, seat: PeerId) -> _SeatWatch | None:
        held = self._held.get(agent_id)
        return None if held is None else held.viewing(seat)

    def _watch(self, agent_id: str, seat: PeerId, *, watching: bool) -> None:
        if (watch := self._viewing(agent_id, seat)) is not None:
            watch.watching = watching

    def _keep_report(self, agent: DialedAgent, peer_id: PeerId, starts: int, code: VideoEnd) -> None:
        self._reports[agent.agent_id].setdefault(peer_id, _SeatReports()).written = starts
        StepTimer(
            "video_viewer.ended",
            _STEPS,
            room_ref=room_reference(agent.room_id),
            agent_id=agent.agent_id,
            code=code.value,
        ).end()

    def _tell(self, agent: DialedAgent) -> None:
        announce_in_own_turn(self._transitions, agent, self._tell_video(agent))

    async def _tell_video(self, agent: DialedAgent) -> None:
        await self._transitions.apply(agent.room_id, partial(self._send_video, agent), gone=None)

    def _send_video(self, agent: DialedAgent, view: RoomView, transition: Transition) -> None:
        """Tell every seat the look the agent has now, read here and not when the step was started, so steps that run
        late never tell an earlier one; an agent that no longer holds its place tells nothing."""
        if not self.holds_place(agent):
            return
        supersedes = Supersedes(frozenset({ParticipationSignal.AGENT_VIDEO}), holding=("agent_id", agent.agent_id))
        frame = AgentVideoFrame(agent.agent_id, self.video_of(agent))
        send_in_room(view, transition, view.members, frame, supersedes)
