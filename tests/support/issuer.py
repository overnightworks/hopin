"""The issuer a test signs in against: webauth's fake, built for the app under test, with what only hopin's scenarios
add (a grant hold, the access token of a person's agent)."""

import json
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from webauth_testing import FakeIssuer

from hopin.auth.sign_in import HopinIssuerCalls
from tests.support.sign_in_settings import TEST_ISSUER, TEST_REALM

if TYPE_CHECKING:
    from collections.abc import Callable

    from webauth.oidc import TokenRequest

    from hopin.config.settings import ServerSettings
    from tests.support.sign_in_settings import SignInSettings

# The grant type of RFC 8693; webauth's relying party keeps its own copy private.
TOKEN_EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
TOKEN_LIFETIME_SECONDS = 300
GRANT_HOLD_CAP_SECONDS = 10


def build_issuer_at(
    issuer_url: str, client_id: str, client_secret: str | None = None, *, clock: Callable[[], float] = time.time
) -> FakeIssuer:
    """A fake issuer of the realm at `issuer_url`; `clock` is the wall clock the relying party runs on. The grants that
    carry a lifetime answer the scenario's own, never the fake's default."""
    issuer = FakeIssuer(issuer=issuer_url, client_id=client_id, client_secret=client_secret, clock=clock)
    issuer.workload_answer_members["expires_in"] = TOKEN_LIFETIME_SECONDS
    issuer.exchange_answer_members["expires_in"] = TOKEN_LIFETIME_SECONDS
    return issuer


def build_issuer(sign_in: SignInSettings, *, clock: Callable[[], float] = time.time) -> FakeIssuer:
    """The fake issuer of the app `sign_in` configures."""
    return build_issuer_at(sign_in.settings.oidc_issuer, TEST_REALM.client_id, sign_in.client_secret, clock=clock)


def person_claims(*, username: str, groups: list[str] | str | None) -> dict[str, object]:
    """The claims of a person who signs in: their username, and the groups claim unless `groups` is None."""
    return {"preferred_username": username, **({} if groups is None else {"groups": groups})}


def next_token(answer_members: dict[str, object]) -> str:
    """The access token the grant whose answer members these are answers with from now on."""
    token = secrets.token_urlsafe()
    answer_members["access_token"] = token
    return token


def refresh_token_for(issuer: FakeIssuer, subject: str) -> str:
    """A refresh token the issuer honours for the subject's grants, also after its use."""
    refresh_token = secrets.token_urlsafe()
    issuer.refresh_tokens[refresh_token] = subject
    return refresh_token


def grant_types(issuer: FakeIssuer) -> list[str]:
    """The grant type of each request the issuer has answered, in order."""
    return [request.form["grant_type"] for request in issuer.requests]


def grant_groups(issuer: FakeIssuer, subject: str, groups: tuple[str, ...]) -> None:
    """The group paths the ID token of the subject's grants holds."""
    issuer.subject_claims[subject]["groups"] = list(groups)


def issuer_calls(issuer: FakeIssuer, *, monotonic_clock: Callable[[], float] = time.monotonic) -> HopinIssuerCalls:
    """The relying party's calls to the issuer, the one at start included, answered by `issuer`."""
    return HopinIssuerCalls(
        fetch_provider_metadata=issuer.fetch_provider_metadata,
        post_token_request=issuer.post_token_request,
        fetch_key_set=issuer.fetch_key_set,
        monotonic_clock=monotonic_clock,
    )


def discovery_document(issuer: FakeIssuer) -> dict[str, str]:
    """The metadata document the fake issuer answers; the fake answers the same for any URL it is asked."""
    return json.loads(issuer.fetch_provider_metadata(""))


def issuer_calls_serving(
    issuer: FakeIssuer, rewrite: Callable[[dict[str, object]], dict[str, object]]
) -> HopinIssuerCalls:
    """The calls of `issuer`, whose metadata document the start reads as `rewrite` makes it."""

    def fetch_rewritten_document(url: str) -> bytes:
        return json.dumps(rewrite(json.loads(issuer.fetch_provider_metadata(url)))).encode()

    return replace(issuer_calls(issuer), fetch_provider_metadata=fetch_rewritten_document)


def end_session_url(issuer: FakeIssuer) -> str:
    """Where the issuer's discovery document sends a person to end their single sign-on session."""
    return discovery_document(issuer)["end_session_endpoint"]


def issuer_calls_at(settings: ServerSettings) -> HopinIssuerCalls:
    """The calls of a fake issuer of the realm `settings` names, for a test that starts the app and signs nobody in."""
    return issuer_calls(build_issuer_at(settings.oidc_issuer, TEST_REALM.client_id))


@dataclass(frozen=True)
class GrantHold:
    """Parks every grant `hold_grants` selects by type and scope: `parked` is set when one waits and `release` lets
    them all go on."""

    parked: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)


def hold_grants(issuer: FakeIssuer, grant_type: str, *, scope: str | None = None) -> GrantHold:
    """Park every later grant of this type, and of this scope when one is named, until the hold is released."""
    hold = GrantHold()
    earlier: Callable[[TokenRequest], object] = issuer.before_exchange

    def park(request: TokenRequest) -> None:
        earlier(request)
        if request.form["grant_type"] == grant_type and scope in (None, request.form.get("scope")):
            hold.parked.set()
            assert hold.release.wait(GRANT_HOLD_CAP_SECONDS), f"a held {grant_type} grant was never released"

    issuer.before_exchange = park
    return hold


def agent_access_token(
    issuer: FakeIssuer,
    subject: str,
    *,
    audience: str | list[str],
    authorized_party: str,
    scope: str,
    groups: tuple[str, ...],
    issuer_url: str = TEST_ISSUER,
    issued_at: int | None = None,
    lifetime_seconds: int = TOKEN_LIFETIME_SECONDS,
    extra_claims: dict[str, object] | None = None,
) -> str:
    """A signed access token (RFC 9068) of a person's agent from the issuer at `issuer_url`, valid for
    `lifetime_seconds` from `issued_at`; `extra_claims` add or replace claims."""
    issued = int(time.time()) if issued_at is None else issued_at
    claims = {
        "iss": issuer_url,
        "sub": subject,
        "aud": audience,
        "azp": authorized_party,
        "scope": scope,
        "groups": list(groups),
        "iat": issued,
        "exp": issued + lifetime_seconds,
        **(extra_claims or {}),
    }
    return issuer.sign(claims, header={"typ": "at+jwt"})
