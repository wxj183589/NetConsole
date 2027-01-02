"""Transport adapter for the shared integer Syslog ingress; no persistence claims."""
import errno
import io
import logging
from select import select
import socket
from collections.abc import Callable
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic, time_ns

from netconsole.services.local_network_services.protocols import (
    SYSLOG_TCP_IDLE_TIMEOUT_SECONDS,
    SyslogTcpHandler,
    TcpServer,
)


TCP_CONNECTION_CAPACITY_REJECTION = "tcp_connection_capacity"


class _NoWaitThreadGroup:
    """The ingress joins the exact handler snapshot within its own deadline."""
    def join(self) -> None:
        return


class TcpListenerFault(RuntimeError):
    """Fatal accept error, kept distinct from socketserver's swallowed OSError."""
    def __init__(self,error: OSError):
        super().__init__(str(error))
        self.error=error


_TRANSIENT_ACCEPT_ERRORS={errno.EINTR,errno.EAGAIN,errno.EWOULDBLOCK,errno.ECONNABORTED,errno.ECONNRESET,
                          10004,10035,10053,10054}


class _IntegerSyslogTcpServer(TcpServer):
    def __init__(self, *args, **kwargs):
        self._dispatch_lock = Lock()
        self._ingress_closed = False
        self._retired_handlers: tuple[Thread,...] = ()
        super().__init__(*args, **kwargs)

    def get_request(self):
        # Standard socketserver suppresses every accept OSError. Preserve
        # transient client/interrupt errors, but tell the native owner when
        # the actual listening socket failed.
        try:
            client,address=self.socket.accept()
        except OSError as exc:
            if isinstance(exc,socket.timeout) or (getattr(exc,"winerror",None) or exc.errno) in _TRANSIENT_ACCEPT_ERRORS:
                raise
            raise TcpListenerFault(exc) from exc
        try:
            client.settimeout(self.request_timeout)
            with self._clients_lock:
                self._clients.add(client)
        except BaseException:
            # Failure configuring a newly accepted peer is not listener
            # failure; release this exact peer before socketserver handles it.
            client.close()
            raise
        return client,address

    def process_request(self, request, client_address):
        with self._dispatch_lock:
            if self._ingress_closed or self.stopping.is_set():
                self.shutdown_request(request)
                return
            # Hold through append and start: stop must never snapshot an
            # unstarted thread or omit a late-dispatched handler.
            super().process_request(request, client_address)

    def finish_request(self, request, client_address):
        # Only bounded, actually started handlers count. Capacity-rejected
        # sockets never enter this method; active includes drain-in-progress.
        report = self.report_syslog_connection
        if report is not None:
            report(True)
        try:
            super().finish_request(request, client_address)
        finally:
            if report is not None:
                report(False)

    def close_for_ingress(self) -> tuple[Thread, ...]:
        with self._dispatch_lock:
            if not self._ingress_closed:
                self._ingress_closed = True
                active = getattr(self, "_threads", ())
                self._retired_handlers = tuple(thread for thread in active if isinstance(thread, Thread)) if isinstance(active, list) else ()
                self._threads = _NoWaitThreadGroup()
                self.block_on_close = False
            # Even if closing the listener raises, its exact earlier handler
            # set is retained for a later stop attempt, not forgotten.
            super().server_close()
            return self._retired_handlers

    def report_capacity_rejection(self, client_address):
        self.report_syslog_rejection(client_address, TCP_CONNECTION_CAPACITY_REJECTION)


class _AdmissionClosed(Exception):
    pass


class _StopRequested(Exception):
    """Local cancellation, not peer EOF or a truncated wire frame."""


_READ_STOP_POLL_SECONDS = 0.1


class _StopAwareSocketReader(io.RawIOBase):
    def __init__(self, sock, stream, stopping):
        self._socket = sock
        self._stream = stream  # Keep the socket's makefile reference until handler teardown.
        self._stopping = stopping
        self._idle_timeout = sock.gettimeout()
        self.ready_only = False
        sock.setblocking(False)

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.ready_only:
            return self._stream.readinto(buffer)  # None means would block, not EOF.
        deadline = monotonic() + self._idle_timeout
        while not self._stopping.is_set():
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Syslog TCP idle timeout")
            try:
                if not select((self._socket,), (), (), min(remaining, _READ_STOP_POLL_SECONDS))[0]:
                    continue
                if self._stopping.is_set():
                    break
                count = self._stream.readinto(buffer)
            except OSError:
                if self._stopping.is_set():
                    break
                raise
            if count == 0 and self._stopping.is_set():
                break  # Local SHUT_RDWR can race with the readiness check.
            if count is not None:
                return count
        raise _StopRequested

    def close(self):
        try:
            self._stream.close()
        finally:
            super().close()


class _IntegerSyslogTcpHandler(SyslogTcpHandler):
    exact_application_boundary = True

    def setup(self):
        # The integer adapter owns both single-receipt and native batch reads.
        # Keep the shared SyslogTcpHandler/parser and legacy servers unchanged.
        self.rbufsize = 0
        super().setup()
        try:
            self._native_reader = _StopAwareSocketReader(self.request, self.rfile, self.server.stopping)
            self.rfile = io.BufferedReader(self._native_reader)
        except BaseException:
            self.finish()
            raise

    def handle(self) -> None:
        try:
            if self.server.submit_syslog_batch is None:
                super().handle()
            else:
                self._handle_bounded_batch()
        except (_AdmissionClosed, _StopRequested):
            return

    @staticmethod
    def _complete_buffered_frame(buffer: bytes, maximum: int) -> bool:
        """Only predict whether the existing parser can finish without recv.

        Do not parse or remove payloads here; _read_frame remains the only
        RFC6587/line framing implementation, including all malformed cases.
        A conservative false simply publishes the preceding completed group.
        """
        if not buffer:
            return False
        if buffer[0:1].isdigit():
            for index, byte in enumerate(buffer[1:11], 1):
                if byte == 32:
                    size = int(buffer[:index])
                    return 0 < size <= maximum and len(buffer) >= index + 1 + size
                if not 48 <= byte <= 57:
                    break
            else:
                return False
        end = buffer.find(b"\n", 0, maximum + 2)
        return end >= 0

    def _peek_ready(self) -> bytes:
        # BufferedReader may already have complete frames even when select()
        # sees no bytes at the socket. Nonblocking peek can fetch only bytes
        # immediately available. Normal parser reads still wait for readiness.
        self._native_reader.ready_only = True
        try:
            return self.rfile.peek(1)
        except (OSError, ValueError):
            return b""
        finally:
            self._native_reader.ready_only = False

    def _handle_bounded_batch(self) -> None:
        peer = self.client_address[0]
        while not self.server.stopping.is_set():
            try:
                frame = self._read_frame(peer)
            except OSError:
                self.reject_frame(peer, "Syslog TCP receive failed")
                return
            if frame is None:
                return
            if not frame:
                continue
            records = [(frame, time_ns())]
            terminal = False
            probes = 1
            while probes < self.server.syslog_batch_limit and not self.server.stopping.is_set():
                probes += 1
                if not self._complete_buffered_frame(self._peek_ready(), self.server.max_packet_size):
                    break
                try:
                    frame = self._read_frame(peer)
                except _StopRequested:
                    terminal = True
                    break
                except OSError:
                    self.reject_frame(peer, "Syslog TCP receive failed")
                    terminal = True
                    break
                if frame is None:
                    terminal = True
                    break
                if frame:
                    records.append((frame, time_ns()))
            if not self.server.submit_syslog_batch(tuple(records), self.client_address):
                self.server.report_syslog_rejection(self.client_address, "ingress_not_admitted")
                return
            if terminal:
                return

    def deliver_frame(self, frame: bytes) -> None:
        # Never read the next frame until the common ingress has accepted this
        # one. It may synchronously wait for space, or refuse at its own deadline.
        address = self.client_address
        if not self.server.submit_syslog_frame(frame, address, "TCP"):
            self.server.report_syslog_rejection(address, "ingress_not_admitted")
            raise _AdmissionClosed

    def reject_frame(self, peer: str, reason: str) -> None:
        self.server.report_syslog_rejection(self.client_address, reason)


def open_integer_syslog_tcp(
    address: tuple[str, int],
    *,
    stop_requested: Event,
    submit: Callable[[bytes, tuple[str, int], str], bool],
    report_rejection: Callable[[tuple[str, int], str], None],
    report_connection: Callable[[bool], None] | None = None,
    submit_batch: Callable[[tuple[tuple[bytes, int], ...], tuple[str, int]], bool] | None = None,
    batch_limit: int = 1,
    max_payload: int = 65_535,
    max_connections: int = 32,
) -> TcpServer:
    """Bind an IPv4 listener; the caller owns its worker, stop and Raw lifecycle.

    The returned server has not started accepting. Admission is not a storage
    receipt; the application supplies the same bounded ingress used for UDP.
    """
    if type(max_payload) is not int or not 1 <= max_payload <= 65_535:
        raise ValueError("invalid Syslog TCP payload limit")
    if type(max_connections) is not int or not 1 <= max_connections <= 32:
        raise ValueError("invalid Syslog TCP connection limit")
    if type(batch_limit) is not int or not 1 <= batch_limit <= 12 or (
        submit_batch is not None and not callable(submit_batch)
    ):
        raise ValueError("invalid native Syslog TCP batch contract")
    server = _IntegerSyslogTcpServer(address, _IntegerSyslogTcpHandler, bind_and_activate=False)
    server.stopping = stop_requested
    server.log = logging.getLogger(__name__)
    server.request_timeout = SYSLOG_TCP_IDLE_TIMEOUT_SECONDS
    server.slots = BoundedSemaphore(max_connections)
    server.max_packet_size = max_payload
    server.submit_syslog_frame = submit
    server.submit_syslog_batch = submit_batch
    server.syslog_batch_limit = batch_limit
    server.report_syslog_rejection = report_rejection
    server.report_syslog_connection = report_connection
    try:
        server.server_bind()
        server.server_activate()
    except BaseException:
        server.server_close()
        raise
    return server
