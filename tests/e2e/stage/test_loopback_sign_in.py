from typing import TYPE_CHECKING

import pytest

from tests.e2e.support.drive_hopin import HOST
from tests.e2e.support.server import loopback_sign_in

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.e2e

DRIVE_ISSUER = "https://issuer.drive.localhost:8443/realms/drive"


def test_a_loopback_sign_in_builds_its_realm_at_the_given_issuer_and_is_reached_as_the_named_host(
    tmp_path: Path,
) -> None:
    loopback = loopback_sign_in(tmp_path, HOST, DRIVE_ISSUER)
    try:
        assert loopback.sign_in.settings.oidc_issuer == DRIVE_ISSUER
        assert loopback.sign_in.settings.public_origin == f"https://{HOST}:{loopback.port}"
    finally:
        loopback.listener.close()
