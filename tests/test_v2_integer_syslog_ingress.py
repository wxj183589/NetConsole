from __future__ import annotations

import hashlib
import socket
from errno import EACCES, EAGAIN, ECONNABORTED
from threading import Event, RLock, Thread
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_integer_syslog_desktop import IntegerSyslogDesktopRuntime
from netconsole.core.v2_integer_identity import encode_id
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
    IntegerSyslogIngressState,
    IntegerSyslogIngressUnavailable,
    IntegerSyslogRawAdmission,
    IntegerSyslogTransport,
)
from netconsole.services.local_network_services import (
    syslog_listener_config as listener_binding,
)

SITE_ID = 17
RUN_ID = 23


def _dynamic_high_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    assert port >= 1024
    return port


class MemoryIntegerRaw:
    def __init__(
        self,
        *,
        admit: bool = True,
        receipt: bool = True,
        matching_receipt: bool = True,
        session_id: int = 101,
        raw_stream_id: int = 202,
    ) -> None:
        self.admit_enabled = admit
        self.receipt_enabled = receipt
        self.matching_receipt = matching_receipt
        self.session_id = session_id
        self.raw_stream_id = raw_stream_id
        self.admissions: list[tuple[int, int]] = []
        self.envelopes: list[IntegerSyslogEnvelope] = []

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission | None:
        self.admissions.append((site_id, run_id))
        if not self.admit_enabled:
            return None
        return IntegerSyslogRawAdmission(site_id, run_id, self.session_id, self.raw_stream_id)

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt | None:
        self.envelopes.append(envelope)
        if not self.receipt_enabled:
            return None
        return IntegerSyslogDurableReceipt(
            envelope.site_id,
            envelope.run_id,
            envelope.session_id,
            envelope.raw_stream_id,
            envelope.sequence,
            hashlib.sha256(envelope.payload).hexdigest() if self.matching_receipt else "0" * 64,
            len(envelope.payload),
        )


class BlockingAdmissionRaw(MemoryIntegerRaw):
    def __init__(self) -> None:
        super().__init__()
        self.admission_entered = Event()
        self.release_admission = Event()

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission:
        self.admission_entered.set()
        if not self.release_admission.wait(2):
            raise RuntimeError("test admission release timed out")
        return super().admit(site_id=site_id, run_id=run_id)  # type: ignore[return-value]


def _wait_for(predicate, timeout: float = 2.0) -> None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.01)
    assert predicate()


def test_loopback_preserves_exact_bytes_and_publishes_after_real_receipt() -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    payload = b"\x00<189>H3C\xff\x01\r\n\x80"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        address = ingress.start()
        assert address[0] == "127.0.0.1" and address[1] > 0
        assert sender.sendto(payload, address) == len(payload)
        _wait_for(lambda: len(published) == 1)

    assert ingress.stop()
    assert ingress.state is IntegerSyslogIngressState.STOPPED
    assert durable.admissions == [(SITE_ID, RUN_ID)]
    assert len(durable.envelopes) == 1
    envelope, receipt = published[0]
    assert envelope.payload == payload
    assert durable.envelopes[0] == envelope
    assert receipt.raw_sha256 == hashlib.sha256(payload).hexdigest()
    assert receipt.raw_byte_length == len(payload)


def test_dual_listener_routes_udp_octet_counted_tcp_and_lf_tcp_through_one_handoff() -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    udp_payload = b"udp\x00\xff"
    octet_payload = b"<13>octet\nembedded\xff"
    line_payload = b"<14>line\x00"

    address = ingress.start(port=_dynamic_high_port())
    try:
        assert ingress.state is IntegerSyslogIngressState.RUNNING
        assert ingress.availability == "ready"
        assert ingress.tcp_address == address == ingress.udp_address
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.bind(("127.0.0.1", 0))
            assert sender.sendto(udp_payload, address) == len(udp_payload)
        _wait_for(lambda: len(published) == 1)

        with socket.create_connection(ingress.tcp_address, timeout=2) as client:
            frame = str(len(octet_payload)).encode() + b" " + octet_payload
            client.sendall(frame)
            _wait_for(lambda: len(published) == 2)
            client.sendall(line_payload + b"\r\n")
            _wait_for(lambda: len(published) == 3)
    finally:
        assert ingress.stop()

    assert [item.payload for item in durable.envelopes] == [
        udp_payload,
        octet_payload,
        line_payload,
    ]
    assert [item.transport for item in durable.envelopes] == [
        IntegerSyslogTransport.UDP,
        IntegerSyslogTransport.TCP,
        IntegerSyslogTransport.TCP,
    ]
    assert all(item.source_ip == "127.0.0.1" for item in durable.envelopes)
    assert all(item.source_port > 0 for item in durable.envelopes)
    assert [item.sequence for item in durable.envelopes] == [1, 2, 3]
    assert ingress.address is None
    assert ingress.tcp_address is None
    assert ingress.udp_address is None


def test_dual_listener_same_port_rebinds_after_repeated_start_stop() -> None:
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=MemoryIntegerRaw(), publish=lambda *_: None,
    )
    for _ in range(32):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_probe, socket.socket(
                socket.AF_INET, socket.SOCK_STREAM,
            ) as tcp_probe:
                udp_probe.bind(("127.0.0.1", 0))
                port = int(udp_probe.getsockname()[1])
                tcp_probe.bind(("127.0.0.1", port))
                break
        except OSError:
            continue
    else:
        raise OSError("unable to reserve a dual-protocol loopback port")

    first = ingress.start(port=port)
    assert ingress.tcp_address == ingress.udp_address == first == ("127.0.0.1", port)
    with pytest.raises(RuntimeError, match="already running"):
        ingress.start(port=port)
    assert ingress.stop()

    # Prove both protocol sockets were actually released before asking the same
    # owner to bind that exact port again. This catches leaked native handles on
    # Windows without relying on process exit or an ephemeral replacement port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, socket.socket(
        socket.AF_INET, socket.SOCK_DGRAM,
    ) as udp:
        tcp.bind(("127.0.0.1", port))
        udp.bind(("127.0.0.1", port))

    second = ingress.start(port=port)
    assert ingress.tcp_address == ingress.udp_address == second == ("127.0.0.1", port)
    assert ingress.stop()
    assert ingress.stop()
    assert ingress.tcp_address is None and ingress.udp_address is None


@pytest.mark.parametrize("partial_at_stop", [b"", b"unfinished line"])
def test_stop_closes_an_owned_tcp_handler_within_the_bound(partial_at_stop) -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    ingress.start(port=_dynamic_high_port())
    client = socket.create_connection(ingress.tcp_address, timeout=2)
    try:
        client.sendall(b"<13>active handler\n")
        _wait_for(lambda: len(published) == 1)
        if partial_at_stop:
            client.sendall(partial_at_stop)
            sleep(.3)
        assert ingress.stop(timeout=1)
        client.settimeout(1)
        assert client.recv(1) == b""
        assert [envelope.payload for envelope, _ in published] == [b"<13>active handler"]
    finally:
        client.close()
        ingress.stop()
    assert ingress.address is None


def test_partial_bind_keeps_udp_running_and_reports_supervisor_error() -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as owner:
        owner.bind(("127.0.0.1", 0))
        owner.listen()
        port = owner.getsockname()[1]
        address = ingress.start(port=port)
        try:
            assert address == ("127.0.0.1", port)
            assert ingress.state is IntegerSyslogIngressState.PARTIAL
            assert ingress.availability == "partial"
            assert set(ingress.bind_errors) == {"TCP"}
            assert "INTEGER_SYSLOG_LISTENER_PARTIAL" in (ingress.last_error or "")
            assert ingress.tcp_address is None
            assert ingress.udp_address == address
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.bind(("127.0.0.1", 0))
                assert sender.sendto(b"partial UDP", address) == len(b"partial UDP")
            _wait_for(lambda: len(published) == 1)
        finally:
            assert ingress.stop()

    assert ingress.address is None
    assert ingress.handoff(b"after stop", ("127.0.0.1", 5514), "UDP") is None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rebound:
        rebound.bind(("127.0.0.1", port))


def test_missing_admitted_session_fails_closed_before_binding_or_publication() -> None:
    durable = MemoryIntegerRaw(admit=False)
    published: list[object] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )

    with pytest.raises(IntegerSyslogIngressUnavailable, match="ADMISSION_UNAVAILABLE"):
        ingress.start()

    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
    assert ingress.address is None
    assert published == []
    assert durable.envelopes == []


def test_missing_or_invalid_receipt_never_publishes_received_bytes() -> None:
    durable = MemoryIntegerRaw(receipt=False)
    published: list[object] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    payload = b"synthetic integer syslog"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        address = ingress.start()
        sender.sendto(payload, address)
        _wait_for(lambda: ingress.state is IntegerSyslogIngressState.UNAVAILABLE)

    assert ingress.stop()
    assert published == []
    assert [item.payload for item in durable.envelopes] == [payload]
    assert "DURABILITY_UNCONFIRMED" in (ingress.last_error or "")
    assert ingress.traffic_snapshot()["UDP"]=={"received_records":1,"received_payload_bytes":len(payload),
        "raw_confirmed_records":0,"raw_confirmed_payload_bytes":0,"rejected_before_admission":0}


def test_worker_start_failure_rolls_back_both_bound_listeners(monkeypatch):
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=MemoryIntegerRaw(), publish=lambda *_: None,
    )
    original_start = Thread.start
    started = []
    bound_port = None

    def start_worker(worker):
        nonlocal bound_port
        if worker.name == "ground-integer-syslog-tcp":
            assert len(started) == 1 and started[0].is_alive()
            assert ingress._listeners is not None
            bound_port = int(ingress._listeners.tcp.server_address[1])
            raise RuntimeError("can't start new thread")
        original_start(worker)
        started.append(worker)

    with monkeypatch.context() as failure:
        failure.setattr(Thread, "start", start_worker)
        with pytest.raises(RuntimeError, match="can't start new thread"):
            ingress.start()

    assert len(started) == 1 and not started[0].is_alive()
    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
    assert ingress.loss_snapshot()["failure_code"] == "INGRESS_UNAVAILABLE"
    assert "INTEGER_SYSLOG_LISTENER_START_FAILED" in (ingress.last_error or "")
    assert ingress.tcp_address is None and ingress.udp_address is None
    assert bound_port is not None
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as rebound_tcp:
        rebound_tcp.bind(("127.0.0.1", bound_port))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rebound_udp:
        rebound_udp.bind(("127.0.0.1", bound_port))
    assert ingress.stop(timeout=1)


def test_transport_independent_handoff_preserves_labeled_bytes_and_scope_sequence() -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )

    assert ingress.handoff(b"before admission", ("127.0.0.1", 5514), "TCP") is None
    first = b"udp application\x00\xff"
    second = b"tcp application\r\n\x80"
    ingress.start()
    assert ingress.handoff(first, ("127.0.0.1", 5514), IntegerSyslogTransport.UDP) is not None
    assert ingress.stop()
    ingress.start()
    assert ingress.handoff(second, ("192.0.2.10", 6514), "TCP") is not None
    assert ingress.stop()

    assert [item.payload for item in durable.envelopes] == [first, second]
    assert [item.transport for item in durable.envelopes] == [
        IntegerSyslogTransport.UDP,
        IntegerSyslogTransport.TCP,
    ]
    assert [item.source for item in durable.envelopes] == [
        ("127.0.0.1", 5514),
        ("192.0.2.10", 6514),
    ]
    assert [item.sequence for item in durable.envelopes] == [1, 2]
    assert [item.payload for item, _receipt in published] == [first, second]


def test_concurrent_start_stop_has_one_admission_lifecycle() -> None:
    durable = BlockingAdmissionRaw()
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda *_: None,
    )
    starts: list[tuple[str, int]] = []
    start_errors: list[Exception] = []
    stopped: list[bool] = []
    stop_started = Event()
    stop_finished = Event()

    def start() -> None:
        try:
            starts.append(ingress.start())
        except Exception as exc:  # noqa: BLE001 - capture the losing race outcome
            start_errors.append(exc)

    def stop() -> None:
        stop_started.set()
        stopped.append(ingress.stop())
        stop_finished.set()

    first_start = Thread(target=start)
    second_start = Thread(target=start)
    stop_thread = Thread(target=stop)
    first_start.start()
    assert durable.admission_entered.wait(1)
    second_start.start()
    stop_thread.start()
    assert stop_started.wait(1)
    assert not stop_finished.wait(0.05)

    durable.release_admission.set()
    first_start.join(2)
    second_start.join(2)
    stop_thread.join(2)

    assert len(starts) == 1
    assert len(durable.admissions) == 1
    assert len(start_errors) == 1
    assert isinstance(start_errors[0], RuntimeError)
    assert stopped == [True]


def test_full_sqlite_integer_scope_stays_exact_and_wire_encoding_is_safe() -> None:
    large_id = (1 << 53) + 1
    durable = MemoryIntegerRaw(session_id=large_id, raw_stream_id=large_id + 1)
    ingress = IntegerSyslogIngress(
        site_id=large_id,
        run_id=large_id + 2,
        durable=durable,
        publish=lambda *_: None,
    )

    ingress.start()
    receipt = ingress.handoff(b"exact integer scope", ("127.0.0.1", 5514), "UDP")
    assert ingress.stop()

    assert receipt is not None
    envelope = durable.envelopes[0]
    assert (envelope.site_id, envelope.run_id) == (large_id, large_id + 2)
    assert (envelope.session_id, envelope.raw_stream_id) == (large_id, large_id + 1)
    assert encode_id(large_id) == str(large_id)
    with pytest.raises(ValueError):
        IntegerSyslogRawAdmission(SITE_ID, RUN_ID, 1 << 63, 1)


def test_mismatched_receipt_never_publishes_exact_payload() -> None:
    durable = MemoryIntegerRaw(matching_receipt=False)
    published: list[object] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )

    ingress.start()
    assert ingress.handoff(b"must not publish", ("127.0.0.1", 5514), "TCP") is None
    assert ingress.stop()

    assert published == []
    assert "DURABILITY_UNCONFIRMED" in (ingress.last_error or "")


def test_uuid_only_or_invalid_integer_scope_is_not_accepted() -> None:
    with pytest.raises(ValueError):
        IntegerSyslogIngress(site_id=0, run_id=RUN_ID, durable=None, publish=lambda *_: None)
    with pytest.raises(ValueError):
        IntegerSyslogRawAdmission(site_id=SITE_ID, run_id=True, session_id=1, raw_stream_id=1)

    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=None, publish=lambda *_: None
    )
    with pytest.raises(IntegerSyslogIngressUnavailable, match="UUID-only Raw primitive"):
        ingress.start()
    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE

    with pytest.raises(ValueError, match="127.0.0.1"):
        ingress.start(host="0.0.0.0", port=514)

@pytest.mark.parametrize("exhaust", (False, True))
def test_managed_ephemeral_pair_retries_actual_collision_and_closes_rejected_tcp(monkeypatch, exhaust):
    from contextlib import ExitStack

    tcp_open = listener_binding.open_integer_syslog_tcp
    seen = []
    with ExitStack() as holders:
        def contend(address, **callbacks):
            assert address == ("127.0.0.1", 0)
            server = tcp_open(address, **callbacks)
            seen.append(server)
            if exhaust or len(seen) == 1:
                occupied = holders.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                try:
                    occupied.bind(server.server_address)
                except BaseException:
                    server.server_close()
                    raise
            return server

        monkeypatch.setattr(listener_binding, "open_integer_syslog_tcp", contend)
        durable = MemoryIntegerRaw()
        accepted = []
        ingress = IntegerSyslogIngress(
            site_id=SITE_ID, run_id=RUN_ID, durable=durable,
            publish=lambda envelope, receipt: accepted.append((envelope, receipt)),
        )
        if exhaust:
            with pytest.raises(IntegerSyslogIngressUnavailable, match=r"UDP bind errno=.*after 5 attempt"):
                ingress.start()
            assert len(seen) == 5
            assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
            assert ingress.address is None
            assert not accepted and not durable.admissions
        else:
            address = ingress.start()
            try:
                assert ingress.state is IntegerSyslogIngressState.RUNNING
                assert ingress.availability == "ready"
                assert ingress.tcp_address == ingress.udp_address == address
                assert seen[-1].socket.fileno() >= 0 and seen[-1].server_address == address
                assert len(seen) == 2 and seen[0].socket.fileno() == -1
                assert durable.admissions == [(SITE_ID, RUN_ID)]
                with socket.create_connection(address, timeout=2) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    tcp.sendall(b"<13>D14 tcp\n")
                    udp.sendto(b"D14 udp", address)
                    _wait_for(lambda: len(accepted) == 2)
                assert {item[0].transport for item in accepted} == {"TCP", "UDP"}
            finally:
                assert ingress.stop()
        assert all(server.socket.fileno() == -1 for server in seen)


def test_ephemeral_pair_does_not_retry_non_conflict_and_closes_tcp(monkeypatch):
    original = listener_binding.open_integer_syslog_tcp
    seen = []

    def record(*args, **kwargs):
        owner = original(*args, **kwargs)
        seen.append(owner)
        return owner

    def denied(_address):
        raise OSError(EACCES, "synthetic permission failure; must not retry")

    monkeypatch.setattr(listener_binding, "open_integer_syslog_tcp", record)
    monkeypatch.setattr(listener_binding, "_open_udp", denied)
    with pytest.raises(listener_binding.IntegerTestSyslogBindError, match="after 1 attempt"):
        listener_binding.bind_integer_test_ephemeral_syslog_listeners(
            stop_requested=Event(), submit=lambda *_: True, report_rejection=lambda *_: None,
        )
    assert len(seen) == 1 and seen[0].socket.fileno() == -1


def test_native_group_stop_waits_for_admitted_pending_group_and_validates_receipts(monkeypatch):
    from netconsole.services.ground_unattended import integer_syslog_ingress as module
    monkeypatch.setattr(module, "_GROUP_WAIT_SECONDS", 0.03)

    class NativeBatch(MemoryIntegerRaw):
        def __init__(self):
            super().__init__()
            self.entered = Event()
            self.release = Event()
            self.groups = []

        def persist_batch(self, envelopes):
            self.groups.append(envelopes)
            if len(self.groups) == 1:
                self.entered.set()
                assert self.release.wait(2)
            return tuple(self.persist(item) for item in envelopes)

    durable = NativeBatch()
    published = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    address = ingress.start()
    stopped = []
    control = None
    try:
        with socket.create_connection(address, timeout=2) as first, socket.create_connection(address, timeout=2) as second:
            first.sendall(b"3 one")
            assert durable.entered.wait(2)
            second.sendall(b"3 two")
            # Verify admission to pending group (not merely an OS socket read).
            _wait_for(lambda: ingress._sequence == 2)
            control = Thread(target=lambda: stopped.append(ingress.stop(timeout=2)))
            control.start()
            _wait_for(ingress._stop.is_set)
            assert not published and not stopped
            durable.release.set()
            control.join(3)
        assert stopped == [True]
        assert not ingress.loss_snapshot().get("failure_code")
        assert [(env.sequence, env.payload, receipt.sequence) for env,receipt in published] == [
            (1,b"one",1),(2,b"two",2)
        ]
        assert not ingress._batch_pending and not ingress._batch_active
    finally:
        durable.release.set()
        if control is not None:
            control.join(3)
        ingress.stop()


def test_native_udp_already_received_datagram_survives_listener_close_during_burst(monkeypatch):
    from netconsole.services.ground_unattended import integer_syslog_ingress as module

    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self, envelopes):
            return tuple(self.persist(item) for item in envelopes)

    durable = NativeBatch()
    published = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    address = ingress.start()
    def close_after_receive(*_args):
        ingress.request_shutdown()
        raise ValueError("file descriptor cannot be a negative integer")
    monkeypatch.setattr(module, "select", close_after_receive)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"already received\xff", address)
        _wait_for(lambda: len(published) == 1)
        assert ingress.stop() and not ingress.loss_snapshot().get("failure_code")
        assert published[0][0].payload == b"already received\xff"
        assert ingress.handoff(b"not admitted after stop", ("127.0.0.1",5514),"UDP") is None
        assert ingress.loss_snapshot()["rejected_before_admission"] == 1
    finally:
        ingress.stop()


def test_native_tcp_single_connection_only_complete_frames_coalesce_and_reconnect():
    class NativeBatch(MemoryIntegerRaw):
        def __init__(self):
            super().__init__()
            self.groups = []
        def persist_batch(self, envelopes):
            self.groups.append(tuple(item.payload for item in envelopes))
            return tuple(self.persist(item) for item in envelopes)

    durable = NativeBatch()
    published = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    address = ingress.start()
    try:
        with socket.create_connection(address, timeout=2) as tcp:
            # Two complete frames in one write, followed by an empty LF and
            # incomplete octet-counted frame. Prefix must publish before tail.
            tcp.sendall(b"3 a\x00bline\xff\r\n\n4 x")
            _wait_for(lambda: len(published) == 2)
            assert durable.groups == [(b"a\x00b", b"line\xff")]
            tcp.sendall(b"y\x00z")
            _wait_for(lambda: len(published) == 3)
            assert published[-1][0].payload == b"xy\x00z"
            # Preserve preceding complete record even when following framing
            # is malformed/oversized and closes the connection.
            tcp.sendall(b"5 first99999999999 ")
            _wait_for(lambda: len(published) == 4)
            assert published[-1][0].payload == b"first"
        with socket.create_connection(address, timeout=2) as reconnect:
            reconnect.sendall(b"reconnected\n")
            _wait_for(lambda: len(published) == 5)
        assert ingress.stop()
        assert [item[0].sequence for item in published] == list(range(1,6))
        assert [item[0].transport.value for item in published] == ["TCP"] * 5
        assert all(receipt.raw_byte_length == len(env.payload) and receipt.raw_sha256 == hashlib.sha256(env.payload).hexdigest()
                   for env,receipt in published)
    finally:
        ingress.stop()


def test_real_socket_pressure_limits_pending_native_group_and_drains_received_workers(monkeypatch):
    from contextlib import ExitStack
    from threading import Lock
    from netconsole.services.ground_unattended import integer_syslog_ingress as module

    class SlowBatch(MemoryIntegerRaw):
        def __init__(self):
            super().__init__()
            self.entered=Event();self.release=Event();self.groups=[]
        def persist_batch(self,envelopes):
            self.groups.append(envelopes)
            if len(self.groups)==1:
                self.entered.set()
                assert self.release.wait(5)
            return tuple(self.persist(item) for item in envelopes)

    durable=SlowBatch();published=[]
    ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=durable,
        publish=lambda env,receipt:published.append((env,receipt)))
    seen=[];seen_lock=Lock()
    observed_submit=ingress._submit_tcp_batch
    def observe(frames,source):
        with seen_lock:seen.extend(payload for payload,_ in frames)
        return observed_submit(frames,source)
    monkeypatch.setattr(ingress,"_submit_tcp_batch",observe)
    address=ingress.start()
    amount=25
    payloads=[f"native-{i:02d}".encode() for i in range(amount)]
    try:
        with ExitStack() as sockets:
            tcp=sockets.enter_context(socket.create_connection(address,timeout=2))
            first=payloads[0];tcp.sendall(str(len(first)).encode()+b" "+first)
            assert durable.entered.wait(2)
            for payload in payloads[1:]:
                peer=sockets.enter_context(socket.create_connection(address,timeout=2))
                peer.sendall(str(len(payload)).encode()+b" "+payload)
            _wait_for(lambda:len(seen)==amount,timeout=4)
            _wait_for(lambda:len(ingress._batch_pending)==module._GROUP_RECORDS,timeout=4)
            with ingress._batch_condition:
                assert ingress._batch_active
                assert len(ingress._batch_pending)==12
            assert len(durable.groups)==1 and not published
            assert not ingress.stop(timeout=.02)
            assert ingress.loss_snapshot()["failure_code"]=="DRAIN_UNCONFIRMED"
            durable.release.set()
            assert ingress.stop(timeout=5)
        assert ingress.state is IntegerSyslogIngressState.STOPPED
        assert "failure_code" not in ingress.loss_snapshot()
        assert ingress.loss_snapshot()["drain_timeout_count"]==1
        assert not ingress._batch_pending and not ingress._batch_active
        assert sum(map(len,durable.groups))==amount and max(map(len,durable.groups))<=12
        assert {env.payload for env,_ in published}==set(payloads)
        assert [receipt.sequence for _,receipt in published]==list(range(1,amount+1))
    finally:
        durable.release.set()
        ingress.stop(timeout=5)


@pytest.mark.parametrize("partial_at_stop", [b"", b"12 incom", b"12", b"unfinished line"])
def test_native_tcp_keeps_idle_connection_and_delayed_frame_until_explicit_stop(partial_at_stop):
    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self, envelopes):
            return tuple(self.persist(item) for item in envelopes)

    durable = NativeBatch()
    published = []
    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=durable,
                                   publish=lambda env, receipt: published.append((env, receipt)))
    address = ingress.start()
    try:
        with socket.create_connection(address, timeout=2) as tcp:
            tcp.sendall(b"5 first")
            _wait_for(lambda: len(published) == 1)
            sleep(.3)  # beyond the receive/listener polling interval, not the TCP idle timeout
            tcp.sendall(b"6 sec")
            sleep(.3)  # incomplete octet frame is not an admitted payload
            assert len(published) == 1
            tcp.sendall(b"ond")
            _wait_for(lambda: len(published) == 2)
            assert [env.payload for env, _ in published] == [b"first", b"second"]
            assert [receipt.sequence for _, receipt in published] == [1, 2]
            if partial_at_stop:
                tcp.sendall(partial_at_stop)
            sleep(.3)  # Leave the real handler blocked on idle/partial input, with the peer still open.
            # A long-idle socket or incomplete frame must not delay explicit shutdown.
            assert ingress.stop(timeout=1)
            assert tcp.recv(1) == b""
            assert [env.payload for env, _ in published] == [b"first", b"second"]
            assert ingress.traffic_snapshot()["TCP"]["active_connections"] == 0
            assert ingress.traffic_snapshot()["TCP"]["rejected_before_admission"] == 0
    finally:
        ingress.stop()


def test_native_tcp_connection_capacity_is_reported_without_claiming_record_loss():
    from contextlib import ExitStack

    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self, envelopes):
            return tuple(self.persist(item) for item in envelopes)

    durable = NativeBatch()
    published = []
    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=durable,
                                   publish=lambda env, receipt: published.append((env, receipt)))
    address = ingress.start()
    try:
        with ExitStack() as sockets:
            clients = []
            for count in range(1, 33):
                clients.append(sockets.enter_context(socket.create_connection(address, timeout=2)))
                _wait_for(lambda: len(ingress._listeners.tcp._clients) == count)
            excess = sockets.enter_context(socket.create_connection(address, timeout=2))
            assert excess.recv(1) == b""
            _wait_for(lambda: ingress.loss_snapshot().get("tcp_connections_rejected_at_capacity") == 1)
            assert len(ingress._listeners.tcp._clients) == 32
            # Connection rejection does not establish how many frames sender lost.
            assert ingress.loss_snapshot()["capacity_rejections"] == 0
            assert ingress.loss_snapshot()["rejected_before_admission"] == 0
            _wait_for(lambda: ingress.traffic_snapshot()["TCP"]["active_connections"]==32)
            assert ingress.traffic_snapshot()["TCP"]["accepted_connections"]==32
            clients[0].sendall(b"3 TCP")
            udp = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            udp.sendto(b"UDP", address)
            _wait_for(lambda: len(published) == 2)
            assert {env.payload for env, _ in published} == {b"TCP", b"UDP"}
            assert ingress.stop(timeout=2)
            assert ingress.loss_snapshot().get("tcp_connections_rejected_at_capacity") == 1
            assert not ingress.loss_snapshot().get("failure_code")
            assert ingress.traffic_snapshot()["TCP"]=={"received_records":1,"received_payload_bytes":3,
                "raw_confirmed_records":1,"raw_confirmed_payload_bytes":3,"rejected_before_admission":0,
                "active_connections":0,"accepted_connections":32}
            assert ingress.traffic_snapshot()["UDP"]["raw_confirmed_records"]==1
    finally:
        ingress.stop()


def test_retry_missing_listener_interrupted_by_shutdown_does_not_attach_new_socket(monkeypatch):
    from netconsole.services.ground_unattended import integer_syslog_ingress as module

    durable=MemoryIntegerRaw()
    ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=durable,publish=lambda *_:None)
    blocker=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1",0)); blocker.listen()
    port=blocker.getsockname()[1]
    config=listener_binding.SyslogListenerConfig("127.0.0.1",port,True,True)
    entered,release=Event(),Event()
    errors=[]
    try:
        assert ingress.start(port=port)==("127.0.0.1",port)
        blocker.close()
        original=module.bind_syslog_listeners
        def delayed_bind(*a,**kw):
            result=original(*a,**kw)
            entered.set()
            assert release.wait(2)
            return result
        monkeypatch.setattr(module,"bind_syslog_listeners",delayed_bind)
        def retry():
            try:
                ingress.retry_missing_listener(config)
            except RuntimeError as exc:
                errors.append(str(exc))
        worker=Thread(target=retry)
        worker.start()
        assert entered.wait(2)
        ingress.request_shutdown()
        release.set()
        worker.join(timeout=2)
        assert not worker.is_alive() and errors==["Syslog retry interrupted"]
        assert ingress.tcp_address is None
        assert ingress.stop(timeout=2)
        with socket.socket() as replacement:
            replacement.bind(("127.0.0.1",port))
    finally:
        release.set()
        blocker.close()
        ingress.stop()


def test_native_tcp_boundary_and_rejected_framing_are_observed_not_inferred_loss():
    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self,envelopes):
            return tuple(self.persist(item) for item in envelopes)

    durable=NativeBatch()
    published=[]
    ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=durable,
                                 publish=lambda env,receipt:published.append((env,receipt)))
    address=ingress.start()
    try:
        maximum=65535
        binary=b"X"*(maximum-3)+b"\x00\r\xff"
        line=b"Y"*(maximum-1)+b"\r"
        with socket.create_connection(address,timeout=2) as tcp:
            tcp.sendall(str(maximum).encode()+b" "+binary+line+b"\r\n")
            _wait_for(lambda:len(published)==2)
            assert [env.payload for env,_ in published]==[binary,line]
        for expected, broken in enumerate((b"65536 ",b"10 abc",b"Q"*(maximum+1)+b"\n"),1):
            with socket.create_connection(address,timeout=2) as tcp:
                tcp.sendall(broken)
                tcp.shutdown(socket.SHUT_WR)
                _wait_for(lambda:ingress.loss_snapshot().get("tcp_framing_rejections")==expected)
            assert len(published)==2
        # A clean idle connection closing is not a malformed message.
        with socket.create_connection(address,timeout=2):
            pass
        with socket.create_connection(address,timeout=2) as tcp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            tcp.sendall(b"5 valid")
            udp.sendto(b"other protocol",address)
            _wait_for(lambda:len(published)==4)
            tcp.sendall(b"7 xy")
            sleep(.15)  # intentional shutdown while a final frame is incomplete
            assert ingress.stop(timeout=2)
        assert [env.sequence for env,_ in published]==[1,2,3,4]
        assert {env.payload for env,_ in published[2:]}=={b"valid",b"other protocol"}
        assert all(receipt.raw_sha256==hashlib.sha256(env.payload).hexdigest() for env,receipt in published)
        loss=ingress.loss_snapshot()
        assert loss["tcp_framing_rejections"]==3
        assert loss["tcp_truncated_octet_frames"]==1
        assert loss["tcp_receive_errors"]==0
        assert loss["capacity_rejections"]==loss["rejected_before_admission"]==0
        assert "failure_code" not in loss and "unconfirmed_records" not in loss
    finally:
        ingress.stop()


def test_accept_stop_race_never_starts_untracked_handler(monkeypatch):
    import threading
    import sys
    from netconsole.services.local_network_services.syslog_tcp_transport import _IntegerSyslogTcpServer

    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self,envelopes):
            return tuple(self.persist(item) for item in envelopes)
    ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=NativeBatch(),publish=lambda *_:None)
    entered,release=Event(),Event()
    errors=[]
    original=_IntegerSyslogTcpServer.process_request
    def delayed_dispatch(server,request,client_address):
        entered.set()
        assert release.wait(2)
        original(server,request,client_address)
    monkeypatch.setattr(_IntegerSyslogTcpServer,"process_request",delayed_dispatch)
    monkeypatch.setattr(threading,"excepthook",lambda args:errors.append(args.exc_value))
    monkeypatch.setattr(_IntegerSyslogTcpServer,"handle_error",lambda *_:errors.append(sys.exc_info()[1]))
    address=ingress.start()
    try:
        with socket.create_connection(address,timeout=2) as tcp:
            assert entered.wait(2)
            assert not ingress.stop(timeout=.02)
            release.set()
            assert ingress.stop(timeout=2)
            assert tcp.recv(1)==b""
        assert not errors
        assert ingress.state is IntegerSyslogIngressState.STOPPED
        assert not ingress.loss_snapshot().get("failure_code")
    finally:
        release.set()
        ingress.stop()


def test_stop_retains_tcp_handlers_when_udp_close_interrupts_drain():
    """No real sockets: exercise the exact close/retry ownership window."""
    entered, release = Event(), Event()

    def pending_persist():
        entered.set()
        release.wait(5)

    handler = Thread(target=pending_persist, name="synthetic-syslog-persist", daemon=True)

    class Tcp:
        def close_for_ingress(self):
            return (handler,)

    class Udp:
        attempts = 0

        def close(self):
            self.attempts += 1
            if self.attempts == 1:
                raise OSError("synthetic UDP close failure")

    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=None, publish=lambda *_: None)
    ingress._listeners = listener_binding.BoundSyslogListeners(tcp=Tcp(), udp=Udp())
    handler.start()
    assert entered.wait(1)
    try:
        with pytest.raises(OSError, match="UDP close"):
            ingress.stop(timeout=0)
        assert handler.is_alive()
        assert ingress._listeners.tcp is None
        assert not ingress.stop(timeout=0)
        assert ingress.loss_snapshot()["failure_code"] == "DRAIN_UNCONFIRMED"
        release.set()
        handler.join(2)
        assert not handler.is_alive()
        assert ingress.stop(timeout=1)
        assert ingress._workers == []
        assert ingress.loss_snapshot().get("failure_code") is None
        assert ingress.stop(timeout=0)
    finally:
        release.set()
        handler.join(2)
        ingress.stop(timeout=1)


@pytest.mark.parametrize("close_error", [OSError, RuntimeError])
def test_native_start_rollback_retains_listener_until_close_really_succeeds(monkeypatch, close_error):
    """Use production start/stop methods with fake sockets and Raw only."""
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module

    raw_failure = ValueError("original Raw admission failed")
    close_calls = []
    finished = []
    bindings = []

    class Udp:
        def close(self):
            close_calls.append(self)
            if len(close_calls) <= 2:
                raise close_error("fixture UDP release unconfirmed")

    class NativeRaw:
        stop_failed = False
        used = True
        writer = None
        release_uncertain = False

        def begin(self):
            self.writer = object()

        def admit(self, **_):
            raise raw_failure

        def persist(self, _):
            pytest.fail("failed startup must not persist input")

        def finish(self, *, clean):
            finished.append((clean, len(close_calls)))
            self.writer = None

    udp = Udp()
    listeners = listener_binding.BoundSyslogListeners(udp=udp)

    def bind(*_, **__):
        bindings.append(listeners)
        return listeners

    monkeypatch.setattr(ingress_module, "bind_syslog_listeners", bind)
    native = NativeRaw()
    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=native, publish=lambda *_: None)
    owner = IntegerSyslogDesktopRuntime.__new__(IntegerSyslogDesktopRuntime)
    owner._native = native
    owner._ingress = ingress
    owner._lock = RLock()
    owner._approval = SimpleNamespace(saved_listener=listener_binding.SyslogListenerConfig("127.0.0.1", 5514, False, True))

    with pytest.raises(IntegerSyslogIngressUnavailable, match="original Raw admission failed") as failure:
        owner.start()
    assert failure.value.__cause__ is raw_failure
    expected_cleanup = f"{close_error.__name__}: fixture UDP release unconfirmed"
    assert any(expected_cleanup in note for note in failure.value.__notes__)
    assert expected_cleanup in ingress.last_error
    assert close_calls == [udp, udp]
    assert native.writer is not None and not finished
    assert not owner.shutdown_resources_released
    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
    assert ingress.address is None
    assert not ingress._workers
    with pytest.raises(IntegerSyslogIngressUnavailable, match="listener drain is unconfirmed"):
        ingress._start_listeners(owner._approval.saved_listener)
    assert bindings == [listeners]

    # The third attempt releases that exact listener, not a clean Raw close.
    assert owner.stop(timeout=0) is False
    assert close_calls == [udp, udp, udp]
    assert finished == [(False, 3)]
    assert owner.shutdown_resources_released


@pytest.mark.parametrize("phase,index", [("factory", 1), ("factory", 2), ("start", 1), ("start", 2)])
def test_native_worker_start_failure_fences_reads_and_retains_listener(monkeypatch, phase, index):
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module

    message = "can't start new thread" if phase == "start" else f"original {phase} {index}"
    failure = RuntimeError(message)
    workers = []
    closed = []
    finished = []
    reads = []
    attempts = 0

    class Udp:
        def close(self):
            closed.append(self)
            if len(closed) <= 2:
                raise OSError("fixture close still pending")

    class Tcp:
        def close_for_ingress(self):
            return ()

    class Worker:
        ident = None
        active = False

        def __init__(self, number, target, args):
            self.number, self.target, self.args = number, target, args

        def start(self):
            if phase == "start" and self.number == index:
                raise failure
            self.ident = self.number
            self.active = True

        def join(self, **_):
            assert self.ident is not None, "unstarted worker joined"

        def is_alive(self):
            return self.active

        def resume(self):
            self.target(*self.args)
            self.active = False

    def thread_factory(*, target, args, **_):
        nonlocal attempts
        attempts += 1
        if phase == "factory" and attempts == index:
            raise failure
        worker = Worker(attempts, target, args)
        workers.append(worker)
        return worker

    class Raw(MemoryIntegerRaw):
        used = True
        stop_failed = False
        release_uncertain = False

        def begin(self):
            self.writer = object()

        def finish(self, *, clean):
            finished.append(clean)
            self.writer = None

    udp = Udp()
    listeners = listener_binding.BoundSyslogListeners(tcp=Tcp(), udp=udp)
    monkeypatch.setattr(ingress_module, "bind_syslog_listeners", lambda *_, **__: listeners)
    monkeypatch.setattr(ingress_module, "Thread", thread_factory)
    native = Raw()
    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=native, publish=lambda *_: None)
    monkeypatch.setattr(ingress, "_receive", lambda *_: reads.append("UDP"))
    monkeypatch.setattr(ingress, "_serve_tcp", lambda *_: reads.append("TCP"))
    owner = IntegerSyslogDesktopRuntime.__new__(IntegerSyslogDesktopRuntime)
    owner._native = native
    owner._ingress = ingress
    owner._lock = RLock()
    owner._approval = SimpleNamespace(saved_listener=listener_binding.SyslogListenerConfig("127.0.0.1", 5514, True, True))

    with pytest.raises(RuntimeError, match=message) as raised:
        owner.start()
    assert raised.value is failure
    assert any("fixture close still pending" in note for note in failure.__notes__)
    assert closed == [udp, udp]
    assert ingress._rollback_listeners is listeners
    assert ingress._admission is None
    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
    assert not owner.shutdown_resources_released and not finished
    assert not reads
    assert owner.stop(timeout=0) is False
    assert closed == [udp, udp, udp]
    active = [worker for worker in workers if worker.is_alive()]
    if phase == "start":
        pending = workers[index - 1]
        assert ingress._workers == active + [pending]
        assert not owner.shutdown_resources_released and not finished
        assert "operator-controlled restart" in (ingress.last_error or "")
        for worker in active:
            worker.resume()
            assert not reads, "a worker released after failed startup must not read"
        assert owner.stop(timeout=0) is False
        assert ingress._workers == [pending]
        assert not owner.shutdown_resources_released and not finished
        pending.ident = pending.number  # original bootstrap finally became visible
        pending.resume()
        assert not reads
        assert owner.stop(timeout=0) is False
    assert owner.shutdown_resources_released and finished == [False]


@pytest.mark.parametrize("error_type, text", [(KeyboardInterrupt, "native bootstrap interrupted"),
                                              (RuntimeError, "can't start new thread")])
def test_interrupted_worker_bootstrap_has_a_per_generation_io_fence_and_pending_exit(monkeypatch, error_type, text):
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module

    failure = error_type(text)
    workers = []
    reads = []
    sockets = []

    class Udp:
        closed = False

        def close(self):
            self.closed = True

        def getsockname(self):
            return "127.0.0.1", 5514

    def bind(*_, **__):
        udp = Udp()
        sockets.append(udp)
        return listener_binding.BoundSyslogListeners(udp=udp)

    class Worker:
        ident = None
        active = False
        bootstrapped = False

        def __init__(self, *, target, args, **_):
            self.target, self.args = target, args
            workers.append(self)

        def start(self):
            if self is workers[0]:
                raise failure  # synthetic kernel start happened; ident is not visible yet
            self.ident = 2
            self.bootstrapped = True
            self.active = True

        def join(self, **_):
            assert self.ident is not None, "joined before ident became visible"
            if not self.bootstrapped:
                raise RuntimeError("cannot join before bootstrap is ready")

        def is_alive(self):
            return self.active

        def dispatch_target(self):
            self.target(*self.args)
            self.active = False

    monkeypatch.setattr(ingress_module, "bind_syslog_listeners", bind)
    monkeypatch.setattr(ingress_module, "Thread", Worker)
    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=MemoryIntegerRaw(), publish=lambda *_: None)
    monkeypatch.setattr(ingress, "_receive", reads.append)
    config = listener_binding.SyslogListenerConfig("127.0.0.1", 5514, False, True)
    with pytest.raises(error_type) as raised:
        ingress._start_listeners(config)
    assert raised.value is failure
    old, = workers
    assert sockets[0].closed
    assert ingress.stop(timeout=0) is False, "aborting I/O does not prove that the thread exited"
    with pytest.raises(IntegerSyslogIngressUnavailable, match="drain is unconfirmed"):
        ingress._start_listeners(config)
    assert len(sockets) == 1
    old.ident = 1
    assert ingress.stop(timeout=0) is False  # ident visible, join readiness still unknown
    old.bootstrapped = old.active = True
    old.dispatch_target()
    assert not reads
    assert ingress.stop(timeout=0) is True
    assert ingress._start_listeners(config) == ("127.0.0.1", 5514)
    # Model delayed delivery of the old callback after the new owner has
    # cleared the shared stop flag; the old commit decision stays aborted.
    old.target(*old.args)
    workers[1].dispatch_target()
    assert reads == [sockets[1]]
    assert ingress.stop(timeout=0) is True


def test_normal_stop_does_not_convert_runtime_error_to_startup_rollback():
    failure = RuntimeError("fixture steady-state close error")

    class Udp:
        def close(self):
            raise failure

    ingress = IntegerSyslogIngress(site_id=SITE_ID, run_id=RUN_ID, durable=None, publish=lambda *_: None)
    listeners = listener_binding.BoundSyslogListeners(udp=Udp())
    ingress._listeners = listeners
    with pytest.raises(RuntimeError) as raised:
        ingress.stop(timeout=0)
    assert raised.value is failure
    assert ingress._listeners is listeners


def test_native_udp_truncation_never_publishes_prefix_or_stops_tcp(monkeypatch):
    from netconsole.services.ground_unattended import integer_syslog_ingress as module
    # Real IPv4 max payload remains 65535 in production. Force a small receive
    # buffer only here so the OS produces a real truncation event on loopback.
    monkeypatch.setattr(module,"UDP_MAX_PAYLOAD",32)
    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self,envelopes):
            return tuple(self.persist(item) for item in envelopes)
    durable=NativeBatch(); published=[]
    ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=durable,
        publish=lambda envelope,receipt:published.append((envelope,receipt)))
    address=ingress.start()
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp,socket.create_connection(address,timeout=2) as tcp:
            udp.sendto(b"x"*64,address)
            udp.sendto(b"intact-udp",address)
            tcp.sendall(b"10 intact-tcp")
            _wait_for(lambda:any(env.payload==b"intact-udp" for env,_ in published)
                and any(env.payload==b"intact-tcp" for env,_ in published))
            assert {env.payload for env,_ in published}=={b"intact-udp",b"intact-tcp"}
            assert ingress.loss_snapshot()["udp_truncated_datagrams"]==1
            assert ingress.state is IntegerSyslogIngressState.RUNNING
            assert ingress.stop(timeout=2)
            assert ingress.traffic_snapshot()["UDP"]["raw_confirmed_records"]==1
            assert ingress.traffic_snapshot()["TCP"]["raw_confirmed_records"]==1
    finally:
        ingress.stop()


def test_native_udp_preserves_full_ipv4_max_payload_and_empty_datagram():
    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self,envelopes):
            return tuple(self.persist(item) for item in envelopes)
    records=[];ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=NativeBatch(),
        publish=lambda env,receipt:records.append((env,receipt)))
    address=ingress.start()
    payload=b"\x00\xff\r\n"+b"x"*(65507-4)
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            udp.sendto(payload,address)
            udp.sendto(b"",address)
            _wait_for(lambda:len(records)==2)
        assert ingress.stop(timeout=2)
        assert [env.payload for env,_ in records]==[payload,b""]
        assert all(receipt.raw_sha256==hashlib.sha256(env.payload).hexdigest() for env,receipt in records)
        assert ingress.loss_snapshot()["udp_truncated_datagrams"]==0
        assert ingress.traffic_snapshot()["UDP"]["raw_confirmed_payload_bytes"]==len(payload)
    finally:
        ingress.stop()


@pytest.mark.parametrize("error_code",[EAGAIN,ECONNABORTED,10035,10053])
def test_native_tcp_transient_accept_error_does_not_fault_listener(monkeypatch,error_code):
    """An actual pending connection survives one retryable accept error."""
    from threading import Event
    class NativeBatch(MemoryIntegerRaw):
        def persist_batch(self,envelopes):
            return tuple(self.persist(item) for item in envelopes)
    records=[];ingress=IntegerSyslogIngress(site_id=SITE_ID,run_id=RUN_ID,durable=NativeBatch(),
        publish=lambda env,receipt:records.append((env,receipt)))
    original=socket.socket.accept
    target=None;failed=Event()
    def transient(sock):
        if target is not None and sock.getsockname()==target and not failed.is_set():
            failed.set()
            raise OSError(error_code,"fixture retryable accept")
        return original(sock)
    monkeypatch.setattr(socket.socket,"accept",transient)
    target=ingress.start()
    try:
        with socket.create_connection(target,timeout=2) as client,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            client.sendall(b"3 TCP")
            udp.sendto(b"UDP",target)
            assert failed.wait(2)
            _wait_for(lambda:len(records)==2)
            assert ingress.state is IntegerSyslogIngressState.RUNNING
            assert ingress.receive_errors=={}
            assert ingress.loss_snapshot()["tcp_listener_errors"]==0
            assert {env.payload for env,_ in records}=={b"TCP",b"UDP"}
            assert ingress.traffic_snapshot()["TCP"]["accepted_connections"]==1
            assert ingress.stop(timeout=2)
    finally:
        ingress.stop()
