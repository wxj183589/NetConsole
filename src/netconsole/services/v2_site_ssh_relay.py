"""One site-authorized SSH jump route, owned by one native connection."""

from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import ip_address
import re
from time import monotonic


_DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", re.ASCII)


def _jump_host_valid(host: str) -> bool:
    if type(host) is not str or not 1 <= len(host) <= 253:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        labels = host.removesuffix(".").split(".")
        return not all(label.isdecimal() for label in labels) and all(_DNS_LABEL.fullmatch(label) for label in labels)
    return str(address) == host and not (address.is_multicast or address.is_unspecified)


def _fingerprint_valid(value: str) -> bool:
    if type(value) is not str or re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", value) is None:
        return False
    encoded = value[7:]
    return b64encode(b64decode(encoded + "=", validate=True)).decode("ascii").rstrip("=") == encoded


def _fingerprint(key) -> str:
    digest = b64encode(sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{digest}"


@dataclass(frozen=True, slots=True)
class SiteSshRelayConfiguration:
    host: str
    port: int
    host_key_fingerprint: str
    username: str = field(repr=False)
    password: str = field(repr=False)

    def __post_init__(self) -> None:
        if (
            not _jump_host_valid(self.host)
            or type(self.port) is not int or not 1 <= self.port <= 65535
            or not _fingerprint_valid(self.host_key_fingerprint)
            or type(self.username) is not str or not 1 <= len(self.username) <= 255
            or type(self.password) is not str or not 1 <= len(self.password) <= 1024
            or any(character in self.username + self.password for character in "\0\r\n")
        ):
            raise ValueError("invalid V2 site SSH relay configuration")


@dataclass(frozen=True, slots=True)
class SiteSshTargetKey:
    address: str
    port: int
    fingerprint: str

    def __post_init__(self) -> None:
        if (type(self.address) is not str or "%" in self.address or str(ip_address(self.address)) != self.address
                or type(self.port) is not int or not 1 <= self.port <= 65535
                or not _fingerprint_valid(self.fingerprint)):
            raise ValueError("invalid V2 SSH target host key approval")

    def missing_host_key(self, client, host: str, key) -> None:
        from paramiko import SSHException

        expected = self.address if self.port == 22 else f"[{self.address}]:{self.port}"
        if host != expected or _fingerprint(key) != self.fingerprint:
            raise SSHException("V2 SSH target differs from its approved host key")


@dataclass(frozen=True, slots=True)
class SiteSshRelayRoute:
    jump: SiteSshRelayConfiguration
    target: SiteSshTargetKey


class SiteSshRelayUnavailable(ConnectionError):
    """The configured route could not establish its target session."""


class SiteSshRelayTransport:
    """Own the first-hop socket, verified jump transport and exact target channel."""

    def __init__(self, tcp_socket):
        self.socket = tcp_socket
        self._jump = None
        self._channel = None

    def open_target(self, config: SiteSshRelayConfiguration, address: str, port: int, *, deadline: float, stop):
        from paramiko import Transport

        def remaining() -> float:
            if stop.is_set():
                raise InterruptedError("V2 SSH relay setup cancelled")
            seconds = deadline - monotonic()
            if seconds <= 0:
                raise TimeoutError("V2 SSH relay setup deadline exceeded")
            return seconds

        jump = self._jump = Transport(self.socket)
        jump.banner_timeout = jump.handshake_timeout = remaining()
        jump.start_client(timeout=remaining())
        if _fingerprint(jump.get_remote_server_key()) != config.host_key_fingerprint:
            raise PermissionError("V2 SSH relay host key differs from the approved key")
        jump.auth_timeout = remaining()
        jump.auth_password(config.username, config.password, fallback=False)
        if not jump.is_authenticated():
            raise PermissionError("V2 SSH relay rejected password authentication")
        self._channel = jump.open_channel("direct-tcpip", (address, port), ("127.0.0.1", 0), timeout=remaining())
        return self._channel

    def confirm_closed(self, *, timeout: float) -> bool:
        jump, channel = self._jump, self._channel
        if jump is not None:
            jump.close()
            if jump.is_alive():
                jump.join(timeout)
        if channel is not None:
            # Explicit close also releases the channel's optional select pipe.
            try:
                channel.close()
            except (EOFError, OSError):
                if not channel.closed:
                    raise
        return ((jump is None or not jump.is_alive() and not jump.is_active())
                and (channel is None or channel.closed))
