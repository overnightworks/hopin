"""What an erasure and an export do with what participation holds of an account: the lines said under it in the joined
agents' chat windows, the places of the agents held under it, and, beside any room, the registrations, leases and
held tokens that name it.

A line is found by the account in its saying, never by the name it shows. A saying that entered several windows counts
and lists once. The windows of the account's own agent, and of every agent bound to one of the account's seats, go with
those seats, so only the windows of other people's agents count as something the others keep (`redact`).

An agent is held under the account when its person's subject is the account: the account's own agent in a call, or the
account itself as an agent with an account of its own. A room's take-out ends each such place as a lease end does and
drops the epochs of those agents there; what is left on the process (a registration, a place that landed after the
room's take-out, an epoch of a room no other hook reaches) goes with `Participation.forget`. A registration that names
the account as owner is something the owned agent keeps, so it counts as `redact`, as does each token held for that
agent, which the erasure ends with the registration.

The export lists what the account holds: each row held under it (its call, state, epoch and, for a joined agent, what
the call shows of it), its own registration and the names of the registrations that name it as owner. It withholds a
held token as a secret and, in each registration or place held under the account, the other account named as
owner. Its random handles and guard state are not listed.
"""

from functools import partial
from typing import TYPE_CHECKING, Final

from agents.calling import OpenInvitation
from webauth.ports import KindCount, OthersAction, OthersCount, Withheld, WithheldReason

from hopin.participation.places import state_of
from hopin.signaling.features import PersonPart
from hopin.signaling.transition import RoomView

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from webauth.ports import ExportValue

    from hopin.participation.chat_window import ChatWindow, Saying
    from hopin.participation.figures import Figure
    from hopin.participation.held_hearing import HeldHearing
    from hopin.participation.invitations import Invitations
    from hopin.participation.leases import Leases
    from hopin.participation.live_agents import LiveAgent
    from hopin.participation.participants import DialedAgent
    from hopin.participation.person import Person
    from hopin.participation.places import HeldRow, Place, Places
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import NoRoom, Transition

LINE_KIND: Final = "chat_line"
WINDOW_KIND: Final = "chat_window"
LINES_DATA_KEY: Final = "chat_lines"
PLACE_KIND: Final = "agent_place"
REGISTRATION_KIND: Final = "agent_registration"
OWNER_KIND: Final = "agent_owner"
PLACES_DATA_KEY: Final = "agent_places"
REGISTRATIONS_DATA_KEY: Final = "agent_registrations"
OWNED_DATA_KEY: Final = "owned_agents"
ENDED_STATE: Final = "ended"


def _whole_seconds(time: datetime) -> datetime:
    """A time in whole seconds, as webauth writes the export's other times."""
    return time.replace(microsecond=0)


class PersonHoldings:
    """The participation's part of an account's holdings, read and taken out."""

    def __init__(
        self,
        places: Places,
        leases: Leases,
        invitations: Invitations,
        held_hearing: HeldHearing,
        on_window_changed: Callable[[Person, str], None],
        on_changed: Callable[[Person], None],
        now: Callable[[], datetime],
    ) -> None:
        self._places = places
        self._leases = leases
        self._invitations = invitations
        self._held_hearing = held_hearing
        self._on_window_changed = on_window_changed
        self._on_changed = on_changed
        self._now = now

    def part(self, view: RoomView | NoRoom, account: str, *, call_ends: bool) -> PersonPart:
        """What participation holds of the account in the room, counted once each: the lines in the room's windows,
        the windows of other people's agents that hold one in a call that goes on as what others keep, the lines
        listed, the lines of other accounts that the windows held under the account hold withheld, and the agents held
        under the account with a place or an epoch there. The view of no room adds what is held beside any room."""
        room_id = view.room_id if isinstance(view, RoomView) else None
        in_room = self._part_in(view, room_id, account, call_ends=call_ends)
        return in_room if room_id is not None else PersonPart.merged([in_room, self._part_beside_rooms(account)])

    def _part_in(self, view: RoomView | NoRoom, room_id: str | None, account: str, *, call_ends: bool) -> PersonPart:
        windows = self._places.windows_in(room_id)
        sayings = {saying.number: saying for window in windows.values() for saying in window.sayings_of(account)}
        sponsors = {agent.person: agent.sponsor for agent in self._places.joined_in(room_id)}
        kept_by_others = 0 if call_ends else _kept_by_others(windows, sponsors, view.seats_in(account), account)
        others_lines = sum(
            window.count_of_others(account) for person, window in windows.items() if person.is_held_under(account)
        )
        rows: tuple[HeldRow, ...] = ()
        place_entries: list[ExportValue] = []
        if room_id is not None:
            rows = self._places.rows_under(account, room_id)
            place_entries = [self._place_entry(row, room_id, view) for row in rows]
        data: dict[str, list[ExportValue]] = {
            LINES_DATA_KEY: [_entry(saying) for _, saying in sorted(sayings.items())],
            PLACES_DATA_KEY: place_entries,
        }
        withheld = (
            Withheld(LINE_KIND, others_lines, WithheldReason.OTHERS),
            Withheld(OWNER_KIND, sum(_owner_of(row.place) is not None for row in rows), WithheldReason.OTHERS),
        )
        return PersonPart(
            kinds=(KindCount(LINE_KIND, len(sayings)), KindCount(PLACE_KIND, len(rows))),
            affects_others=(OthersCount(WINDOW_KIND, kept_by_others, OthersAction.REDACT),),
            data=data,
            withheld=withheld,
        )

    def _part_beside_rooms(self, account: str) -> PersonPart:
        live = self._leases.agents
        registered, owned = live.registered_as(account), live.owned_by(account)
        kinds = self._held_hearing.kinds
        tokens = {kind: int(self._held_hearing.holds(kind, account)) for kind in kinds}
        owned_tokens = {
            kind: sum(self._held_hearing.holds(kind, agent.person.subject) for agent in owned) for kind in kinds
        }
        data: dict[str, list[ExportValue]] = {
            REGISTRATIONS_DATA_KEY: [self._registration_entry(agent) for agent in registered],
            OWNED_DATA_KEY: [{"name": agent.name} for agent in owned],
        }
        withheld = (
            *(Withheld(kind, count, WithheldReason.SECRET) for kind, count in tokens.items()),
            Withheld(OWNER_KIND, len(registered), WithheldReason.OTHERS),
        )
        return PersonPart(
            kinds=(
                KindCount(REGISTRATION_KIND, len(registered)),
                *(KindCount(kind, count) for kind, count in tokens.items()),
            ),
            affects_others=(
                OthersCount(OWNER_KIND, len(owned), OthersAction.REDACT),
                *(OthersCount(kind, count, OthersAction.REDACT) for kind, count in owned_tokens.items()),
            ),
            data=data,
            withheld=withheld,
        )

    def _place_entry(self, row: HeldRow, room_id: str, view: RoomView | NoRoom) -> dict[str, ExportValue]:
        entry: dict[str, ExportValue] = {"call_id": room_id, "state": ENDED_STATE, "epoch": row.epoch}
        place = row.place
        if place is not None:
            entry["state"] = state_of(place, view).value
            if isinstance(place, OpenInvitation):
                entry["expires_at"] = _whole_seconds(place.expires_at)
            else:
                entry |= _joined_entry(place)
        return entry

    def _registration_entry(self, agent: LiveAgent) -> dict[str, ExportValue]:
        return {"name": agent.name, "lease_ends_at": _whole_seconds(self._leases.lease_ends_at(agent, self._now()))}

    def take_out(self, view: RoomView, account: str, transition: Transition, *, call_ends: bool) -> PersonPart:
        """Take what participation holds of the account out of the room and answer what `part` read before: end each
        place held under the account as a lease end does, which stops that agent's speech so the sentence it cut enters
        the windows before the lines leave them, drop the epochs of those agents, take every line said under the
        account out of the room's windows and tell the agent of each window that lost one. The agents bound to the
        account's seats but held under another account leave with the seats."""
        part = self.part(view, account, call_ends=call_ends)
        for person, _ in self._places.places_under(account, view.room_id):
            self._leases.end_in(person, view, transition)
            transition.after_commit(partial(self._on_changed, person))
        transition.after_commit(partial(self._forget_agents_of, account, view.room_id))
        return part

    def _forget_agents_of(self, account: str, room_id: str) -> None:
        """Drop the epochs of the agents held under the account in the room, with the deadlines of the calls they kept,
        then take the account's lines out of the room's windows and tell the agent of each window that lost one."""
        for person, held_room in self._places.drop_epochs_of(account, room_id):
            self._invitations.drop(person, held_room)
        for person, window in self._places.windows_in(room_id).items():
            if window.remove_lines_of(account):
                self._on_window_changed(person, room_id)


def _kept_by_others(
    windows: Mapping[Person, ChatWindow], sponsors: Mapping[Person, PeerId], seats: tuple[PeerId, ...], account: str
) -> int:
    """How many windows of other people's agents hold a line of the account and stay after its seats leave."""
    return sum(
        bool(window.sayings_of(account))
        and not person.is_held_under(account)
        and not _leaves_with_seats(sponsors[person], seats)
        for person, window in windows.items()
    )


def _leaves_with_seats(sponsor: PeerId, seats: tuple[PeerId, ...]) -> bool:
    return sponsor in seats


def _entry(saying: Saying) -> dict[str, ExportValue]:
    return {"call_id": saying.call_id, "text": saying.text, "kind": saying.kind.value, "spoken": saying.spoken}


def _owner_of(place: Place | None) -> str | None:
    return None if place is None else place.owner


def _joined_entry(agent: DialedAgent) -> dict[str, ExportValue]:
    return {
        "name": agent.name,
        "voices": list(agent.voices),
        "keep_days": agent.keep_days,
        "figure": None if agent.figure is None else _figure_entry(agent.figure),
    }


def _figure_entry(figure: Figure) -> dict[str, ExportValue]:
    return {
        "url": figure.url,
        "clips": [{"gesture": clip.gesture, "url": clip.url} for clip in figure.clips],
        "persona_room": None if figure.persona_room is None else figure.persona_room.url,
    }
