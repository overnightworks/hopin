"""The port through which the call's optional features plug into signaling.

Every feature runs on transitions (`TransitionFeature`; `transition.py` runs it). The handler holds the features as a
tuple and offers each the frames of the types it declares (`ForeignFrame`); a clash between features, or with the
core's types, is refused at start (`FeatureClashError`). The hooks tell a feature what happens to its seats and rooms,
and what a person holds in it (`person_part`) and loses at an erasure (`take_out`), which run over every room whose
sections the process holds and every room a feature keeps state for beside them (`rooms_kept`); `forget` takes what
the feature holds of the person beside any room once the erasure has ended the person's seats; each states its own
contract.

`create_app` takes the features as `call_features`: builders it calls on the app's own sign-in, scheduler, deadlines
and sign-in transaction, whose product is the feature, its router and, for a feature that serves a bearer token, the
protected resource the bearer gate admits. The features' `sign_in_scopes` join the sign-in's, their `frame_sources`
the Content-Security-Policy's `frame-src` (none keeps `'none'`), their `body_size_rules` the sign-in's body limits,
and `GET /api/call-features` (`web/call_features.py`) names the browser modules of every wired feature. `main.py` passes
the game and Skat in on lines marked `# game` and `# stage`, which `scripts/remove_feature.py` deletes, and
`create_app` builds the server without any when `call_features` is left empty.
"""

from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING

import structlog
from webauth.ports import KindCount, OthersAction, OthersCount, Withheld, WithheldReason

from hopin.config.constants import SignalType
from hopin.config.secret_files import StartRefusedError
from hopin.signaling.transition import (
    Change,
    Committed,
    FeatureTransitions,
    NoRoom,
    RoomView,
    SendingChange,
    Transition,
    failure_fields,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from webauth.ports import ExportValue

    from hopin.signaling.frames import ForeignFrame, PeerId
    from hopin.signaling.transition import Calls, LiveSeats, Work, WorkRoom

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


@dataclass(frozen=True)
class PersonPart:
    """What one feature holds of a person, in webauth's own words for the people routes: the kinds of the person's own,
    what an erasure changes for others, the feature's entries of the export under its keys (each key lists the entries
    of every room) and what the export withholds."""

    kinds: tuple[KindCount, ...] = ()
    affects_others: tuple[OthersCount, ...] = ()
    data: Mapping[str, Sequence[ExportValue]] = field(default_factory=lambda: MappingProxyType({}))
    withheld: tuple[Withheld, ...] = ()

    @classmethod
    def merged(cls, parts: Iterable[PersonPart]) -> PersonPart:
        """The parts as one: counts of one kind (and action) summed, entries of one key joined, so a person who sits in
        two rooms loses nothing from the export. A data key without entries and a withheld kind without a count are
        left out: the export lists only what is there."""
        kinds: Counter[str] = Counter()
        others: Counter[tuple[str, OthersAction]] = Counter()
        withheld: Counter[tuple[str, WithheldReason]] = Counter()
        data: dict[str, list[ExportValue]] = {}
        for part in parts:
            for kind in part.kinds:
                kinds[kind.kind] += kind.count
            for other in part.affects_others:
                others[other.kind, other.action] += other.count
            for entry in part.withheld:
                if entry.count > 0:
                    withheld[entry.kind, entry.reason] += entry.count
            for key, entries in part.data.items():
                data.setdefault(key, []).extend(entries)
        return cls(
            kinds=tuple(KindCount(kind, count) for kind, count in kinds.items()),
            affects_others=tuple(OthersCount(kind, count, action) for (kind, action), count in others.items()),
            data=MappingProxyType({key: entries for key, entries in data.items() if entries}),
            withheld=tuple(Withheld(kind, count, reason) for (kind, reason), count in withheld.items()),
        )


class TransitionFeature(ABC):
    """An optional feature of the call, offered each frame whose type it declares. Its hooks, but `forget`, are
    transitions: each reads the room's view and changes the feature's sections, sends frames and changes what the
    feature keeps in this process only through its transition, which commits the sections and frames together; its
    effects (`after_commit`) run once the store holds the change, and a hook that must show what they left does so in a
    follower. A hook does store work only, never a call to another service or a socket: such a call is work, which the
    transition dispatches."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Its unique name."""

    @property
    @abstractmethod
    def browser_modules(self) -> tuple[str, ...]:
        """The directories under `frontend/src/lib/features/` whose `install(core)` the page awaits before signaling
        connects; none for a feature the page does not know."""

    @property
    @abstractmethod
    def signal_types(self) -> Mapping[str, str]:
        """The frame types it adds, by name; none may be a core type. Its browser module reads them from its own
        generated wire."""

    def attach(self, transitions: FeatureTransitions) -> None:
        """Take the transitions the call core runs the feature on, for the changes the feature starts itself; called
        once, before any hook."""

    @abstractmethod
    def on_frame(self, view: RoomView, peer_id: PeerId, frame: ForeignFrame, transition: Transition) -> bool:
        """Handle a frame of a type the feature declared and say so, or say it is none of the feature's; an error it
        raises refuses the frame and commits nothing."""

    def on_frame_outside(self, _peer_id: PeerId, _frame: ForeignFrame, _change: SendingChange) -> bool:
        """Handle a frame of a type the feature declared from a seat that sits in no call, which has no room to keep
        state in: it only sends to that seat. Say so, or say it is none of the feature's; an error it raises refuses the
        frame and commits nothing. A feature that answers no such frame drops it, as handled."""
        return True

    @abstractmethod
    def seat_joined(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """A seat has just joined a room; a resumed seat has not. The call core calls it once its own commit holds the
        join, so the hook mirrors the join at once; what it sends or keeps of its own goes through its transition."""

    @abstractmethod
    def seat_left(self, view: RoomView, peer_id: PeerId, transition: Transition) -> None:
        """A seat has left its room for good: its leave, its ended session, its grace run out or its unresumable seat
        released; the view is of the room the seat left, and the transition commits after the departure is told, its
        seats woken together with it. A parked or resumed seat has not left, and a room's end drops the feature's
        sections in it instead. The call core calls it once its own commit holds the told departure, so the hook mirrors
        the departure at once; what it sends or keeps of its own goes through its transition."""

    def seat_changed(self, view: RoomView | NoRoom, peer_id: PeerId, change: Change) -> None:
        """A seat parked, a resume took it over, or it left its room; the view is of the seat's room now, of no room for
        a seat that left, and the change commits at once, before the call core awaits anything. It sends nothing: a
        leave is told to the room by `seat_left`. The call core calls it once its own commit holds the park, the resume
        or the departure, in the same turn of the room, so the hook mirrors that fact at once; what it keeps of its own
        goes through the change. A hook or a commit of it that fails is logged and holds nothing back."""

    def agent_places_changed(self, view: RoomView, transition: Transition) -> None:
        """An agent took a place in a room or freed one, by any path: a feature transition, the sponsor's leave, a
        lapse, a lease end or an erasure. The view is of the room after the commit that did it; a room that has ended
        since runs no hook, and the transition commits as any other, its seats woken once the room is released."""

    def person_part(self, view: RoomView | NoRoom, account: str, *, call_ends: bool) -> PersonPart:  # noqa: ARG002 - optional and an empty part for a feature without one
        """What the feature holds of the account in the room, a read that changes nothing. The view of no room is asked
        once per run and carries what the feature holds beside any room, and it lists the feature's kinds at zero.
        `call_ends` is true when an erasure of the account ends the room's call, so an activity that ends with the
        call counts nothing for others of its own."""
        return PersonPart()

    def take_out(self, view: RoomView, account: str, transition: Transition, *, call_ends: bool) -> PersonPart:  # noqa: ARG002 - optional and an empty part for a feature without one
        """Take what the feature holds of the account out of the room as the account's erasure begins, in the
        transition, and answer what `person_part` read before it. It is asked for a room that stands, never for the
        view of no room."""
        return PersonPart()

    async def forget(self, account: str) -> None:
        """Take what the feature holds of the account beside any room, and what a room's take-out left behind, as the
        account's erasure ends its last seat. It is no transition: the feature applies its own, and it is called once
        per erasure, after the seats have gone, never by a dry run."""

    def rooms_kept(self) -> tuple[str, ...]:
        """The rooms the feature keeps state for beside its sections, which its `room_ended` releases, so the person
        hooks reach them too; a room the person has left is included while the state stays."""
        return ()

    def room_ended(self, room_id: str) -> None:
        """Release what the feature keeps for the room beside its sections; its sections are dropped and its work
        stopped already."""

    async def run_work(self, work: Work, live_seats: LiveSeats, room: WorkRoom) -> None:
        """Run a work the feature dispatched, on the process holding its seat's socket: the only place a connection
        is reached, through `live_seats`. Its results re-enter the room through `room`, each as a transition."""

    def stop_work(self, key: str) -> None:
        """Make the running work of that key end soon, its room's end, a transition or the shutdown asks it to; called
        only while the work runs."""

    async def shut_down(self) -> None:
        """Release what the feature holds, once its work and its steps have ended."""


class TransitionHost:
    """Runs a feature where the call core calls its hooks: each hook it is offered is one transition of the seat's
    room, and the work those transitions dispatch runs here, where the seats' sockets are held."""

    def __init__(self, feature: TransitionFeature, store: Calls, live_seats: LiveSeats) -> None:
        self._feature = feature
        self._calls = store
        self._transitions = FeatureTransitions(feature, store, live_seats)
        feature.attach(self._transitions)

    @property
    def feature(self) -> TransitionFeature:
        return self._feature

    @property
    def browser_modules(self) -> tuple[str, ...]:
        return self._feature.browser_modules

    @property
    def signal_types(self) -> Mapping[str, str]:
        return self._feature.signal_types

    async def on_frame(self, peer_id: PeerId, frame: ForeignFrame) -> bool:
        handled = await self._transitions.apply_for_seat(peer_id, partial(self._on_frame, peer_id, frame), gone=None)
        if handled is None:
            return await self._transitions.beside_rooms(
                peer_id, partial(self._feature.on_frame_outside, peer_id, frame)
            )
        return handled

    def _on_frame(self, peer_id: PeerId, frame: ForeignFrame, view: RoomView, transition: Transition) -> bool:
        return self._feature.on_frame(view, peer_id, frame, transition)

    async def seat_joined(self, peer_id: PeerId) -> None:
        """A join that a room's end overtook finds no room, and nothing to mirror."""
        await self._transitions.apply_for_seat(
            peer_id, lambda view, transition: self._feature.seat_joined(view, peer_id, transition), gone=None
        )

    async def commit_seat_left(self, peer_id: PeerId, *, room_id: str, name: str, committed: list[Committed]) -> None:
        """Apply the feature's `seat_left` to the room the seat left and commit it into `committed`, leaving its seats
        to be woken together with the departure that tells the room; a room that has ended since hears nothing."""
        view = await self._calls.load(room_id)
        if isinstance(view, NoRoom):
            return
        leaving = view.naming(peer_id, name)
        transition = Transition()
        self._feature.seat_left(leaving, peer_id, transition)
        await self._transitions.commit(leaving, transition, committed)

    async def seat_changed(self, peer_id: PeerId) -> None:
        """Apply the feature's `seat_changed` to the view of the seat's room now and commit it at once; it cannot send,
        so no seat waits to be woken."""
        view = await self._transitions.seat_view(peer_id)
        change = Change()
        self._feature.seat_changed(view, peer_id, change)
        await self._transitions.change(view, change)

    async def person_part(self, account: str, ending_calls: frozenset[str]) -> PersonPart:
        """What the feature holds of the account in every room this process holds state for, merged."""
        no_room = self._in_no_room(account)
        views = [await self._transitions.view(room_id) for room_id in self._rooms()]
        return PersonPart.merged(
            [
                no_room,
                *(
                    self._feature.person_part(view, account, call_ends=view.room_id in ending_calls)
                    for view in views
                    if isinstance(view, RoomView)
                ),
            ]
        )

    async def take_out(self, account: str, ending_calls: frozenset[str]) -> PersonPart:
        """Take the account out of every room this process holds state for, one committed transition per room,
        and answer what each held, merged."""
        no_room = self._in_no_room(account)
        parts = await self._transitions.apply_each(
            list(self._rooms()),
            lambda view, transition: self._feature.take_out(
                view, account, transition, call_ends=view.room_id in ending_calls
            ),
            gone=PersonPart(),
        )
        return PersonPart.merged([no_room, *parts])

    async def forget(self, account: str) -> None:
        """Take the rest of what the feature holds of the account, once its seats have gone."""
        await self._feature.forget(account)

    def _rooms(self) -> tuple[str, ...]:
        """The rooms with sections and the rooms the feature keeps state for, each once, in that order; a room that
        has ended since is the view of no room, which the run reads once and no more."""
        return tuple(dict.fromkeys((*self._calls.rooms_with_sections(), *self._feature.rooms_kept())))

    def _in_no_room(self, account: str) -> PersonPart:
        """The part of the view of no room, which lists the feature's kinds at zero when no room holds anything."""
        return self._feature.person_part(NoRoom(), account, call_ends=False)

    def room_ended(self, room_id: str) -> None:
        self._transitions.room_ended(room_id)
        self._feature.room_ended(room_id)

    def agent_places_changed(self, room_id: str) -> None:
        """Start the feature's `agent_places_changed` on the room's view in a turn of its own, which waits for the
        room's action, so the commit that took or freed the place is never held back and its seats are woken after the
        room is released."""
        self._transitions.in_own_turn(
            self._transitions.apply(room_id, self._feature.agent_places_changed, gone=None),
            lambda error: logger.error(
                "agent_places_changed.failed", feature=self._feature.name, **failure_fields(error)
            ),
        )

    async def shut_down(self) -> None:
        """Stop the feature's work, wait until it has ended, then shut the feature down."""
        await self._transitions.shut_down()
        await self._feature.shut_down()


class FeatureClashError(StartRefusedError):
    """Features reuse a name the call core or another feature already owns; the call core refuses them at start."""

    def __init__(self, clashes: list[str]) -> None:
        super().__init__(f"The call's features reuse {', '.join(clashes)}")


def build_features(
    features: Sequence[TransitionFeature], store: Calls, live_seats: LiveSeats
) -> tuple[TransitionHost, ...]:
    clashes = _clashes(features)
    if clashes:
        raise FeatureClashError(clashes)
    return tuple(TransitionHost(feature, store, live_seats) for feature in features)


def _clashes(features: Sequence[TransitionFeature]) -> list[str]:
    core = {name for feature in features for name in feature.signal_types if name in SignalType.__members__} | {
        value for feature in features for value in feature.signal_types.values() if value in SignalType
    }
    between_features = {
        name
        for counted in (
            Counter(feature.name for feature in features),
            Counter(name for feature in features for name in feature.signal_types),
            Counter(value for feature in features for value in feature.signal_types.values()),
        )
        for name, uses in counted.items()
        if uses > 1
    }
    return sorted(core | between_features)
