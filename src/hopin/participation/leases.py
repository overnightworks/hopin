"""The leases of the agents with an account of their own: a call of such an agent registers it or renews its lease, a
lease that runs out or a change of owner ends the agent's places in every room, and the rooms are told what the call
may add."""

from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING

from hopin.participation.live_agents import LiveAgents
from hopin.participation.participants import DialedAgent, Person
from hopin.participation.telling import tell_left
from hopin.signaling.scheduler import DeadlineKind

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from hopin.participation.invitations import Invitations
    from hopin.participation.live_agents import LiveAgent
    from hopin.participation.participants import OwnAccount
    from hopin.participation.places import Places
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import Change, FeatureTransitions, RoomView, Transition


class Leases:
    """The registry of the live agents and the timers of their leases."""

    def __init__(
        self,
        deadlines: Deadlines,
        lease_seconds: float,
        places: Places,
        on_changed: Callable[[Person], None],
        agent_ended: Callable[[DialedAgent, Change], None],
        update_every_room_offers: Callable[[], Awaitable[None]],
        row_key: Callable[[Person], str],
    ) -> None:
        self._transitions: FeatureTransitions
        self._invitations: Invitations
        self._deadlines = deadlines
        deadlines.register(DeadlineKind.LEASE, self._timer)
        self._lease_seconds = lease_seconds
        self._places = places
        self._on_changed = on_changed
        self._agent_ended = agent_ended
        self._update_every_room_offers = update_every_room_offers
        self._row_key = row_key
        self.agents = LiveAgents()

    def attach(self, transitions: FeatureTransitions, invitations: Invitations) -> None:
        self._transitions = transitions
        self._invitations = invitations

    def clear(self) -> None:
        self.agents = LiveAgents()

    def lease_ends_at(self, agent: LiveAgent, now: datetime) -> datetime:
        """The wall-clock time the agent's lease runs out, as `now` and the deadlines' clock place it."""
        return now + timedelta(seconds=agent.deadline - self._deadlines.now())

    async def admit(self, person: Person, own_account: OwnAccount) -> None:
        """An admitted call of an agent with an account of its own: renew its lease, or register it. A lease that ran
        out or another owner ends the old registration first."""
        admission = self.agents.admit(
            person,
            own_account.owner_subject,
            own_account.name,
            now=self._deadlines.now(),
            lease_seconds=self._lease_seconds,
            key=self._row_key(person),
        )
        self.agents = admission.agents
        if admission.registered:
            self._arm(person, self._lease_seconds)
        if admission.ended is not None:
            await self._end(admission.ended)
        elif admission.registered:
            await self._update_every_room_offers()

    def _arm(self, person: Person, seconds: float) -> None:
        self._deadlines.set(DeadlineKind.LEASE, person.key, seconds)

    async def _timer(self, key: str) -> None:
        person = Person.from_key(key)
        current = self.agents.by_person.get(person)
        if current is None:
            return
        check = self.agents.checked(person, now=self._deadlines.now())
        self.agents = check.agents
        if check.ended is None:
            self._arm(person, check.rearm_after)
        else:
            await self._end(check.ended)

    async def _end(self, ended: LiveAgent) -> None:
        """End every place of the agent, then tell the rooms what they may add."""
        await self.end_places(ended.person)
        await self._update_every_room_offers()

    async def end_places(self, person: Person) -> None:
        """End every place of the person, committing every room's transition before any seat hears of it; then signal
        the standing."""
        rooms = [room_id for room_id, _ in self._places.of_person(person)]
        await self._transitions.apply_each(rooms, partial(self.end_in, person))
        self._on_changed(person)

    def release(self, account: str) -> tuple[LiveAgent, ...]:
        """Take the account's own registration and every registration that names it as owner out of the registry,
        and their leases with them; the registrations taken. Their places stay for `end_places`."""
        forgotten = self.agents.forgetting(account)
        self.agents = forgotten.agents
        for agent in forgotten.gone:
            self._deadlines.cancel(DeadlineKind.LEASE, agent.person.key)
        return forgotten.gone

    def end_in(self, person: Person, view: RoomView, transition: Transition) -> None:
        """End the person's place in the view's room once the transition has committed, as a lease end does: nothing
        for a room that has ended or a place already gone, the tile's end for a joined agent, the deadline's end for an
        invitation."""
        room_id = view.room_id
        place = None if room_id is None else self._places.get(person, room_id)
        if room_id is None or place is None:
            return
        transition.after_commit(partial(self._places.take_out, person, room_id))
        if isinstance(place, DialedAgent):
            self._agent_ended(place, transition)
            tell_left(place, view.members, transition)
        else:
            transition.after_commit(partial(self._invitations.drop, person, room_id))
