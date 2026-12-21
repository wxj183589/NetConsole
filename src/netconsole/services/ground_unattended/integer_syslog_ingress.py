"""Transport-neutral ingress handoff for the integer-scoped Syslog V2 candidate.

This module deliberately does not adapt the UUID-scoped Syslog V2 sink.  A
production adapter must implement the integer Raw handoff below and return a
receipt only after the exact bytes are durable.  TCP framing remains owned by
its caller; this module accepts only complete application payloads.
"""

from __future__ import annotations

import hashlib
import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from threading import Event, Lock, Thread
from time import time_ns
from typing import Protocol

from netconsole.core.v2_integer_identity import require_id
from netconsole.services.ground_unattended.syslog_udp_transport import (
    UDP_MAX_PAYLOAD,
    run_udp_receive_loop,
)

_LOOPBACK_HOST = "127.0.0.1"
_RECEIVE_TIMEOUT_SECONDS = 0.1


class IntegerSyslogIngressUnavailable(RuntimeError):
    """The integer site/run Raw handoff is not admitted or not usable."""


class IntegerSyslogIngressState(str, Enum):
    READY = "READY"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"
    UNAVAILABLE = "UNAVAILABLE"


class IntegerSyslogTransport(str, Enum):
    UDP = "UDP"
    TCP = "TCP"


def _positive_integer(value: object, field: str) -> int:
    try:
        return require_id(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a positive SQLite integer") from exc


def _non_negative_integer(value: object, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _non_negative_clock(value: object, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class IntegerSyslogRawAdmission:
    """A durable session and Raw stream admitted by the real authority."""

    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int

    def __post_init__(self) -> None:
        for value, field in (
            (self.site_id, "site_id"),
            (self.run_id, "run_id"),
            (self.session_id, "session_id"),
            (self.raw_stream_id, "raw_stream_id"),
        ):
            _positive_integer(value, field)


@dataclass(frozen=True, slots=True)
class IntegerSyslogEnvelope:
    """One exact complete application payload with an admitted integer scope."""

    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    sequence: int
    payload: bytes
    source_ip: str
    source_port: int
    transport: IntegerSyslogTransport
    received_ns: int

    def __post_init__(self) -> None:
        for value, field in (
            (self.site_id, "site_id"),
            (self.run_id, "run_id"),
            (self.session_id, "session_id"),
            (self.raw_stream_id, "raw_stream_id"),
            (self.sequence, "sequence"),
        ):
            _positive_integer(value, field)
        if type(self.payload) is not bytes or len(self.payload) > UDP_MAX_PAYLOAD:
            raise ValueError("payload must be unchanged application bytes within the limit")
        try:
            ipaddress.ip_address(self.source_ip)
        except ValueError as exc:
            raise ValueError("source_ip must be a valid IP address") from exc
        if type(self.source_port) is not int or not 1 <= self.source_port <= 65_535:
            raise ValueError("source_port must be a valid transport port")
        if type(self.transport) is not IntegerSyslogTransport:
            raise ValueError("transport must be explicitly UDP or TCP")
        _non_negative_clock(self.received_ns, "received_ns")

    @property
    def source(self) -> tuple[str, int]:
        return self.source_ip, self.source_port

    @property
    def peer_ip(self) -> str:
        return self.source_ip

    @property
    def peer_port(self) -> int:
        return self.source_port


@dataclass(frozen=True, slots=True)
class IntegerSyslogDurableReceipt:
    """Receipt returned by an integer Raw handoff after durable publication."""

    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    sequence: int
    raw_sha256: str
    raw_byte_length: int

    def __post_init__(self) -> None:
        for value, field in (
            (self.site_id, "site_id"),
            (self.run_id, "run_id"),
            (self.session_id, "session_id"),
            (self.raw_stream_id, "raw_stream_id"),
            (self.sequence, "sequence"),
        ):
            _positive_integer(value, field)
        if (
            type(self.raw_sha256) is not str
            or len(self.raw_sha256) != hashlib.sha256().digest_size * 2
            or self.raw_sha256 != self.raw_sha256.lower()
            or any(char not in "0123456789abcdef" for char in self.raw_sha256)
        ):
            raise ValueError("raw_sha256 must be a lowercase SHA-256")
        _non_negative_integer(self.raw_byte_length, "raw_byte_length")


class IntegerSyslogRawHandoff(Protocol):
    """Supported durable boundary for integer-scoped Syslog ingress.

    ``persist`` must not return until the exact envelope bytes are durably
    stored.  Returning ``None``, a boolean, or a receipt for different bytes
    is a contract failure and causes the ingress to become unavailable.
    """

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission | None:
        ...

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
        ...


class IntegerSyslogIngress:
    """Receive UDP and accept complete TCP frames through one durable handoff.

    The admission and receipt adapter is the process-crossing authority.  The
    in-memory lifecycle and sequence counter here are only live-process
    coordination; they are not restart recovery or durable ownership.
    """

    def __init__(
        self,
        *,
        site_id: int,
        run_id: int,
        durable: IntegerSyslogRawHandoff | None,
        publish: Callable[[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt], None],
    ) -> None:
        self.site_id = _positive_integer(site_id, "site_id")
        self.run_id = _positive_integer(run_id, "run_id")
        if not callable(publish):
            raise TypeError("publish callback is required")
        self._durable = durable
        self._publish = publish
        self._stop = Event()
        self._lock = Lock()
        self._lifecycle_lock = Lock()
        self._socket: socket.socket | None = None
        self._thread: Thread | None = None
        self._admission: IntegerSyslogRawAdmission | None = None
        self._sequence = 0
        self._state = (
            IntegerSyslogIngressState.READY
            if self._has_supported_handoff()
            else IntegerSyslogIngressState.UNAVAILABLE
        )
        self._last_error = (
            None
            if self._state is IntegerSyslogIngressState.READY
            else self._missing_handoff_reason()
        )

    @property
    def state(self) -> IntegerSyslogIngressState:
        with self._lock:
            return self._state

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    @property
    def address(self) -> tuple[str, int] | None:
        with self._lock:
            return None if self._socket is None else self._socket.getsockname()

    def start(self, *, host: str = _LOOPBACK_HOST, port: int = 0) -> tuple[str, int]:
        self._validate_listener(host, port)
        with self._lifecycle_lock:
            with self._lock:
                if self._thread is not None and self._thread.is_alive():
                    raise RuntimeError("integer Syslog ingress is already running")
            sock: socket.socket | None = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(_RECEIVE_TIMEOUT_SECONDS)
                sock.bind((host, port))
                admission = self._admit()
            except IntegerSyslogIngressUnavailable:
                if sock is not None:
                    sock.close()
                raise
            except OSError as exc:
                if sock is not None:
                    sock.close()
                self._fail_closed(f"UDP loopback bind failed: {exc.__class__.__name__}: {exc}")
                raise IntegerSyslogIngressUnavailable(
                    self.last_error or "UDP loopback bind failed"
                ) from exc
            with self._lock:
                self._admission = admission
                self._stop.clear()
                self._socket = sock
                self._state = IntegerSyslogIngressState.RUNNING
                self._last_error = None
                self._thread = Thread(
                    target=self._receive, name="ground-integer-syslog-udp", daemon=True
                )
                self._thread.start()
                return (str(sock.getsockname()[0]), int(sock.getsockname()[1]))

    def stop(self, *, timeout: float = 2.0) -> bool:
        with self._lifecycle_lock:
            self._stop.set()
            with self._lock:
                thread = self._thread
                sock = self._socket
                self._admission = None
            if thread is not None:
                thread.join(timeout=max(0.0, float(timeout)))
            stopped = thread is None or not thread.is_alive()
            if stopped and sock is not None:
                sock.close()
                with self._lock:
                    if self._socket is sock:
                        self._socket = None
                        if self._state is IntegerSyslogIngressState.RUNNING:
                            self._state = IntegerSyslogIngressState.STOPPED
            return stopped

    close = stop

    def _has_supported_handoff(self) -> bool:
        return callable(getattr(self._durable, "admit", None)) and callable(
            getattr(self._durable, "persist", None)
        )

    def _missing_handoff_reason(self) -> str:
        return (
            "INTEGER_SYSLOG_RAW_HANDOFF_UNAVAILABLE: no supported integer "
            "site/run admission and Raw durable receipt adapter; the existing "
            "UUID-only Raw primitive is not an authority for this envelope"
        )

    @staticmethod
    def _validate_listener(host: str, port: int) -> None:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("host must be an IPv4 loopback address") from exc
        if address.version != 4 or not address.is_loopback:
            raise ValueError("host must be an IPv4 loopback address")
        if type(port) is not int or not 0 <= port <= 65_535:
            raise ValueError("port must be an integer in 0..65535")

    def _admit(self) -> IntegerSyslogRawAdmission:
        if not self._has_supported_handoff():
            self._fail_closed(self._missing_handoff_reason())
            raise IntegerSyslogIngressUnavailable(self.last_error or self._missing_handoff_reason())
        try:
            admission = self._durable.admit(  # type: ignore[union-attr]
                site_id=self.site_id, run_id=self.run_id
            )
        except Exception as exc:
            reason = f"integer Syslog Raw admission failed: {exc.__class__.__name__}: {exc}"
            self._fail_closed(reason)
            raise IntegerSyslogIngressUnavailable(reason) from exc
        if type(admission) is not IntegerSyslogRawAdmission or (
            admission.site_id != self.site_id or admission.run_id != self.run_id
        ):
            reason = (
                "INTEGER_SYSLOG_RAW_ADMISSION_UNAVAILABLE: no admitted "
                "session/Raw mapping for site/run"
            )
            self._fail_closed(reason)
            raise IntegerSyslogIngressUnavailable(reason)
        return admission

    def _receive(self) -> None:
        sock = self._socket
        if sock is None:
            return
        run_udp_receive_loop(sock, self._stop, self._on_datagram, self._on_socket_error)

    def _on_datagram(self, payload: bytes, peer: tuple[str, int]) -> None:
        self.handoff(payload, peer, IntegerSyslogTransport.UDP)

    def handoff(
        self,
        payload: bytes,
        source: tuple[str, int],
        transport: IntegerSyslogTransport | str,
    ) -> IntegerSyslogDurableReceipt | None:
        """Persist and publish one complete payload from UDP or an external TCP framer.

        TCP callers own socket reads and RFC6587 framing; they may call this
        only after one complete application payload is available.
        """

        if type(payload) is not bytes or len(payload) > UDP_MAX_PAYLOAD:
            raise ValueError("payload must be unchanged application bytes within the limit")
        source_ip, source_port = self._validate_source(source)
        try:
            transport_value = IntegerSyslogTransport(transport)
        except (TypeError, ValueError) as exc:
            raise ValueError("transport must be explicitly UDP or TCP") from exc

        with self._lock:
            admission = self._admission
            if self._state is not IntegerSyslogIngressState.RUNNING or admission is None:
                return None
            sequence = _positive_integer(self._sequence + 1, "sequence")
            self._sequence = sequence
        try:
            envelope = IntegerSyslogEnvelope(
                site_id=admission.site_id,
                run_id=admission.run_id,
                session_id=admission.session_id,
                raw_stream_id=admission.raw_stream_id,
                sequence=sequence,
                payload=payload,
                source_ip=source_ip,
                source_port=source_port,
                transport=transport_value,
                received_ns=time_ns(),
            )
            receipt = self._durable.persist(envelope)  # type: ignore[union-attr]
            receipt = self._validate_receipt(envelope, receipt)
        except Exception as exc:  # noqa: BLE001 - adapter failures must fail closed
            self._fail_closed(
                "INTEGER_SYSLOG_DURABILITY_UNCONFIRMED: "
                f"{exc.__class__.__name__}: {exc}"
            )
            return None
        try:
            self._publish(envelope, receipt)
        except Exception as exc:  # noqa: BLE001 - publication failures must fail closed
            self._fail_closed(f"integer Syslog publication failed: {exc.__class__.__name__}: {exc}")
            return None
        return receipt

    @staticmethod
    def _validate_source(source: tuple[str, int]) -> tuple[str, int]:
        if type(source) is not tuple or len(source) != 2:
            raise ValueError("source must be an IP/port tuple")
        source_ip, source_port = source
        if type(source_ip) is not str:
            raise ValueError("source IP must be a string")
        try:
            ipaddress.ip_address(source_ip)
        except ValueError as exc:
            raise ValueError("source IP must be a valid IP address") from exc
        if type(source_port) is not int or not 1 <= source_port <= 65_535:
            raise ValueError("source port must be a valid transport port")
        return source_ip, source_port

    @staticmethod
    def _validate_receipt(
        envelope: IntegerSyslogEnvelope, receipt: object
    ) -> IntegerSyslogDurableReceipt:
        if type(receipt) is not IntegerSyslogDurableReceipt:
            raise ValueError("integer Raw handoff did not return a durable receipt")
        expected_hash = hashlib.sha256(envelope.payload).hexdigest()
        if (
            receipt.site_id != envelope.site_id
            or receipt.run_id != envelope.run_id
            or receipt.session_id != envelope.session_id
            or receipt.raw_stream_id != envelope.raw_stream_id
            or receipt.sequence != envelope.sequence
            or receipt.raw_sha256 != expected_hash
            or receipt.raw_byte_length != len(envelope.payload)
        ):
            raise ValueError("integer Raw durable receipt does not match the exact admitted bytes")
        return receipt

    def _on_socket_error(self, error: OSError) -> None:
        self._fail_closed(f"INTEGER_SYSLOG_UDP_RECEIVE_FAILED: {error.__class__.__name__}: {error}")

    def _fail_closed(self, message: str) -> None:
        with self._lock:
            self._last_error = message
            self._state = IntegerSyslogIngressState.UNAVAILABLE
        self._stop.set()
