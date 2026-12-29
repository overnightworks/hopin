from typing import TYPE_CHECKING

from logline.standard import BASE_KEYS
from logline.testing import captured

if TYPE_CHECKING:
    from logline.testing import LogLine, LogStream


def fields_of(lines: list[LogLine], *left_out: str) -> list[LogLine]:
    """Each line as its event, its level and its own fields: the base keys every process line carries, and the
    named fields whose values the test does not pin, are dropped."""
    dropped = BASE_KEYS - {"event", "level"} | set(left_out)
    return [{key: value for key, value in line.items() if key not in dropped} for line in lines]


def captured_logs():
    """The lines the application logs while the test runs, for a module to offer as its `logs` fixture."""
    with captured("hopin") as stream:
        yield stream


def is_logged(stream: LogStream, needle: str) -> bool:
    """Whether the needle sits in any field value of a line the stream holds, in the value's own characters."""
    return any(needle in str(value) for line in stream.all() for value in line.values())


def events_of(logs):
    """The events of the captured lines, in the order they were written."""
    return [line["event"] for line in logs.all()]
