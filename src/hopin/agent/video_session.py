"""An agent's video session on the video service: the open that follows an agent's accept and the session's life.

The open reads the service's health, takes the agent's token for the video audience from its keeper, which exchanges
the accept's token for that audience alone where it holds none, asks HopIn's own workload token and a TURN credential,
upgrades `WS /v1/sessions` (WIRE-2, WIRE-3) and sends `session.update` with the relay's servers alone under the `relay`
policy (WIRE-4). The session is open once the service answers `session.updated`, within `VIDEO_SESSION_OPEN_SECONDS`
of the upgrade, and participation's look owner keeps it; from then on a task of its own reads the service's events
until an `error` or a close ends the session (WIRE-7) or the owner closes it. A close is bounded even against a service
that reads nothing. A session ends its viewers through the relay (`video_viewers`), and one it cannot end closes it.

An open session takes sentences of PCM16 sound and a clear (WIRE-5, WIRE-6), and tells its listener each playback event
of the service (WIRE-6, WIRE-7).

The keeper holds an agent's token while an opening or an open session of the agent uses it, and HopIn ends every open
session of an agent whose token lapses.

No token, ICE credential, frame, sound or event body reaches a log line: the connection's logger drops what it logs at
DEBUG, and the steps' lines carry closed codes."""

import asyncio
import logging
import math
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final, get_args
from urllib.parse import urlencode

from pydantic import ValidationError
from video_client.health import fetch_health
from video_client.session_wire import (
    ErrorEvent,
    IceConfiguration,
    OutputAudioBufferClear,
    OutputAudioBufferCleared,
    OutputAudioBufferStarted,
    OutputAudioBufferStopped,
    PcmFormat,
    SentenceEnd,
    SentenceStart,
    ServerEvent,
    ServerEventError,
    SessionCreated,
    SessionUpdate,
    SessionUpdated,
    parse_server_event,
)
from video_client.session_wire import (
    IceServer as WireIceServer,
)
from video_client.wire import (
    LOOK_PARAM,
    SESSIONS_PATH,
    Health,
    Refusal,
    RefusalCode,
    caller_headers,
    is_path_id,
)
from webauth.oidc import OidcRefusal
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from hopin.agent.video_viewers import ViewerRelay
from hopin.agent.workload_token import workload_token
from hopin.narrowing import held
from hopin.participation.video_looks import SentenceCleared, SentenceStarted, SentenceStopped
from hopin.participation.vocabulary import VideoFailure
from hopin.web.ice_servers import TurnRelayFailure, issued_relay_servers

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from logline import StepTimer
    from starlette.requests import HTTPConnection
    from webauth.oidc import OidcRelyingParty

    from hopin.agent.hearing_token import HearingTokens
    from hopin.agent.tools import AcceptedVideoLooks
    from hopin.agent.video_settings import VideoService
    from hopin.participation.feature import Participation
    from hopin.participation.participants import DialedAgent
    from hopin.participation.person import Person
    from hopin.participation.video_looks import SentencePlayback
    from hopin.signaling.scheduler import Scheduler
    from hopin.web.ice_servers import IceServer, TurnRelay

VIDEO_SESSION_OPEN_SECONDS: Final = 10
VIDEO_SESSION_CLOSE_SECONDS: Final = 5
_SENTENCE_RATES: Final = frozenset(get_args(PcmFormat.model_fields["rate"].annotation))
HEALTH_DEADLINE_SECONDS: Final = 5
HEALTH_MAX_BYTES: Final = 64 * 1024
SOCKET_LOGGER_NAME: Final = f"{__name__}.socket"
# The refusals of an upgrade that WIRE-2 and WIRE-3 name; any other refusal ends the attempt as `refused`.
_UPGRADE_REFUSALS: Final = {
    RefusalCode.UNAUTHORIZED: VideoFailure.UNAUTHORIZED,
    RefusalCode.FORBIDDEN: VideoFailure.FORBIDDEN,
    RefusalCode.INVALID_REQUEST: VideoFailure.INVALID_REQUEST,
    RefusalCode.UNAVAILABLE: VideoFailure.UNAVAILABLE,
    RefusalCode.BUSY: VideoFailure.BUSY,
}


def _above_debug(record: logging.LogRecord) -> bool:
    return record.levelno > logging.DEBUG


# The WebSocket client logs each frame and the upgrade's headers at DEBUG, which carry the tokens and the TURN
# credential; this logger, which every connection of a session logs on, drops them whatever the level.
_SOCKET: Final = logging.getLogger(SOCKET_LOGGER_NAME)
_SOCKET.addFilter(_above_debug)


class _EndedError(Exception):
    """The service ended the session, or broke the wire."""

    def __init__(self, failure: VideoFailure) -> None:
        super().__init__(failure)
        self.failure = failure


async def _next_event(connection: ClientConnection) -> ServerEvent:
    try:
        message = await connection.recv()
    except ConnectionClosed:
        raise _EndedError(VideoFailure.CLOSED) from None
    if isinstance(message, bytes):
        raise _EndedError(VideoFailure.MALFORMED)
    try:
        event = parse_server_event(message)
    except ServerEventError:
        raise _EndedError(VideoFailure.MALFORMED) from None
    if isinstance(event, ErrorEvent):
        raise _EndedError(VideoFailure.ERROR)
    return event


async def _expect[Event: ServerEvent](connection: ClientConnection, kind: type[Event]) -> Event:
    event = await _next_event(connection)
    if not isinstance(event, kind):
        raise _EndedError(VideoFailure.MALFORMED)
    return event


def _upgrade_failure(refused: InvalidStatus) -> VideoFailure:
    try:
        code = Refusal.model_validate_json(refused.response.body or b"").error.code
    except ValidationError:
        return VideoFailure.REFUSED
    return _UPGRADE_REFUSALS.get(code, VideoFailure.REFUSED)


def _session_update(servers: list[IceServer]) -> str:
    relay = IceConfiguration(
        ice_servers=[
            WireIceServer(urls=server.urls, username=server.username, credential=server.credential)
            for server in servers
        ],
        ice_transport_policy="relay",
    )
    return SessionUpdate(type="session.update", session=relay).model_dump_json(exclude_none=True)


@dataclass(frozen=True)
class OpenedConnection:
    """An upgraded connection whose session the service answered `session.updated` for, under the service's id."""

    connection: ClientConnection
    session_id: str = field(repr=False)
    max_queued_audio_seconds: float


async def open_connection(
    origin: str, look: str, headers: dict[str, str], servers: list[IceServer]
) -> OpenedConnection | VideoFailure:
    """The upgraded connection once the service answered `session.updated`, or why the session did not open."""
    url = f"ws{origin.removeprefix('http')}{SESSIONS_PATH}?{urlencode({LOOK_PARAM: look})}"
    connection: ClientConnection | None = None
    try:
        async with asyncio.timeout(VIDEO_SESSION_OPEN_SECONDS):
            # The upgrade carries tokens over plain HTTP, so no proxy that the environment names may carry it.
            connection = await connect(url, additional_headers=headers, logger=_SOCKET, open_timeout=None, proxy=None)
            created = await _expect(connection, SessionCreated)
            limit = created.session.max_queued_audio_seconds
            if not (is_path_id(created.session.id) and math.isfinite(limit) and limit > 0):
                raise _EndedError(VideoFailure.MALFORMED)
            await connection.send(_session_update(servers))
            await _expect(connection, SessionUpdated)
    except TimeoutError:
        failure = VideoFailure.PAST_DEADLINE
    except InvalidStatus as refused:
        failure = _upgrade_failure(refused)
    except _EndedError as ended:
        failure = ended.failure
    except OSError, WebSocketException:
        failure = VideoFailure.UNREACHABLE
    except asyncio.CancelledError:
        # HopIn's shutdown: the connection that already upgraded closes before the cancellation goes on.
        if connection is not None:
            await connection.close()
        raise
    else:
        # The connection keeps the upgrade's request, whose headers carry both tokens, for its whole life.
        held(connection.request, "the upgrade's request").headers.clear()
        return OpenedConnection(connection, created.session.id, limit)
    if connection is not None:
        await connection.close()
    return failure


async def _close_within_bound(connection: ClientConnection) -> None:
    """Close the connection, and cut its transport when that takes longer than the bound: a close first waits, with no
    bound of its own, until the service has read what is buffered."""
    try:
        async with asyncio.timeout(VIDEO_SESSION_CLOSE_SECONDS):
            await connection.close()
    except TimeoutError:
        connection.transport.abort()


class OpenSession:
    """A session the service answered `session.updated` for. A task of its own reads its events until the session
    ends, then reports why, unless `close` ended it."""

    def __init__(
        self,
        opened: OpenedConnection,
        ended: Callable[[VideoFailure], None],
        closed: Callable[[], None],
        tasks: set[asyncio.Task[None]],
        end_service_viewer: Callable[[str, str], Awaitable[bool]],
    ) -> None:
        """`ended` hears why the session ended unless its owner closed it, and `closed` that it is over, once.
        `end_service_viewer` ends the service's viewer of a session and says whether it did."""
        self._connection = opened.connection
        self.session_id = opened.session_id
        self.max_queued_audio_seconds = opened.max_queued_audio_seconds
        self._listener: Callable[[SentencePlayback], None] | None = None
        self._ended = ended
        self._on_closed = closed
        self._tasks = tasks
        self._end_service_viewer = end_service_viewer
        self._closed = False
        self._start(self._watch())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._start(_close_within_bound(self._connection))
        self._on_closed()

    def end(self, failure: VideoFailure) -> None:
        """Close the session and report why it ended, unless it is closed."""
        was_open = not self._closed
        self.close()
        if was_open:
            self._ended(failure)

    def end_viewer(self, viewer_id: str) -> asyncio.Task[None]:
        return self._start(self._end_viewer(viewer_id))

    def takes_rate(self, rate: int) -> bool:
        return rate in _SENTENCE_RATES

    async def start_sentence(self, sentence_id: str, rate: int, traceparent: str | None = None) -> None:
        start = SentenceStart(
            type="sentence.start",
            sentence=sentence_id,
            format=PcmFormat.model_validate({"type": "audio/pcm", "rate": rate}),
            traceparent=traceparent,
        )
        await self._send(start.model_dump_json(exclude_none=True))

    async def send_sound(self, pcm: bytes) -> None:
        await self._send(pcm)

    async def end_sentence(self, sentence_id: str) -> None:
        end = SentenceEnd(type="sentence.end", sentence=sentence_id)
        await self._send(end.model_dump_json(exclude_none=True))

    async def clear_sentences(self) -> None:
        clear = OutputAudioBufferClear(type="output_audio_buffer.clear")
        await self._send(clear.model_dump_json(exclude_none=True))

    def listen(self, listener: Callable[[SentencePlayback], None]) -> None:
        self._listener = listener

    async def _send(self, message: str | bytes) -> None:
        if self._closed:
            return
        # The task that reads the events reports the end of the connection.
        with suppress(ConnectionClosed):
            await self._connection.send(message)

    def _start(self, work: Coroutine[None, None, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _end_viewer(self, viewer_id: str) -> None:
        # A closed session's viewers end with it at the service.
        if not self._closed and not await self._end_service_viewer(self.session_id, viewer_id):
            self.end(VideoFailure.VIEWER_UNDELIVERED)

    async def _watch(self) -> None:
        try:
            failure = await self._until_ended()
            # Before the awaited close, which a service that answers no close holds up for the close timeout.
            self.end(failure)
        finally:
            await _close_within_bound(self._connection)

    async def _until_ended(self) -> VideoFailure:
        try:
            while True:
                self._hear(await _next_event(self._connection))
        except _EndedError as ended:
            return ended.failure

    def _hear(self, event: ServerEvent) -> None:
        playback: SentencePlayback
        match event:
            case OutputAudioBufferStarted():
                playback = SentenceStarted(event.response_id)
            case OutputAudioBufferStopped():
                playback = SentenceStopped(event.response_id, event.audio_end_ms)
            case OutputAudioBufferCleared():
                playback = SentenceCleared(event.response_id, event.audio_end_ms)
            case _:
                return
        if self._listener is not None:
            self._listener(playback)


@dataclass(eq=False)
class _TokenUse:
    """One opening, and then its open session, for which the agent's video token is kept."""

    session: OpenSession | None = None


class VideoOpening:
    """Opens an agent's video session after its accept, on the scheduler, and never before the accept has answered."""

    def __init__(
        self,
        service: VideoService,
        *,
        tokens: HearingTokens,
        relying_party: OidcRelyingParty,
        turn_relay: TurnRelay,
        participation: Callable[[], Participation],
        scheduler: Scheduler,
    ) -> None:
        self._service = service
        self._tokens = tokens
        tokens.on_lapse(self._token_lapsed)
        self._token_uses: dict[Person, set[_TokenUse]] = {}
        self._relying_party = relying_party
        self.viewers = ViewerRelay(service, tokens, relying_party)
        self._turn_relay = turn_relay
        self._participation = participation
        self._scheduler = scheduler
        self._opens: set[asyncio.Task[None]] = set()
        self._sessions: set[asyncio.Task[None]] = set()

    async def shut_down(self) -> None:
        """HopIn's shutdown: the opens still under way end, each closing the connection it upgraded and writing its
        line. A session already open closes with its place, which the call core ends."""
        for opening in self._opens:
            opening.cancel()
        await asyncio.gather(*self._opens, return_exceptions=True)

    def after_accept(self, person: Person, looks: AcceptedVideoLooks, connection: HTTPConnection) -> None:
        """Start the open for the agent the accept joined when it lists a video look ahead of its figure look. The
        connection is the accept's own request, whose token the exchange presents once the accept has answered."""
        if not looks.names:
            return
        agent = self._participation().video_looks.joined(person, looks.room_id)
        if agent is not None:
            self._scheduler.call_later(0, partial(self._open, agent, looks.names, connection))

    async def _open(self, agent: DialedAgent, names: tuple[str, ...], connection: HTTPConnection) -> None:
        opening = asyncio.get_running_loop().create_task(self._open_session(agent, names, connection))
        self._opens.add(opening)
        opening.add_done_callback(self._opens.discard)
        await asyncio.wait({opening})
        if not opening.cancelled():
            opening.result()

    async def _open_session(self, agent: DialedAgent, names: tuple[str, ...], connection: HTTPConnection) -> None:
        look = await self._first_ready(names)
        if look is None:
            return
        video_looks = self._participation().video_looks
        attempt = video_looks.attempt(agent)
        if isinstance(look, VideoFailure):
            video_looks.refused(agent, attempt, look)
            return
        use = _TokenUse()
        self._token_uses.setdefault(agent.person, set()).add(use)
        try:
            failure = await self._opened(agent, look, connection, attempt, use)
        except asyncio.CancelledError:
            attempt.end()
            raise
        finally:
            if use.session is None:
                self._token_used_no_more(agent.person, use)
        if failure is not None:
            video_looks.refused(agent, attempt, failure)

    async def _first_ready(self, names: tuple[str, ...]) -> str | VideoFailure | None:
        """The first look of `names` the service's health offers ready, none when it offers none, or why the health
        could not be read; a look it does not offer or does not offer ready is skipped."""
        health = await asyncio.to_thread(
            fetch_health, self._service.origin, deadline_seconds=HEALTH_DEADLINE_SECONDS, cap_bytes=HEALTH_MAX_BYTES
        )
        if not isinstance(health, Health):
            return VideoFailure.HEALTH_UNREAD
        return next((name for name in names if name in health.looks and health.looks[name].ready), None)

    def _token_used_no_more(self, person: Person, use: _TokenUse) -> None:
        """Forget the agent's token once no opening and no open session uses it."""
        uses = self._token_uses[person]
        uses.remove(use)
        if not uses:
            del self._token_uses[person]
            self._tokens.forget(person)

    def _token_lapsed(self, person: Person) -> None:
        """End every open session of the agent; an opening still under way ends once it has opened."""
        for use in tuple(self._token_uses.get(person, ())):
            if use.session is not None:
                use.session.end(VideoFailure.TOKEN_LAPSED)

    async def _opened(
        self, agent: DialedAgent, look: str, connection: HTTPConnection, attempt: StepTimer, use: _TokenUse
    ) -> VideoFailure | None:
        video_looks = self._participation().video_looks
        token = await self._tokens.token_for_opening(agent.person, connection)
        if token is None:
            if video_looks.holds_place(agent):
                return VideoFailure.TOKEN_EXCHANGE_REFUSED
            attempt.end()
            return None
        scope = self._service.audience_scope
        workload = await workload_token(self._relying_party, scope)
        if isinstance(workload, OidcRefusal):
            return VideoFailure.WORKLOAD_TOKEN_REFUSED
        servers = await asyncio.to_thread(issued_relay_servers, self._turn_relay)
        if isinstance(servers, TurnRelayFailure):
            return VideoFailure.TURN_CREDENTIAL_UNAVAILABLE
        headers = caller_headers(workload_token=workload.get_secret_value(), person_token=token.get_secret_value())
        opened = await open_connection(self._service.origin, look, headers, servers)
        if isinstance(opened, VideoFailure):
            return opened
        use.session = OpenSession(
            opened,
            partial(video_looks.refused, agent, attempt),
            partial(self._token_used_no_more, agent.person, use),
            self._sessions,
            partial(self.viewers.end, agent.person),
        )
        if self._tokens.held(agent.person) is None and video_looks.holds_place(agent):
            use.session.end(VideoFailure.TOKEN_LAPSED)
        else:
            video_looks.opened(agent, use.session, attempt)
        return None
