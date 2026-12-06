import itertools
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pydantic import SecretStr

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
