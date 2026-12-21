"""Transport adapter for the shared integer Syslog ingress; no persistence claims."""
import logging
from collections.abc import Callable
from threading import BoundedSemaphore, Event

from netconsole.services.local_network_services.protocols import (
    SYSLOG_TCP_IDLE_TIMEOUT_SECONDS,
    SyslogTcpHandler,
    TcpServer,
)


class _AdmissionClosed(Exception):
    pass


class _IntegerSyslogTcpHandler(SyslogTcpHandler):
    exact_application_boundary = True

    def handle(self) -> None:
        try:
            super().handle()
        except _AdmissionClosed:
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
    server = TcpServer(address, _IntegerSyslogTcpHandler, bind_and_activate=False)
    server.stopping = stop_requested
    server.log = logging.getLogger(__name__)
    server.request_timeout = SYSLOG_TCP_IDLE_TIMEOUT_SECONDS
    server.slots = BoundedSemaphore(max_connections)
    server.max_packet_size = max_payload
    server.submit_syslog_frame = submit
    server.report_syslog_rejection = report_rejection
    try:
        server.server_bind()
        server.server_activate()
    except BaseException:
        server.server_close()
        raise
    return server
