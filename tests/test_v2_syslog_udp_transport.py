from __future__ import annotations

import socket
import threading
from queue import Queue

from netconsole.services.ground_unattended.syslog_udp_transport import (
    UDP_MAX_PAYLOAD,
    run_udp_receive_loop,
)


def test_loopback_udp_receive_preserves_binary_payload() -> None:
    stop_event = threading.Event()
    received: Queue[tuple[bytes, tuple[str, int]]] = Queue()
    errors: list[OSError] = []
    payload = b"\x00<189>H3C\xff\x01\r\n\x80"

    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
    ):
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(0.1)
        thread = threading.Thread(
            target=lambda: run_udp_receive_loop(
                receiver,
                stop_event,
                lambda body, address: received.put((body, address)),
                errors.append,
            ),
            daemon=True,
        )
        thread.start()
        sender.sendto(payload, receiver.getsockname())
        actual, address = received.get(timeout=2)
        stop_event.set()
        thread.join(timeout=2)

    assert actual == payload
    assert errors == []
    assert address[0] == "127.0.0.1"
    assert 1 <= address[1] <= 65_535
    assert not thread.is_alive()


def test_udp_receive_loop_reports_unexpected_socket_error() -> None:
    stop_event = threading.Event()
    errors: list[OSError] = []

    class FailingSocket:
        def recvfrom(self, _size: int) -> tuple[bytes, tuple[str, int]]:
            raise OSError("synthetic UDP read failure")

    run_udp_receive_loop(
        FailingSocket(), stop_event, lambda *_: None, errors.append  # type: ignore[arg-type]
    )

    assert len(errors) == 1
    assert str(errors[0]) == "synthetic UDP read failure"
    assert UDP_MAX_PAYLOAD == 65_535
