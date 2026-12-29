"""Processes of one deployment in one test: each with its own lease, owner of calls and pod of one wake bus, over one
Redis."""

import asyncio
import contextlib

from tandem.testing import FakeWakeBus

from hopin.signaling.call_owner import CallOwner
from hopin.signaling.handler import SignalingHandler
from hopin.signaling.scheduler import InMemoryDeadlines
from tests.signaling.support.browsers import Link
from tests.stores.support.call_redis import CALL_KEY_PATTERN
from tests.support.call_state import process_over, redis_client
from tests.support.signaling_fakes import SocketAccountResolver

WAIT_SECONDS = 20


class Pod:
    """A process of the deployment: its handler, the sockets it serves and its owner of calls."""

    def __init__(self, server, scheduler, bus, *features):
        self.scheduler = scheduler
        self.wakes = bus.pod()
        self.resolver = SocketAccountResolver()
        self.process = process_over(server, wakes=self.wakes)
        self.handler = SignalingHandler(
            self.process.store, self.resolver, scheduler, InMemoryDeadlines(scheduler), features
        )
        self.owner = CallOwner(self.handler, self.process.lease)
        self.link = Link(self.handler)

    @property
    def generation(self):
        return self.process.lease.generation

    @property
    def seats(self):
        return self.handler.calls.seats

    async def die(self):
        """The lease ends as a killed process's lapses; its sockets are no more."""
        leases = self.process.lease.leases
        await leases.end(self.process.lease.holder, self.generation)


def wake_bus():
    return FakeWakeBus()


async def pods_over(redis_server, first_scheduler, second_scheduler, bus, *, first=(), second=()):
    """Two processes over the server, each carrying the call features given for it."""
    pair = (
        Pod(redis_server, first_scheduler, bus, *first),
        Pod(redis_server, second_scheduler, bus, *second),
    )
    yield pair
    for pod in pair:
        await pod.link.close_all()


async def pod_pair(redis_server, scheduler, bus):
    async for pair in pods_over(redis_server, scheduler, scheduler, bus):
        yield pair


@contextlib.asynccontextmanager
async def serving(pod):
    """The pod serving as its app's lifespan runs it, from the moment it follows the wake channel to its stop."""
    following = asyncio.Event()
    seat_wakes = pod.handler.calls.seat_wakes
    on_resync = seat_wakes.on_resync

    def noting():
        on_resync()
        following.set()

    seat_wakes.on_resync = noting
    async with pod.owner.serving():
        await happened(following)
        yield


async def happened(event):
    """Wait for what a loop of a serving owner brings about."""
    async with asyncio.timeout(WAIT_SECONDS):
        await event.wait()


def types_heard(browser):
    return [frame["type"] for socket in browser.sockets for frame in socket.sent]


async def keys_of_generation(server, generation):
    return [key for key in await redis_client(server).keys(CALL_KEY_PATTERN) if generation.encode() in key]
