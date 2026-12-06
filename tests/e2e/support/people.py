import itertools
from http.cookies import Morsel, SimpleCookie
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Any

import pytest
from starlette.responses import Response
from webauth.cookies import issue_session_cookies

if TYPE_CHECKING:
    from pydantic import SecretStr
    from webauth.config import WebAuthConfig

    from tests.e2e.support.server import RunningServer
    from tests.support.signed_in import SignedInMember

# Every e2e person gets an address of their own from this private range, as behind a proxy.
PERSON_ADDRESS_BASE = IPv4Address("10.0.0.0")
person_address_offsets = itertools.count(1)

DESKTOP = {"viewport": {"width": 1280, "height": 800}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}

FORM_FACTORS = [pytest.param(DESKTOP, id="desktop"), pytest.param(PHONE, id="phone")]

SMALL_PHONE_LANDSCAPE = {"viewport": {"width": 568, "height": 320}, "is_mobile": True, "has_touch": True}


def stored_id_token(e2e_server: RunningServer, member: SignedInMember) -> SecretStr:
    """The ID token the server stored for the member's session."""
    stored = e2e_server.stores.sessions.load(member.session.session_id)
    assert stored is not None
    return stored.id_token


def playwright_cookies(session_id: str, config: WebAuthConfig, host: str) -> list[dict[str, Any]]:
    """The cookies webauth issues for a session, in the form Playwright's `add_cookies` takes."""
    response = Response()
    issue_session_cookies(response, session_id, config)
    return [
        playwright_cookie(name, morsel, config, host)
        for header in response.headers.getlist("set-cookie")
        for name, morsel in SimpleCookie(header).items()
    ]


def playwright_cookie(name: str, morsel: Morsel[str], config: WebAuthConfig, host: str) -> dict[str, Any]:
    expires = int(config.wall_clock()) + int(morsel["max-age"])
    # The URL form of add_cookies is refused for a __Host- name, so the cookie goes in by domain and path.
    return {
        "name": name,
        "value": morsel.value,
        "domain": host,
        "path": morsel["path"],
        "secure": bool(morsel["secure"]),
        "httpOnly": bool(morsel["httponly"]),
        "sameSite": morsel["samesite"].capitalize(),
        "expires": expires,
    }
