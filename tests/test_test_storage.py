from datetime import datetime, timedelta, timezone
import subprocess
import sys
from types import SimpleNamespace

import pytest

from netconsole.core.test_storage import GB, check_space, exclusive_candidate, retention_candidates, run_path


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
