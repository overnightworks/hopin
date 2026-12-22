"""Who takes part in a call beside its people: the person a token speaks for, a tool's caller and an agent's place."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hopin.participation.vocabulary import AgentRefusal

if TYPE_CHECKING:
    from hopin.participation.figures import Figure
    from hopin.signaling.frames import PeerId


@dataclass(frozen=True)
class Person:
    """Who a token speaks for, as the issuer names them: the issuer and the subject, which is the account's id."""

    issuer: str
    subject: str

    @property
    def key(self) -> str:
        """The person as a deadline's key."""
        return json.dumps((self.issuer, self.subject))

    def is_held_under(self, account: str) -> bool:
        """Whether an agent holds this person's token as the account's: the person is the account's (the account's own
        agent in a call, or the account itself as an agent with an account of its own)."""
        return self.subject == account

    @classmethod
    def from_key(cls, key: str) -> Person:
        issuer, subject = json.loads(key)
        return cls(issuer, subject)


@dataclass(frozen=True)
class OwnAccount:
    """What an agent with an account of its own says about itself: its owner's subject and its name."""

    owner_subject: str
    name: str


@dataclass(frozen=True)
class Caller:
    """Who calls a tool: a person, and the account of its own when the caller is an agent that has one."""

    person: Person
    own_account: OwnAccount | None = None


@dataclass(frozen=True)
class DialedAgent:
    """An agent in a call. Its person is whose token it uses; its sponsor is the seat it is bound to. Today both are the
    one person who dialed it in; who sends it away is CALL-49 and CALL-84. Its voices are the speech voices its accept
    named and the connector knows, first choice first, or none, which keeps the configured one. Its owner is the
    subject of the account an agent with an account of its own accepted for; a person's own agent has none."""

    agent_id: str
    name: str
    person: Person
    sponsor: PeerId
    room_id: str
    figure: Figure | None = None
    voices: tuple[str, ...] = ()
    owner: str | None = None

    @property
    def own_account_person(self) -> Person | None:
        """Who the token of the agent's own account speaks for, none for a person's own agent, which has none."""
        return None if self.owner is None else self.person

    @property
    def account(self) -> str | None:
        """The subject of the agent's own account, none for a person's own agent, which has none."""
        person = self.own_account_person
        return None if person is None else person.subject


type DialOutcome = DialedAgent | AgentRefusal
