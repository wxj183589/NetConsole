"""Formal Desktop Syslog adapter tests; no Electron caller is exercised here."""

from __future__ import annotations

from hashlib import sha256
import socket
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from netconsole.backend.electron_integer_syslog import IntegerSyslogDesktopApplication
from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    TrustedIntegerSyslogDesktopApproval,
    syslog_listener_revision,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogRawAdmission,
)
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig


class _Durable:
    def __init__(self) -> None:
        self.receipts: list[IntegerSyslogEnvelope] = []
        self.facts: list[dict[str, object]] = []

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission:
        return IntegerSyslogRawAdmission(site_id, run_id, 31, 41)

    def next_sequence(self, _admission: IntegerSyslogRawAdmission) -> int:
        return len(self.receipts) + 1

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
        self.receipts.append(envelope)
        return IntegerSyslogDurableReceipt(
            envelope.site_id,
            envelope.run_id,
            envelope.session_id,
            envelope.raw_stream_id,
            envelope.sequence,
            sha256(envelope.payload).hexdigest(),
            len(envelope.payload),
        )

    def project(self, envelope: IntegerSyslogEnvelope, receipt: IntegerSyslogDurableReceipt) -> bool:
        self.facts.append({
            "sequence": envelope.sequence,
            "transport": envelope.transport.value,
            "raw_sha256": receipt.raw_sha256,
        })
        return True

    def replay_facts(self) -> int:
        return 0

    def read_facts(self) -> tuple[dict[str, object], ...]:
        return tuple(self.facts)


def _free_high_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _free_dual_protocol_port() -> int:
    for _ in range(32):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, socket.socket() as tcp:
                udp.bind(("127.0.0.1", 0))
                port = int(udp.getsockname()[1])
                tcp.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    raise OSError("unable to reserve a dual-protocol loopback test port")


def _approval(
    durable: _Durable, port: int, *, host: str = "0.0.0.0",
) -> TrustedIntegerSyslogDesktopApproval:
    config = SyslogListenerConfig(
        address=host,
        port=port,
        tcp_enabled=True,
        udp_enabled=True,
    )
    return TrustedIntegerSyslogDesktopApproval(
        site_id=7,
        run_id=11,
        saved_listener=config,
        saved_revision=syslog_listener_revision(7, config),
        durable=durable,
    )


def _wait_for(predicate) -> None:
    deadline = monotonic() + 3.0
    while not predicate() and monotonic() < deadline:
        sleep(0.01)
    assert predicate()


def test_desktop_adapter_requires_host_approval_and_desktop_mode(monkeypatch):
    durable = _Durable()
    config = SyslogListenerConfig(address="0.0.0.0", port=_free_high_port())
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    with pytest.raises(ValueError, match="RuntimeMode.DESKTOP"):
        IntegerSyslogDesktopApplication(TrustedIntegerSyslogDesktopApproval(
            site_id=7,
            run_id=11,
            saved_listener=config,
            saved_revision=syslog_listener_revision(7, config),
            durable=durable,
        ))

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with pytest.raises(ValueError, match="saved host approval"):
        TrustedIntegerSyslogDesktopApproval(
            site_id=7,
            run_id=11,
            saved_listener=config,
            saved_revision="0" * 64,
            durable=durable,
        )


def test_desktop_adapter_owns_saved_dual_listener_and_restarts_from_raw_facts(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    durable = _Durable()
    application = IntegerSyslogDesktopApplication(_approval(durable, _free_high_port()))
    first_udp = b"<13>desktop UDP raw\x00\xff"
    first_tcp = b"<14>desktop TCP raw\r\n"
    second_udp = b"<15>desktop restart UDP"
    try:
        address = application.start()
        assert address[0] == "0.0.0.0"
        assert application.tcp_address == application.udp_address == address
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(first_udp, ("127.0.0.1", address[1]))
        with socket.create_connection(("127.0.0.1", address[1]), timeout=2) as sender:
            sender.sendall(str(len(first_tcp)).encode() + b" " + first_tcp)
        _wait_for(lambda: len(durable.facts) == 2)
        assert [item["transport"] for item in durable.facts] == ["UDP", "TCP"]
        assert application.stop(timeout=1.5)

        restarted = IntegerSyslogDesktopApplication(_approval(durable, address[1]))
        try:
            restarted.start()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(second_udp, ("127.0.0.1", address[1]))
            _wait_for(lambda: len(durable.facts) == 3)
            assert [item["sequence"] for item in restarted.readback()] == [1, 2, 3]
            assert restarted.stop(timeout=1.5)
        finally:
            restarted.stop()
    finally:
        application.stop()


def test_non_native_desktop_start_failure_reports_unavailable_and_released(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    port = _free_dual_protocol_port()
    application = IntegerSyslogDesktopApplication(_approval(_Durable(), port, host="127.0.0.1"))
    original_start = Thread.start
    started = []

    def fail_tcp_worker(worker):
        if worker.name == "ground-integer-syslog-tcp":
            assert len(started) == 1 and started[0].is_alive()
            raise RuntimeError("can't start new thread")
        original_start(worker)
        started.append(worker)

    with monkeypatch.context() as failure:
        failure.setattr(Thread, "start", fail_tcp_worker)
        with pytest.raises(RuntimeError, match="can't start new thread"):
            application.start()

    assert application.state.value == "UNAVAILABLE"
    assert application.tcp_address is None and application.udp_address is None
    stop_status = application._runtime.desktop_stop_status()
    assert stop_status["resources_released"] is True
    assert stop_status["restart_available"] is False
    assert len(started) == 1 and not started[0].is_alive()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as rebound_tcp:
        rebound_tcp.bind(("127.0.0.1", port))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rebound_udp:
        rebound_udp.bind(("127.0.0.1", port))


@pytest.mark.parametrize("persist_fails", [False, True])
def test_desktop_syslog_retries_stop_after_raw_worker_drains(monkeypatch, persist_fails):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    entered, release = Event(), Event()

    class DelayedStore(_Durable):
        def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
            entered.set()
            assert release.wait(5.0)
            if persist_fails:
                raise OSError("Raw write failed")
            return super().persist(envelope)

    durable = DelayedStore()
    application = IntegerSyslogDesktopApplication(_approval(durable, _free_high_port(), host="127.0.0.1"))
    try:
        address = application.start()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"<13>desktop pending Raw", address)
        assert entered.wait(2.0)
        assert application.stop(timeout=0.0) is False
        assert application.loss_snapshot["failure_code"] == "DRAIN_UNCONFIRMED"

        release.set()
        assert application.stop() is (not persist_fails)
        assert application.stop() is (not persist_fails)
        if persist_fails:
            assert application.loss_snapshot["failure_code"] == "DURABILITY_UNCONFIRMED"
            assert application.readback() == ()
        else:
            assert "failure_code" not in application.loss_snapshot
            assert [fact["sequence"] for fact in application.readback()] == [1]
            assert application.reopen() == address
            assert application.tcp_address == application.udp_address == address
    finally:
        release.set()
        application.stop()
