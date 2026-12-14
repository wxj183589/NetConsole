from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from scripts.maintenance.rehearse_legacy_site_ground_syslog import (
    preflight_ground_syslog,
    rehearse_ground_syslog,
)
from scripts.maintenance.rehearse_legacy_site_tasks import MigrationBlocked


SITE = "rail-test"
RUN = "syslog-run-1"
TIMESTAMP = "2026-01-03T08:00:00+00:00"
RELATIVE = "active/run/realtime/syslog/T01/CT/mr-1/2026-01-03/08.ndjson"
FILE_ID = "raw_" + hashlib.sha256(RELATIVE.encode("utf-8")).hexdigest()[:32]


@pytest.fixture
def sealed_source(tmp_path: Path) -> tuple[Path, Path]:
    source = PathResolver(data_root=tmp_path / "source").ground_unattended_db_path(SITE)
    repository = GroundUnattendedRepository(source, site_id=SITE)
    raw = source.parent / RELATIVE
    raw.parent.mkdir(parents=True)
    envelope = {
        "receive_time": TIMESTAMP,
        "raw_text": "example WMESH event",
        "site_id": SITE,
        "source_ip": "192.0.2.1",
        "device_uuid": "mr-1",
        "device_id": 21,
        "train_id": "T01",
        "mr_role": "CT",
    }
    data = (json.dumps(envelope) + "\n").encode("utf-8")
    raw.write_bytes(data)
    repository.upsert_raw_file({
        "file_id": FILE_ID, "run_id": RUN, "site_id": SITE,
        "relative_path": RELATIVE, "data_type": "syslog", "status": "CLOSED",
        "train_id": "T01", "mr_role": "CT", "start_time": TIMESTAMP,
        "end_time": TIMESTAMP, "record_count": 1, "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    })
    assert repository.insert_wmesh_events([{
        **envelope, "run_id": RUN, "event_type": "LINKUP",
        "event_family": "WMESH",
        "raw_file_id": FILE_ID, "raw_line_number": 1,
    }]) == 1
    with closing(sqlite3.connect(source)) as conn:
        assert conn.execute("PRAGMA journal_mode = DELETE").fetchone() == ("delete",)
    return source, raw


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_preflight_validates_raw_and_event_without_candidate(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    before = _digest(source), _digest(raw)
    report = preflight_ground_syslog(tmp_path, SITE, before[0])
    assert report == {
        "status": "PASS",
        "preflight": "PASS",
        "scope": "ground-syslog-plain-ndjson",
        "site_id": SITE,
        "source_schema_version": "16",
        "source_sha256": before[0],
        "raw_files": 1,
        "validated_raw_files": 1,
        "raw_records": 1,
        "raw_bytes": raw.stat().st_size,
        "linked_events": 1,
        "referenced_run_ids": [RUN],
        "raw_diagnostics": [],
        "candidate_status": "NOT RUN",
    }
    assert preflight_ground_syslog(tmp_path, SITE, before[0]) == report
    assert (_digest(source), _digest(raw)) == before
    assert not (tmp_path / "candidate").exists()
    assert not list(source.parent.glob("index.sqlite-*"))


def test_candidate_migration_is_resumable_and_preserves_raw_location(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    digest = _digest(source)

    interrupted = rehearse_ground_syslog(
        tmp_path, SITE, digest, batch_size=1, batch_limit=1
    )
    assert interrupted["status"] == "IN_PROGRESS"
    assert interrupted["candidate_status"] == "IN_PROGRESS"

    report = rehearse_ground_syslog(tmp_path, SITE, digest, batch_size=1)
    assert report["status"] == "PASS"
    assert report["candidate_status"] == "PASS"
    assert report["migrated_tables"]["ground_unattended_raw_files"] == 1
    assert report["migrated_tables"]["ground_unattended_wmesh_events"] == 1

    candidate_root = PathResolver(data_root=tmp_path / "candidate").site_dir(SITE)
    candidate_db = PathResolver(data_root=tmp_path / "candidate").ground_unattended_db_path(SITE)
    candidate_raw = candidate_db.parent / RELATIVE
    assert candidate_raw.read_bytes() == raw.read_bytes()
    candidate_repository = GroundUnattendedRepository(candidate_db, site_id=SITE)
    page = candidate_repository.list_wmesh_events(
        start_time=TIMESTAMP, end_time=TIMESTAMP, limit=1, offset=0
    )
    next_page = candidate_repository.list_wmesh_events(
        start_time=TIMESTAMP, end_time=TIMESTAMP, limit=1, offset=1
    )
    assert len(page) == 1
    assert next_page == []
    event = page[0]
    assert (event["raw_file_id"], event["raw_line_number"]) == (FILE_ID, 1)
    assert candidate_repository.get_raw_file(FILE_ID)["relative_path"] == RELATIVE
    assert candidate_root in candidate_raw.parents
    assert rehearse_ground_syslog(tmp_path, SITE, digest)["status"] == "PASS"
    assert _digest(source) == digest


def test_corrupt_candidate_is_diagnosed_and_rebuilt_in_a_fresh_isolated_run(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    digest = _digest(source)
    initial = rehearse_ground_syslog(tmp_path, SITE, digest)
    assert initial["status"] == "PASS"

    candidate_db = PathResolver(data_root=tmp_path / "candidate").ground_unattended_db_path(SITE)
    candidate_db.write_bytes(b"invalid isolated SQLite target")
    damaged_target_digest = _digest(candidate_db)
    with pytest.raises(sqlite3.DatabaseError):
        rehearse_ground_syslog(tmp_path, SITE, digest)
    assert _digest(candidate_db) == damaged_target_digest

    recovery_root = tmp_path / "recovery-run"
    recovery_source_dir = recovery_root / "source" / "sites" / SITE / "files" / "rail_transit" / "ground_unattended"
    recovery_source_dir.parent.mkdir(parents=True)
    shutil.copytree(source.parent, recovery_source_dir)
    assert _digest(recovery_source_dir / source.name) == digest
    assert (recovery_source_dir / RELATIVE).read_bytes() == raw.read_bytes()

    recovered = rehearse_ground_syslog(recovery_root, SITE, digest)
    assert recovered["status"] == "PASS"
    assert recovered["candidate_status"] == "PASS"
    recovered_db = PathResolver(data_root=recovery_root / "candidate").ground_unattended_db_path(SITE)
    recovered_repository = GroundUnattendedRepository(recovered_db, site_id=SITE)
    event = recovered_repository.list_wmesh_events(
        start_time=TIMESTAMP, end_time=TIMESTAMP, limit=10, offset=0
    )[0]
    assert (event["raw_file_id"], event["raw_line_number"]) == (FILE_ID, 1)
    assert (recovered_db.parent / RELATIVE).read_bytes() == raw.read_bytes()
    assert _digest(source) == digest


@pytest.mark.parametrize(
    ("sql", "match"),
    [
        ("UPDATE ground_unattended_wmesh_events SET site_id='other'", "局点或原文引用无效"),
        ("UPDATE ground_unattended_wmesh_events SET raw_file_id='missing'", "局点或原文引用无效"),
        ("UPDATE ground_unattended_wmesh_events SET raw_line_number=2", "行号越界"),
        ("UPDATE ground_unattended_wmesh_events SET mr_role='CW'", "原文业务归属不一致"),
        ("UPDATE ground_unattended_raw_files SET compressed_path='raw.zst'", "未支持的归档格式"),
        ("UPDATE ground_unattended_raw_files SET status='OPEN'", "尚未封存"),
        ("UPDATE ground_unattended_raw_files SET relative_path='../out.ndjson'", "相对路径无效"),
    ],
)
def test_preflight_blocks_unsafe_index(
    tmp_path: Path, sealed_source: tuple[Path, Path], sql: str, match: str
) -> None:
    source, _ = sealed_source
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(sql)
    with pytest.raises(MigrationBlocked, match=match):
        preflight_ground_syslog(tmp_path, SITE, _digest(source))
    assert not (tmp_path / "candidate").exists()


def test_preflight_reports_changed_or_missing_raw(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    digest = _digest(source)
    raw.write_bytes(raw.read_bytes().replace(b"example", b"changed"))
    changed = preflight_ground_syslog(tmp_path, SITE, digest)
    assert changed["preflight"] == "PASS"
    assert changed["raw_diagnostics"][0]["status"] == "CORRUPT"
    assert "SHA-256" in changed["raw_diagnostics"][0]["reason"]
    raw.unlink()
    missing = preflight_ground_syslog(tmp_path, SITE, digest)
    assert missing["raw_diagnostics"][0]["status"] == "MISSING"
    assert not (tmp_path / "candidate").exists()


def test_preflight_diagnoses_malformed_json_without_dropping_source(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    malformed = b'{"receive_time":\n'
    raw.write_bytes(malformed)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute(
            "UPDATE ground_unattended_raw_files SET size_bytes=?, sha256=? WHERE file_id=?",
            (len(malformed), hashlib.sha256(malformed).hexdigest(), FILE_ID),
        )
        connection.execute("PRAGMA journal_mode = DELETE")

    report = preflight_ground_syslog(tmp_path, SITE, _digest(source))

    assert report["status"] == "PARTIAL"
    assert report["raw_diagnostics"][0]["status"] == "CORRUPT"
    assert "第 1 行格式" in report["raw_diagnostics"][0]["reason"]
    assert raw.read_bytes() == malformed
    assert not (tmp_path / "candidate").exists()


def test_empty_sealed_raw_file_is_verified_and_migrated(
    tmp_path: Path, sealed_source: tuple[Path, Path]
) -> None:
    source, raw = sealed_source
    raw.write_bytes(b"")
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("DELETE FROM ground_unattended_wmesh_events WHERE raw_file_id=?", (FILE_ID,))
        connection.execute(
            "UPDATE ground_unattended_raw_files SET record_count=0, size_bytes=0, sha256=? WHERE file_id=?",
            (hashlib.sha256(b"").hexdigest(), FILE_ID),
        )
        connection.execute("PRAGMA journal_mode = DELETE")

    digest = _digest(source)
    report = rehearse_ground_syslog(tmp_path, SITE, digest)

    assert report["status"] == "PASS"
    assert report["raw_records"] == 0
    candidate_db = PathResolver(data_root=tmp_path / "candidate").ground_unattended_db_path(SITE)
    candidate_raw = candidate_db.parent / RELATIVE
    assert candidate_raw.read_bytes() == b""
    assert GroundUnattendedRepository(candidate_db, site_id=SITE).list_wmesh_events(
        start_time=TIMESTAMP, end_time=TIMESTAMP, limit=10, offset=0
    ) == []


@pytest.mark.parametrize("damage", ["MISSING", "CORRUPT"])
def test_candidate_migrates_valid_raw_when_another_file_is_damaged(
    tmp_path: Path, sealed_source: tuple[Path, Path], damage: str
) -> None:
    source, damaged_raw = sealed_source
    second_relative = RELATIVE.replace("08.ndjson", "09.ndjson")
    second_file_id = "raw_" + hashlib.sha256(second_relative.encode("utf-8")).hexdigest()[:32]
    second_raw = source.parent / second_relative
    second_raw.parent.mkdir(parents=True, exist_ok=True)
    second_data = json.dumps({
        "receive_time": TIMESTAMP,
        "raw_text": "second valid WMESH event",
        "site_id": SITE,
        "source_ip": "192.0.2.2",
        "device_uuid": "mr-1",
        "device_id": 21,
        "train_id": "T01",
        "mr_role": "CT",
    }).encode("utf-8") + b"\n"
    second_raw.write_bytes(second_data)
    repository = GroundUnattendedRepository(source, site_id=SITE)
    repository.upsert_raw_file({
        "file_id": second_file_id, "run_id": RUN, "site_id": SITE,
        "relative_path": second_relative, "data_type": "syslog", "status": "CLOSED",
        "train_id": "T01", "mr_role": "CT", "start_time": TIMESTAMP,
        "end_time": TIMESTAMP, "record_count": 1, "size_bytes": len(second_data),
        "sha256": hashlib.sha256(second_data).hexdigest(),
    })
    assert repository.insert_wmesh_events([{
        "site_id": SITE, "run_id": RUN, "event_type": "LINKUP",
        "event_family": "WMESH", "receive_time": TIMESTAMP,
        "source_ip": "192.0.2.2", "raw_text": "second valid WMESH event",
        "device_uuid": "mr-1", "device_id": 21, "train_id": "T01",
        "mr_role": "CT", "raw_file_id": second_file_id, "raw_line_number": 1,
    }]) == 1
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("PRAGMA journal_mode = DELETE")

    if damage == "MISSING":
        damaged_raw.unlink()
    else:
        damaged_raw.write_bytes(damaged_raw.read_bytes().replace(b"example", b"changed"))
    digest = _digest(source)
    report = rehearse_ground_syslog(tmp_path, SITE, digest)

    assert report["status"] == "PARTIAL"
    assert report["candidate_status"] == "PARTIAL"
    assert report["raw_diagnostics"][0]["file_id"] == FILE_ID
    assert report["raw_diagnostics"][0]["status"] == damage
    candidate_db = PathResolver(data_root=tmp_path / "candidate").ground_unattended_db_path(SITE)
    candidate_repository = GroundUnattendedRepository(candidate_db, site_id=SITE)
    events = candidate_repository.list_wmesh_events(
        start_time=TIMESTAMP, end_time=TIMESTAMP, limit=10, offset=0
    )
    assert len(events) == 2
    assert (candidate_db.parent / second_relative).read_bytes() == second_data
    assert not (candidate_db.parent / RELATIVE).exists()
    with closing(sqlite3.connect(candidate_db)) as connection:
        diagnostic = connection.execute(
            "SELECT status, relative_path FROM isolated_syslog_raw_diagnostics WHERE file_id = ?",
            (FILE_ID,),
        ).fetchone()
    assert diagnostic == (damage, RELATIVE)
