"""One V2 Syslog configuration and independently bound TCP / UDP sockets."""
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from errno import EADDRINUSE
from threading import Event

from netconsole.core.v2_syslog_listener_config import SyslogListenerConfig as SyslogListenerConfig
from netconsole.services.local_network_services.protocols import TcpServer
from netconsole.services.local_network_services.syslog_tcp_transport import (
    open_integer_syslog_tcp,
)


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
    report_connection: Callable[[bool], None] | None = None,
    submit_batch: Callable[[tuple[tuple[bytes, int], ...], tuple[str, int]], bool] | None = None,
    batch_limit: int = 1,
) -> BoundSyslogListeners:
    """Bind each enabled protocol to the same address/port; do not start workers."""
    bound = BoundSyslogListeners()
    address = (config.address, config.port)
    try:
        if config.tcp_enabled:
            try:
                bound.tcp = open_integer_syslog_tcp(
                    address, stop_requested=stop_requested, submit=submit, report_rejection=report_rejection,
                    **({"report_connection":report_connection} if report_connection is not None else {}),
                    **({"submit_batch": submit_batch, "batch_limit": batch_limit} if submit_batch is not None else {}),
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
    report_connection: Callable[[bool], None] | None = None,
    submit_batch: Callable[[tuple[tuple[bytes, int], ...], tuple[str, int]], bool] | None = None,
    batch_limit: int = 1,
) -> BoundSyslogListeners:
    """Reserve both protocols on one OS-selected IPv4 loopback port before admission."""
    for attempt in range(1, _TEST_EPHEMERAL_ATTEMPTS + 1):
        if stop_requested.is_set():
            raise IntegerTestSyslogBindError("paired", None, attempt - 1)
        try:
            tcp = open_integer_syslog_tcp(
                (_LOOPBACK, 0), stop_requested=stop_requested, submit=submit, report_rejection=report_rejection,
                    **({"report_connection":report_connection} if report_connection is not None else {}),
                    **({"submit_batch": submit_batch, "batch_limit": batch_limit} if submit_batch is not None else {}),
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
