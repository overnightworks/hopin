"""The video service on a loopback port, and the TURN provider its sessions are handed a credential from, on
`video_client`'s types: `GET /health`, the session upgrade of WIRE-2 to WIRE-7 and the viewer calls of WIRE-9 and
WIRE-20, all on one port. It records each session's headers and client messages, text and sound, and each viewer call,
holds a session's sentences to the service's rules (WIRE-5, WIRE-6), says what a test scripts, and refuses an upgrade or
a viewer call or holds one back when a test asks it to.
"""

import json
import logging
import queue
import socket
import socketserver
import threading
from dataclasses import dataclass, field
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from video_client.session_wire import (
    BYTES_PER_SAMPLE,
    ClientEventError,
    OutputAudioBufferCleared,
    OutputAudioBufferStarted,
    OutputAudioBufferStopped,
    SentenceEnd,
    SentenceStart,
    SessionCreated,
    SessionInfo,
    SessionUpdate,
    SessionUpdated,
    error_event,
    parse_client_event,
)
from video_client.wire import (
    HEALTH_PATH,
    LOCATION_HEADER,
    LOOK_PARAM,
    REFUSAL_STATUS,
    SDP_CONTENT_TYPE,
    SESSIONS_PATH,
    Health,
    LookHealth,
    ProviderHealth,
    RefusalCode,
    SessionsHealth,
    Verb,
    VideoFormat,
    refusal,
    viewer_path,
)
from websockets.exceptions import ConnectionClosed
from websockets.frames import CloseCode
from websockets.protocol import State
from websockets.sync.server import ServerConnection, serve

from tests.support.arrivals import Arrivals

if TYPE_CHECKING:
    from collections.abc import Mapping

    from video_client.session_wire import ServerEvent
    from websockets.http11 import Request, Response
    from websockets.sync.server import Server

LOCALHOST = "127.0.0.1"
WAIT_SECONDS = 10
POLL_SECONDS = 0.02
PICTURE = VideoFormat(width=256, height=256, frame_rate=25)
# The SDP answer the service gives a viewer it made; its last line marks it, so a test finds it wherever it travels.
ANSWER_SDP = b"v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\na=answer-marker\r\n"
_QUIET = logging.getLogger("fake_video")
_QUIET.setLevel(logging.CRITICAL)


@dataclass(frozen=True)
class Refusal:
    """An upgrade the service answers over HTTP instead of opening a session."""

    status: HTTPStatus
    body: str


def refused_with(code: RefusalCode) -> Refusal:
    """The service's refusal of `code`, with the status and body the wire gives it."""
    return Refusal(HTTPStatus(REFUSAL_STATUS[code]), refusal(code).model_dump_json())


@dataclass(frozen=True)
class Reply:
    """What the service answers a viewer call with instead of its own answer; `unsent_bytes` claims more body than it
    sends, which cuts the answer off."""

    status: HTTPStatus
    body: bytes = b""
    content_type: str = "application/json"
    location: str | None = None
    unsent_bytes: int = 0


def refused_reply(code: RefusalCode) -> Reply:
    """The service's refusal of `code` as the answer to a viewer call."""
    return Reply(HTTPStatus(REFUSAL_STATUS[code]), refusal(code).model_dump_json().encode())


@dataclass
class ViewerOfferReceived:
    """One offer as the service saw it, and the viewer it names when it grants one."""

    session_id: str
    viewer_id: str
    offer: bytes
    headers: dict[str, str] = field(repr=False)


@dataclass
class ViewerEndReceived:
    """One end of a viewer as the service saw it."""

    session_id: str
    viewer_id: str
    headers: dict[str, str] = field(repr=False)


class _ViewerCalls(BaseHTTPRequestHandler):
    """The viewer calls of one connection, which the client closes after its one request."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None:
        pass

    def do_POST(self) -> None:
        self.close_connection = True
        offer = self.rfile.read(int(self.headers["Content-Length"]))
        session_id = self.path.split("/")[3]
        self.server.fake.answer_offer(self, session_id, offer)

    def do_DELETE(self) -> None:
        self.close_connection = True
        _, _, _, session_id, _, viewer_id = self.path.split("/")
        self.server.fake.answer_end(self, session_id, viewer_id)

    def reply(self, reply: Reply) -> None:
        self.send_response_only(reply.status)
        self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body) + reply.unsent_bytes))
        if reply.location is not None:
            self.send_header(LOCATION_HEADER, reply.location)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(reply.body)


class _Accept(socketserver.BaseRequestHandler):
    """One connection to the service's port: a viewer call, or the WebSocket server's health read and upgrade."""

    def handle(self) -> None:
        if self.request.recv(4, socket.MSG_PEEK | socket.MSG_WAITALL) in (b"POST", b"DELE"):
            _ViewerCalls(self.request, self.client_address, self.server)
        else:
            self.server.websockets.handler(self.request, self.client_address)


class _Port(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, fake: FakeVideo, websockets: Server) -> None:
        super().__init__((LOCALHOST, 0), _Accept)
        self.fake = fake
        self.websockets = websockets


class _SessionEndedError(Exception):
    """A client message the service ends the session for, with the code of its `error` event."""

    def __init__(self, code: RefusalCode) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class _Queued:
    rate: int
    samples: int = 0
    # The samples whose frames have not left.
    waiting: int = 0
    # Whether the service said that the first frame left.
    started: bool = False


class _Sentences:
    """The sentences queued on one session, the open one among them, under the service's rules (WIRE-5, WIRE-6). With
    `says_started` it names, as the service does, each sentence whose first frame is due to leave: once sound of it
    arrived and the sentences before it have played."""

    def __init__(self, limit_seconds: float, says_started: bool) -> None:
        self._limit_seconds = limit_seconds
        self._says_started = says_started
        self._queued: dict[str, _Queued] = {}
        self._open: str | None = None
        self._lock = threading.Lock()

    def take(self, message: str | bytes) -> list[ServerEvent]:
        """What the service answers the client's message after `session.update` with."""
        with self._lock:
            if isinstance(message, bytes):
                self._sound(message)
                return self._starts_due()
            try:
                event = parse_client_event(message)
            except ClientEventError:
                raise _SessionEndedError(RefusalCode.INVALID_REQUEST) from None
            match event:
                case SentenceStart():
                    self._start(event)
                case SentenceEnd():
                    self._end(event)
                case SessionUpdate():
                    raise _SessionEndedError(RefusalCode.INVALID_REQUEST)
                case _:
                    return self._clear()
            return self._starts_due()

    def starts_due(self) -> list[OutputAudioBufferStarted]:
        with self._lock:
            return self._starts_due()

    def _starts_due(self) -> list[OutputAudioBufferStarted]:
        due = []
        for sentence, queued in self._queued.items():
            if not (self._says_started and queued.samples):
                break
            if not queued.started:
                queued.started = True
                due.append(OutputAudioBufferStarted(response_id=sentence))
            if queued.waiting or sentence == self._open:
                break
        return due

    def stop(self, sentence: str) -> int:
        """The sentence's last frame left: it is queued no longer; its whole audio in milliseconds."""
        with self._lock:
            queued = self._queued.pop(sentence)
            return round(queued.samples / queued.rate * 1000)

    def play(self, seconds: float) -> None:
        """The frames of `seconds` of the queued audio left, in the order the sentences were queued."""
        with self._lock:
            for queued in self._queued.values():
                left = min(queued.waiting, round(seconds * queued.rate))
                queued.waiting -= left
                seconds -= left / queued.rate

    def _start(self, event: SentenceStart) -> None:
        if self._open is not None or event.sentence in self._queued:
            raise _SessionEndedError(RefusalCode.INVALID_REQUEST)
        self._queued[event.sentence] = _Queued(event.format.rate)
        self._open = event.sentence

    def _sound(self, pcm: bytes) -> None:
        if self._open is None or len(pcm) % BYTES_PER_SAMPLE:
            raise _SessionEndedError(RefusalCode.INVALID_REQUEST)
        self._queued[self._open].samples += len(pcm) // BYTES_PER_SAMPLE
        self._queued[self._open].waiting += len(pcm) // BYTES_PER_SAMPLE
        if sum(queued.waiting / queued.rate for queued in self._queued.values()) > self._limit_seconds:
            raise _SessionEndedError(RefusalCode.TOO_LARGE)

    def _end(self, event: SentenceEnd) -> None:
        if self._open != event.sentence or not self._queued[event.sentence].samples:
            raise _SessionEndedError(RefusalCode.INVALID_REQUEST)
        self._open = None

    def _clear(self) -> list[ServerEvent]:
        dropped, self._queued, self._open = list(self._queued), {}, None
        return [OutputAudioBufferCleared(response_id=sentence, audio_end_ms=0) for sentence in dropped]


@dataclass
class _Settle:
    """Take every message that has arrived, then hear from the app that it has what was said to it before."""

    done: threading.Event = field(default_factory=threading.Event)


@dataclass
class Session:
    """One session as the service saw it: what the app sent and when it ended."""

    headers: dict[str, str] = field(repr=False)
    look: str
    transport: socket.socket = field(repr=False)
    sentences: _Sentences = field(repr=False)
    # Held by the connection's reading thread between two reads of the socket.
    reading: threading.Lock = field(repr=False)
    client_messages: list[str | bytes] = field(default_factory=list)
    refused_as: RefusalCode | None = None
    closed: threading.Event = field(default_factory=threading.Event)
    close_code: int | None = None
    _outgoing: queue.Queue[ServerEvent | str | bytes | _Settle | CloseCode] = field(default_factory=queue.Queue)
    _arrived: threading.Condition = field(default_factory=threading.Condition)

    def say(self, message: ServerEvent | str | bytes) -> None:
        """Send the app a server event, or a message as it is, which is no event when it is not one."""
        self._outgoing.put(message)

    def fail(self, code: RefusalCode) -> None:
        """Send the app an `error` event, as the service does before it closes a failed session."""
        self.say(error_event(code))

    def play_started(self, sentence: str) -> None:
        """Say that the sentence's first frame left."""
        self.say(OutputAudioBufferStarted(response_id=sentence))

    def play_stopped(self, sentence: str) -> None:
        """Say that the sentence's last frame left."""
        self.say(OutputAudioBufferStopped(response_id=sentence, audio_end_ms=self.sentences.stop(sentence)))
        self._say_starts_due()

    def play(self, seconds: float) -> None:
        """The frames of `seconds` of the queued audio leave."""
        self.sentences.play(seconds)
        self._say_starts_due()

    def _say_starts_due(self) -> None:
        for started in self.sentences.starts_due():
            self.say(started)

    def settle(self) -> None:
        """Wait until every message the app's connection had sent is in `client_messages`, and every event said before
        is at the app."""
        step = _Settle()
        self._outgoing.put(step)
        assert step.done.wait(WAIT_SECONDS), "the service did not settle"

    def stop_reading(self) -> None:
        """Read nothing more from the app until `read_again`, so what it sends fills its buffers."""
        self.reading.acquire()

    def read_again(self) -> None:
        self.reading.release()

    def drop(self) -> None:
        """Cut the connection from the service's side, with no closing handshake."""
        self.transport.shutdown(socket.SHUT_RDWR)

    def hang_up(self, code: CloseCode = CloseCode.NORMAL_CLOSURE) -> None:
        """End the connection from the service's side, in order, with `code`."""
        self._outgoing.put(code)

    def next_outgoing(self) -> ServerEvent | str | bytes | _Settle | CloseCode:
        """The next thing to send the app, the close code for the hang-up; `queue.Empty` when nothing waits."""
        return self._outgoing.get_nowait()

    def wait_until_closed(self) -> None:
        assert self.closed.wait(WAIT_SECONDS), "the connection to the service stayed open"

    def is_closed(self) -> bool:
        return self.closed.is_set()

    def received(self, message: str | bytes) -> None:
        with self._arrived:
            self.client_messages.append(message)
            self._arrived.notify_all()

    def wait_for_messages(self, number: int) -> list[str | bytes]:
        """The app's messages once `number` of them arrived, the `session.update` among them."""
        with self._arrived:
            assert self._arrived.wait_for(lambda: len(self.client_messages) >= number, WAIT_SECONDS), "too few came"
            return list(self.client_messages)

    def header(self, name: str) -> str:
        """The header the app upgraded with, however the app cased its name."""
        return next(value for header, value in self.headers.items() if header.lower() == name.lower())

    def wait_for_update(self) -> dict:
        """The `session.update` the app sent, once it has."""
        with self._arrived:
            assert self._arrived.wait_for(lambda: bool(self.client_messages), WAIT_SECONDS), "no update came"
            return json.loads(self.client_messages[0])


class _Connection(ServerConnection):
    """A connection that sends what follows the app's close frame only while `closing` is set, and sets
    `close_received` once that frame has arrived."""

    def __init__(
        self, closing: threading.Event, close_received: threading.Event, *arguments: Any, **options: Any
    ) -> None:
        self._closing = closing
        self._close_received = close_received
        super().__init__(*arguments, **options)

    def send_data(self) -> None:
        if self.protocol.state is State.CLOSING and self.protocol.close_rcvd is not None:
            self._close_received.set()
            assert self._closing.wait(WAIT_SECONDS), "a close was held for good"
        super().send_data()


class FakeVideo:
    """The service: `sessions` fills as the app upgrades; `health_status` answers `GET /health`; `refusal` answers the
    next upgrades over HTTP; a clear `health_open` or `opening` holds that answer back, a clear `closing` what follows
    the app's close frame (the answer to its close, or the end of the TCP connection after the service's hang-up), and
    `close_received` says that frame has arrived; with `updates` off the service never answers `session.update`, and
    otherwise it answers with `update_reply`. A session is named `session_id` when that is set and takes
    `max_queued_audio_seconds` of sound. With `says_started` it says on its own that a sentence's first frame left.

    `offers` and `ends` fill with the viewer calls. A clear `adding` or `ending` holds the answer to a POST or a DELETE
    back; `add_reply` and `end_reply` replace the service's own answer, which grants the viewer or ends it."""

    def __init__(self, looks: Mapping[str, bool]) -> None:
        self.looks = dict(looks)
        self.sessions = Arrivals[Session](WAIT_SECONDS)
        self.health_requests = 0
        self.upgrades = 0
        self.health_asked = threading.Event()
        self.upgrade_asked = threading.Event()
        self.health_status = HTTPStatus.OK
        self.refusal: Refusal | None = None
        self.updates = True
        self.update_reply: ServerEvent = SessionUpdated()
        self.health_open = threading.Event()
        self.health_open.set()
        self.opening = threading.Event()
        self.opening.set()
        self.closing = threading.Event()
        self.closing.set()
        self.close_received = threading.Event()
        self.session_id: str | None = None
        self.max_queued_audio_seconds = 2.0
        self.says_started = False
        self.offers = Arrivals[ViewerOfferReceived](WAIT_SECONDS)
        self.ends = Arrivals[ViewerEndReceived](WAIT_SECONDS)
        self.adding = threading.Event()
        self.adding.set()
        self.ending = threading.Event()
        self.ending.set()
        self.add_reply: Reply | None = None
        self.end_reply: Reply | None = None
        self._server: Server | None = None
        self._port: _Port | None = None

    @property
    def origin(self) -> str:
        assert self._port is not None
        return f"http://{LOCALHOST}:{self._port.server_address[1]}"

    def start(self) -> None:
        self._server = serve(
            self._converse,
            LOCALHOST,
            0,
            process_request=self._answer,
            logger=_QUIET,
            # A session that stops reading has taken the head of a large message, which must not end it.
            max_size=None,
            create_connection=partial(_Connection, self.closing, self.close_received),
        )
        self._port = _Port(self, self._server)
        # Connections come in on `_port`; serving its own socket, which nothing dials, is what lets `shutdown` return.
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        threading.Thread(target=self._port.serve_forever, args=(POLL_SECONDS,), daemon=True).start()

    def stop(self) -> None:
        assert self._server is not None
        self.adding.set()
        self.ending.set()
        self.stop_accepting()
        self._server.shutdown()

    def stop_accepting(self) -> None:
        """Take no further connection, so a call to the service finds nothing to connect to; the open ones stay."""
        assert self._port is not None
        self._port.shutdown()
        self._port.server_close()

    def answer_offer(self, call: _ViewerCalls, session_id: str, offer: bytes) -> None:
        viewer_id = f"service-viewer-{len(self.offers) + 1}"
        self.offers.arrive(ViewerOfferReceived(session_id, viewer_id, offer, dict(call.headers.items())))
        assert self.adding.wait(WAIT_SECONDS), "a viewer was held for good"
        granted = Reply(HTTPStatus.CREATED, ANSWER_SDP, SDP_CONTENT_TYPE, viewer_path(session_id, viewer_id))
        call.reply(self.add_reply or granted)

    def answer_end(self, call: _ViewerCalls, session_id: str, viewer_id: str) -> None:
        self.ends.arrive(ViewerEndReceived(session_id, viewer_id, dict(call.headers.items())))
        assert self.ending.wait(WAIT_SECONDS), "the end of a viewer was held for good"
        call.reply(self.end_reply or Reply(HTTPStatus.OK))

    def ended_viewers(self) -> list[str]:
        return [end.viewer_id for end in self.ends]

    def health(self) -> Health:
        return Health(
            ready=True,
            provider=ProviderHealth(name="fake", ready=True, plays=[Verb.SPEAK, Verb.CLEAR], video=PICTURE),
            looks={name: LookHealth(ready=ready) for name, ready in self.looks.items()},
            sessions=SessionsHealth(open=sum(not session.is_closed() for session in self.sessions), limit=1),
            card_memory_mb=0,
        )

    def _answer(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path)
        if path.path == HEALTH_PATH:
            self.health_requests += 1
            self.health_asked.set()
            assert self.health_open.wait(WAIT_SECONDS), "a health read was held for good"
            return self._respond(connection, self.health_status, self.health().model_dump_json())
        assert path.path == SESSIONS_PATH
        self.upgrades += 1
        self.upgrade_asked.set()
        assert self.opening.wait(WAIT_SECONDS), "an upgrade was held for good"
        if self.refusal is None:
            return None
        return self._respond(connection, self.refusal.status, self.refusal.body)

    @staticmethod
    def _respond(connection: ServerConnection, status: HTTPStatus, body: str) -> Response:
        response = connection.respond(status, body)
        response.headers["Content-Type"] = "application/json"
        return response

    def _converse(self, connection: ServerConnection) -> None:
        look = parse_qs(urlsplit(connection.request.path).query)[LOOK_PARAM][0]
        session = Session(
            dict(connection.request.headers.items()),
            look,
            connection.socket,
            _Sentences(self.max_queued_audio_seconds, self.says_started),
            connection.recv_flow_control,
        )
        self.sessions.arrive(session)
        session_id = self.session_id or f"service-session-{len(self.sessions)}"
        try:
            limit = self.max_queued_audio_seconds
            info = SessionInfo(id=session_id, look=look, video=PICTURE, max_queued_audio_seconds=limit)
            # `json.dumps` writes a limit that is not finite, which the model's own dump turns into `null`.
            connection.send(json.dumps(SessionCreated(session=info).model_dump()))
            self._serve(connection, session)
        except ConnectionClosed:
            pass
        finally:
            session.close_code = connection.close_code
            session.closed.set()

    def _serve(self, connection: ServerConnection, session: Session) -> None:
        answered = False
        while True:
            try:
                outgoing = session.next_outgoing()
            except queue.Empty:
                outgoing = ""
            if isinstance(outgoing, CloseCode):
                connection.close(outgoing)
                return
            if isinstance(outgoing, _Settle):
                if not self._take_arrived(connection, session):
                    return
                assert connection.ping().wait(WAIT_SECONDS), "the app answered no ping"
                outgoing.done.set()
                continue
            if outgoing != "":
                connection.send(outgoing if isinstance(outgoing, str | bytes) else outgoing.model_dump_json())
            try:
                message = connection.recv(timeout=POLL_SECONDS)
            except TimeoutError:
                continue
            if not self._take(connection, session, message):
                return
            if self.updates and not answered:
                answered = True
                connection.send(self.update_reply.model_dump_json())

    def _take_arrived(self, connection: ServerConnection, session: Session) -> bool:
        while True:
            try:
                message = connection.recv(timeout=0)
            except TimeoutError:
                return True
            if not self._take(connection, session, message):
                return False

    @staticmethod
    def _take(connection: ServerConnection, session: Session, message: str | bytes) -> bool:
        """Record the app's message and answer it under the service's rules; whether the session goes on."""
        session.received(message)
        if len(session.client_messages) > 1:
            try:
                answers = session.sentences.take(message)
            except _SessionEndedError as ended:
                session.refused_as = ended.code
                connection.send(error_event(ended.code).model_dump_json())
                connection.close()
                return False
            for answer in answers:
                connection.send(answer.model_dump_json())
        return True
