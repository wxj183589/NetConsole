from __future__ import annotations

import errno
import socket
from collections.abc import Callable
from threading import Event


UDP_MAX_PAYLOAD = 65_535


class UdpDatagramTruncated(OSError):
    """The OS consumed one datagram but could not provide its complete bytes."""


def receive_complete_udp_datagram(sock: socket.socket, max_payload: int):
    """Never hand a truncation prefix to the durable complete-message owner.

    POSIX recvmsg reports MSG_TRUNC; Winsock recvfrom raises WSAEMSGSIZE
    (10040) for a too-small datagram buffer. Other socket errors retain
    their existing lifecycle semantics.
    """
    try:
        recvmsg = getattr(sock,"recvmsg",None)
        truncation = getattr(socket,"MSG_TRUNC",None)
        if callable(recvmsg) and truncation is not None:
            payload, _, flags, address = recvmsg(max_payload)
            if flags & truncation:
                raise UdpDatagramTruncated("UDP datagram truncated by receive boundary")
            return payload,address
        return sock.recvfrom(max_payload)
    except UdpDatagramTruncated:
        raise
    except OSError as exc:
        if getattr(exc,"winerror",None)==10040 or exc.errno in {errno.EMSGSIZE,10040}:
            raise UdpDatagramTruncated("UDP message size exceeds receive boundary") from exc
        raise


def run_udp_receive_loop(
    sock: socket.socket,
    stop_event: Event,
    on_datagram: Callable[[bytes, tuple[str, int]], None],
    on_error: Callable[[OSError], None],
    *, on_truncated: Callable[[],None] | None = None,
) -> None:
    """Receive UDP datagrams until stopped, without interpreting their bytes."""

    while not stop_event.is_set():
        try:
            payload, address = (receive_complete_udp_datagram(sock,UDP_MAX_PAYLOAD) if on_truncated is not None
                                else sock.recvfrom(UDP_MAX_PAYLOAD))
        except UdpDatagramTruncated as exc:
            if on_truncated is None:
                if not stop_event.is_set(): on_error(exc)
                return
            on_truncated()
            continue
        except socket.timeout:
            continue
        except OSError as exc:
            if not stop_event.is_set():
                on_error(exc)
            return
        on_datagram(payload, (str(address[0]), int(address[1])))
