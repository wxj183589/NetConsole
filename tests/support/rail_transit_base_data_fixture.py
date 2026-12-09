from __future__ import annotations

import json
from pathlib import Path

from tests.support.ac_management_web_fixture import build_ac_management_fixture
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.repositories.rail_device_engineering_repository import save_device_engineering


def insert_device_station_source_rows(
    conn,
    rows: list[tuple[str, ...]],
    now: str,
    *,
    site_id: str = "demo",
) -> None:
    """Insert station-source devices through the current engineering authority.

    Rows use ``(uuid, name, system_name, station_name, group_id, address)``;
    stale-binding cases may add ``station_id`` before ``group_id``.
    """
    normalized: list[tuple[str, str, str, str, str, int, str]] = []
    for row in rows:
        if len(row) == 6:
            device_uuid, name, system_name, station_name, group_id, address = row
            station_id = ""
        elif len(row) == 7:
            device_uuid, name, system_name, station_name, station_id, group_id, address = row
        else:
            raise ValueError(f"invalid station-source fixture row: {row!r}")
        normalized.append(
            (
                str(device_uuid),
                str(name),
                str(system_name),
                str(station_name),
                str(station_id),
                int(group_id),
                str(address),
            )
        )
    conn.executemany(
        """
        INSERT INTO devices (
            device_uuid, name, system_name, group_id, primary_address,
            device_vendor, device_type, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 'H3C', 'SWITCH', ?, ?)
        """,
        [
            (device_uuid, name, system_name, group_id, address, now, now)
            for device_uuid, name, system_name, _station_name, _station_id, group_id, address in normalized
        ],
    )
    for device_uuid, _name, _system_name, station_name, station_id, _group_id, _address in normalized:
        if station_id.startswith("station:deleted"):
            conn.execute(
                """
                INSERT INTO rail_device_engineering(
                    device_uuid, station_id, station_name, project_phase, updated_at
                ) VALUES (?, ?, ?, 'unspecified', ?)
                """,
                (device_uuid, station_id, station_name, now),
            )
        else:
            save_device_engineering(
                conn,
                device_uuid,
                site_id,
                station_id=station_id,
                station_name=station_name,
            )


def build_rail_transit_base_data_fixture(tmp_path: Path) -> tuple[PathResolver, Path]:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    now = "2026-07-14T12:00:00"
    database = Database(db_path)
    with database.connect() as conn:
        cursor = conn.execute(
            "INSERT INTO device_groups (site_id, name, sort_order, created_at, updated_at) VALUES ('demo', '车载-MR', 1, ?, ?)",
            (now, now),
        )
        group_id = int(cursor.lastrowid)
        conn.executemany(
            """
            INSERT INTO devices (
                device_uuid, name, system_name, mac_address, group_id,
                device_vendor, device_type, primary_address, protocol, port,
                username, password, remark, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'H3C', 'Cloud-AP', ?, 'ssh', 22, ?, ?, ?, ?, ?)
            """,
            [
                ("mr-01-ct", "列车01-MR-CT", "MR01CT", "0011-2233-4401", group_id, "10.10.0.1", "private-user", "private-pass", "正式 MR", now, now),
                ("mr-01-cw", "列车01-MR-CW", "MR01CW", "0011-2233-4402", group_id, "10.10.0.2", "private-user", "private-pass", "正式 MR", now, now),
                ("mr-temp", "临时目标", "TEMP", "", group_id, "10.10.0.3", "private-user", "private-pass", "Agent 临时名称", now, now),
            ],
        )
        conn.executemany(
            """
            INSERT INTO ap_extension_points (
                site_id, line_name, system_type, network_domain, belong_type,
                station_name, section_name, section_start_station, section_end_station,
                line_side, direction, mileage_text, mileage_m, ap_point_code,
                ap_name, ap_mac_norm, ap_mac_display, remark, source_file,
                source_sheet, source_row, created_at, updated_at
            ) VALUES ('demo', '测试线', 'PIS', 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("station", "车站A", "A-B 区间", "车站A", "车站B", "左线", "下行", "ZDK1+100", 1100, "AP001", "AP-Online", "000000000001", "0000-0000-0001", "", "point-table.xlsx", "AP", 2, now, now),
                ("section", "", "A-B 区间", "车站A", "车站B", "右线", "上行", "YDK1+200", 1200, "AP002", "AP-Section", "000000000002", "0000-0000-0002", "仅归属区间", "point-table.xlsx", "AP", 3, now, now),
                ("station", "车站B", "B-C 区间", "车站B", "车站C", "左线", "下行", "BAD", None, "AP003", "AP-Duplicate", "000000000001", "0000-0000-0001", "错误样例", "point-table.xlsx", "AP", 4, now, now),
            ],
        )
        conn.commit()
    database.initialize()
    with database.connect() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    paths.app_config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text(json.dumps({"current_site": "demo"}, ensure_ascii=False), encoding="utf-8")
    (paths.site_dir("demo") / "site_meta.json").write_text(
        json.dumps(
            {
                "display_name": "测试线路局点",
                "line_name": "测试线",
                "system_type": "PIS",
                "network_domain": "default",
                "created_at": now,
                "updated_at": now,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return paths, db_path


def mark_base_data_copy(paths: PathResolver, site_id: str = "demo", source_sha256: str = "c" * 64) -> None:
    path = paths.site_dir(site_id) / "site_meta.json"
    payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    payload.update(
        {
            "base_data_write_scope": "copy_validation",
            "base_data_source_sha256": source_sha256,
        }
    )
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = [
    "build_rail_transit_base_data_fixture",
    "insert_device_station_source_rows",
    "mark_base_data_copy",
]
