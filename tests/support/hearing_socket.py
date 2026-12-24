"""The hearing socket of a seat, opened as that seat's browser opens it, and what the speech service's fake hears
and says in the hop, for the tests of the hearing route."""

from concurrent.futures import CancelledError
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import TYPE_CHECKING

from speech_client.realtime_wire import (
    AudioAppend,
    SpeechStarted,
    SpeechStopped,
    SpeechSustained,
    TranscriptDelta,
    parse_client_event,
)
from speech_client.testing import transcript_completed

from hopin.participation.vocabulary import HEARING_PATH
from tests.support.signed_in import handshake_headers
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from speech_client.realtime_wire import ServerEvent, TranscriptCompleted
    from speech_client.testing import FakeSpeechService, ServedSession

SOUND = bytes(100)
ITEM = "item_one"
LASTING_VOICE_MS = 400


def session_number(fake: FakeSpeechService, number: int = 1) -> ServedSession:
    """The service's session of this number, counted from one, once the app has opened it."""
    return wait_for(lambda: fake.sessions, lambda sessions: len(sessions) >= number)[number - 1]


def audio_appends(session: ServedSession) -> int:
    """How many audio frames the service has received in the session."""
    return sum(isinstance(parse_client_event(frame), AudioAppend) for frame in session.frames)


def wait_for_audio(session: ServedSession, appends: int) -> None:
    """Block until the service has received at least `appends` audio frames in the session."""
    wait_for(lambda: audio_appends(session), lambda received: received >= appends)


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
    return transcript_completed(text, item_id=item_id, traceparent=traceparent)


_BEFORE_LEAVING: ContextVar[Callable[[], None] | None] = ContextVar("before_a_hop_is_left", default=None)


@contextmanager
def hop_held_until(wait: Callable[[], None]):
    """The one hop left within the block stays open until `wait` returns: the route finishes its work after it closes
    the socket, and leaving the hop ends that work. `wait` runs at every hop left, so a block holds exactly one hop
    when `wait` reads frames."""
    token = _BEFORE_LEAVING.set(wait)
    try:
        yield
    finally:
        _BEFORE_LEAVING.reset(token)


@contextmanager
def hop(scene, *, seat=None, login=..., query=""):
    """The hearing socket of a seat, opened as that seat's browser opens it; the owner's seat and login by default, and
    no login at all for `None`."""
    seat = scene.owner if seat is None else seat
    headers = handshake_headers(scene.owner_login if login is ... else login)
    connection = scene.call.client.websocket_connect(f"{HEARING_PATH}/{seat.participant_id}{query}", headers=headers)
    socket = connection.__enter__()
    try:
        yield socket
        if (wait := _BEFORE_LEAVING.get()) is not None:
            wait()
    finally:
        # Leaving cancels the route where it stands. A cancel that meets the speech client closing its session reaches
        # the test client as the route's own, which it raises here; the block's own failure must stand.
        with suppress(CancelledError):
            connection.__exit__(None, None, None)


def closed_with(socket):
    message = socket.receive()
    assert message["type"] == "websocket.close"
    return message["code"]
