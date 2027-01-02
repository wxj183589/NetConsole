from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from scripts.storage import inventory_v1_v2_history as inventory
from scripts.storage.inventory_v1_v2_history import HistoryInventoryError, inventory_v1_v2_history

from netconsole.storage import quiescent_sqlite
from netconsole.storage.quiescent_sqlite import QuiescentSqliteError, read_quiescent_sqlite


@pytest.fixture(autouse=True)
def _isolate_machine_root(monkeypatch):
    monkeypatch.setattr(inventory, "read_machine_data_root", lambda: None)


def _database(path: Path, schema: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(schema)


def _v2_database(path: Path, *, site_id: int, domain: str, version: int = 3) -> None:
    _database(
        path,
        "CREATE TABLE site_meta (site_id INTEGER NOT NULL, domain TEXT NOT NULL, version INTEGER NOT NULL);"
        f" INSERT INTO site_meta VALUES ({site_id}, '{domain}', {version});",
    )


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
    with closing(sqlite3.connect(history)) as connection, connection:
        connection.execute(
            "CREATE TABLE collection_history_index (task_id TEXT, session_id TEXT)"
        )
        connection.execute("INSERT INTO collection_history_index VALUES ('t1', 's1')")
        for table in (
            "config_snapshot_facts", "heartbeat_facts", "heartbeat_test_facts_v1",
            "mr_mesh_switch_history_facts", "quick_ping_completion_evidence",
            "quick_ping_facts", "syslog_facts",
        ):
            connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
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
    assert product["history_tables"] == [
        "collection_history_index",
        "config_snapshot_facts",
        "heartbeat_facts",
        "heartbeat_test_facts_v1",
        "mr_mesh_switch_history_facts",
        "quick_ping_completion_evidence",
        "quick_ping_facts",
        "syslog_facts",
    ]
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
    assert report["summary"]["v2_database_status_counts"] == {"PASS": 3, "MISSING": 1}


def test_inventory_accepts_only_matching_v2_four_database_identity(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _database(
        v1 / "sites" / "s" / "db" / "devices.db",
        "CREATE TABLE device_facts_history (id INTEGER PRIMARY KEY);",
    )
    _database(v1 / "sites" / "s" / "db" / "tasks.db", "CREATE TABLE task_events (id INTEGER PRIMARY KEY);")
    site = v2 / "42"
    for name in ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        _v2_database(site / name, site_id=42, domain=Path(name).stem)
    with closing(sqlite3.connect(site / "history.sqlite3")) as connection, connection:
        connection.execute("CREATE TABLE collection_history_index (task_id TEXT)")

    product = inventory_v1_v2_history(v1, v2)["v2_sites"][0]
    assert product["target_contract"]["four_database_identity_valid"] is True
    assert product["identity_mismatches"] == []
    assert all(item["identity"]["status"] == "PASS" for item in product["databases"].values())


@pytest.mark.parametrize(
    ("database", "site_id", "domain", "version"),
    [
        ("static.sqlite3", 7, "dynamic", 3),
        ("tasks.sqlite3", 7, "tasks", 2),
    ],
)
def test_inventory_rejects_swapped_or_old_v2_database_identity(
    tmp_path: Path, database: str, site_id: int, domain: str, version: int,
) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    _database(v1 / "sites" / "s" / "db" / "devices.db", "CREATE TABLE device_facts_history (id INTEGER PRIMARY KEY);")
    _database(v1 / "sites" / "s" / "db" / "tasks.db", "CREATE TABLE task_events (id INTEGER PRIMARY KEY);")
    site = v2 / "7"
    for name in ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        metadata = (site_id, domain, version) if name == database else (7, Path(name).stem, 3)
        _v2_database(site / name, site_id=metadata[0], domain=metadata[1], version=metadata[2])

    product = inventory_v1_v2_history(v1, v2)["v2_sites"][0]
    assert product["target_contract"]["four_databases_present"] is True
    assert product["target_contract"]["four_database_identity_valid"] is False
    assert product["identity_mismatches"] == [database]
    assert product["databases"][database]["identity"]["status"] == "MISMATCH"


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path, Path]:
    v1, v2 = tmp_path / "v1 # %", tmp_path / "v2"
    database = v1 / "sites" / "one" / "db" / "devices.db"
    _database(database, "CREATE TABLE device_facts_history (id INTEGER PRIMARY KEY);")
    v2.mkdir()
    return v1, v2, database


def _arguments(v1: Path, v2: Path, output: Path) -> list[str]:
    return ["--v1-root", str(v1), "--v2-root", str(v2), "--output", str(output)]


def test_cli_only_creates_a_new_report_outside_both_roots(roots, tmp_path: Path, capsys) -> None:
    v1, v2, database = roots
    before = _hash(database)
    existing = tmp_path / "existing.json"
    existing.write_text("keep", encoding="utf-8")
    for output in (database, v1 / "new.json", v2 / "new.json", existing):
        with pytest.raises(SystemExit) as error:
            inventory.main(_arguments(v1, v2, output))
        assert error.value.code == 2
        assert "outside both data roots" in (stderr := capsys.readouterr().err) or "already exists" in stderr
    assert _hash(database) == before
    assert existing.read_text(encoding="utf-8") == "keep"
    assert not (v1 / "new.json").exists()
    assert not (v2 / "new.json").exists()

    report = tmp_path / "new.json"
    assert inventory.main(_arguments(v1, v2, report)) == 0
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["legacy_sites"][0]["databases"]["devices.db"]["status"] == "PASS"


def test_exclusive_output_preserves_file_created_after_final_validation(roots, tmp_path, monkeypatch) -> None:
    v1, v2, _ = roots
    output = tmp_path / "report.json"
    validate = inventory._validated_output
    calls = 0

    def race(*args):
        nonlocal calls
        candidate = validate(*args)
        calls += 1
        if calls == 2:
            candidate.write_text("other writer", encoding="utf-8")
        return candidate

    monkeypatch.setattr(inventory, "_validated_output", race)
    with pytest.raises(SystemExit):
        inventory.main(_arguments(v1, v2, output))
    assert calls == 2
    assert output.read_text(encoding="utf-8") == "other writer"


@contextmanager
def _directory_link(link: Path, target: Path):
    if os.name == "nt":
        from _winapi import CreateJunction

        CreateJunction(str(target), str(link))
        try:
            yield
        finally:
            link.rmdir()
    else:
        link.symlink_to(target, target_is_directory=True)
        try:
            yield
        finally:
            link.unlink()


def test_linked_root_ancestor_and_output_parent_are_rejected(roots, tmp_path, capsys) -> None:
    v1, v2, _ = roots
    alias = tmp_path / "alias"
    with _directory_link(alias, v1.parent):
        with pytest.raises(HistoryInventoryError, match="symlink or reparse point"):
            inventory_v1_v2_history(alias / v1.name, v2)
        with pytest.raises(SystemExit):
            inventory.main(_arguments(v1, v2, alias / "hidden.json"))
    assert "symlink or reparse point" in capsys.readouterr().err
    assert not (tmp_path / "hidden.json").exists()


@pytest.mark.parametrize("subtree", ["sites/two/db", "sites/one/files/rail_transit/online_mr/nested", "v1_history", "v2_raw"])
def test_linked_inventory_subtree_is_rejected(roots, tmp_path, subtree) -> None:
    v1, v2, database = roots
    outside = tmp_path / "outside"
    _database(outside / "devices.db", "CREATE TABLE secret (id INTEGER PRIMARY KEY);")
    if subtree == "v1_history":
        link = database.parent / "history"
    elif subtree == "v2_raw":
        link = v2 / "7" / "raw" / "nested"
    else:
        link = v1 / subtree
    link.parent.mkdir(parents=True, exist_ok=True)
    with _directory_link(link, outside):
        if subtree == "sites/two/db":
            with pytest.raises(HistoryInventoryError, match="symlink or reparse point"):
                inventory_v1_v2_history(v1, v2)
            with pytest.raises(QuiescentSqliteError, match="symlink or reparse point"):
                read_quiescent_sqlite(link / "devices.db", lambda _conn: pytest.fail("opened alias"))
        else:
            with pytest.raises(HistoryInventoryError, match="symlink or reparse point"):
                inventory_v1_v2_history(v1, v2)


def test_production_overlap_is_rejected_before_directory_inspection(roots, monkeypatch) -> None:
    v1, v2, _ = roots
    monkeypatch.setattr(inventory, "_protected_roots", lambda: (v1,))
    monkeypatch.setattr(inventory, "_path_stat", lambda _path: pytest.fail("inspected production"))
    with pytest.raises(HistoryInventoryError, match="production data root"):
        inventory_v1_v2_history(v1 / "sites", v2)


def _database_result(v1, v2):
    return inventory_v1_v2_history(v1, v2)["legacy_sites"][0]["databases"]["devices.db"]


@pytest.mark.parametrize("suffix", [
    "-wal", "-journal",
    pytest.param("-shm", marks=pytest.mark.skipif(os.name == "nt", reason="Windows pins SHM")),
])
def test_nonempty_sidecars_block_sqlite_open(roots, monkeypatch, suffix) -> None:
    v1, v2, database = roots
    sidecar = database.with_name(database.name + suffix)
    sidecar.write_bytes(b"active")
    monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: pytest.fail("opened active database"))
    result = _database_result(v1, v2)
    assert result["status"] == "BLOCKED"
    assert suffix in result["error"]
    assert result["tables"] == []
    assert sidecar.read_bytes() == b"active"


def test_idle_wal_mode_has_no_new_sidecars_and_closes_connection(roots, monkeypatch) -> None:
    v1, v2, database = roots
    connect = sqlite3.connect
    with closing(connect(database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    before = {p.name: _hash(p) for p in database.parent.iterdir()}
    readers = []

    def track(filename, **kwargs):
        assert filename == database.as_uri() + "?mode=ro&immutable=1"
        reader = connect(filename, **kwargs)
        readers.append(reader)
        return reader

    monkeypatch.setattr(sqlite3, "connect", track)
    assert _database_result(v1, v2)["status"] == "PASS"
    assert {p.name: _hash(p) for p in database.parent.iterdir()} == before
    assert len(readers) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        readers[0].execute("SELECT 1")


def test_live_wal_is_not_mistaken_for_checkpointed_history(roots) -> None:
    v1, v2, database = roots
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("INSERT INTO device_facts_history VALUES (1)")
        writer.commit()
        wal = database.with_name(database.name + "-wal")
        assert wal.stat().st_size > 0
        before = {p.name: _hash(p) for p in database.parent.iterdir()}
        result = _database_result(v1, v2)
        assert result["status"] == "BLOCKED"
        assert "-wal" in result["error"]
        assert result["tables"] == []
        assert {p.name: _hash(p) for p in database.parent.iterdir()} == before
    result = _database_result(v1, v2)
    assert result["status"] == "PASS"
    assert result["tables"][0]["rows"] == 1


def test_database_change_during_read_discards_all_rows(roots, monkeypatch) -> None:
    v1, v2, database = roots
    snapshot = quiescent_sqlite._snapshot
    read_started = False
    connect = sqlite3.connect

    def mark_read_started(*args, **kwargs):
        nonlocal read_started
        read_started = True
        return connect(*args, **kwargs)

    def drift(path, *, windows):
        observed = snapshot(path, windows=windows)
        if read_started:
            stamp = observed[database]
            observed[database] = (*stamp[:-1], stamp[-1] + 1)
        return observed

    monkeypatch.setattr(sqlite3, "connect", mark_read_started)
    monkeypatch.setattr(quiescent_sqlite, "_snapshot", drift)
    result = _database_result(v1, v2)
    assert result["status"] == "BLOCKED"
    assert "changed during read" in result["error"]
    assert result["tables"] == []


def test_business_indexes_and_archives_are_counted_separately_from_site_backups(roots) -> None:
    v1, v2, database = roots
    site = database.parent.parent
    index = "files/rail_transit/ground_unattended/index.sqlite"
    catalog = "files/rail_transit/mr_raw_mesh/catalog.sqlite"
    _database(site / index, "CREATE TABLE ground_unattended_runs(id); INSERT INTO ground_unattended_runs VALUES (1);")
    _database(site / catalog, "CREATE TABLE mesh_session_index(id); INSERT INTO mesh_session_index VALUES (1), (2);")
    for folder in ("rail_transit/ground_unattended/archives", "network_tools/toolbox", "backups"):
        target = site / "files" / folder / "private-name.GZ"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"opaque")
    wal = Path(str(site / catalog) + "-wal")
    wal.write_bytes(b"pending")
    legacy = inventory_v1_v2_history(v1, v2)["legacy_sites"][0]
    assert not legacy["external_history_files"]
    assert legacy["source_contract"]["external_history_store_present"] is True
    assert legacy["business_indexes"][index]["tables"][0]["rows"] == 1
    assert legacy["business_indexes"][catalog]["status"] == "BLOCKED"
    assert legacy["business_indexes"][catalog]["tables"] == []
    groups = legacy["business_files"]
    assert groups["files/rail_transit/ground_unattended"][".gz"] == {"files": 1, "bytes": 6}
    assert groups["files/network_tools/toolbox"][".gz"] == {"files": 1, "bytes": 6}
    assert "files/backups" not in groups and "private-name" not in str(groups)
    assert wal.read_bytes() == b"pending"
