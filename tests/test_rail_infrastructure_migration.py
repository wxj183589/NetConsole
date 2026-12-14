from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from netconsole.core.database import Database
from scripts.maintenance.rail_infrastructure_migration import migrate_rail_infrastructure


def _insert_station(database: Database) -> None:
    now = "2026-12-14T00:00:00Z"
    payload = {
        "node_uid": "station-node-1",
        "node_type": "station",
        "code": "01",
        "sort_order": 1,
        "canonical_station_name": "测试站",
    }
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO ap_extension_points(station_id,station_name,belong_type,raw_payload_json,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?)",
            ("station:one", "测试站", "__base_station__", json.dumps(payload), now, now),
        )
        connection.execute(
            "INSERT INTO device_groups(id,site_id,name,sort_order,created_at,updated_at) VALUES (1,'site-a','车站',1,?,?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO devices(device_uuid,name,device_type,primary_address,group_id,created_at,updated_at) "
            "VALUES ('device-1','测试交换机','SW','10.0.0.1',1,?,?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,project_phase,updated_at) "
            "VALUES ('device-1','station:one','测试站','unspecified',?)",
            (now,),
        )
        connection.commit()


def _write_source_station(path: Path) -> None:
    payload = {
        "node_uid": "station-node-1",
        "node_type": "station",
        "code": "01",
        "sort_order": 1,
        "canonical_station_name": "测试站",
    }
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("BEGIN")
        connection.execute(
            "CREATE TABLE ap_extension_points(id INTEGER PRIMARY KEY, station_id TEXT, station_name TEXT, "
            "belong_type TEXT, raw_payload_json TEXT)"
        )
        connection.execute(
            "INSERT INTO ap_extension_points(station_id,station_name,belong_type,raw_payload_json) VALUES (?,?,?,?)",
            ("station:one", "测试站", "__base_station__", json.dumps(payload)),
        )
        connection.commit()


def test_promotes_explicit_station_and_is_idempotent(tmp_path: Path) -> None:
    source_path = tmp_path / "source.db"
    target = Database(tmp_path / "target.db")
    target.initialize()
    _write_source_station(source_path)
    _insert_station(target)

    first = migrate_rail_infrastructure(source_path, target.path, site_id="site-a")
    second = migrate_rail_infrastructure(source_path, target.path, site_id="site-a")

    assert first["status"] == "PASS"
    assert first["accepted_station_rows"] == 1
    assert first["device_links_added"] == 1
    assert second["organization_initialized"] is True
    with sqlite3.connect(target.path) as connection:
        assert connection.execute("SELECT count(*) FROM rail_infra_node WHERE node_uid='station-node-1'").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM rail_infra_device_link").fetchone()[0] == 1

