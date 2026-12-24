"""The hearing route: a person's browser sends its microphone sound through HopIn's server to the speech service, and
each finished sentence enters the window of the agent that hears the seat.

The socket is `/ws/hearing/<seat>`, its `capture` query parameter the page's number of the capture that opens it. It is
registered with the MCP route on participation's router only while `HOPIN_SPEECH__HEARING` is on. It asks participation
for the seat's hop and takes the agent's token from `hearing_token.py`; the languages, the one-hour deadline and the
held sound limit are its constants.

The session asks the service for its lasting-voice event with the service's default duration: the start of a person's
speech only begins their turn, and the event holds the agent that speaks and opens the record of the people talking over
it.

A hop runs in its socket's session trace, apart from each turn's; `transcript_relay.ended` times a person's transcript
arriving to its entry in the agents' windows, in the trace the service names, else one of its own.

HopIn keeps the route, the admission, the choice of tokens and when a hop ends; the speech client's relay and
finished-utterance helper keep the sound's relay and the service's session. The browser gets no token and no text, only
the code its socket closes with (`HearingClose`), and nothing here logs sound, text or a token."""

import asyncio
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, assert_never

import structlog
from logline import StepTimer, unit_trace
from speech_client.hearing import (
    NEEDED_HOLD_BYTES,
    CallerTokens,
    Closed,
    HearingBounds,
    HearingOpening,
    NoToken,
    Reconnected,
    ReconnectFailed,
)
from speech_client.outcomes import Busy, Cut, Malformed, OverCap, PastDeadline, Refused, Unreachable
from speech_client.relay import HOP_FRAME_BYTES, AppEnded, BrowserLeft, RuleBroken
from speech_client.utterances import (
    HearingCallbacks,
    Partial,
    ServiceFailed,
    SpeechStart,
    SustainedVoice,
    TurnEnd,
    Utterance,
    UtteranceOutcome,
    hear_utterances,
)
from speech_client.wire import Language
from starlette.websockets import WebSocket  # noqa: TC002 - FastAPI resolves the route annotation at runtime
from webauth.oidc import OidcRefusal

from hopin.agent.workload_token import workload_token
from hopin.config.constants import POLICY_VIOLATION_CLOSE_CODE, SESSION_RECHECK_SECONDS
from hopin.participation.person import Person
from hopin.participation.vocabulary import (
    HEARING_CAPTURE_PARAMETER,
    HearingClose,
    HearingFailure,
    HearingRefusal,
    ServiceBusy,
    capture_number,
)
from hopin.rooms.reference import room_reference
from hopin.signaling.frames import PeerId

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import SecretStr
    from webauth.oidc import OidcRelyingParty

    from hopin.agent.hearing_token import HearingTokens
    from hopin.agent.speech_settings import SpeechService
    from hopin.participation.feature import Participation
    from hopin.participation.hearing import HearingHandle
    from hopin.participation.vocabulary import HopFailure
    from hopin.signaling.identity import IdentityResolver
    from hopin.signaling.scheduler import Scheduler, TimerHandle

logger: structlog.stdlib.BoundLogger = structlog.get_logger()
_STEPS: Final = logging.getLogger(__name__)

# A guest may speak English in a German call; the service decodes each sentence in the language it hears.
HEARING_LANGUAGES: Final = (Language.DE, Language.EN)
HEARING_DEADLINE_SECONDS: Final = 60 * 60
# The client holds the sound it is sent until the service's session is open and reads it. It waits up to its opening
# bound for that opening, up to its write bound for a write that stalls, and its reconnect bound while it reopens a
# drained or cut session; a smaller hold ends the hop with `OverCap` on a session that opens slowly or stalls, and the
# person goes unheard. So the hold is the client's own `NEEDED_HOLD_BYTES`, which covers those bounds together. Once a
# hop ends, a switch off included, held sound is not sent to the service; only what the socket had already taken can
# still arrive, and CALL-58 keeps any sentence that ends after a switch-off out of every window.
HELD_FRAMES: Final = math.ceil(NEEDED_HOLD_BYTES / HOP_FRAME_BYTES)
HELD_LIMIT_BYTES: Final = HOP_FRAME_BYTES * HELD_FRAMES
MILLISECONDS_PER_SECOND: Final = 1000


@dataclass
class _AudioClock:
    """Maps a position in a hop's audio to the scheduler's clock, the clock the record of who hears whom reads: the
    hop's audio starts no earlier than the moment the route opened it. A sentence without a start position begins where
    the previous one ended."""

    opened_at: float
    previous_end: float = field(init=False)

    def __post_init__(self) -> None:
        self.previous_end = self.opened_at

    def began_at(self, utterance: Utterance) -> float:
        began = self.previous_end if utterance.audio_start_ms is None else self._at(utterance.audio_start_ms)
        self.previous_end = began if utterance.audio_end_ms is None else self._at(utterance.audio_end_ms)
        return began

    def _at(self, position_ms: int) -> float:
        return self.opened_at + position_ms / MILLISECONDS_PER_SECOND


@dataclass
class _AnnouncedItems:
    """The items the service announced for the seat with a speech start and has not finished with a turn end. The
    service may announce an item before the final of the one before arrives (WIRE-81, WIRE-84), and an item's end
    belongs to the seat's turn only while no later item stands: the oldest item ends first (WIRE-80)."""

    standing: int = 0

    def announced(self) -> None:
        self.standing += 1

    def ends_the_turn(self) -> bool:
        """Whether the oldest standing item is the only one, so its end ends the seat's turn."""
        return self.standing <= 1

    def finished(self) -> bool:
        """The oldest standing item finished; whether that ended the seat's turn."""
        ends = self.ends_the_turn()
        self.standing = max(0, self.standing - 1)
        return ends

    def forgotten(self) -> bool:
        """The service's session was reopened: the old session's unfinished items finish no more; whether that ended
        the seat's turn."""
        stood = self.standing > 0
        self.standing = 0
        return stood


class _SessionRecheck:
    """Asks each minute whether the socket's session still admits it, and sets the hop's `ended` once it does not or
    the check fails: sound a revoked session sent is not relayed on. It asks no more once closed."""

    def __init__(
        self, resolver: IdentityResolver, scheduler: Scheduler, websocket: WebSocket, ended: asyncio.Event
    ) -> None:
        self._resolver = resolver
        self._scheduler = scheduler
        self._websocket = websocket
        self._ended = ended
        self._closed = False
        self._timer: TimerHandle = self._schedule()

    def close(self) -> None:
        # A check that is running is not interrupted by the cancel, so it also finds `_closed` when it returns.
        self._closed = True
        self._timer.cancel()

    def _schedule(self) -> TimerHandle:
        return self._scheduler.call_later(SESSION_RECHECK_SECONDS, self._tick)

    async def _tick(self) -> None:
        if self._closed or self._ended.is_set():
            return
        try:
            account = await self._resolver.resolve(self._websocket)
        except Exception:
            self._ended.set()
            raise
        if self._closed:
            return
        if account is None:
            self._ended.set()
        else:
            self._timer = self._schedule()


class HearingRoute:
    """Serves the hearing socket of a seat: admission, the seat's hop, each opening's tokens, the speech session."""

    def __init__(
        self,
        *,
        service: SpeechService,
        issuer: str,
        resolver: IdentityResolver,
        participation: Callable[[], Participation],
        tokens: HearingTokens,
        relying_party: OidcRelyingParty,
        scheduler: Scheduler,
    ) -> None:
        self._service = service
        self._issuer = issuer
        self._resolver = resolver
        self._participation = participation
        self._tokens = tokens
        self._relying_party = relying_party
        self._scheduler = scheduler

    async def serve(self, websocket: WebSocket, seat: str) -> None:
        account = await self._resolver.resolve(websocket)
        if account is None:
            await websocket.close(code=POLICY_VIOLATION_CLOSE_CODE)
            return
        await websocket.accept()
        named = websocket.query_params.get(HEARING_CAPTURE_PARAMETER)
        capture = None if named is None else capture_number(named)
        if named is not None and capture is None:
            await websocket.close(code=POLICY_VIOLATION_CLOSE_CODE)
            return
        handle = await self._participation().open_hearing(
            Person(self._issuer, account.id), PeerId(seat), lambda agent: self._tokens.held(agent) is not None, capture
        )
        if isinstance(handle, HearingRefusal):
            await _close_unopened(websocket, HearingClose[handle.name])
            return
        if self._tokens.held(handle.agent) is None:
            self._participation().hop_failed(handle, HearingFailure.NO_ACCESS)
            await _close_unopened(websocket, HearingClose.NO_TOKEN)
            return
        self._participation().hop_opened(handle)
        # The hop ends when its record ends it or its session is revoked; both set `handle.ended`, watched from the
        # grant on.
        recheck = _SessionRecheck(self._resolver, self._scheduler, websocket, handle.ended)
        try:
            await self._hear(websocket, handle)
        finally:
            recheck.close()
            self._participation().speech.turn_ended(handle)

    async def _tokens_for_opening(self, handle: HearingHandle) -> CallerTokens | None:
        """The tokens of one opening of the service's session, the first and each reopening: the agent's held token as
        it stands now and HopIn's workload token. None once the hop ended, the agent holds none or the issuer
        refuses."""
        person_token = self._tokens.held(handle.agent)
        if person_token is None:
            return None
        workload = await self._workload_token_unless(handle.ended)
        if workload is None or isinstance(workload, OidcRefusal):
            return None
        return CallerTokens(workload_token=workload.get_secret_value(), person_token=person_token.get_secret_value())

    async def _hear(self, websocket: WebSocket, handle: HearingHandle) -> None:
        async with StepTimer(
            "hearing.ended", _STEPS, room_ref=room_reference(handle.room_id), peer_id=handle.seat
        ) as step:
            outcome = await hear_utterances(
                websocket,
                HearingBounds(self._service.origin, HEARING_DEADLINE_SECONDS, HELD_LIMIT_BYTES),
                HearingOpening(lambda: self._tokens_for_opening(handle), HEARING_LANGUAGES),
                self._callbacks(handle),
            )
            reason = ending_reason(outcome)
            if reason is not None:
                step.refuse(reason)
            failure = failure_of(outcome, token_held=self._tokens.held(handle.agent) is not None)
            if failure is not None:
                self._participation().hop_failed(handle, failure)

    def _callbacks(self, handle: HearingHandle) -> HearingCallbacks:
        clock = _AudioClock(self._scheduler.now())
        items = _AnnouncedItems()

        async def on_utterance(utterance: Utterance) -> None:
            # The turn runs in the trace the service names, else starts one here: the socket's task outlives the turn.
            with (
                unit_trace(utterance.traceparent),
                StepTimer("transcript_relay.ended", _STEPS, room_ref=room_reference(handle.room_id)),
            ):
                await self._participation().heard(
                    handle.seat,
                    utterance.text,
                    clock.began_at(utterance),
                    utterance.item_id,
                    ends_turn=items.ends_the_turn(),
                )

        def on_speech_started(_: SpeechStart) -> Awaitable[None]:
            items.announced()
            self._participation().person_started(handle)
            return asyncio.sleep(0)

        async def on_speech_sustained(_: SustainedVoice) -> None:
            await self._participation().voice_lasted(handle.room_id, handle.seat)

        def on_partial(partial: Partial) -> Awaitable[None]:
            self._participation().speech.words_heard(handle.room_id, handle.seat, partial.text)
            return asyncio.sleep(0)

        def on_turn_ended(_: TurnEnd) -> Awaitable[None]:
            if items.finished():
                self._participation().speech.turn_ended(handle)
            return asyncio.sleep(0)

        def on_reconnected(_: Reconnected) -> Awaitable[None]:
            if items.forgotten():
                self._participation().speech.turn_ended(handle)
            return asyncio.sleep(0)

        return HearingCallbacks(
            on_utterance=on_utterance,
            ended=handle.ended,
            on_partial=on_partial,
            on_speech_started=on_speech_started,
            on_speech_sustained=on_speech_sustained,
            on_turn_ended=on_turn_ended,
            on_reconnected=on_reconnected,
        )

    async def _workload_token_unless(self, ended: asyncio.Event) -> SecretStr | OidcRefusal | None:
        """HopIn's own token for the service, or none when the hop ended while the issuer was still answering."""
        grant = asyncio.ensure_future(workload_token(self._relying_party, self._service.audience_scope))
        stopped = asyncio.ensure_future(ended.wait())
        try:
            await asyncio.wait({grant, stopped}, return_when=asyncio.FIRST_COMPLETED)
            return None if ended.is_set() else grant.result()
        finally:
            grant.cancel()
            stopped.cancel()


async def _close_unopened(websocket: WebSocket, code: HearingClose) -> None:
    logger.info("hearing.refused", reason=code.name.lower())
    await websocket.close(code=code)


def ending_reason(outcome: UtteranceOutcome) -> str | None:
    """Why a hop ended in a way that served nobody, a code from a closed set: the service's refusal or failure code, the
    rule the browser broke, or the ending's own name. Nothing for a hop that ended as designed, because it closed, the
    browser left or the app ended it."""
    match outcome:
        case Refused(code=refusal_code):
            return refusal_code.value
        case ServiceFailed(code=failure_code):
            return failure_code.value
        case RuleBroken(close=hop_close):
            return hop_close.name.lower()
        case Closed() | BrowserLeft() | AppEnded():
            return None
        case Busy():
            return "busy"
        case OverCap():
            return "over_cap"
        case Malformed():
            return "malformed"
        case PastDeadline():
            return "past_deadline"
        case Cut():
            return "cut"
        case Unreachable():
            return "unreachable"
        case NoToken():
            return "no_token"
        case ReconnectFailed():
            return "reconnect_failed"
        case _:  # pragma: no cover - the type checker proves the match exhaustive
            assert_never(outcome)


def failure_of(outcome: UtteranceOutcome, *, token_held: bool) -> HopFailure | None:
    """Why a hop that ended left its seat not heard, in participation's terms; nothing for an end the page answers by
    opening the hop again or that the person or the app chose. A hop whose token source gave out ends `NoToken`: it is
    `no_access` when no token is held for the agent, and a failure when the issuer refused HopIn's own."""
    match outcome:
        case Busy(wait=wait):
            return ServiceBusy(wait.retry_after_seconds)
        case Refused() | ServiceFailed() | Malformed() | Cut() | Unreachable() | ReconnectFailed() | RuleBroken():
            return HearingFailure.FAILED
        case NoToken():
            return HearingFailure.FAILED if token_held else HearingFailure.NO_ACCESS
        case Closed() | PastDeadline() | OverCap() | BrowserLeft() | AppEnded():
            return None
        case _:  # pragma: no cover - the type checker proves the match exhaustive
            assert_never(outcome)
