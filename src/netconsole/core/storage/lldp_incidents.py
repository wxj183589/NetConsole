"""Persistence for LLDP disappearance episodes and manual action history."""

import json
import sqlite3
from collections.abc import Mapping

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.utils.interface_normalize import normalize_interface_name

LLDP_INCIDENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_lldp_incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    neighbor_key TEXT NOT NULL,
    local_interface TEXT NOT NULL,
    neighbor_sysname TEXT NOT NULL,
    neighbor_interface TEXT NOT NULL,
    neighbor_mac TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    recovered_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('open','processing','recovered','closed'))
);
CREATE INDEX IF NOT EXISTS idx_lldp_incident_device
    ON device_lldp_incidents(site_id, device_uuid, id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lldp_incident_missing
    ON device_lldp_incidents(site_id, device_uuid, neighbor_key)
    WHERE recovered_at IS NULL;
CREATE TABLE IF NOT EXISTS device_lldp_incident_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER NOT NULL REFERENCES device_lldp_incidents(id),
    action TEXT NOT NULL CHECK (action IN ('processing','measure','close')),
    note TEXT NOT NULL CHECK (length(trim(note)) > 0),
    actor TEXT,
    actor_source TEXT NOT NULL DEFAULT 'unavailable',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lldp_incident_action
    ON device_lldp_incident_actions(incident_id, id);
"""


def lldp_neighbor_key(row: Mapping[str, object]) -> tuple[str, str, str, str]:
    chassis_id = str(row.get("chassis_id") or row.get("neighbor_mac") or "").strip().casefold()
    subtype = str(row.get("chassis_type") or "").strip().casefold()
    mac = normalize_mac_key(chassis_id)
    if subtype in {"", "4", "mac", "mac address", "macaddress"} and mac:
        chassis = f"mac:{mac}"
    else:
        chassis = f"{subtype}:{chassis_id}"
    port_type = str(row.get("port_id_type") or "").strip().casefold()
    remote_port = normalize_interface_name(row.get("neighbor_interface")).casefold()
    return (
        str(row.get("device_uuid") or "").strip(),
        normalize_interface_name(row.get("local_interface")).casefold(),
        chassis,
        f"{port_type}:{remote_port}",
    )


def _neighbor_key(row: Mapping[str, object]) -> str:
    return json.dumps(lldp_neighbor_key(row)[1:], ensure_ascii=False)


def record_missing_incident(
    conn: sqlite3.Connection, row: Mapping[str, object], site_id: str, opened_at: str
) -> None:
    conn.execute(
        """INSERT INTO device_lldp_incidents
           (site_id, device_uuid, neighbor_key, local_interface, neighbor_sysname,
            neighbor_interface, neighbor_mac, opened_at, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open')
           ON CONFLICT(site_id, device_uuid, neighbor_key) WHERE recovered_at IS NULL DO NOTHING""",
        (
            site_id, row["device_uuid"], _neighbor_key(row),
            str(row.get("local_interface") or ""), str(row.get("neighbor_sysname") or ""),
            str(row.get("neighbor_interface") or ""), str(row.get("neighbor_mac") or ""),
            opened_at,
        ),
    )


def record_incident_recovery(
    conn: sqlite3.Connection, row: Mapping[str, object], site_id: str, recovered_at: str
) -> bool:
    return conn.execute(
        """UPDATE device_lldp_incidents
           SET recovered_at=?, status=CASE WHEN status='closed' THEN status ELSE 'recovered' END
           WHERE site_id=? AND device_uuid=? AND neighbor_key=? AND recovered_at IS NULL
             AND opened_at <= ?""",
        (recovered_at, site_id, row["device_uuid"], _neighbor_key(row), recovered_at),
    ).rowcount > 0


def backfill_missing_incidents(conn: sqlite3.Connection, site_id: str) -> None:
    """Keep the original disappearance time of an already missing neighbor."""
    for row in conn.execute(
        """SELECT * FROM device_lldp_neighbors
           WHERE neighbor_present=0 AND COALESCE(first_missing_at, '') <> ''
             AND (COALESCE(chassis_id, '') <> '' OR COALESCE(neighbor_mac, '') <> '')"""
    ):
        neighbor = dict(row)
        record_missing_incident(conn, neighbor, site_id, neighbor["first_missing_at"])
