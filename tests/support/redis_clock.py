"""The TIME of the Redis a test's processes share, which moves only when a scheduler's clock is advanced, and the end of
the host graces that fall due with it, through the production handler of a process that takes part.

A fakeredis TIME stands still from the moment a process takes part. A real Redis keeps its own time, so there an
advance brings each waiting grace's deadline that much closer instead."""

import asyncio
import contextlib
import time
from functools import cached_property
from types import SimpleNamespace

from fakeredis import FakeRedis, FakeServer
from fakeredis.commands_mixins import server_mixin
from redis import Redis

from hopin.signaling import call_store
from hopin.signaling.call_store import Commit, HostGraceStarted
from hopin.signaling.frames import PeerId
from tests.support.call_state import LEASE_LASTS, call_store_over

END_CAP_SECONDS = 20
# As many as the production serving loop claims at once.
CLAIMS_AT_ONCE = 8


class RedisClock:
    """The clock of one Redis server. The processes `take_part` to have their due graces ended as it moves; one that
    stops, dies or serves its own loop `leaves`."""

    def __init__(self, server, monkeypatch):
        self._server = server
        self._monkeypatch = monkeypatch
        self._now_ms = None
        # Keyed for leaving, ordered so the first to take part ends a due grace.
        self._processes = {}
        self._graces = None

    def take_part(self, handler):
        self.steer()
        self._graces = handler.calls.store.graces
        self._processes[handler] = None

    def leave(self, handler):
        self._processes.pop(handler, None)

    def steer(self):
        """Stop fakeredis's TIME where it is; only `pass_seconds` and `step_back` move it from here. A process started
        from here on holds a lease that no advance of a test outlives."""
        if self._now_ms is None and isinstance(self._server, FakeServer):
            self._now_ms = round(time.time() * 1000)
            steered = SimpleNamespace(time=lambda: self._now_ms / 1000)
            self._monkeypatch.setattr(server_mixin, "time", steered)
            self._monkeypatch.setattr(call_store, "CALL_LEASE_LASTS_SECONDS", LEASE_LASTS.total_seconds())

    def step_back(self, seconds):
        """Set the wall clock of a fakeredis back."""
        self._now_ms -= round(seconds * 1000)

    async def pass_seconds(self, seconds):
        if self._now_ms is not None:
            self._now_ms += round(seconds * 1000)
        elif self._graces is not None:
            await self._bring_closer(round(seconds * 1000))

    def seconds_to_next_grace(self):
        """How long until a steered grace is due or its claim runs out, or None when no process is here to end it."""
        if self._now_ms is None or not self._processes:
            return None
        peek = self._peek()
        keys = self._graces.keys
        times = [score for name in (keys.due, keys.claimed) for _, score in peek.zrange(name, 0, 0, withscores=True)]
        return max(0.0, (min(times) - self._now_ms) / 1000) if times else None

    async def end_due_graces(self):
        """Claim and end, as the serving loop does, every grace that is due or whose claim ran out, and return once
        every end has told and closed its seats. An end that fails keeps its claim until that runs out."""
        async with asyncio.timeout(END_CAP_SECONDS):
            while self._processes and self._is_claimable():
                handler = next(iter(self._processes))
                graces = handler.calls.store.graces
                for due in await graces.claim_due(limit=CLAIMS_AT_ONCE):
                    # The end logs its own failure.
                    with contextlib.suppress(Exception):
                        await handler.routing.end_due_grace(due)
                        await graces.done(due)
                await asyncio.sleep(0)
            for process in self._processes:
                await process.routing.finish_grace_ends()

    def _is_claimable(self):
        peek = self._peek()
        seconds, microseconds = peek.time()
        now_ms = seconds * 1000 + microseconds // 1000
        keys = self._graces.keys
        return any(peek.zrangebyscore(name, "-inf", now_ms) for name in (keys.due, keys.claimed))

    @cached_property
    def _own_store(self):
        """A process of the clock's own, which moves the deadlines of a real Redis."""
        return call_store_over(self._server)

    async def _bring_closer(self, passed_ms):
        store = self._own_store
        for member in self._peek().zrange(self._graces.keys.due, 0, -1):
            room = await store.find_room(member.decode())
            grace = room.grace
            sooner = HostGraceStarted(room.room_id, PeerId(grace.host_peer_id), grace.deadline_ms - passed_ms)
            await store.commit(Commit(edits=(sooner,)))

    def _peek(self):
        """A client of the server's state that no event loop binds."""
        if isinstance(self._server, FakeServer):
            return FakeRedis(server=self._server)
        return Redis.from_url(self._server)
