from __future__ import annotations

import csv
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.history_export import (
    _export_rows,
    export_ground_history_csv,
    export_ground_history_json,
)
from netconsole.services.ground_unattended.raw_query import GroundRawStreamQueryService
from netconsole.services.ground_unattended.syslog_runtime import RawStreamWriter, recover_raw_files


MIDNIGHT = datetime.fromisoformat("2026-11-21T00:00:00+08:00")
ADDRESS = "192.0.2.1"


def _writer(repository: GroundUnattendedRepository, run_id: str, directory: str) -> RawStreamWriter:
    return RawStreamWriter(
        root=repository.db_path.parent / directory,
        repository=repository,
        site_id="isolated",
        run_id=run_id,
        run_date="2026-11-20",
        data_type="ping",
        directory_name="fleet_ping",
        flush_records=1,
    )


def _write(writer: RawStreamWriter, index: int, at: datetime) -> str:
    sample_id = f"{writer.run_id}-{index}"
    writer.write(
        {
            "sample_id": sample_id,
            "seq": index,
            "ts": at.isoformat(),
            "target_ip": ADDRESS,
            "train_id": "train-1",
            "mr_id": "mr-ct",
            "mr_role": "CT",
            "ok": index % 3 != 0,
        },
        at,
    )
    return sample_id


def _payload(repository: GroundUnattendedRepository, run_id: str) -> dict:
    return {
        "site_id": "isolated",
        "db_path": str(repository.db_path),
        "raw_records": True,
        "filters": {"data_type": "heartbeat", "run_id": run_id},
    }


def test_cross_midnight_48_segments_keep_raw_pagination_and_exports_in_balance(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    query = GroundRawStreamQueryService(repository)
    start = MIDNIGHT - timedelta(hours=12)
    data = {}
    for run_id in ("first", "second"):
        writer = _writer(repository, run_id, run_id)
        expected = [
            _write(writer, hour * 5 + probe, start + timedelta(hours=hour, seconds=probe))
            for hour in range(24) for probe in range(5)
        ]
        writer.close()
        files = repository.list_raw_files_for_run(run_id)
        assert len(files) == 24
        assert sum(row["record_count"] for row in files) == len(expected)
        data[run_id] = expected

    for run_id in ("first", "second", "first"):
        expected = data[run_id]
        kwargs = {
            "run_id": run_id, "target_ip": ADDRESS,
            "start_time": start.isoformat(), "end_time": (start + timedelta(hours=24)).isoformat(),
        }
        series = query.ping_series(max_points=1000, **kwargs)
        assert series["raw_sample_count"] == len(expected)
        assert series["loss_count"] == 40
        assert series["diagnostics"]["files_scanned"] == 24
        assert not series["diagnostics"]["truncated"]
        pages = [query.ping_samples(page=page, page_size=17, **kwargs) for page in range(1, 9)]
        assert [point["sample_id"] for page in pages for point in page["items"]] == expected[::-1]
        payload = _payload(repository, run_id)
        json_path, csv_path = tmp_path / "history.json", tmp_path / "history.csv"
        assert export_ground_history_json(json_path, payload) == len(expected)
        assert export_ground_history_csv(csv_path, payload) == len(expected)
        assert [row["details"]["record"]["sample_id"] for row in json.loads(json_path.read_text(encoding="utf-8"))["items"]] == expected
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            assert [json.loads(row[-1])["record"]["sample_id"] for row in list(csv.reader(handle))[1:]] == expected


def test_live_export_freezes_open_segment_and_recovery_preserves_it(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    repository.set_transaction_observability(True)
    writer = _writer(repository, "interrupted", "active")
    original = [_write(writer, index, MIDNIGHT + timedelta(seconds=index)) for index in range(3)]
    payload = _payload(repository, "interrupted")
    query = GroundRawStreamQueryService(repository)
    filters = {
        "run_id": "interrupted", "target_ip": ADDRESS,
        "start_time": MIDNIGHT.isoformat(), "end_time": (MIDNIGHT + timedelta(minutes=1)).isoformat(),
    }
    try:
        assert query.ping_series(**filters)["raw_sample_count"] == 3
        with closing(_export_rows(payload, None)) as export:
            first = next(export)
            with ThreadPoolExecutor(max_workers=2) as pool:
                additional = pool.submit(_write, writer, 3, MIDNIGHT + timedelta(seconds=3))
                reader = pool.submit(query.ping_samples, **filters)
                assert additional.result(timeout=5) == "interrupted-3"
                assert reader.result(timeout=5)["total"] in {3, 4}
            assert [row["details"]["record"]["sample_id"] for row in (first, *export)] == original
    finally:
        # Close OS handles while leaving OPEN registrations for recovery.
        for file in writer._files.values():
            file.handle.close()
    restarted = GroundUnattendedRepository(repository.db_path, site_id="isolated")
    assert recover_raw_files(active_dir=tmp_path / "active", repository=restarted, run_id="interrupted") == 1
    assert recover_raw_files(active_dir=tmp_path / "active", repository=restarted, run_id="interrupted") == 0
    assert GroundRawStreamQueryService(restarted).ping_samples(**filters)["total"] == 4
    assert repository.transaction_metrics_snapshot()["transaction_failure"] == 0
    with closing(Database(repository.db_path).connect()) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()[0] == 0


def test_heartbeat_export_rejects_missing_registered_segment(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    writer = _writer(repository, "missing", "active")
    _write(writer, 0, MIDNIGHT)
    _write(writer, 1, MIDNIGHT + timedelta(hours=1))
    writer.close()
    missing = repository.list_raw_files_for_run("missing")[-1]
    (tmp_path / missing["relative_path"]).unlink()
    with pytest.raises(ValueError, match="登记的心跳原始文件不可读取"):
        export_ground_history_json(tmp_path / "incomplete.json", _payload(repository, "missing"))


def test_incremental_cursor_keeps_next_file_when_page_ends_at_segment_boundary(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    writer = _writer(repository, "boundary", "active")
    _write(writer, 0, MIDNIGHT)
    _write(writer, 1, MIDNIGHT + timedelta(hours=1))
    writer.close()
    query = GroundRawStreamQueryService(repository)
    options = {"run_id": "boundary", "target_ip": ADDRESS, "max_points": 1}
    first = query.ping_series_incremental(
        **options, after_timestamp=(MIDNIGHT - timedelta(seconds=1)).isoformat()
    )
    assert [point["sample_id"] for point in first["points"]] == ["boundary-0"]
    assert first["has_more"]
    second = query.ping_series_incremental(**options, cursor=first["next_cursor"])
    assert [point["sample_id"] for point in second["points"]] == ["boundary-1"]
    assert not second["has_more"]


def test_initial_cursor_resumes_incomplete_open_tail_without_losing_first_probe(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    writer = _writer(repository, "partial", "active")
    _write(writer, 0, MIDNIGHT)
    [registration] = repository.list_raw_files_for_run("partial")
    path = tmp_path / registration["relative_path"]
    item = json.loads(path.read_bytes())
    item.update(sample_id="partial-1", seq=1, ts=(MIDNIGHT + timedelta(seconds=1)).isoformat())
    encoded = json.dumps(item).encode("utf-8")
    try:
        with path.open("ab") as stream:
            stream.write(encoded[:20])
        query = GroundRawStreamQueryService(repository)
        options = {"run_id": "partial", "target_ip": ADDRESS}
        snapshot = query.ping_series(
            **options, start_time=MIDNIGHT.isoformat(),
            end_time=(MIDNIGHT + timedelta(minutes=1)).isoformat(),
        )
        assert snapshot["raw_sample_count"] == 1
        with path.open("ab") as stream:
            stream.write(encoded[20:] + b"\n")
        appended = query.ping_series_incremental(**options, cursor=snapshot["next_cursor"])
        assert [point["sample_id"] for point in appended["points"]] == ["partial-1"]
        assert query.ping_series_incremental(**options, cursor=appended["next_cursor"])["points"] == []
    finally:
        writer.close()


def test_wal_keeps_rotating_writer_moving_with_held_read_snapshot(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="isolated")
    repository.set_transaction_observability(True)
    writer = _writer(repository, "wal", "active")
    _write(writer, 0, MIDNIGHT)

    def rotate() -> None:
        for hour in range(1, 25):
            _write(writer, hour, MIDNIGHT + timedelta(hours=hour))
        writer.close()

    sql = "SELECT COUNT(*) FROM ground_unattended_raw_files WHERE run_id='wal'"
    with closing(Database(repository.db_path).connect_readonly()) as reader:
        reader.execute("BEGIN")
        assert reader.execute(sql).fetchone()[0] == 1
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(rotate).result(timeout=10)
        assert reader.execute(sql).fetchone()[0] == 1
        with closing(Database(repository.db_path).connect()) as checkpoint:
            busy, frames, checkpointed = checkpoint.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            assert busy == 0
            assert 0 <= checkpointed < frames
            reader.rollback()
            busy, frames, checkpointed = checkpoint.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            assert busy == 0 and checkpointed == frames
    files = repository.list_raw_files_for_run("wal")
    assert len(files) == 25
    assert sum(row["record_count"] for row in files) == 25
    assert repository.transaction_metrics_snapshot()["transaction_failure"] == 0


def test_process_exit_before_close_recovers_raw_registration_once(tmp_path: Path) -> None:
    db_path = tmp_path / "index.sqlite"
    repository = GroundUnattendedRepository(db_path, site_id="isolated")
    script = """
import os
from pathlib import Path
import runpy
import sys

fixture = runpy.run_path(sys.argv[1])
repo = fixture["GroundUnattendedRepository"](Path(sys.argv[2]), site_id="isolated")
writer = fixture["_writer"](repo, "crash", "active")
at = fixture["MIDNIGHT"]
for index in range(5):
    fixture["_write"](writer, index, at + fixture["timedelta"](seconds=index))
os._exit(23)
"""
    child = subprocess.run(
        [sys.executable, "-c", script, str(Path(__file__).resolve()), str(db_path)],
        timeout=20,
        check=False,
    )
    assert child.returncode == 23
    [interrupted] = repository.list_raw_files_for_run("crash")
    assert interrupted["status"] == "OPEN"
    assert recover_raw_files(active_dir=tmp_path / "active", repository=repository, run_id="crash") == 1
    assert recover_raw_files(active_dir=tmp_path / "active", repository=repository, run_id="crash") == 0
    query = GroundRawStreamQueryService(repository)
    recovered = query.ping_samples(
        run_id="crash", target_ip=ADDRESS, start_time=MIDNIGHT.isoformat(),
        end_time=(MIDNIGHT + timedelta(minutes=1)).isoformat(),
    )
    assert [row["sample_id"] for row in recovered["items"]] == [f"crash-{index}" for index in range(4, -1, -1)]
