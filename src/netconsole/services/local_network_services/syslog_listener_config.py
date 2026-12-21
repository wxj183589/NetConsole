"""One V2 Syslog configuration and independently bound TCP / UDP sockets."""
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from ipaddress import IPv4Address
import socket
from threading import Event

from netconsole.services.local_network_services.protocols import TcpServer
from netconsole.services.local_network_services.syslog_tcp_transport import open_integer_syslog_tcp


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
            udp = None
            try:
                udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
                udp.settimeout(0.5)
                udp.bind(address)
                bound.udp = udp
            except OSError as exc:
                if udp is not None:
                    udp.close()
                bound.bind_errors["UDP"] = exc.errno
        return bound
    except BaseException:
        bound.close()
        raise
