"""The one port `create_app` takes for accounts and sessions: the transactions webauth's routes and gate enter, the
account of a person for the people routes, its delete and the expiry sweep's delete. Production builds it over the
Postgres engine (`postgres.py`); only the in-thread tests build it over webauth's single-process stores."""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from datetime import datetime

    from webauth.ports import SessionRecordStore, SignInStores

    from hopin.stores.accounts import AccountRecord


class IdentityStores(Protocol):
    def sign_in_transaction(self) -> AbstractContextManager[SignInStores]:
        """One serialized sign-in entry, webauth's `SignInTransaction`."""

    def session_transaction(self) -> AbstractContextManager[SessionRecordStore]:
        """One transaction around a session read, webauth's `SessionTransaction`."""

    def account_of(self, subject: str) -> AccountRecord | None:
        """The subject's account, none for an unknown subject; it creates nothing."""

    def delete_account(self, subject: str) -> int:
        """Deletes the subject's account, which ends every session of it, in one sign-in entry; answers 1 for an
        account that was held and 0 for none."""

    def delete_expired(self, at: datetime) -> int:
        """Deletes every session that ended before `at` and returns how many went."""
