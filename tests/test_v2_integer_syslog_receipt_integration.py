from __future__ import annotations

from contextlib import closing, contextmanager, ExitStack
import base64
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import socket
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
    IntegerSyslogIngressState,
    IntegerSyslogTransport,
)
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogRuntimeSession
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_integer_syslog_test_receipt as receipt_storage
from netconsole.storage.v2_integer_syslog_test_receipt import IntegerSyslogTestReceiptStore
from netconsole.storage import v2_windows_capture_probe as native
from netconsole.storage import v2_windows_integer_syslog_closed as closed

from test_v2_windows_rc_test_preflight import _set_fixture_acl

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


_NATIVE_RUNTIME_CHILD = r'''
import json
import sqlite3
import socket
import sys
from pathlib import Path
from time import monotonic, sleep

sys.path.insert(0, str(Path.cwd() / "src"))
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogRuntimeSession
from netconsole.storage.v2_integer_syslog_test_receipt import IntegerSyslogTestReceiptStore

phase, recovered_phase, raw_path, index_path = sys.argv[1:]
expected_count = int(phase)
recovered_count = int(recovered_phase)
with Path(raw_path).open("r+b", buffering=0) as raw, sqlite3.connect(index_path, check_same_thread=False) as db:
    db.execute("PRAGMA synchronous=FULL")
    store = IntegerSyslogTestReceiptStore(
        raw, db, site_id=17, run_id=23, session_id=101, raw_stream_id=202,
    )
    session = IntegerSyslogRuntimeSession(site_id=17, run_id=23, durable=store)
    address = session.start(port=0)
    assert session.udp_address == session.tcp_address == address
    recovered = session.readback()
    if len(recovered) != recovered_count:
        raise RuntimeError(f"native TEST restart readback expected {recovered_count}, got {len(recovered)}")
    events = []
    persist = store.persist
    project = store.project

    def persist_and_mark(envelope):
        receipt = persist(envelope)
        events.append("Raw durable")
        return receipt

    def project_and_mark(envelope, receipt):
        result = project(envelope, receipt)
        events.append("Facts committed")
        return result

    store.persist = persist_and_mark
    store.project = project_and_mark
    print(json.dumps({
        "state": session.state.value,
        "address": address,
        "tcp_address": session.tcp_address,
        "udp_address": session.udp_address,
        "facts": recovered,
    }, ensure_ascii=False), flush=True)
    last_count = recovered_count
    deadline = monotonic() + 4
    while monotonic() < deadline:
        facts = session.readback()
        if len(facts) > last_count:
            expected_events = ["Raw durable", "Facts committed"] * (len(facts) - recovered_count)
            if events != expected_events:
                raise RuntimeError(f"Raw/Facts order was not durable-first: {events}")
            print(json.dumps({"state": "FACTS", "facts": facts}, ensure_ascii=False), flush=True)
            last_count = len(facts)
        if last_count >= expected_count:
            break
        sleep(0.01)
    facts = session.readback()
    if len(facts) != expected_count:
        raise TimeoutError(f"native TEST facts did not reach {expected_count}")
    if not session.stop(timeout=1.5):
        raise TimeoutError("native TEST runtime did not stop within 1.5 seconds")
    expected_events = ["Raw durable", "Facts committed"] * (expected_count - recovered_count)
    if events != expected_events:
        raise RuntimeError(f"Raw/Facts order was not durable-first: {events}")
    for socket_type in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, socket_type) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(address)
    print(json.dumps({
        "state": session.state.value,
        "facts": facts,
        "events": events,
        "closed": True,
    }, ensure_ascii=False), flush=True)
'''


def _run_native_runtime_phase(
    paths,
    phase: int,
    payloads: tuple[bytes, ...],
    transports: tuple[str, ...],
    *,
    recovered_count: int = 0,
) -> tuple[dict, dict]:
    assert len(payloads) == len(transports)
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _NATIVE_RUNTIME_CHILD,
            str(phase),
            str(recovered_count),
            str(paths[0]),
            str(paths[1]),
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines: Queue[str] = Queue()

    def read_stdout() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)

    reader = Thread(target=read_stdout, daemon=True)
    reader.start()

    def read_message() -> dict:
        try:
            return json.loads(lines.get(timeout=4))
        except Empty as exc:
            error = process.stderr.read() if process.poll() is not None and process.stderr else ""
            raise AssertionError(f"native TEST runtime produced no protocol message: {error}") from exc

    try:
        ready = read_message()
        assert ready["state"] == "RUNNING"
        host, port = ready["address"]
        assert host == "127.0.0.1" and type(port) is int and port >= 1024
        for offset, (payload, transport) in enumerate(zip(payloads, transports), 1):
            if transport == "UDP":
                _send_udp((host, port), payload)
            else:
                _send_tcp((host, port), payload, octet_counted=True)
            progress = read_message()
            assert progress["state"] == "FACTS"
            assert len(progress["facts"]) == recovered_count + offset
        stopped = read_message()
        assert stopped["state"] == "STOPPED"
        assert stopped["events"] == ["Raw durable", "Facts committed"] * len(payloads)
        assert stopped["closed"] is True
        assert process.wait(timeout=3) == 0, process.stderr.read() if process.stderr else ""
        return ready, stopped
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
        reader.join(timeout=1)


def test_native_runtime_session_restarts_same_integer_scope_and_reads_facts(paths):
    """One owned dual listener proves the restricted RuntimeSession boundary end to end."""
    first = b"<189>1 2026-12-21T08:01:02Z runtime-host daemon 101 ID47 - first\x00"
    second = b"<190>1 2026-12-21T08:01:03Z runtime-host daemon 102 ID48 - second\r\n"
    third = b"<191>1 2026-12-21T08:01:04Z runtime-host daemon 103 ID49 - third"

    ready_one, stopped_one = _run_native_runtime_phase(
        paths, 2, (first, second), ("UDP", "TCP")
    )
    assert ready_one["facts"] == []
    assert ready_one["address"] == ready_one["tcp_address"] == ready_one["udp_address"]
    assert stopped_one["facts"][0]["source_ip"] == "127.0.0.1"
    assert [fact["transport"] for fact in stopped_one["facts"]] == ["UDP", "TCP"]
    first_raw = paths[0].read_bytes()
    assert first_raw == first + second

    ready_two, stopped_two = _run_native_runtime_phase(
        paths, 3, (third,), ("UDP",), recovered_count=2
    )
    assert ready_two["facts"] == stopped_one["facts"]
    assert ready_two["address"] == ready_two["tcp_address"] == ready_two["udp_address"]
    assert [fact["transport"] for fact in stopped_two["facts"]] == ["UDP", "TCP", "UDP"]

    with _open_store(paths) as (store, db):
        facts = store.read_facts()
        assert [fact["sequence"] for fact in facts] == [1, 2, 3]
        assert [fact["message"] for fact in facts] == ["first", "second", "third"]
        assert all(
            (fact["site_id"], fact["run_id"], fact["session_id"], fact["raw_stream_id"])
            == (SITE_ID, RUN_ID, SESSION_ID, RAW_STREAM_ID)
            for fact in facts
        )
        assert [fact["raw_sha256"] for fact in facts] == [
            hashlib.sha256(item).hexdigest() for item in (first, second, third)
        ]
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_receipt").fetchone() == (3,)
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone() == (3,)
    assert paths[0].read_bytes() == first_raw + third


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
        assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
        assert ingress.loss_snapshot()["failure_code"] == "DURABILITY_UNCONFIRMED"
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
    with closing(sqlite3.connect(paths[1].as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        before_rows = db.execute(
            "SELECT sequence, offset, size, digest FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall()

    _run_process_phase(paths, port, b"", None, action="corruption", expected="CORRUPTED")
    corrupted = paths[0].read_bytes()
    assert len(corrupted) == len(committed)
    assert corrupted != committed

    _run_process_phase(paths, port, second, "UDP", action="resume", expected="REFUSED")
    assert paths[0].read_bytes() == corrupted
    with closing(sqlite3.connect(paths[1].as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        assert db.execute(
            "SELECT sequence, offset, size, digest FROM integer_syslog_receipt ORDER BY sequence"
        ).fetchall() == before_rows


@pytest.mark.parametrize("first_tcp", (False, True))
@pytest.mark.parametrize("cancel_pending", (False, True))
def test_dual_listener_serializes_admission_through_raw_and_facts(
    paths, monkeypatch, first_tcp, cancel_pending,
):
    first = b"<189>first fixture frame"
    second = b"<190>second fixture frame"
    in_first_persist, second_at_boundary, release_first = Event(), Event(), Event()
    attempts = []
    with _open_store(paths) as (store, db):
        session = IntegerSyslogRuntimeSession(site_id=SITE_ID, run_id=RUN_ID, durable=store)
        durable_persist = store.persist
        handoff = session._ingress.handoff

        def delayed_persist(envelope):
            attempts.append((envelope.sequence, envelope.payload))
            if envelope.payload == first:
                in_first_persist.set()
                if not release_first.wait(8):
                    raise TimeoutError("test did not release first persist")
            return durable_persist(envelope)

        def observe_boundary(payload, source, transport):
            if payload == second:
                second_at_boundary.set()
            return handoff(payload, source, transport)

        monkeypatch.setattr(store, "persist", delayed_persist)
        monkeypatch.setattr(session._ingress, "handoff", observe_boundary)
        address = session.start()
        assert session.udp_address == session.tcp_address == address
        send_first = (lambda payload: _send_tcp(address, payload, octet_counted=True)) if first_tcp else (
            lambda payload: _send_udp(address, payload)
        )
        send_second = (lambda payload: _send_udp(address, payload)) if first_tcp else (
            lambda payload: _send_tcp(address, payload, octet_counted=False)
        )
        try:
            send_first(first)
            assert in_first_persist.wait(4)
            send_second(second)
            assert second_at_boundary.wait(4)
            if cancel_pending:
                # No lifecycle/state mutex is held by the fsync path. The first
                # accepted frame has not returned, so a timed stop cannot claim drain.
                assert session.stop(timeout=0.05) is False
                assert session.state is IntegerSyslogIngressState.UNAVAILABLE
                assert session.loss_snapshot()["failure_code"] == "DRAIN_UNCONFIRMED"
                with pytest.raises(RuntimeError, match="ingress is already running"):
                    session.start()
            assert attempts == [(1, first)]
            assert db.execute("SELECT COUNT(*) FROM integer_syslog_receipt").fetchone() == (0,)
        finally:
            release_first.set()
            try:
                expected = 1 if cancel_pending else 2
                if not cancel_pending:
                    _wait_for(lambda: len(session.readback()) == expected)
            finally:
                assert session.stop(timeout=4)
        facts = session.readback()
        assert len(facts) == expected
        loss = session.loss_snapshot()
        assert loss["rejected_before_admission"] == int(cancel_pending)
        assert loss["capacity_rejections"] == 0
        # All workers have exited. The stop clears only the temporary drain error.
        assert session.state is IntegerSyslogIngressState.STOPPED
        assert "failure_code" not in loss
        rows = db.execute(
            "SELECT r.sequence, r.offset, r.size, r.digest, r.transport, f.raw_sha256 "
            "FROM integer_syslog_receipt r JOIN integer_syslog_fact f USING(sequence) ORDER BY r.sequence"
        ).fetchall()
        assert len(rows) == expected
        frames = (first, second)[:expected]
        transports = (("TCP", "UDP") if first_tcp else ("UDP", "TCP"))[:expected]
        for index, (payload, protocol) in enumerate(zip(frames, transports, strict=True)):
            digest = hashlib.sha256(payload).hexdigest()
            assert rows[index] == (index + 1, sum(map(len, frames[:index])), len(payload), digest, protocol, digest)
    assert paths[0].read_bytes() == b"".join(frames)
    with _open_store(paths) as (closed, _db):
        assert closed.read_facts() == facts
        assert closed.replay_facts() == 0


def test_publication_failure_survives_physical_drain_and_retains_receipted_raw(paths, monkeypatch):
    payload = b"<189>confirmed before publication failure"
    with _open_store(paths) as (store, db):
        def fail_projection(_envelope, _receipt):
            raise OSError("TEST projection failure")

        monkeypatch.setattr(store, "project", fail_projection)
        session = IntegerSyslogRuntimeSession(site_id=SITE_ID, run_id=RUN_ID, durable=store)
        address = session.start()
        try:
            _send_udp(address, payload)
            _wait_for(lambda: session.state is IntegerSyslogIngressState.UNAVAILABLE)
        finally:
            assert session.stop()
        assert session.state is IntegerSyslogIngressState.UNAVAILABLE
        assert session.loss_snapshot()["failure_code"] == "PUBLICATION_FAILED"
        assert db.execute("SELECT sequence FROM integer_syslog_receipt").fetchall() == [(1,)]
        assert session.readback() == ()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(address)
    assert paths[0].read_bytes() == payload
    with _open_store(paths) as (recovered, _db):
        assert recovered.replay_facts() == 1
        assert recovered.read_facts()[0]["raw_sha256"] == hashlib.sha256(payload).hexdigest()


def test_configured_syslog_rebind_preserves_one_raw_and_facts_stream(paths):
    first, second = b"<189>fixture TCP", b"<190>fixture UDP"
    with _open_store(paths) as (store, db):
        session = IntegerSyslogRuntimeSession(site_id=SITE_ID, run_id=RUN_ID, durable=store)
        first_port = _free_high_port()
        tcp_only = SyslogListenerConfig("127.0.0.1", first_port, tcp_enabled=True, udp_enabled=False)
        address = session.reconfigure(tcp_only)
        try:
            assert session.tcp_address == address == ("127.0.0.1", first_port)
            assert session.udp_address is None
            with pytest.raises(ValueError, match="127.0.0.1 and a high port"):
                session.reconfigure(SyslogListenerConfig())
            assert session.address == address
            _send_tcp(address, first, octet_counted=True)
            _wait_for(lambda: len(session.readback()) == 1)
            second_port = _free_high_port()
            udp_only = SyslogListenerConfig("127.0.0.1", second_port, tcp_enabled=False, udp_enabled=True)
            address = session.reconfigure(udp_only)
            assert session.udp_address == address == ("127.0.0.1", second_port)
            assert session.tcp_address is None
            _send_udp(address, second)
            _wait_for(lambda: len(session.readback()) == 2)
            assert db.execute(
                "SELECT sequence FROM integer_syslog_receipt ORDER BY sequence"
            ).fetchall() == [(1,), (2,)]
        finally:
            assert session.stop(timeout=4)
    assert paths[0].read_bytes().endswith(second)
    with _open_store(paths) as (store, _):
        assert store.replay_facts() == 0
        assert len(store.read_facts()) == 2


# Closed-pair fixtures share this file's explicitly classified TEST SQLite boundary.
_CLOSED_SCOPE = "a" * 64
_CLOSED_IDS = (17, 23, 101, 202)
_CLOSED_PAYLOADS = (b"<189>synthetic UDP", b"<190>synthetic TCP")


def _fill(raw, db):
    owner = IntegerSyslogTestReceiptStore(
        raw, db, site_id=_CLOSED_IDS[0], run_id=_CLOSED_IDS[1], session_id=_CLOSED_IDS[2], raw_stream_id=_CLOSED_IDS[3],
    )
    for i, (payload, protocol) in enumerate(zip(_CLOSED_PAYLOADS, IntegerSyslogTransport, strict=True), 1):
        envelope = IntegerSyslogEnvelope(*_CLOSED_IDS, i, payload, "127.0.0.1", 55001, protocol, 50 + i)
        assert owner.project(envelope, owner.persist(envelope))


def _pin(identities, raw, index):
    return closed.ClosedWindowsIntegerSyslogPin(
        *identities, hashlib.sha256(raw.read_bytes()).hexdigest(),
        hashlib.sha256(index.read_bytes()).hexdigest(), *_CLOSED_IDS, len(_CLOSED_PAYLOADS),
    )


@pytest.fixture
def fixture_pair(tmp_path, monkeypatch):
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(key, value)
    raw, index = tmp_path / "1.raw", tmp_path / "receipts.sqlite3"
    with raw.open("x+b", buffering=0) as f, closing(sqlite3.connect(index)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        _fill(f, db)
    return raw, index


def test_closed_integer_replays_whole_pair_without_writer_constructor(fixture_pair, monkeypatch):
    raw, index = fixture_pair
    identities = (native.WindowsCaptureProbe(1, b"s" * 16, b"r" * 16),
                  native.WindowsCaptureProbe(1, b"s" * 16, b"i" * 16))
    pin = _pin(identities, raw, index)
    before = raw.read_bytes(), index.read_bytes()

    @contextmanager
    def read_only(root, scope, *, syslog_identity, expected_sha256):
        assert root == raw.parent and scope == _CLOSED_SCOPE
        assert syslog_identity == identities
        assert expected_sha256 == (pin.raw_sha256, pin.index_sha256)
        with native._connect_closed_receipt_index(index, syslog=True) as db:
            yield raw.read_bytes(), db, expected_sha256

    monkeypatch.setattr(closed, "_open_private_windows_test_closed_receipt_view", read_only)
    monkeypatch.setattr(IntegerSyslogTestReceiptStore, "__init__", lambda *_a, **_k: pytest.fail("writer constructed"))
    assert closed.verify_closed_windows_integer_syslog(raw.parent, _CLOSED_SCOPE, pin) == closed.VerifiedWindowsIntegerSyslog(
        *_CLOSED_IDS, 2, pin.raw_sha256, pin.index_sha256,
    )
    with pytest.raises(ValueError, match="scope mismatch"):
        closed.verify_closed_windows_integer_syslog(raw.parent, _CLOSED_SCOPE, replace(pin, run_id=24))
    with pytest.raises(ValueError, match="count mismatch"):
        closed.verify_closed_windows_integer_syslog(raw.parent, _CLOSED_SCOPE, replace(pin, count=1))
    assert (raw.read_bytes(), index.read_bytes()) == before


@pytest.mark.parametrize(
    ("corruption", "message"),
    [
        ("UPDATE integer_syslog_fact SET fact_json='{}' WHERE sequence=2", "Facts differ"),
        ("DELETE FROM integer_syslog_fact WHERE sequence=2", "incomplete"),
        ("CREATE TABLE unwanted(x INTEGER)", "schema mismatch"),
    ],
)
def test_closed_integer_rejects_inconsistent_content_even_with_matching_file_hashes(
    fixture_pair, corruption, message,
):
    raw, index = fixture_pair
    with closing(sqlite3.connect(index)) as db, db:
        db.execute(corruption)
    identities = (native.WindowsCaptureProbe(1, b"s" * 16, b"r" * 16),
                  native.WindowsCaptureProbe(1, b"s" * 16, b"i" * 16))
    pin = _pin(identities, raw, index)
    with native._connect_closed_receipt_index(index, syslog=True) as db:
        with pytest.raises(ValueError, match=message):
            closed._verify_closed_contents(raw.read_bytes(), db, pin)


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows NTFS ownership")
def test_native_closed_pair_requires_exact_ids_hashes_and_no_live_writer_or_sidecars(tmp_path, monkeypatch):
    workspace = tmp_path.resolve(strict=True)
    monkeypatch.setattr(native, "repository_workspace_root", lambda: workspace)
    run = workspace / "test-data" / "NetConsole" / "_runs" / "syslog-closed" / "fixture"
    run.mkdir(parents=True)
    _set_fixture_acl(workspace, run)
    active, root = run / "active", run / "v2-capture"
    active.mkdir()
    stream = root / _CLOSED_SCOPE
    stream.mkdir(parents=True)
    for key, value in {
        "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test", "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(key, value)
    raw, index = stream / "1.raw", stream / "receipts.sqlite3"
    raw.touch(exist_ok=False)
    with closing(sqlite3.connect(index)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("CREATE TABLE preparation_only (id INTEGER)")
        db.execute("DROP TABLE preparation_only")
        db.commit()
    with ExitStack() as held:
        identities = tuple(
            held.enter_context(native.probe_private_windows_capture(root, _CLOSED_SCOPE, leaf=leaf))
            for leaf in (raw.name, index.name)
        )
    with (
        native.open_private_windows_test_raw(root, _CLOSED_SCOPE) as f,
        native.open_private_windows_test_receipt_index(root, _CLOSED_SCOPE) as db,
    ):
        _fill(f, db)
    pin = _pin(identities, raw, index)
    before = raw.read_bytes(), index.read_bytes()
    with native.open_private_windows_test_raw(root, _CLOSED_SCOPE):
        with pytest.raises(OSError) as caught:
            closed.verify_closed_windows_integer_syslog(root, _CLOSED_SCOPE, pin)
        assert caught.value.winerror == 32
    assert closed.verify_closed_windows_integer_syslog(root, _CLOSED_SCOPE, pin).count == 2
    wrong = replace(pin.receipt_index, leaf_id=b"z" * 16)
    with pytest.raises(ValueError, match="file identity changed"):
        closed.verify_closed_windows_integer_syslog(root, _CLOSED_SCOPE, replace(pin, receipt_index=wrong))
    with pytest.raises(ValueError, match="content pin mismatch"):
        closed.verify_closed_windows_integer_syslog(root, _CLOSED_SCOPE, replace(pin, raw_sha256="a" * 64))
    sidecar = index.with_suffix(".sqlite3-wal")
    sidecar.touch(exist_ok=False)
    with pytest.raises(ValueError, match="without sidecars"):
        closed.verify_closed_windows_integer_syslog(root, _CLOSED_SCOPE, pin)
    assert (raw.read_bytes(), index.read_bytes()) == before
    with native.open_private_windows_test_raw(root, _CLOSED_SCOPE):  # No leaked read handle.
        pass
