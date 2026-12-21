"""One V2 Syslog configuration and independently bound TCP / UDP sockets."""
import socket
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from errno import EADDRINUSE
from ipaddress import IPv4Address
from threading import Event

from netconsole.services.local_network_services.protocols import TcpServer
from netconsole.services.local_network_services.syslog_tcp_transport import (
    open_integer_syslog_tcp,
)


@dataclass(frozen=True, slots=True)
class SyslogListenerConfig:
    address: str = "0.0.0.0"
    port: int = 514
    tcp_enabled: bool = True
    udp_enabled: bool = True

    def __post_init__(self) -> None:
        if type(self.address) is not str:
            raise ValueError("Syslog address must be an IPv4 address")
        try:
            normalized = str(IPv4Address(self.address))
        except ValueError as exc:
            raise ValueError("Syslog address must be an IPv4 address") from exc
        if type(self.port) is not int or not 1 <= self.port <= 65_535:
            raise ValueError("Syslog port must be in 1–65535")
        if any(type(flag) is not bool for flag in (self.tcp_enabled, self.udp_enabled)):
            raise ValueError("Syslog protocol settings must be boolean")
        if not (self.tcp_enabled or self.udp_enabled):
            raise ValueError("Enable TCP or UDP for Syslog")
        object.__setattr__(self, "address", normalized)

    @classmethod
    def from_settings(cls, values: Mapping[str, object]) -> "SyslogListenerConfig":
        if values.keys() - {"address", "port", "tcp_enabled", "udp_enabled"}:
            raise ValueError("unrecognized Syslog listener setting")
        return cls(**values)

    def as_settings(self) -> dict:
        """Values for the task's existing configuration store, not a separate store."""
        return asdict(self)


@dataclass(slots=True)
class BoundSyslogListeners:
    tcp: TcpServer | None = None
    udp: socket.socket | None = None
    bind_errors: dict[str, int | None] = field(default_factory=dict)

    @property
    def availability(self) -> str:
        if self.tcp is None and self.udp is None:
            return "unavailable"
        return "partial" if self.bind_errors else "ready"

    def close(self) -> None:
        """Release bound sockets after their owner has stopped dispatch."""
        try:
            if self.tcp is not None:
                self.tcp.server_close()
        finally:
            if self.udp is not None:
                self.udp.close()


def bind_syslog_listeners(
    config: SyslogListenerConfig,
    *,
    stop_requested: Event,
    submit: Callable[[bytes, tuple[str, int], str], bool],
    report_rejection: Callable[[tuple[str, int], str], None],
) -> BoundSyslogListeners:
    """Bind each enabled protocol to the same address/port; do not start workers."""
    bound = BoundSyslogListeners()
    address = (config.address, config.port)
    try:
        if config.tcp_enabled:
            try:
                bound.tcp = open_integer_syslog_tcp(
                    address, stop_requested=stop_requested, submit=submit, report_rejection=report_rejection,
                )
            except OSError as exc:
                bound.bind_errors["TCP"] = exc.errno
        if config.udp_enabled:
            try:
                bound.udp = _open_udp(address)
            except OSError as exc:
                bound.bind_errors["UDP"] = exc.errno
        return bound
    except BaseException:
        bound.close()
        raise

def _open_udp(address: tuple[str, int]) -> socket.socket:
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        udp.settimeout(0.5)
        udp.bind(address)
    except BaseException:
        udp.close()
        raise
    return udp


_TEST_EPHEMERAL_ATTEMPTS = 5
_LOOPBACK = "127.0.0.1"


class IntegerTestSyslogBindError(OSError):
    def __init__(self, protocol: str, error_number: int | None, attempts: int):
        super().__init__(f"integer TEST Syslog {protocol} bind errno={error_number} after {attempts} attempt(s)")


def bind_integer_test_ephemeral_syslog_listeners(
    *,
    stop_requested: Event,
    submit: Callable[[bytes, tuple[str, int], str], bool],
    report_rejection: Callable[[tuple[str, int], str], None],
) -> BoundSyslogListeners:
    """Reserve both protocols on one OS-selected IPv4 loopback port before admission."""
    for attempt in range(1, _TEST_EPHEMERAL_ATTEMPTS + 1):
        if stop_requested.is_set():
            raise IntegerTestSyslogBindError("paired", None, attempt - 1)
        try:
            tcp = open_integer_syslog_tcp(
                (_LOOPBACK, 0), stop_requested=stop_requested, submit=submit, report_rejection=report_rejection,
            )
        except OSError as exc:
            raise IntegerTestSyslogBindError("TCP", exc.errno, attempt) from exc
        bound = BoundSyslogListeners(tcp=tcp)
        try:
            if stop_requested.is_set():
                raise IntegerTestSyslogBindError("paired", None, attempt)
            try:
                bound.udp = _open_udp((_LOOPBACK, int(tcp.server_address[1])))
            except OSError as exc:
                error_number = getattr(exc, "winerror", None) or exc.errno
                if error_number not in {EADDRINUSE, 10048} or attempt == _TEST_EPHEMERAL_ATTEMPTS:
                    raise IntegerTestSyslogBindError("UDP", error_number, attempt) from exc
                bound.close()
                continue
            if stop_requested.is_set():
                raise IntegerTestSyslogBindError("paired", None, attempt)
            return bound
        except BaseException:
            bound.close()
            raise
    raise AssertionError("exhausted integer TEST Syslog bind loop without a result")
