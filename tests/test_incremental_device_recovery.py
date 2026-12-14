from __future__ import annotations

import json
import sqlite3

from scripts.maintenance.incremental_device_recovery import merge_device_database


def _make_db(path, row: tuple[object, ...]) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE devices (
                id INTEGER PRIMARY KEY,
                device_uuid TEXT NOT NULL,
                name TEXT,
                mac_address TEXT,
                primary_address TEXT,
                device_type TEXT,
                ssh_username TEXT,
                ssh_password TEXT
            )
            """
        )
        connection.execute(
            "INSERT INTO devices VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            row,
        )


def test_recovery_fills_empty_ssh_without_replacing_identity(tmp_path) -> None:
    target = tmp_path / "target.db"
    historical = tmp_path / "historical.db"
    _make_db(
        target,
        (1, "current-uuid", "SW-current", "00:11:22:33:44:55", "192.0.2.1", "SW", "admin", None),
    )
    _make_db(
        historical,
        (7, "historical-uuid", "SW-history", "00-11-22-33-44-55", "192.0.2.1", "SW", "old-admin", "history-secret"),
    )

    report = merge_device_database(target, historical, site_id="hzdt-09")

    with sqlite3.connect(target) as connection:
        row = connection.execute(
            "SELECT device_uuid, name, ssh_username, ssh_password FROM devices"
        ).fetchone()
    assert row == ("current-uuid", "SW-current", "admin", "history-secret")
    assert report["current_identity_preserved"] is True
    assert report["secret_values_recorded"] is False
    assert report["secret_fields_filled_counts"] == {"ssh_password": 1}
    assert "history-secret" not in json.dumps(report)


def test_recovery_maps_historical_uuid_and_is_idempotent(tmp_path) -> None:
    target = tmp_path / "target.db"
    historical = tmp_path / "historical.db"
    _make_db(
        target,
        (1, "current-uuid", "SW", "00:11:22:33:44:55", "192.0.2.1", "SW", "admin", None),
    )
    _make_db(
        historical,
        (7, "historical-uuid", "SW", "00-11-22-33-44-55", "192.0.2.1", "SW", "admin", None),
    )
    for path, uuid in ((target, "current-uuid"), (historical, "historical-uuid")):
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE device_interfaces (device_uuid TEXT, interface_name TEXT, description TEXT, UNIQUE(device_uuid, interface_name))"
            )
            if uuid.startswith("historical"):
                connection.execute(
                    "INSERT INTO device_interfaces VALUES (?, ?, ?)",
                    (uuid, "GigabitEthernet1/0/1", "historical"),
                )

    first = merge_device_database(target, historical, site_id="hzdt-09")
    second = merge_device_database(target, historical, site_id="hzdt-09")

    with sqlite3.connect(target) as connection:
        row = connection.execute("SELECT device_uuid, interface_name FROM device_interfaces").fetchone()
    assert row == ("current-uuid", "GigabitEthernet1/0/1")
    assert first["snapshot_rows_inserted"] == {"device_interfaces": 1}
    assert second["snapshot_rows_inserted"] == {}
