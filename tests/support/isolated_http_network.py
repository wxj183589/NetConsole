"""Keep in-process HTTP tests offline, including on Windows' asyncio backend."""

from __future__ import annotations

import socket
import sys
from contextvars import ContextVar

import pytest


def guard_isolated_http_network(monkeypatch: pytest.MonkeyPatch, message: str) -> None:
    def deny(*_args, **_kwargs):
        pytest.fail(message)

    if sys.platform != "win32":
        monkeypatch.setattr(socket.socket, "bind", deny)
        monkeypatch.setattr(socket.socket, "connect", deny)
    else:
        original_pair = socket.socketpair
        original_bind = socket.socket.bind
        original_connect = socket.socket.connect
        scope: ContextVar[list[tuple[str, int] | None] | None] = ContextVar(
            "windows_test_socketpair", default=None,
        )

        def socketpair(*args, **kwargs):
            # asyncio's no-argument Windows socketpair uses a short-lived
            # IPv4 loopback TCP pair instead of an OS socketpair primitive.
            if args or kwargs or scope.get() is not None:
                deny()
            token = scope.set([])
            try:
                return original_pair()
            finally:
                scope.reset(token)

        def bind(sock, address):
            ports = scope.get()
            if (
                ports is None or ports or address != ("127.0.0.1", 0)
                or sock.family != socket.AF_INET or sock.type != socket.SOCK_STREAM
            ):
                deny()
            original_bind(sock, address)
            ports.append(sock.getsockname())

        def connect(sock, address):
            ports = scope.get()
            if (
                ports is None or len(ports) != 1 or ports[0] is None
                or address != ports[0] or sock.family != socket.AF_INET
                or sock.type != socket.SOCK_STREAM
            ):
                deny()
            ports[0] = None
            original_connect(sock, address)

        monkeypatch.setattr(socket, "socketpair", socketpair)
        monkeypatch.setattr(socket.socket, "bind", bind)
        monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
