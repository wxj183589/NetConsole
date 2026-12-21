from __future__ import annotations

from contextlib import closing, contextmanager
import base64
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from time import monotonic, sleep

import pytest

from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogIngress,
    IntegerSyslogIngressState,
    IntegerSyslogTransport,
)
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogRuntimeSession
from netconsole.storage import v2_integer_syslog_test_receipt as receipt_storage
from netconsole.storage.v2_integer_syslog_test_receipt import IntegerSyslogTestReceiptStore

SITE_ID = 17
RUN_ID = 23
SESSION_ID = 101
RAW_STREAM_ID = 202


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def paths(tmp_path: Path):
    raw = tmp_path / "integer-syslog.raw"
    raw.touch()
    index = tmp_path / "integer-syslog.sqlite3"
    with closing(sqlite3.connect(index, check_same_thread=False)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    return raw, index


@contextmanager
def _open_store(paths):
    raw_path, index_path = paths
    with raw_path.open("r+b", buffering=0) as raw, closing(
        sqlite3.connect(index_path, check_same_thread=False)
    ) as db:
        db.execute("PRAGMA synchronous=FULL")
        yield IntegerSyslogTestReceiptStore(
            raw,
            db,
            site_id=SITE_ID,
            run_id=RUN_ID,
            session_id=SESSION_ID,
            raw_stream_id=RAW_STREAM_ID,
        ), db


def _wait_for(predicate, timeout: float = 3.0) -> None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.01)
    assert predicate()


def _new_ingress(store, published, events=None, projector=None):
    def publish(envelope, receipt):
        if projector is not None:
            projector(envelope, receipt)
        published.append((envelope, receipt))
        if events is not None:
            events.append("publish")

    return IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=store,
        publish=publish,
    )


def _send_udp(address, payload: bytes) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        assert sender.sendto(payload, address) == len(payload)


def _send_tcp(address, payload: bytes, *, octet_counted: bool) -> None:
    with socket.create_connection(address, timeout=2) as client:
        if octet_counted:
            client.sendall(str(len(payload)).encode() + b" " + payload)
        else:
            client.sendall(payload + b"\r\n")


def _free_high_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    assert port >= 1024
    return port


def test_runtime_session_owns_loopback_lifecycle_and_reads_back_d7_facts(paths):
    first = b"<189>1 2026-12-21T08:01:02Z runtime-host daemon 101 ID47 - first\x00"
    second = b"<190>1 2026-12-21T08:01:03Z runtime-host daemon 102 ID48 - second\r\n"
    with _open_store(paths) as (store, db):
        session = IntegerSyslogRuntimeSession(site_id=SITE_ID, run_id=RUN_ID, durable=store)
        address = session.start(port=_free_high_port())
        assert address == session.udp_address == session.tcp_address
        _send_udp(address, first)
        _wait_for(lambda: len(session.readback()) == 1)
        assert session.stop()

        reopened = session.reopen(port=_free_high_port())
        assert reopened[0] == "127.0.0.1"
        _send_tcp(reopened, second, octet_counted=True)
        _wait_for(lambda: len(session.readback()) == 2)
        assert session.stop()

        facts = session.readback()
        assert [fact["sequence"] for fact in facts] == [1, 2]
        assert [fact["message"] for fact in facts] == ["first", "second"]
        assert all(
            (fact["site_id"], fact["run_id"], fact["session_id"], fact["raw_stream_id"])
            == (SITE_ID, RUN_ID, SESSION_ID, RAW_STREAM_ID)
            for fact in facts
        )
        assert [fact["source_ip"] for fact in facts] == ["127.0.0.1", "127.0.0.1"]
        assert [fact["transport"] for fact in facts] == ["UDP", "TCP"]
        assert [fact["raw_sha256"] for fact in facts] == [
            hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest()
        ]
        assert paths[0].read_bytes() == first + second
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_receipt").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone() == (2,)


def test_dual_listener_uses_actual_integer_raw_receipts_after_fsync(paths, monkeypatch):
    published = []
    events: list[str] = []
    actual_append = receipt_storage.append_durable_raw

    def append_and_mark(*args, **kwargs):
        actual_append(*args, **kwargs)
        events.append("Raw fsync")

    monkeypatch.setattr(receipt_storage, "append_durable_raw", append_and_mark)
    with _open_store(paths) as (store, db):
        db.set_trace_callback(
            lambda statement: events.append("receipt insert")
            if statement.startswith("INSERT INTO integer_syslog_receipt")
            else events.append("WAL commit")
            if statement == "COMMIT"
            else None
        )
        ingress = _new_ingress(store, published, events)
        first = b"\x00<189>integer UDP raw\xff"
        second = b"<190>integer TCP octet\r\n"
        third = b"<191>integer TCP line\x80"
        address = ingress.start()
        assert ingress.state is IntegerSyslogIngressState.RUNNING
        assert ingress.udp_address == address == ingress.tcp_address
        events.clear()
        _send_udp(address, first)
        _wait_for(lambda: len(published) == 1)
        assert events == ["Raw fsync", "receipt insert", "WAL commit", "publish"]
        events.clear()
        _send_tcp(address, second, octet_counted=True)
        _wait_for(lambda: len(published) == 2)
        assert events == ["Raw fsync", "receipt insert", "WAL commit", "publish"]
        events.clear()
        _send_tcp(address, third, octet_counted=False)
        _wait_for(lambda: len(published) == 3)
        assert events == ["Raw fsync", "receipt insert", "WAL commit", "publish"]
        assert ingress.stop()

        rows = db.execute(
            "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, "
            "source_ip, source_port, transport, received_ns "
            "FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall()
        assert [row[0] for row in rows] == [1, 2, 3]
        assert [row[1] for row in rows] == [0, len(first), len(first) + len(second)]
        assert [row[2] for row in rows] == [len(first), len(second), len(third)]
        assert [row[3] for row in rows] == [hashlib.sha256(item).hexdigest() for item in (first, second, third)]
        assert all(row[4:8] == (SITE_ID, RUN_ID, SESSION_ID, RAW_STREAM_ID) for row in rows)
        assert all(row[8] == "127.0.0.1" and row[9] > 0 for row in rows)
        assert [row[10] for row in rows] == ["UDP", "TCP", "TCP"]
        assert all(type(row[11]) is int and row[11] > 0 for row in rows)
        assert db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall() == [("integer_syslog_fact",), ("integer_syslog_receipt",), ("integer_syslog_segment",)]
    assert paths[0].read_bytes() == first + second + third
    assert [item[0].payload for item in published] == [first, second, third]
    assert [item[0].transport for item in published] == [
        IntegerSyslogTransport.UDP,
        IntegerSyslogTransport.TCP,
        IntegerSyslogTransport.TCP,
    ]


def test_native_raw_receipt_precedes_sanctioned_parser_and_facts_projection(paths, monkeypatch):
    published = []
    events: list[str] = []
    actual_payload_fields = receipt_storage._payload_fields

    def observe_parser(payload):
        events.append("parse")
        return actual_payload_fields(payload)

    monkeypatch.setattr(receipt_storage, "_payload_fields", observe_parser)
    with _open_store(paths) as (store, db):
        actual_append = receipt_storage.append_durable_raw

        def append_and_mark(*args, **kwargs):
            actual_append(*args, **kwargs)
            events.append("Raw fsync")

        monkeypatch.setattr(receipt_storage, "append_durable_raw", append_and_mark)
        db.set_trace_callback(
            lambda statement: events.append("receipt insert")
            if statement.startswith("INSERT INTO integer_syslog_receipt")
            else events.append("fact insert")
            if statement.startswith("INSERT INTO integer_syslog_fact")
            else events.append("WAL commit")
            if statement == "COMMIT"
            else None
        )
        ingress = _new_ingress(store, published, events, store.project)
        payload = b"<34>1 2026-02-11T05:42:31.125-03:00 fixture-host daemon 111 ID47 - native fact\r\n\x00"
        address = ingress.start()
        events.clear()
        _send_udp(address, payload)
        _wait_for(lambda: len(published) == 1)
        assert ingress.stop()

        assert events == [
            "Raw fsync", "receipt insert", "WAL commit", "parse", "fact insert", "WAL commit", "publish",
        ], events
        row = db.execute(
            "SELECT raw_sha256, parser, version, fact_json FROM integer_syslog_fact WHERE sequence=1"
        ).fetchone()
        assert row[:3] == (hashlib.sha256(payload).hexdigest(), "ground.syslog.event.v1", "v1")
        fact = json.loads(row[3])
        assert fact["message"] == "native fact"
        assert fact["reported_hostname"] == "fixture-host"
        assert fact["reported_app_name"] == "daemon"
        assert fact["transport"] == "UDP"
        assert fact["sequence"] == 1
    assert paths[0].read_bytes() == payload


def test_facts_replay_reads_committed_raw_and_is_idempotent_after_reopen(paths):
    payload = b"<35>1 2026-02-11T05:42:31.125-03:00 replay-host daemon 111 ID47 - replay fact"
    with _open_store(paths) as (store, _):
        published = []
        ingress = _new_ingress(store, published)
        address = ingress.start()
        _send_tcp(address, payload, octet_counted=True)
        _wait_for(lambda: len(published) == 1)
        assert ingress.stop()
        assert store._index.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone() == (0,)

    raw_before = paths[0].read_bytes()
    with _open_store(paths) as (store, db):
        assert store.replay_facts() == 1
        first = db.execute(
            "SELECT raw_sha256, parser, version, fact_json FROM integer_syslog_fact WHERE sequence=1"
        ).fetchone()
        assert json.loads(first[3])["message"] == "replay fact"
        assert store.replay_facts() == 0
        assert db.execute(
            "SELECT raw_sha256, parser, version, fact_json FROM integer_syslog_fact WHERE sequence=1"
        ).fetchone() == first
    assert paths[0].read_bytes() == raw_before


def test_parser_rejection_keeps_confirmed_raw_without_fact(paths):
    published = []
    payload = b"\xff\x00\r\n"
    with _open_store(paths) as (store, db):
        ingress = _new_ingress(store, published, projector=store.project)
        address = ingress.start()
        _send_udp(address, payload)
        _wait_for(lambda: ingress.state is IntegerSyslogIngressState.UNAVAILABLE)
        assert ingress.stop()
        assert published == []
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_receipt").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone() == (0,)
    assert paths[0].read_bytes() == payload


def test_fsync_failure_never_publishes_or_confirms_integer_syslog_raw(paths, monkeypatch):
    published = []
    with _open_store(paths) as (store, _):
        ingress = _new_ingress(store, published)
        first = b"<189>confirmed before failure"
        second = b"<190>tail must remain unconfirmed"
        address = ingress.start()
        _send_udp(address, first)
        _wait_for(lambda: len(published) == 1)

        def fail_sync(_fd):
            raise OSError("TEST fsync failure")

        with monkeypatch.context() as patch:
            patch.setattr(receipt_storage.os, "fsync", fail_sync)
            _send_udp(address, second)
            _wait_for(lambda: ingress.state is IntegerSyslogIngressState.UNAVAILABLE)
        assert ingress.stop()
        assert len(published) == 1
        assert store._index.execute("SELECT sequence FROM integer_syslog_receipt").fetchall() == [(1,)]
        assert paths[0].read_bytes() == first + second

    with pytest.raises(ValueError, match="unconfirmed integer Syslog Raw tail"):
        with _open_store(paths) as (store, _):
            _new_ingress(store, [])


_CHILD = r'''
import base64
import os
import sqlite3
import sys
from pathlib import Path
from threading import Event

sys.path.insert(0, str(Path.cwd() / "src"))
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogIngress
from netconsole.storage.v2_integer_syslog_test_receipt import IntegerSyslogTestReceiptStore

raw_path, index_path, port, *encoded = sys.argv[1:]
action = encoded.pop(0)
payloads = [base64.b64decode(item) for item in encoded]

def corruption(path):
    with Path(path).open("r+b", buffering=0) as raw:
        raw.seek(0)
        original = raw.read(1)
        if not original:
            raise RuntimeError("TEST corruption requires a committed Raw byte")
        raw.seek(0)
        raw.write(bytes((original[0] ^ 0xFF,)))
        raw.flush()
        os.fsync(raw.fileno())

if action == "corruption":
    corruption(raw_path)
    print("CORRUPTED", flush=True)
    sys.exit(0)

with Path(raw_path).open("r+b", buffering=0) as raw, sqlite3.connect(index_path, check_same_thread=False) as db:
    db.execute("PRAGMA synchronous=FULL")
    try:
        store = IntegerSyslogTestReceiptStore(
            raw, db, site_id=17, run_id=23, session_id=101, raw_stream_id=202,
        )
    except ValueError:
        if action == "resume":
            print("REFUSED", flush=True)
            sys.exit(0)
        raise
    done = Event()
    ingress = IntegerSyslogIngress(
        site_id=17, run_id=23, durable=store,
        publish=lambda *_: done.set(),
    )
    ingress.start(port=int(port))
    print("READY", flush=True)
    if not done.wait(5):
        os._exit(2)
    ingress.stop()
os._exit(0)
'''


def _run_process_phase(
    paths, port: int, payload: bytes, transport: str | None, *,
    action: str = "append", expected: str = "READY",
) -> None:
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CHILD,
            str(paths[0]),
            str(paths[1]),
            str(port),
            action,
            base64.b64encode(payload).decode("ascii"),
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        ready = process.stdout.readline().strip()
        if ready == "READY":
            if transport == "UDP":
                _send_udp(("127.0.0.1", port), payload)
            elif transport == "TCP":
                _send_tcp(("127.0.0.1", port), payload, octet_counted=True)
        assert process.wait(timeout=8) == 0, process.stderr.read()
        assert ready == expected, process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


def test_integer_raw_receipts_continue_across_real_process_restart(paths):
    first = b"<189>before process restart\x00"
    second = b"<190>before restart over TCP\xff"
    third = b"<191>after process restart"
    fourth = b"<192>after restart over TCP\r\n"
    port = _free_high_port()
    _run_process_phase(paths, port, first, "UDP")
    _run_process_phase(paths, port, second, "TCP")
    _run_process_phase(paths, port, third, "UDP")
    _run_process_phase(paths, port, fourth, "TCP")

    with _open_store(paths) as (store, db):
        admission = store.admit(site_id=SITE_ID, run_id=RUN_ID)
        assert admission is not None
        assert store.next_sequence(admission) == 5
        rows = db.execute(
            "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, transport "
            "FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall()
        assert [row[0] for row in rows] == [1, 2, 3, 4]
        assert [row[1] for row in rows] == [0, len(first), len(first) + len(second), len(first) + len(second) + len(third)]
        assert [row[2] for row in rows] == [len(item) for item in (first, second, third, fourth)]
        assert [row[3] for row in rows] == [hashlib.sha256(item).hexdigest() for item in (first, second, third, fourth)]
        assert all(row[4:8] == (SITE_ID, RUN_ID, SESSION_ID, RAW_STREAM_ID) for row in rows)
        assert [row[8] for row in rows] == ["UDP", "TCP", "UDP", "TCP"]
    assert paths[0].read_bytes() == first + second + third + fourth


def test_real_subprocess_same_size_raw_corruption_refuses_resume_without_mutation(paths):
    first = b"<189>committed bytes before corruption"
    second = b"<190>must never be admitted after corruption"
    port = _free_high_port()
    _run_process_phase(paths, port, first, "UDP")

    committed = paths[0].read_bytes()
    with closing(sqlite3.connect(paths[1])) as db:
        before_rows = db.execute(
            "SELECT sequence, offset, size, digest FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall()

    _run_process_phase(paths, port, b"", None, action="corruption", expected="CORRUPTED")
    corrupted = paths[0].read_bytes()
    assert len(corrupted) == len(committed)
    assert corrupted != committed

    _run_process_phase(paths, port, second, "UDP", action="resume", expected="REFUSED")
    assert paths[0].read_bytes() == corrupted
    with closing(sqlite3.connect(paths[1])) as db:
        assert db.execute(
            "SELECT sequence, offset, size, digest FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall() == before_rows
