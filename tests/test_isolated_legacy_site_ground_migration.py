from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from scripts.maintenance.rehearse_legacy_site_ground import rehearse_ground_site
from scripts.maintenance.rehearse_legacy_site_tasks import MigrationBlocked


LEGACY_GROUND_SCHEMA = """
CREATE TABLE ground_unattended_schema (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO ground_unattended_schema VALUES ('schema_version', '16');
CREATE TABLE ground_unattended_quick_ping_runs (
    run_id TEXT NOT NULL, site_id TEXT NOT NULL, run_date TEXT NOT NULL,
    state TEXT NOT NULL, targets_json TEXT NOT NULL, segment_paths_json TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id)
);
CREATE TABLE ground_unattended_quick_ping_stats (
    site_id TEXT NOT NULL, run_id TEXT NOT NULL, target_ip TEXT NOT NULL,
    raw_samples INTEGER NOT NULL, sent INTEGER NOT NULL,
    received INTEGER NOT NULL, lost INTEGER NOT NULL, rtt_sum_ms REAL NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, target_ip)
);
CREATE TABLE ground_unattended_quick_ping_target_runtime (
    site_id TEXT NOT NULL, run_id TEXT NOT NULL, target_ip TEXT NOT NULL, runtime_json TEXT NOT NULL,
    PRIMARY KEY (site_id, run_id, target_ip)
);
CREATE TABLE ground_unattended_quick_ping_events (
    id INTEGER PRIMARY KEY, site_id TEXT NOT NULL, run_id TEXT NOT NULL,
    event_type TEXT NOT NULL, ts TEXT NOT NULL, details_json TEXT NOT NULL
);
INSERT INTO ground_unattended_quick_ping_runs VALUES (
    'run-01', 'rail-test', '2026-01-03', 'COMPLETED',
    '[{"target_ip":"192.0.2.1","device_id":"mr-01","role":"CT"},{"target_ip":"192.0.2.2","device_id":"mr-02","role":"CW"}]',
    '[]', '2026-01-03T08:00:00Z', '2026-01-03T08:01:00Z', '2026-01-03T08:01:00Z'
);
INSERT INTO ground_unattended_quick_ping_stats VALUES
    ('rail-test', 'run-01', '', 8, 8, 6, 2, 60, '2026-01-03T08:01:00Z'),
    ('rail-test', 'run-01', '192.0.2.1', 4, 4, 2, 2, 20, '2026-01-03T08:01:00Z'),
    ('rail-test', 'run-01', '192.0.2.2', 4, 4, 4, 0, 40, '2026-01-03T08:01:00Z');
INSERT INTO ground_unattended_quick_ping_target_runtime VALUES
    ('rail-test', 'run-01', '192.0.2.1', '{"current_rtt_ms":10}'),
    ('rail-test', 'run-01', '192.0.2.2', '{"current_rtt_ms":11}');
INSERT INTO ground_unattended_quick_ping_events VALUES
    (7, 'rail-test', 'run-01', 'STARTED', '2026-01-03T08:00:00Z', '{}'),
    (18, 'rail-test', 'run-01', 'COMPLETED', '2026-01-03T08:01:00Z', '{"reason":"fixture"}');
"""


def _ground_fixture(tmp_path: Path) -> Path:
    source = PathResolver(data_root=tmp_path / "source").ground_unattended_db_path(
        "rail-test"
    )
    source.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source)) as conn:
        conn.executescript(LEGACY_GROUND_SCHEMA)
    return source


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_ground_rehearsal_resumes_at_composite_key_and_reopens_through_repository(
    tmp_path: Path,
) -> None:
    source = _ground_fixture(tmp_path)
    digest = _sha256(source)
    paused = rehearse_ground_site(
        tmp_path, "rail-test", digest, batch_size=1, batch_limit=2
    )
    assert paused["status"] == "IN_PROGRESS"
    with closing(sqlite3.connect(paused["candidate"])) as candidate:
        assert candidate.execute(
            "SELECT target_ip FROM ground_unattended_quick_ping_stats"
        ).fetchall() == [("",)]

    report = rehearse_ground_site(tmp_path, "rail-test", digest, batch_size=1)
    assert report["status"] == "PASS"
    assert report["source_schema_version"] == "16"
    assert report["target_schema_version"] == "16"
    assert report["tables"]["ground_unattended_quick_ping_stats"]["key_count"] == 3
    assert report["tables"]["ground_unattended_quick_ping_events"] == {
        "count": 2,
        "key_count": 2,
        "start": "2026-01-03T08:00:00Z",
        "end": "2026-01-03T08:01:00Z",
    }
    repository = GroundUnattendedRepository(
        Path(report["candidate"]), site_id="rail-test", read_only=True
    )
    run = repository.get_quick_ping_run("run-01")
    assert run is not None
    assert run["config"] == {}
    assert [item["role"] for item in run["targets"]] == ["CT", "CW"]
    assert run["target_stats"]["192.0.2.1"]["loss_rate_percent"] == 50
    assert run["target_stats"]["192.0.2.2"]["current_rtt_ms"] == 11
    assert [event["id"] for event in repository.list_quick_ping_events("run-01")] == [
        7,
        18,
    ]
    assert (
        GroundUnattendedRepository(
            Path(report["candidate"]), site_id="other", read_only=True
        ).get_quick_ping_run("run-01")
        is None
    )
    assert rehearse_ground_site(tmp_path, "rail-test", digest) == report
    assert _sha256(source) == digest
    assert list(source.parent.iterdir()) == [source]


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (
            "UPDATE ground_unattended_quick_ping_events SET run_id = 'orphan'",
            "不存在的运行",
        ),
        (
            "UPDATE ground_unattended_quick_ping_target_runtime SET site_id = 'other'",
            "站点或运行归属",
        ),
        (
            "UPDATE ground_unattended_quick_ping_stats SET target_ip = '192.0.2.3' WHERE target_ip = '192.0.2.2'",
            "不存在的目标",
        ),
        (
            "UPDATE ground_unattended_quick_ping_runs SET segment_paths_json = '[\"raw/file.ndjson\"]'",
            "尚未映射的 Raw",
        ),
        ("UPDATE ground_unattended_schema SET value = '7'", "Schema 版本"),
    ],
)
def test_ground_rehearsal_blocks_unverified_relationships_and_source_shapes(
    tmp_path: Path, mutation: str, match: str
) -> None:
    source = _ground_fixture(tmp_path)
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(mutation)
    with pytest.raises(MigrationBlocked, match=match):
        rehearse_ground_site(tmp_path, "rail-test", _sha256(source))
    assert not (tmp_path / "candidate").exists()


def test_ground_rehearsal_lists_nonempty_out_of_scope_tables(tmp_path: Path) -> None:
    source = _ground_fixture(tmp_path)
    with closing(sqlite3.connect(source)) as conn:
        conn.executescript("""
            CREATE TABLE ground_unattended_wmesh_events (id INTEGER PRIMARY KEY);
            INSERT INTO ground_unattended_wmesh_events VALUES (1);
        """)
    report = rehearse_ground_site(tmp_path, "rail-test", _sha256(source))
    assert report["status"] == "PARTIAL"
    assert report["unmigrated_nonempty_tables"] == ["ground_unattended_wmesh_events"]


def test_failed_ground_batch_rolls_back_rows_and_checkpoint(tmp_path: Path) -> None:
    source = _ground_fixture(tmp_path)
    digest = _sha256(source)
    paused = rehearse_ground_site(
        tmp_path, "rail-test", digest, batch_size=1, batch_limit=1
    )
    candidate_path = Path(paused["candidate"])
    with closing(sqlite3.connect(candidate_path)) as candidate:
        candidate.executescript("""
            CREATE TRIGGER synthetic_failure BEFORE INSERT ON ground_unattended_quick_ping_stats
            WHEN NEW.target_ip = '192.0.2.1'
            BEGIN
                SELECT RAISE(ABORT, 'fixture interruption');
            END;
        """)
    with pytest.raises(sqlite3.IntegrityError, match="fixture interruption"):
        rehearse_ground_site(tmp_path, "rail-test", digest, batch_size=3)
    with closing(sqlite3.connect(candidate_path)) as candidate, candidate:
        assert candidate.execute(
            "SELECT count(*) FROM ground_unattended_quick_ping_stats"
        ).fetchone() == (0,)
        assert (
            candidate.execute("""
            SELECT last_key FROM isolated_migration_progress
            WHERE table_name = 'ground_unattended_quick_ping_stats'
        """).fetchone()
            is None
        )
        candidate.execute("DROP TRIGGER synthetic_failure")
    assert (
        rehearse_ground_site(tmp_path, "rail-test", digest, batch_size=3)["status"]
        == "PASS"
    )
