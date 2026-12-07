import threading
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from webauth_testing.single_process_stores import (
    SingleProcessAccountStore,
    SingleProcessSessionStore,
    SingleProcessSignInTransaction,
)

from hopin.auth.sign_in import LoggingAuditSink
from hopin.participation.voice import StoredVoice, VoiceStore
from hopin.stores.accounts import AccountRecord

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager
    from datetime import datetime

    from webauth.ports import (
        AccountKind,
        AuditSink,
        SessionRecord,
        SessionRecordStore,
        SessionTransaction,
        SignInStores,
    )
    from webauth_testing.single_process_stores import StoredAccount


def session_transaction_of(sessions: SessionRecordStore) -> SessionTransaction:
    """The one transaction every session read opens; the in-memory store commits each call itself."""
    return lambda: nullcontext(sessions)


class _AccountsWithout:
    """The account store of a sign-in entry, answering none for a subject whose account was deleted until a sign-in
    creates it afresh; every other call goes to webauth's store."""

    def __init__(self, accounts: SingleProcessAccountStore, deleted: set[str]) -> None:
        self._accounts = accounts
        self._deleted = deleted

    def get(self, user_id: str) -> StoredAccount | None:
        return None if user_id in self._deleted else self._accounts.get(user_id)

    def create_for_subject(self, subject: str, username: str, role: str, kind: AccountKind) -> StoredAccount:
        self._deleted.discard(subject)
        return self._accounts.create_for_subject(subject, username, role, kind)

    def __getattr__(self, name: str) -> object:
        return getattr(self._accounts, name)


class InThreadIdentity:
    """webauth's single-process stores behind `IdentityStores`, for the tests that run the app in one process.

    A test seeds `accounts` and `sessions`, and may replace `sessions` with a watching wrapper the app then reads.
    webauth's single-process account store has no delete, so a deleted subject is remembered here: `account_of` and
    the sign-in entry's account store answer none for it until a sign-in creates the subject afresh. A test reads an
    erasure's outcome through `account_of` and the routes, never through `accounts.get`, and a sign-in entry that
    rolls back after a delete leaves the subject deleted. The cascade of a session that arises after webauth's
    session step is proven over Postgres.
    """

    def __init__(self, audit: AuditSink) -> None:
        self.accounts = SingleProcessAccountStore()
        self.sessions = SingleProcessSessionStore(self.accounts)
        self.transaction = SingleProcessSignInTransaction(self.sessions, audit=audit)
        self._deleted: set[str] = set()

    @contextmanager
    def sign_in_transaction(self) -> Iterator[SignInStores]:
        with self.transaction() as stores:
            yield replace(stores, accounts=_AccountsWithout(stores.accounts, self._deleted))

    def session_transaction(self) -> AbstractContextManager[SessionRecordStore]:
        return nullcontext(self.sessions)

    def account_of(self, subject: str) -> AccountRecord | None:
        account = None if subject in self._deleted else self.accounts.get(subject)
        return (
            None
            if account is None
            else AccountRecord(id=account.id, username=account.username, role=account.role, kind=account.kind)
        )

    def delete_account(self, subject: str) -> int:
        held = self.account_of(subject) is not None
        if held:
            self._deleted.add(subject)
        return int(held)

    def delete_expired(self, at: datetime) -> int:
        return self.sessions.delete_expired(at)


def single_process_stores(audit: AuditSink | None = None) -> InThreadIdentity:
    """The in-thread tests' identity; a test that needs another audit sink passes it."""
    return InThreadIdentity(LoggingAuditSink() if audit is None else audit)


@dataclass(frozen=True)
class SessionHold:
    """Parks the loads of one session: `parked` is set when one waits, `release` lets it go on."""

    parked: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)


class WatchedSessions:
    """The session store, noting every load by session id and, for a session it is told to, holding or failing the
    load; everything else goes to the real store."""

    def __init__(self, sessions: SessionRecordStore) -> None:
        self._sessions = sessions
        self.loaded: list[str] = []
        self._failing: set[str] = set()
        self._holds: dict[str, SessionHold] = {}

    def fail_loads_of(self, session_id: str) -> None:
        self._failing.add(session_id)

    def hold_loads_of(self, session_id: str) -> SessionHold:
        hold = SessionHold()
        self._holds[session_id] = hold
        return hold

    def load(self, session_id: str) -> SessionRecord | None:
        self.loaded.append(session_id)
        if session_id in self._failing:
            raise ConnectionError
        if (hold := self._holds.get(session_id)) is not None:
            hold.parked.set()
            hold.release.wait(timeout=10)
        return self._sessions.load(session_id)

    def __getattr__(self, name: str) -> object:
        return getattr(self._sessions, name)


class WatchedVoices(VoiceStore):
    """The voice store, counting the sounds opened in it: the speaking path opens a sentence's sound just before it
    queues the sentence, in the same step of the app's loop, so a step run on the loop after the count rose finds it
    queued. A sound is released in the step that ends its sentence, which the count of releases also tells."""

    def __init__(self) -> None:
        super().__init__()
        self._count = threading.Condition()
        self.stored = 0
        self.released = 0

    def open(self, room_id: str, speaker: str) -> StoredVoice:
        stored = super().open(room_id, speaker)
        with self._count:
            self.stored += 1
            self._count.notify_all()
        return stored

    def release(self, voice_id: str) -> None:
        super().release(voice_id)
        with self._count:
            self.released += 1
            self._count.notify_all()

    def wait_for(self, stored: int, timeout_seconds: float) -> None:
        with self._count:
            if not self._count.wait_for(lambda: self.stored >= stored, timeout_seconds):
                raise TimeoutError(f"{stored} sounds were not stored in {timeout_seconds} seconds")

    def wait_for_released(self, released: int, timeout_seconds: float) -> None:
        with self._count:
            if not self._count.wait_for(lambda: self.released >= released, timeout_seconds):
                raise TimeoutError(f"{released} sounds were not released in {timeout_seconds} seconds")


async def sound_of(voice: StoredVoice | None) -> bytes | None:
    """What a reader of the voice gets from its start to its end, or nothing for no voice."""
    return None if voice is None else b"".join([chunk async for chunk in voice.read()])
