"""What an erasure and an export do with what participation holds of an account: the lines said under it in the joined
agents' chat windows, the places of the agents held under it, and, beside any room, the registrations, leases and
hearing token that name it.

A line is found by the account in its saying, never by the name it shows. A saying that entered several windows counts
and lists once. The windows of the account's own agent, and of every agent bound to one of the account's seats, go with
those seats, so only the windows of other people's agents count as something the others keep (`redact`).

An agent is held under the account when its person's subject is the account: the account's own agent in a call, or the
account itself as an agent with an account of its own. A room's take-out ends each such place as a lease end does and
drops the epochs of those agents there; what is left on the process (a registration, a place that landed after the
room's take-out, an epoch of a room no other hook reaches) goes with `Participation.forget`. A registration that names
the account as owner is something the owned agent keeps, so it counts as `redact`.
"""

from functools import partial
from typing import TYPE_CHECKING, Final, cast

from webauth.ports import KindCount, OthersAction, OthersCount, Withheld, WithheldReason

from hopin.signaling.features import PersonPart

if TYPE_CHECKING:
    from collections.abc import Callable

    from webauth.ports import ExportValue

    from hopin.participation.chat_window import Saying
    from hopin.participation.held_hearing import HeldHearing
    from hopin.participation.leases import Leases
    from hopin.participation.participants import Person
    from hopin.participation.places import Places
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import RoomView, Transition

LINE_KIND: Final = "chat_line"
WINDOW_KIND: Final = "chat_window"
LINES_DATA_KEY: Final = "chat_lines"
PLACE_KIND: Final = "agent_place"
REGISTRATION_KIND: Final = "agent_registration"
HEARING_KIND: Final = "hearing_token"
OWNER_KIND: Final = "agent_owner"


class PersonHoldings:
    """The participation's part of an account's holdings, read and taken out."""

    def __init__(
        self,
        places: Places,
        leases: Leases,
        held_hearing: HeldHearing,
        on_window_changed: Callable[[Person, str], None],
        on_changed: Callable[[Person], None],
    ) -> None:
        self._places = places
        self._leases = leases
        self._held_hearing = held_hearing
        self._on_window_changed = on_window_changed
        self._on_changed = on_changed

    def part(self, view: RoomView, account: str, *, call_ends: bool) -> PersonPart:
        """What participation holds of the account in the room, counted once each: the lines in the room's windows,
        the windows of other people's agents that hold one in a call that goes on as what others keep, the lines
        listed, the lines of other accounts that the windows held under the account hold withheld, and the agents held
        under the account with a place or an epoch there. The view of no room adds what is held beside any room."""
        windows = self._places.windows_in(view.room_id)
        sayings = {saying.number: saying for window in windows.values() for saying in window.sayings_of(account)}
        seats = view.seats_in(account)
        sponsors = {agent.person: agent.sponsor for agent in self._places.joined_in(view.room_id)}
        kept_by_others = 0
        if not call_ends:
            kept_by_others = sum(
                bool(window.sayings_of(account))
                and not person.is_held_under(account)
                and not _leaves_with_seats(sponsors[person], seats)
                for person, window in windows.items()
            )
        withheld = sum(
            window.count_of_others(account) for person, window in windows.items() if person.is_held_under(account)
        )
        rows = 0 if view.room_id is None else self._places.rows_under(account, view.room_id)
        kinds = [KindCount(LINE_KIND, len(sayings)), KindCount(PLACE_KIND, rows)]
        affects_others = [OthersCount(WINDOW_KIND, kept_by_others, OthersAction.REDACT)]
        if view.room_id is None:
            live = self._leases.agents
            kinds += [
                KindCount(REGISTRATION_KIND, live.registered_as(account)),
                KindCount(HEARING_KIND, int(self._held_hearing.holds(account))),
            ]
            affects_others.append(OthersCount(OWNER_KIND, live.owned_by(account), OthersAction.REDACT))
        return PersonPart(
            kinds=tuple(kinds),
            affects_others=tuple(affects_others),
            data={LINES_DATA_KEY: [_entry(saying) for _, saying in sorted(sayings.items())]} if sayings else {},
            withheld=(Withheld(LINE_KIND, withheld, WithheldReason.OTHERS),) if withheld else (),
        )

    def take_out(self, view: RoomView, account: str, transition: Transition, *, call_ends: bool) -> PersonPart:
        """Take what participation holds of the account out of the room and answer what `part` read before: end each
        place held under the account as a lease end does, which stops that agent's speech so the sentence it cut enters
        the windows before the lines leave them, drop the epochs of those agents, take every line said under the
        account out of the room's windows and tell the agent of each window that lost one. The agents bound to the
        account's seats but held under another account leave with the seats."""
        part = self.part(view, account, call_ends=call_ends)
        # a room's take-out is asked for a room that stands
        room_id = cast("str", view.room_id)
        for person, _ in self._places.places_under(account, room_id):
            self._leases.end_in(person, view, transition)
            transition.after_commit(partial(self._on_changed, person))
        transition.after_commit(partial(self._drop_lines_and_epochs, account, room_id))
        return part

    def _drop_lines_and_epochs(self, account: str, room_id: str) -> None:
        self._places.drop_epochs_of(account, room_id)
        for person, window in self._places.windows_in(room_id).items():
            if window.remove_lines_of(account):
                self._on_window_changed(person, room_id)


def _leaves_with_seats(sponsor: PeerId, seats: tuple[PeerId, ...]) -> bool:
    return sponsor in seats


def _entry(saying: Saying) -> dict[str, ExportValue]:
    return {"call_id": saying.call_id, "text": saying.text, "kind": saying.kind.value, "spoken": saying.spoken}
