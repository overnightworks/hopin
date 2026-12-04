"""The port through which participation reaches the hearing token held for an agent account, which the agent layer
holds beyond the agent's registration (a token lives up to 300 s, a lease 120 s)."""

from typing import Protocol


class HeldHearing(Protocol):
    """The hearing tokens held for accounts, keyed by the account's subject."""

    def holds(self, account: str) -> bool:
        """Whether a token is held for the account."""

    def forget(self, account: str) -> None:
        """Drop the account's token and stop any exchange for it in flight from holding one."""
