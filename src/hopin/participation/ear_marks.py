"""Which ear marks show on each seat of a room, told to every seat."""

from typing import TYPE_CHECKING, cast

from hopin.participation.frames import HeardSeat, HeardSeatsFrame
from hopin.participation.telling import send_in_room
from hopin.participation.vocabulary import ParticipationSignal
from hopin.signaling.replay import Supersedes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from hopin.participation.hearing import Hearing
    from hopin.participation.places import Places
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import RoomView, Transition

NEWEST_SNAPSHOT = Supersedes(frozenset({ParticipationSignal.HEARD_SEATS}))


class EarMarks:
    """Decides, from the server's record of hearing, the seats a joined agent hears now: a parked seat is heard by
    nobody until it resumes."""

    def __init__(self, places: Places, hearing: Hearing) -> None:
        self._places = places
        self._hearing = hearing

    def tell(self, view: RoomView, transition: Transition, recipients: Sequence[PeerId]) -> None:
        """Send the recipients the room's heard seats, each with the agents that hear it in the order they joined.
        Nothing is sent while the call does not let agents hear or no agent has joined the room."""
        room_id = cast("str", view.room_id)  # every caller holds the view of a room
        agents = self._places.joined_in(room_id)
        if not agents or not self._hearing.enabled:
            return
        seats = []
        for seat in view.members:
            hearers = self._hearing.hearers(room_id, seat)
            heard_by = [agent.agent_id for agent in agents if agent.person in hearers]
            if heard_by and not view.is_parked(seat):
                seats.append(HeardSeat(seat, heard_by))
        send_in_room(view, transition, recipients, HeardSeatsFrame(seats), NEWEST_SNAPSHOT)
