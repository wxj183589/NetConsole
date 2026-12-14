from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from scripts.maintenance import reconcile_raw_orphans as tool


def test_reconcile_raw_orphans_hashes_and_keeps_ambiguous_files_unmigrated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    source = site / "files" / "ground"
    source.mkdir(parents=True)
    first = source / "one.jsonl"
    first.write_text(
        json.dumps({"event_time": "2026-12-01T00:00:00Z", "facility": "local", "message": "syslog"}) + "\n",
        encoding="utf-8",
    )
    duplicate = source / "two.jsonl.gz"
    with gzip.open(duplicate, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"event_time": "2026-12-01T01:00:00Z", "facility": "local", "message": "syslog"}) + "\n")
    audit = tmp_path / "audit.json"
    audit.write_text(
        json.dumps({"site_root": str(site), "references": [], "orphaned_physical_files": [str(first), str(duplicate)]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "TEST_ROOT", tmp_path / "test-data")
    result = tool.reconcile(site, audit)
    assert result["orphan_file_count"] == 2
    assert result["hashed_file_count"] == 2
    assert result["classified_candidate_count"] == 2
    assert result["migration_eligible_count"] == 0
    assert all(item["registry_relation"] == "ORPHANED_FROM_SELECTED_REGISTRIES" for item in result["files"])
    assert all(item["business_relation"] == "NOT_PROVEN" for item in result["files"])
    assert all(item["migration_eligible"] is False for item in result["files"])
    assert all(item["content_time_range"]["start"] for item in result["files"])
