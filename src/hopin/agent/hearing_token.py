"""The tokens HopIn holds for an agent with an account of its own, each exchanged for the scopes of one use from the
token of an admitted request of the agent: the one for the services it hears and speaks through and, where HopIn opens
video sessions, the one for the video service."""

import asyncio
import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from logline import StepTimer
from webauth.middleware import exchanged_access_token
from webauth.oidc import OidcRefusal

from hopin.agent.issuer_error import refusal_reason
from hopin.participation.person import Person

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import SecretStr
    from starlette.requests import HTTPConnection
    from webauth.oidc import ExchangedAccess

    from hopin.signaling.scheduler import DeadlineKind, Deadlines, Scheduler

_STEPS: Final = logging.getLogger(__name__)


async def exchange_step(
    connection: HTTPConnection, scopes: tuple[str, ...], wall_clock: Callable[[], float]
) -> ExchangedAccess | OidcRefusal:
    """The token an RFC 8693 exchange of the token the request presented yields for the scopes, under the
    `token_exchange.ended` step; a refusal ends the step `refused` with the issuer's closed error code."""
    async with StepTimer("token_exchange.ended", _STEPS) as step:
        asked_at = int(wall_clock())
        exchanged = await exchanged_access_token(connection, scopes=scopes)
        if isinstance(exchanged, OidcRefusal):
            step.refuse(refusal_reason(exchanged))
        else:
            step.add(expires_in=exchanged.expires_at - asked_at)
    return exchanged


@dataclass(frozen=True)
class _Holding:
    access_token: SecretStr = field(repr=False)
    renews_at: float
    lapses_at: float


@dataclass(eq=False)
class _Exchange:
    """One exchange in flight: `over` is set once it has returned or `forget` has dropped it."""

    over: asyncio.Event = field(default_factory=asyncio.Event)
    forgotten: bool = False


class HearingTokens:
    """Holds at most one exchanged token per agent for the keeper's scopes, in memory only, until it expires.

    An exchange needs the token of an admitted call, and a call of a live agent comes at least once per lease. A held
    token is renewed by the first call within a lease of its expiry, or within the second half of its life when the
    issuer granted it for less than two leases, so each token is renewed once, however short its life. A call that
    finds a valid token held is served at once and its renewal runs after it on the scheduler; only a call that finds
    none waits on the exchange. The opening of a video session waits for an exchange in flight (`token_for_opening`),
    and a call renews the video token only while one is held (`renew`). The deadlines of the keeper's kind drop a token
    at its expiry, whether or not the agent calls again, and then `on_lapse`'s handler runs. A refusal is not retried
    for a lease, and at most one exchange per agent is in flight. With no scopes nothing is exchanged. Times run on the
    deadlines' clock, and the wall clock only turns the issuer's expiry into seconds from now."""

    def __init__(
        self,
        scopes: tuple[str, ...],
        *,
        kind: DeadlineKind,
        lease_seconds: float,
        deadlines: Deadlines,
        scheduler: Scheduler,
        wall_clock: Callable[[], float],
    ) -> None:
        self._scopes = scopes
        self._lease_seconds = lease_seconds
        self._deadlines = deadlines
        self._kind = kind
        deadlines.register(kind, self._release)
        self._lapsed: Callable[[Person], None] | None = None
        self._scheduler = scheduler
        self._wall_clock = wall_clock
        self._holdings: dict[Person, _Holding] = {}
        self._refused_until: dict[Person, float] = {}
        self._in_flight: dict[Person, _Exchange] = {}

    def on_lapse(self, handler: Callable[[Person], None]) -> None:
        """Set the handler that runs once a held token has lapsed and been dropped."""
        self._lapsed = handler

    def held(self, person: Person) -> SecretStr | None:
        """The token exchanged for the agent, or none when it holds nothing or the token has expired."""
        holding = self._holdings.get(person)
        if holding is None or holding.lapses_at <= self._deadlines.now():
            return None
        return holding.access_token

    async def keep(self, person: Person, connection: HTTPConnection) -> None:
        """Exchange the token the agent's admitted request presents when due, after the request when a valid token is
        held; a refusal is logged, not raised."""
        if not self._scopes:
            return
        self._forget_lapsed_refusals()
        if not self._is_due(person):
            return
        exchange = _Exchange()
        self._in_flight[person] = exchange
        if self.held(person) is None:
            await self._exchange(person, exchange, connection)
        else:
            self._scheduler.call_later(0, partial(self._exchange, person, exchange, connection))

    async def renew(self, person: Person, connection: HTTPConnection) -> None:
        """`keep` for a token that is held, so a call renews it and none held leads to no exchange and no wait."""
        if self.held(person) is not None:
            await self.keep(person, connection)

    async def token_for_opening(self, person: Person, connection: HTTPConnection) -> SecretStr | None:
        """The token an opening presents: the one held once no exchange of the agent is in flight, else the one an
        exchange of this request's token yields. None when the exchange is refused, also within a lease of a refusal, or
        when `forget` came while this waited or exchanged."""
        while (exchange := self._in_flight.get(person)) is not None:
            await exchange.over.wait()
            if exchange.forgotten:
                return None
        if self.held(person) is None:
            await self.keep(person, connection)
        return self.held(person)

    def forget(self, person: Person) -> None:
        """Drop everything held for the agent; an exchange in flight finds its ticket gone and keeps nothing."""
        self._holdings.pop(person, None)
        self._refused_until.pop(person, None)
        if (exchange := self._in_flight.pop(person, None)) is not None:
            exchange.forgotten = True
            exchange.over.set()
        self._deadlines.cancel(self._kind, person.key)

    async def _exchange(self, person: Person, exchange: _Exchange, connection: HTTPConnection) -> None:
        if self._in_flight.get(person) is not exchange:
            return
        try:
            exchanged = await exchange_step(connection, self._scopes, self._wall_clock)
        finally:
            wanted = self._in_flight.get(person) is exchange
            if wanted:
                del self._in_flight[person]
            exchange.over.set()
        if not wanted:
            return
        if isinstance(exchanged, OidcRefusal):
            self._refused_until[person] = self._deadlines.now() + self._lease_seconds
            return
        self._hold(person, exchanged.access_token, max(0.0, exchanged.expires_at - self._wall_clock()))

    def _hold(self, person: Person, access_token: SecretStr, seconds_left: float) -> None:
        self._deadlines.set(self._kind, person.key, seconds_left)
        now = self._deadlines.now()
        renewal_window = min(self._lease_seconds, seconds_left / 2)
        self._holdings[person] = _Holding(access_token, now + seconds_left - renewal_window, now + seconds_left)

    async def _release(self, key: str) -> None:  # NOSONAR(S7503) the deadlines await it
        person = Person.from_key(key)
        self._holdings.pop(person, None)
        if self._lapsed is not None:
            self._lapsed(person)

    def _is_due(self, person: Person) -> bool:
        if person in self._in_flight or person in self._refused_until:
            return False
        holding = self._holdings.get(person)
        return holding is None or holding.renews_at <= self._deadlines.now()

    def _forget_lapsed_refusals(self) -> None:
        now = self._deadlines.now()
        self._refused_until = {person: until for person, until in self._refused_until.items() if until > now}
