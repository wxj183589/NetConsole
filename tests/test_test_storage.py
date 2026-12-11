from datetime import datetime, timedelta, timezone
import hashlib
import os
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from netconsole.core.test_storage import GB, check_space, exclusive_candidate, retention_candidates, run_path
from netconsole.core.test_storage import (
    active_sqlite_paths, inventory_owned_tree, probe_cleanup_entry, remove_manifest_entry,
)


def test_space_thresholds_leave_small_queries_available(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "netconsole.core.test_storage.shutil.disk_usage",
        lambda path: SimpleNamespace(total=800 * GB, free=115 * GB),
    )
    check_space(tmp_path / "new", temporary_bytes=1024)
    with pytest.raises(RuntimeError, match="15%"):
        check_space(tmp_path / "new", full_rehearsal=True)
    with pytest.raises(RuntimeError, match="budget"):
        check_space(tmp_path / "new", candidate_bytes=26 * GB)
    with pytest.raises(RuntimeError, match="budget"):
        check_space(tmp_path / "new", temporary_bytes=11 * GB)
    with pytest.raises(RuntimeError, match="budget"):
        check_space(tmp_path / "new", candidate_bytes=25 * GB,
                    temporary_bytes=10 * GB, retained_bytes=1)


@pytest.mark.parametrize("run_id", ["..", "some/path", "NUl", "COM2"])
def test_run_id_cannot_escape_or_use_windows_device(tmp_path, run_id):
    with pytest.raises(ValueError):
        run_path(tmp_path, "_runs", "rehearsal", run_id)


def test_retention_pins_recent_outcomes_and_release_evidence():
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    records = [
        {
            "run_id": str(index),
            "finished_at": (now - timedelta(days=index)).isoformat(),
            "status": status,
            "owned": True,
            "reproducible": True,
            "has_unique_evidence": False,
            "release_candidate": index == 10,
            "final_evidence": index == 11,
        }
        for index, status in enumerate(
            ("PASS", "FAIL", "PASS", "PARTIAL", "PASS", "FAIL",
             "PARTIAL", "PASS", "FAIL", "PASS", "PASS", "FAIL")
        )
    ]
    assert retention_candidates(records, now=now) == ["7", "8", "9"]


def test_full_candidate_counts_legacy_occupancy_and_active_slots(tmp_path, monkeypatch):
    monkeypatch.setattr("netconsole.core.test_storage.GB", 1024)
    monkeypatch.setattr(
        "netconsole.core.test_storage.shutil.disk_usage",
        lambda path: SimpleNamespace(total=800 * 1024, free=200 * 1024),
    )
    base = tmp_path / "test-data"
    with exclusive_candidate(base):
        historic = base / "historic-run"
        historic.mkdir()
        (historic / "candidate.sqlite").write_bytes(bytes(20 * 1024))
        with pytest.raises(RuntimeError, match="budget"):
            check_space(base, candidate_bytes=16 * 1024, storage_base=base)
        (base / "_active" / "prior-candidate").mkdir(parents=True)
        with pytest.raises(RuntimeError, match="_active"):
            check_space(base, candidate_bytes=1024, storage_base=base)
        check_space(base, temporary_bytes=1023, storage_base=base)


def test_full_candidate_slot_rejects_second_process(tmp_path):
    base = tmp_path / "test-data"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; from netconsole.core.test_storage import "
        "exclusive_candidate; import sys; slot = exclusive_candidate(Path(sys.argv[1])); "
        "slot.__enter__(); print('candidate acquired'); slot.__exit__(None, None, None)",
        str(base),
    ]
    with exclusive_candidate(base):
        competing = subprocess.run(command, capture_output=True, text=True, timeout=15)
        assert competing.returncode != 0
        assert "Another full test candidate is in use" in competing.stderr
    following = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert following.returncode == 0, following.stderr
    assert "candidate acquired" in following.stdout


def test_manifest_hashes_sqlite_and_refuses_replaced_file(tmp_path):
    database = tmp_path / "run.sqlite"
    with sqlite3.connect(database, autocommit=True) as connection:
        connection.execute("CREATE TABLE sample (value INTEGER)")
    connection.close()
    entry, = inventory_owned_tree(tmp_path, manifest=True, list_symlinks=True)
    assert entry["type"] == "sqlite"
    assert entry["sha256"] == hashlib.sha256(database.read_bytes()).hexdigest()

    preserved = tmp_path / "moved.sqlite"
    database.rename(preserved)
    database.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="identity changed"):
        remove_manifest_entry(tmp_path, entry)
    assert database.read_bytes() == b"replacement"
    assert hashlib.sha256(preserved.read_bytes()).hexdigest() == entry["sha256"]


def test_inventory_can_report_hardlink_for_safe_cleanup_retention(tmp_path):
    source = tmp_path / "source.segment"
    alias = tmp_path / "published.segment"
    source.write_bytes(b"crash-safe archive")
    os.link(source, alias)

    with pytest.raises(ValueError, match="individually owned"):
        inventory_owned_tree(tmp_path, manifest=True)

    entries = inventory_owned_tree(tmp_path, manifest=True, preserve_unowned=True)
    assert {entry["type"] for entry in entries} == {"unowned"}
    assert {entry["link_count"] for entry in entries} == {2}


def test_cleanup_preserves_entire_wal_group_and_refuses_parent_traversal(tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    database = root / "fixture"
    database.write_bytes(b"SQLite format 3\x00")
    wal = root / (database.name + "-wal")
    wal.write_bytes(b"wal")
    shm = root / (database.name + "-shm")
    shm.touch()
    independent = root / "other"
    independent.touch()
    entries = inventory_owned_tree(root, manifest=True)
    assert active_sqlite_paths(entries) == {database, wal, shm}
    if os.name == "nt":
        assert active_sqlite_paths(entries, successful_owned_root=root) == set()
        with wal.open("rb"):
            assert active_sqlite_paths(entries, successful_owned_root=root) == {database, wal, shm}
    external = tmp_path / "outside"
    external.write_bytes(b"keep")
    with pytest.raises(ValueError, match="Parent traversal"):
        remove_manifest_entry(root, {"path": str(root / ".." / external.name)})
    assert external.read_bytes() == b"keep"


@pytest.mark.skipif(os.name != "nt", reason="Windows share mode preflight")
def test_windows_cleanup_probe_rejects_live_file_handle(tmp_path):
    file = tmp_path / "held"
    file.touch()
    with file.open("rb"):
        with pytest.raises(OSError):
            probe_cleanup_entry(file)
    probe_cleanup_entry(file)
