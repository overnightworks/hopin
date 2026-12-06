from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

from hopin.config.constants import ACCOUNT_CONSOLE_PATH, ACCOUNT_PATH, READ_METHODS


class AccountName(BaseModel):
    name: str


def create_account_router(oidc_issuer: str) -> APIRouter:
    router = APIRouter()

    @router.api_route(ACCOUNT_PATH, methods=READ_METHODS)
    def account(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> AccountName:
        return AccountName(name=user.username)

    # The target comes from configuration, never from the request, so the redirect cannot be steered elsewhere.
    @router.api_route(ACCOUNT_CONSOLE_PATH, methods=READ_METHODS)
    def account_console() -> RedirectResponse:
        return RedirectResponse(f"{oidc_issuer}/account", status_code=303)

    return router
