"""What HopIn holds of a person, for webauth's people routes (the `people` of `WebAuth.install`).

webauth owns the routes, the caller check, the export's ZIP, both erasure bodies, the person's sessions and the log
line; this module supplies the account, the call side's seats and calls and what the call's features hold, through
`webauth.ports.PersonHoldings`. webauth calls it on a worker thread; the call side lives on the event loop and is
reached with `anyio.from_thread.run`. The erasure takes the account first and then the call side, because a seat
closed while its session lives is re-opened by the page's reconnect.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING, override

import anyio.from_thread
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from webauth.ports import (
    HeldExport,
    KindCount,
    OthersAction,
    OthersCount,
    PersonCounts,
    PersonHoldings,
    StoreUnavailableError,
    Withheld,
    WithheldReason,
)

from hopin.signaling.features import PersonPart

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from webauth.ports import ExportValue

    from hopin.signaling.handler import CallHoldings, SignalingHandler
    from hopin.stores.identity import IdentityStores

ACCOUNT_DATA_KEY = "account"
SEATS_DATA_KEY = "seats"
ACCOUNT_KIND = "account"
SEAT_KIND = "seat"
CALL_KIND = "call"
# The names label withheld kinds; none is a credential.
RESUME_TOKEN_KIND = "resume_token"  # noqa: S105 - label of a withheld kind and no credential
CALL_REPLAY_FRAME_KIND = "call_replay_frame"


class HopinHoldings(PersonHoldings):
    """HopIn's `PersonHoldings`: the account through `IdentityStores`, the call side through the signaling handler."""

    def __init__(self, identity: IdentityStores, signaling: SignalingHandler) -> None:
        self._identity = identity
        self._signaling = signaling

    def export(self, subject: str) -> HeldExport:
        account = self._identity.account_of(subject)
        held = self._read_call_side(subject)
        data: dict[str, Sequence[ExportValue]] = {
            SEATS_DATA_KEY: [{"call_id": seat.call_id, "host": seat.host} for seat in held.seats]
        }
        own = PersonPart(
            data=data,
            withheld=(
                Withheld(RESUME_TOKEN_KIND, len(held.seats), WithheldReason.SECRET),
                Withheld(CALL_REPLAY_FRAME_KIND, sum(seat.replay_frames for seat in held.seats), WithheldReason.OTHERS),
            ),
        )
        listed = PersonPart.merged([own, held.features])
        account_data: dict[str, ExportValue] = (
            {} if account is None else {ACCOUNT_DATA_KEY: {"name": account.username, "role": account.role}}
        )
        return HeldExport(data={**account_data, **listed.data}, withheld=listed.withheld, files=())

    def census(self, subject: str) -> PersonCounts:
        account = self._identity.account_of(subject)
        return _counts(int(account is not None), self._read_call_side(subject))

    @contextmanager
    @override
    def stop_work(self, subject: str) -> Iterator[tuple[KindCount, ...]]:
        """Nothing runs for a person outside a call: a quiz run and an agent's session end with the person's part of
        the call, so an erasure never finds work to wait for."""
        yield ()

    def erase(self, subject: str) -> PersonCounts:
        deleted = self._identity.delete_account(subject)
        return _counts(deleted, anyio.from_thread.run(self._signaling.erase, subject))

    def _read_call_side(self, subject: str) -> CallHoldings:
        """A call store that cannot be reached answers before anything has changed, which webauth answers with 503."""
        try:
            return anyio.from_thread.run(self._signaling.holdings_of, subject)
        except (RedisConnectionError, RedisTimeoutError) as lost:
            raise StoreUnavailableError("The call store cannot be reached") from lost


def _counts(accounts: int, held: CallHoldings) -> PersonCounts:
    return PersonCounts(
        kinds=(KindCount(ACCOUNT_KIND, accounts), KindCount(SEAT_KIND, len(held.seats)), *held.features.kinds),
        affects_others=(OthersCount(CALL_KIND, held.calls, OthersAction.END), *held.features.affects_others),
    )
