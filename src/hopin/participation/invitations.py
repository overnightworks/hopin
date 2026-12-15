"""How an invitation of an agent ends: its timer, its close in the room's places and the deadline that forgets the call
the room kept for its inviter's row."""

from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Final

import structlog
from agents.calling import BookEntry, Ended, expired, forget_told

from hopin.participation.places import invitation_key, invitation_of
from hopin.rooms.reference import room_reference
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from hopin.participation.participants import Person
    from hopin.participation.places import Places
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import Change, FeatureTransitions, RoomView, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

INVITATION_CLOSED_EVENT: Final = "agent_invitation.closed"
"""The log event of an invitation that ends, with the reason it ended."""

TOLD_FOR: Final = timedelta(seconds=60)
"""How long the room keeps the call that ended without a seat for its inviter's row: longer than the 30 seconds a seat
that lost its connection may resume in, and the kit's duration for the outcome."""


class Invitations:
    """The ends of the invitations of the agents: each arms a timer, and the wall clock decides whether it ran out. The
    call that ended without a seat has a deadline of its own, which forgets it once its inviter's row no longer shows
    it."""

    def __init__(
        self,
        deadlines: Deadlines,
        places: Places,
        on_changed: Callable[[Person], None],
        now: Callable[[], datetime],
        offer: Callable[[RoomView, Transition], None],
    ) -> None:
        self._transitions: FeatureTransitions
        self._deadlines = deadlines
        self._places = places
        self._on_changed = on_changed
        self._now = now
        self._offer = offer
        deadlines.register(DeadlineKind.INVITATION, self._timer)

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    def arm(self, person: Person, room_id: str, at: datetime, now: datetime) -> None:
        """Arm the deadline of the person's place in the room to fire at `at`; the wall clock decides whether the
        invitation has expired or the told call is over."""
        self._deadlines.set(DeadlineKind.INVITATION, invitation_key(person, room_id), (at - now).total_seconds())

    def close_lapsed(self, view: RoomView, person: Person, now: datetime, transition: Transition) -> Ended | None:
        """End the person's invitation in the room when the wall clock lapsed it, so the call replaces it with a new
        one, once the transition has committed; the end, or nothing."""
        room_id = view.room_id
        lapsed = expired(self._places.entry(person, room_id), now=now)
        if lapsed is not None:
            transition.after_commit(
                partial(self._close, person, room_id, lapsed),
                partial(logger.info, INVITATION_CLOSED_EVENT, room_ref=room_reference(room_id), reason="expired"),
            )
        return lapsed

    def end(self, view: RoomView, person: Person, ended: Ended, transition: Transition) -> None:
        """End the person's invitation, which is open in the view's room, once the transition has committed, and send
        the seats the final offers, which tell its inviter the outcome."""
        transition.after_commit(partial(self._close, person, view.room_id, ended))
        transition.follow(self._offer)

    def abandon(self, person: Person, room_id: str, now: datetime, change: Change) -> None:
        """End the person's invitation because the owner's seat left, once the change has committed; the offers sent
        once the seat's departure is announced tell its inviter the outcome."""
        ended = self._places.ended_by_departed_owner(person, room_id, now)
        change.after_commit(partial(self.close_with, person, room_id, ended.entry))

    def close_with(self, person: Person, room_id: str, entry: BookEntry) -> None:
        """Close the invitation, ended or accepted: the room keeps `entry`, and the timer gives way to the deadline that
        forgets its ended call, if it has one."""
        self._places.write(person, room_id, entry)
        if entry.ended_call is None:
            self.drop(person, room_id)
        else:
            self.arm(person, room_id, entry.ended_call.at + TOLD_FOR, self._now())

    def drop(self, person: Person, room_id: str) -> None:
        """Stop the deadline of the person's place in the room, for a place that is gone or goes by other means."""
        self._deadlines.cancel(DeadlineKind.INVITATION, invitation_key(person, room_id))

    async def _timer(self, key: str) -> None:
        person, room_id = invitation_of(key)
        if await self._transitions.apply(room_id, partial(self._ran_out, person), gone=False):
            await logger.ainfo(INVITATION_CLOSED_EVENT, room_ref=room_reference(room_id), reason="expired")

    def _ran_out(self, person: Person, view: RoomView, transition: Transition) -> bool:
        """End the person's invitation in the room when it ran out, and say whether one ended; an invitation the wall
        clock still holds open and a call the room still keeps for its inviter arm the deadline for the rest, and one
        whose time is over is forgotten."""
        entry = self._places.entry(person, view.room_id)
        now = self._now()
        ended = expired(entry, now=now)
        if ended is not None:
            self.end(view, person, ended, transition)
            return True
        if entry.invitation is not None:  # an end that took the room first found this timer already started
            transition.after_commit(partial(self.arm, person, view.room_id, entry.invitation.expires_at, now))
            return False
        forgotten = forget_told(entry, now=now, told_for=TOLD_FOR)
        if forgotten != entry:
            transition.after_commit(partial(self._places.write, person, view.room_id, forgotten))
            transition.follow(self._offer)
        elif entry.ended_call is not None:
            transition.after_commit(partial(self.arm, person, view.room_id, entry.ended_call.at + TOLD_FOR, now))
        return False

    def _close(self, person: Person, room_id: str, ended: Ended) -> None:
        self.close_with(person, room_id, ended.entry)
        self._on_changed(person)
