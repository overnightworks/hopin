import socket
import struct

import pytest

from tests.stores.support.held_port import held_port
from tests.support.loopback_origin import LOCALHOST

pytestmark = pytest.mark.integration

# Linux's option that narrows the ports a socket's own pick of a free port chooses from; the socket module names none.
IP_LOCAL_PORT_RANGE = 51


def pick_only(picker: socket.socket, port: int) -> None:
    picker.setsockopt(socket.IPPROTO_IP, IP_LOCAL_PORT_RANGE, struct.pack("I", (port << 16) | port))
    picker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def test_no_other_pick_of_a_free_port_gets_a_pods_port_before_its_server_binds_it():
    with held_port() as port, socket.socket() as other:
        pick_only(other, port)

        with pytest.raises(OSError, match="Address already in use"):
            other.bind((LOCALHOST, 0))


def test_nothing_answers_on_a_held_port_and_no_listener_without_address_reuse_gets_it():
    with held_port() as port, socket.socket() as other:
        with pytest.raises(OSError, match="Address already in use"):
            other.bind((LOCALHOST, port))
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection((LOCALHOST, port))


def test_a_server_binds_a_held_port_and_answers_on_it():
    with (
        held_port() as port,
        socket.create_server((LOCALHOST, port)) as server,
        socket.create_connection((LOCALHOST, port)) as client,
    ):
        accepted, _ = server.accept()
        with accepted:
            accepted.sendall(b"held")

            assert client.recv(4) == b"held"
