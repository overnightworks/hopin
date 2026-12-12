"""The identity provider of the joint drive: an HTTPS issuer that exists only in the drive, signing with a key it
generated at run time, for Skat's client alone. `/auth` shows a page and redirects only after a click, so a person can
close the sign-in window before it finishes; it offers three members of `/apps/skat` and a person who holds no group.

    python -m tests.e2e.support.drive_issuer --port N --certificate F --key F --issuer URL --client-secret-file F
"""

import argparse
import html
import json
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit

import uvicorn
from pydantic import SecretStr
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route
from webauth.oidc import TokenRequest

from tests.support.issuer import build_issuer_at, person_claims
from tests.support.sign_in_settings import TEST_REALM

if TYPE_CHECKING:
    from starlette.requests import Request

LOGIN_GROUP = "/apps/skat"
ACCOUNTS = {
    "member": ("drive-member", [LOGIN_GROUP], "Ada Member"),
    "second-member": ("drive-second-member", [LOGIN_GROUP], "Ben Member"),
    "third-member": ("drive-third-member", [LOGIN_GROUP], "Cleo Member"),
    "outsider": ("drive-outsider", [], "Otto Outsider"),
}
APPROVE_SUFFIX = "/approve"
ACCOUNT_FIELD = "account"
REDIRECT_HOST_SUFFIX = ".drive.localhost"

APPROVAL_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Drive sign-in</title></head><body>
<h1>Sign in to the drive</h1>
<p>This is the drive's own issuer. Choose who signs in.</p>
__FORMS__
</body></html>"""


def skat_realm_environment() -> dict[str, str]:
    """The REALM_* settings of a Skat that signs people in at this issuer: the client id the issuer's tokens name, the
    group its members hold, and names for the agent path the drive does not use."""
    return {
        "REALM_CLIENT_ID": TEST_REALM.client_id,
        "REALM_LOGIN_GROUP": LOGIN_GROUP,
        "REALM_MCP_GROUP": f"{LOGIN_GROUP}/mcp",
        "REALM_MCP_SCOPE": TEST_REALM.mcp_scope,
        "REALM_AGENT_GROUP": str(TEST_REALM.agent_group),
        "REALM_MCP_CLIENT_ID": TEST_REALM.mcp_client_id,
    }


def _approval_form(approve_url: str, parameters: list[tuple[str, str]], account: str, label: str) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(name)}" value="{html.escape(value)}">' for name, value in parameters
    )
    return (
        f'<form method="get" action="{html.escape(approve_url)}">{hidden}'
        f'<input type="hidden" name="{ACCOUNT_FIELD}" value="{account}">'
        f'<button type="submit" id="approve-{account}">{html.escape(label)}</button></form>'
    )


def _path_of(document: dict[str, str], member: str) -> str:
    return urlsplit(document[member]).path


def drive_issuer_app(issuer_url: str, client_secret: str) -> Starlette:
    """The issuer's routes at the paths its own discovery document names, and the document at the standard place."""
    issuer = build_issuer_at(issuer_url, TEST_REALM.client_id, client_secret)
    # The path is the issuer's own value, OpenID Connect Discovery 1.0 section 4, not webauth's.
    discovery_url = f"{issuer_url}/.well-known/openid-configuration"
    document = json.loads(issuer.fetch_provider_metadata(discovery_url))
    authorization_path = _path_of(document, "authorization_endpoint")
    approve_path = authorization_path + APPROVE_SUFFIX

    async def discovery(_request: Request) -> Response:
        return Response(issuer.fetch_provider_metadata(discovery_url), media_type="application/json")

    async def authorize(request: Request) -> Response:
        parameters = parse_qsl(request.url.query)
        forms = "".join(
            _approval_form(approve_path, parameters, account, f"Approve as {name}")
            for account, (_, _, name) in ACCOUNTS.items()
        )
        return HTMLResponse(APPROVAL_PAGE.replace("__FORMS__", forms))

    async def approve(request: Request) -> Response:
        parameters = [(name, value) for name, value in parse_qsl(request.url.query) if name != ACCOUNT_FIELD]
        account = request.query_params.get(ACCOUNT_FIELD, "")
        redirect_uri = dict(parameters).get("redirect_uri", "")
        if account not in ACCOUNTS or not (urlsplit(redirect_uri).hostname or "").endswith(REDIRECT_HOST_SUFFIX):
            return Response("unknown account or redirect", status_code=400)
        subject, groups, username = ACCOUNTS[account]
        callback_query = issuer.authorize(
            f"?{urlencode(parameters)}", subject=subject, claims=person_claims(groups=groups, username=username)
        )
        return RedirectResponse(f"{redirect_uri}?{callback_query}", status_code=302)

    async def token(request: Request) -> Response:
        form = dict(parse_qsl((await request.body()).decode()))
        answer = issuer.post_token_request(
            TokenRequest(str(request.url), form, SecretStr(request.headers.get("authorization", "")))
        )
        return Response(answer.body, status_code=answer.status, media_type="application/json")

    async def certificates(_request: Request) -> Response:
        return Response(issuer.fetch_key_set(""), media_type="application/json")

    async def logout(request: Request) -> Response:
        issuer.end_sso_session()
        target = request.query_params.get("post_logout_redirect_uri", "")
        if (urlsplit(target).hostname or "").endswith(REDIRECT_HOST_SUFFIX):
            return RedirectResponse(target, status_code=302)
        return HTMLResponse("<p>Signed out of the drive.</p>")

    return Starlette(
        routes=[
            Route(urlsplit(discovery_url).path, discovery),
            Route(authorization_path, authorize),
            Route(approve_path, approve),
            Route(_path_of(document, "token_endpoint"), token, methods=["POST"]),
            Route(_path_of(document, "jwks_uri"), certificates),
            Route(_path_of(document, "end_session_endpoint"), logout),
        ]
    )


def main(arguments: list[str]) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--certificate", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--client-secret-file", required=True)
    options = parser.parse_args(arguments)
    secret = Path(options.client_secret_file).read_text().strip()
    uvicorn.run(
        drive_issuer_app(options.issuer, secret),
        host="127.0.0.1",
        port=options.port,
        ssl_certfile=options.certificate,
        ssl_keyfile=options.key,
        log_level="warning",
    )


if __name__ == "__main__":
    import sys

    main(sys.argv[1:])
