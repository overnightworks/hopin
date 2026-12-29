from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.websockets import WebSocket

from hopin.config.constants import (
    CALL_PATH,
    HEALTH_LIVE_PATH,
    HEALTH_PATH,
    HOME_PATH,
    READ_METHODS,
    START_LINK_PATH,
    WEBSOCKET_PATH,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from webauth.page_shell import PageShell

    from hopin.signaling.handler import SignalingHandler


def always_alive() -> bool:
    return True


def create_router(
    signaling_handler: SignalingHandler,
    page_shell: PageShell,
    stores_answer: Callable[[], bool],
    alive: Callable[[], bool],
) -> APIRouter:
    router = APIRouter()

    @router.api_route(HEALTH_PATH, methods=READ_METHODS)
    def health() -> JSONResponse:
        if not stores_answer():
            return JSONResponse({"status": "unavailable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    # Reads no store: an outage of Redis or Postgres must not restart the process.
    @router.api_route(HEALTH_LIVE_PATH, methods=READ_METHODS)
    async def health_live() -> JSONResponse:
        if not alive():
            return JSONResponse({"status": "unavailable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    @router.api_route(HOME_PATH, methods=READ_METHODS)
    def home_page(request: Request) -> Response:
        return page_shell.page(request)

    # Every call address answers the page; whether the call exists is decided when someone joins. The start link is the
    # one address that names no call: the stage answers it, and without a stage it is nothing.
    @router.api_route(f"{CALL_PATH}/{{room_id}}", methods=READ_METHODS)
    def call_page(room_id: str, request: Request) -> Response:
        if f"{CALL_PATH}/{room_id}" == START_LINK_PATH:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND)
        return page_shell.page(request)

    @router.websocket(WEBSOCKET_PATH)
    async def handle_websocket(websocket: WebSocket) -> None:
        await signaling_handler.handle_websocket(websocket)

    return router
