"""HopIn's Postgres accounts and sessions where webauth's store checks leave a duty open: a write to an account that
exists, the sweep of expired sessions and the erasure of one person."""

import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from webauth.ports import AccountKind
from webauth.postgres import SessionStoreError

from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from tests.stores.support.postgres_identity import PostgresStores
    from tests.stores.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.shared_stores, pytest.mark.integration]

SUBJECT = "subject"
SESSION_LIFETIME = timedelta(hours=1)
OTHER_SUBJECT = "other"


def seed_session(stores: PostgresStores, session_id: str, expires_at: datetime, subject: str = SUBJECT) -> None:
    stores.sessions.create(
        subject,
        session_id=session_id,
        now=expires_at - SESSION_LIFETIME,
        expires_at=expires_at,
        refresh_token=None,
        id_token=None,
        account_language=None,
        account_theme=None,
    )


@pytest.fixture
def seeded_account(postgres_stores: PostgresStores) -> PostgresStores:
    postgres_stores.accounts.create_for_subject(SUBJECT, "anna", "member", AccountKind.PERSON)
    return postgres_stores


def test_a_role_written_to_an_account_is_the_role_it_reads_back(seeded_account: PostgresStores) -> None:
    returned = seeded_account.accounts.set_role(SUBJECT, "admin")

    assert (returned.role, seeded_account.accounts.get(SUBJECT)) == ("admin", returned)


def test_a_kind_written_to_an_account_is_the_kind_it_reads_back(seeded_account: PostgresStores) -> None:
    returned = seeded_account.accounts.set_kind(SUBJECT, AccountKind.AGENT)

    assert (returned.kind, seeded_account.accounts.get(SUBJECT)) == (AccountKind.AGENT, returned)


def test_the_sweep_deletes_the_expired_sessions_and_keeps_the_live_ones(seeded_account: PostgresStores) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    seed_session(seeded_account, "expired", now - timedelta(minutes=1))
    seed_session(seeded_account, "live", now + timedelta(minutes=1))

    deleted = seeded_account.delete_expired(now)

    with seeded_account.session_transaction() as sessions:
        kept = [sessions.load(session_id) is not None for session_id in ("expired", "live")]
    assert (deleted, kept) == (1, [False, True])


def held_by(stores: PostgresStores, subject: str) -> tuple[bool, int]:
    """Whether the subject's account exists and how many sessions it holds."""
    with stores.session_transaction() as sessions:
        held_sessions = len(sessions.summaries_for_user(subject))
    return stores.account_of(subject) is not None, held_sessions


@pytest.fixture
def two_persons(seeded_account: PostgresStores) -> PostgresStores:
    """The subject with two sessions and another person with one."""
    seeded_account.accounts.create_for_subject(OTHER_SUBJECT, "ben", "member", AccountKind.PERSON)
    expires_at = datetime.now(UTC) + SESSION_LIFETIME
    seed_session(seeded_account, "first", expires_at)
    seed_session(seeded_account, "second", expires_at)
    seed_session(seeded_account, "others", expires_at, OTHER_SUBJECT)
    return seeded_account


def test_deleting_an_account_removes_it_and_its_sessions_and_counts_one(two_persons: PostgresStores) -> None:
    deleted = two_persons.delete_account(SUBJECT)

    assert (deleted, held_by(two_persons, SUBJECT)) == (1, (False, 0))


def test_deleting_an_account_leaves_another_persons_rows(two_persons: PostgresStores) -> None:
    two_persons.delete_account(SUBJECT)

    assert held_by(two_persons, OTHER_SUBJECT) == (True, 1)


def test_deleting_an_unknown_account_counts_zero_and_creates_nothing(two_persons: PostgresStores) -> None:
    deleted = two_persons.delete_account("ghost")

    assert (deleted, held_by(two_persons, "ghost")) == (0, (False, 0))


def test_a_second_delete_counts_zero(two_persons: PostgresStores) -> None:
    two_persons.delete_account(SUBJECT)

    assert two_persons.delete_account(SUBJECT) == 0


FAIL_ACCOUNT_DELETE = """
    CREATE FUNCTION refuse_account_delete() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'refused'; END
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER refuse_account_delete BEFORE DELETE ON accounts
        FOR EACH ROW EXECUTE FUNCTION refuse_account_delete()
"""
RESTORE_ACCOUNT_DELETE = "DROP TRIGGER refuse_account_delete ON accounts"


def test_a_database_failure_at_the_delete_changes_nothing_and_a_rerun_completes(
    two_persons: PostgresStores, empty_database: ScratchDatabase
) -> None:
    with empty_database.connect() as connection:
        connection.execute(FAIL_ACCOUNT_DELETE)
        with pytest.raises(SessionStoreError):
            two_persons.delete_account(SUBJECT)
        assert held_by(two_persons, SUBJECT) == (True, 2)
        connection.execute(RESTORE_ACCOUNT_DELETE)

    assert two_persons.delete_account(SUBJECT) == 1


def test_a_delete_waits_for_an_open_sign_in_entry_and_takes_the_session_that_entry_wrote_with_the_account(
    seeded_account: PostgresStores, empty_database: ScratchDatabase
) -> None:
    deleted: list[int] = []
    with seeded_account.sign_in_transaction() as entry:
        deleting = threading.Thread(target=lambda: deleted.append(seeded_account.delete_account(SUBJECT)))
        deleting.start()
        wait_for(lambda: empty_database.waiting_for_advisory_lock() > 0)
        assert deleted == []
        entry.sessions.create(
            SUBJECT,
            session_id="signed-in-meanwhile",
            now=datetime.now(UTC),
            expires_at=datetime.now(UTC) + SESSION_LIFETIME,
            refresh_token=None,
            id_token=None,
            account_language=None,
            account_theme=None,
        )
    deleting.join(WAIT_SECONDS)

    assert deleted == [1]
    assert held_by(seeded_account, SUBJECT) == (False, 0)
