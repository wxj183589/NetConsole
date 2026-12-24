"""Rail-owned device engineering writes with legacy device read projection."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from netconsole.core.sqlite_utils import cached_schema_probe


def device_engineering_read_source(conn: sqlite3.Connection) -> str:
    """Read authority values with a fallback for legacy databases and rows.

    The projection depends only on the schema shape, so it is cached per
    (database file, schema_version); the cache invalidates itself on any DDL.
    """

    return cached_schema_probe(conn, "device_engineering_read_source", lambda: _device_engineering_read_source(conn))


def _device_engineering_read_source(conn: sqlite3.Connection) -> str:
    device_columns = [column[1] for column in conn.execute("PRAGMA table_info(devices)")]
    authority = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_device_engineering'"
    ).fetchone()
    if authority is None:
        return "devices"
    fields = {"station": "station_name", "station_id": "station_id", "project_phase": "project_phase"}
    columns = [f'd."{column}"' for column in device_columns if column not in fields]
    for legacy, canonical in fields.items():
        fallback = f'd."{legacy}"' if legacy in device_columns else ("'unspecified'" if legacy == "project_phase" else "''")
        # Construction phase is a device-owned attribute. The rail table keeps
        # compatibility history, but a stale project row must not mask a direct
        # device edit or make the device depend on a project relationship.
        if legacy == "project_phase" and legacy in device_columns:
            columns.append(f"{fallback} AS {legacy}")
        else:
            columns.append(f"COALESCE(e.{canonical}, {fallback}) AS {legacy}")
    return f"(SELECT {', '.join(columns)} FROM devices d LEFT JOIN rail_device_engineering e USING(device_uuid))"


def save_device_engineering(
    conn: sqlite3.Connection,
    device_uuid: str,
    site_id: str,
    *,
    station_id: str | None = None,
    station_name: str | None = None,
    project_phase: str | None = None,
) -> None:
    """Persist only explicitly supplied engineering values in the caller transaction."""
    authority = conn.execute(
        "SELECT station_id, station_name, project_phase FROM rail_device_engineering WHERE device_uuid=?",
        (device_uuid,),
    ).fetchone()
    row = authority
    if row is None:
        columns = {column[1] for column in conn.execute("PRAGMA table_info(devices)")}
        projection = (
            "station_id, station AS station_name, project_phase"
            if {"station_id", "station", "project_phase"} <= columns
            else "'' AS station_id, '' AS station_name, 'unspecified' AS project_phase"
        )
        row = conn.execute(f"SELECT {projection} FROM devices WHERE device_uuid=?", (device_uuid,)).fetchone()
    if row is None:
        raise ValueError("DEVICE_REFERENCE_MISSING")
    before = {
        "station_id": str(row["station_id"] or ""),
        "station_name": str(row["station_name"] or ""),
        "project_phase": str(row["project_phase"] or "unspecified"),
    }
    after = dict(before)
    if station_id is not None:
        if station_id:
            stations = conn.execute(
                "SELECT station_name FROM ap_extension_points "
                "WHERE belong_type='__base_station__' AND station_id=?",
                (station_id,),
            ).fetchall()
            if len(stations) != 1:
                raise ValueError("STATION_REFERENCE_MISSING_OR_AMBIGUOUS")
            after["station_name"] = station_name or str(stations[0][0])
        else:
            after["station_name"] = station_name or ""
        after["station_id"] = station_id
    elif station_name is not None:
        after["station_name"] = station_name
    if project_phase is not None:
        if project_phase not in {"phase_1", "phase_2", "phase_3", "other", "unspecified"}:
            raise ValueError("PROJECT_PHASE_INVALID")
        after["project_phase"] = project_phase
    if before == after and authority is not None:
        return
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,project_phase,updated_at)"
        " VALUES (?,?,?,?,?) ON CONFLICT(device_uuid) DO UPDATE SET "
        "station_id=excluded.station_id,station_name=excluded.station_name,"
        "project_phase=excluded.project_phase,updated_at=excluded.updated_at",
        (device_uuid, after["station_id"], after["station_name"], after["project_phase"], now),
    )
    conn.execute(
        "INSERT INTO rail_infra_relation_audit "
        "(audit_id,site_id,operation,payload_json,response_json,created_at) VALUES (?,?,?,?,?,?)",
        (
            uuid4().hex, site_id, "rail_device_engineering_save",
            json.dumps({"device_uuid": device_uuid, **before}, ensure_ascii=False),
            json.dumps({"device_uuid": device_uuid, **after}, ensure_ascii=False), now,
        ),
    )
