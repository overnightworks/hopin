"""The video sessions agents hold while they are joined, the viewers seats hold of their faces, and who may have one.

A session is one per agent at most, opened by the connector, kept until the agent's place ends and closed with it, and
each attempt writes one `video_session.ended` line. An attempt that ends for good, before a session opens or after it,
leaves the agent on the next look it can show; the connector opens no second session in that place. A session survives a
parked sponsor, which keeps the agent's place.

A seat holds one viewer per agent. A start is taken before the service is asked, and a newer start of the seat, the
seat's leaving, removal or park and the session's end each void it; only a start that still stands, of a seat that is
still admitted, keeps the viewer it was granted. Sound and picture of a session are not this module's: it knows a
session only as something that has viewers and can be closed."""

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol

from logline import StepTimer

from hopin.participation.participants import DialedAgent
from hopin.rooms.reference import room_reference
from hopin.signaling.call_store import COMMIT_FAILURES
from hopin.signaling.transition import NoRoom

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from hopin.participation.person import Person
    from hopin.participation.places import Places
    from hopin.participation.vocabulary import VideoFailure
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import RoomView

_STEPS: Final = logging.getLogger(__name__)


class VideoSession(Protocol):
    """An open session on the video service."""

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


class VideoLooks:
    """The video sessions of the agents joined now and the viewers their faces have."""

    def __init__(self, places: Places, seat_view: Callable[[PeerId], Awaitable[RoomView | NoRoom]]) -> None:
        self._places = places
        self._seat_view = seat_view
        self._held: dict[str, _Held] = {}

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
        attempt.refuse(failure.value)
        attempt.end()

    def opened(self, agent: DialedAgent, session: VideoSession, attempt: StepTimer) -> None:
        """Keep the session the attempt opened for the agent; a session handed over after the agent's place ended, even
        when the same person's agent joined again since, is closed at once."""
        if not self.holds_place(agent):
            session.close()
            attempt.end()
            return
        self._held[agent.agent_id] = _Held(session, attempt)

    def agent_ended(self, agent: DialedAgent) -> None:
        """The agent's removal, leave, lease end, call end or HopIn's shutdown: its session closes and its line says
        `ok`. The service ends the session's viewers with it."""
        held = self._held.pop(agent.agent_id, None)
        if held is not None:
            held.session.close()
            held.attempt.end()

    async def admit(self, account: str, agent_id: str, seat: PeerId) -> Admission | None:
        """The admission of a seat the account holds, not parked, in the call the agent is joined in, while the agent's
        session is open; nothing for anyone else, nor when the call's records cannot be read."""
        try:
            view = await self._seat_view(seat)
        except COMMIT_FAILURES:
            # A seat of the room that leaves while the view is read makes the read raise.
            return None
        if isinstance(view, NoRoom) or seat not in view.seats_in(account) or view.is_parked(seat):
            return None
        agent = next((each for each in self._places.joined_in(view.room_id) if each.agent_id == agent_id), None)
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
