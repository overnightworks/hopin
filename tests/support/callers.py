"""The groups that let a person call and send away an owner's agents, as the calling standard names them."""

from agents.calling import callers_group


def callers_of(owner: str) -> frozenset[str]:
    """The groups of a person who may call and send away the owner's agents without being the owner."""
    return frozenset({callers_group(owner)})
