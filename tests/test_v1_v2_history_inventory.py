from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from scripts.storage.inventory_v1_v2_history import inventory_v1_v2_history


def _database(path: Path, schema: str, rows: list[tuple] = ()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)
        if rows:
            connection.executemany("INSERT INTO events VALUES (?, ?)", rows)


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_inventory_binds_v1_sources_to_v2_four_database_targets_without_writes(
    tmp_path: Path,
) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    devices = v1 / "sites" / "legacy-site" / "db" / "devices.db"
    tasks = v1 / "sites" / "legacy-site" / "db" / "tasks.db"
    _database(
        devices,
        """
        CREATE TABLE ac_fit_ap_resource_history (id INTEGER PRIMARY KEY, ap_uuid TEXT, collected_at TEXT);
        CREATE TABLE ac_station_online_summary_history (id INTEGER PRIMARY KEY, station_id TEXT, collected_at TEXT);
        INSERT INTO ac_fit_ap_resource_history VALUES (1, 'ap-1', '2026-12-24T00:00:00Z');
        """,
    )
    _database(
        tasks,
        """
        CREATE TABLE task_events (id INTEGER PRIMARY KEY, payload TEXT);
        CREATE TABLE task_results (id INTEGER PRIMARY KEY, payload TEXT);
        """,
    )
    external = v1 / "sites" / "legacy-site" / "db" / "history" / "catalog.db"
    _database(external, "CREATE TABLE old_catalog (id INTEGER PRIMARY KEY);")

    for name in ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        path = v2 / "101" / name
        _database(path, "CREATE TABLE site_meta (site_id TEXT PRIMARY KEY);")
    history = v2 / "101" / "history.sqlite3"
    with sqlite3.connect(history) as connection:
        connection.execute(
            "CREATE TABLE collection_history_index (task_id TEXT, session_id TEXT)"
        )
        connection.execute("INSERT INTO collection_history_index VALUES ('t1', 's1')")
    raw = v2 / "101" / "raw" / "syslog" / "r1.raw"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"raw")

    before = {path: _hash(path) for path in (devices, tasks, external, history, raw)}
    report = inventory_v1_v2_history(v1, v2)

    legacy = report["legacy_sites"][0]
    assert legacy["legacy_history_tables"] == [
        "ac_fit_ap_resource_history",
        "ac_station_online_summary_history",
    ]
    assert legacy["task_history_sources"] == ["task_events", "task_results"]
    assert legacy["external_history_files"] == ["db/history/catalog.db"]
    product = report["v2_sites"][0]
    assert product["target_contract"]["four_databases_present"] is True
    assert product["history_tables"] == ["collection_history_index"]
    assert product["raw_files"] == ["raw/syslog/r1.raw"]
    assert report["summary"]["v1_to_v2_import_entrypoint_present"] is False
    assert report["read_only"] is True
    assert {path: _hash(path) for path in before} == before


def test_inventory_reports_missing_v2_database_instead_of_guessing_a_target(
    tmp_path: Path,
) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _database(
        v1 / "sites" / "s" / "db" / "devices.db",
        "CREATE TABLE device_facts_history (id INTEGER PRIMARY KEY);",
    )
    _database(v1 / "sites" / "s" / "db" / "tasks.db", "CREATE TABLE task_events (id INTEGER PRIMARY KEY);")
    for name in ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3"):
        _database(v2 / "7" / name, "CREATE TABLE site_meta (site_id TEXT PRIMARY KEY);")

    report = inventory_v1_v2_history(v1, v2)
    product = report["v2_sites"][0]
    assert product["missing_or_unreadable"] == ["history.sqlite3"]
    assert product["target_contract"]["four_databases_present"] is False
    assert report["summary"]["legacy_history_source_tables"] == ["device_facts_history", "task_events"]
