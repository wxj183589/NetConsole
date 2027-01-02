from __future__ import annotations

import base64
import errno
import gzip
import json
import queue
import socket
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.raw_query import GroundRawStreamQueryService
from netconsole.services.ground_unattended.syslog_runtime import (
    RawCompressionWorker,
    RawStreamWriter,
    SyslogUdpReceiver,
    UdpEnvelope,
    recover_raw_files,
)


def _wait(predicate, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _dual_transport_port() -> int:
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, socket.socket() as tcp:
            udp.bind(("127.0.0.1", 0))
            port = udp.getsockname()[1]
            try:
                tcp.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    pytest.fail("No free loopback port for both TCP and UDP")


def _receiver(tmp_path: Path, *, tcp_enabled: bool = False) -> SyslogUdpReceiver:
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    receiver = SyslogUdpReceiver(repository=repository, site_id="site-a")
    receiver.start(
        run_id="stress", run_date="2026-09-04",
        active_dir=tmp_path / "ground" / "active" / "2026-09-04",
        listen_host="127.0.0.1", listen_port=_dual_transport_port() if tcp_enabled else 0, queue_capacity=100,
        flush_records=100, flush_interval_seconds=0.05,
        event_batch_size=500, event_batch_interval_seconds=0.05,
        tcp_enabled=tcp_enabled,
    )
    return receiver


def test_parser_waits_for_writer_during_stop(tmp_path, monkeypatch):
    receiver = _receiver(tmp_path)
    writer_entered = threading.Event()
    release_writer = threading.Event()
    build_record = receiver._build_raw_record

    def delayed_build(envelope):
        writer_entered.set()
        assert release_writer.wait(3)
        return build_record(envelope)

    monkeypatch.setattr(receiver, "_build_raw_record", delayed_build)
    result = {}
    stopper = threading.Thread(target=lambda: result.update(receiver.stop()))
    try:
        receiver._enqueue_tcp_frame(b"<13>test", ("127.0.0.1", 12345))
        assert writer_entered.wait(2)
        stopper.start()
        assert receiver._stop.wait(2)
        receiver._process_thread.join(timeout=0.2)
        assert receiver._process_thread.is_alive()
    finally:
        release_writer.set()
        if stopper.ident is not None:
            stopper.join(timeout=6)
        else:
            receiver.stop()
    assert result["success"], result
    assert receiver.health_snapshot()["parsed"] == 1


def test_non_native_stop_respects_deadline_waiting_for_ingress_lock(tmp_path):
    receiver = _receiver(tmp_path)
    assert receiver._ingress_lock.acquire()
    try:
        started = time.monotonic()
        stopped = receiver.stop(timeout_seconds=0.1)
        assert not stopped["success"]
        assert stopped["drain_timed_out"]
        assert time.monotonic() - started < 1.0
    finally:
        receiver._ingress_lock.release()
    assert receiver.stop(timeout_seconds=5)["success"]


def test_compression_registration_has_bounded_sqlite_lock_wait(tmp_path):
    path = tmp_path / "index.sqlite"
    repository = GroundUnattendedRepository(path, site_id="site-a")
    with closing(Database(path).connect()) as locker:
        assert locker.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        locker.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            repository.register_raw_gzip("test-file", "test-file.gz")
        assert time.monotonic() - started < 3


def test_ground_syslog_tcp_and_udp_share_one_persistence_pipeline(tmp_path, caplog):
    receiver = _receiver(tmp_path, tcp_enabled=True)
    host, port_text = receiver.health_snapshot()["tcp_listen_address"].split(":")
    address = host, int(port_text)
    chinese = "<134>UNKNOWN/6/TEST: 中文日志".encode()
    first = str(len(chinese)).encode() + b" " + chinese
    second = b"<134>UNKNOWN/6/TEST: second"
    udp = b"<134>UNKNOWN/6/TEST: UDP"
    numeric = b"123"
    try:
        with (
            socket.create_connection(address) as client,
            socket.create_connection(address) as other,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as datagram,
        ):
            client.sendall(first[:-2])
            other.sendall(b"9 short")
            other.shutdown(socket.SHUT_WR)
            _wait(lambda: "frame is truncated" in caplog.text, timeout=5)
            assert receiver.health_snapshot()["received"] == 0
            client.sendall(first[-2:] + b"\r\n" + numeric + b"\n" + second + b"\r\n")
            datagram.sendto(udp, address)
            _wait(lambda: receiver.health_snapshot()["parsed"] == 4, timeout=10)
        health = receiver.health_snapshot()
        assert health["tcp_received_count"] == 3
        assert health["udp_received_count"] == 1
        with socket.socket() as competing:
            with pytest.raises(OSError):
                competing.bind(address)
    finally:
        stopped = receiver.stop()
    assert stopped["success"] and stopped["data_complete"], stopped
    records = []
    for row in receiver.repository.list_raw_files(data_type="syslog"):
        path = receiver.repository.db_path.parent / row["relative_path"]
        source = path.open(encoding="utf-8") if path.is_file() else gzip.open(
            receiver.repository.db_path.parent / row["gzip_path"], "rt", encoding="utf-8"
        )
        with source:
            records.extend(json.loads(line) for line in source)
    assert sorted(base64.b64decode(row["raw_bytes_base64"]) for row in records) == sorted([chinese, numeric, second, udp])
    history = GroundRawStreamQueryService(receiver.repository).syslog_records(run_id="stress")
    assert history["total"] == 4
    assert any("中文日志" in row["raw_text"] for row in history["items"])
    with socket.socket() as rebound:
        rebound.bind(address)


def test_ground_syslog_tcp_keeps_idle_device_connection(tmp_path):
    receiver = _receiver(tmp_path, tcp_enabled=True)
    host, port_text = receiver.health_snapshot()["tcp_listen_address"].split(":")
    marker = b"<134>UNKNOWN/6/TEST: long-lived idle connection"
    try:
        with socket.create_connection((host, int(port_text))) as client:
            time.sleep(3.2)
            client.sendall(marker + b"\n")
            _wait(lambda: receiver.health_snapshot()["parsed"] == 1, timeout=10)
        assert receiver.health_snapshot()["received"] == 1
    finally:
        stopped = receiver.stop()
    assert stopped["success"] and stopped["data_complete"], stopped
    records = []
    for row in receiver.repository.list_raw_files(data_type="syslog"):
        path = receiver.repository.db_path.parent / row["relative_path"]
        source = path.open(encoding="utf-8") if path.is_file() else gzip.open(
            receiver.repository.db_path.parent / row["gzip_path"], "rt", encoding="utf-8"
        )
        with source:
            records.extend(json.loads(line) for line in source)
    assert [base64.b64decode(row["raw_bytes_base64"]) for row in records] == [marker]


def test_ground_syslog_partial_worker_start_releases_listeners_and_can_restart(
    tmp_path, monkeypatch
):
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    receiver = SyslogUdpReceiver(repository=repository, site_id="site-a")
    port = _dual_transport_port()
    original_start = threading.Thread.start
    start_options = {
        "run_id": "startup-retry",
        "run_date": "2026-12-24",
        "active_dir": tmp_path / "ground" / "active" / "2026-12-24",
        "listen_host": "127.0.0.1",
        "listen_port": port,
        "tcp_enabled": True,
        "queue_capacity": 100,
        "flush_records": 100,
        "flush_interval_seconds": 0.05,
        "event_batch_size": 500,
        "event_batch_interval_seconds": 0.05,
    }

    def fail_tcp_worker_start(thread):
        if thread.name == "ground-syslog-tcp-site-a":
            raise RuntimeError("simulated TCP worker start failure")
        original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_tcp_worker_start)
    with pytest.raises(RuntimeError, match="simulated TCP worker start failure"):
        receiver.start(**start_options)

    monkeypatch.setattr(threading.Thread, "start", original_start)
    for socket_type in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, socket_type) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))

    receiver.start(**start_options)
    stopped = receiver.stop(timeout_seconds=5)
    assert stopped["success"], stopped


def test_ground_syslog_recovery_missing_raw_file_is_terminal(tmp_path):
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    receiver = SyslogUdpReceiver(repository=repository, site_id="site-a")
    receiver._run_id = "missing-recovery"
    repository.upsert_raw_file({
        "file_id": "missing-raw",
        "run_id": "missing-recovery",
        "data_type": "syslog",
        "relative_path": "realtime/syslog/missing.ndjson",
        "status": "RAW_ACTIVE",
        "parse_status": "PENDING_RECOVERY",
        "record_count": 1,
        "size_bytes": 10,
        "sha256": "0" * 64,
    })

    result = receiver.replay_pending_events()

    assert result["files_completed"] == 0
    assert result["files_pending"] == 0
    row = repository.get_raw_file("missing-raw")
    assert row is not None
    assert row["status"] == "MISSING"
    assert row["parse_status"] == "MISSING"


def test_existing_projection_history_gains_indexed_raw_replay_lookup(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="site-a")
    # Simulate an existing database, including duplicate legacy raw identities:
    # the performance repair must preserve those records instead of imposing a
    # new uniqueness constraint or rewriting history.
    with repository._transaction() as conn:
        conn.execute("DROP INDEX idx_ground_wmesh_raw_line")
        conn.executemany(
            "INSERT INTO ground_unattended_wmesh_events "
            "(site_id, run_id, event_type, receive_time, raw_file_id, raw_line_number, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            [("site-a", "old", "test", "2026-11-08T00:00:00+00:00", "raw-old", 1,
              "2026-11-08T00:00:00+00:00")] * 2,
        )
    repository.initialize()
    repository.initialize()
    with repository._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ground_unattended_wmesh_events"
        ).fetchone()[0] == 2
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM ground_unattended_wmesh_events "
            "WHERE site_id=? AND raw_file_id=? AND raw_line_number=? LIMIT 1",
            ("site-a", "raw-old", 1),
        ).fetchall()
        assert any(
            "idx_ground_wmesh_raw_line" in row[3]
            and "raw_file_id=? AND raw_line_number=?" in row[3]
            for row in plan
        ), plan
    assert repository.insert_wmesh_events([
        {"run_id": "old", "raw_file_id": "raw-old", "raw_line_number": 1}
    ]) == 0


def test_20000_mock_ingress_burst_keeps_raw_and_bounded_queues(tmp_path: Path, monkeypatch) -> None:
    receiver = _receiver(tmp_path)
    barrier = threading.Event()
    process = receiver._process

    def blocked_parser(*args, **kwargs):
        assert barrier.wait(30)
        return process(*args, **kwargs)

    monkeypatch.setattr(receiver, "_process", blocked_parser)
    expected = 20_000
    payloads = {}
    try:
        # Mock the UDP ingress boundary to measure application queues separately
        # from the operating system's lossy datagram buffer.
        for index in range(1, expected + 1):
            payload = f"<134>UNKNOWN/6/BURST: sample={index}".encode()
            payloads[index] = payload
            envelope = UdpEnvelope(
                source_ip=f"127.0.0.{index % 8 + 1}", source_port=514,
                receive_time="2026-09-04T10:00:00+00:00",
                global_receive_sequence=index, source_receive_sequence=(index - 1) // 8 + 1,
                payload=payload,
            )
            receiver._received_count += 1
            try:
                receiver._queue.put_nowait(envelope)
            except queue.Full:
                receiver._spool_envelope(envelope)
            assert receiver._queue.qsize() <= receiver._queue.maxsize == 100
            assert receiver._parser_queue.qsize() <= receiver._parser_queue.maxsize == 100
        _wait(lambda: receiver.health_snapshot()["written"] == expected)
        assert receiver._parser_spool_count > 0
        assert receiver.health_snapshot()["dropped"] == 0
        barrier.set()
        _wait(lambda: receiver.health_snapshot()["parsed"] == expected)
    finally:
        barrier.set()
        stopped = receiver.stop(timeout_seconds=30)
    assert stopped["success"] and stopped["data_complete"], stopped
    actual = {}
    for row in receiver.repository.list_raw_files(data_type="syslog"):
        path = receiver.repository.db_path.parent / row["relative_path"]
        source = path.open(encoding="utf-8") if path.is_file() else gzip.open(
            receiver.repository.db_path.parent / row["gzip_path"], "rt", encoding="utf-8"
        )
        with source as handle:
            for line in handle:
                record = json.loads(line)
                sequence = record["global_receive_sequence"]
                assert sequence not in actual
                actual[sequence] = base64.b64decode(record["raw_bytes_base64"])
    assert actual == payloads


@pytest.mark.parametrize("data_type", ["syslog", "ping"])
def test_real_10mib_rotation_and_gzip_roundtrip(tmp_path: Path, data_type: str) -> None:
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    worker = RawCompressionWorker(repository=repository, run_id="ten-mib", data_type=data_type)
    limit = 10 * 1024 * 1024
    writer = RawStreamWriter(
        root=tmp_path / "ground" / "active", repository=repository, site_id="site-a",
        run_id="ten-mib", run_date="2026-09-04", data_type=data_type,
        directory_name="fleet_ping" if data_type == "ping" else "syslog",
        flush_records=100, defer_registry=True, max_file_size_bytes=limit,
        compression_worker=worker,
    )
    for index in range(200):
        writer.write(
            {"train_id": "train-a", "mr_role": "CT", "index": index, "raw_text": "x" * 65536},
            datetime(2026, 9, 4, 10, 0, tzinfo=timezone.utc),
        )
    writer.close()
    assert writer.flush_metadata(timeout=10)
    assert worker.stop(timeout=10)
    rows = repository.list_raw_files(data_type=data_type)
    assert len(rows) == 2
    assert max(row["size_bytes"] for row in rows) >= limit - 66000
    indexes = []
    for row in rows:
        assert 0 < row["size_bytes"] <= limit
        with gzip.open(repository.db_path.parent / row["gzip_path"], "rb") as compressed:
            payload = compressed.read()
        assert len(payload) == row["size_bytes"]
        indexes.extend(json.loads(line)["index"] for line in payload.decode("utf-8").splitlines())
    assert sorted(indexes) == list(range(200))
    assert worker.snapshot()["compression_completed_count"] == 2


@pytest.mark.parametrize("data_type", ["syslog", "ping"])
def test_raw_replacement_mr_and_unresolved_sources_never_share_a_segment(
    tmp_path: Path, data_type: str,
) -> None:
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    active = repository.db_path.parent / "active" / "2026-09-04"
    writer = RawStreamWriter(
        root=active if data_type == "ping" else active / "realtime",
        repository=repository, site_id="site-a", run_id="per-mr",
        run_date="2026-09-04", data_type=data_type,
        directory_name="fleet_ping" if data_type == "ping" else "syslog",
    )
    now = datetime(2026, 9, 4, 10, 0, tzinfo=timezone.utc)
    identities = [
        {"device_uuid": "mr-before"}, {"mr_id": "mr-after"},
        {"device_uuid": "case-MR"}, {"device_uuid": "case-mr"},
        {"device_uuid": "unsafe/mr"}, {"device_uuid": "unsafe?mr"},
        {"device_uuid": "a" * 120 + "1"}, {"device_uuid": "a" * 120 + "2"},
        {"source_ip": "192.0.2.1"}, {"source_ip": "192.0.2.2"},
        {"target_ip": "192.0.2.3"}, {},
    ]
    file_ids = []
    for index, identity in enumerate(identities):
        file_id, _line = writer.write(
            {"train_id": "train-a", "mr_role": "CT", "index": index, **identity}, now,
        )
        file_ids.append(file_id)
    assert len(set(file_ids)) == len(identities)
    again_id, line = writer.write(
        {"train_id": "train-a", "mr_role": "CT", "index": 100, "device_uuid": "mr-before"}, now,
    )
    assert (again_id, line) == (file_ids[0], 2)
    # An hour boundary closes the same MR's old segment and opens a new one.
    next_id, _line = writer.write(
        {"train_id": "train-a", "mr_role": "CT", "index": 101, "device_uuid": "mr-before"},
        now.replace(hour=11),
    )
    assert next_id != file_ids[0]
    assert writer.open_file_count == 1
    assert all(row["status"] == "CLOSED" for row in repository.list_raw_files(data_type=data_type) if row["file_id"] != next_id)
    # Late replay may reopen an old hour, but must not close the newer live file.
    writer.write({"train_id": "train-a", "mr_role": "CT", "index": 102, "device_uuid": "mr-after"}, now)
    assert any(current.file_id == next_id for current in writer._files.values())
    writer.close()
    rows = repository.list_raw_files(data_type=data_type)
    assert len(rows) == len(identities) + 2
    windows_paths = {row["relative_path"].casefold() for row in rows}
    assert len(windows_paths) == len(rows)
    for row in rows:
        records = [json.loads(line) for line in (repository.db_path.parent / row["relative_path"]).read_text(encoding="utf-8").splitlines()]
        expected_uuid = records[0].get("device_uuid") or records[0].get("mr_id") or ""
        assert row["device_uuid"] == expected_uuid
        assert all((record.get("device_uuid") or record.get("mr_id") or "") == expected_uuid for record in records)
    # A fresh registry recovers current paths from raw facts without guessing
    # MR identity from directory names; older paths remain readable too.
    recovered = GroundUnattendedRepository(repository.db_path.parent / "recovered.sqlite", site_id="site-a")
    assert recover_raw_files(active_dir=active, repository=recovered, run_id="per-mr") == len(rows)
    actual = {row["relative_path"]: row for row in recovered.list_raw_files(data_type=data_type)}
    assert set(actual) == {row["relative_path"] for row in rows}
    for row in rows:
        assert actual[row["relative_path"]]["device_uuid"] == row["device_uuid"]


def test_raw_recovery_uses_stream_prefix_instead_of_nested_identity_name(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "ground" / "index.sqlite", site_id="site-a")
    active = repository.db_path.parent / "active" / "2026-09-04"
    legacy_syslog = active / "realtime" / "syslog" / "fleet_ping" / "CT" / "10.ndjson"
    legacy_ping = active / "fleet_ping" / "train-a" / "CT" / "10.ndjson"
    for path, mr_id in [(legacy_syslog, "syslog-mr"), (legacy_ping, "ping-mr")]:
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"train_id": "fleet_ping", "mr_id": mr_id}) + "\n", encoding="utf-8")
    assert recover_raw_files(active_dir=active, repository=repository, run_id="legacy") == 2
    assert repository.list_raw_files(data_type="syslog")[0]["device_uuid"] == "syslog-mr"
    assert repository.list_raw_files(data_type="ping")[0]["device_uuid"] == "ping-mr"


def test_enospc_raw_write_is_counted_and_reported_then_receiver_recovers(tmp_path: Path, monkeypatch) -> None:
    receiver = _receiver(tmp_path)
    health_events = []
    add_health = receiver.repository.add_health_event

    def collect_health(**kwargs):
        health_events.append(kwargs)
        return add_health(**kwargs)

    monkeypatch.setattr(receiver.repository, "add_health_event", collect_health)
    writer = receiver._writer
    assert writer is not None
    write = writer.write

    def fail_write(*args, **kwargs):
        raise OSError(errno.ENOSPC, "injected disk full")

    monkeypatch.setattr(writer, "write", fail_write)
    port = int(receiver.health_snapshot()["udp_listen_address"].rsplit(":", 1)[1])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(b"<134>UNKNOWN/6/DISK: unavailable", ("127.0.0.1", port))
        _wait(lambda: receiver.health_snapshot()["raw_write_failed_count"] == 1)
        _wait(lambda: any(event["code"] == "SYSLOG_RAW_WRITE_FAILED" for event in health_events))
        assert receiver.health_snapshot()["dropped"] == 1
        assert receiver.health_snapshot()["parsed"] == 0
        monkeypatch.setattr(writer, "write", write)
        sender.sendto(b"<134>UNKNOWN/6/DISK: recovered", ("127.0.0.1", port))
        _wait(lambda: receiver.health_snapshot()["parsed"] == 1)
    stopped = receiver.stop(timeout_seconds=10)
    assert stopped["success"]
    assert stopped["data_complete"] is False
    assert stopped["raw_write_failed_count"] == stopped["dropped_count"] == 1
    errors = [event for event in health_events if event["code"] == "SYSLOG_RAW_WRITE_FAILED"]
    assert errors[0]["severity"] == "error"
    assert "injected disk full" in errors[0]["details"]["error"]
    rows = receiver.repository.list_raw_files(data_type="syslog")
    assert sum(row["record_count"] for row in rows) == 1
    raw_path = receiver.repository.db_path.parent / rows[0]["relative_path"]
    if raw_path.is_file():
        raw = raw_path.read_text(encoding="utf-8")
    else:
        with gzip.open(receiver.repository.db_path.parent / rows[0]["gzip_path"], "rt", encoding="utf-8") as handle:
            raw = handle.read()
    assert "recovered" in raw and "unavailable" not in raw


@pytest.mark.parametrize("mode", ["recover", "spool_limit", "spool_io"])
def test_live_projection_pressure_binds_batch_and_preserves_raw(tmp_path, monkeypatch, mode):
    import hashlib

    receiver = _receiver(tmp_path)
    repository = receiver.repository
    release = threading.Event()
    entered = threading.Event()
    original_commit = repository.commit_wmesh_projection_batch
    seen_batch = []
    receiver._event_batch_size = 4
    receiver._PROJECTION_INPUT_BYTES = 950
    if mode == "spool_limit":
        receiver._PARSER_SPOOL_MAX_BYTES = 24 * 1024

    def commit(events, timeline, **other):
        seen_batch.append((len(events), receiver._projection_input_bytes))
        if not release.is_set():
            entered.set()
            if mode == "spool_io":
                error = sqlite3.DatabaseError("synthetic corrupt projection index")
                error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
                raise error
            raise sqlite3.OperationalError("synthetic projection database failure")
        return original_commit(events, timeline, **other)

    monkeypatch.setattr(repository, "commit_wmesh_projection_batch", commit)
    payloads = [
        (f"<134>%Jul  3 19:19:27:496 2026 MR-CT-01 WMESH/5/MESH_LINKUP: "
         f"Mesh link on interface WLAN-Radio1 is up: peer MAC = 0000-0000-{i:04x}, "
         "peer radio mode = 1, RSSI = -55").encode()
        for i in range(1, 194)
    ]
    real_handle = receiver._parser_spool_handle
    class BrokenSpool:
        def __getattr__(self, field):
            return getattr(real_handle, field)
        def write(self, _):
            raise OSError("synthetic parser-spool write failure")

    def read_raw():
        raw = []
        for file in repository.list_raw_files(data_type="syslog"):
            base = repository.db_path.parent
            path = base / file["relative_path"]
            source = path.open("rb") if path.is_file() else gzip.open(base / file["gzip_path"], "rb")
            with source:
                content = source.read()
            assert hashlib.sha256(content).hexdigest() == file["sha256"]
            raw.extend((seq["global_receive_sequence"], base64.b64decode(seq["raw_bytes_base64"]))
                       for seq in map(json.loads, content.splitlines()))
        return raw

    try:
        for payload in payloads[:8]:
            receiver._enqueue_tcp_frame(payload, ("192.0.2.40", 1514))
        assert entered.wait(3)
        if mode == "spool_io":
            receiver._parser_spool_handle = BrokenSpool()
        for payload in payloads[8:]:
            receiver._enqueue_tcp_frame(payload, ("192.0.2.40", 1514))
            if receiver._queue.qsize() >= 5:  # Keep this proof separate from the ingress spool reorder path.
                _wait(lambda: receiver._queue.qsize() < 5)
        _wait(lambda: receiver.health_snapshot()["written"] == len(payloads))
        pressure = receiver.health_snapshot()
        assert pressure["projection_backpressured"]
        assert pressure["projection_index_state"] == ("CORRUPT" if mode == "spool_io" else "WRITE_BLOCKED")
        assert 0 < pressure["database_pending_count"] <= 4
        assert pressure["projection_input_bytes"] <= 950 + max(map(len, payloads))
        assert pressure["parser_queue_size"] >= 100
        assert len(receiver._pending_receive_times) < 110
        assert not pressure["dropped"]
        assert receiver._parser_spool_bytes <= receiver._PARSER_SPOOL_MAX_BYTES
        if mode != "recover":
            assert pressure["projection_deferred_count"] > 0
            assert pressure["projection_defer_reason"] == (
                "SYSLOG_PARSER_SPOOL_LIMIT" if mode == "spool_limit" else "SYSLOG_PARSER_SPOOL_WRITE_FAILED"
            )
            assert pressure["parser_spool_failed_count"] == int(mode == "spool_io")
        blocked_stop = receiver.stop(timeout_seconds=0.1)
        assert not blocked_stop["success"], blocked_stop
        assert blocked_stop["database_pending_count"] <= 4
    finally:
        release.set()
        result = receiver.stop(timeout_seconds=15)
    assert result["success"] is (mode == "recover"), result
    assert result["data_complete"] and not result["alive_thread_names"], result
    assert read_raw() == list(enumerate(payloads, 1))
    assert max(batch for batch, _ in seen_batch) <= 4
    existing = repository.list_wmesh_events(run_id="stress", limit=500)
    if mode != "recover":
        assert not result["projection_flushed"]
        assert len(existing) < len(payloads)
        reload = SyslogUdpReceiver(repository=repository, site_id="site-a")
        reload._run_id = "stress"
        recovered = reload.replay_pending_events(max_records=500)
        assert recovered["files_pending"] == 0
        assert reload.replay_pending_events(max_records=500)["events_projected"] == 0
    items = repository.list_wmesh_events(run_id="stress", limit=500)
    assert len(items) == len(payloads)
    assert [row["raw_line_number"] for row in sorted(items, key=lambda row: row["id"])] == list(range(1, len(payloads) + 1))
    assert read_raw() == list(enumerate(payloads, 1))


def test_standard_product_start_health_and_stop_archive_expose_projection_deferral(tmp_path, monkeypatch):
    import subprocess

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.api.ground_unattended_router import router
    from netconsole.core.feature_flags import FeatureGate
    from netconsole.core.paths import PathResolver
    from netconsole.core.storage_io import StorageProfileDetector, detect_storage_profile
    from netconsole.services.ground_unattended import supervisor as ground_supervisor
    from netconsole.services.ground_unattended.application_service import GroundUnattendedApplicationService
    from netconsole.services.ground_unattended.supervisor import GroundUnattendedSupervisor
    from tests.test_ground_unattended_api import _admit_synthetic_control
    from tests.test_ground_unattended_schedule import _BaseQuery, _MeshQuery, _VehicleQuery, _network_service

    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    paths = PathResolver(tmp_path / "app", tmp_path / "data")
    assert paths.data_environment.mode.value == "test"

    def forbid(*_args, **_kwargs):
        pytest.fail("this fixture can only exercise the local Syslog receiver")

    def assert_loopback(address):
        assert isinstance(address, tuple)
        assert address[0] in {"127.0.0.1", "::1"}, address

    class LoopbackSocket(socket.socket):
        def bind(self, address):
            assert_loopback(address)
            return super().bind(address)

        def connect(self, address):
            assert_loopback(address)
            return super().connect(address)

        def connect_ex(self, address):
            assert_loopback(address)
            return super().connect_ex(address)

        def sendto(self, data, *args):
            assert_loopback(args[-1])
            return super().sendto(data, *args)

    resolve = socket.getaddrinfo

    def resolve_loopback(host, *args, **kwargs):
        assert_loopback((host,))
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", LoopbackSocket)
    monkeypatch.setattr(socket, "getaddrinfo", resolve_loopback)
    monkeypatch.setattr(subprocess, "Popen", forbid)

    def no_cim_data(command, _timeout):
        assert command[0] == "powershell"
        assert f"DriveLetter '{paths.data_root.drive.upper().rstrip(':')}'" in command[-1]
        return "[]"

    def test_storage_profile(root, *, mode):
        assert Path(root).resolve() == paths.data_root.resolve()
        return detect_storage_profile(root, mode=mode, detector=StorageProfileDetector(command_runner=no_cim_data))

    monkeypatch.setattr(ground_supervisor, "detect_storage_profile", test_storage_profile)
    site = "site-a"
    paths.site_dir(site).mkdir(parents=True)
    repository = GroundUnattendedRepository(paths.ground_unattended_db_path(site), site_id=site)
    repository.save_profile(repository.get_profile().model_copy(update={
        "enabled": True, "syslog_server_ip": "192.0.2.110", "udp_listen_host": "127.0.0.1",
        "syslog_server_port": _dual_transport_port(), "udp_queue_capacity": 100,
    }))
    supervisor = GroundUnattendedSupervisor(
        paths, site_id=site, repository=repository, base_query=_BaseQuery(),
        mesh_query=_MeshQuery(), vehicle_query=_VehicleQuery(), network_service=_network_service(),
        now_provider=lambda: datetime.fromisoformat("2026-09-04T15:00:00+08:00"),
    )
    receiver = supervisor.syslog_receiver
    start_receiver = receiver.start

    def start_loopback(**options):
        assert options["listen_host"] == "192.0.2.110"
        return start_receiver(**{**options, "listen_host": "127.0.0.1"})

    monkeypatch.setattr(receiver, "start", start_loopback)
    monkeypatch.setattr(supervisor, "start", forbid)
    monkeypatch.setattr(supervisor.heartbeat, "start", forbid)
    monkeypatch.setattr(supervisor.fleet_ping, "start", forbid)
    monkeypatch.setattr(supervisor.arp_collector, "collect", forbid)
    monkeypatch.setattr(supervisor, "_schedule_arp_poll", lambda *_: None)
    monkeypatch.setattr(supervisor, "_ensure_ac_resident_pollers", lambda *_: None)
    monkeypatch.setattr(supervisor, "_poll_if_due", lambda *_a, **_kw: None)
    # Do not let the test activate any physical device or background poller.
    app = FastAPI()
    app.state.feature_gate = FeatureGate(root=paths.app_root, packaged_runtime=False)
    app.state.feature_gate.features["module.ground_unattended"].update(enabled=True)
    app.state.ground_unattended_application_service = GroundUnattendedApplicationService(
        paths, site_id=site, repository=repository, supervisor=supervisor, network_service=_network_service(),
    )
    _admit_synthetic_control(app.state.ground_unattended_application_service, monkeypatch)
    app.include_router(router, prefix="/api")
    root = "/api/rail-transit/ground-unattended"
    release = threading.Event()
    actual_commit = repository.commit_wmesh_projection_batch

    def block_commit(*args, **kwargs):
        if not release.is_set():
            raise sqlite3.OperationalError("injected fixture projection error")
        return actual_commit(*args, **kwargs)

    monkeypatch.setattr(repository, "commit_wmesh_projection_batch", block_commit)
    try:
        with TestClient(app) as client:
            start = client.post(f"{root}/start", json={"mode": "STANDARD", "expected_site_id": site})
            assert start.status_code == 202, start.text
            supervisor._tick()  # Consume the actual supervisor start request once.
            active = repository.get_active_run()
            assert active["state"] == "RUNNING"
            receiver._PROJECTION_INPUT_BYTES = 300  # Test the byte admission edge before the row limit.
            receiver._PARSER_SPOOL_MAX_BYTES = 1  # First parser spill is deferred to verified raw recovery.
            def enqueue(i):
                payload = (f"<134>%Jul  3 19:19:27:496 2026 FIXTURE WMESH/5/MESH_LINKUP: "
                           f"Mesh link on interface WLAN-Radio1 is up: peer MAC = 0200-0000-{i:04x}, "
                           "peer radio mode = 1, RSSI = -55").encode()
                receiver._enqueue_tcp_frame(payload, ("192.0.2.40", 1514))
                return len(payload)

            # Raw completion is not a projection barrier. First establish
            # backpressure while the commit is still blocked, then fill its queue.
            for i in range(4):
                enqueue(i)
            _wait(lambda: receiver.health_snapshot()["projection_backpressured"])
            for i in range(4, 170):
                payload_size = enqueue(i)

            def deferred_after_raw_write():
                snapshot = receiver.health_snapshot()
                return snapshot["written"] == 170 and snapshot["projection_deferred_count"] > 0

            _wait(deferred_after_raw_write)
            health = client.get(f"{root}/health")
            assert health.status_code == 200, health.text
            snap = health.json()
            assert snap["projection_backpressured"] and snap["projection_deferred_count"] > 0
            assert snap["projection_index_state"] == "WRITE_BLOCKED"
            assert snap["projection_defer_reason"] == "SYSLOG_PARSER_SPOOL_LIMIT"
            assert snap["database_pending_count"] < snap["parser_queue_capacity"]
            assert 300 <= snap["projection_input_bytes"] <= 300 + payload_size
            assert snap["written"] == 170 and snap["dropped"] == 0
            stop = client.post(f"{root}/stop-and-archive")
            assert stop.status_code == 202, stop.text
            release.set()
            supervisor._tick()  # Consume actual stop and evaluate the archive gate.
            run = repository.get_run(active["run_id"])
            operation = repository.latest_operation(run_id=active["run_id"])
            assert operation["operation_state"] == "FAILED", operation
            assert operation["result_summary"]["syslog_stop_state"] == "PROJECTION_DEFERRED"
            # COMPLETED here is the legacy lifecycle meaning (no live run).
            # The operation and its persisted error are the archive verdict.
            assert run["error_code"] == "SYSLOG_PROJECTION_DEFERRED"
            assert "SYSLOG_PROJECTION_DEFERRED" in [item["code"] for item in operation["result_summary"]["stop_failures"]]
            assert not repository.list_archives()
    finally:
        release.set()
        receiver.stop()
        for worker in (supervisor._config_executor, supervisor._ac_basic_executor, supervisor._arp_executor):
            worker.shutdown(wait=True, cancel_futures=True)


def test_ingress_spool_disk_failure_is_a_raw_gap_not_projection_deferral(tmp_path, monkeypatch):
    receiver = _receiver(tmp_path)
    receive_time = datetime.now(timezone.utc).isoformat()
    real_handle = receiver._disk_spool_handle
    class FullIngressSpool:
        def __getattr__(self, field):
            return getattr(real_handle, field)
        def write(self, _):
            raise OSError(errno.ENOSPC, "fixture disk full")

    try:
        receiver._enqueue_tcp_frame(b"<134>fixture raw present", ("192.0.2.40", 1514))
        _wait(lambda: receiver.health_snapshot()["written"] == 1)
        monkeypatch.setattr(receiver, "_disk_spool_handle", FullIngressSpool())
        receiver._received_count += 1
        receiver._spool_envelope(UdpEnvelope(
            source_ip="192.0.2.40", source_port=1514, receive_time=receive_time,
            global_receive_sequence=2, source_receive_sequence=2, payload=b"<134>fixture raw missing",
        ))
        assert receiver.health_snapshot()["dropped"] == 1
        assert receiver.health_snapshot()["projection_deferred_count"] == 0
    finally:
        stopped = receiver.stop()
    assert not stopped["data_complete"]
    assert stopped["dropped_count"] == 1
    assert sum(row["record_count"] for row in receiver.repository.list_raw_files(data_type="syslog")) == 1


@pytest.mark.parametrize("damage", [
    "invalid_json", "truncated", "invalid_base64", "metadata_disagrees", "nonfinite_metadata", "excessive_nesting",
])
def test_damaged_parser_spool_stops_at_last_good_raw_line(tmp_path, monkeypatch, damage):
    allow_parser = threading.Event()
    run_parser = SyslogUdpReceiver._process_loop

    def delayed_parser(receiver):
        assert allow_parser.wait(10)
        run_parser(receiver)

    monkeypatch.setattr(SyslogUdpReceiver, "_process_loop", delayed_parser)
    receiver = _receiver(tmp_path)
    repository = receiver.repository
    total = 125
    first_bad = 102
    payloads = [(
        "<134>%Jul  3 19:19:27:496 2026 FIXTURE WMESH/5/MESH_LINKUP: "
        f"Mesh link on interface WLAN-Radio1 is up: peer MAC = 0200-0000-{i:04x}, "
        "peer radio mode = 1, RSSI = -55"
    ).encode() for i in range(total)]
    try:
        for payload in payloads:
            receiver._enqueue_tcp_frame(payload, ("192.0.2.40", 1514))
            if receiver._queue.qsize() >= 5:
                _wait(lambda: receiver._queue.qsize() < 5)
        _wait(lambda: receiver._parser_spool_count == total - 100)
        with receiver._disk_spool_lock:
            receiver._parser_spool_handle.flush()
            path = receiver._parser_spool_path
            lines = path.read_bytes().splitlines(keepends=True)
            assert len(lines) == total - 100
            if damage == "invalid_json":
                lines[1] = b"{invalid JSON}\n"
            elif damage == "truncated":
                lines = [lines[0], lines[1][:-2]]
            elif damage == "excessive_nesting":
                lines[1] = b"[" * 4000 + b"0" + b"]" * 4000 + b"\n"
            else:
                bad = json.loads(lines[1])
                if damage == "invalid_base64":
                    bad["envelope"]["payload"] = "bad data@!"
                elif damage == "nonfinite_metadata":
                    bad["envelope"]["global_receive_sequence"] = float("inf")
                else:
                    bad["envelope"]["global_receive_sequence"] += 1
                lines[1] = json.dumps(bad).encode() + b"\n"
            path.write_bytes(b"".join(lines))
        allow_parser.set()
        _wait(lambda: not receiver._process_thread.is_alive())
        assert receiver._parser_spool_read_failed
        assert receiver._parser_spool_read_offset == len(lines[0])
        assert receiver._parser_spool_count == total - 101
    finally:
        allow_parser.set()
        result = receiver.stop(timeout_seconds=15)
    assert not result["success"] and result["data_complete"]
    assert not result["alive_thread_names"]
    assert result["projection_defer_reason"] == "SYSLOG_PARSER_SPOOL_CORRUPT"
    assert result["projection_deferred_count"] == total - first_bad + 1
    assert result["dropped_count"] == 0
    files = repository.list_raw_files(data_type="syslog")
    assert sum(file["record_count"] for file in files) == total
    assert len(files) == 1 and files[0]["parse_status"] == "PENDING_RECOVERY@101"
    assert {row["raw_line_number"] for row in repository.list_wmesh_events(run_id="stress", limit=200)} == set(range(1, first_bad))
    recovery = SyslogUdpReceiver(repository=repository, site_id="site-a")
    recovery._run_id = "stress"
    assert recovery.replay_pending_events(max_records=200)["events_projected"] == total - first_bad + 1
    assert recovery.replay_pending_events(max_records=200)["events_projected"] == 0
    projected = repository.list_wmesh_events(run_id="stress", limit=200)
    assert [row["raw_line_number"] for row in sorted(projected, key=lambda row: row["id"])] == list(range(1, total + 1))


@pytest.fixture
def registered_gzip_for_replay(tmp_path):
    import hashlib

    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="site-a")
    receiver = SyslogUdpReceiver(repository=repository, site_id="site-a")
    receiver._run_id = "fixture-gzip"
    path = tmp_path / "verified.ndjson.gz"
    raw = b"".join(json.dumps({
        "receive_time": "2026-07-03T19:19:28+00:00",
        "raw_text": ("<134>%Jul  3 19:19:27:496 2026 FIXTURE WMESH/5/MESH_LINKUP: "
                     f"Mesh link on interface WLAN-Radio1 is up: peer MAC = 0200-0000-{i:04x}, "
                     "peer radio mode = 1, RSSI = -55"),
    }).encode() + b"\n" for i in range(1, 106))
    path.write_bytes(gzip.compress(raw, mtime=0))
    row = {
        "file_id": "fixture-gzip-raw", "run_id": receiver._run_id, "data_type": "syslog",
        "relative_path": "verified.ndjson", "gzip_path": path.name, "status": "RAW_PURGED",
        "record_count": 105, "parse_status": "PENDING_RECOVERY",
        "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
    }
    repository.upsert_raw_file(row)
    return receiver, repository, path, row


def test_gzip_replay_never_reads_unverified_replacement(registered_gzip_for_replay, monkeypatch):
    import os
    from netconsole.services.ground_unattended import syslog_runtime

    receiver, repository, path, row = registered_gzip_for_replay
    seek = syslog_runtime._seek_recovery_cursor
    replacement = path.with_name("replacement.gz")
    with gzip.open(path, "rb") as before:
        payload = before.read()
    replacement.write_bytes(gzip.compress(payload.replace(b"0200-0000-", b"0700-0000-"), mtime=0))
    original_bytes = path.read_bytes()
    replacement_bytes = replacement.read_bytes()
    replacement_blocked = False

    def swap_on_rewind(*args, **kwargs):
        nonlocal replacement_blocked
        try:
            os.replace(replacement, path)
        except PermissionError as exc:
            # Windows may prevent replacement of the open verified stream. Do
            # not change the reader's sharing mode to force this fixture.
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32}:
                raise
            replacement_blocked = True
        return seek(*args, **kwargs)

    monkeypatch.setattr(syslog_runtime, "_seek_recovery_cursor", swap_on_rewind)
    try:
        result = receiver.replay_pending_events()
    except ValueError as exc:
        assert not replacement_blocked, "an unopened replacement must not invalidate the original stream"
        assert "source changed" in str(exc)
        assert repository.get_raw_file(row["file_id"])["parse_status"] == "PENDING_RECOVERY"
        assert repository.list_wmesh_events(run_id=receiver._run_id) == []
    else:
        # An unlink/rename need not change timestamp metadata on every FS.
        # Continuing is only valid if the original verified FD is still read.
        assert result["events_projected"] == 105
        events = repository.list_wmesh_events(run_id=receiver._run_id)
        assert len(events) == 105
        # Compare the complete identity to its original raw line, independent
        # of whether the repository presents H3C groups or colon octets.
        assert {
            event["raw_line_number"]: event["peer_mac"].replace("-", "").replace(":", "").lower()
            for event in events
        } == {line: f"02000000{line:04x}" for line in range(1, 106)}
    if replacement_blocked:
        assert path.read_bytes() == original_bytes
        assert replacement.read_bytes() == replacement_bytes
    else:
        assert not replacement.exists()
        assert path.read_bytes() == replacement_bytes


def test_in_place_gzip_change_preserves_only_already_confirmed_prefix(registered_gzip_for_replay, monkeypatch):
    receiver, repository, path, row = registered_gzip_for_replay
    before = path.read_bytes()
    project = receiver._recovered_projection

    def change_after_read(record, **scope):
        if scope["raw_line_number"] == 104:
            with path.open("ab") as handle:
                handle.write(b"invalid gzip suffix")
        return project(record, **scope)

    monkeypatch.setattr(receiver, "_recovered_projection", change_after_read)
    with pytest.raises(ValueError, match="source changed"):
        receiver.replay_pending_events()
    cursor = repository.get_raw_file(row["file_id"])["parse_status"]
    assert cursor.startswith("PENDING_RECOVERY@100")
    events = repository.list_wmesh_events(run_id=receiver._run_id)
    assert {item["raw_line_number"] for item in events} == set(range(1, 101))
    path.write_bytes(before)
    monkeypatch.setattr(receiver, "_recovered_projection", project)
    assert receiver.replay_pending_events()["events_projected"] == 5
    assert receiver.replay_pending_events()["events_projected"] == 0


def test_gzip_inflation_stops_at_registered_size_plus_one(registered_gzip_for_replay, monkeypatch):
    receiver, repository, _, row = registered_gzip_for_replay
    repository.upsert_raw_file({**row, "size_bytes": 3})
    requests = []
    read = gzip.GzipFile.read

    def measured(self, size=-1):
        requests.append(size)
        return read(self, size)

    monkeypatch.setattr(gzip.GzipFile, "read", measured)
    with pytest.raises(ValueError, match="does not match raw file"):
        receiver.replay_pending_events()
    assert requests == [4]
    assert repository.get_raw_file(row["file_id"])["parse_status"] == "PENDING_RECOVERY"
    assert repository.list_wmesh_events(run_id=receiver._run_id) == []


@pytest.mark.parametrize("format_valid", [True, False])
def test_unverified_gzip_never_publishes_even_the_first_batch(registered_gzip_for_replay, format_valid):
    receiver, repository, path, row = registered_gzip_for_replay
    if format_valid:
        with gzip.open(path, "rb") as source:
            payload = source.read()
        replacement = payload.replace(b"0200-0000-", b"0700-0000-")
        assert len(replacement) == row["size_bytes"]
        path.write_bytes(gzip.compress(replacement, mtime=0))
    else:
        path.write_bytes(b"fixture invalid GZIP format")
    with pytest.raises((ValueError, gzip.BadGzipFile)):
        receiver.replay_pending_events()
    assert repository.get_raw_file(row["file_id"])["parse_status"] == "PENDING_RECOVERY"
    assert repository.list_wmesh_events(run_id=receiver._run_id) == []
