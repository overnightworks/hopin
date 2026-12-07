"""Which ear marks show on each seat of a room, and why a seat is not heard, told to every seat."""

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from hopin.participation.frames import HeardSeat, HeardSeatsFrame
from hopin.participation.telling import send_in_room
from hopin.participation.vocabulary import HearingFailure, ParticipationSignal, ServiceBusy
from hopin.signaling.frames import PeerId
from hopin.signaling.replay import Supersedes
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Awaitable, Sequence

    from hopin.participation.hearing import Hearing, HearingHandle
    from hopin.participation.participants import DialedAgent
    from hopin.participation.places import Places
    from hopin.participation.vocabulary import HopFailure
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import FeatureTransitions, RoomView, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

NEWEST_SNAPSHOT = Supersedes(frozenset({ParticipationSignal.HEARD_SEATS}))


def _log_telling_failed(error: BaseException) -> None:
    """A telling of the room's ear marks that failed, by the error's type alone."""
    logger.error("ear_marks.failed", error_type=type(error).__name__)


@dataclass(frozen=True)
class _SeatState:
    room_id: str
    failure: HearingFailure


class EarMarks:
    """Decides, from the server's record of hearing, the seats a joined agent hears now: a parked seat is heard by
    nobody until it resumes. It also owns why a heard seat is not heard: the state its hop's end left, which `busy`
    clears at the service's Retry-After, and the state its hearers' accounts imply."""

    def __init__(self, places: Places, hearing: Hearing, deadlines: Deadlines) -> None:
        self._places = places
        self._hearing = hearing
        self._deadlines = deadlines
        self._transitions: FeatureTransitions
        self._states: dict[PeerId, _SeatState] = {}
        deadlines.register(DeadlineKind.HEARING_BUSY, self._busy_wait_over)

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    def shows_marks_in(self, room_id: str) -> bool:
        """Whether the room can show marks at all: the call lets agents hear and an agent has joined it."""
        return bool(self._places.joined_in(room_id)) and self._hearing.enabled

    def tell(self, view: RoomView, transition: Transition, recipients: Sequence[PeerId]) -> None:
        """Send the recipients the room's heard seats, each with the agents that hear it in the order they joined and
        why it is not heard, if it is not. Nothing is sent while the room cannot show marks."""
        # The view of a room that has ended has no id: nothing is sent.
        room_id = view.room_id
        if room_id is None or not self.shows_marks_in(room_id):
            return
        agents = self._places.joined_in(room_id)
        seats = []
        for seat in view.members:
            hearers = self._hearing.hearers(room_id, seat)
            heard_by = [agent for agent in agents if agent.person in hearers]
            if heard_by and not view.is_parked(seat):
                seats.append(HeardSeat(seat, [agent.agent_id for agent in heard_by], self._not_hearing(seat, heard_by)))
        send_in_room(view, transition, recipients, HeardSeatsFrame(seats), NEWEST_SNAPSHOT)

    def _not_hearing(self, seat: PeerId, heard_by: Sequence[DialedAgent]) -> HearingFailure | None:
        # The agent layer exchanges hearing tokens only for agents with an account of their own, so no hop of this seat
        # is served.
        if all(agent.account is None for agent in heard_by):
            return HearingFailure.NO_ACCESS
        state = self._states.get(seat)
        return None if state is None else state.failure

    def seat_changed(self, view: RoomView) -> None:
        """Tell every seat of the room its marks again after a seat's park or resume."""
        if view.room_id is not None:
            self._tell_room_in_own_turn(view.room_id)

    def hop_failed(self, handle: HearingHandle, failure: HopFailure) -> None:
        """The seat's hop ended not heard: record why and tell every seat. A hop that is no longer the seat's current
        one changes nothing. A `busy` end clears itself after the service's wait; any other state cancels a wait."""
        if not self._hearing.is_current(handle):
            return
        if isinstance(failure, ServiceBusy):
            self._deadlines.set(DeadlineKind.HEARING_BUSY, handle.seat, failure.retry_after_seconds)
            state = HearingFailure.BUSY
        else:
            self._deadlines.cancel(DeadlineKind.HEARING_BUSY, handle.seat)
            state = failure
        self._states[handle.seat] = _SeatState(handle.room_id, state)
        self._tell_room_in_own_turn(handle.room_id)

    def hop_opened(self, handle: HearingHandle) -> None:
        """The seat's hop passed HopIn's token check and went to the service: the seat is no longer unheard for what
        an earlier hop left."""
        if self._states.pop(handle.seat, None) is not None:
            self._deadlines.cancel(DeadlineKind.HEARING_BUSY, handle.seat)
            self._tell_room_in_own_turn(handle.room_id)

    def forget_unheard(self, room_id: str) -> None:
        """Drop the state of each seat of the room that no joined agent hears, with its wait, so a later hearer does not
        meet it. It tells nothing: the caller's own telling carries the seats."""
        unheard = [
            seat
            for seat, state in self._states.items()
            if state.room_id == room_id and not self._hearing.hearers(room_id, seat)
        ]
        for seat in unheard:
            del self._states[seat]
            self._deadlines.cancel(DeadlineKind.HEARING_BUSY, seat)

    def _busy_wait_over(self, seat: str) -> Awaitable[None]:
        # The state goes before anything can run, so no cancel of the wait races the clearing.
        state = self._states.pop(PeerId(seat), None)
        if state is not None:
            self._tell_room_in_own_turn(state.room_id)
        return asyncio.sleep(0)

    def _tell_room_in_own_turn(self, room_id: str) -> None:
        """Tell every seat of the room its marks in a turn of its own: the room's marks are read when that turn runs,
        once the change has been made."""
        if self.shows_marks_in(room_id):
            self._transitions.in_own_turn(self._tell_room(room_id), _log_telling_failed)

    async def _tell_room(self, room_id: str) -> None:
        await self._transitions.apply(room_id, lambda view, transition: self.tell(view, transition, view.members))
