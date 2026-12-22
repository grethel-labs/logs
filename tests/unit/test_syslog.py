import socket
import time
from collections.abc import Iterator

import pytest

from logs_service.syslog import Relay


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def backend() -> Iterator[tuple[socket.socket, socket.socket]]:
    tcp = socket.create_server(("127.0.0.1", 0))
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", tcp.getsockname()[1]))
    tcp.settimeout(2)
    udp.settimeout(2)
    yield tcp, udp
    tcp.close()
    udp.close()


def started(sources: dict[str, int]) -> tuple[Relay, int]:
    port = free_port()
    relay = Relay(sources, port, listen="127.0.0.1")
    relay.start()
    return relay, port


def test_known_sender_is_passed_on(backend: tuple[socket.socket, socket.socket]) -> None:
    tcp, udp = backend
    relay, port = started({"127.0.0.1": tcp.getsockname()[1]})
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as sender:
            sender.sendall(b"<12>hello\n")
            connection, _ = tcp.accept()
            with connection:
                connection.settimeout(2)
                assert connection.recv(100) == b"<12>hello\n"
        datagram = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        datagram.sendto(b"<12>udp", ("127.0.0.1", port))
        datagram.close()
        assert udp.recv(100) == b"<12>udp"
        assert relay.refused == 0
    finally:
        relay.stop()


def test_unknown_sender_is_refused_and_counted(
    backend: tuple[socket.socket, socket.socket],
) -> None:
    tcp, udp = backend
    relay, port = started({"192.0.2.1": tcp.getsockname()[1]})
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as sender:
            assert sender.recv(10) == b""  # closed at once
        datagram = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        datagram.sendto(b"<12>udp", ("127.0.0.1", port))
        datagram.close()
        udp.settimeout(0.5)
        with pytest.raises(TimeoutError):
            udp.recv(100)
        deadline = time.monotonic() + 2
        while relay.refused < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert relay.refused == 2
    finally:
        relay.stop()
