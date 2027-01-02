"""B00: real SQLite handles exercised only against synthetic, closed snapshots."""

import hashlib
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from scripts.dev.d2_real_data_readonly_audit import AuditInput, _immutable_connection, audit


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "active-test-root"))
    scoped = AuditInput(tmp_path / "d2-audit-input", "synthetic")
    resolver = scoped.resolver()
    (resolver.ac_mesh_link_root(scoped.site) / "snapshots" / "empty").mkdir(parents=True)
    (resolver.ac_mesh_link_root(scoped.site) / "snapshots" / "empty" / "snapshot_meta.json").write_text(
        '{"sensitive_fixture":"never-echo-this"}', encoding="utf-8"
    )
    for kind, ddl in [
        ("ground", "CREATE TABLE ground_unattended_events(id INTEGER);INSERT INTO ground_unattended_events VALUES (1)"),
        ("online", "CREATE TABLE vehicle_mr_online_snapshots(link_count,ac_time,parse_status);"
                   "CREATE TABLE vehicle_mr_online_links(ac_time)"),
    ]:
        path = scoped.database(kind)
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript(ddl)
    return scoped


def _digest(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_read_only_preserves_closed_sources(source):
    before = _digest(source.root)
    report = audit(source.root, source.site)
    assert report["sqlite"]["ground_index"]["selected_table_counts"] == {"ground_unattended_events": 1}
    assert report["sqlite"]["ground_index"]["query_only"] == 1
    assert report["ac_mesh_link"]["snapshot_meta_count"] == 1
    assert "never-echo-this" not in str(report)
    assert before == _digest(source.root)


@pytest.mark.parametrize("sql", [
    "UPDATE ground_unattended_events SET id=2", "PRAGMA query_only=OFF", "ATTACH ':memory:' AS other",
    "CREATE TEMP TABLE temp_value(x)", "PRAGMA writable_schema=ON",
])
def test_write_and_escape_rejected_and_handle_closed(source, sql):
    with _immutable_connection(source, "ground") as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute(sql)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        db.execute("SELECT 1")


@pytest.mark.parametrize("ext", ["-wal", "-shm", "-journal"])
def test_sidecar_refuses_immutable_assumption(source, ext):
    Path(f"{source.database('online')}{ext}").touch()
    with pytest.raises(ValueError, match="active audit snapshot"):
        with _immutable_connection(source, "online"):
            pytest.fail("hot copy accepted")


@pytest.mark.parametrize("site", ["../x", "/elsewhere", "a/b", "a\\b", "C:x", "NUL", ""])
def test_bad_site_rejected_before_io(tmp_path, site):
    with pytest.raises(ValueError, match="identifier"):
        audit(tmp_path / "d2-audit-input", site)


def test_named_stores_only_and_no_missing_file_creation(source):
    with pytest.raises(ValueError, match="unregistered"):
        with _immutable_connection(source, "../other"):
            pytest.fail("unregistered store accepted")
    path = source.database("ground")
    path.unlink()
    with pytest.raises(FileNotFoundError):
        with _immutable_connection(source, "ground"):
            pytest.fail("missing source opened")
    assert not path.exists()


def test_reject_unscoped_and_active_source(source, monkeypatch):
    with pytest.raises(ValueError, match="d2-audit-input"):
        audit(source.root.parent, source.site)
    with pytest.raises(ValueError, match="isolated"):
        audit(Path.cwd() / "d2-audit-input", source.site)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(source.root))
    with pytest.raises(ValueError, match="overlaps"):
        audit(source.root, source.site)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with pytest.raises(ValueError, match="TEST"):
        audit(source.root, source.site)


def test_hardlink_fails_without_mutating_file(source):
    path = source.database("ground")
    copy = source.root.parent / "additional-hardlink"
    os.link(path, copy)
    before = copy.read_bytes()
    with pytest.raises(ValueError, match="unshared"):
        audit(source.root, source.site)
    assert before == copy.read_bytes()


def test_reject_linked_ancestor(source):
    original = source.root.parent / "original"
    source.root.rename(original)
    source.root.symlink_to(original, target_is_directory=True)
    with pytest.raises(ValueError, match="Reparse"):
        audit(source.root, source.site)

def test_cold_offline_cli_without_active_dataroot(source):
    env = dict(os.environ)
    env.pop("NETCONSOLE_DATA_ROOT", None)
    result = subprocess.run(
        [sys.executable, "-m", "scripts.dev.d2_real_data_readonly_audit",
         "--data-root", str(source.root), "--site", source.site],
        cwd=Path(__file__).resolve().parents[1], env=env,
        capture_output=True, check=False, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert '"raw_failure_count": 0' in result.stdout


def test_v2_migration_preview_fingerprints_query_only_snapshot(source):
    from netconsole.core.v2_migration_preview import PreviewPlan, fingerprint_table

    before = _digest(source.root)
    with _immutable_connection(source, "ground") as db:
        plan = PreviewPlan("ground_unattended_events", ("id",), ("id",), 1)
        first = fingerprint_table(db, plan)
        second = fingerprint_table(db, plan)
        with pytest.raises(ValueError, match="unknown column"):
            fingerprint_table(db, PreviewPlan(plan.table, ("does_not_exist",), ("does_not_exist",), 1))
    assert first == second and first.row_count == 1 and len(first.schema_sha256) == 64
    assert len(first.projection_sha256) == 64 and _digest(source.root) == before


def test_v2_migration_preview_rejects_duplicates_and_record_ceiling(source):
    from netconsole.core.v2_migration_preview import PreviewPlan, fingerprint_table

    with closing(sqlite3.connect(source.database("ground"))) as db:
        db.execute("INSERT INTO ground_unattended_events VALUES (1), (2)")
        db.commit()
    with _immutable_connection(source, "ground") as db:
        with pytest.raises(ValueError, match="duplicate"):
            fingerprint_table(db, PreviewPlan("ground_unattended_events", ("id",), ("id",), 8))
        with pytest.raises(ValueError, match="row bound"):
            fingerprint_table(db, PreviewPlan("ground_unattended_events", ("id",), ("id",), 1))


def test_v2_migration_preview_rejects_writable_handles(source):
    from netconsole.core.v2_migration_preview import PreviewPlan, fingerprint_table

    with closing(sqlite3.connect(source.database("ground"))) as db:
        with pytest.raises(ValueError, match="requires a query-only"):
            fingerprint_table(db, PreviewPlan("ground_unattended_events", ("id",), ("id",), 8))
