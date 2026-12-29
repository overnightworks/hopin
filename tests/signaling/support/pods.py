"""Processes of one deployment in one test: each with its own lease, owner of calls and pod of one wake bus, over one
Redis."""

import asyncio
import contextlib

from tandem import StoreError
from tandem.testing import FakeWakeBus

from hopin.signaling.call_owner import CallOwner
from hopin.signaling.handler import SignalingHandler
from hopin.signaling.scheduler import InMemoryDeadlines
from tests.signaling.support.browsers import Link, clear_sent
from tests.stores.support.call_redis import CALL_KEY_PATTERN
from tests.support.call_state import process_over, redis_client
from tests.support.signaling_fakes import SocketAccountResolver

WAIT_SECONDS = 20


class Pod:
    """A process of the deployment: its handler, the sockets it serves and its owner of calls. A process takes part in
    the Redis clock, when the test gives one, until it dies or serves its own loops."""

    def __init__(self, server, scheduler, bus, *features, redis_clock=None):
        self.scheduler = scheduler
        self.redis_clock = redis_clock
        self.wakes = bus.pod()
        self.resolver = SocketAccountResolver()
        self.process = process_over(server, wakes=self.wakes)
        self.handler = SignalingHandler(
            self.process.store, self.resolver, scheduler, InMemoryDeadlines(scheduler), features
        )
        self.owner = CallOwner(self.handler, self.process.lease)
        self.link = Link(self.handler)
        if redis_clock is not None:
            redis_clock.take_part(self.handler)

    def leave_the_clock(self):
        """Its graces are its own loop's to end, or nobody's."""
        if self.redis_clock is not None:
            self.redis_clock.leave(self.handler)

    @property
    def generation(self):
        return self.process.lease.generation

    @property
    def seats(self):
        return self.handler.calls.seats

    async def die(self):
        """The lease ends as a killed process's lapses; its sockets are no more."""
        self.leave_the_clock()
        leases = self.process.lease.leases
        await leases.end(self.process.lease.holder, self.generation)


def wake_bus():
    return FakeWakeBus()


async def pods_over(redis_server, first_scheduler, second_scheduler, bus, *, first=(), second=(), redis_clock=None):
    """Two processes over the server, each carrying the call features given for it."""
    pair = (
        Pod(redis_server, first_scheduler, bus, *first, redis_clock=redis_clock),
        Pod(redis_server, second_scheduler, bus, *second, redis_clock=redis_clock),
    )
    yield pair
    for pod in pair:
        await pod.link.close_all()


async def pod_pair(redis_server, scheduler, redis_clock, bus):
    async for pair in pods_over(redis_server, scheduler, scheduler, bus, redis_clock=redis_clock):
        yield pair


@contextlib.asynccontextmanager
async def serving(pod):
    """The pod serving as its app's lifespan runs it, from the moment it follows the wake channel to its stop."""
    pod.leave_the_clock()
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


def frames_of(browser, frame_type):
    return [frame for socket in browser.sockets for frame in socket.sent if frame["type"] == frame_type]


async def heard(pod, browser):
    """Write the browser everything logged for its seat, as the wake of its process does."""
    await pod.handler.calls.seat_wakes.deliver(browser.peer_id)


def refuse_lease(pod, monkeypatch):
    """From here on Redis answers no hold of the pod's lease."""

    def kept_refused(holder, *, every):
        raise StoreError("redis does not answer")

    monkeypatch.setattr(pod.process.lease.leases, "kept", kept_refused)


def after(owner, monkeypatch, name):
    """The event that is set whenever the owner's `name` has run, which it does for its loops and for a stop."""
    ran = asyncio.Event()
    original = getattr(owner, name)

    async def noting(*arguments):
        await original(*arguments)
        ran.set()

    monkeypatch.setattr(owner, name, noting)
    return ran


async def seated_apart(pods, *beside_the_host, guest="guest"):
    """The host and the guests named beside it on the first process, and one guest on the second."""
    here, there = pods
    host = await here.link.join("host")
    guests = [await here.link.join(name, host.room_id) for name in beside_the_host]
    guests.append(await there.link.join(guest, host.room_id))
    clear_sent(host, *guests)
    return host, *guests


async def keys_of_generation(server, generation):
    return [key for key in await redis_client(server).keys(CALL_KEY_PATTERN) if generation.encode() in key]
