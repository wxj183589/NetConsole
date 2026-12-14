"""隔离 DataRoot Schema 重建工具的安全契约。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from scripts.maintenance import rebuild_site_data as tool


def _source_fixture(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    database = source / "sites" / "site-a" / "db" / "devices.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(
            """
            CREATE TABLE devices (
                device_uuid TEXT NOT NULL,
                name TEXT NOT NULL,
                primary_address TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE history_state (
                key TEXT PRIMARY KEY,
                state_json TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO devices "
            "(device_uuid, name, primary_address, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("device-a", "Synthetic device", "192.0.2.10", "2026-01-01", "2026-01-01"),
        )
        connection.execute(
            "INSERT INTO history_state (key, state_json) VALUES (?, ?)",
            ("legacy", "{\"value\": 1}"),
        )
        connection.commit()
    (source / "config").mkdir(parents=True, exist_ok=True)
    (source / "config" / "storage-manifest.json").write_text(
        json.dumps(
            {
                "format_version": 1,
                "data_root": str(source),
                "created_at": "2026-01-01T00:00:00Z",
                "last_opened_at": "2026-01-01T00:00:00Z",
                "installation_id": "synthetic-source",
                "schema_version": 1,
                "minimum_app_version": "1.5.26",
                "last_opened_app_version": "1.5.26",
                "last_migration_time": "",
                "migration_id": "",
            }
        ),
        encoding="utf-8",
    )
    raw = source / "sites" / "site-a" / "files" / "rail_transit" / "raw" / "sample.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text('{"device":"device-a"}\n', encoding="utf-8")
    (source / "runtime_mode.json").write_text(
        json.dumps(
            {
                "mode": "development",
                "created_from": "pytest",
                "created_time": "2026-01-01T00:00:00Z",
                "readonly_warning": False,
            }
        ),
        encoding="utf-8",
    )
    (source / "sites" / "site-a" / "site_meta.json").write_text(
        json.dumps(
            {
                "site_id": "site-a",
                "site_uuid": "site-a-uuid",
                "display_name": "Fixture Site A",
                "line_name": "Fixture Line",
                "system_type": "PIS",
                "ssh_relay_enabled": True,
                "ssh_relay_host": "192.0.2.20",
                "ssh_relay_port": 22,
                "ssh_relay_username": "relay-user",
                "ssh_relay_credential_ref": "fixture-credential-ref",
                "ssh_relay_revision": "fixture-revision",
            }
        ),
        encoding="utf-8",
    )
    return source


def test_discover_and_rebuild_preserve_current_schema_rows_and_raw_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_fixture(tmp_path)
    manifest = tool.discover(source, hash_mode="all")
    assert manifest["source_safety_status"] == "PASS"
    assert manifest["sites"][0]["migration_status"] == "READY_FOR_ISOLATED_PLAN"

    isolated_root = tmp_path / "isolated"
    monkeypatch.setattr(tool, "CANONICAL_TEST_ROOT", isolated_root)
    report = tool.rebuild(
        manifest,
        site_id="site-a",
        target=isolated_root / "site-a-rebuilt",
    )

    assert report["status"] == "PASS"
    target = isolated_root / "site-a-rebuilt"
    with closing(sqlite3.connect(target / "sites" / "site-a" / "db" / "devices.db")) as connection:
        assert connection.execute(
            "SELECT device_uuid, name FROM devices"
        ).fetchall() == [("device-a", "Synthetic device")]
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_state'"
        ).fetchone() is None
    copied_raw = target / "sites" / "site-a" / "files" / "rail_transit" / "raw" / "sample.jsonl"
    assert copied_raw.read_text(encoding="utf-8") == '{"device":"device-a"}\n'
    assert list((target / "migrations").glob("*.json"))
    assert list((target / "migrations" / "legacy-evidence").rglob("history_state.jsonl"))
    storage_manifest = json.loads(
        (target / "config" / "storage-manifest.json").read_text(encoding="utf-8")
    )
    assert storage_manifest["data_root"] == str(target)
    site_metadata = json.loads(
        (target / "sites" / "site-a" / "site_meta.json").read_text(encoding="utf-8")
    )
    assert site_metadata["site_id"] == "site-a"
    assert site_metadata["site_uuid"] == "site-a-uuid"
    assert site_metadata["display_name"] == "Fixture Site A"
    assert site_metadata["line_name"] == "Fixture Line"
    assert site_metadata["ssh_relay_enabled"] is True
    assert site_metadata["ssh_relay_credential_ref"] == "fixture-credential-ref"


def test_discover_site_directory_uses_parent_dataroot_provenance(
    tmp_path: Path,
) -> None:
    source = _source_fixture(tmp_path)

    manifest = tool.discover(source / "sites" / "site-a", hash_mode="none")

    assert manifest["source_root"] == str(source)
    assert manifest["source_safety_status"] == "PASS"
    assert manifest["sites"][0]["source_data_root"] == str(source)
    assert manifest["sites"][0]["source_root"] == str(source / "sites" / "site-a")


def test_rebuild_refuses_sidecar_source_and_never_publishes_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_fixture(tmp_path)
    sidecar = source / "sites" / "site-a" / "db" / "devices.db-wal"
    sidecar.write_bytes(b"unverified sidecar")
    manifest = tool.discover(source, hash_mode="databases")
    assert manifest["sites"][0]["migration_status"] == "BLOCKED"

    isolated_root = tmp_path / "isolated"
    monkeypatch.setattr(tool, "CANONICAL_TEST_ROOT", isolated_root)
    with pytest.raises(tool.RebuildError, match="migration-ready"):
        tool.rebuild(
            manifest,
            site_id="site-a",
            target=isolated_root / "blocked",
        )
    assert not (isolated_root / "blocked").exists()


def test_rebuild_supports_explicit_site_id_remap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_fixture(tmp_path)
    manifest = tool.discover(source, hash_mode="databases")
    isolated_root = tmp_path / "isolated"
    monkeypatch.setattr(tool, "CANONICAL_TEST_ROOT", isolated_root)

    report = tool.rebuild(
        manifest,
        site_id="site-a",
        target_site_id="renamed-site",
        target=isolated_root / "renamed",
    )
    assert report["status"] == "PASS"


def test_discover_blocks_production_marker_even_when_database_is_consistent(
    tmp_path: Path,
) -> None:
    source = _source_fixture(tmp_path)
    marker = json.loads((source / "runtime_mode.json").read_text(encoding="utf-8"))
    marker["mode"] = "production"
    (source / "runtime_mode.json").write_text(
        json.dumps(marker), encoding="utf-8"
    )
    manifest = tool.discover(source, hash_mode="none")
    assert manifest["source_safety_status"] == "BLOCKED_PRODUCTION_SOURCE"
    assert manifest["sites"][0]["migration_status"] == "BLOCKED"


def test_historical_readonly_source_allowlist_excludes_live_and_d1211_roots() -> None:
    assert tool._historical_readonly_source_allowed("D:/NetConsoleData-124")
    assert tool._historical_readonly_source_allowed(
        "D:/NetConsoleData-Backup-1.5.23-20261208-2220"
    )
    assert not tool._historical_readonly_source_allowed("D:/NetConsoleData")
    assert not tool._historical_readonly_source_allowed("D:/NetConsoleData-dev")
    assert not tool._historical_readonly_source_allowed("D:/NetConsoleData-1211")


def test_rebuild_is_idempotence_guarded_and_failure_removes_only_its_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_fixture(tmp_path)
    manifest = tool.discover(source, hash_mode="databases")
    isolated_root = tmp_path / "isolated"
    monkeypatch.setattr(tool, "CANONICAL_TEST_ROOT", isolated_root)
    target = isolated_root / "site-a-rebuilt"
    tool.rebuild(manifest, site_id="site-a", target=target)
    with pytest.raises(tool.RebuildError, match="already exists"):
        tool.rebuild(manifest, site_id="site-a", target=target)
    assert target.is_dir()

    unsupported = source / "sites" / "site-a" / "files" / "unsupported.sqlite"
    with closing(sqlite3.connect(unsupported)) as connection:
        connection.execute("CREATE TABLE legacy(value TEXT)")
        connection.commit()
    blocked_manifest = tool.discover(source, hash_mode="databases")
    failed_target = isolated_root / "failed"
    assert blocked_manifest["sites"][0]["migration_status"] == "BLOCKED"
    with pytest.raises(tool.RebuildError, match="migration-ready"):
        tool.rebuild(blocked_manifest, site_id="site-a", target=failed_target)
    assert not failed_target.exists()
    assert not list(isolated_root.glob(".failed.staging-*"))


def test_domain_initializers_create_current_schema_without_copying_old_sqlite(
    tmp_path: Path,
) -> None:
    target = tmp_path / "target"
    paths = tool._initialize_target(target, "site-a", "Site A")
    assert json.loads(paths.runtime_mode_path.read_text(encoding="utf-8"))["mode"] == "development"
    domain_paths = {
        "mesh_catalog": paths.site_files_dir("site-a") / "rail_transit" / "mr_raw_mesh" / "catalog.sqlite",
        "mesh_parsed": paths.site_files_dir("site-a") / "rail_transit" / "mr_raw_mesh" / "mr-1" / "mesh.sqlite",
        "vehicle_mr_online": paths.online_mr_root("site-a") / "parsed" / "vehicle_mr_online.sqlite",
        "online_mr_parsed": paths.online_mr_root("site-a") / "mr-1" / "sessions" / "session-1" / "parsed" / "online_diagnosis.sqlite",
        "history_catalog": paths.site_db_path("site-a").parent / "history" / "catalog.db",
        "history_shard": paths.site_db_path("site-a").parent / "history" / "devices-2026-01.db",
    }
    for domain, database in domain_paths.items():
        tool._initialize_domain_database(
            paths,
            site_id="site-a",
            target_db=database,
            domain=domain,
        )
        assert database.is_file(), domain
        with closing(sqlite3.connect(database)) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        assert tables, domain


def test_online_schema_metadata_is_rebuilt_by_current_initializer() -> None:
    assert "online_schema_meta" in tool.SKIP_METADATA_TABLES
    assert "history_storage_metadata" in tool.UPSERT_TABLES


def test_partial_rebuild_requires_explicit_pass_database_and_records_exclusions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_fixture(tmp_path)
    unsupported = source / "sites" / "site-a" / "files" / "legacy.sqlite"
    with closing(sqlite3.connect(unsupported)) as connection:
        connection.execute("CREATE TABLE legacy(value TEXT)")
        connection.commit()
    manifest = tool.discover(source, hash_mode="databases")
    assert manifest["sites"][0]["migration_status"] == "BLOCKED"
    isolated_root = tmp_path / "isolated"
    monkeypatch.setattr(tool, "CANONICAL_TEST_ROOT", isolated_root)
    report = tool.rebuild(
        manifest,
        site_id="site-a",
        target=isolated_root / "partial",
        database_paths=["db/devices.db"],
    )
    assert report["migration_scope"] == "PARTIAL_EXPLICIT_DATABASES"
    assert report["selected_database_paths"] == ["db/devices.db"]
    assert report["excluded_database_paths"] == ["files/legacy.sqlite"]
