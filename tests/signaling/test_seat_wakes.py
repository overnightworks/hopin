"""The wakes a commit publishes for the seats other processes serve, and what a woken process does with one."""

import asyncio
from datetime import timedelta

import pytest
import pytest_asyncio
from logline.testing import captured
from tandem import StoreError

from hopin.config.constants import SESSION_RECHECK_SECONDS, SignalType
from hopin.signaling.call_store import RoomLockSet
from tests.signaling.support.browsers import HeldWrite, clear_sent, note_for, notes_heard
from tests.signaling.support.pods import WAIT_SECONDS, Pod, happened, serving, types_heard, wake_bus
from tests.support.call_state import editing
from tests.support.signaling_fakes import CommitGate

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MARK = "heard-up-to-here"

bus = pytest.fixture(wake_bus, name="bus")


@pytest_asyncio.fixture
async def pods(redis_server, scheduler, bus):
    pair = (Pod(redis_server, scheduler, bus), Pod(redis_server, scheduler, bus))
    yield pair
    for pod in pair:
        await pod.link.close_all()


@pytest_asyncio.fixture
async def published(bus):
    """What is published on the bus: each call answers the addresses since the one before it."""
    listener = bus.pod()
    wakes = asyncio.Queue()

    async def addresses():
        await listener.publish(MARK)
        heard = []
        async with asyncio.timeout(WAIT_SECONDS):
            while (address := (await wakes.get()).address) != MARK:
                heard.append(address)
        return heard

    async with listener.following(
        on_resync=lambda: None,
        on_wake=wakes.put_nowait,
        on_failed=wakes.put_nowait,
        ready_within=timedelta(seconds=WAIT_SECONDS),
    ):
        yield addresses


async def host_here_guests_there(pods, *guest_names):
    """A call whose host sits on the first process and whose guests sit on the second."""
    here, there = pods
    host = await here.link.join("host")
    guests = [await there.link.join(name, host.room_id) for name in guest_names]
    clear_sent(host, *guests)
    return host, *guests


async def lock(pod, host):
    await pod.handler.routing.set_locked(host.peer_id, locked=True)


def locked_heard(browser):
    return types_heard(browser).count(SignalType.ROOM_LOCKED.value)


class TestPublishing:
    async def test_call_512_a_commit_wakes_by_peer_id_each_seat_whose_socket_is_not_held(self, pods, published):
        here, _ = pods
        host, guest = await host_here_guests_there(pods, "guest")
        await published()

        await lock(here, host)

        assert await published() == [guest.peer_id]
        assert locked_heard(host) == 1

    async def test_call_512_a_leave_of_a_seat_held_elsewhere_wakes_it(self, pods, published):
        here, _ = pods
        host, guest = await host_here_guests_there(pods, "guest")
        await published()

        await here.handler.routing.handle_disconnect(guest.peer_id, None)

        assert await published() == [guest.peer_id]
        assert types_heard(host)[-1] == SignalType.PARTICIPANT_LEFT.value

    async def test_call_512_the_room_commits_again_while_a_publish_is_held(self, pods, monkeypatch):
        here, _ = pods
        host, _ = await host_here_guests_there(pods, "guest")
        held = here.wakes.hold_publishes()
        publishing = asyncio.Event()
        publish = here.wakes.publish

        async def noting(address):
            publishing.set()
            await publish(address)

        monkeypatch.setattr(here.wakes, "publish", noting)
        unlocking = asyncio.create_task(here.handler.routing.set_locked(host.peer_id, locked=False))
        await happened(publishing)
        gate = CommitGate(here.process.store, monkeypatch, editing(RoomLockSet), answered=True)

        locking = asyncio.create_task(lock(here, host))
        await gate.until_held(1)
        gate.open()

        assert (await here.process.store.get_room(host.room_id)).locked
        held.release()
        await asyncio.gather(unlocking, locking)

    async def test_call_512_a_seat_elsewhere_is_woken_while_a_local_seat_is_being_written(self, pods, published):
        here, _ = pods
        host, guest = await host_here_guests_there(pods, "guest")
        await published()
        write = HeldWrite(host.socket)

        locking = asyncio.create_task(lock(here, host))
        await write.reached()
        woken_meanwhile = await published()
        write.release.set()
        await locking

        assert woken_meanwhile == [guest.peer_id]

    async def test_call_512_the_publishes_of_one_commit_run_together_and_precede_the_local_write(
        self, pods, monkeypatch
    ):
        here, _ = pods
        host, _, _ = await host_here_guests_there(pods, "first", "second")
        under_way = asyncio.Barrier(2)
        publish = here.wakes.publish
        host_had_read = []

        async def publish_with_the_other(address):
            async with asyncio.timeout(WAIT_SECONDS):
                await under_way.wait()
            host_had_read.append(locked_heard(host))
            await publish(address)

        monkeypatch.setattr(here.wakes, "publish", publish_with_the_other)

        await lock(here, host)

        assert (host_had_read, locked_heard(host)) == ([0, 0], 1)

    async def test_call_515_a_failed_publish_leaves_the_commit_standing_and_the_other_seat_woken(self, pods, published):
        here, there = pods
        host, first, second = await host_here_guests_there(pods, "first", "second")
        await published()
        here.wakes.fail_publishes(StoreError("the publish failed", outage=True))

        with captured("hopin") as logs:
            await lock(here, host)

        assert await published() == [second.peer_id]
        assert (await here.process.store.get_room(host.room_id)).locked
        assert (host.socket.closed_with, locked_heard(host)) == (None, 1)
        [failure] = [line for line in logs.all() if line["event"] == "seat_wake.failed"]
        assert failure["count"] == 1
        assert not {first.peer_id, second.peer_id} & {str(value) for value in failure.values()}
        async with serving(there):
            await first.socket.wait_until(lambda: locked_heard(first) == 1)

    async def test_an_error_that_is_no_outage_of_the_store_is_raised_once_the_local_seats_are_written(
        self, pods, monkeypatch
    ):
        here, _ = pods
        host, _ = await host_here_guests_there(pods, "guest")

        async def broken(_address):
            raise RuntimeError("the channel broke")

        monkeypatch.setattr(here.wakes, "publish", broken)

        with pytest.raises(RuntimeError, match="the channel broke"):
            await lock(here, host)

        assert locked_heard(host) == 1


class TestAWake:
    async def test_call_512_it_writes_a_held_seat_s_log_once_and_nothing_for_a_seat_not_held(self, pods):
        here, there = pods
        host, guest = await host_here_guests_there(pods, "guest")

        with captured("hopin") as logs:
            async with serving(there):
                await host.say(note_for(guest, "first"))
                await guest.socket.wait_until(lambda: notes_heard(guest) == ["first"])
                await here.wakes.publish(guest.peer_id)
                await here.wakes.publish(guest.peer_id)
                await here.wakes.publish(host.peer_id)
                await host.say(note_for(guest, "second"))
                await guest.socket.wait_until(lambda: "second" in notes_heard(guest))

        assert notes_heard(guest) == ["first", "second"]
        assert [line["event"] for line in logs.all() if line["level"] == "error"] == []

    async def test_call_515_a_delivery_that_fails_is_logged_and_the_next_tick_writes_the_frame(
        self, pods, scheduler, monkeypatch
    ):
        _, there = pods
        host, guest = await host_here_guests_there(pods, "guest")
        store = there.process.store
        read_log = store.read_log
        failed = asyncio.Event()

        async def failing_once(peer_id, after_seq):
            if not failed.is_set():
                failed.set()
                raise RuntimeError("the log could not be read")
            return await read_log(peer_id, after_seq)

        monkeypatch.setattr(store, "read_log", failing_once)

        with captured("hopin") as logs:
            async with serving(there):
                await host.say(note_for(guest, "missed"))
                await happened(failed)
                await scheduler.advance(SESSION_RECHECK_SECONDS)

                assert notes_heard(guest) == ["missed"]

        assert [line["event"] for line in logs.all() if line["level"] == "error"] == ["seat_wake.delivery_failed"]
