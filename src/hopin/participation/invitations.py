"""How an invitation of an agent ends: its timer, its close in the room's places and the outcome its inviter is told."""

from functools import partial
from datetime import timedelta
from typing import TYPE_CHECKING, Final

import structlog
from agents.calling import BookEntry, CallOutcome, Ended, control_outcome, expired

from hopin.participation.frames import AgentInvitationEndedFrame
from hopin.participation.places import AbandonedInvitation, invitation_key, invitation_of
from hopin.participation.telling import send_in_room
from hopin.rooms.reference import room_reference
from hopin.signaling.frames import PeerId
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from hopin.participation.leases import Leases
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
    """The ends of the invitations of the agents: each arms a timer, and the wall clock decides whether it ran out."""

    def __init__(
        self,
        deadlines: Deadlines,
        places: Places,
        leases: Leases,
        on_changed: Callable[[Person], None],
        now: Callable[[], datetime],
        offer: Callable[[RoomView, Transition], None],
    ) -> None:
        self._transitions: FeatureTransitions
        self._deadlines = deadlines
        self._places = places
        self._leases = leases
        self._on_changed = on_changed
        self._now = now
        self._offer = offer
        deadlines.register(DeadlineKind.INVITATION, self._timer)

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    def arm(self, person: Person, room_id: str, expires_at: datetime, now: datetime) -> None:
        """Arm the invitation's timer to fire when it expires; the wall clock decides whether it has."""
        self._deadlines.set(
            DeadlineKind.INVITATION, invitation_key(person, room_id), (expires_at - now).total_seconds()
        )

    def close_lapsed(self, view: RoomView, person: Person, now: datetime, transition: Transition) -> Ended | None:
        """End the person's invitation in the room when the wall clock lapsed it, so the call replaces it with a new
        one, once the transition has committed; the end its inviter has yet to hear of, or nothing."""
        room_id = view.room_id
        lapsed = expired(self._places.entry(person, room_id), now=now)
        if lapsed is not None:
            transition.after_commit(
                partial(self._close, person, room_id, lapsed),
                partial(logger.info, INVITATION_CLOSED_EVENT, room_ref=room_reference(room_id), reason="expired"),
            )
        return lapsed

    def end(self, view: RoomView, person: Person, ended: Ended, transition: Transition) -> None:
        """End the person's invitation, which is open in the view's room, once the transition has committed, and tell
        the seats the final offers and then its inviter the outcome."""
        transition.after_commit(partial(self._close, person, view.room_id, ended))
        transition.follow(partial(self._offer_then_tell_outcome, person, ended))

    def _offer_then_tell_outcome(self, person: Person, ended: Ended, view: RoomView, transition: Transition) -> None:
        self._offer(view, transition)
        self.tell_outcome(view, person, ended, transition)

    def tell_outcome(self, view: RoomView, person: Person, ended: Ended, transition: Transition) -> None:
        """Tell the inviter the outcome, unless the agent's registration has ended meanwhile; callers send it after the
        final offers, so no later offers frame clears it."""
        agent = self._leases.agents.by_person.get(person)
        if agent is None:
            return
        self._tell(view, transition, PeerId(ended.inviter), agent.key, agent.name, ended.outcome)

    def abandon(self, person: Person, room_id: str, now: datetime, change: Change) -> AbandonedInvitation | None:
        """End the person's invitation because the owner's seat left, once the change has committed: what its inviter is
        told once the seat's departure is announced, or nothing when the agent's registration has ended meanwhile."""
        ended = self._places.ended_by_departed_owner(person, room_id, now)
        change.after_commit(partial(self.close_with, person, room_id, ended.entry))
        called = self._leases.agents.by_person.get(person)
        if called is None:
            return None
        return AbandonedInvitation(room_id, called.key, called.name, PeerId(ended.inviter), ended.outcome)

    def tell_abandoned(self, view: RoomView, transition: Transition, abandoned: AbandonedInvitation) -> None:
        """Tell the inviter how an invitation ended that the owner's seat abandoned."""
        self._tell(view, transition, abandoned.inviter, abandoned.agent_key, abandoned.name, abandoned.outcome)

    def close_with(self, person: Person, room_id: str, entry: BookEntry) -> None:
        """Close the invitation, ended or accepted: the room keeps `entry` and the timer stops."""
        self._places.write(person, room_id, entry)
        self.drop(person, room_id)

    def drop(self, person: Person, room_id: str) -> None:
        """Stop the timer of the person's invitation in the room, for a place that is gone or goes by other means."""
        self._deadlines.cancel(DeadlineKind.INVITATION, invitation_key(person, room_id))

    @staticmethod
    def _tell(
        view: RoomView, transition: Transition, inviter: PeerId, agent_key: str, name: str, outcome: CallOutcome
    ) -> None:
        send_in_room(view, transition, [inviter], AgentInvitationEndedFrame(agent_key, name, control_outcome(outcome)))

    async def _timer(self, key: str) -> None:
        person, room_id = invitation_of(key)
        if await self._transitions.apply(room_id, partial(self._ran_out, person), gone=False):
            await logger.ainfo(INVITATION_CLOSED_EVENT, room_ref=room_reference(room_id), reason="expired")

    def _ran_out(self, person: Person, view: RoomView, transition: Transition) -> bool:
        """End the person's invitation in the room when it ran out, and say whether one ended; an invitation the wall
        clock still holds open arms the timer for the rest."""
        entry = self._places.entry(person, view.room_id)
        now = self._now()
        ended = expired(entry, now=now)
        if ended is not None:
            self.end(view, person, ended, transition)
            return True
        if entry.invitation is not None:  # an end that took the room first found this timer already started
            transition.after_commit(partial(self.arm, person, view.room_id, entry.invitation.expires_at, now))
        return False

    def _close(self, person: Person, room_id: str, ended: Ended) -> None:
        self.close_with(person, room_id, ended.entry)
        self._on_changed(person)
