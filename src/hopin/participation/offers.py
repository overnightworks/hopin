"""What each seat of a call may add and send away: the agents it is offered, whether its control shows, the joined
agents it may send away, and the facts the calling standard decides an add and a send-away on, as the seats' membership
in the realm group of agent adders a read of their groups found it and the call's seats give them."""

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from agents.calling import (
    AcceptFacts,
    CallFacts,
    ControlOutcome,
    ControlRowState,
    Invited,
    InviteRefusal,
    OfferState,
    OpenInvitation,
    OwnerAt,
    SeatedFacts,
    control_row,
    control_view,
    invite,
    offer,
    told_outcome,
)

from hopin.errors import InvalidMessageError
from hopin.participation.frames import AgentOffersFrame, AgentRefusedFrame, HereRow, Offer
from hopin.participation.group_reads import GroupReads
from hopin.participation.invitations import TOLD_FOR
from hopin.participation.memberships import AGENT_ADDERS_GROUP, Membership, membership_in
from hopin.participation.participants import DialedAgent
from hopin.participation.vocabulary import AgentRefusal, control_refusal_of

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from agents.calling import BookEntry
    from agents.calling import Offer as CallingOffer

    from hopin.participation.group_reads import GroupsRead
    from hopin.participation.live_agents import LiveAgent, LiveAgents
    from hopin.participation.memberships import SeatViews
    from hopin.participation.participants import Person
    from hopin.participation.places import Places
    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.transition import RoomView, Transition


@dataclass(frozen=True)
class AddAsked:
    """A seat's add of the agent that holds this key."""

    agent_key: str


def add_in(frame: ForeignFrame) -> AddAsked:
    """The add the frame asks for."""
    agent_key = frame.data.get("agent_key")
    if not isinstance(agent_key, str):
        raise InvalidMessageError("An add needs the agent's key")
    return AddAsked(agent_key)


@dataclass(frozen=True)
class SendAwayAsked:
    """A seat's send-away of the joined agent of this id."""

    agent_id: str


def send_away_in(frame: ForeignFrame) -> SendAwayAsked:
    """The send-away the frame asks for."""
    agent_id = frame.data.get("agent_id")
    if not isinstance(agent_id, str):
        raise InvalidMessageError("A removal needs the agent's id")
    return SendAwayAsked(agent_id)


type _Told = tuple[tuple[Offer, ...], bool, bool, tuple[HereRow, ...]]
"""The offers, whether the control shows, whether no place is free and the here rows a seat was sent."""


class Offers:
    """The seats' membership in the agent adders group and the offers each seat was last sent, kept in their seat
    views."""

    def __init__(
        self,
        places: Places,
        listens_to_standing: Callable[[Person], bool],
        is_working: Callable[[str], bool],
        seat_views: SeatViews,
        row_key: Callable[[Person], str],
    ) -> None:
        self._places = places
        self._listens_to_standing = listens_to_standing
        self._is_working = is_working
        self._seat_views = seat_views
        self._row_key = row_key
        self.group_reads = GroupReads()

    def keep(self, read: GroupsRead, groups: frozenset[str] | None, room_id: str, transition: Transition) -> Membership:
        """Keep the membership a read found once the transition has committed; the read's act decides on it."""
        membership = membership_in(groups, AGENT_ADDERS_GROUP)
        transition.after_commit(partial(self._keep_membership, read.seat, room_id, membership))
        return membership

    def _keep_membership(self, peer_id: PeerId, room_id: str, membership: Membership) -> None:
        self._seat_views.of(peer_id, room_id).memberships[AGENT_ADDERS_GROUP] = membership

    def send(
        self, view: RoomView, transition: Transition, agents: LiveAgents, *, now: datetime, read: bool = True
    ) -> None:
        """Send each seat the agents it may add, whether its control shows, whether no place is free for an agent and
        the joined agents it may send away, when they differ from what it was last sent; what it sent is kept once the
        transition has committed. `read` starts the reads of memberships still unknown or failed; the read that just
        ended asks for none, so a failure retries at the next trigger."""
        if read:
            self._read_groups(view, transition)
        for peer_id in view.members:
            seat = self._seat_views.read(peer_id, view.room_id)
            membership = seat.memberships.get(AGENT_ADDERS_GROUP)
            called = [self._row_of_call(view, peer_id, live, membership, now) for live in agents.by_person.values()]
            seated = [
                (agent, self._offer_of_seated(view, peer_id, agent, membership, now))
                for agent in self._places.joined_in(view.room_id)
            ]
            control = control_view(
                [decided for decided, _ in called] + [decided for _, decided in seated],
                viewer_present=view.room_of(peer_id) is not None,
                viewer_is_member=membership is Membership.MEMBER,
                place_right=view.is_host(peer_id),
                seat_free=view.has_free_place,
            )
            offers = tuple(row for _, row in called if row is not None)
            here = tuple(
                sorted(
                    (
                        HereRow(self._row_key(agent.person), agent.agent_id)
                        for agent, decided in seated
                        if decided.answer is OfferState.HERE
                    ),
                    key=lambda row: row.agent_id,
                )
            )
            told = (offers, control.shown, control.full, here)
            if told != (seat.offered, seat.shown, seat.full, seat.here):
                transition.after_commit(partial(self._sent, peer_id, view.room_id, told))
                transition.send(
                    peer_id,
                    AgentOffersFrame(
                        shown=control.shown, full=control.full, offers=list(offers), here=list(here)
                    ).to_json(),
                )

    def _sent(self, peer_id: PeerId, room_id: str, told: _Told) -> None:
        """Keep what the seat was last sent."""
        seat = self._seat_views.of(peer_id, room_id)
        seat.offered, seat.shown, seat.full, seat.here = told

    def on_add(self, agents: LiveAgents, peer_id: PeerId, asked: AddAsked, transition: Transition) -> None:
        """Refuse an add of an agent no registration holds, or read the adder's groups afresh, which then decides it."""
        live = agents.by_key(asked.agent_key)
        if live is None:
            transition.send(peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.GONE)).to_json())
            return
        transition.dispatch(self.group_reads.for_add(peer_id, live))

    def on_send_away(
        self, peer_id: PeerId, asked: SendAwayAsked, view: RoomView, transition: Transition, *, now: datetime
    ) -> DialedAgent | None:
        """The joined agent the frame names when the sender may send it away on the facts of the call now; else read
        the sender's groups afresh, which then decides it, for an agent with an account of its own, or refuse a person's
        own agent's send-away. An agent that is not in the sender's room is not sent away."""
        agent = next(
            (agent for agent in self._places.joined_in(view.room_id) if agent.agent_id == asked.agent_id), None
        )
        if agent is None:
            return None
        if self._offer_of_seated(view, peer_id, agent, None, now).answer is OfferState.HERE:
            return agent
        if agent.owner is None:
            transition.send(
                peer_id, AgentRefusedFrame(control_refusal_of(AgentRefusal.NOT_ALLOWED_TO_SEND_AWAY)).to_json()
            )
        else:
            transition.dispatch(self.group_reads.for_send_away(peer_id, agent))
        return None

    def after_send_away_read(
        self, view: RoomView, peer_id: PeerId, agent: DialedAgent, membership: Membership, *, now: datetime
    ) -> DialedAgent | AgentRefusal | None:
        """The send-away as it stands after the fresh read: the agent when it is to go, nothing when it is gone, or was
        replaced by a new join, since the press, else why the sender is refused. A failed read decides with no
        membership and refuses as unavailable only when that refuses."""
        if self._places.get(agent.person, agent.room_id) != agent:
            return None
        if self._offer_of_seated(view, peer_id, agent, membership, now).answer is OfferState.HERE:
            return agent
        return (
            AgentRefusal.SEND_AWAY_UNAVAILABLE
            if membership is Membership.FAILED
            else AgentRefusal.NOT_ALLOWED_TO_SEND_AWAY
        )

    def call(
        self,
        view: RoomView,
        inviter: PeerId,
        live: LiveAgent,
        agents: LiveAgents,
        *,
        entry: BookEntry,
        inviter_is_member: bool,
        invitation_id: str,
        now: datetime,
    ) -> Invited | InviteRefusal | AgentRefusal:
        """The call as it stands after the fresh read: gone when the registration it was read for was replaced
        meanwhile, else what the calling standard decides on the facts of the call now and the agent's row `entry`."""
        current = agents.by_person.get(live.person)
        if current is None or current.generation != live.generation:
            return AgentRefusal.GONE
        facts = self._call_facts(view, inviter, live, inviter_is_member=inviter_is_member)
        return invite(entry, facts, invitation_id=invitation_id, now=now)

    def accept_facts(self, view: RoomView, live: LiveAgent, invitation: OpenInvitation) -> AcceptFacts:
        """What an accept of the invitation reads of the call now: the owner's presence is judged against the seat the
        invitation is bound to."""
        return AcceptFacts(
            lease_owner=live.owner_subject,  # the agent's registration is its lease
            owner_at=_owner_at(view, live.owner_subject, invitation.bound_to),
            agent_seated=self._agent_seated(live, view.room_id),
            seat_free=view.has_free_place,
        )

    def _agent_seated(self, live: LiveAgent, room_id: str) -> bool:
        return isinstance(self._places.get(live.person, room_id), DialedAgent)

    def _read_groups(self, view: RoomView, transition: Transition) -> None:
        """Read the groups of each seat whose membership in the agent adders group is unknown or failed to read, unless
        a read of them runs."""
        for peer_id in view.members:
            memberships = self._seat_views.read(peer_id, view.room_id).memberships
            read = self.group_reads.for_offers(peer_id)
            if (
                memberships.get(AGENT_ADDERS_GROUP, Membership.FAILED) is Membership.FAILED
                and not self._is_working(read.key)
                and read not in transition.dispatched
            ):
                transition.dispatch(read)

    def _call_facts(self, view: RoomView, inviter: PeerId, live: LiveAgent, *, inviter_is_member: bool) -> CallFacts:
        """The facts of a seat's call of the agent now, which the calling standard decides an add and the display's
        offer on."""
        owner_seat = _owner_seat(view, live.owner_subject)
        # An owner with no seat, or two, has no seat to bind to; the standard then refuses on where the owner is.
        bound_to = live.owner_subject if owner_seat is None else owner_seat
        return CallFacts(
            inviter=inviter,
            inviter_present=view.room_of(inviter) is not None,
            inviter_is_member=inviter_is_member,
            agent_listens=self._listens_to_standing(live.person),
            agent_seated=self._agent_seated(live, view.room_id),
            owner=live.owner_subject,
            owner_at=_owner_at(view, live.owner_subject, bound_to),
            bound_to=bound_to,
            seat_free=view.has_free_place,
        )

    def _row_of_call(
        self, view: RoomView, peer_id: PeerId, live: LiveAgent, membership: Membership | None, now: datetime
    ) -> tuple[CallingOffer, Offer | None]:
        """What the seat's call of the agent comes to now, on what the seat's last read found, which the display never
        waits to refresh, and the row the calling standard draws for it with the outcome the seat is told, or none."""
        entry = self._places.entry(live.person, view.room_id)
        facts = self._call_facts(view, peer_id, live, inviter_is_member=membership is Membership.MEMBER)
        decided = offer(entry, facts, now=now)
        told = told_outcome(entry, peer_id, now=now, told_for=TOLD_FOR)
        return decided, _control_row(live, decided, told)

    def _offer_of_seated(
        self, view: RoomView, peer_id: PeerId, agent: DialedAgent, membership: Membership | None, now: datetime
    ) -> CallingOffer:
        """Whether the seat may send the joined agent away, as the calling standard decides on the facts of the call: a
        membership counts for an agent with an account of its own only; the owner is any seat of its account, and the
        host's right, or for a person's own agent its sponsor's, is the place's own."""
        facts = SeatedFacts(
            viewer_present=view.room_of(peer_id) is not None,
            viewer_is_member=agent.owner is not None and membership is Membership.MEMBER,
            viewer_is_owner=agent.owner is not None and peer_id in view.seats_in(agent.owner),
            place_right=view.is_host(peer_id) or (agent.owner is None and peer_id == agent.sponsor),
        )
        return offer(None, facts, now=now)


def _control_row(live: LiveAgent, decided: CallingOffer, told: ControlOutcome | None) -> Offer | None:
    """The agent's row in the seat's control, with the outcome only on an ended row and whether the agent is called
    again once the outcome has run out; none when the calling standard lists no row."""
    state = control_row(decided, told)
    if state is None:
        return None
    return Offer(
        live.key,
        live.name,
        state,
        told if state is ControlRowState.ENDED else None,
        calls_again=control_row(decided, None) is ControlRowState.AVAILABLE,
    )


def _owner_at(view: RoomView, owner_subject: str, bound_to: str) -> OwnerAt:
    """Where the owner is by the call's presence rule: at the one seat the invitation is or will be bound to, away when
    that seat waits to resume, elsewhere on any other seats, and absent on none."""
    if not view.seats_in(owner_subject):
        return OwnerAt.ABSENT
    seat = _owner_seat(view, owner_subject)
    if seat is None or seat != bound_to:
        return OwnerAt.ELSEWHERE
    return OwnerAt.AWAY if view.is_parked(seat) else OwnerAt.AT_BINDING


def _owner_seat(view: RoomView, owner_subject: str) -> PeerId | None:
    """The one seat the owner holds in the call, or none when it holds no seat or two."""
    seats = view.seats_in(owner_subject)
    return seats[0] if len(seats) == 1 else None
