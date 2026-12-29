"""This process's hold on the calls it serves, and the care for the calls a lost process held.

A fresh holder id per start keeps the lease of a process that restarts distinct from its last one. While the process
runs, its lease is renewed, and every process serves the lapses of the others: a lapse frees the calls its generation
held (seats, agent places, departures nobody told). A process whose lease lapsed while it stalled and lives on holds a
new generation, and the sockets of its old one are closed. A seat opened by a commit whose reply never came, which no
socket holds, is swept. While it holds its lease, the process also follows the wake channel for the seats it serves
(`seat_wakes.py`) and serves the host graces that come due, whichever process saw the host leave.
"""

import asyncio
import contextlib
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol

import structlog
from tandem import StoreError

from hopin.config.constants import (
    CALL_LAPSE_SWEEP_SECONDS,
    CALL_LEASE_RENEWAL_SECONDS,
    CALL_LEASE_START_RETRY_SECONDS,
    HOST_GRACE_SWEEP_SECONDS,
    SERVER_ERROR_CLOSE_CODE,
    SESSION_RECHECK_SECONDS,
)
from hopin.signaling.every_step import run_every_step
from hopin.signaling.transition import Change, failure_fields

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from tandem import Hold, Lapse
    from tandem.deadlines import Due

    from hopin.rooms.models import Departure
    from hopin.signaling.call_store import ProcessLease
    from hopin.signaling.frames import PeerId
    from hopin.signaling.seats import SeatSocket
    from hopin.signaling.transition import Calls

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


class CallRouting(Protocol):
    """What the owner asks of the room routing above it: the leave, the announcement of a departure and the end of a
    room whose host grace is due."""

    async def leave(self, peer_id: PeerId, socket: SeatSocket | None, *, lapsed: bool = False) -> Departure | None:
        """Free the seat served by that socket, none when this process holds no socket for it, and answer the departure
        the room has not heard of."""

    async def announce(self, departure: Departure | None) -> None:
        """Tell the room of the departure, once."""

    async def end_due_grace(self, due: Due) -> None:
        """End the room of a due grace, unless a host is back; returns once the end is committed."""

    async def finish_grace_ends(self) -> None:
        """Return once every end of a grace has told and closed its seats."""


class CallServices(Protocol):
    """The handler as the owner sees it: the calls it commits to and the routing it frees seats through."""

    @property
    def calls(self) -> Calls:
        """The calls the handler commits to."""

    @property
    def routing(self) -> CallRouting:
        """The room routing the handler frees seats through."""


class CallOwner:
    def __init__(self, handler: CallServices, lease: ProcessLease) -> None:
        self._handler = handler
        self._lease = lease
        self._previous_round: set[PeerId] = set()
        self._service_stopped = False

    @property
    def alive(self) -> bool:
        """False once the lapse service, the following of the wake channel or the serving of the due graces ended on its
        own; all run until the stop. Without the first this process frees no lost process's calls, without the second
        no other process's frames reach its seats at once, without the third it ends no call whose host has gone."""
        return not self._service_stopped

    @contextlib.asynccontextmanager
    async def serving(self) -> AsyncIterator[None]:
        """Hold the lease and watch the process, and serve the lapses from the first try at the lease to the stop, apart
        from the hold. A graceful stop starts no new end of a grace, waits for the running ones and then frees its own
        generation's calls before the lease ends, so a stop and a lapse free by one path: the lapse service stops
        first, because the end of the lease queues this process's own lapse.
        The block starts after the first try at the lease; a Redis that does not answer then keeps the process running,
        and it is not ready until the lease is held."""
        first_try = asyncio.Event()
        holding = asyncio.create_task(self._hold(first_try))
        lapses: asyncio.Task[None] | None = None
        try:
            await first_try.wait()
            if holding.done():
                holding.result()  # a failure other than an unanswering Redis ends the start
            lapses = asyncio.create_task(self._serve_lapses())
            lapses.add_done_callback(
                partial(
                    self._note_service_end,
                    lambda error: logger.error("call_lapse_service.stopped", exc_info=error),
                )
            )
            yield
        finally:
            try:
                if lapses is not None:
                    lapses.cancel()
                    await asyncio.gather(lapses, return_exceptions=True)
            finally:
                holding.cancel()
                await asyncio.gather(holding, return_exceptions=True)

    async def _hold(self, first_try: asyncio.Event) -> None:
        async with contextlib.AsyncExitStack() as kept:
            hold = await self._acquire(kept, first_try)
            self._lease.held_as(hold)
            following = asyncio.create_task(self._handler.calls.seat_wakes.follow())
            following.add_done_callback(
                partial(self._note_service_end, lambda error: logger.error("seat_wakes.stopped", exc_info=error))
            )
            ending_graces = asyncio.create_task(
                self._handler.calls.store.graces.serve_due(
                    self._handler.routing.end_due_grace, every=timedelta(seconds=HOST_GRACE_SWEEP_SECONDS)
                )
            )
            ending_graces.add_done_callback(
                partial(
                    self._note_service_end,
                    lambda error: logger.error("host_grace_service.stopped", exc_info=error),
                )
            )
            background = [
                asyncio.create_task(self._every(CALL_LEASE_RENEWAL_SECONDS, self._watch(hold))),
                asyncio.create_task(self._every(SESSION_RECHECK_SECONDS, self.sweep)),
                following,
                ending_graces,
            ]
            try:
                await asyncio.Event().wait()
            finally:
                for task in background:
                    task.cancel()
                await asyncio.gather(*background, return_exceptions=True)
                await self._handler.routing.finish_grace_ends()
                await self.free(hold.generation)

    async def _acquire(self, kept: contextlib.AsyncExitStack, first_try: asyncio.Event) -> Hold:
        """Enter the lease's hold, retried until Redis answers."""
        every = timedelta(seconds=CALL_LEASE_RENEWAL_SECONDS)
        try:
            while True:
                try:
                    return await kept.enter_async_context(self._lease.leases.kept(self._lease.holder, every=every))
                except StoreError:
                    logger.warning("call_owner.lease_not_held")
                    first_try.set()
                    await asyncio.sleep(CALL_LEASE_START_RETRY_SECONDS)
        finally:
            first_try.set()

    def _watch(self, hold: Hold) -> Callable[[], Awaitable[None]]:
        known = hold.generation

        async def step() -> None:
            nonlocal known
            if hold.generation != known:
                known = hold.generation
                self._lease.held_as(hold)
                await self.close_sockets_of_old_generations()

        return step

    async def _serve_lapses(self) -> None:
        await self._lease.leases.serve_lapses(self.serve_lapse, every=timedelta(seconds=CALL_LAPSE_SWEEP_SECONDS))

    async def serve_lapse(self, lapse: Lapse) -> None:
        """Free a lapsed generation. This process's own waits until its lease holds a new one: only then do its leaves
        commit, so the sockets this lapse closes do not close before a page can be served again."""
        if lapse.holder == self._lease.holder:
            await self._lease.moved_past(lapse.generation)
        await self.free(lapse.generation)

    def _note_service_end(self, log_end: Callable[[BaseException | None], None], service: asyncio.Task[None]) -> None:
        """A service runs until its stop; it ending otherwise is loud, and the process stops being live."""
        if service.cancelled():
            return
        self._service_stopped = True
        log_end(service.exception())

    @staticmethod
    async def _every(seconds: float, step: Callable[[], Awaitable[None]]) -> None:
        while True:
            await asyncio.sleep(seconds)
            try:
                await step()
            except Exception:
                logger.exception("call_owner.step_failed")

    async def free(self, generation: str) -> None:
        """Free what a generation held: its agent places, its seats (each told to its room) and the departures it left
        untold."""
        store = self._handler.calls.store
        routing = self._handler.routing
        for room_id, agent_id in await store.places_of_generation(generation):
            await self._release_place(room_id, agent_id)
        await self._leave_seats_by_lapse(generation)
        for room_id in await store.departures_of_generation(generation):
            room = await store.find_room(room_id)
            for departure in () if room is None else room.departures:
                if departure.generation == generation:
                    await routing.announce(departure)

    async def _leave_seats_by_lapse(self, generation: str) -> None:
        """Free every seat of a lapsed generation. A refused leave does not detach its seat, so one that raised would
        stop every retry at the same seat and leave the sockets of the rest open: each seat is tried and its socket
        closed, and the first failure is raised after them to the caller (the lapse handler logs it and returns the
        lapse)."""
        seats = await self._handler.calls.store.seats_of_generation(generation)
        await run_every_step(
            (partial(self._leave_by_lapse, peer_id) for peer_id, _ in seats),
            lambda failure: logger.warning("call_owner.lapse_leave_failed", **failure_fields(failure)),
        )

    async def _leave_by_lapse(self, peer_id: PeerId) -> None:
        """Free a seat of a lapsed generation; the socket this process still holds for it, which a stalled process has,
        closes so its page reconnects. It closes even when the leave is refused or the lapse service is cancelled: a
        leave that did commit has dropped the socket from the seats, and the lapse is not served again for it."""
        routing = self._handler.routing
        socket = self._handler.calls.seats.find(peer_id)
        try:
            await routing.announce(await routing.leave(peer_id, socket, lapsed=True))
        finally:
            if socket is not None:
                await self._handler.calls.seats.close_socket(socket.websocket, SERVER_ERROR_CLOSE_CODE)

    async def _release_place(self, room_id: str, agent_id: str) -> None:
        calls = self._handler.calls
        change = Change()
        change.release_agent_place(agent_id)
        async with calls.action(room_id):
            await calls.commit_in_room(room_id, change)

    async def close_sockets_of_old_generations(self) -> None:
        """Close the sockets of seats opened under a generation this process no longer holds: its lease lapsed while
        it stalled, those seats were freed, and the pages reconnect."""
        for socket in self._handler.calls.seats.sockets_outside(self._lease.generation):
            await self._handler.calls.seats.close_socket(socket.websocket, SERVER_ERROR_CLOSE_CODE)

    async def sweep(self) -> None:
        """One round of freeing the seats of this generation that no socket holds and that are not parked, and were so
        a round before too: a commit whose reply never came may have opened a seat nobody holds. A seat that sits in a
        room leaves through the leave path, so the room hears of it."""
        store = self._handler.calls.store
        attached = self._handler.calls.seats.peers()
        unheld = {
            peer_id
            for peer_id, record in await store.seats_of_generation(self._lease.generation)
            if peer_id not in attached and record.park is None
        }
        swept = unheld & self._previous_round
        self._previous_round = unheld - swept
        routing = self._handler.routing
        for peer_id in swept:
            await routing.announce(await routing.leave(peer_id, None))
