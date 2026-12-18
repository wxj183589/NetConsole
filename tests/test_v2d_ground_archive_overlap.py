"""T03 slice: C03 STANDARD preparation and real legacy archive in one TEST app."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from statistics import median
from threading import Event
from time import monotonic, perf_counter_ns, sleep
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring, StandardPorts
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    StreamKey,
    TargetRole,
    immutable_metadata_digest,
)
from netconsole.core.v2_projection_dispatch import Ticket
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.ground_unattended import history_v2_archive as archive
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from tests.test_history_v2_archive import _archive_fixture
from tests.test_v2c_product_ground_wiring import API, uid

ARCHIVE = API + "/history-v2/archive"
SITE = DEFAULT_SITE
SIZE = 8

PARAMS = [
    ("expected_site_id", SITE), ("mr_id", "mr-1"), ("resolution", "raw"), ("limit", "100"),
    ("start_time", "2026-11-20T17:00:00+08:00"), ("end_time", "2026-11-20T17:02:00+08:00"),
    ("metric", "ping_rtt"), ("metric", "mr_online"), ("metric", "mesh_state"),
    ("archive_clock_evidence", "true"),
]

START = {"mode": "STANDARD", "expected_site_id": SITE, "isolated_v2": True}


def _populate_archive(connection: sqlite3.Connection) -> None:
    for table in (
        "train_endpoints", "ping_summaries", "ac_snapshots", "wmesh_events", "events",
    ):
        connection.execute(f"UPDATE ground_unattended_{table} SET site_id=?", (SITE,))
    # Long historical range scans use actual SQLite sorting / aggregation, not a
    # patched query or fabricated exception. Use unremarkable synthetic times.
    connection.execute(
        """
        WITH RECURSIVE rows(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM rows WHERE n<50000)
        INSERT INTO ground_unattended_ping_summaries
        SELECT n+10,?, 'ap_segment',
               strftime('%Y-%m-%dT%H:%M:%SZ','2026-11-18','+'||(n-1)||' seconds'),
               strftime('%Y-%m-%dT%H:%M:%SZ','2026-11-18','+'||n||' seconds'),
               '192.0.2.50', 'T01', 'mr-1', 2, 2, 0, 0, 2.5, 3.0, 3.5
        FROM rows
        """,
        (SITE,),
    )
    connection.execute(
        """
        WITH RECURSIVE rows(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM rows WHERE n<40000)
        INSERT INTO ground_unattended_wmesh_events
        SELECT n+10,?,
               strftime('%Y-%m-%dT%H:%M:%SZ','2026-11-19','+'||n||' seconds'),
               'MESH_LINKUP','mr-1','synthetic-archive',n
        FROM rows
        """,
        (SITE,),
    )
    connection.execute(
        """
        INSERT INTO ground_unattended_wmesh_events VALUES
        (2, ?, '2026-11-20T17:00:46+08:00', 'MESH_UNRECOGNIZED', 'mr-1', 'fixture', 2),
        (3, ?, '2026-11-20T17:00:47+08:00', 'GAP', 'mr-1', '', NULL)
        """,
        (SITE, SITE),
    )


async def _archive_asgi(app, disconnect: Event) -> list[dict]:
    """Emit a real ASGI disconnect while the same FastAPI lifespan is open."""
    first = True
    messages: list[dict] = []

    async def receive() -> dict:
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": b"", "more_body": False}
        # No socket or independent server: only drive the client's transport.
        await asyncio.wait_for(asyncio.to_thread(disconnect.wait, 8), timeout=9)
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        messages.append(message)

    await app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": ARCHIVE, "raw_path": ARCHIVE.encode(),
        "query_string": urlencode(PARAMS).encode(), "root_path": "",
        "server": ("testserver", 80), "client": ("testclient", 50000),
        "headers": [(b"host", b"testserver")], "state": {},
    }, receive, send)
    return messages


@pytest.fixture
def test_root():
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "d25-t03-overlap"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as workspace:
        yield Path(workspace).resolve()


@pytest.mark.skipif(os.name != "posix", reason="the actual C03 TEST capture port is POSIX-only")
@pytest.mark.parametrize("interrupt", ["archive_range", "mesh_table_range"])
def test_same_product_standard_and_history_overlap_cancel_without_poison(
    test_root: Path, monkeypatch: pytest.MonkeyPatch, interrupt: str,
) -> None:
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in (
        "NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE",
        "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_DEV_REAL_DATA",
    ):
        monkeypatch.delenv(key, raising=False)
    active = test_root / "active"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    shadow = Shadow(test_root / "v2-shadow", uid(101))
    shadow.create()
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    history = _archive_fixture(test_root / "immutable", seed=_populate_archive)
    archive_db = history / "index.sqlite"
    archive_db.chmod(0o444)
    archive_hash = sha256(archive_db.read_bytes()).hexdigest()
    monkeypatch.setenv(archive.ARCHIVE_ROOT_ENV, str(history))

    archive_executing = Event()
    archive_closed = Event()
    disconnect = Event()
    hold_parser = Event()
    release_parser = Event()
    persisted_all = Event()
    interrupted_after: list[int] = []
    sinks: list[FileReceiptSink] = []
    receipts: list[list[float]] = []
    failures: list[tuple[Ticket, str]] = []
    samples = tuple(
        (f"simulated-{i}", Capture(
            f'{{"resp":{{"host":"192.0.2.9","seq":{i},"rtt":2.5}}}}\r\n'.encode(),
            CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY,
        ))
        for i in range(1, SIZE + 1)
    )
    which_sql = (
        "ORDER BY julianday(bucket_start) ASC LIMIT 1"
        if interrupt == "archive_range" else "SELECT MIN(event_time), MAX(event_time)"
    )
    original_connection = archive.GroundArchiveHistoryV2Service._connection

    @contextmanager
    def audit_archive_connection(self, should_cancel=None):
        intercepted = False
        connection = None
        try:
            with original_connection(self, should_cancel) as connection:
                tracked_sql = False
                operations = 0

                def trace(sql):
                    nonlocal tracked_sql
                    tracked_sql = which_sql in sql and not archive_executing.is_set()

                def progress():
                    nonlocal intercepted, operations
                    if tracked_sql:
                        operations += 1000
                        if operations >= 12_000 and not intercepted:
                            intercepted = True
                            archive_executing.set()
                            deadline = monotonic() + 7
                            while not should_cancel() and monotonic() < deadline:
                                sleep(0.002)
                            if should_cancel():
                                interrupted_after.append(operations)
                    return int(should_cancel())

                if should_cancel is not None:
                    connection.set_trace_callback(trace)
                    connection.set_progress_handler(progress, 1000)
                yield connection
        finally:
            if intercepted and connection is not None:
                # Inspect the actual connection on its owning thread, not a mock.
                with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                    connection.execute("SELECT 1")
                archive_closed.set()

    monkeypatch.setattr(archive.GroundArchiveHistoryV2Service, "_connection", audit_archive_connection)

    original_commit = FileReceiptSink.commit

    def timed_commit(sink, item):
        mark = perf_counter_ns()
        receipt = original_commit(sink, item)
        index = sinks.index(sink)
        receipts[index].append((perf_counter_ns() - mark) / 1_000_000)
        if index == 1 and item.key.sequence == SIZE:
            persisted_all.set()
        return receipt

    monkeypatch.setattr(FileReceiptSink, "commit", timed_commit)

    def standard_ports() -> StandardPorts:
        generation = len(sinks)
        stream = StreamKey(shadow.site, uid(102), uid(103), uid(110 + generation))
        sink = FileReceiptSink(test_root / "v2-capture", stream)
        sinks.append(sink)
        receipts.append([])

        def parse(item):
            if generation == 1 and item.key.sequence == 1:
                hold_parser.set()
                assert release_parser.wait(4)
            return parse_fping_v5_json_line(
                item.capture.payload.decode(), datetime.fromtimestamp(item.host_received_ns / 1e9, UTC).isoformat(), 100,
            )

        def project(ticket, sample):
            item = sink.replay(ticket.observation).received
            shadow.record(ObservationEnvelope(
                ticket.observation, ticket.raw, item.capture.format, "t03.standard-synthetic",
                item.capture.role, immutable_metadata_digest({"selector": item.selector}),
            ))
            shadow.fact(ticket.observation, FactKind.STATE, uid(104), "t03.isolated.fping.v1",
                        {"sample_ok": sample.ok, "rtt_ms": sample.rtt_ms})

        return StandardPorts(
            sink, samples, "fixture.fping", "v1", parse,
            lambda ticket: shadow.find_fact(ticket.observation, FactKind.STATE, uid(104), "t03.isolated.fping.v1") is not None,
            project, lambda ticket, reason: failures.append((ticket, reason)),
        )

    wiring = GroundV2Wiring(SITE, shadow.site, CollectionEngine(), standard=standard_ports)
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
    supervisor = app.state.ground_unattended_supervisor

    def forbidden(*_a, **_kw):
        pytest.fail("real collection/legacy supervisor is forbidden during T03")

    for instance, name in (
        (supervisor, "start"), (supervisor, "request"), (supervisor.syslog_receiver, "start"),
        (supervisor.heartbeat, "start"), (supervisor, "_ensure_ac_resident_pollers"),
    ):
        monkeypatch.setattr(instance, name, forbidden)
    completed = []

    def assert_completed(response):
        assert response.status_code == 202, response.text
        outcome = response.json()
        assert outcome["mode"] == "STANDARD" and outcome["state"] == "COMPLETED", outcome
        progress = outcome["progress"]
        assert [progress[name] for name in ("received", "persisted", "parsed", "projected")] == [SIZE] * 4
        completed.append(progress)

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=3) as threads:
        assert client.get(API + "/execution-modes").json()["isolated_standard_available"] is True
        assert client.post(API + "/start", json={"mode": "STANDARD"}).status_code == 409
        assert client.get(API + "/execution-replay-preflight", params={
            "expected_site_id": SITE, "source": "quick_ping",
        }).status_code == 409
        assert not sinks
        rejected_site = client.get(ARCHIVE, params=[
            *[(key, value) for key, value in PARAMS if key != "expected_site_id"],
            ("expected_site_id", "different-site"),
        ])
        assert rejected_site.status_code == 409 and not archive_executing.is_set()
        assert_completed(client.post(API + "/start", json=START))
        if interrupt == "mesh_table_range":
            # Warm only the top-level range; the mesh helper's range is still cold.
            assert client.get(ARCHIVE + "/metadata").status_code == 200
        assert client.portal is not None
        history_request = threads.submit(client.portal.call, _archive_asgi, app, disconnect)
        try:
            assert archive_executing.wait(3)
            capture_request = threads.submit(client.post, API + "/start", json=START)
            assert hold_parser.wait(3)
            assert persisted_all.wait(3)
            assert not capture_request.done() and not history_request.done()
            worker = wiring._standard_state.outstanding
            assert worker is not None
            outstanding = worker.stats()
            assert outstanding.outstanding == SIZE and outstanding.projected == outstanding.parsed == 0
            current = sinks[1]
            raw_receipts = [
                current.replay(ObservationKey(current.stream, number))
                for number in range(1, SIZE + 1)
            ]
            assert [item.received.capture for item in raw_receipts] == [sample for _, sample in samples]
            assert client.post(API + "/start", json=START).json()["progress"]["last_issue"] == "BUSY"
            assert not archive_closed.is_set()

            disconnect.set()
            response_messages = history_request.result(timeout=4)
            starts = [message for message in response_messages if message["type"] == "http.response.start"]
            assert archive_closed.is_set() and interrupted_after and interrupted_after[0] >= 12_000
            assert starts and starts[0]["status"] == 204, response_messages
            assert worker.stats().outstanding == SIZE
            assert current.replay(ObservationKey(current.stream, SIZE)) == raw_receipts[-1]

            # Immediate retry while STANDARD projection is still blocked. Never
            # allow a cancelled range (missing or shortened) to become current.
            history_retry = client.get(ARCHIVE, params=PARAMS)
            assert history_retry.status_code == 200, history_retry.text
            result = history_retry.json()
            assert result["full_start_time"] == "2026-11-18T00:00:00.000Z"
            assert result["source_mode"] == "archive-read-only"
            assert {p["state"] for p in result["points"] if p["metric"] == "mesh_state"} == {"ONLINE", "UNKNOWN", "GAP"}
            assert sha256(archive_db.read_bytes()).hexdigest() == archive_hash
        finally:
            disconnect.set()
            release_parser.set()
        assert_completed(capture_request.result(timeout=7))
        assert not worker._worker.is_alive() and worker.stats().outstanding == 0
        assert wiring._standard_state.outstanding is None
        assert_completed(client.post(API + "/start", json=START))
        assert len(completed) == 3 and not failures
        assert not supervisor.running and not supervisor.heartbeat.running and not supervisor.syslog_receiver.running

    after = wiring.ports(SITE).isolated_standard(SITE)
    assert after.progress.last_issue.value == "CANCELLED"
    assert len(sinks) == 3
    for sink in sinks:
        for number, (_, evidence) in enumerate(samples, 1):
            key = ObservationKey(sink.stream, number)
            assert sink.replay(key).received.capture == evidence
            assert shadow.find_fact(key, FactKind.STATE, uid(104), "t03.isolated.fping.v1") == {
                "sample_ok": True, "rtt_ms": 2.5,
            }
    print("T03_RECEIPTS " + json.dumps({
        "interrupt": interrupt, "n_each": SIZE, "sqlite_ops_before_interrupt_floor": interrupted_after[0],
        **{label: {"p50_ms": round(median(values), 3), "max_ms": round(max(values), 3)}
           for label, values in zip(("alone", "overlap", "after"), receipts, strict=True)},
    }))


@pytest.mark.parametrize("fault,expected", [
    (sqlite3.SQLITE_BUSY, "GROUND_ARCHIVE_INDEX_BUSY"),
    (sqlite3.SQLITE_CORRUPT, "GROUND_ARCHIVE_INDEX_UNREADABLE"),
    (sqlite3.SQLITE_INTERRUPT, "GROUND_ARCHIVE_QUERY_FAILED"),
])
def test_range_sqlite_errors_do_not_become_empty_history_or_false_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: int, expected: str,
) -> None:
    root = _archive_fixture(tmp_path)
    service = archive.GroundArchiveHistoryV2Service(root)
    original_open = sqlite3.connect
    cancel = Event()

    class FaultOnRange(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if "ORDER BY julianday(bucket_start) ASC LIMIT 1" in sql:
                # Busy/corruption still wins over a concurrent cancel; an
                # unrelated SQLITE_INTERRUPT without this stop is not benign.
                if fault != sqlite3.SQLITE_INTERRUPT:
                    cancel.set()
                error = sqlite3.OperationalError("fixture failure")
                error.sqlite_errorcode = fault
                raise error
            return super().execute(sql, *args, **kwargs)

    def open_faulty(*args, **kwargs):
        return original_open(*args, **kwargs, factory=FaultOnRange)

    query = {
        "metrics": ["ping_rtt"],
        "start_time": "2026-11-20T17:00:00+08:00",
        "end_time": "2026-11-20T17:02:00+08:00",
        "resolution": "raw",
    }
    with monkeypatch.context() as inject:
        inject.setattr(archive.sqlite3, "connect", open_faulty)
        with pytest.raises(archive.GroundArchiveHistoryV2Error) as caught:
            service.query(**query, should_cancel=cancel.is_set)
        assert caught.value.code == expected and caught.value.status_code == 503
    cancel.clear()
    settled = service.query(**query, should_cancel=cancel.is_set)
    assert settled["full_start_time"] == "2026-11-20T09:00:00.000Z"
    assert settled["points"]


def test_omitted_legacy_time_source_is_not_a_broken_index(tmp_path: Path) -> None:
    root = _archive_fixture(
        tmp_path, seed=lambda connection: connection.execute("DROP TABLE ground_unattended_wmesh_events"),
    )
    service = archive.GroundArchiveHistoryV2Service(root)
    result = service.query(
        metrics=["ping_rtt", "mesh_state"],
        start_time="2026-11-20T17:00:00+08:00",
        end_time="2026-11-20T17:02:00+08:00",
        resolution="raw",
    )
    assert result["full_start_time"] == "2026-11-20T09:00:00.000Z"
    assert {point["metric"] for point in result["points"]} == {"ping_rtt"}


def test_damaged_archive_index_is_not_an_empty_range(tmp_path: Path) -> None:
    root = tmp_path / "unreadable-archive"
    root.mkdir()
    database = root / "index.sqlite"
    database.write_bytes(b"invalid SQLite data in a disposable fixture" * 200)
    service = archive.GroundArchiveHistoryV2Service(root)
    with pytest.raises(archive.GroundArchiveHistoryV2Error) as caught:
        service.metadata()
    assert caught.value.code == "GROUND_ARCHIVE_INDEX_UNREADABLE"
    assert caught.value.status_code == 503
