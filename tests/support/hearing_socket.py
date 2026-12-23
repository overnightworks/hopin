"""The hearing socket of a seat, opened as that seat's browser opens it, for the tests of the hearing route."""

from concurrent.futures import CancelledError
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import TYPE_CHECKING

from hopin.participation.vocabulary import HEARING_PATH
from tests.support.signed_in import handshake_headers

if TYPE_CHECKING:
    from collections.abc import Callable

SOUND = bytes(100)


_BEFORE_LEAVING: ContextVar[Callable[[], None] | None] = ContextVar("before_a_hop_is_left", default=None)


@contextmanager
def hop_held_until(wait: Callable[[], None]):
    """The one hop left within the block stays open until `wait` returns: the route finishes its work after it closes
    the socket, and leaving the hop ends that work. `wait` runs at every hop left, so a block holds exactly one hop
    when `wait` reads frames."""
    token = _BEFORE_LEAVING.set(wait)
    try:
        yield
    finally:
        _BEFORE_LEAVING.reset(token)


@contextmanager
def hop(scene, *, seat=None, login=..., query=""):
    """The hearing socket of a seat, opened as that seat's browser opens it; the owner's seat and login by default, and
    no login at all for `None`."""
    seat = scene.owner if seat is None else seat
    headers = handshake_headers(scene.owner_login if login is ... else login)
    connection = scene.call.client.websocket_connect(f"{HEARING_PATH}/{seat.participant_id}{query}", headers=headers)
    socket = connection.__enter__()
    try:
        yield socket
        if (wait := _BEFORE_LEAVING.get()) is not None:
            wait()
    finally:
        # Leaving cancels the route where it stands. A cancel that meets the speech client closing its session reaches
        # the test client as the route's own, which it raises here; the block's own failure must stand.
        with suppress(CancelledError):
            connection.__exit__(None, None, None)


def closed_with(socket):
    message = socket.receive()
    assert message["type"] == "websocket.close"
    return message["code"]
