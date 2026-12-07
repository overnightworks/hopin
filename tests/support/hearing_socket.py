"""The hearing socket of a seat, opened as that seat's browser opens it, for the tests of the hearing route."""

from contextlib import contextmanager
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
def hop(scene, *, seat=None, login=...):
    """The hearing socket of a seat, opened as that seat's browser opens it; the owner's seat and login by default, and
    no login at all for `None`."""
    seat = scene.owner if seat is None else seat
    with scene.call.client.websocket_connect(
        f"{HEARING_PATH}/{seat.participant_id}", headers=handshake_headers(scene.owner_login if login is ... else login)
    ) as socket:
        yield socket
        if (wait := _BEFORE_LEAVING.get()) is not None:
            wait()


def closed_with(socket):
    message = socket.receive()
    assert message["type"] == "websocket.close"
    return message["code"]
