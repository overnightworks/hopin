"""The one pick of a free port in the stores' tests, which holds the port until its caller has done with it."""

import contextlib
import socket
from typing import TYPE_CHECKING

from tests.support.loopback_origin import LOCALHOST

if TYPE_CHECKING:
    from collections.abc import Iterator


@contextlib.contextmanager
def held_port() -> Iterator[int]:
    """A port that no other pick of a free port gets until the exit. Nothing answers on it until a caller that names
    it listens there with `SO_REUSEADDR` set, as asyncio's servers and `socket.create_server` do."""
    # Linux lets such a listener bind beside a bound socket that never listens, and never picks that socket's port.
    with socket.socket() as holder:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind((LOCALHOST, 0))
        yield holder.getsockname()[1]
