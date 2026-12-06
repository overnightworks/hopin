"""Which ear marks show on each seat of a room, told to every seat."""

from typing import TYPE_CHECKING

import structlog

from hopin.participation.frames import HeardSeat, HeardSeatsFrame
from hopin.participation.telling import send_in_room
from hopin.participation.vocabulary import ParticipationSignal
from hopin.signaling.replay import Supersedes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from hopin.participation.hearing import Hearing
    from hopin.participation.places import Places
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import FeatureTransitions, RoomView, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

NEWEST_SNAPSHOT = Supersedes(frozenset({ParticipationSignal.HEARD_SEATS}))


def _log_telling_failed(error: BaseException) -> None:
    """A telling of the room's ear marks that failed, by the error's type alone."""
    logger.error("ear_marks.failed", error_type=type(error).__name__)


class EarMarks:
    """Decides, from the server's record of hearing, the seats a joined agent hears now: a parked seat is heard by
    nobody until it resumes."""

    def __init__(self, places: Places, hearing: Hearing) -> None:
        self._places = places
        self._hearing = hearing

    def shows_marks_in(self, room_id: str) -> bool:
        """Whether the room can show marks at all: the call lets agents hear and an agent has joined it."""
        return bool(self._places.joined_in(room_id)) and self._hearing.enabled

    def tell(self, view: RoomView, transition: Transition, recipients: Sequence[PeerId]) -> None:
        """Send the recipients the room's heard seats, each with the agents that hear it in the order they joined.
        Nothing is sent while the room cannot show marks."""
        # The view of a room that has ended has no id: nothing is sent.
        room_id = view.room_id
        if room_id is None or not self.shows_marks_in(room_id):
            return
        agents = self._places.joined_in(room_id)
        seats = []
        for seat in view.members:
            hearers = self._hearing.hearers(room_id, seat)
            heard_by = [agent.agent_id for agent in agents if agent.person in hearers]
            if heard_by and not view.is_parked(seat):
                seats.append(HeardSeat(seat, heard_by))
        send_in_room(view, transition, recipients, HeardSeatsFrame(seats), NEWEST_SNAPSHOT)

    def seat_changed(self, view: RoomView, transitions: FeatureTransitions) -> None:
        """Tell every seat of the room its marks again after a seat's park or resume, in a turn of its own: the
        room's marks are read when that turn runs, once the change has been made."""
        room_id = view.room_id
        if room_id is not None and self.shows_marks_in(room_id):
            transitions.in_own_turn(self._tell_room(room_id, transitions), _log_telling_failed)

    async def _tell_room(self, room_id: str, transitions: FeatureTransitions) -> None:
        await transitions.apply(room_id, lambda view, transition: self.tell(view, transition, view.members))
