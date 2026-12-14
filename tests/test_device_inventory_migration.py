from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.database import Database
from scripts.maintenance.device_inventory_migration import (
    DeviceMigrationError,
    build_device_mapping,
    migrate_device_database,
)


def test_build_device_mapping_does_not_merge_duplicate_mac() -> None:
    rows = [
        {"id": 1, "device_uuid": "", "name": "SW-1", "mac_address": "0011-2233-4455", "primary_address": "10.0.0.1", "device_type": "SW"},
        {"id": 2, "device_uuid": "", "name": "SW-2", "mac_address": "00:11:22:33:44:55", "primary_address": "10.0.0.2", "device_type": "SW"},
    ]

    _mapped, _identity_map, report = build_device_mapping(rows, {}, site_id="site-a")

    assert report["mapped_device_count"] == 0
    assert report["duplicate_count"] == 1
    assert {item["reason"] for item in report["skipped"]} == {"DUPLICATE_STRONG_IDENTITY"}


def test_migrate_device_database_maps_latest_required_defaults(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "target.db"
    source_uuid = str(uuid.uuid4())
    with closing(sqlite3.connect(source)) as connection:
        connection.executescript(
            """
            CREATE TABLE devices(
                id INTEGER PRIMARY KEY,
                device_uuid TEXT,
                name TEXT,
                mac_address TEXT,
                primary_address TEXT,
                device_type TEXT,
                device_vendor TEXT,
                project_phase TEXT,
                work_scope_status TEXT,
                debugging_status TEXT,
                created_at TEXT,
                updated_at TEXT,
                station_id TEXT,
                station TEXT
            );
            CREATE TABLE device_facts(
                id INTEGER PRIMARY KEY,
                device_uuid TEXT,
                serial_number TEXT,
                mac_address TEXT,
                model TEXT,
                sysname TEXT
            );
            """
        )
        connection.execute(
            "INSERT INTO devices VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, source_uuid, "交换机", "0011-2233-4455", "10.0.0.1", "SW", "H3C", "phase_1", "included", None, "2026-01-01", "2026-01-02", "station:one", "测试站"),
        )
        connection.execute(
            "INSERT INTO device_facts VALUES(?,?,?,?,?,?)",
            (1, source_uuid, "SN-1", "0011-2233-4455", "S5560", "SW-1"),
        )
        connection.commit()
    Database(target).initialize()

    report = migrate_device_database(
        source,
        target,
        site_id="site-a",
        target_site_id="site-a",
    )

    assert report["mapped_device_count"] == 1
    with closing(sqlite3.connect(target)) as connection:
        row = connection.execute(
            "SELECT device_uuid, mac_address, normalized_primary_address, debugging_status FROM devices"
        ).fetchone()
        engineering = connection.execute(
            "SELECT device_uuid, station_id, station_name, project_phase FROM rail_device_engineering"
        ).fetchone()
    assert row == (source_uuid, "00:11:22:33:44:55", "10.0.0.1", "unspecified")
    assert engineering == (source_uuid, "station:one", "测试站", "phase_1")


def test_migrate_device_database_fails_closed_for_unmapped_row(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "target.db"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute(
            "CREATE TABLE devices(id INTEGER PRIMARY KEY, name TEXT, primary_address TEXT, device_type TEXT)"
        )
        connection.execute("INSERT INTO devices VALUES(1,'name-only','','')")
        connection.commit()
    Database(target).initialize()

    with pytest.raises(DeviceMigrationError, match="DEVICE_ROWS_UNMAPPED"):
        migrate_device_database(source, target, site_id="site-a", target_site_id="site-a")


def test_migrate_device_database_preserves_ssh_credentials_and_basic_signals(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "target.db"
    source_uuid = str(uuid.uuid4())
    with closing(sqlite3.connect(source)) as connection:
        connection.execute(
            "CREATE TABLE devices(" 
            "id INTEGER PRIMARY KEY, device_uuid TEXT, name TEXT, system_name TEXT, "
            "mac_address TEXT, primary_address TEXT, device_vendor TEXT, device_type TEXT, "
            "ssh_enabled INTEGER, ssh_port INTEGER, ssh_username TEXT, ssh_password TEXT, "
            "work_scope_status TEXT, created_at TEXT, updated_at TEXT)"
        )
        connection.execute(
            "INSERT INTO devices VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                1,
                source_uuid,
                "交换机-1",
                "SW-1",
                "0011-2233-4455",
                "10.0.0.8",
                "H3C",
                "SW",
                1,
                22,
                "netops",
                "secret-ref-value",
                "included",
                "2026-01-01",
                "2026-01-02",
            ),
        )
        connection.commit()
    Database(target).initialize()

    report = migrate_device_database(
        source,
        target,
        site_id="site-a",
        target_site_id="site-a",
    )

    with closing(sqlite3.connect(target)) as connection:
        row = connection.execute(
            "SELECT system_name, primary_address, device_vendor, device_type, "
            "ssh_enabled, ssh_port, ssh_username, ssh_password, work_scope_status "
            "FROM devices"
        ).fetchone()
    assert row == (
        "SW-1",
        "10.0.0.8",
        "H3C",
        "SW",
        1,
        22,
        "netops",
        "secret-ref-value",
        "included",
    )
    assert report["credential_field_preservation"]["ssh_password"]["status"] == "PASS"
    assert report["basic_signal_field_preservation"]["primary_address"]["status"] == "PASS"

