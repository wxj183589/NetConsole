"""Transport-neutral ingress handoff for the integer-scoped Syslog V2 candidate.

This module deliberately does not adapt the UUID-scoped Syslog V2 sink.  A
production adapter must implement the integer Raw handoff below and return a
receipt only after the exact bytes are durable.  TCP framing remains owned by
its caller; this module accepts only complete application payloads.
"""

from __future__ import annotations

import errno
import hashlib
import ipaddress
import socket
from select import select
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from threading import Condition, Event, Lock, Thread
from time import monotonic, time_ns
from typing import Protocol

from netconsole.core.v2_integer_identity import require_id
from netconsole.services.ground_unattended.syslog_udp_transport import (
    UDP_MAX_PAYLOAD,
    UdpDatagramTruncated,
    receive_complete_udp_datagram,
    run_udp_receive_loop,
)
from netconsole.services.local_network_services.protocols import TcpServer
from netconsole.services.local_network_services.syslog_tcp_transport import TCP_CONNECTION_CAPACITY_REJECTION, TcpListenerFault
from netconsole.services.local_network_services.syslog_listener_config import (
    BoundSyslogListeners,
    SyslogListenerConfig,
    bind_integer_test_ephemeral_syslog_listeners,
    bind_syslog_listeners,
)

_LOOPBACK_HOST = "127.0.0.1"
_RECEIVE_TIMEOUT_SECONDS = 0.1
# Twelve maximum-length frames fit below the native 1 MiB Raw segment cap.
_GROUP_RECORDS = 12
_GROUP_WAIT_SECONDS = 0.005
_TCP_TRUNCATED_FRAME_REASONS = {
    "Syslog octet-counted frame prefix is truncated",
    "Syslog octet-counted frame is truncated",
}
_TCP_FRAMING_REJECTION_REASONS = _TCP_TRUNCATED_FRAME_REASONS | {
    "Syslog octet-counted frame size is invalid",
    "Syslog octet-counted frame length is invalid",
    "Syslog line frame is oversized or missing its terminator",
    "Syslog message exceeded size limit",
}


def validate_integer_syslog_test_config(config: SyslogListenerConfig) -> None:
    """Configured tests still cannot bind a field address or privileged port."""
    if type(config) is not SyslogListenerConfig:
        raise TypeError("integer Syslog requires a validated listener configuration")
    if config.address != _LOOPBACK_HOST or config.port < 1024:
        raise ValueError("integer TEST Syslog requires 127.0.0.1 and a high port")


class IntegerSyslogIngressUnavailable(RuntimeError):
    """The integer site/run Raw handoff is not admitted or not usable."""



class IntegerSyslogBindUnavailable(IntegerSyslogIngressUnavailable):
    """Every enabled listener failed to bind before the Raw owner was admitted."""


class IntegerSyslogReceiptCapacityExceeded(RuntimeError):
    """The bounded TEST receipt owner refused the frame before Raw changed."""


class IntegerSyslogIngressState(str, Enum):
    READY = "READY"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"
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

    # TEST receipt owners may expose this optional high-water mark so a new
    # ingress can continue the admitted Raw sequence after a process restart.


@dataclass(slots=True)
class _BatchFrame:
    envelope: IntegerSyslogEnvelope
    complete: bool = False
    receipt: IntegerSyslogDurableReceipt | None = None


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
        self._shutdown_requested = Event()
        self._lock = Lock()
        self._lifecycle_lock = Lock()
        # Synchronous legacy/test receipt handoff; TCP backpressure and
        # the existing UDP socket receive buffer still apply.
        self._handoff_lock = Lock()
        # Native-only group commit; existing socket workers remain the owners.
        # Bounded pending group plus a single active group, no background queue.
        self._batch_condition = Condition()
        self._batch_pending: list[_BatchFrame] = []
        self._batch_active = False
        self._batch_failed = False
        self._unconfirmed_records = 0
        self._drain_timeout_count = 0
        self._tcp_connections_rejected_at_capacity = 0
        self._tcp_framing_rejections = 0
        self._tcp_truncated_octet_frames = 0
        self._tcp_receive_errors = 0
        self._tcp_listener_errors = 0
        self._udp_truncated_datagrams = 0
        self._udp_invalid_source_datagrams = 0
        self._udp_receive_errors = 0
        self._receive_errors: dict[str, int | None] = {}
        self._tcp_active_connections = 0
        self._tcp_accepted_connections = 0
        self._traffic = {transport.value: dict(received_records=0, received_payload_bytes=0,
            raw_confirmed_records=0, raw_confirmed_payload_bytes=0, rejected_before_admission=0)
            for transport in IntegerSyslogTransport}
        self._failure_code: str | None = None
        self._capacity_rejections = 0
        self._rejected_before_admission = 0
        self._listeners: BoundSyslogListeners | None = None
        self._rollback_listeners: BoundSyslogListeners | None = None
        self._rollback_failure: BaseException | None = None
        self._startup_pending: Thread | None = None
        self._socket: socket.socket | None = None
        self._thread: Thread | None = None
        self._tcp_thread: Thread | None = None
        self._retired_tcp_workers: tuple[Thread,...] = ()
        self._workers: list[Thread] = []
        self._admission: IntegerSyslogRawAdmission | None = None
        self._native_receive_scope: IntegerSyslogRawAdmission | None = None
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

    def loss_snapshot(self) -> dict[str, int | str]:
        """Only application-observed loss; never infer the OS UDP drop count."""
        with self._lock:
            return {
                "capacity_rejections": self._capacity_rejections,
                "tcp_connections_rejected_at_capacity": self._tcp_connections_rejected_at_capacity,
                "tcp_framing_rejections": self._tcp_framing_rejections,
                "tcp_truncated_octet_frames": self._tcp_truncated_octet_frames,
                "tcp_receive_errors": self._tcp_receive_errors,
                "tcp_listener_errors": self._tcp_listener_errors,
                "udp_truncated_datagrams": self._udp_truncated_datagrams,
                "udp_invalid_source_datagrams": self._udp_invalid_source_datagrams,
                "udp_receive_errors": self._udp_receive_errors,
                "rejected_before_admission": self._rejected_before_admission,
                **({"failure_code": self._failure_code} if self._failure_code else {}),
                **({"unconfirmed_records": self._unconfirmed_records} if self._unconfirmed_records else {}),
                **({"drain_timeout_count": self._drain_timeout_count} if self._drain_timeout_count else {}),
            }

    def traffic_snapshot(self) -> dict[str, object]:
        """Application-observed complete payloads versus exact durable receipts.

        Neither frame bytes nor handler counts are network loss estimates.
        Active TCP handlers include received records still draining to Raw.
        """
        with self._lock:
            tcp = dict(self._traffic["TCP"], active_connections=self._tcp_active_connections,
                       accepted_connections=self._tcp_accepted_connections)
            return {"TCP":tcp, "UDP":dict(self._traffic["UDP"])}

    def _report_connection(self, opened: bool) -> None:
        with self._lock:
            if opened:
                self._tcp_active_connections += 1
                self._tcp_accepted_connections += 1
            else:
                self._tcp_active_connections -= 1

    def _count_payload(self, transport, size, *, confirmed=False):
        # Caller holds the short state lock; no disk or per-frame object cache.
        counts = self._traffic[transport.value]
        key = "raw_confirmed" if confirmed else "received"
        counts[key+"_records"] += 1
        counts[key+"_payload_bytes"] += size

    @property
    def availability(self) -> str:
        with self._lock:
            if self._listeners is not None:
                return "partial" if self._state is IntegerSyslogIngressState.PARTIAL else self._listeners.availability
            return (
                "unavailable"
                if self._state is IntegerSyslogIngressState.UNAVAILABLE
                else "stopped"
            )

    @property
    def bind_errors(self) -> dict[str, int | None]:
        with self._lock:
            return {} if self._listeners is None else dict(self._listeners.bind_errors)

    @property
    def receive_errors(self) -> dict[str, int | None]:
        with self._lock:
            return dict(self._receive_errors)

    @property
    def address(self) -> tuple[str, int] | None:
        with self._lock:
            if self._listeners is None:
                return None
            if self._listeners.udp is not None:
                return self._listeners.udp.getsockname()
            if self._listeners.tcp is not None:
                return self._listeners.tcp.server_address
            return None

    @property
    def tcp_address(self) -> tuple[str, int] | None:
        with self._lock:
            return (
                None
                if self._listeners is None or self._listeners.tcp is None
                else self._listeners.tcp.server_address
            )

    @property
    def udp_address(self) -> tuple[str, int] | None:
        with self._lock:
            return (
                None
                if self._listeners is None or self._listeners.udp is None
                else self._listeners.udp.getsockname()
            )

    def start(self, *, host: str = _LOOPBACK_HOST, port: int = 0) -> tuple[str, int]:
        self._validate_listener(host, port)
        config = SyslogListenerConfig(address=host, port=port) if port else None
        return self._start_listeners(config)

    def start_configured(self, config: SyslogListenerConfig) -> tuple[str, int]:
        """Use the product configuration shape without granting field capture authority."""
        validate_integer_syslog_test_config(config)
        return self._start_listeners(config)

    def _listener_callbacks(self):
        callbacks = {
            "stop_requested": self._stop,
            "submit": self._submit_frame,
            "report_rejection": self._report_rejection,
            "report_connection": self._report_connection,
        }
        if callable(getattr(self._durable, "persist_batch", None)):
            callbacks.update(submit_batch=self._submit_tcp_batch, batch_limit=_GROUP_RECORDS)
        return callbacks

    def retry_missing_listener(self, config: SyslogListenerConfig) -> bool:
        """Rebind only the failed protocol of the admitted, current run."""
        with self._lifecycle_lock:
            with self._lock:
                listeners = self._listeners
                if (self._stop.is_set() or self._shutdown_requested.is_set()
                        or self._state is not IntegerSyslogIngressState.PARTIAL
                        or self._admission is None or listeners is None):
                    raise RuntimeError("no current partially bound Syslog run")
                if not config.tcp_enabled or not config.udp_enabled:
                    raise ValueError("partial listener requires both configured protocols")
                recover_tcp = listeners.tcp is None and listeners.udp is not None
                recover_udp = listeners.udp is None and listeners.tcp is not None
                if not (recover_tcp or recover_udp):
                    raise RuntimeError("no failed Syslog protocol to retry")
                if recover_tcp and any(thread.is_alive() for thread in self._retired_tcp_workers):
                    # No replacement acceptor while old clients still hold
                    # native Raw receipts or drain their received messages.
                    return False
                if recover_udp and self._thread is not None and self._thread.is_alive():
                    # The failed adapter must cease using its original
                    # socket/received scope before a replacement can start.
                    return False
                address = listeners.udp.getsockname() if recover_tcp else listeners.tcp.server_address
                if tuple(address[:2]) != (config.address, config.port):
                    raise PermissionError("Syslog retry configuration changed")
            missing = SyslogListenerConfig(config.address, config.port, recover_tcp, recover_udp)
            recovered = bind_syslog_listeners(missing, **self._listener_callbacks())
            with self._lock:
                if (self._stop.is_set() or self._shutdown_requested.is_set()
                        or self._state is not IntegerSyslogIngressState.PARTIAL):
                    recovered.close()
                    raise RuntimeError("Syslog retry interrupted")
                if recovered.availability == "unavailable":
                    listeners.bind_errors.update(recovered.bind_errors)
                    self._last_error = self._partial_listener_reason(listeners)
                    return False
                if recover_tcp:
                    worker = Thread(target=self._serve_tcp, args=(recovered.tcp,),
                                    name="ground-integer-syslog-tcp", daemon=True)
                    listeners.tcp = recovered.tcp
                    listeners.bind_errors.pop("TCP", None)
                else:
                    worker = Thread(target=self._receive, args=(recovered.udp,),
                                    name="ground-integer-syslog-udp", daemon=True)
                    listeners.udp = recovered.udp
                    self._socket = recovered.udp
                    listeners.bind_errors.pop("UDP", None)
                # Failed adapters remain in the drain set until they exit.
                # Once exited, repeated recovery must not accumulate threads.
                self._workers = [thread for thread in self._workers if thread.is_alive()]
                self._workers.append(worker)
                self._state = IntegerSyslogIngressState.RUNNING
                self._last_error = None
                try:
                    worker.start()
                except RuntimeError:
                    # The new socket cannot claim listening without a worker.
                    self._workers.remove(worker)
                    if recover_tcp:
                        listeners.tcp = None
                        listeners.bind_errors["TCP"] = None
                    else:
                        listeners.udp = None
                        self._socket = None
                        listeners.bind_errors["UDP"] = None
                    recovered.close()
                    self._state = IntegerSyslogIngressState.PARTIAL
                    self._last_error = self._partial_listener_reason(listeners)
                    return False
                if recover_udp:
                    self._thread = worker
                    self._receive_errors.pop("UDP",None)
                else:
                    self._tcp_thread = worker
                    self._retired_tcp_workers = ()
                    self._receive_errors.pop("TCP",None)
                if self._stop.is_set() or self._shutdown_requested.is_set():
                    # Keep the new socket and thread in the same owner's drain
                    # set; do not report a recovered listener during shutdown.
                    raise RuntimeError("Syslog retry interrupted")
                return True

    def _start_listeners(self, config: SyslogListenerConfig | None) -> tuple[str, int]:
        with self._lifecycle_lock:
            with self._lock:
                if self._rollback_listeners is not None or self._startup_pending is not None:
                    raise IntegerSyslogIngressUnavailable("Syslog startup listener drain is unconfirmed")
                if any(worker.is_alive() for worker in self._workers):
                    raise RuntimeError("integer Syslog ingress is already running")
                self._stop.clear()
                if self._shutdown_requested.is_set():
                    self._stop.set()
                    raise IntegerSyslogIngressUnavailable("integer Syslog owner shutdown requested")
            listeners: BoundSyslogListeners | None = None
            try:
                callbacks = self._listener_callbacks()
                if config is None:
                    listeners = bind_integer_test_ephemeral_syslog_listeners(**callbacks)
                else:
                    listeners = bind_syslog_listeners(config, **callbacks)
                # TCP transport owns its idle timeout. The short accept-loop
                # poll below is not a per-client framing/receive deadline.
                if listeners.tcp is None and listeners.udp is None:
                    reason = self._listener_unavailable_reason(listeners)
                    self._fail_closed(reason)
                    if config is not None:
                        enabled = {transport for transport, is_enabled in (
                            ("TCP", config.tcp_enabled), ("UDP", config.udp_enabled),
                        ) if is_enabled}
                        if enabled and listeners.bind_errors.keys() == enabled and all(
                            error in {errno.EADDRINUSE, errno.EACCES, 10048, 10013}
                            for error in listeners.bind_errors.values()
                        ):
                            raise IntegerSyslogBindUnavailable(reason)
                    raise IntegerSyslogIngressUnavailable(reason)
                admission = self._admit()
                if self._shutdown_requested.is_set():
                    raise IntegerSyslogIngressUnavailable("integer Syslog owner shutdown requested")
            except IntegerSyslogIngressUnavailable as failure:
                if listeners is not None:
                    self._rollback_unstarted_listeners(listeners, failure)
                raise
            except Exception as exc:  # Listener startup fails closed.
                reason = f"INTEGER_SYSLOG_LISTENER_START_FAILED: {exc.__class__.__name__}: {exc}"
                self._fail_closed(reason)
                failure = IntegerSyslogIngressUnavailable(reason)
                if listeners is not None:
                    self._rollback_unstarted_listeners(listeners, failure)
                raise failure from exc
            ready = Event()
            committed = False

            def receive_after_start(target, listener):
                ready.wait()
                # A later generation clearing the shared stop event grants
                # no permission to this aborted worker.
                if committed and not self._stop.is_set():
                    target(listener)

            workers: list[Thread] = []
            try:
                udp_thread = (
                    Thread(target=receive_after_start, args=(self._receive, listeners.udp),
                           name="ground-integer-syslog-udp", daemon=True)
                    if listeners.udp is not None else None
                )
                tcp_thread = (
                    Thread(target=receive_after_start, args=(self._serve_tcp, listeners.tcp),
                           name="ground-integer-syslog-tcp", daemon=True)
                    if listeners.tcp is not None else None
                )
                workers = [thread for thread in (udp_thread, tcp_thread) if thread is not None]
                with self._lock:
                    # Keep exact ownership before invoking Thread.start(),
                    # but no worker may read before startup is committed.
                    self._listeners = listeners
                    self._workers = workers
                for worker in workers:
                    self._startup_pending = worker
                    # No exception type or message proves that bootstrap did
                    # not start. Only returning normally clears this marker.
                    worker.start()
                    self._startup_pending = None
                if self._shutdown_requested.is_set():
                    raise IntegerSyslogIngressUnavailable("integer Syslog owner shutdown requested")
                partial_error = self._partial_listener_reason(listeners)
                with self._lock:
                    self._receive_errors.clear()
                    self._admission = admission
                    self._native_receive_scope = admission
                    self._socket = listeners.udp
                    self._thread = udp_thread
                    self._tcp_thread = tcp_thread
                    self._retired_tcp_workers = ()
                    self._state = (
                        IntegerSyslogIngressState.PARTIAL
                        if listeners.availability == "partial"
                        else IntegerSyslogIngressState.RUNNING
                    )
                    self._last_error = partial_error
                    self._failure_code = None
            except BaseException as exc:
                reason = f"INTEGER_SYSLOG_LISTENER_START_FAILED: {type(exc).__name__}: {exc}"
                if self._startup_pending is not None:
                    note = (
                        "Syslog worker bootstrap drain unconfirmed: prove the original thread exited "
                        "or perform an operator-controlled restart"
                    )
                    exc.add_note(note)
                    reason = f"{reason}; {note}"
                self._fail_closed(reason)
                with self._lock:
                    self._admission = None
                    self._native_receive_scope = None
                    self._listeners = None
                    self._socket = None
                    self._rollback_listeners = listeners
                    self._rollback_failure = exc
                # The gate is released below even when rollback raises. The
                # stop flag ensures an already-started worker never reads.
                handlers = self._retry_unstarted_listener_close(listeners)
                if handlers is not None:
                    ready.set()
                    deadline = monotonic() + 2.0
                    for worker in dict.fromkeys(workers + list(handlers)):
                        if worker is not self._startup_pending and worker.ident is not None:
                            worker.join(timeout=max(0.0, deadline - monotonic()))
                raise
            else:
                committed = True
            finally:
                ready.set()
            address = self.address
            if address is None:
                self.stop(timeout=0)
                reason = "INTEGER_SYSLOG_LISTENER_START_FAILED: no listener address"
                self._fail_closed(reason)
                raise IntegerSyslogIngressUnavailable(reason)
            return str(address[0]), int(address[1])

    def request_shutdown(self) -> None:
        """Permanently close this owner's admission without joining workers."""
        self._shutdown_requested.set()
        self._stop.set()

    def stop(self, *, timeout: float = 2.0) -> bool:
        with self._lifecycle_lock:
            deadline = monotonic() + max(0.0, float(timeout))
            self._stop.set()
            with self._lock:
                listeners = self._listeners
                rollback = self._rollback_listeners
                pending_start = self._startup_pending
                workers = list(self._workers)
                self._admission = None
            handler_threads: tuple[Thread, ...] = ()
            if rollback is not None:
                closed_handlers = self._retry_unstarted_listener_close(rollback)
                if closed_handlers is None:
                    return False
                handler_threads = closed_handlers
            elif listeners is not None:
                handler_threads = self._close_listeners(listeners)
            drain_threads = list(dict.fromkeys(workers + list(handler_threads)))
            pending_joined = False
            for worker in drain_threads:
                if worker.ident is None:
                    continue
                if worker is pending_start:
                    try:
                        worker.join(timeout=max(0.0, deadline - monotonic()))
                    except RuntimeError:
                        # ident can become visible before the startup latch.
                        # A fenced receive path is not a physical exit proof.
                        continue
                    pending_joined = True
                else:
                    worker.join(timeout=max(0.0, deadline - monotonic()))
            stopped = all(not worker.is_alive() for worker in drain_threads) and (
                pending_start is None or pending_joined
            )
            with self._lock:
                if pending_joined and not pending_start.is_alive():
                    self._startup_pending = None
                if self._listeners is listeners:
                    self._listeners = None
                    self._socket = None
                self._workers = [worker for worker in drain_threads if worker.is_alive() or worker is self._startup_pending]
                self._thread = self._workers[0] if self._workers else None
                if stopped:
                    self._native_receive_scope = None
                    self._tcp_thread = None
                    self._retired_tcp_workers = ()
                if stopped and self._failure_code == "DRAIN_UNCONFIRMED":
                    # A terminal Raw or publication error replaces the temporary drain error.
                    self._state = IntegerSyslogIngressState.STOPPED
                    self._failure_code = None
                    self._last_error = None
                elif stopped and (self._state in {
                    IntegerSyslogIngressState.RUNNING,
                    IntegerSyslogIngressState.PARTIAL,
                } or self._receive_errors and self._failure_code is None):
                    # Transport-only outage is not Raw durability uncertainty.
                    # Once all workers drain, the owner may seal its verified prefix.
                    self._state = IntegerSyslogIngressState.STOPPED
                elif not stopped:
                    if callable(getattr(self._durable,"persist_batch",None)):
                        self._drain_timeout_count += 1
                    self._state = IntegerSyslogIngressState.UNAVAILABLE
                    if self._failure_code is None:
                        self._last_error = "INTEGER_SYSLOG_STOP_DRAIN_PENDING"
                        self._failure_code = "DRAIN_UNCONFIRMED"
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
        if address.version != 4 or str(address) != _LOOPBACK_HOST:
            raise ValueError("host must be 127.0.0.1")
        if type(port) is not int or not (port == 0 or 1_024 <= port <= 65_535):
            raise ValueError("port must be 0 or a high integer port")

    @staticmethod
    def _partial_listener_reason(listeners: BoundSyslogListeners) -> str | None:
        if listeners.availability != "partial":
            return None
        details = ", ".join(
            f"{transport} errno={errno if errno is not None else 'unknown'}"
            for transport, errno in sorted(listeners.bind_errors.items())
        )
        return f"INTEGER_SYSLOG_LISTENER_PARTIAL: {details}"

    @classmethod
    def _listener_unavailable_reason(cls, listeners: BoundSyslogListeners) -> str:
        return cls._partial_listener_reason(listeners) or "INTEGER_SYSLOG_LISTENER_UNAVAILABLE"

    def _rollback_unstarted_listeners(
        self, listeners: BoundSyslogListeners, failure: IntegerSyslogIngressUnavailable,
    ) -> None:
        # Under the lifecycle lock, before any receive worker starts. Own
        # these listeners for close only; do not expose them as active.
        self._fail_closed(str(failure), code="LISTENER_START_FAILED")
        with self._lock:
            self._rollback_listeners = listeners
            self._rollback_failure = failure
        self._retry_unstarted_listener_close(listeners)

    def _retry_unstarted_listener_close(self, listeners: BoundSyslogListeners) -> tuple[Thread, ...] | None:
        try:
            handlers = self._close_listeners(listeners)
        except (OSError, RuntimeError) as cleanup:
            reason = f"Syslog startup listener close unconfirmed: {type(cleanup).__name__}: {cleanup}"
            with self._lock:
                failure = self._rollback_failure
                if failure is not None:
                    notes = getattr(failure, "__notes__", ())
                    other = tuple(note for note in notes if not note.startswith("Syslog startup listener close unconfirmed:"))
                    if len(notes) == len(other):
                        failure.add_note(reason)
                    self._last_error = "; ".join((str(failure), *other, reason))
            return None
        with self._lock:
            self._rollback_listeners = None
            self._rollback_failure = None
        return handlers

    def _close_listeners(self, listeners: BoundSyslogListeners) -> tuple[Thread, ...]:
        handler_threads: tuple[Thread, ...] = ()
        try:
            if listeners.tcp is not None:
                # Native server fences dispatch while snapshotting started
                # handlers and interrupting client reads, without joining.
                handler_threads = listeners.tcp.close_for_ingress()
                # Retain ownership before clearing the TCP listener or closing
                # UDP: either later operation may fail before this tuple reaches
                # stop(). A retry must still join every acquired handler.
                with self._lock:
                    self._workers.extend(thread for thread in handler_threads if thread not in self._workers)
                listeners.tcp = None
        finally:
            listeners.close()
        return handler_threads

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
        try:
            resume = getattr(self._durable, "next_sequence", None)
            if callable(resume):
                next_sequence = resume(admission)
                if type(next_sequence) is not int or next_sequence < 1:
                    raise ValueError("durable Raw next sequence must be a positive integer")
                self._sequence = next_sequence - 1
        except Exception as exc:
            reason = f"integer Syslog Raw restart admission failed: {exc.__class__.__name__}: {exc}"
            self._fail_closed(reason)
            raise IntegerSyslogIngressUnavailable(reason) from exc
        return admission

    def _receive(self, sock: socket.socket | None = None) -> None:
        sock = sock or self._socket
        if sock is None:
            return
        if callable(getattr(self._durable, "persist_batch", None)):
            self._receive_native_udp(sock)
        else:
            run_udp_receive_loop(sock, self._stop, self._on_datagram, self._on_socket_error,
                                 on_truncated=self._report_udp_truncation)

    def _report_udp_truncation(self) -> None:
        # One explicitly observed incomplete datagram, not an estimate of
        # missing messages or bytes. It must never be admitted as complete Raw.
        with self._lock:
            self._udp_truncated_datagrams += 1

    def _report_udp_invalid_source(self) -> None:
        with self._lock:
            self._udp_invalid_source_datagrams += 1

    def _receive_udp_record(self,sock):
        try:
            payload,source=receive_complete_udp_datagram(sock,UDP_MAX_PAYLOAD)
        except UdpDatagramTruncated:
            self._report_udp_truncation()
            return None
        try:
            source_ip,source_port=self._validate_source(source)
        except ValueError:
            self._report_udp_invalid_source()
            return None
        return payload,source_ip,source_port,IntegerSyslogTransport.UDP,time_ns()

    def _receive_native_udp(self, sock) -> None:
        # Drain only datagrams already readable into a bounded group; no
        # waiting for future traffic or introducing an unbounded receive queue.
        with self._lock:
            receive_scope = self._admission
        while not self._stop.is_set():
            try:
                record=self._receive_udp_record(sock)
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop.is_set():
                    self._on_native_udp_error(sock,exc)
                return
            records = [] if record is None else [record]
            error = None
            # Rejected datagrams also consume the receive-attempt budget;
            # an endless stream of invalid input cannot extend a group.
            for _ in range(_GROUP_RECORDS-1):
                if self._stop.is_set():
                    break
                try:
                    if not select([sock], [], [], 0)[0]:
                        break
                    record=self._receive_udp_record(sock)
                    if record is not None:
                        records.append(record)
                except socket.timeout:
                    break
                except (OSError, ValueError) as exc:
                    # A concurrent socket close may surface as a negative fd
                    # in select(), not OSError. The already received prefix
                    # still goes through the same explicit admission path.
                    error = exc
                    break
            if records:
                self._group_handoff_records(tuple(records), received_scope=receive_scope)
            if error is not None:
                if not self._stop.is_set():
                    self._on_native_udp_error(sock,error if isinstance(error, OSError) else OSError(str(error)))
                return

    def _serve_tcp(self, server: TcpServer | None) -> None:
        if server is None:
            return
        server.timeout = _RECEIVE_TIMEOUT_SECONDS
        while not self._stop.is_set():
            try:
                server.handle_request()
            except (TcpListenerFault,OSError) as exc:
                error=exc.error if isinstance(exc,TcpListenerFault) else exc
                if not self._stop.is_set():
                    if callable(getattr(self._durable,"persist_batch",None)):
                        self._on_native_tcp_error(server,error)
                    else:
                        self._fail_closed(f"INTEGER_SYSLOG_TCP_RECEIVE_FAILED: {type(error).__name__}: {error}")
                return
            except ValueError as exc:
                # selectors raises ValueError for a closed/negative fd, not
                # necessarily OSError. Do not classify unrelated errors as
                # a proven independent listening-socket failure.
                if not self._stop.is_set():
                    if server.socket.fileno()<0 and callable(getattr(self._durable,"persist_batch",None)):
                        self._on_native_tcp_error(server,OSError(str(exc)))
                    else:
                        self._fail_closed(f"INTEGER_SYSLOG_TCP_LOOP_FAILED: {type(exc).__name__}: {exc}")
                return

    def _submit_frame(
        self, payload: bytes, source: tuple[str, int], transport: str
    ) -> bool:
        return self.handoff(payload, source, transport) is not None

    def _submit_tcp_batch(self, frames, source):
        with self._lock:
            received_scope = self._native_receive_scope
        source_ip, source_port = self._validate_source(source)
        records = tuple((payload, source_ip, source_port, IntegerSyslogTransport.TCP, received_ns)
                        for payload, received_ns in frames)
        receipts = self._group_handoff_records(records, received_scope=received_scope)
        return all(receipt is not None for receipt in receipts)

    def _report_rejection(self, source: tuple[str, int], reason: str) -> None:
        del source
        with self._lock:
            if reason == TCP_CONNECTION_CAPACITY_REJECTION:
                # A closed excess connection is known; how many sender
                # messages might have been lost is not observable here.
                self._tcp_connections_rejected_at_capacity += 1
                return
            # Explicit shutdown can interrupt an incomplete socket read. It
            # does not tell us whether a remote sender's frame was truncated.
            if not self._stop.is_set():
                if reason in _TCP_FRAMING_REJECTION_REASONS:
                    self._tcp_framing_rejections += 1
                    if reason in _TCP_TRUNCATED_FRAME_REASONS:
                        self._tcp_truncated_octet_frames += 1
                elif reason == "Syslog TCP receive failed":
                    self._tcp_receive_errors += 1
            if self._state in {
                IntegerSyslogIngressState.RUNNING,
                IntegerSyslogIngressState.PARTIAL,
            } and self._last_error is None:
                self._last_error = f"INTEGER_SYSLOG_FRAME_REJECTED: {reason}"

    def _on_datagram(self, payload: bytes, peer: tuple[str, int]) -> None:
        try:
            self._validate_source(peer)
        except ValueError:
            self._report_udp_invalid_source()
            return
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

        received_ns = time_ns()
        if callable(getattr(self._durable, "persist_batch", None)):
            return self._group_handoff(payload, source_ip, source_port, transport_value, received_ns)
        with self._handoff_lock:
            return self._ordered_handoff(payload, source_ip, source_port, transport_value, received_ns)

    def _group_handoff(self, payload, source_ip, source_port, transport, received_ns):
        return self._group_handoff_records(((payload, source_ip, source_port, transport, received_ns),))[0]

    def _group_handoff_records(self, records, *, received_scope=None):
        if not 1 <= len(records) <= _GROUP_RECORDS:
            raise ValueError("native Syslog group exceeds record budget")
        with self._lock:
            for payload, _, _, transport, _ in records:
                self._count_payload(transport,len(payload))
        condition = self._batch_condition
        with condition:
            # Existing bounded TCP/UDP workers wait here instead of accepting
            # more socket bytes. No additional message is admitted while full.
            condition.wait_for(lambda: len(self._batch_pending) + len(records) <= _GROUP_RECORDS or self._batch_failed)
            with self._lock:
                admission = self._admission
                # Only the native socket workers may drain complete messages
                # they already read under the active run. Stop joins workers
                # before the native writer is closed. Public handoff calls
                # cannot supply this scope or admit new frames after stop.
                draining_received = (
                    received_scope is not None and self._stop.is_set()
                    and (admission is None or admission == received_scope)
                    and self._failure_code in {None, "DRAIN_UNCONFIRMED"}
                )
                if draining_received:
                    admission = received_scope
                if self._batch_failed or admission is None or (not draining_received and (
                    self._stop.is_set() or self._state not in {
                        IntegerSyslogIngressState.RUNNING, IntegerSyslogIngressState.PARTIAL,
                    }
                )):
                    self._rejected_before_admission = min(self._rejected_before_admission + len(records), 2**63 - 1)
                    for _, _, _, transport, _ in records:
                        self._traffic[transport.value]["rejected_before_admission"] += 1
                    return (None,) * len(records)
                first = _positive_integer(self._sequence + 1, "sequence")
                self._sequence = _positive_integer(self._sequence + len(records), "sequence")
            items = tuple(_BatchFrame(IntegerSyslogEnvelope(
                admission.site_id, admission.run_id, admission.session_id, admission.raw_stream_id,
                first + index, payload, source_ip, source_port, transport, received_ns,
            )) for index, (payload, source_ip, source_port, transport, received_ns) in enumerate(records))
            self._batch_pending.extend(items)
            condition.notify_all()
            while not items[0].complete:
                if not self._batch_active:
                    self._batch_active = True
                    # One existing receiver becomes the leader for this group;
                    # only a short bounded wait permits peers to join.
                    condition.wait_for(lambda: len(self._batch_pending) >= _GROUP_RECORDS,
                                       timeout=_GROUP_WAIT_SECONDS)
                    group = tuple(self._batch_pending)
                    self._batch_pending.clear()
                    condition.notify_all()
                    break
                condition.wait()
            else:
                return tuple(item.receipt for item in items)

        failed = False
        try:
            envelopes = tuple(frame.envelope for frame in group)
            returned = self._durable.persist_batch(envelopes)
            if type(returned) is not tuple or len(returned) != len(group):
                raise ValueError("integer Raw batch did not return every durable receipt")
            receipts = tuple(self._validate_receipt(env, receipt)
                             for env, receipt in zip(envelopes, returned))
        except BaseException as exc:
            failed = True
            with self._lock:
                self._unconfirmed_records += len(group)
            self._fail_closed(f"INTEGER_SYSLOG_DURABILITY_UNCONFIRMED: {type(exc).__name__}: {exc}",
                              code="DURABILITY_UNCONFIRMED")
        else:
            with self._lock:
                for frame in group:
                    self._count_payload(frame.envelope.transport,len(frame.envelope.payload),confirmed=True)
            try:
                for frame, receipt in zip(group, receipts):
                    self._publish(frame.envelope, receipt)
                    frame.receipt = receipt
            except BaseException as exc:
                failed = True
                self._fail_closed(f"integer Syslog publication failed: {type(exc).__name__}: {exc}",
                                  code="PUBLICATION_FAILED")
        finally:
            with condition:
                for frame in group:
                    frame.complete = True
                if failed or any(frame.receipt is None for frame in group):
                    self._batch_failed = True
                    # These pending entries were admitted but never persisted.
                    # Preserve their uncertainty explicitly; never retry under
                    # guessed sequence identity or report success.
                    with self._lock:
                        self._unconfirmed_records += len(self._batch_pending)
                    for frame in self._batch_pending:
                        frame.complete = True
                    self._batch_pending.clear()
                self._batch_active = False
                condition.notify_all()
        return tuple(item.receipt for item in items)

    def _ordered_handoff(
        self, payload: bytes, source_ip: str, source_port: int,
        transport: IntegerSyslogTransport, received_ns: int,
    ) -> IntegerSyslogDurableReceipt | None:
        # Admission/sequence assignment is short; neither lifecycle nor state
        # mutex is held across Raw fsync, the durable receipt, or publication.
        # Stop may revoke admission while the one already admitted frame drains.
        with self._lock:
            self._count_payload(transport,len(payload))
            admission = self._admission
            if self._stop.is_set() or self._state not in {
                IntegerSyslogIngressState.RUNNING,
                IntegerSyslogIngressState.PARTIAL,
            } or admission is None:
                self._rejected_before_admission = min(self._rejected_before_admission + 1, 2**63 - 1)
                self._traffic[transport.value]["rejected_before_admission"] += 1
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
                transport=transport,
                received_ns=received_ns,
            )
            receipt = self._durable.persist(envelope)  # type: ignore[union-attr]
            receipt = self._validate_receipt(envelope, receipt)
        except IntegerSyslogReceiptCapacityExceeded:
            with self._lock:
                self._capacity_rejections += 1
            self._fail_closed("INTEGER_SYSLOG_TEST_CAPACITY_EXHAUSTED", code="CAPACITY_EXHAUSTED")
            return None
        except Exception as exc:  # noqa: BLE001 - adapter failures must fail closed
            self._fail_closed(
                "INTEGER_SYSLOG_DURABILITY_UNCONFIRMED: "
                f"{exc.__class__.__name__}: {exc}",
                code="DURABILITY_UNCONFIRMED",
            )
            return None
        with self._lock:
            self._count_payload(transport,len(payload),confirmed=True)
        try:
            self._publish(envelope, receipt)
        except Exception as exc:  # noqa: BLE001 - publication failures must fail closed
            self._fail_closed(
                f"integer Syslog publication failed: {exc.__class__.__name__}: {exc}",
                code="PUBLICATION_FAILED",
            )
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

    def _on_native_tcp_error(self,server,error: OSError) -> None:
        """Fence failed acceptor and track every old client until actual drain."""
        with self._lock:
            listeners=self._listeners
            if self._stop.is_set() or self._failure_code is not None or listeners is None or listeners.tcp is not server:
                return
            self._tcp_listener_errors += 1
            self._receive_errors["TCP"]=getattr(error,"winerror",None) or error.errno
            self._last_error=f"INTEGER_SYSLOG_TCP_LISTENER_FAILED: {type(error).__name__}: {error}"
            try:
                handlers=server.close_for_ingress()
            except OSError:
                # Keep failure global if socket release cannot be proven;
                # close_for_ingress retains the exact handler set for stop.
                self._failure_code="TCP_RELEASE_UNCONFIRMED"
                self._state=IntegerSyslogIngressState.UNAVAILABLE
                self._stop.set()
                return
            self._retired_tcp_workers=tuple(thread for thread in (self._tcp_thread,*handlers) if thread is not None)
            self._workers.extend(thread for thread in self._retired_tcp_workers if thread not in self._workers)
            listeners.tcp=None
            if listeners.udp is not None:
                self._state=IntegerSyslogIngressState.PARTIAL
            else:
                self._state=IntegerSyslogIngressState.UNAVAILABLE
                self._stop.set()

    def _on_native_udp_error(self,sock,error: OSError) -> None:
        """An independent socket fault must not revoke healthy TCP or Raw proof."""
        with self._lock:
            listeners=self._listeners
            if self._stop.is_set() or self._failure_code is not None or listeners is None or listeners.udp is not sock:
                return
            self._udp_receive_errors += 1
            self._receive_errors["UDP"]=getattr(error,"winerror",None) or error.errno
            self._last_error=f"INTEGER_SYSLOG_UDP_RECEIVE_FAILED: {type(error).__name__}: {error}"
            try:
                sock.close()
            except OSError:
                # A socket whose release itself is unconfirmed cannot safely
                # be replaced or treated as a cleanly isolated transport.
                self._failure_code="UDP_RELEASE_UNCONFIRMED"
                self._state=IntegerSyslogIngressState.UNAVAILABLE
                self._stop.set()
                return
            listeners.udp=None
            self._socket=None
            if listeners.tcp is not None:
                self._state=IntegerSyslogIngressState.PARTIAL
            else:
                self._state=IntegerSyslogIngressState.UNAVAILABLE
                self._stop.set()

    def _on_socket_error(self, error: OSError) -> None:
        self._fail_closed(f"INTEGER_SYSLOG_UDP_RECEIVE_FAILED: {error.__class__.__name__}: {error}")

    def _fail_closed(self, message: str, *, code: str = "INGRESS_UNAVAILABLE") -> None:
        with self._lock:
            if self._failure_code in {None, "DRAIN_UNCONFIRMED"}:
                self._last_error = message
                self._failure_code = code
            self._state = IntegerSyslogIngressState.UNAVAILABLE
            self._stop.set()
