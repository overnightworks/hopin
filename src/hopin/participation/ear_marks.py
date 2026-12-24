"""Which ear marks show on each seat of a room, and why a seat is not heard, told to every seat."""

from dataclasses import dataclass, field, replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING

import structlog

from hopin.errors import InvalidMessageError
from hopin.participation.frames import HeardSeat, HeardSeatsFrame
from hopin.participation.telling import send_in_room
from hopin.participation.vocabulary import (
    FEATURE_NAME,
    HearingFailure,
    ParticipationSignal,
    ServiceBusy,
    capture_number,
)
from hopin.signaling.frames import PeerId
from hopin.signaling.replay import Supersedes
from hopin.signaling.scheduler import DeadlineKind
from hopin.signaling.transition import RoomView, Section, failure_fields

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from hopin.participation.hearing import Hearing, HearingHandle
    from hopin.participation.participants import DialedAgent
    from hopin.participation.places import Places
    from hopin.participation.vocabulary import HopFailure
    from hopin.signaling.frames import ForeignFrame
    from hopin.signaling.scheduler import Deadlines
    from hopin.signaling.transition import FeatureTransitions, Transition

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

NEWEST_SNAPSHOT = Supersedes(frozenset({ParticipationSignal.HEARD_SEATS}))


@dataclass(frozen=True)
class BusyUntil:
    """A hop's `busy` end: the service's Retry-After runs out at `clears_at` on the deadlines' clock. `capture` is the
    refused hop's, and `overtaken_by` that of a newer capture whose hop has opened since, both numbered by the seat's
    page."""

    clears_at: float
    capture: int | None
    overtaken_by: int | None = None


type HopState = HearingFailure | BusyUntil


@dataclass(frozen=True)
class NotHearing:
    """Why the seats of a room are not heard: the state each seat's last hop left, and the seats whose page reported
    its hearing capture closed, with that capture's number. No snapshot lists a seat nobody hears, so what is held for
    it is never shown."""

    hops: Mapping[PeerId, HopState] = field(default_factory=lambda: MappingProxyType({}))
    reported: Mapping[PeerId, int | None] = field(default_factory=lambda: MappingProxyType({}))

    def with_hop(self, seat: PeerId, state: HopState) -> NotHearing:
        return NotHearing(MappingProxyType({**self.hops, seat: state}), self.reported)

    def without_hop(self, seat: PeerId) -> NotHearing:
        return NotHearing(
            MappingProxyType({held: state for held, state in self.hops.items() if held != seat}), self.reported
        )

    def with_report(self, seat: PeerId, capture: int | None) -> NotHearing:
        return NotHearing(self.hops, MappingProxyType({**self.reported, seat: capture}))

    def without_report(self, seat: PeerId) -> NotHearing:
        return NotHearing(
            self.hops, MappingProxyType({held: capture for held, capture in self.reported.items() if held != seat})
        )

    def without(self, seat: PeerId) -> NotHearing:
        return self.without_hop(seat).without_report(seat)

    def shown(self, seat: PeerId) -> HearingFailure | None:
        """What the seat shows of what is held for it: the state its hop left, else a report as `failed`. A `busy` that
        a newer capture's hop overtook shows again only when that capture is reported closed, for it never reached the
        service; until then a report held shows as `failed`."""
        hop = self.hops.get(seat)
        if isinstance(hop, BusyUntil):
            if hop.overtaken_by is None or _at_least(self.reported.get(seat), hop.overtaken_by):
                return HearingFailure.BUSY
        elif hop is not None:
            return hop
        return HearingFailure.FAILED if seat in self.reported else None


NOT_HEARING = Section[NotHearing](FEATURE_NAME)


def _at_least(capture: int | None, other: int | None) -> bool:
    """Whether both captures are numbered and the first is the second or a newer one."""
    return capture is not None and other is not None and capture >= other


def _older(capture: int | None, other: int | None) -> bool:
    """Whether both captures are numbered and the first is older than the second."""
    return capture is not None and other is not None and capture < other


@dataclass(frozen=True)
class CaptureReport:
    """What a seat's page says of its hearing capture: that it stays closed, or runs again, and which capture it
    means, none from a page that numbers none."""

    closed: bool
    capture: int | None


def capture_report_in(frame: ForeignFrame) -> CaptureReport:
    """The report the frame carries; an invalid message when it names no boolean, or a capture that is no number."""
    closed = frame.data.get("closed")
    if not isinstance(closed, bool):
        raise InvalidMessageError("A capture report says closed or open as a boolean")
    named = frame.data.get("capture")
    capture = capture_number(named) if isinstance(named, int) else None
    if named is not None and capture is None:
        raise InvalidMessageError("A capture report names its capture as a positive integer")
    return CaptureReport(closed, capture)


class EarMarks:
    """Tells each seat the seats `Hearing` says are heard now. It owns why a heard seat is not heard, which the room's
    `NOT_HEARING` section holds, written only here: the state its hop's end left, which `busy` drops at the service's
    Retry-After, what its page reported of its capture, which a `busy` end drops unless it speaks of the refused
    capture or a newer one, and the state its hearers' accounts imply."""

    def __init__(self, places: Places, hearing: Hearing, deadlines: Deadlines) -> None:
        self._places = places
        self._hearing = hearing
        self._deadlines = deadlines
        self._transitions: FeatureTransitions
        deadlines.register(DeadlineKind.HEARING_BUSY, self._busy_wait_over)

    def attach(self, transitions: FeatureTransitions) -> None:
        self._transitions = transitions

    def shows_marks_in(self, room_id: str) -> bool:
        """Whether the room can show marks at all: the call lets agents hear and an agent has joined it."""
        return bool(self._places.joined_in(room_id)) and self._hearing.enabled

    def tell(self, view: RoomView, transition: Transition, recipients: Sequence[PeerId]) -> None:
        """Send the recipients the room's heard seats, each with the agents that hear it in the order they joined and
        why it is not heard, if it is not. Nothing is sent while the room cannot show marks."""
        if self.shows_marks_in(view.room_id):
            self._send(view, transition, recipients, self._marks(view, self._held_in(view)))

    @staticmethod
    def _held_in(view: RoomView) -> NotHearing:
        return view.section(NOT_HEARING) or NotHearing()

    def _marks(self, view: RoomView, held: NotHearing) -> list[HeardSeat]:
        """The room's heard seats as `held` would show them."""
        room_id = view.room_id
        agents = self._places.joined_in(room_id)
        seats = []
        for seat in view.members:
            if self._hearing.heard_now(view, room_id, seat):
                hearers = self._hearing.hearers(room_id, seat)
                heard_by = [agent for agent in agents if agent.person in hearers]
                seats.append(
                    HeardSeat(seat, [agent.agent_id for agent in heard_by], self._not_hearing(held, seat, heard_by))
                )
        return seats

    @staticmethod
    def _send(view: RoomView, transition: Transition, recipients: Sequence[PeerId], seats: list[HeardSeat]) -> None:
        send_in_room(view, transition, recipients, HeardSeatsFrame(seats), NEWEST_SNAPSHOT)

    @staticmethod
    def _not_hearing(held: NotHearing, seat: PeerId, heard_by: Sequence[DialedAgent]) -> HearingFailure | None:
        # The agent layer exchanges hearing tokens only for agents with an account of their own, so no hop of this seat
        # is served.
        if all(agent.account is None for agent in heard_by):
            return HearingFailure.NO_ACCESS
        return held.shown(seat)

    def seat_changed(self, view: RoomView) -> None:
        """Tell every seat of the room its marks again after a seat's park or resume."""
        if self.shows_marks_in(view.room_id):
            self._in_own_turn(view.room_id, self._tell_everyone)

    def hop_failed(self, handle: HearingHandle, failure: HopFailure) -> None:
        """The seat's hop ended not heard: record why and tell every seat, as often as hops end. A hop that is no longer
        the seat's current one when its turn runs changes nothing. A `busy` end drops itself after the service's wait,
        and drops at once a report of an older capture: the page opens its capture anew once the seat shows heard."""
        self._in_own_turn(handle.room_id, partial(self._record_failure, handle, failure))

    def hop_opened(self, handle: HearingHandle) -> None:
        """The seat's hop passed HopIn's token check and went to the service: the seat is no longer unheard for what
        an earlier hop left, though a `busy` comes back if the page reports this hop's capture closed. What the page
        reported stays, for the page says when it takes a report back."""
        self._in_own_turn(handle.room_id, partial(self._record_opening, handle))

    def capture_reported(self, peer_id: PeerId, report: CaptureReport, view: RoomView, transition: Transition) -> None:
        """Keep the report of the seat's own page that its hearing capture stays closed, while an agent hears the seat,
        or drop it when the page takes it back; tell every seat what changes. A report of a capture older than one the
        service refused as busy says nothing."""
        held = self._held_in(view)
        if not report.closed:
            self._put(view, transition, held.without_report(peer_id))
            return
        busy = held.hops.get(peer_id)
        if isinstance(busy, BusyUntil) and _older(report.capture, busy.capture):
            return
        if self._hearing.hearers(view.room_id, peer_id):
            self._put(view, transition, held.with_report(peer_id, report.capture))

    def hearer_gained(self, view: RoomView, transition: Transition, seat: PeerId) -> None:
        """A seat nobody hears is about to get its first hearer: it starts with no state and no report, which the
        caller's own telling carries."""
        held = self._held_in(view)
        clean = held.without(seat)
        if clean != held and not self._hearing.hearers(view.room_id, seat):
            self._put(view, transition, clean)

    def stop_wait(self, seat: PeerId) -> None:
        """The seat has left, or its room has ended: its `busy` wait has nothing to clear."""
        self._deadlines.cancel(DeadlineKind.HEARING_BUSY, seat)

    def _record_failure(
        self, handle: HearingHandle, failure: HopFailure, view: RoomView, transition: Transition
    ) -> None:
        if not self._hearing.is_current(handle):
            return
        held = self._held_in(view)
        state: HopState
        if isinstance(failure, ServiceBusy):
            # A report kept would show at the Retry-After, and the page opens its capture again only for a seat that
            # shows heard.
            if not _at_least(held.reported.get(handle.seat), handle.capture):
                held = held.without_report(handle.seat)
            state = BusyUntil(self._deadlines.now() + failure.retry_after_seconds, handle.capture)
            transition.after_commit(
                partial(self._deadlines.set, DeadlineKind.HEARING_BUSY, handle.seat, failure.retry_after_seconds)
            )
        else:
            state = failure
        self._put(view, transition, held.with_hop(handle.seat, state), tells_again=True)

    def _record_opening(self, handle: HearingHandle, view: RoomView, transition: Transition) -> None:
        if not self._hearing.is_current(handle):
            return
        held = self._held_in(view)
        busy = held.hops.get(handle.seat)
        if isinstance(busy, BusyUntil) and busy.capture is not None and handle.capture is not None:
            opened = held.with_hop(handle.seat, replace(busy, overtaken_by=handle.capture))
        else:
            opened = held.without_hop(handle.seat)
        self._put(view, transition, opened)

    async def _busy_wait_over(self, seat: str) -> None:
        """Drop the seat's `busy` once its `clears_at` is reached; a wait of any other age finds none, or one still to
        run, and does nothing."""
        peer_id = PeerId(seat)
        view = await self._transitions.seat_view(peer_id)
        if isinstance(view, RoomView):
            await self._transitions.apply(view.room_id, partial(self._clear_busy, peer_id), gone=None)

    def _clear_busy(self, seat: PeerId, view: RoomView, transition: Transition) -> None:
        held = self._held_in(view)
        busy = held.hops.get(seat)
        if isinstance(busy, BusyUntil) and self._deadlines.now() >= busy.clears_at:
            self._put(view, transition, held.without_hop(seat))

    def _put(self, view: RoomView, transition: Transition, held: NotHearing, *, tells_again: bool = False) -> None:
        """Write the room's held state when it changes and tell every seat when a heard seat shows differently now, or
        always with `tells_again`."""
        current = self._held_in(view)
        if held != current:
            transition.put(NOT_HEARING, held)
        if self.shows_marks_in(view.room_id):
            seats = self._marks(view, held)
            if tells_again or seats != self._marks(view, current):
                self._send(view, transition, view.members, seats)

    def _tell_everyone(self, view: RoomView, transition: Transition) -> None:
        self.tell(view, transition, view.members)

    def _in_own_turn(self, room_id: str, hook: Callable[[RoomView, Transition], None]) -> None:
        """Run the hook as a transition of the room in a turn of its own: the room's seats are woken when it has
        committed, and the caller never waits on a seat's write."""
        self._transitions.in_own_turn(
            self._transitions.apply(room_id, hook, gone=None),
            lambda error: logger.error("ear_marks.failed", **failure_fields(error)),
        )
