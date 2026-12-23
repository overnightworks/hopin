"""Whom a joined agent may hear and see: HopIn's rule, and the record it is told to.

Every seat of a call has its own hearing switch for each joined agent, which starts on for the seat that brought the
agent and off for every other seat; only the sponsor of a joined agent has its seeing switch, which starts off. The
record behind the port is the one truth of who senses whom; this module tells it every decision and every end, reaches
it only on the event loop, and keeps the sound sessions (handles) that end with it.
"""

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from agents.member import Sense

from hopin.participation.vocabulary import HearingRefusal

if TYPE_CHECKING:
    from collections.abc import Callable

    from hopin.participation.chat_window import LineKind
    from hopin.participation.participants import DialedAgent
    from hopin.participation.person import Person
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import RoomView


@dataclass(frozen=True)
class HeardLine:
    """A finished sentence and the agents that hear it, with the line each of their windows takes."""

    hearers: frozenset[Person]
    kind: LineKind
    name: str
    text: str


class HearingRecord(Protocol):
    """The record of who may hear whom, in participation's terms: a seat is the speaker and a joined agent's person
    the member, in the call of a room."""

    def allow(self, room_id: str, seat: PeerId, agent: Person, sense: Sense, *, allowed: bool) -> None:
        """Record the decision that the agent senses the seat with the sense, or no longer does."""

    def sensing(self, room_id: str, seat: PeerId, sense: Sense) -> frozenset[Person]:
        """The agents whose switch of the sense for the seat is on."""

    def heard(self, room_id: str, seat: PeerId, name: str, text: str, began_at: float) -> HeardLine | None:
        """The agents that hear a finished sentence the seat said under the name, which began at `began_at`, with its
        line; nothing when the record refuses the sentence as no text that may be heard."""

    def member_ended(self, room_id: str, agent: Person) -> None:
        """The agent left the call or was removed from it; it senses nothing more."""

    def speaker_ended(self, room_id: str, seat: PeerId) -> None:
        """The seat left the call for good; nobody senses it any more."""

    def place_ended(self, room_id: str) -> None:
        """The call ended."""


@dataclass(frozen=True, eq=False)
class HearingHandle:
    """The sound session of one seat: the account that holds it, the joined agent that serves it, the number the seat's
    page gave the capture that opened it, none from a page that numbers none, and an event set when the session ends. Of
    the agents that hear the seat when it opens, the one that serves it holds a token, which the speech service takes;
    the session ends with that agent's hearing."""

    account: Person
    agent: Person
    seat: PeerId
    room_id: str
    capture: int | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)


class Hearing:
    """The rule over the record. With `enabled` false no hearing switch is ever turned on, so nothing is heard; the
    seeing switch needs no service and works whatever `enabled` says."""

    def __init__(self, record: HearingRecord, *, enabled: bool) -> None:
        self._record = record
        self.enabled = enabled
        self._handles: dict[PeerId, HearingHandle] = {}

    def joined(self, agent: DialedAgent, bringer: PeerId | None) -> None:
        """Record the default of the switches: on for the seat that brought the agent, which no seat that left before
        the join is; the record holds nothing for any other seat, which is off."""
        if self.enabled and bringer is not None:
            self._record.allow(agent.room_id, bringer, agent.person, Sense.HEARING, allowed=True)

    def switch_of(self, agent: DialedAgent, seat: PeerId) -> bool | None:
        """The seat's switch for the agent as the record holds it; none while the setting is off, when no seat has
        one."""
        if not self.enabled:
            return None
        return agent.person in self._record.sensing(agent.room_id, seat, Sense.HEARING)

    def switch(self, agent: DialedAgent, seat: PeerId, *, on: bool) -> None:
        """Set the seat's switch for the agent, which must be joined; nothing while the setting is off."""
        if not self.enabled:
            return
        self._record.allow(agent.room_id, seat, agent.person, Sense.HEARING, allowed=on)
        self._end_sound_unless_served(seat)

    def sees(self, agent: DialedAgent) -> bool:
        """Whether the sponsor's seeing switch for the agent is on, which no join turns on."""
        return agent.person in self._record.sensing(agent.room_id, agent.sponsor, Sense.SEEING)

    def switch_seeing(self, agent: DialedAgent, *, on: bool) -> None:
        """Set the sponsor's seeing switch for the agent, which must be joined."""
        self._record.allow(agent.room_id, agent.sponsor, agent.person, Sense.SEEING, allowed=on)

    def refusal_to_hear(self, view: RoomView, room_id: str, seat: PeerId) -> HearingRefusal | None:
        """Why the seat is not heard now: it is parked, which nobody hears until it resumes, or no joined agent hears
        it; nothing when it is heard."""
        if view.is_parked(seat):
            return HearingRefusal.SEAT_AWAY
        if not self._record.sensing(room_id, seat, Sense.HEARING):
            return HearingRefusal.NOBODY_HEARS
        return None

    def heard_now(self, view: RoomView, room_id: str, seat: PeerId) -> bool:
        """Whether a joined agent hears the seat now."""
        return self.refusal_to_hear(view, room_id, seat) is None

    def open(
        self,
        account: Person,
        view: RoomView,
        room_id: str,
        seat: PeerId,
        holds_token: Callable[[Person], bool],
        capture: int | None,
    ) -> HearingHandle | HearingRefusal:
        """The sound session of the seat, which ends an older one; refused when the seat is not heard now. It is served
        by an agent that holds a token, else by the first of the agents that hear."""
        if (refusal := self.refusal_to_hear(view, room_id, seat)) is not None:
            return refusal
        self.end_sound(seat)
        hearers = self._record.sensing(room_id, seat, Sense.HEARING)
        agent = min(hearers, key=lambda hearer: (not holds_token(hearer), hearer.issuer, hearer.subject))
        handle = HearingHandle(account, agent, seat, room_id, capture)
        self._handles[seat] = handle
        return handle

    def is_current(self, handle: HearingHandle) -> bool:
        """Whether the handle is still the seat's session: no newer one replaced it and it has not ended, as a revoked
        session ends without leaving the table."""
        return self._handles.get(handle.seat) is handle and not handle.ended.is_set()

    def hearers(self, room_id: str, seat: PeerId) -> frozenset[Person]:
        """The agents that hear the seat now."""
        return self._record.sensing(room_id, seat, Sense.HEARING)

    def heard(self, room_id: str, seat: PeerId, name: str, text: str, began_at: float) -> HeardLine | None:
        """The agents that hear the sentence with its line; nothing for a sentence the record refuses."""
        return self._record.heard(room_id, seat, name, text, began_at)

    def agent_ended(self, agent: DialedAgent) -> None:
        """The agent's removal, leave or lease end: it hears nothing more, and the sound session of every seat it
        served ends."""
        self._record.member_ended(agent.room_id, agent.person)
        for seat in self._seats_with_sound_in(agent.room_id):
            self._end_sound_unless_served(seat)

    def seat_ended(self, room_id: str, seat: PeerId) -> None:
        """The seat left the call for good."""
        self._record.speaker_ended(room_id, seat)
        self.end_sound(seat)

    def end_sound(self, seat: PeerId) -> None:
        """End the seat's sound session, which a parked seat does without ending the record."""
        handle = self._handles.pop(seat, None)
        if handle is not None:
            handle.ended.set()

    def room_ended(self, room_id: str) -> None:
        """The call ended or the process shuts down."""
        self._record.place_ended(room_id)
        for seat in self._seats_with_sound_in(room_id):
            self.end_sound(seat)

    def _seats_with_sound_in(self, room_id: str) -> list[PeerId]:
        return [seat for seat, handle in self._handles.items() if handle.room_id == room_id]

    def _end_sound_unless_served(self, seat: PeerId) -> None:
        """End the seat's sound session when the agent that serves it no longer hears the seat."""
        handle = self._handles.get(seat)
        if handle is not None and handle.agent not in self._record.sensing(handle.room_id, seat, Sense.HEARING):
            self.end_sound(seat)
