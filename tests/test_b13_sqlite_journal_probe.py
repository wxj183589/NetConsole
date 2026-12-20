import platform
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    platform.system() != "Linux", reason="Linux SQLite worker probe"
)


def test_linux_probe_equivalence_and_recovery(tmp_path, monkeypatch):
    from scripts.dev.b13_sqlite_journal_probe import run

    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "not-the-probe"))
    monkeypatch.setenv("PYTHONPATH", str(Path.cwd() / "src"))
    result = run(4, 32, 8)
    assert result["same_business_result"]
    delete, wal = [result["results"][name] for name in ("DELETE", "WAL")]
    for variant in (delete, wal):
        assert variant["committed_rows"] == 256
        assert variant["competing_write_begin"]["sqlite_busy_count"] == 12
        assert variant["hard_exit"]["discarded_uncommitted_rows"] == 32
        assert variant["hard_exit"]["kept_committed_rows"] == 32
        assert variant["write_phases"]["overlap"]["batch_ms"]["p99"] is None
    assert delete["checkpoint"] is None
    assert wal["checkpoint"]["before_wal_bytes"] > 0
    assert wal["checkpoint"]["after_wal_bytes"] == 0


def test_scope_denies_overlap(tmp_path, monkeypatch):
    from scripts.dev.b13_sqlite_journal_probe import _scope, run

    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "not-the-probe"))
    base = _scope()
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(base.parent))
    with pytest.raises(ValueError, match="overlaps active DataRoot"):
        run(4, 32, 8)
