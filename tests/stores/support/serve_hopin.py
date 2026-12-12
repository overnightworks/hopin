"""Starts `hopin serve` over the committed fixture page build, because the shared-stores job has no Node and no build.

The first argument is the page build's directory; the server's wiring is production's, except that the issuer's
metadata document comes from a fake issuer of the configured realm, in process, because the pod trusts an issuer at an
address no network answers. An optional second argument is the participation feature's wait for its first
subscription, in seconds, so a test of a start that never gets one ends in a moment instead of production's wait.

When `HOPIN_TEST_KEY_SET_FILE` names a file, the issuer's key set is that file's content, so a token the test signs
with its own issuer's key is admitted by this process.
"""

import os
import sys
from dataclasses import replace
from pathlib import Path

from webauth_testing import FakeIssuer

from hopin.agent.mcp import PLACE_SUBSCRIPTION_WAIT_SECONDS
from hopin.auth.sign_in import HopinIssuerCalls
from hopin.config.settings import RealmSettings, ServerSettings
from hopin.main import serve_on_migrated_database

page_build_directory, *subscription_wait = sys.argv[1:]
settings = ServerSettings()
realm = RealmSettings()
issuer = FakeIssuer(issuer=settings.oidc_issuer, client_id=realm.client_id)
issuer_calls = HopinIssuerCalls(fetch_provider_metadata=issuer.fetch_provider_metadata)
if key_set_file := os.environ.get("HOPIN_TEST_KEY_SET_FILE"):
    issuer_calls = replace(issuer_calls, fetch_key_set=lambda _url: Path(key_set_file).read_bytes())
serve_on_migrated_database(
    settings,
    realm,
    Path(page_build_directory),
    issuer_calls=issuer_calls,
    subscription_wait_seconds=float(subscription_wait[0]) if subscription_wait else PLACE_SUBSCRIPTION_WAIT_SECONDS,
)
