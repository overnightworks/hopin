import asyncio
from dataclasses import dataclass

from hopin.config.constants import ErrorReason, SignalType
from hopin.signaling.transition import Transition
from tests.support.browser_sockets import Sockets
from tests.support.signaling_fakes import PLACES_TOLD, FakeSocket, account_named, disconnect_frame, text_frame

SETTLE_TIMEOUT_SECONDS = 5

MISSING = object()


class Browser(Sockets):
    """One tab in a call: its sockets, the seat credentials it was handed and the frames it numbers."""

    def __init__(self, link, name):
        self.link = link
        self.name = name
        self.sockets = []
        self.peer_id = None
        self.room_id = None
        self.token = None
        self.sent_count = 0

    @property
    def received_seq(self):
        return max((frame["seq"] for socket in self.sockets for frame in socket.sent if "seq" in frame), default=0)

    def frames(self, *signal_types):
        wanted = {signal_type.value for signal_type in signal_types}
        return [frame for socket in self.sockets for frame in socket.sent if frame["type"] in wanted]

    def take_credentials(self, frame):
        self.peer_id, self.token = frame["participant_id"], frame["resume_token"]

    async def say(self, data):
        self.sent_count += 1
        await self.send_raw({**data, "seq": self.sent_count})

    async def send_raw(self, data):
        self.socket.push(text_frame(data))
        await self.link.settle(self.socket)

    async def drop(self, code=1006):
        self.socket.push(disconnect_frame(code))
        await self.link.tasks[self.socket]

    def resume_frame(self, **overrides):
        frame = {
            "type": SignalType.RESUME.value,
            "participant_id": self.peer_id,
            "token": self.token,
            "last_seq": self.received_seq,
            "sent_floor": 0,
            **overrides,
        }
        return {key: value for key, value in frame.items() if value is not MISSING}

    async def resume(self, account=None, **overrides):
        self.sockets.append(await self.link.open(account or account_named(self.name)))
        await self.send_raw(self.resume_frame(**overrides))
        return self.socket

    async def accept_resumption(self):
        [resumed] = self.frames(SignalType.RESUMED)[-1:]
        self.token = resumed["resume_token"]


async def connect(link, name):
    """A browser whose socket is open but has not joined a room."""
    browser = Browser(link, name)
    browser.sockets.append(await link.open(account_named(name)))
    return browser


class Link:
    """Runs sockets through the handler as tasks, as the web server would."""

    def __init__(self, handler):
        self.handler = handler
        self.tasks = {}

    async def open(self, account, **socket_options):
        socket = FakeSocket([], account=account, **socket_options)
        self.tasks[socket] = asyncio.create_task(self.handler.handle_websocket(socket))
        await self.settle(socket)
        return socket

    async def settle(self, socket):
        task = self.tasks[socket]
        idle = asyncio.ensure_future(socket.idle.wait())
        done, _ = await asyncio.wait({idle, task}, timeout=SETTLE_TIMEOUT_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        idle.cancel()
        if task in done:
            task.result()
        else:
            assert idle in done, "the handler neither went idle nor finished"

    async def join(self, name, room_id=None):
        browser = Browser(self, name)
        browser.sockets.append(await self.open(account_named(name)))
        await browser.send_raw({"type": SignalType.JOIN.value, "room_id": room_id})
        first_reply = browser.sockets[0].sent[0]
        browser.room_id = first_reply.get("room_id", room_id)
        if "resume_token" in first_reply:
            browser.take_credentials(first_reply)
        return browser

    async def close_all(self):
        for socket, task in self.tasks.items():
            if not task.done():
                socket.push(disconnect_frame(1000))
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)


class Hold:
    """A point where the server waits until the test releases it; both waits fail on timeout."""

    def __init__(self):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self._holds = 0
        self._counted = asyncio.Condition()

    async def hold(self):
        async with self._counted:
            self._holds += 1
            self.entered.set()
            self._counted.notify_all()
        await asyncio.wait_for(self.release.wait(), timeout=SETTLE_TIMEOUT_SECONDS)

    async def reached(self, holds=1):
        """Wait until the server has been held `holds` times, a write that follows a held one counting too."""
        async with self._counted:
            await asyncio.wait_for(self._counted.wait_for(lambda: self._holds >= holds), timeout=SETTLE_TIMEOUT_SECONDS)


class HeldClose(Hold):
    """Holds the server right after it closes one socket, until the test releases it."""

    def __init__(self, socket):
        super().__init__()
        close = socket.close

        async def close_and_hold(code):
            await close(code)
            await self.hold()

        socket.close = close_and_hold


class HeldWrite(Hold):
    """Holds each write to one socket (only the first with `first_only`) until the test releases it."""

    def __init__(self, socket, *, first_only=False):
        super().__init__()
        send_text = socket.send_text
        held = False

        async def hold_and_send(text):
            nonlocal held
            if not (first_only and held):
                held = True
                await self.hold()
            await send_text(text)

        socket.send_text = hold_and_send


async def commit_places(link, room_id, *, take=(), release=()):
    """Commit a change that takes and frees agent places in the room, as a lapse's release does."""
    calls = link.handler.calls
    change = Transition()
    for agent_id, account in take:
        change.take_agent_place(agent_id, account)
    for agent_id in release:
        change.release_agent_place(agent_id)
    async with calls.action(room_id):
        await calls.commit_in_room(room_id, change)


async def host_and_guest(link):
    host = await link.join("host")
    guest = await link.join("guest", host.socket.sent[0]["room_id"])
    return host, guest


@dataclass
class HeldReplay:
    reached: asyncio.Event
    release: asyncio.Event


async def resume_holding_the_first_replayed_frame(link, browser):
    held = HeldReplay(reached=asyncio.Event(), release=asyncio.Event())
    socket = await link.open(account_named(browser.name))
    write = socket.send_text

    async def hold_replayed_frames(text):
        if socket.sent:
            held.reached.set()
            await held.release.wait()
        await write(text)

    socket.send_text = hold_replayed_frames
    browser.sockets.append(socket)
    socket.push(text_frame(browser.resume_frame()))
    return held


def places_told(browser):
    """The agents' accounts each `places_told` frame the browser was sent lists."""
    return [frame["accounts"] for socket in browser.sockets for frame in socket.sent if frame["type"] == PLACES_TOLD]


def note_for(browser, text):
    """A frame the call relays whole to one seat, so a test follows what that seat hears: an ICE candidate that is the
    text."""
    return {"type": SignalType.ICE_CANDIDATE.value, "target": browser.peer_id, "candidate": text}


def notes_heard(browser):
    """The texts of the notes the browser was sent, in order."""
    return [frame["candidate"] for frame in browser.frames(SignalType.ICE_CANDIDATE)]


async def fill_server_log(host, guest, frames):
    for index in range(frames):
        await host.say(note_for(guest, f"message {index}"))


def clear_sent(*browsers):
    """Forget what the browsers were sent so far, so a test judges only what follows its arrangement."""
    for browser in browsers:
        for socket in browser.sockets:
            socket.sent.clear()


async def seat_in_room(link, call_store, host, *guests):
    """The host and guests joined into one room by real joins, with the join chatter forgotten."""
    browsers = {host: await link.join(host)}
    room_id = browsers[host].sockets[0].sent[0]["room_id"]
    for guest in guests:
        browsers[guest] = await link.join(guest, room_id)
    clear_sent(*browsers.values())
    return (await call_store.get_room(room_id)), browsers


async def deliver(browser, message):
    """Hand the handler the browser's next frame: a string as typed, a dict numbered as a browser would."""
    if isinstance(message, str):
        browser.socket.push({"type": "websocket.receive", "text": message})
        await browser.link.settle(browser.socket)
    else:
        await browser.say(message)


def sent_frames(browser):
    """The frames the browser was sent, without the sequence numbers a test about content does not care for."""
    return [
        {key: value for key, value in frame.items() if key != "seq"}
        for socket in browser.sockets
        for frame in socket.sent
    ]


async def assert_refused_as_invalid_message(sender, bystander, frame, *further_bystanders):
    await deliver(sender, frame)

    assert [sent["reason"] for sent in sent_frames(sender)] == [ErrorReason.INVALID_MESSAGE.value]
    assert [seat.socket.sent for seat in (bystander, *further_bystanders)] == [[]] * (1 + len(further_bystanders))
