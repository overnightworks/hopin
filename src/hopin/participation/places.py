"""The places agents hold in calls: an open invitation or a joined tile, one per agent and room.

A joined agent's place holds its chat window and the times of its recent lines and looks, which go with the place.
An epoch outlives its place until the room ends or an erasure of the account drops it.

The table is pure state with no clock and no I/O; the calling standard (`agents.calling`) decides when an invitation
ends and a send-away and the table writes the row it returns. A send-away writes the row `after_send_away` returns,
which has raised the epoch of its (agent, room), so an invitation made before it is stale. An agent that leaves without
being sent away (its own leave, the end of its lease, its owner's departure) raises the epoch by the app's own rule
(CALLING-13), in `take_out`. An invitation's expiry, decline or an owner's leaving leaves the epoch as it is: a new
invitation is a new id, so dropping an epoch (an erasure of the account does) lets no older accept or decline through:
both compare the invitation's id.
"""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from agents.calling import BookEntry, Ended, EndedCall, OpenInvitation, expired, owner_left

from hopin.config.rate import Rate, admitted
from hopin.participation.chat_window import ChatWindow
from hopin.participation.look_rate import LOOK_RATE
from hopin.participation.person import Person

if TYPE_CHECKING:
    from datetime import datetime

    from hopin.participation.participants import DialedAgent
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import NoRoom, RoomView

type PlaceKey = tuple[Person, str]


@dataclass(frozen=True)
class JoinedPlace:
    """A joined agent with the chat window that goes with its place."""

    agent: DialedAgent
    window: ChatWindow


def invitation_key(person: Person, room_id: str) -> str:
    """The (agent, room) of an invitation as its deadline's key."""
    return json.dumps((person.key, room_id))


def invitation_of(key: str) -> PlaceKey:
    person_key, room_id = json.loads(key)
    return Person.from_key(person_key), room_id


type Place = OpenInvitation | DialedAgent


class PlaceState(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    PAUSED = "paused"


def state_of(place: Place, view: RoomView | NoRoom) -> PlaceState:
    """The state of a place in the room the view shows: an invitation is invited, a joined agent is paused while its
    sponsor's seat is parked, else active."""
    if isinstance(place, OpenInvitation):
        return PlaceState.INVITED
    return PlaceState.PAUSED if view.is_parked(place.sponsor) else PlaceState.ACTIVE


@dataclass(frozen=True)
class HeldRow:
    """One agent's row in a room: its place, if it has one, and its removal epoch."""

    place: Place | None
    epoch: int


@dataclass(frozen=True)
class InvitationStanding:
    """What the agent reads of its open invitation: `expires_at` is the wall-clock time the invitation ends."""

    invitation_id: str
    epoch: int
    expires_at: datetime


@dataclass(frozen=True)
class PlaceStanding:
    """An agent's standing in one room as participation reads it: its state and, exactly when invited, the open
    invitation."""

    room_id: str
    state: PlaceState
    invitation: InvitationStanding | None = None


def _is_under(key: PlaceKey, account: str, room_id: str | None) -> bool:
    """Whether the (agent, room) is held under the account: its subject, and in the room when one is named."""
    person, held_room = key
    return person.is_held_under(account) and room_id in (None, held_room)


class Places:
    """One place per (agent, room), and an epoch per (agent, room) that only rises while the room lives, until an
    erasure of the account drops it."""

    def __init__(self) -> None:
        self._places: dict[PlaceKey, Place] = {}
        self._epochs: dict[PlaceKey, int] = {}
        self._ended_calls: dict[PlaceKey, EndedCall] = {}
        self._calling_seats: dict[PlaceKey, PeerId] = {}
        self._joined: dict[PlaceKey, JoinedPlace] = {}
        self._look_times: dict[PlaceKey, tuple[float, ...]] = {}

    def get(self, person: Person, room_id: str) -> Place | None:
        return self._places.get((person, room_id))

    def epoch_of(self, person: Person, room_id: str) -> int:
        return self._epochs.get((person, room_id), 0)

    def entry(self, person: Person, room_id: str) -> BookEntry:
        """The agent's row at the room as the calling standard reads it: the epoch, and the open invitation or the call
        that ended without a seat, if any."""
        place = self.get(person, room_id)
        return BookEntry(
            epoch=self.epoch_of(person, room_id),
            invitation=place if isinstance(place, OpenInvitation) else None,
            ended_call=self._ended_calls.get((person, room_id)),
        )

    def open(self, person: Person, room_id: str, entry: BookEntry, calling_seat: PeerId) -> None:
        """Hold the row of an invitation the calling standard opened, with the seat that made the call: the row names
        the person who called, who may hold several seats."""
        self.write(person, room_id, entry)
        self._calling_seats[(person, room_id)] = calling_seat

    def calling_seat(self, person: Person, room_id: str) -> PeerId:
        """The seat that made the agent's open invitation at the room, which is held; it may have left since."""
        return self._calling_seats[(person, room_id)]

    def write(self, person: Person, room_id: str, entry: BookEntry) -> None:
        """Hold the row the calling standard returned: its epoch, its invitation as the place, or no place when the
        invitation ended, and its ended call, if any."""
        key = (person, room_id)
        self._epochs[key] = entry.epoch
        if entry.invitation is not None:
            self._places[key] = entry.invitation
        else:
            self._places.pop(key, None)
            self._calling_seats.pop(key, None)
        if entry.ended_call is not None:
            self._ended_calls[key] = entry.ended_call
        else:
            self._ended_calls.pop(key, None)

    def ended_by_departed_owner(self, person: Person, room_id: str, now: datetime) -> Ended:
        """How the agent's invitation at the room, which is held, ends because its owner's seat left: owner away when
        it is open, no answer when the wall clock lapsed it before its timer ran. The epoch stays; the caller writes
        the row."""
        entry = self.entry(person, room_id)
        return cast("Ended", owner_left(entry, now=now) or expired(entry, now=now))

    def bound_to(self, seat: PeerId) -> list[tuple[Person, str, Place]]:
        """The places bound to the seat: an invitation to the owner's seat it names, an agent to its sponsor."""
        return [
            (person, room_id, place)
            for (person, room_id), place in self._places.items()
            if (place.bound_to if isinstance(place, OpenInvitation) else place.sponsor) == seat
        ]

    def put(self, person: Person, room_id: str, agent: DialedAgent) -> None:
        """Hold the joined agent's place, which starts an empty window named by the agent's id."""
        self._places[(person, room_id)] = agent
        self._ended_calls.pop((person, room_id), None)
        self._joined[(person, room_id)] = JoinedPlace(agent, ChatWindow(agent.agent_id))
        self._look_times[(person, room_id)] = ()

    def remove(self, person: Person, room_id: str, row: BookEntry) -> None:
        """Take the place, which must exist, away as a send-away: hold the row the calling standard's `after_send_away`
        returned, which carries the raised epoch and no invitation."""
        self.write(person, room_id, row)
        self._joined.pop((person, room_id), None)
        self._look_times.pop((person, room_id), None)

    def take_out(self, person: Person, room_id: str) -> None:
        """Take the place, which must exist, away for an agent that leaves without being sent away, and raise its epoch
        by the app's own rule (CALLING-13), as a send-away does."""
        self.remove(person, room_id, BookEntry(epoch=self.epoch_of(person, room_id) + 1))

    def drop_room(self, room_id: str) -> None:
        for key in [key for key in {*self._places, *self._epochs} if key[1] == room_id]:
            self._places.pop(key, None)
            self._epochs.pop(key, None)
            self._ended_calls.pop(key, None)
            self._calling_seats.pop(key, None)
            self._joined.pop(key, None)
            self._look_times.pop(key, None)

    def clear(self) -> None:
        self._places.clear()
        self._epochs.clear()
        self._ended_calls.clear()
        self._calling_seats.clear()
        self._joined.clear()
        self._look_times.clear()

    def take_look(self, person: Person, room_id: str, now: float) -> bool:
        """Count a look of the person's joined agent at `now` among its recent ones; false, and none counted, when it
        has taken the most looks a window allows."""
        return self._take(self._look_times, (person, room_id), now, LOOK_RATE)

    @staticmethod
    def _take(times_of: dict[PlaceKey, tuple[float, ...]], key: PlaceKey, now: float, rate: Rate) -> bool:
        times = admitted(times_of[key], now, rate)
        if times is None:
            return False
        times_of[key] = times
        return True

    def window_of(self, person: Person, room_id: str) -> ChatWindow | None:
        return None if (joined := self._joined.get((person, room_id))) is None else joined.window

    def joined_at(self, person: Person, room_id: str) -> JoinedPlace:
        """The joined agent of the person at the room with its window, which it holds: only a joined agent has a window
        and is heard or held."""
        return self._joined[person, room_id]

    def joined_places_in(self, room_id: str | None) -> dict[Person, JoinedPlace]:
        """Every agent joined in the room with its window, by the person whose agent it is; none for no room."""
        return {person: joined for (person, held_room), joined in self._joined.items() if held_room == room_id}

    def window_rooms_of(self, person: Person) -> tuple[str, ...]:
        """The rooms where the person holds a window."""
        return tuple(room_id for (holder, room_id) in self._joined if holder == person)

    def windows_in(self, room_id: str | None) -> dict[Person, ChatWindow]:
        """The window of every agent joined in the room, by the person whose agent it is; none for no room."""
        return {person: joined.window for person, joined in self.joined_places_in(room_id).items()}

    def rooms_held(self) -> tuple[str, ...]:
        """The rooms where an agent holds a place, an epoch or a window, each once, places first."""
        return tuple(dict.fromkeys(room_id for _, room_id in (*self._places, *self._epochs, *self._joined)))

    def places_under(self, account: str, room_id: str | None = None) -> list[PlaceKey]:
        """The places held under the account, in the room when one is named."""
        return [key for key in self._places if _is_under(key, account, room_id)]

    def rows_under(self, account: str, room_id: str) -> tuple[HeldRow, ...]:
        """The rows of the agents held under the account that have a place or an epoch in the room."""
        keys = {key for key in (*self._places, *self._epochs) if _is_under(key, account, room_id)}
        return tuple(HeldRow(self.get(person, room_id), self.epoch_of(person, room_id)) for person, _ in keys)

    def drop_epochs_of(self, account: str, room_id: str | None = None) -> list[PlaceKey]:
        """Drop the epochs of the agents held under the account, in the room when one is named; the keys dropped."""
        dropped = [key for key in self._epochs if _is_under(key, account, room_id)]
        for key in dropped:
            del self._epochs[key]
            self._ended_calls.pop(key, None)
        return dropped

    def entries(self) -> list[tuple[Person, str, Place]]:
        return [(person, room_id, place) for (person, room_id), place in self._places.items()]

    def of_person(self, person: Person) -> list[tuple[str, Place]]:
        return [(room_id, place) for (holder, room_id), place in self._places.items() if holder == person]

    def joined(self) -> list[DialedAgent]:
        return [place for place in self._places.values() if not isinstance(place, OpenInvitation)]

    def joined_in(self, room_id: str | None) -> list[DialedAgent]:
        return [agent for agent in self.joined() if agent.room_id == room_id]

    def joined_agent(self, room_id: str | None, agent_id: str) -> DialedAgent | None:
        """The agent of that id joined in the room, or none."""
        return next((agent for agent in self.joined_in(room_id) if agent.agent_id == agent_id), None)
