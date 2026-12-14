from __future__ import annotations

import sqlite3
from pathlib import Path

from scripts.maintenance.audit_raw_registry_reconciliation import audit


def test_raw_audit_separates_physical_registry_and_effective_counts(tmp_path: Path) -> None:
    root = tmp_path / "site"
    db = root / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    db.parent.mkdir(parents=True)
    referenced = db.parent / "fleet_ping" / "referenced.ndjson"
    referenced.parent.mkdir()
    referenced.write_text("ok\n", encoding="utf-8")
    (db.parent / "fleet_ping" / "orphan.ndjson").write_text("orphan\n", encoding="utf-8")
    connection = sqlite3.connect(db)
    connection.execute(
        "CREATE TABLE ground_unattended_raw_files (file_id TEXT, relative_path TEXT, sha256 TEXT)"
    )
    connection.execute(
        "INSERT INTO ground_unattended_raw_files VALUES (?, ?, ?)",
        ("raw-1", "fleet_ping/referenced.ndjson", ""),
    )
    connection.commit()
    connection.close()

    result = audit(root)

    assert result["status"] == "PASS_PARTIAL"
    assert result["physical_file_count"] == 2
    assert result["registry_record_count"] == 1
    assert result["effective_reference_count"] == 1
    assert result["orphaned_physical_file_count"] == 1
