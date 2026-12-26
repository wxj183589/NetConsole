from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_imported_quick_ping_history import (
    ImportedQuickPingEvent,
    ImportedQuickPingFact,
    ImportedQuickPingRunTotal,
    create_import_tables,
    read_imported_quick_ping_history,
    write_imported_quick_ping_history,
)
from scripts.storage import import_v1_quick_ping_history as importer


def _fact(*, role="PRIMARY", address="198.51.100.10"):
    return ImportedQuickPingFact(
        "synthetic-v1", "run-1", 67, 1, 741, 96, role, address,
        "2026-12-17T18:39:21.827+08:00", "2026-12-17T18:40:00.000+08:00", "INTERRUPTED",
        12, 12, 10, 2, 141.5, 10.0, 14.15, 20.0, "2026-12-17T18:39:59.000+08:00",
    )


def _event():
    return ImportedQuickPingEvent(
        "synthetic-v1", "run-1", 1, "STARTED", "RUNNING", "2026-12-17T18:39:13.948+08:00",
    )


def _run_total():
    return ImportedQuickPingRunTotal(
        "synthetic-v1", "run-1", "2026-12-17T18:39:13.948+08:00", "2026-12-17T20:00:00.000+08:00",
        "INTERRUPTED", 44_543, 44_543, 34_178, 10_365, 1_186_294.66, 1.93, 930.0,
        "2026-12-17T19:53:36.486+08:00",
    )


def _write(db, fact=None):
    create_import_tables(db)
    return write_imported_quick_ping_history(
        db, import_id="import-1", source_index_sha256="a" * 64,
        source_devices_sha256="b" * 64, facts=(fact or _fact(),), run_totals=(_run_total(),), events=(_event(),),
        imported_at="2026-12-26T00:00:00+00:00",
    )


def test_history_without_import_tables_reads_empty_without_mutation():
    with closing(sqlite3.connect(":memory:")) as db:
        result = read_imported_quick_ping_history(
            db, site_id=1, start_time="2026-12-17T00:00:00Z", end_time="2026-12-18T00:00:00Z",
            current_addresses={},
        )
        assert result == {
            "origin": "IMPORTED_V1", "facts": [], "run_totals": [], "events": [],
            "conflict_count": 0, "complete": True, "truncated_sources": [],
        }
        assert db.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table'").fetchone() == (0,)


def test_import_is_idempotent_and_reports_address_row_drift():
    with closing(sqlite3.connect(":memory:")) as db, db:
        assert _write(db) is True
        assert _write(db) is False
        result = read_imported_quick_ping_history(
            db, site_id=1, start_time="2026-12-17T00:00:00Z", end_time="2026-12-18T00:00:00Z",
            current_addresses={96: (741, "PRIMARY", "198.51.100.11")},
        )
        assert result["facts"][0]["mapping_status"] == "CONFLICT"
        assert result["conflict_count"] == 1
        assert len(result["events"]) == 1
        assert result["run_totals"][0]["raw_samples"] == 44_543


def test_retry_with_changed_mapping_or_content_is_rejected():
    with closing(sqlite3.connect(":memory:")) as db, db:
        _write(db)
        with pytest.raises(ValueError, match="conflicts"):
            _write(db, _fact(role="BACKUP"))


def test_imported_rows_are_separate_from_native_quick_ping_facts():
    with closing(sqlite3.connect(":memory:")) as db, db:
        db.execute("CREATE TABLE quick_ping_facts (session_id INTEGER PRIMARY KEY)")
        _write(db)
        assert db.execute("SELECT COUNT(*) FROM quick_ping_facts").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM v1_imported_quick_ping_facts").fetchone() == (1,)


def test_history_reads_events_from_each_import_for_the_v2_site():
    with closing(sqlite3.connect(":memory:")) as db, db:
        _write(db)
        second_fact = ImportedQuickPingFact(
            "synthetic-v2", "run-2", 68, 1, 742, 97, "BACKUP", "198.51.100.11",
            "2026-12-17T18:39:21.827+08:00", "2026-12-17T18:40:00.000+08:00", "INTERRUPTED",
            5, 5, 4, 1, 50.0, 5.0, 12.5, 20.0, "2026-12-17T18:39:59.000+08:00",
        )
        second_event = ImportedQuickPingEvent(
            "synthetic-v2", "run-2", 2, "STOPPED", "INTERRUPTED", "2026-12-17T18:40:00.000+08:00",
        )
        write_imported_quick_ping_history(
            db, import_id="import-2", source_index_sha256="c" * 64, source_devices_sha256="d" * 64,
            facts=(second_fact,), run_totals=(), events=(second_event,),
            imported_at="2026-12-26T00:00:00+00:00",
        )
        result = read_imported_quick_ping_history(
            db, site_id=1, start_time="2026-12-17T00:00:00Z", end_time="2026-12-18T00:00:00Z",
            current_addresses={96: (741, "PRIMARY", "198.51.100.10"), 97: (742, "BACKUP", "198.51.100.11")},
        )
        assert len(result["facts"]) == 2
        assert len(result["events"]) == 2


def test_history_identifies_every_capped_result_section_as_incomplete():
    facts = tuple(
        replace(_fact(), source_run_id=f"run-{index}", source_device_id=1000 + index,
                v2_device_id=2000 + index, v2_address_id=3000 + index)
        for index in range(1001)
    )
    run_totals = tuple(replace(_run_total(), source_run_id=f"run-{index}") for index in range(1001))
    events = tuple(
        replace(_event(), source_run_id=f"run-{index}", source_event_id=index)
        for index in range(2001)
    )
    with closing(sqlite3.connect(":memory:")) as db, db:
        create_import_tables(db)
        write_imported_quick_ping_history(
            db, import_id="import-large", source_index_sha256="a" * 64,
            source_devices_sha256="b" * 64, facts=facts, run_totals=run_totals, events=events,
            imported_at="2026-12-26T00:00:00+00:00",
        )
        result = read_imported_quick_ping_history(
            db, site_id=1, start_time="2026-12-17T00:00:00Z", end_time="2026-12-18T00:00:00Z",
            current_addresses={},
        )
    assert result["complete"] is False
    assert result["truncated_sources"] == ["facts", "events", "run_totals"]
    assert len(result["facts"]) == 1000
    assert len(result["run_totals"]) == 1000
    assert len(result["events"]) == 2000


def test_import_rejects_test_history_symlink_resolving_outside_run_root(tmp_path, monkeypatch):
    allowed_root = tmp_path / "test-data" / "NetConsole" / "_runs"
    allowed_root.mkdir(parents=True)
    outside_history = tmp_path / "outside-history.sqlite"
    outside_history.touch()
    linked_history = allowed_root / "linked-history.sqlite"
    try:
        linked_history.symlink_to(outside_history)
    except OSError:
        pytest.skip("creating test symlinks is unavailable on this platform")

    monkeypatch.setattr(importer, "runtime_mode", lambda: importer.RuntimeMode.TEST)
    monkeypatch.setattr(importer, "test_data_root_base", lambda workspace: allowed_root.parent)
    with pytest.raises(ValueError, match="Workspace TEST run root"):
        importer.import_v1_quick_ping_history(
            index=Path("missing-index.sqlite"), devices=Path("missing-devices.sqlite"),
            static=Path("missing-static.sqlite"), test_history=linked_history, test_site_id=1,
        )
