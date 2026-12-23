"""A speech service's Realtime transcription endpoint on a loopback port: it records each session's headers and client
events, says what a test scripts, and refuses an upgrade when a test asks it to."""

import logging
import queue
import socket
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from speech_client.realtime_wire import (
    ErrorEvent,
    SessionCreated,
    SpeechStarted,
    SpeechStopped,
    SpeechSustained,
    TranscriptCompleted,
    TranscriptDelta,
    TranscriptionSession,
    error_event,
)
from speech_client.wire import REALTIME_PATH, RefusalCode, refusal
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State
from websockets.sync.server import ServerConnection, serve

from tests.support.arrivals import Arrivals

if TYPE_CHECKING:
    from collections.abc import Iterator
    from http import HTTPStatus

    from speech_client.realtime_wire import ServerEvent
    from websockets.http11 import Request, Response
    from websockets.sync.server import Server

LOCALHOST = "127.0.0.1"
WAIT_SECONDS = 10
PEEK_BYTES = 65536
UPGRADE_HEADER = b"upgrade: websocket"
POLL_SECONDS = 0.02
ITEM = "item_one"
LASTING_VOICE_MS = 400
_QUIET = logging.getLogger("fake_speech")
_QUIET.setLevel(logging.CRITICAL)
AUDIO_APPEND_TYPE = "input_audio_buffer.append"
DROPPED = -1


@dataclass(frozen=True)
class Refusal:
    """An upgrade the service answers over HTTP instead of opening a session."""

    status: HTTPStatus
    body: str = ""
    headers: tuple[tuple[str, str], ...] = ()


def _set_event() -> threading.Event:
    event = threading.Event()
    event.set()
    return event


class _HoldingConnection(ServerConnection):
    """A connection whose answer to a close of the app's waits while its session holds the close reply."""

    def __init__(self, *args, **kwargs) -> None:
        # The receive thread starts inside the base constructor, so a close may arrive before the handler runs.
        self.close_reply_open = _set_event()
        self.close_reply_waits = threading.Event()
        super().__init__(*args, **kwargs)

    def send_data(self) -> None:
        if self.protocol.state is State.CLOSING:
            self.close_reply_waits.set()
            assert self.close_reply_open.wait(WAIT_SECONDS), "a close reply was held for good"
        super().send_data()


@dataclass
class Session:
    """One Realtime connection as the service saw it: what the app sent and when it ended."""

    headers: dict[str, str]
    client_messages: list[str] = field(default_factory=list)
    closed: threading.Event = field(default_factory=threading.Event)
    _outgoing: queue.Queue[str | int | None] = field(default_factory=queue.Queue)
    close_reply_open: threading.Event = field(default_factory=_set_event)
    close_reply_waits: threading.Event = field(default_factory=threading.Event)
    _arrived: threading.Condition = field(default_factory=threading.Condition)

    def say(self, event: ServerEvent) -> None:
        """Send the app a server event."""
        self._outgoing.put(event.model_dump_json())

    def hang_up(self) -> None:
        """End the connection from the service's side, in order."""
        self._outgoing.put(None)

    def drop(self) -> None:
        """End the connection from the service's side with no close handshake, as a reset does."""
        self._outgoing.put(DROPPED)

    def hold_close_reply(self) -> None:
        """Answer no close of the app's until `release_close_reply`, so the app's session stays open from its side."""
        self.close_reply_open.clear()

    def wait_for_held_close_reply(self) -> None:
        """Block until the app has closed its session and the held reply waits."""
        assert self.close_reply_waits.wait(WAIT_SECONDS), "the app closed no session"

    def release_close_reply(self) -> None:
        self.close_reply_open.set()

    def next_outgoing(self) -> str | int | None:
        """The next thing to send the app, `None` for the hang-up; `queue.Empty` when nothing waits."""
        return self._outgoing.get_nowait()

    def audio_appends(self) -> int:
        with self._arrived:
            return sum(AUDIO_APPEND_TYPE in message for message in self.client_messages)

    def wait_for_audio(self, appends: int) -> None:
        """Block until the service has received at least `appends` audio frames."""
        with self._arrived:
            assert self._arrived.wait_for(
                lambda: sum(AUDIO_APPEND_TYPE in message for message in self.client_messages) >= appends,
                WAIT_SECONDS,
            ), f"the service received fewer than {appends} audio frames"

    def app_has_spoken(self) -> bool:
        """Whether the app has sent its session update, the first thing it says once the connection is open."""
        with self._arrived:
            return bool(self.client_messages)

    def wait_until_closed(self) -> None:
        assert self.closed.wait(WAIT_SECONDS), "the connection to the service stayed open"

    def received(self, message: str) -> None:
        with self._arrived:
            self.client_messages.append(message)
            self._arrived.notify_all()


def a_voice_that_lasts(*, item_id: str = ITEM, started_ms: int = 0) -> Iterator[ServerEvent]:
    """The events of a person's voice from its start to the moment it has lasted the service's bound, which an item that
    ends sooner never gets (`a_sentence` sends only its start)."""
    yield SpeechStarted(item_id=item_id, audio_start_ms=started_ms)
    yield SpeechSustained(item_id=item_id, audio_end_ms=started_ms + LASTING_VOICE_MS)


def a_sentence(
    text: str,
    *,
    started_ms: int | None = 0,
    stopped_ms: int | None = 900,
    item_id: str = ITEM,
    traceparent: str | None = None,
) -> Iterator[ServerEvent]:
    """The events of one finished item that ended before its voice lasted the bound, the way the service sends them: its
    speech's bounds, a delta, the transcript, which carries the turn's `traceparent` when the service sends one."""
    if started_ms is not None:
        yield SpeechStarted(item_id=item_id, audio_start_ms=started_ms)
    if stopped_ms is not None:
        yield SpeechStopped(item_id=item_id, audio_end_ms=stopped_ms)
    yield TranscriptDelta(item_id=item_id, delta=text)
    yield completed(text, item_id=item_id, traceparent=traceparent)


def completed(text: str, *, item_id: str = ITEM, traceparent: str | None = None) -> TranscriptCompleted:
    return TranscriptCompleted.model_validate(
        {
            "item_id": item_id,
            "transcript": text,
            "usage": {"seconds": 1.0},
            "languages": [{"code": "de"}],
            "traceparent": traceparent,
        }
    )


def failing(code: RefusalCode) -> ErrorEvent:
    return error_event(code)


def _pipe(source: socket.socket, sink: socket.socket) -> None:
    """Copy what `source` sends to `sink` until `source` ends."""
    try:
        while chunk := source.recv(PEEK_BYTES):
            sink.sendall(chunk)
        sink.shutdown(socket.SHUT_WR)
    except OSError:
        pass


class _Front:
    """One port in front of the Realtime server and an HTTP origin, as the speech service has one origin for both: a
    connection that asks to upgrade to a WebSocket goes to the Realtime server, any other to the origin."""

    def __init__(self, realtime_port: int, http_port: int) -> None:
        self._ports = (realtime_port, http_port)
        self._listener = socket.create_server((LOCALHOST, 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._forward, args=(client,), daemon=True).start()

    def _forward(self, client: socket.socket) -> None:
        head = b""
        while b"\r\n\r\n" not in head:
            head = client.recv(PEEK_BYTES, socket.MSG_PEEK)
            if not head:
                client.close()
                return
        realtime, http = self._ports
        upstream = socket.create_connection((LOCALHOST, realtime if UPGRADE_HEADER in head.lower() else http))
        threading.Thread(target=_pipe, args=(upstream, client), daemon=True).start()
        _pipe(client, upstream)


class FakeSpeech:
    """The service: `sessions` fills as the app connects; `refusal` answers the next upgrades over HTTP, and while
    `opening` is clear an upgrade waits, so the app holds the sound it is sent; with `hangs_up` set, an upgrade gets no
    answer: the connection is closed on it. With the loopback port of an HTTP
    origin that speaks (its health and its sounds), the service's one origin serves both."""

    def __init__(self, speaking_port: int | None = None) -> None:
        self.sessions = Arrivals[Session](WAIT_SECONDS)
        self._speaking_port = speaking_port
        self._front: _Front | None = None
        self.refusal: Refusal | None = None
        self.hangs_up = False
        self.opening = threading.Event()
        self.opening.set()
        self.upgrade_held = threading.Event()
        self._server: Server | None = None

    @property
    def origin(self) -> str:
        assert self._server is not None
        port = self._server.socket.getsockname()[1] if self._front is None else self._front.port
        return f"http://{LOCALHOST}:{port}"

    def start(self) -> None:
        self._server = serve(
            self._converse,
            LOCALHOST,
            0,
            process_request=self._maybe_refuse,
            logger=_QUIET,
            create_connection=_HoldingConnection,
        )
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        if self._speaking_port is not None:
            self._front = _Front(self._server.socket.getsockname()[1], self._speaking_port)

    def stop(self) -> None:
        assert self._server is not None
        if self._front is not None:
            self._front.close()
        self._server.shutdown()

    def _maybe_refuse(self, connection: ServerConnection, request: Request) -> Response | None:
        assert request.path.startswith(REALTIME_PATH)
        if not self.opening.is_set():
            self.upgrade_held.set()
        assert self.opening.wait(WAIT_SECONDS), "an upgrade was held for good"
        if self.hangs_up:
            connection.socket.close()
            return None
        if self.refusal is None:
            return None
        response = connection.respond(self.refusal.status, self.refusal.body)
        for name, value in self.refusal.headers:
            response.headers[name] = value
        return response

    def _converse(self, connection: ServerConnection) -> None:
        session = Session(dict(connection.request.headers.items()))
        assert isinstance(connection, _HoldingConnection)
        connection.close_reply_waits = session.close_reply_waits
        connection.close_reply_open = session.close_reply_open
        self.sessions.arrive(session)
        try:
            connection.send(SessionCreated(session=TranscriptionSession(type="transcription")).model_dump_json())
            self._serve(connection, session)
        except ConnectionClosed:
            pass
        finally:
            session.closed.set()

    @staticmethod
    def _serve(connection: ServerConnection, session: Session) -> None:
        while True:
            # The service answers only an app that has sent its session update; an event or a close sent before it
            # makes the app's update fail on a connection that is already shut.
            while session.app_has_spoken():
                try:
                    outgoing = session.next_outgoing()
                except queue.Empty:
                    break
                if outgoing is None:
                    connection.close()
                    return
                if outgoing == DROPPED:
                    connection.socket.close()
                    return
                connection.send(outgoing)
            try:
                message = connection.recv(timeout=POLL_SECONDS)
            except TimeoutError:
                continue
            session.received(message if isinstance(message, str) else message.decode())


def refused_with(code: RefusalCode, *, headers: tuple[tuple[str, str], ...] = ()) -> Refusal:
    """The service's refusal of `code`, with the status and body the wire gives it."""
    wired = refusal(code)
    return Refusal(wired.status, wired.model_dump_json(), headers)


@contextmanager
def running_fake_speech() -> Iterator[FakeSpeech]:
    """A fake speech service on a loopback port, stopped on exit."""
    service = FakeSpeech()
    service.start()
    try:
        yield service
    finally:
        service.stop()
