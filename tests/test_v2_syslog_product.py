"""Actual Syslog receiver and TCP framer, fake sockets and no field traffic."""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import time
from types import SimpleNamespace
from uuid import UUID

import pytest

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import CollectionMode, DurableReceipt
from netconsole.core.v2_identity_contract import CaptureFormat, RawObject, TargetRole
import netconsole.services.ground_unattended.syslog_runtime as runtime
from netconsole.services.ground_unattended.syslog_v2 import SYSLOG_V2_MAX_PAYLOAD, SyslogV2Capture
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

SITE = str(UUID(int=61))
PEER = ("192.0.2.25", 5514)
RUN = "ground_fixture_01"


@pytest.fixture
def isolated(monkeypatch):
    if os.name != "posix":
        pytest.skip("isolated POSIX TEST capability")
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c06-syslog"
    task.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    with tempfile.TemporaryDirectory(dir="/tmp") as work, tempfile.TemporaryDirectory(dir=task) as fixture:
        root = Path(fixture)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        yield Path(work), root / "v2-capture"


def wait_for(predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail("fake receiver did not reach expected state")


def install_fake_transports(monkeypatch, udp_frames):
    frames = deque(udp_frames)

    class FakeUdpSocket:
        def setsockopt(self, *_):
            pass

        def settimeout(self, *_):
            pass

        def bind(self, address):
            assert address[0] == "127.0.0.1"  # inert fixture: no socket operation

        def getsockname(self):
            return "127.0.0.1", 55140

        def close(self):
            pass

        def recvfrom(self, n):
            assert n == SYSLOG_V2_MAX_PAYLOAD
            if frames:
                next_item = frames.popleft()
                if isinstance(next_item, Exception):
                    raise next_item
                return next_item, PEER
            time.sleep(0.005)
            raise runtime.socket.timeout()

    class FakeTcp:
        def __init__(self, address, handler):
            assert address == ("127.0.0.1", 55140)
            assert handler is runtime._GroundTcpHandler
            self.terminated = Event()

        def serve_forever(self, **_):
            self.terminated.wait(10)

        def shutdown(self):
            self.terminated.set()

        def server_close(self):
            self.terminated.set()

    monkeypatch.setattr(runtime.socket, "socket", lambda *_: FakeUdpSocket())
    monkeypatch.setattr(runtime, "TcpServer", FakeTcp)


def start_receiver(receiver, work, *, host="127.0.0.1", run_id=RUN):
    receiver.start(
        run_id=run_id, run_date="2026-12-18", active_dir=work,
        listen_host=host, listen_port=0, queue_capacity=100,
        flush_records=1, flush_interval_seconds=0.1, event_batch_size=100,
        event_batch_interval_seconds=0.1, tcp_enabled=True,
    )


def receive_tcp(receiver, raw):
    handler = object.__new__(runtime._GroundTcpHandler)
    handler.server = receiver._tcp_server
    handler.client_address = PEER
    handler.rfile = raw if hasattr(raw, "read") else io.BytesIO(raw)
    handler.handle()
    return handler


def recording_sink(root, saved, *, refuse=None):
    def persist(scope, received):
        if refuse:
            invoked = refuse(scope, received)
            if invoked is not None:
                return invoked
        sink = FileReceiptSink(root, received.key.stream)
        # The generic C01 byte store does not store transport endpoint details
        # itself. The composition owns this separate immutable peer evidence.
        sidecar = sink.stream_root / f"{received.key.sequence}.peer"
        wrapper = json.dumps(asdict(scope), sort_keys=True, separators=(",", ":")).encode("ascii")
        assert not sidecar.exists()
        atomic_write_bytes(sidecar, wrapper)
        fd = os.open(sink.stream_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        receipt = sink.commit(received)
        saved.append((scope, received, sidecar))
        return receipt
    return persist


def test_collect_only_real_framer_preserves_distinct_tcp_and_udp_bytes(isolated, monkeypatch):
    work, raw_root = isolated
    octets = b"<19>application\xff\x00\r\n"
    line = b"<19>another\x00\r"
    saved = []
    install_fake_transports(monkeypatch, [octets])

    class NoBusiness:
        def __getattr__(self, name):
            pytest.fail(f"COLLECT_ONLY touched legacy repository: {name}")

    def no_legacy(*_args, **_kwargs):
        pytest.fail("COLLECT_ONLY started a legacy writer, parser or recovery")

    monkeypatch.setattr(runtime, "RawCompressionWorker", no_legacy)
    monkeypatch.setattr(runtime, "RawStreamWriter", no_legacy)
    monkeypatch.setattr(runtime, "recover_raw_files", no_legacy)
    receiver = runtime.SyslogUdpReceiver(
        repository=NoBusiness(), site_id="lab",
        parser=SimpleNamespace(parse=no_legacy),
        v2_capture=SyslogV2Capture("lab", SITE, recording_sink(raw_root, saved), CollectionMode.COLLECT_ONLY),
    )
    start_receiver(receiver, work)
    try:
        wait_for(lambda: len(saved) == 1)
        receive_tcp(receiver, str(len(octets)).encode() + b" " + octets + line + b"\r\n")
        wait_for(lambda: len(saved) == 3)
        assert receiver._writer_thread is None and receiver._process_thread is None
        assert not (work / "realtime").exists()
        assert receiver._queue.empty() and receiver._parser_queue.empty()
        metrics = receiver.health_snapshot()
        assert metrics["v2_raw_persisted"] == metrics["raw_records_written"] == 3
        assert metrics["queue_accepted_count"] == metrics["parsed"] == 0
    finally:
        stopped = receiver.stop()
    assert stopped["success"] and stopped["data_complete"]
    assert [m.capture.payload for _, m, _ in saved] == [octets, octets, line]
    assert [scope.transport for scope, _, _ in saved] == ["UDP", "TCP", "TCP"]
    assert [scope.peer_receive_sequence for scope, _, _ in saved] == [1, 1, 2]
    assert [m.key.sequence for _, m, _ in saved] == [1, 2, 3]
    assert saved[0][1].key.stream.source_id != saved[1][1].key.stream.source_id
    assert saved[1][1].key.stream == saved[2][1].key.stream
    for scope, item, sidecar in saved:
        assert (scope.site_alias, scope.run_id, (scope.peer_ip, scope.peer_port)) == ("lab", RUN, PEER)
        assert item.key.stream.site_id == SITE and item.capture.role is TargetRole.UNKNOWN
        assert item.capture.format is CaptureFormat.SYSLOG_APPLICATION_BYTES
        assert FileReceiptSink(raw_root, item.key.stream).replay(item.key).received == item
        assert json.loads(sidecar.read_bytes()) == asdict(scope)


def test_receiver_reports_oversize_truncation_transport_error_and_write_failure(isolated, monkeypatch):
    work, raw_root = isolated
    saved = []
    install_fake_transports(monkeypatch, [b"a" * (SYSLOG_V2_MAX_PAYLOAD + 1), OSError("simulated UDP read")])

    def refuse(_scope, item):
        if item.capture.payload == b"a":
            return DurableReceipt(item.key, RawObject.from_bytes(SITE, b"not the delivered byte"))
        if item.capture.payload == b"b":
            raise OSError("simulated durable write failure")

    receiver = runtime.SyslogUdpReceiver(
        repository=object(), site_id="lab",
        v2_capture=SyslogV2Capture("lab", SITE, recording_sink(raw_root, saved, refuse=refuse),
                                   CollectionMode.COLLECT_ONLY),
    )

    class FailedRead:
        def read(self, *_):
            raise OSError("simulated TCP read")

    start_receiver(receiver, work)
    try:
        wait_for(lambda: receiver._udp_receive_error_count == 1)
        receive_tcp(receiver, b"5 short"[:-2])
        receive_tcp(receiver, b"65536 ")
        receive_tcp(receiver, b"<15>lacks terminator")
        receive_tcp(receiver, FailedRead())
        receive_tcp(receiver, b"1 a1 b1 c")
        health = receiver.health_snapshot()
        assert health["v2_tcp_frame_rejected"] == 4
        assert health["v2_raw_failed"] == health["raw_write_failed_count"] == 3
        assert health["received"] == 4 and health["v2_raw_persisted"] == 1
        assert health["udp_socket_error_count"] == 1
        assert health["last_error"] == "SYSLOG_V2_DURABILITY_UNCONFIRMED"
        assert receiver._parser_queue.empty()
    finally:
        stopped = receiver.stop()
    assert not stopped["data_complete"] and stopped["v2_raw_persisted"] == 1
    assert saved[0][1].key.sequence == 4 and saved[0][1].capture.payload == b"c"


def test_standard_wmesh_failure_occurs_after_durable_application_bytes(isolated, monkeypatch):
    work, raw_root = isolated
    payload = b"<19>demo\x00\xff\r\n"
    refused = b"must not enter the legacy writer or parser"
    saved, parsed, registry = [], [], []
    install_fake_transports(monkeypatch, [payload, refused])
    def refuse(_scope, item):
        if item.capture.payload == refused:
            raise OSError("simulated STANDARD receipt write failure")

    class LegacyWriter:
        _files = {}
        metadata_error = ""

        def __init__(self, **_):
            pass

        def write(self, record, _receive_time):
            # Only the legacy writer is stubbed. Receiver invokes this after
            # the real C01 sink has accepted and read back the exact bytes.
            assert base64.b64decode(record["raw_bytes_base64"]) == payload
            _, item, _ = saved[0]
            assert FileReceiptSink(raw_root, item.key.stream).replay(item.key).received == item
            return "legacy-raw-file-fixture", 1

        def close(self):
            return 1

        def flush_metadata(self, **_):
            return True

    monkeypatch.setattr(runtime, "RawStreamWriter", LegacyWriter)
    monkeypatch.setattr(runtime, "RawCompressionWorker", lambda **_: SimpleNamespace(stop=lambda **_: True))
    monkeypatch.setattr(runtime.SyslogUdpReceiver, "refresh_inventory", lambda _: None)

    def parse(raw_text, **_):
        assert len(saved) == 1
        parsed.append(raw_text)
        raise ValueError("injected Wmesh projection failure")

    repo = SimpleNamespace(db_path=work / "test-facts.sqlite", list_syslog_position_states=lambda: [],
                           add_health_event=lambda **entry: registry.append(entry))
    receiver = runtime.SyslogUdpReceiver(
        repository=repo, site_id="lab", parser=SimpleNamespace(parse=parse),
        v2_capture=SyslogV2Capture("lab", SITE, recording_sink(raw_root, saved, refuse=refuse)),
    )
    start_receiver(receiver, work)
    try:
        wait_for(lambda: receiver._parse_error_count == receiver._v2_capture_failed == 1)
        assert any(event["code"] == "SYSLOG_PROCESS_FAILED" for event in registry)
        assert parsed == [payload.decode("utf-8", "replace").strip("\x00\r\n")]
        assert receiver._v2_persisted == 1 and receiver._raw_checkpoints == {}
    finally:
        stopped = receiver.stop()
    assert saved[0][1].capture.payload == payload
    assert not stopped["data_complete"] and stopped["v2_raw_failed"] == 1


@pytest.mark.parametrize("wrong", ["site", "host", "production", "spool", "db"])
def test_guard_blocks_before_transport_or_projection(isolated, monkeypatch, wrong):
    work, raw_root = isolated

    def deny(*_a, **_kw):
        pytest.fail("rejected activation attempted socket, persistence or projection")

    monkeypatch.setattr(runtime.socket, "socket", deny)
    if wrong == "production":
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    repo = SimpleNamespace(db_path=(work.parent if wrong == "db" else work) / "some.sqlite")
    receiver = runtime.SyslogUdpReceiver(
        repository=repo, site_id="other" if wrong == "site" else "lab",
        v2_capture=SyslogV2Capture("lab", SITE, deny),
    )
    if wrong == "spool":
        stale = work / "realtime" / "syslog" / "_spool"
        stale.mkdir(parents=True)
        (stale / f"{RUN}.parser.ndjson").write_text("unverified", encoding="utf-8")
    with pytest.raises(PermissionError):
        start_receiver(receiver, work, host="0.0.0.0" if wrong == "host" else "127.0.0.1")
    assert not raw_root.exists()


def test_exact_tcp_line_limit_and_legacy_default_framing(isolated, monkeypatch):
    work, raw_root = isolated
    saved = []
    install_fake_transports(monkeypatch, [])
    receiver = runtime.SyslogUdpReceiver(
        repository=object(), site_id="lab",
        v2_capture=SyslogV2Capture("lab", SITE, recording_sink(raw_root, saved), CollectionMode.COLLECT_ONLY),
    )
    start_receiver(receiver, work)
    try:
        at_limit = b"x" * SYSLOG_V2_MAX_PAYLOAD
        receive_tcp(receiver, at_limit + b"\r\n")
        receive_tcp(receiver, b"x" + at_limit + b"\n")
        assert len(saved) == 1 and saved[0][1].capture.payload == at_limit
        assert receiver.health_snapshot()["v2_tcp_frame_rejected"] == 1
    finally:
        receiver.stop()

    seen = []
    legacy = object.__new__(runtime._GroundTcpHandler)
    legacy.server = SimpleNamespace(stopping=Event(), max_packet_size=65535,
                                    enqueue=lambda frame, *_: seen.append(frame))
    legacy.client_address = PEER
    legacy.rfile = io.BytesIO(b"legacy\r\r\nold-final-fragment")
    legacy.handle()
    assert seen == [b"legacy", b"old-final-fragment"]


def test_collect_only_real_udp_drain_timeout_does_not_confirm_pending_bytes(isolated):
    from concurrent.futures import ThreadPoolExecutor
    import socket

    work, root = isolated
    entered = Event()
    release = Event()
    writes = []

    def persist(_scope, received):
        entered.set()
        if not release.wait(8):
            raise RuntimeError("fixture did not resume the pending write")
        persisted = FileReceiptSink(root, received.key.stream).commit(received)
        writes.append(received)
        return persisted

    receiver = runtime.SyslogUdpReceiver(
        repository=object(), site_id="site",
        v2_capture=SyslogV2Capture("site", SITE, persist, CollectionMode.COLLECT_ONLY),
    )
    args = dict(
        run_id=RUN, run_date="2026-12-18", active_dir=work, listen_host="127.0.0.1",
        listen_port=0, queue_capacity=100, flush_records=1, flush_interval_seconds=0.1,
        event_batch_size=1, event_batch_interval_seconds=0.1, tcp_enabled=False,
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender, ThreadPoolExecutor(max_workers=1) as pool:
        sender.bind(("127.0.0.1", 0))
        registered = receiver.start(**args)
        assert registered is not None
        sender.sendto(b"<19>pending", registered.address)
        assert entered.wait(2)
        sender.sendto(b"<19>not admitted", registered.address)
        try:
            result = pool.submit(receiver.stop, timeout_seconds=0.15).result(timeout=1.5)
            assert not result["success"] and not result["data_complete"]
            assert result["drain_timed_out"] and result["alive_thread_names"]
            assert result["received_count"] == 1 and result["v2_raw_persisted"] == 0
            with pytest.raises(RuntimeError, match="drain is unconfirmed"):
                receiver.start(**args)
        finally:
            release.set()
        result = receiver.stop(timeout_seconds=1.5)
    assert result["success"] and result["data_complete"] and result["udp_port_released"]
    assert result["received_count"] == result["v2_raw_persisted"] == len(writes) == 1
    stored = FileReceiptSink(root, writes[0].key.stream).replay(writes[0].key)
    assert stored.received.capture.payload == b"<19>pending"
