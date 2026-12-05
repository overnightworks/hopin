class BrokenInvariantError(RuntimeError):
    """A value that a state's invariant guarantees was not there."""


def held[Held](value: Held | None, what: str) -> Held:
    """The value an invariant of the surrounding state guarantees, which a type cannot say; its absence is a defect,
    never an input."""
    if value is None:
        raise BrokenInvariantError(what)
    return value
