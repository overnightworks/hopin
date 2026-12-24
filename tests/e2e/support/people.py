import itertools
import json
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page, Route
    from pydantic import SecretStr

    from tests.e2e.support.server import RunningServer
    from tests.support.signed_in import SignedInMember

# Every e2e person gets an address of their own from this private range, as behind a proxy.
PERSON_ADDRESS_BASE = IPv4Address("10.0.0.0")
person_address_offsets = itertools.count(1)

DESKTOP = {"viewport": {"width": 1280, "height": 800}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}

FORM_FACTORS = [pytest.param(DESKTOP, id="desktop"), pytest.param(PHONE, id="phone")]

# A wide window whose five tiles are each larger than the two limits under which an agent's chips stand in one row.
LARGE_DESKTOP = {"viewport": {"width": 1440, "height": 900}}

# A window whose five tiles are each wider than 300px and lower than 200px.
WIDE_LOW_TILES = {"viewport": {"width": 980, "height": 900}}

# Phones whose four tiles are each about 200px and about 130px high, as low as those of six and of nine on a larger one.
SHORT_PHONE = {"viewport": {"width": 390, "height": 568}, "is_mobile": True, "has_touch": True}
SHORTEST_PHONE = {"viewport": {"width": 390, "height": 420}, "is_mobile": True, "has_touch": True}

SMALL_PHONE_LANDSCAPE = {"viewport": {"width": 568, "height": 320}, "is_mobile": True, "has_touch": True}
# Phones upright and on their side, whose five tiles are about as narrow or low as those of two people and four agents.
NARROW_PHONE = {"viewport": {"width": 360, "height": 740}, "is_mobile": True, "has_touch": True}
PHONE_LANDSCAPE = {"viewport": {"width": 844, "height": 390}, "is_mobile": True, "has_touch": True}
SHORT_PHONE_LANDSCAPE = {"viewport": {"width": 667, "height": 375}, "is_mobile": True, "has_touch": True}

# The narrowest phones, whose five tiles are about 150px wide: about 190px high, and about 125px high.
NARROWEST_PHONE = {"viewport": {"width": 320, "height": 736}, "is_mobile": True, "has_touch": True}
NARROWEST_SHORT_PHONE = {"viewport": {"width": 320, "height": 540}, "is_mobile": True, "has_touch": True}
# A narrower window, whose five tiles are about 140px by 130px: an agent's name leaves the AI mark no room there.
NARROWER_SHORT_WINDOW = {"viewport": {"width": 300, "height": 556}, "is_mobile": True, "has_touch": True}

# A short window whose four tiles are each about 120px by 70px, about as those of nine on a phone on its side.
NARROW_SHORT_LANDSCAPE = {"viewport": {"width": 640, "height": 306}, "is_mobile": True, "has_touch": True}


def stored_id_token(e2e_server: RunningServer, member: SignedInMember) -> SecretStr:
    """The ID token the server stored for the member's session."""
    stored = e2e_server.stores.sessions.load(member.session.session_id)
    assert stored is not None
    return stored.id_token


def end_the_session_and_answer_401(
    e2e_server: RunningServer, member_of: Callable[[Page], SignedInMember], person: Page
) -> Callable[[Route], None]:
    """A route handler that ends the person's session on the server and answers the request with 401."""

    def handler(route: Route) -> None:
        e2e_server.stores.sessions.delete(member_of(person).session.session_id)
        route.fulfill(status=401, body=json.dumps({}))

    return handler
