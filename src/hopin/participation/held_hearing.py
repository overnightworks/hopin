"""The port through which participation reaches the tokens held for an agent account, which the agent layer holds beyond
the agent's registration (a token lives up to 300 s, a lease 120 s): the hearing token and, while HopIn opens video
sessions, the video token."""

from enum import StrEnum
from typing import Protocol


class HeldKind(StrEnum):
    """A kind of token HopIn keeps, by the name the people routes count it under."""

    HEARING = "hearing_token"
    VIDEO = "video_token"


class HeldHearing(Protocol):
    """The tokens held for accounts, keyed by the account's subject."""

    @property
    def kinds(self) -> tuple[HeldKind, ...]:
        """The kinds HopIn keeps."""

    def holds(self, kind: HeldKind, account: str) -> bool:
        """Whether a token of the kind is held for the account."""

    def forget(self, account: str) -> None:
        """Drop the account's tokens of every kind and stop any exchange for it in flight from holding one."""
