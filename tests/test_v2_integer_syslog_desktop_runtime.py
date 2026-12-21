"""Desktop integer Syslog ingress uses the formal Raw/Facts handoff."""

from hashlib import sha256
import socket
from time import monotonic, sleep

from netconsole.backend.electron_integer_syslog import IntegerSyslogDesktopApplication
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission,
)
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig


class _Durable:
    def __init__(self) -> None:
        self.receipts: list[IntegerSyslogEnvelope] = []
        self.facts: list[dict[str, object]] = []

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission:
        return IntegerSyslogRawAdmission(site_id, run_id, 31, 41)

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
        self.receipts.append(envelope)
        return IntegerSyslogDurableReceipt(
            envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id,
            envelope.sequence, sha256(envelope.payload).hexdigest(), len(envelope.payload),
        )

    def project(self, envelope: IntegerSyslogEnvelope, receipt: IntegerSyslogDurableReceipt) -> bool:
        self.facts.append({"sequence": envelope.sequence, "raw_sha256": receipt.raw_sha256})
        return True

    def replay_facts(self) -> int:
        return 0

    def read_facts(self) -> tuple[dict[str, object], ...]:
        return tuple(self.facts)


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_desktop_syslog_uses_configured_udp_and_projects_facts(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    durable = _Durable()
    application = IntegerSyslogDesktopApplication(site_id=7, run_id=11, durable=durable)
    address = ("127.0.0.1", _free_udp_port())
    try:
        assert application.start(
            SyslogListenerConfig(address=address[0], port=address[1], tcp_enabled=False, udp_enabled=True),
        ) == address
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"<13>desktop integer syslog\n", address)
        deadline = monotonic() + 2.0
        while not durable.facts and monotonic() < deadline:
            sleep(0.01)
        assert len(durable.receipts) == 1
        assert application.readback()[0]["sequence"] == 1
    finally:
        assert application.stop()
