"""Pure value contract shared by Syslog storage, admission and transport."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address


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
