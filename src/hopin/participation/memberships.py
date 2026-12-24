from dataclasses import dataclass
from typing import TYPE_CHECKING

from agents.calling import holds_a_callers_group

if TYPE_CHECKING:
    from hopin.participation.frames import HereRow, Offer
    from hopin.participation.line_budget import LineBudget
    from hopin.signaling.frames import PeerId


def callers_groups_in(groups: frozenset[str]) -> frozenset[str]:
    """The groups among these that are some owner's callers group, which the display alone decides on."""
    return frozenset(group for group in groups if holds_a_callers_group(frozenset({group})))


@dataclass(frozen=True)
class CallersGroups:
    """The owners' callers groups the last successful read of a seat found, none before one, and whether the seat is
    due to be read: until a read succeeds, and again after one fails."""

    found: frozenset[str] = frozenset()
    due: bool = True


@dataclass
class SeatView:
    """What participation keeps of a seat in a room: its callers groups, the offers and here rows last sent and, once
    it wrote a line for the agents, the budget of its lines."""

    room_id: str
    line_budget: LineBudget | None = None
    callers_groups: CallersGroups = CallersGroups()
    offered: tuple[Offer, ...] = ()
    shown: bool = False
    full: bool = False
    here: tuple[HereRow, ...] = ()


class SeatViews:
    """Participation's view of each seat it has seen join a room, kept until the seat leaves or its room ends; so it
    names the room a departing seat was last seen in."""

    def __init__(self) -> None:
        self._seats: dict[PeerId, SeatView] = {}

    def joined(self, peer_id: PeerId, room_id: str) -> None:
        self._seats[peer_id] = SeatView(room_id)

    def room_of(self, peer_id: PeerId) -> str | None:
        """The room the seat was last seen in, until its leave."""
        seat = self._seats.get(peer_id)
        return None if seat is None else seat.room_id

    def left(self, peer_id: PeerId) -> None:
        """Forget the seat."""
        del self._seats[peer_id]

    def read(self, peer_id: PeerId, room_id: str) -> SeatView:
        """The seat's view in the room, an empty one that is not kept when it had none, for a read that decides and
        writes nothing."""
        return self._seats.get(peer_id) or SeatView(room_id)

    def of(self, peer_id: PeerId, room_id: str) -> SeatView:
        """The seat's view in the room, kept from now on when it had none, for a write."""
        return self._seats.setdefault(peer_id, SeatView(room_id))

    def room_ended(self, room_id: str) -> list[PeerId]:
        """Forget the room's seats and name them."""
        ended = [peer_id for peer_id, seat in self._seats.items() if seat.room_id == room_id]
        for peer_id in ended:
            del self._seats[peer_id]
        return ended

    def clear(self) -> list[PeerId]:
        """Forget every seat and name them."""
        forgotten = list(self._seats)
        self._seats.clear()
        return forgotten

    def rooms(self) -> list[str]:
        """The rooms with a seat, in a stable order."""
        return sorted({seat.room_id for seat in self._seats.values()})
