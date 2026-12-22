"""A person as a token names them."""

import json
from dataclasses import dataclass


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
