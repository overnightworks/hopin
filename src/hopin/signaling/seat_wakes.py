"""The wakes between HopIn's processes. A commit logs frames for seats whose sockets other processes hold, so it
publishes each such seat's peer id on the app's wake channel; the process that holds the socket then delivers the
seat's log and ends the seat that needs it. A wake only wakes: the store holds what there is to read, so a lost or a
doubled wake changes nothing but when it is read.

The payload is the bare peer id, which is urlsafe base64 and so holds no colon: a later kind of wake can take a `kind:`
prefix without meeting one."""

import asyncio
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING

import structlog
from tandem import StoreError

from hopin.config.constants import CALL_LEASE_START_RETRY_SECONDS, SEAT_WAKE_READY_SECONDS
from hopin.signaling.frames import PeerId
from hopin.signaling.own_turns import OwnTurns

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Sequence

    from tandem import Wake, WakeChannel

    from hopin.signaling.seats import Seats

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


class SeatWakes:
    def __init__(
        self,
        wakes: WakeChannel,
        seats: Seats,
        deliver_woken: Callable[[PeerId], Coroutine[None, None, None]],
        failure_fields: Callable[[BaseException], dict[str, str]],
    ) -> None:
        self._wakes = wakes
        self._seats = seats
        self._deliver_woken = deliver_woken
        self._failure_fields = failure_fields
        self._deliveries = OwnTurns()

    async def publish(self, peer_ids: Sequence[PeerId]) -> BaseException | None:
        """Wake each seat, all at once, so a Redis that does not answer costs the time of one publish however many
        seats wait. A publish the store fails is logged and leaves its seat to the next resync or tick; any other
        failure is answered for the caller to raise once it has written its own seats."""
        outcomes = await asyncio.gather(*(self._wakes.publish(peer_id) for peer_id in peer_ids), return_exceptions=True)
        unanswered = [outcome for outcome in outcomes if isinstance(outcome, StoreError)]
        if unanswered:
            logger.warning("seat_wake.failed", count=len(unanswered))
        return next(
            (each for each in outcomes if isinstance(each, BaseException) and not isinstance(each, StoreError)), None
        )

    async def follow(self) -> None:
        """Deliver to this process's seats as they are woken, until cancelled. A subscription Redis does not confirm is
        tried again; once confirmed, the channel rides out outages itself and every renewed subscription delivers to
        all seats held. A refusal, or a handler that raises, ends the following and is raised."""
        try:
            while True:
                ended: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                try:
                    async with self._wakes.following(
                        on_resync=self.on_resync,
                        on_wake=self.on_wake,
                        on_failed=ended.set_exception,
                        ready_within=timedelta(seconds=SEAT_WAKE_READY_SECONDS),
                    ):
                        await ended
                except StoreError as error:
                    if not error.outage:
                        raise
                    logger.warning("seat_wakes.not_following", **self._failure_fields(error))
                    await asyncio.sleep(CALL_LEASE_START_RETRY_SECONDS)
        finally:
            self._deliveries.cancel()
            await self._deliveries.wait()

    def on_wake(self, wake: Wake) -> None:
        """A seat this process does not hold is another's, its own publish included."""
        peer_id = PeerId(wake.address)
        if self._seats.find(peer_id) is not None:
            self._start(peer_id)

    def on_resync(self) -> None:
        for peer_id in self._seats.peers():
            self._start(peer_id)

    async def deliver(self, peer_id: PeerId) -> None:
        """Deliver to a held seat now, as a wake would."""
        try:
            await self._deliver_woken(peer_id)
        except Exception as error:
            self._log_failed_delivery(peer_id, error)

    def _start(self, peer_id: PeerId) -> None:
        self._deliveries.start(self._deliver_woken(peer_id), partial(self._log_failed_delivery, peer_id))

    def _log_failed_delivery(self, peer_id: PeerId, error: BaseException) -> None:
        logger.error("seat_wake.delivery_failed", peer_id=peer_id, **self._failure_fields(error))
