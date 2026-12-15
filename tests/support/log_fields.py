from typing import TYPE_CHECKING

from logline.standard import BASE_KEYS

if TYPE_CHECKING:
    from logline.testing import LogLine


def fields_of(lines: list[LogLine], *left_out: str) -> list[LogLine]:
    """Each line as its event, its level and its own fields: the base keys every process line carries, and the
    named fields whose values the test does not pin, are dropped."""
    dropped = BASE_KEYS - {"event", "level"} | set(left_out)
    return [{key: value for key, value in line.items() if key not in dropped} for line in lines]
