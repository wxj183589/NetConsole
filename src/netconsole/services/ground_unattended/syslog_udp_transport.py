from __future__ import annotations

import socket
from collections.abc import Callable
from threading import Event


UDP_MAX_PAYLOAD = 65_535


def run_udp_receive_loop(
    sock: socket.socket,
    stop_event: Event,
    on_datagram: Callable[[bytes, tuple[str, int]], None],
    on_error: Callable[[OSError], None],
) -> None:
    """Receive UDP datagrams until stopped, without interpreting their bytes."""

    while not stop_event.is_set():
        try:
            payload, address = sock.recvfrom(UDP_MAX_PAYLOAD)
        except socket.timeout:
            continue
        except OSError as exc:
            if not stop_event.is_set():
                on_error(exc)
            return
        on_datagram(payload, (str(address[0]), int(address[1])))
