"""The viewers of an agent's face: the two routes a seat's page calls and the relay to the video service.

A POST hands the service the seat's offer under the agent's kept video token and HopIn's workload token, and gives the
answer back with a viewer path of HopIn's own, whose random id stands for the service's. Neither the service's ids nor
any token reaches the browser, and no offer or answer reaches a log line. Who may ask and which viewer a seat holds
participation decides (`participation.video_looks`). An end HopIn cannot deliver, and a start after which the service
may hold a viewer HopIn cannot name (WIRE-19), end the agent's session."""

import asyncio
import secrets
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import structlog
from fastapi import HTTPException, Request, Response
from starlette.requests import ClientDisconnect
from video_client.outcomes import Cut, Malformed, OverCap, PastDeadline, Refused, UnexpectedStatus, Unreachable
from video_client.viewers import Ended, Viewer, ViewerBounds, ViewerOffer, add_viewer, end_viewer
from video_client.wire import MAX_OFFER_BYTES, SDP_CONTENT_TYPE, CallerTokens, RefusalCode
from webauth.middleware import admitted_user
from webauth.oidc import OidcRefusal
from webauth.policies import BodySizeRule, PathRules

from hopin.agent.workload_token import workload_token
from hopin.narrowing import held
from hopin.participation.video_looks import SeatViewer
from hopin.participation.vocabulary import VIDEO_VIEWER_PATH, VideoFailure, ViewerRelayFailure
from hopin.rooms.reference import room_reference
from hopin.signaling.frames import PeerId

if TYPE_CHECKING:
    from collections.abc import Callable

    from video_client.viewers import AddViewerOutcome
    from webauth.oidc import OidcRelyingParty

    from hopin.agent.hearing_token import HearingTokens
    from hopin.agent.video_settings import VideoService
    from hopin.participation.feature import Participation
    from hopin.participation.person import Person
    from hopin.participation.video_looks import Admission, VideoLooks, ViewerStart

logger: structlog.stdlib.BoundLogger = structlog.get_logger()

# Above the 5 s the service gathers its candidates for, below the 8.7 s after which the page gives a start up.
VIEWER_ADD_SECONDS: Final = 7
# The end of a viewer, its tokens included.
VIEWER_END_SECONDS: Final = 5
VIEWER_ANSWER_MAX_BYTES: Final = 64 * 1024
VIEWER_ID_BYTES: Final = 16
VIEWER_REFUSED_EVENT: Final = "video_viewer.refused"
# A seat's offer is larger than the body every other route takes.
OFFER_SIZE_RULE: Final = BodySizeRule(
    paths=PathRules(prefixes=(f"{VIDEO_VIEWER_PATH}/",)), max_bytes=MAX_OFFER_BYTES, methods=frozenset({"POST"})
)
# The outcomes of an offer after which the service may hold a viewer HopIn cannot name.
_MAY_HAVE_MADE_A_VIEWER: Final = {
    PastDeadline: ViewerRelayFailure.PAST_DEADLINE,
    Cut: ViewerRelayFailure.CUT,
    Malformed: ViewerRelayFailure.MALFORMED,
    OverCap: ViewerRelayFailure.OVER_CAP,
    UnexpectedStatus: ViewerRelayFailure.UNEXPECTED_STATUS,
}


class ViewerRelay:
    """The viewer calls of the video service, under the agent's kept video token and HopIn's workload token. Each runs
    on a worker thread within its bounds and in the trace of the step that asked."""

    def __init__(self, service: VideoService, tokens: HearingTokens, relying_party: OidcRelyingParty) -> None:
        self._service = service
        self._tokens = tokens
        self._relying_party = relying_party

    async def tokens_of(self, person: Person) -> CallerTokens | ViewerRelayFailure:
        """The two tokens a viewer call of the agent presents, or why HopIn has none."""
        person_token = self._tokens.held(person)
        if person_token is None:
            return ViewerRelayFailure.TOKEN_MISSING
        workload = await workload_token(self._relying_party, self._service.audience_scope)
        if isinstance(workload, OidcRefusal):
            return ViewerRelayFailure.WORKLOAD_TOKEN_REFUSED
        return CallerTokens(workload_token=workload.get_secret_value(), person_token=person_token.get_secret_value())

    async def add(self, tokens: CallerTokens, session_id: str, offer: bytes) -> AddViewerOutcome:
        return await asyncio.to_thread(
            add_viewer, self._bounds(VIEWER_ADD_SECONDS), tokens, ViewerOffer(session_id, offer)
        )

    async def end(self, person: Person, session_id: str, viewer_id: str) -> bool:
        """Whether the service ended the viewer, or knows none of that id, within the end's bound, its tokens
        included."""
        try:
            async with asyncio.timeout(VIEWER_END_SECONDS):
                tokens = await self.tokens_of(person)
                if isinstance(tokens, ViewerRelayFailure):
                    return False
                outcome = await asyncio.to_thread(
                    end_viewer, self._bounds(VIEWER_END_SECONDS), tokens, session_id, viewer_id
                )
        except TimeoutError:
            return False
        return outcome in (Ended(), Refused(RefusalCode.NOT_FOUND))

    def _bounds(self, deadline_seconds: float) -> ViewerBounds:
        return ViewerBounds(self._service.origin, deadline_seconds, VIEWER_ANSWER_MAX_BYTES)


def _account_of(request: Request) -> str:
    return held(admitted_user(request), "the account of a request the session gate admitted").id


def _is_sdp(request: Request) -> bool:
    return request.headers.get("content-type", "").partition(";")[0].strip().lower() == SDP_CONTENT_TYPE


def _refused(admitted: Admission, code: RefusalCode | ViewerRelayFailure) -> None:
    logger.warning(
        VIEWER_REFUSED_EVENT,
        room_ref=room_reference(admitted.agent.room_id),
        agent_id=admitted.agent.agent_id,
        code=code.value,
    )


def _not_relayed(admitted: Admission, code: RefusalCode | ViewerRelayFailure) -> Response:
    _refused(admitted, code)
    return Response(status_code=HTTPStatus.SERVICE_UNAVAILABLE)


class ViewerRoutes:
    """`POST` and `DELETE` of a seat's viewer of an agent's face. Whoever may not have one gets the 404 an unknown
    address gets."""

    def __init__(self, relay: ViewerRelay, participation: Callable[[], Participation]) -> None:
        self._relay = relay
        self._participation = participation

    async def start(self, request: Request, agent_id: str, seat: str) -> Response:
        looks = self._participation().video_looks
        admitted = await looks.admit(_account_of(request), agent_id, PeerId(seat))
        if admitted is None:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        if not _is_sdp(request):
            raise HTTPException(status_code=HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        try:
            offer = await request.body()
        except ClientDisconnect:
            # The page closed while its offer still arrived: nothing is started, and nobody reads this answer.
            return Response(status_code=HTTPStatus.BAD_REQUEST)
        start = looks.start(admitted)
        if start is None:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        if start.older_ended is not None:
            await asyncio.shield(start.older_ended)
        tokens = await self._relay.tokens_of(admitted.agent.person)
        if not await looks.still_admitted(start):
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        if isinstance(tokens, ViewerRelayFailure):
            return _not_relayed(admitted, tokens)
        outcome = await self._relay.add(tokens, admitted.session.session_id, offer)
        return await self._answer(looks, start, outcome)

    async def end(self, request: Request, agent_id: str, seat: str, viewer: str) -> Response:
        looks = self._participation().video_looks
        admitted = await looks.admit(_account_of(request), agent_id, PeerId(seat))
        ending = None if admitted is None else looks.end_viewer(admitted, viewer)
        if ending is None:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        await asyncio.shield(ending)
        return Response(status_code=HTTPStatus.NO_CONTENT)

    async def _answer(self, looks: VideoLooks, start: ViewerStart, outcome: AddViewerOutcome) -> Response:
        admitted = start.admitted
        match outcome:
            case Viewer(viewer_id=service_id, answer=answer):
                return await self._granted(looks, start, service_id, answer)
            case Refused(code=RefusalCode.NOT_FOUND):
                _refused(admitted, RefusalCode.NOT_FOUND)
                admitted.session.end(VideoFailure.GONE)
                raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
            case Refused(code=code):
                return _not_relayed(admitted, code)
            case Unreachable():
                return _not_relayed(admitted, ViewerRelayFailure.UNREACHABLE)
            case _:
                response = _not_relayed(admitted, _MAY_HAVE_MADE_A_VIEWER[type(outcome)])
                admitted.session.end(VideoFailure.VIEWER_UNDELIVERED)
                return response

    @staticmethod
    async def _granted(looks: VideoLooks, start: ViewerStart, service_id: str, answer: bytes) -> Response:
        """Keep the granted viewer for the seat and hand it the answer, or end it when the seat may no longer have
        it."""
        admitted = start.admitted
        viewer = SeatViewer(secrets.token_urlsafe(VIEWER_ID_BYTES), service_id)
        if not await looks.keep(start, viewer):
            await asyncio.shield(admitted.session.end_viewer(service_id))
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        path = f"{VIDEO_VIEWER_PATH}/{admitted.agent.agent_id}/{admitted.seat}/{viewer.id}"
        return Response(
            answer,
            status_code=HTTPStatus.CREATED,
            media_type=SDP_CONTENT_TYPE,
            headers={"Location": path, "Cache-Control": "no-store"},
        )
