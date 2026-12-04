"""What an erasure and an export do with the lines said under an account in the joined agents' chat windows of a room.

A line is found by the account in its saying, never by the name it shows. A saying that entered several windows counts
and lists once. The windows of the account's own agent, and of every agent bound to one of the account's seats, go with
those seats, so only the windows of other people's agents count as something the others keep (`redact`).
"""

from typing import TYPE_CHECKING, Final, cast

from webauth.ports import KindCount, OthersAction, OthersCount, Withheld, WithheldReason

from hopin.signaling.features import PersonPart

if TYPE_CHECKING:
    from collections.abc import Callable

    from webauth.ports import ExportValue

    from hopin.participation.chat_window import Saying
    from hopin.participation.participants import DialedAgent, Person
    from hopin.participation.places import Places
    from hopin.signaling.frames import PeerId
    from hopin.signaling.transition import RoomView

LINE_KIND: Final = "chat_line"
WINDOW_KIND: Final = "chat_window"
LINES_DATA_KEY: Final = "chat_lines"


def person_part(places: Places, view: RoomView, account: str, *, call_ends: bool) -> PersonPart:
    """The lines said under the account that the room's windows hold: counted once each, the windows of other people's
    agents that hold one in a call that goes on as what others keep, the lines listed, and the lines of other accounts
    that the windows held under the account hold withheld."""
    windows = places.windows_in(view.room_id)
    sayings = {saying.number: saying for window in windows.values() for saying in window.sayings_of(account)}
    seats = view.seats_in(account)
    sponsors = {agent.person: agent.sponsor for agent in places.joined_in(view.room_id)}
    kept_by_others = 0
    if not call_ends:
        kept_by_others = sum(
            bool(window.sayings_of(account))
            and not _held_under(person, account)
            and not _leaves_with_seats(sponsors[person], seats)
            for person, window in windows.items()
        )
    withheld = sum(
        window.count_of_others(account) for person, window in windows.items() if _held_under(person, account)
    )
    return PersonPart(
        kinds=(KindCount(LINE_KIND, len(sayings)),),
        affects_others=(OthersCount(WINDOW_KIND, kept_by_others, OthersAction.REDACT),),
        data={LINES_DATA_KEY: [_entry(saying) for _, saying in sorted(sayings.items())]} if sayings else {},
        withheld=(Withheld(LINE_KIND, withheld, WithheldReason.OTHERS),) if withheld else (),
    )


def take_out(
    places: Places,
    view: RoomView,
    account: str,
    on_window_changed: Callable[[Person, str], None],
    end_speaking: Callable[[DialedAgent], None],
    *,
    call_ends: bool,
) -> PersonPart:
    """Take every line said under the account out of the room's windows, tell the agent of each window that lost one,
    and answer what `person_part` read before. The agents held under the account that leave with its seats stop
    speaking first, so the sentence they cut enters the windows before the lines leave them; the cut line enters every
    other window and leaves it again in the same take-out, so each of those agents is told twice.
    An agent with an account of its own stays joined and keeps speaking.
    """
    part = person_part(places, view, account, call_ends=call_ends)
    # a view of no room holds no agent and no window, so `on_window_changed` only ever gets a room id
    room_id = cast("str", view.room_id)
    seats = view.seats_in(account)
    for agent in places.joined_in(room_id):
        if _held_under(agent.person, account) and _leaves_with_seats(agent.sponsor, seats):
            end_speaking(agent)
    for person, window in places.windows_in(room_id).items():
        if window.remove_lines_of(account):
            on_window_changed(person, room_id)
    return part


def _held_under(person: Person, account: str) -> bool:
    return person.subject == account


def _leaves_with_seats(sponsor: PeerId, seats: tuple[PeerId, ...]) -> bool:
    return sponsor in seats


def _entry(saying: Saying) -> dict[str, ExportValue]:
    return {"call_id": saying.call_id, "text": saying.text, "kind": saying.kind.value, "spoken": saying.spoken}
