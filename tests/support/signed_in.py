import secrets
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from pydantic import SecretStr
from webauth.admission import AppRole
from webauth.ports import AccountKind
from webauth.testing import SignedInSession, signed_in_session

from tests.support.sign_in_settings import TEST_PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from webauth.config import WebAuthConfig
    from webauth.ports import AccountTheme
    from webauth.testing.single_process_stores import StoredAccount

    from tests.support.stores import InThreadIdentity

SUBJECT_BYTES = 12


@dataclass(frozen=True)
class SignedInMember:
    """A member's account and the session webauth's test helper opened for it."""

    account: StoredAccount
    session: SignedInSession = field(repr=False)


def handshake_headers(member: SignedInMember | None, origin: str | None = TEST_PUBLIC_ORIGIN) -> dict[str, str]:
    """The headers of a socket handshake: the origin, and the member's cookies when there is one."""
    headers = {} if origin is None else {"origin": origin}
    if member is not None:
        headers["cookie"] = member.session.cookie_header
    return headers


def browser_handshake_headers(cookies: Mapping[str, str]) -> dict[str, str]:
    """The headers of a socket handshake from a browser that holds these cookies, as a sign-in callback set them."""
    return {"origin": TEST_PUBLIC_ORIGIN, "cookie": "; ".join(f"{name}={value}" for name, value in cookies.items())}


def new_account(stores: InThreadIdentity) -> StoredAccount:
    """A member's account under a fresh subject."""
    suffix = secrets.token_hex(SUBJECT_BYTES)
    return stores.accounts.create_for_subject(
        f"subject-{suffix}", f"member-{suffix}", role=AppRole.USER, kind=AccountKind.PERSON
    )


def signed_in_member(
    stores: InThreadIdentity,
    config: WebAuthConfig,
    *,
    account: StoredAccount | None = None,
    refresh_token: str | None = None,
    account_language: str | None = None,
    account_theme: AccountTheme | None = None,
    opened_at: datetime | None = None,
) -> SignedInMember:
    """A member signed in as sign-in opens a session: webauth's `signed_in_session` for `account`, or for a fresh one.

    The account row is HopIn's, which webauth's helper takes as an existing id. With `account` the session is a
    further device of that account. Without `refresh_token` the session holds none, as one opened before HopIn kept
    them. `account_language` is the tag and `account_theme` the choice of light or dark the issuer gave at sign-in.
    With `opened_at` the session is opened as if the config's clock read that instant, which makes it older, or already
    expired; the app keeps its own clock.
    """
    if account is None:
        account = new_account(stores)
    session = signed_in_session(
        stores.sign_in_transaction,
        config if opened_at is None else replace(config, wall_clock=opened_at.timestamp),
        account.id,
        refresh_token=None if refresh_token is None else SecretStr(refresh_token),
        id_token=SecretStr(secrets.token_urlsafe()),
        account_language=account_language,
        account_theme=account_theme,
    )
    return SignedInMember(account=account, session=session)


def an_older_session(
    stores: InThreadIdentity,
    config: WebAuthConfig,
    member: SignedInMember,
    *,
    refresh_token: str,
    account_language: str | None = None,
    account_theme: AccountTheme | None = None,
):
    """The stored row of a further session of the member's account, opened an hour before the current one."""
    current = stores.sessions.load(member.session.session_id)
    older = signed_in_member(
        stores,
        config,
        account=member.account,
        refresh_token=refresh_token,
        account_language=account_language,
        account_theme=account_theme,
        opened_at=current.created_at - timedelta(hours=1),
    )
    return stores.sessions.load(older.session.session_id)
