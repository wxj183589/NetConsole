"""Rail-owned AP engineering writes and their transactional audit trail."""
import json
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from netconsole.core.database import Database


FIT_AP_METADATA_FIELDS = (
    "ap_uuid",
    "ap_name",
    "site_name",
    "station_id",
    "station_override_enabled",
    "station_override_source",
    "belong_type",
    "belong_section",
    "section_start_station",
    "section_end_station",
    "yard_name",
    "area_name",
    "mileage",
    "location_note",
    "direction",
    "created_at",
    "updated_at",
)


def engineering_read_source(connection: sqlite3.Connection) -> str:
    """Older read-only sites can still serve the legacy metadata projection."""
    view = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name='rail_ap_engineering_read'"
    ).fetchone()
    if view:
        return "rail_ap_engineering_read"
    legacy = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ac_fit_ap_metadata'"
    ).fetchone()
    return "ac_fit_ap_metadata" if legacy else "rail_ap_engineering"


class RailApEngineeringRepository:
    def __init__(self, database: Database):
        self.database = database

    def save(self, data: dict[str, object | None], *, ac_uuid: str | None = None) -> dict[str, object | None]:
        ap_uuid = str(data.get("ap_uuid") or "").strip()
        if not ap_uuid:
            raise ValueError("缺少实际 AP 稳定 ID")
        now = datetime.now(timezone.utc).isoformat()
        with self.database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if ac_uuid is not None and not conn.execute(
                "SELECT 1 FROM ac_fit_ap_resources WHERE ac_device_uuid=? AND ap_uuid=?",
                (ac_uuid, ap_uuid),
            ).fetchone():
                raise ValueError("AP_TARGET_NOT_AUTHORIZED")
            source = engineering_read_source(conn)
            before = conn.execute(f"SELECT * FROM {source} WHERE ap_uuid=?", (ap_uuid,)).fetchone()
            previous = dict(before) if before else {}
            payload = {field: data.get(field, previous.get(field)) for field in FIT_AP_METADATA_FIELDS}
            payload.update(ap_uuid=ap_uuid, created_at=previous.get("created_at") or now, updated_at=now)
            enabled = bool(payload.get("station_override_enabled"))
            if "station_override_enabled" not in data and ("site_name" in data or "station_id" in data):
                enabled = bool(payload.get("station_id") or payload.get("site_name"))
            payload.update(
                station_id=str(payload.get("station_id") or "") if enabled else "",
                site_name=str(payload.get("site_name") or "") if enabled else "",
                station_override_enabled=int(enabled),
                station_override_source=(payload.get("station_override_source") or "manual") if enabled else "",
            )
            columns = ", ".join(FIT_AP_METADATA_FIELDS)
            placeholders = ", ".join("?" for _ in FIT_AP_METADATA_FIELDS)
            updates = ", ".join(f"{key}=excluded.{key}" for key in FIT_AP_METADATA_FIELDS if key not in {"ap_uuid", "created_at"})
            conn.execute(
                f"INSERT INTO rail_ap_engineering ({columns}) VALUES ({placeholders}) ON CONFLICT(ap_uuid) DO UPDATE SET {updates}",
                tuple(payload.values()),
            )
            conn.execute(
                """INSERT INTO rail_infra_relation_audit
                   (audit_id,site_id,operation,payload_json,response_json,created_at) VALUES (?,?,?,?,?,?)""",
                (str(uuid4()), self.database.path.parent.parent.name, "rail_ap_engineering_save",
                 json.dumps(previous, ensure_ascii=False), json.dumps(payload, ensure_ascii=False), now),
            )
            conn.commit()
        return payload
