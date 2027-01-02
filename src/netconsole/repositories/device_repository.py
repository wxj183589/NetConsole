from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import datetime
from pathlib import Path

from netconsole.repositories.rail_device_engineering_repository import device_engineering_read_source, save_device_engineering
from netconsole.core.database import Database
from netconsole.core.ap_identity.normalizers import normalize_mac, normalize_mac_key
from netconsole.core.device_credential_store import (
    CredentialFieldResolution,
    DEVICE_SECRET_FIELDS,
    DEVICE_SECRET_STORAGE_FIELDS,
    credential_is_complete,
    ensure_device_credential_schema,
    read_device_credential_states,
    replace_device_credential_state,
    resolve_device_credentials,
)
from netconsole.models.device import (
    Device,
    has_configured_connection_target,
    is_device_eligible_for_automatic_collection,
    normalize_device_vendor_text,
    normalize_project_phase,
    normalize_debugging_status,
    normalize_work_scope_status,
    validate_device_vendor_type,
)
from netconsole.models.device_classification import (
    PREFERRED_VENDOR_VALUES,
    SMART_HUB_CATALOG,
    UNCLASSIFIED,
    canonical_vendor_code,
    classify_device,
    matches_classification_filters,
    normalize_category_code,
    normalize_subcategory_code,
    validate_classification_selection,
    writable_roles,
)
from netconsole.models.device_address import (
    DevicePrimaryAddressConflictError,
    normalize_ip_address,
)
from netconsole.models.ground_inventory import DeviceInventoryMetadata
from netconsole.utils.natural_sort import natural_text_key


SEARCH_COLUMNS = ("d.name", "d.system_name", "d.primary_address", "d.backup_address", "d.station", "d.remark", "d.device_type", "d.device_vendor", "g.name")


class AssetDeletionBlockedError(ValueError):
    code = "ASSET_DELETION_NOT_AUTHORIZED"

    def __init__(self):
        super().__init__("资产删除未授权：外部历史证据未完整验证，请保留设备并使用停用或解除工程关系")


class DeviceDeletionConflictError(ValueError):
    code = "DEVICE_DELETE_CONFLICT"

    def __init__(self, message: str, *, device_uuids: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.device_uuids = tuple(str(value) for value in device_uuids)


class DeviceDeletionRevisionConflictError(DeviceDeletionConflictError):
    code = "DEVICE_DELETE_REVISION_CONFLICT"


class DeviceDeletionOpticalHistoryConflictError(DeviceDeletionConflictError):
    code = "DEVICE_DELETE_OPTICAL_HISTORY_AT_RISK"

    def __init__(self, device_uuids: Iterable[str]) -> None:
        super().__init__(
            "发现现存设备光模块历史，已阻止删除。需保留这些记录时，请停用设备或先验证可恢复的无损归档。",
            device_uuids=device_uuids,
        )


class DeviceMaintenanceConflictError(ValueError):
    code = "DEVICE_MAINTENANCE_CONFLICT"


class DeviceMaintenanceNotSupportedError(ValueError):
    code = "NOT_SUPPORTED"


class DeviceDeletionTargetNotFoundError(DeviceDeletionConflictError):
    code = "DEVICE_DELETE_TARGET_NOT_FOUND"


class DeviceRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def backup_to(self, target: Path) -> None:
        """Create and validate a consistent SQLite backup at *target*."""

        source_path = self.database.path.resolve()
        if not source_path.is_file():
            raise FileNotFoundError("设备数据库不存在")
        target = Path(target).resolve()
        with closing(self.database.connect()) as source, closing(
            Database(target).connect()
        ) as destination:
            source.backup(destination)
            integrity = destination.execute("PRAGMA integrity_check").fetchone()
            if not integrity or str(integrity[0]).casefold() != "ok":
                raise sqlite3.DatabaseError("设备数据库备份完整性校验失败")

    def create(self, device: Device) -> Device:
        now = datetime.now().isoformat(timespec="seconds")
        device.ensure_device_uuid()
        self._normalize_primary_address(device)
        conflict = self.find_by_primary_address(device.primary_address)
        if conflict is not None:
            raise self._primary_address_conflict(device.primary_address, conflict)
        record = device.to_record()
        record["created_at"] = now
        record["updated_at"] = now
        record.pop("id", None)
        credential_states: dict[str, CredentialFieldResolution | None] = {}
        for field in DEVICE_SECRET_FIELDS:
            credential_states[field] = (
                CredentialFieldResolution("available", "local_database")
                if record.get(field)
                else None
            )
        with self.database.connect() as conn:
            ensure_device_credential_schema(conn)
            engineering = {}
            if not any(row[1] == "project_phase" for row in conn.execute("PRAGMA table_info(devices)")):
                engineering = {
                    "station_name": record.pop("station", None),
                    "station_id": record.pop("station_id", None),
                    "project_phase": record.pop("project_phase", None),
                }
            columns = list(record)
            placeholders = ", ".join("?" for _ in columns)
            sql = f"INSERT INTO devices ({', '.join(columns)}) VALUES ({placeholders})"
            try:
                cursor = conn.execute(sql, [record[column] for column in columns])
            except sqlite3.IntegrityError as exc:
                if self._is_primary_address_integrity_error(exc):
                    conflict = self.find_by_primary_address(device.primary_address)
                    raise self._primary_address_conflict(
                        device.primary_address, conflict
                    ) from exc
                raise
            if engineering and (
                engineering["station_id"] or engineering["station_name"]
                or engineering["project_phase"] not in (None, "", "unspecified")
            ):
                save_device_engineering(conn, str(device.device_uuid), self.database.path.parent.parent.name, **engineering)
            for field, state in credential_states.items():
                replace_device_credential_state(
                    conn, str(device.device_uuid), field, state
                )
            conn.commit()
            return self.get(int(cursor.lastrowid))

    def get(self, device_id: int) -> Device:
        with self.database.connect() as conn:
            row = conn.execute(f"SELECT * FROM {device_engineering_read_source(conn)} WHERE id = ?", (device_id,)).fetchone()
            states = read_device_credential_states(conn, [str(row["device_uuid"])]) if row else {}
        if row is None:
            raise KeyError(f"Device not found: {device_id}")
        return self._device_from_row(row, states)

    def get_by_uuid(self, device_uuid: str) -> Device | None:
        with self.database.connect() as conn:
            row = conn.execute(f"SELECT * FROM {device_engineering_read_source(conn)} WHERE device_uuid = ?", (device_uuid,)).fetchone()
            states = read_device_credential_states(conn, [device_uuid])
        return self._device_from_row(row, states) if row is not None else None

    def get_by_uuids(self, device_uuids: Iterable[str]) -> dict[str, Device]:
        """Fresh Device values, with credential semantics identical to get_by_uuid."""
        return self._get_uuid_batch(device_uuids, inventory_only=False)

    def inventory_metadata_by_uuids(
        self, device_uuids: Iterable[str],
    ) -> dict[str, DeviceInventoryMetadata]:
        """Read credential presence in SQL; never return secrets or usable Devices."""
        return self._get_uuid_batch(device_uuids, inventory_only=True)

    def _get_uuid_batch(self, device_uuids: Iterable[str], *, inventory_only: bool):
        keys = list(dict.fromkeys(str(key) for key in device_uuids if str(key)))
        if not keys:
            return {}
        result = {}
        with closing(self.database.connect_readonly()) as conn:
            conn.execute("BEGIN")
            read_source = device_engineering_read_source(conn)
            selected = "*"
            if inventory_only:
                columns = [str(row[1]) for row in conn.execute("PRAGMA table_info(devices)")]
                selected = ", ".join(
                    f"CASE WHEN \"{column}\" IS NOT NULL AND \"{column}\" != '' "
                    f"THEN 'present' ELSE NULL END AS \"{column}\""
                    if column in DEVICE_SECRET_STORAGE_FIELDS else f'"{column}"'
                    for column in columns
                )
            for offset in range(0, len(keys), 900):
                batch = keys[offset:offset + 900]
                rows = conn.execute(
                    f"SELECT {selected} FROM {read_source} WHERE device_uuid IN "
                    f"({', '.join('?' for _ in batch)})", batch,
                ).fetchall()
                states = read_device_credential_states(
                    conn, batch
                )
                for row in rows:
                    device = self._device_from_row(row, states)
                    if inventory_only:
                        # Presence placeholders stay inside this projection. Never
                        # expose a Device that a connection worker could execute.
                        eligible = is_device_eligible_for_automatic_collection(device)
                        value = DeviceInventoryMetadata(
                            backup_address=str(device.backup_address or ""),
                            system_name=str(device.system_name or ""),
                            connection_eligible=eligible,
                            connection_ready=bool(
                                eligible and has_configured_connection_target(device)
                            ),
                        )
                    else:
                        value = device
                    result[str(device.device_uuid)] = value
        return result

    def update(self, device: Device) -> Device:
        if device.id is None:
            raise ValueError("Device id is required for update")
        self._normalize_primary_address(device)
        conflict = self.find_by_primary_address(
            device.primary_address, exclude_device_id=device.id
        )
        if conflict is not None:
            raise self._primary_address_conflict(device.primary_address, conflict)
        record = device.to_record()
        record["updated_at"] = datetime.now().isoformat(timespec="seconds")
        record.pop("created_at", None)
        record.pop("device_uuid", None)
        device_id = record.pop("id")
        clear_fields = {
            str(value)
            for value in getattr(device, "credential_clear_fields", ())
            if str(value) in DEVICE_SECRET_FIELDS
        }
        with self.database.connect() as conn:
            ensure_device_credential_schema(conn)
            current = conn.execute(
                f"SELECT * FROM {device_engineering_read_source(conn)} WHERE id = ?", (device_id,)
            ).fetchone()
            if current is None:
                raise KeyError(f"Device not found: {device_id}")
            current_values = dict(current)
            if not any(row[1] == "project_phase" for row in conn.execute("PRAGMA table_info(devices)")) or (self._table_exists(conn, "rail_device_engineering") and conn.execute(
                "SELECT 1 FROM rail_device_engineering WHERE device_uuid=?",
                (current_values["device_uuid"],),
            ).fetchone()):
                for field in ("station", "station_id", "project_phase"):
                    record.pop(field, None)
            current_states = read_device_credential_states(
                conn, [str(device.device_uuid or current_values.get("device_uuid") or "")]
            ).get(str(device.device_uuid or current_values.get("device_uuid") or ""), {})
            state_updates: dict[str, CredentialFieldResolution | None] = {}
            for field in DEVICE_SECRET_STORAGE_FIELDS:
                canonical = self._canonical_secret_field(field, device)
                if canonical in clear_fields:
                    record[field] = None
                    if field in DEVICE_SECRET_FIELDS:
                        state_updates[field] = None
                    continue
                value = record.get(field)
                if value:
                    if field in DEVICE_SECRET_FIELDS and credential_is_complete(
                        record, field
                    ):
                        state_updates[field] = CredentialFieldResolution(
                            "available", "local_database"
                        )
                    continue
                persisted_state = current_states.get(canonical)
                if current_values.get(field) or (
                    persisted_state
                    and persisted_state.status
                    == "needs_reentry"
                ):
                    record.pop(field, None)
                    continue
                record[field] = None
                if field in DEVICE_SECRET_FIELDS:
                    state_updates[field] = None
            assignments = ", ".join(f"{column} = ?" for column in record)
            try:
                conn.execute(
                    f"UPDATE devices SET {assignments} WHERE id = ?",
                    [record[column] for column in record] + [device_id],
                )
            except sqlite3.IntegrityError as exc:
                if self._is_primary_address_integrity_error(exc):
                    conflict = self.find_by_primary_address(
                        device.primary_address, exclude_device_id=int(device_id)
                    )
                    raise self._primary_address_conflict(
                        device.primary_address, conflict
                    ) from exc
                raise
            device_uuid = str(device.device_uuid or current_values.get("device_uuid") or "")
            for field, state in state_updates.items():
                replace_device_credential_state(conn, device_uuid, field, state)
            persisted = conn.execute(
                f"SELECT * FROM {device_engineering_read_source(conn)} WHERE id = ?", (device_id,)
            ).fetchone()
            if persisted is None:
                raise sqlite3.DatabaseError("设备凭据保存后复核失败")
            for field in DEVICE_SECRET_STORAGE_FIELDS:
                if field in record and record[field] and persisted[field] != record[field]:
                    raise sqlite3.DatabaseError(f"{field} 保存后复核失败")
            for field in clear_fields:
                if field in persisted.keys() and persisted[field] not in {None, ""}:
                    raise sqlite3.DatabaseError(f"{field} 清除后复核失败")
            conn.commit()
        return self.get(int(device_id))

    def delete(self, device_id: int) -> None:
        """Physical deletion requires an independently approved retention policy."""
        raise AssetDeletionBlockedError()

    def base_revision(self) -> str:
        with closing(self.database.connect_readonly()) as conn:
            return self._base_revision(conn)

    def maintenance_preview(
        self,
        device_uuids: list[str],
        *,
        expected_revision: str,
        patch: dict[str, object | None],
    ) -> list[dict[str, object]]:
        keys = self._normalize_deletion_targets(device_uuids)
        with closing(self.database.connect_readonly()) as conn:
            if self._base_revision(conn) != str(expected_revision):
                raise DeviceDeletionRevisionConflictError(
                    "设备资料已变化，请刷新后重新预览", device_uuids=keys
                )
            rows = self._load_deletion_targets(conn, keys)
            missing = [key for key in keys if key not in rows]
            if missing:
                raise DeviceDeletionTargetNotFoundError(
                    "待维护设备不存在", device_uuids=missing
                )
            return [
                self._maintenance_diff(
                    rows[key], self._normalize_maintenance_patch(conn, rows[key], patch)
                )
                for key in keys
            ]

    def create_maintenance_batch(
        self,
        *,
        batch_id: str,
        site_id: str,
        idempotency_key: str,
        request_hash: str,
        request: dict[str, object],
        patch: dict[str, object | None],
        relationship: dict[str, object],
        items: list[dict[str, object]],
        base_revision: str,
        actor: str,
    ) -> dict[str, object]:
        created_at = datetime.now().isoformat(timespec="seconds")
        with closing(self.database.connect()) as conn:
            existing = conn.execute(
                "SELECT * FROM device_maintenance_batch "
                "WHERE site_id=? AND idempotency_key=?",
                (site_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                if str(existing["request_hash"]) != request_hash:
                    raise DeviceMaintenanceConflictError(
                        "重复操作标识对应了不同的设备维护请求"
                    )
                return self._maintenance_batch_record(existing)
            conn.execute(
                "INSERT INTO device_maintenance_batch "
                "(batch_id,site_id,idempotency_key,request_hash,request_json,patch_json,"
                "relationship_json,items_json,base_revision,current_revision,status,actor,"
                "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id,
                    site_id,
                    idempotency_key,
                    request_hash,
                    json.dumps(request, ensure_ascii=False, sort_keys=True),
                    json.dumps(patch, ensure_ascii=False, sort_keys=True),
                    json.dumps(relationship, ensure_ascii=False, sort_keys=True),
                    json.dumps(items, ensure_ascii=False, sort_keys=True),
                    base_revision,
                    base_revision,
                    "preview",
                    actor,
                    created_at,
                    created_at,
                ),
            )
            conn.commit()
        return self.get_maintenance_batch(batch_id)

    def get_maintenance_batch(self, batch_id: str) -> dict[str, object]:
        with closing(self.database.connect_readonly()) as conn:
            row = conn.execute(
                "SELECT * FROM device_maintenance_batch WHERE batch_id=?", (batch_id,)
            ).fetchone()
        if row is None:
            raise KeyError(batch_id)
        return self._maintenance_batch_record(row)

    def update_maintenance_batch(
        self,
        batch_id: str,
        *,
        status: str,
        items: list[dict[str, object]],
        current_revision: str,
    ) -> dict[str, object]:
        updated_at = datetime.now().isoformat(timespec="seconds")
        with closing(self.database.connect()) as conn:
            cursor = conn.execute(
                "UPDATE device_maintenance_batch SET status=?,items_json=?,"
                "current_revision=?,updated_at=? WHERE batch_id=?",
                (
                    status,
                    json.dumps(items, ensure_ascii=False, sort_keys=True),
                    current_revision,
                    updated_at,
                    batch_id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(batch_id)
            conn.commit()
        return self.get_maintenance_batch(batch_id)

    def successful_maintenance_devices(self, batch_id: str) -> set[str]:
        with closing(self.database.connect_readonly()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT device_uuid FROM device_maintenance_audit "
                "WHERE batch_id=? AND result='success'",
                (batch_id,),
            ).fetchall()
        return {str(row[0]) for row in rows}

    def maintenance_result_rows(self, batch_id: str) -> list[dict[str, object]]:
        """Return one stable CSV row per device from a persisted maintenance batch."""

        record = self.get_maintenance_batch(batch_id)
        rows: list[dict[str, object]] = []
        for item in list(record["items"]):
            value = dict(item)
            changes = []
            for change_value in list(value.get("changes") or []):
                change = dict(change_value)
                if not bool(change.get("changed")):
                    continue
                before = self._maintenance_export_value(change.get("before"))
                after = self._maintenance_export_value(change.get("after"))
                label = str(change.get("label") or change.get("field") or "字段")
                changes.append(f"{label}: {before} -> {after}")
            status = str(value.get("status") or "failed")
            message = str(value.get("message") or "")
            rows.append(
                {
                    "batch_id": str(record["batch_id"]),
                    "site_id": str(record["site_id"]),
                    "device_uuid": str(value.get("device_uuid") or ""),
                    "device_name": str(value.get("device_name") or ""),
                    "primary_address": str(value.get("primary_address") or ""),
                    "result": status,
                    "failure_reason": message if status == "failed" else "",
                    "changes": "；".join(changes),
                    "created_at": str(record["created_at"]),
                    "finished_at": str(record["updated_at"]),
                }
            )
        return rows

    @staticmethod
    def _maintenance_export_value(value: object) -> str:
        if value is None or value == "":
            return "—"
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        return str(value)

    @staticmethod
    def _maintenance_batch_record(row: sqlite3.Row) -> dict[str, object]:
        return {
            **dict(row),
            "request": json.loads(str(row["request_json"])),
            "patch": json.loads(str(row["patch_json"])),
            "relationship": json.loads(str(row["relationship_json"])),
            "items": json.loads(str(row["items_json"])),
        }

    def apply_maintenance_patch(
        self,
        device_uuid: str,
        *,
        expected_revision: str,
        patch: dict[str, object | None],
        batch_id: str,
        site_id: str,
        actor: str,
        attempt: int,
        relationship_writer: Callable[[sqlite3.Connection], None] | None = None,
        audit_patch: dict[str, object] | None = None,
    ) -> dict[str, object]:
        with closing(self.database.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            before: dict[str, object] = {}
            try:
                if self._base_revision(conn) != str(expected_revision):
                    raise DeviceDeletionRevisionConflictError(
                        "设备资料已变化，请重新预览", device_uuids=[device_uuid]
                    )
                rows = self._load_deletion_targets(conn, [device_uuid])
                row = rows.get(device_uuid)
                if row is None:
                    raise DeviceDeletionTargetNotFoundError(
                        "待维护设备不存在", device_uuids=[device_uuid]
                    )
                diff = self._maintenance_diff(row, patch)
                before = dict(diff["before"])
                normalized = self._normalize_maintenance_patch(conn, row, patch)
                if normalized:
                    assignments = ", ".join(f'"{field}"=?' for field in normalized)
                    conn.execute(
                        f"UPDATE devices SET {assignments}, updated_at=? WHERE device_uuid=?",
                        [*normalized.values(), datetime.now().isoformat(timespec="seconds"), device_uuid],
                    )
                if relationship_writer is not None:
                    relationship_writer(conn)
                refreshed = self._load_deletion_targets(conn, [device_uuid])[device_uuid]
                after = dict(self._maintenance_diff(refreshed, patch)["before"])
                self._insert_maintenance_audit(
                    conn,
                    batch_id=batch_id,
                    site_id=site_id,
                    device_uuid=device_uuid,
                    actor=actor,
                    patch=audit_patch or patch,
                    before=before,
                    after=after,
                    result="success",
                    attempt=attempt,
                )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                try:
                    self.record_maintenance_failure(
                        batch_id=batch_id,
                        site_id=site_id,
                        device_uuid=device_uuid,
                        actor=actor,
                        patch=audit_patch or patch,
                        before=before,
                        error_code=str(getattr(exc, "code", exc.__class__.__name__)),
                        error_message=str(exc),
                        attempt=attempt,
                    )
                except Exception as audit_exc:
                    exc.add_note(f"维护失败审计写入失败: {audit_exc}")
                raise
        return {
            "device_uuid": device_uuid,
            "before": before,
            "after": after,
            "changed_fields": [key for key in patch if before.get(key) != after.get(key)],
            "base_revision": self.base_revision(),
        }

    @staticmethod
    def _maintenance_diff(
        row: sqlite3.Row, patch: dict[str, object | None]
    ) -> dict[str, object]:
        before = {key: row[key] for key in patch if key in row.keys()}
        after = {**before, **patch}
        return {
            "device_uuid": str(row["device_uuid"]),
            "device_name": str(row["name"] or ""),
            "primary_address": str(row["primary_address"] or ""),
            "project_phase": str(row["project_phase"] or "unspecified"),
            "work_scope_status": str(row["work_scope_status"] or "included"),
            "before": before,
            "after": after,
            "changed_fields": [key for key in patch if before.get(key) != patch.get(key)],
        }

    def _normalize_maintenance_patch(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        patch: dict[str, object | None],
    ) -> dict[str, object | None]:
        allowed = {
            "name", "system_name", "location", "group_id", "device_vendor", "mac_address",
            "device_type", "project_phase", "work_scope_status", "work_scope_reason",
            "debugging_status",
            "work_scope_updated_at", "work_scope_updated_by",
            "primary_address", "backup_address", "protocol", "remark",
        }
        unknown = sorted(set(patch) - allowed)
        if unknown:
            raise ValueError("不支持维护字段: " + ", ".join(unknown))
        values = dict(patch)
        if "name" in values and not str(values["name"] or "").strip():
            raise ValueError("设备名称不能为空")
        if "project_phase" in values:
            values["project_phase"] = normalize_project_phase(values["project_phase"])
        if "work_scope_status" in values:
            values["work_scope_status"] = normalize_work_scope_status(values["work_scope_status"])
            if values["work_scope_status"] != str(row["work_scope_status"] or "included"):
                values["work_scope_updated_at"] = datetime.now().isoformat(timespec="seconds")
                values["work_scope_updated_by"] = "local-desktop"
        if "debugging_status" in values:
            values["debugging_status"] = normalize_debugging_status(values["debugging_status"])
        vendor = str(values.get("device_vendor", row["device_vendor"]) or "")
        role = str(values.get("device_type", row["device_type"]) or "")
        if "device_vendor" in values or "device_type" in values:
            vendor, role = validate_device_vendor_type(vendor, role)
            values["device_vendor"] = vendor
            values["device_type"] = role
        if "primary_address" in values:
            normalized = normalize_ip_address(values["primary_address"])
            conflict = conn.execute(
                "SELECT id,name FROM devices WHERE normalized_primary_address=? AND device_uuid<>?",
                (normalized, str(row["device_uuid"])),
            ).fetchone()
            if conflict:
                raise DevicePrimaryAddressConflictError(
                    str(normalized or ""),
                    device_id=int(conflict["id"]),
                    device_name=str(conflict["name"] or ""),
                )
            values["primary_address"] = str(values["primary_address"] or "").strip()
            values["normalized_primary_address"] = normalized
        if "group_id" in values and values["group_id"] is not None:
            if not conn.execute("SELECT 1 FROM device_groups WHERE id=?", (values["group_id"],)).fetchone():
                raise ValueError("设备分组不存在")
        if "mac_address" in values:
            mac_text = str(values["mac_address"] or "").strip()
            if mac_text:
                canonical_mac = normalize_mac(mac_text)
                if canonical_mac is None:
                    raise ValueError("MAC 地址格式无效")
                requested_key = normalize_mac_key(canonical_mac)
                conflicts = conn.execute(
                    "SELECT device_uuid,mac_address FROM devices "
                    "WHERE device_uuid<>? AND trim(COALESCE(mac_address,''))<>''",
                    (str(row["device_uuid"]),),
                ).fetchall()
                if any(
                    normalize_mac_key(conflict["mac_address"]) == requested_key
                    for conflict in conflicts
                ):
                    raise ValueError("MAC 地址已由当前局点的其他设备使用")
                values["mac_address"] = canonical_mac
            else:
                values["mac_address"] = None
        if "protocol" in values:
            protocol = str(values["protocol"] or "").strip().upper()
            if protocol not in {"SSH", "TELNET", "SNMP"}:
                raise ValueError("登录协议无效")
            values["protocol"] = protocol
        return values

    def record_maintenance_failure(
        self, *, batch_id: str, site_id: str, device_uuid: str, actor: str,
        patch: dict[str, object | None], before: dict[str, object],
        error_code: str, error_message: str, attempt: int,
    ) -> None:
        with closing(self.database.connect()) as conn:
            self._insert_maintenance_audit(
                conn, batch_id=batch_id, site_id=site_id, device_uuid=device_uuid,
                actor=actor, patch=patch, before=before, after={}, result="failed",
                error_code=error_code, error_message=error_message, attempt=attempt,
            )
            conn.commit()

    @staticmethod
    def _insert_maintenance_audit(
        conn: sqlite3.Connection, *, batch_id: str, site_id: str, device_uuid: str,
        actor: str, patch: dict[str, object | None], before: dict[str, object],
        after: dict[str, object], result: str, attempt: int,
        error_code: str = "", error_message: str = "",
    ) -> None:
        conn.execute(
            "INSERT INTO device_maintenance_audit "
            "(audit_id,batch_id,site_id,device_uuid,actor,attempted_fields_json,"
            "before_json,after_json,result,error_code,error_message,attempt,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex, batch_id, site_id, device_uuid, actor,
                json.dumps(patch, ensure_ascii=False, sort_keys=True),
                json.dumps(before, ensure_ascii=False, sort_keys=True),
                json.dumps(after, ensure_ascii=False, sort_keys=True), result,
                error_code, error_message, attempt,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )

    def deletion_preview(
        self, device_uuids: list[str], *, require_optical_history_retention: bool = False,
    ) -> dict[str, object]:
        keys = self._normalize_deletion_targets(device_uuids)
        with closing(self.database.connect_readonly()) as conn:
            conn.execute("BEGIN")
            revision = self._base_revision(conn)
            rows = self._load_deletion_targets(conn, keys)
            missing = [key for key in keys if key not in rows]
            if missing:
                raise DeviceDeletionTargetNotFoundError(
                    "待删除设备不存在或已被删除", device_uuids=missing
                )
            if require_optical_history_retention:
                self._require_safe_optical_history_deletion(conn, keys)
            items = [self._deletion_preview_item(conn, rows[key]) for key in keys]
        return {"base_revision": revision, "items": items}

    def delete_many_by_uuid(
        self,
        device_uuids: list[str],
        *,
        expected_revision: str | None = None,
        deleted_by: str | None = None,
        site_id: str = "",
        require_optical_history_retention: bool = False,
    ) -> dict[str, object]:
        keys = self._normalize_deletion_targets(device_uuids)
        if expected_revision is None or not str(deleted_by or "").strip():
            raise AssetDeletionBlockedError()
        if not keys:
            return {
                "deleted": 0,
                "device_uuids": [],
                "base_revision": str(expected_revision),
                "items": [],
            }
        with closing(self.database.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if require_optical_history_retention:
                    # Current-table checks do not prove a restorable archive.
                    # Re-check under the same writer lock as the legacy purge.
                    self._require_safe_optical_history_deletion(conn, keys)
                # Older site databases still have the legacy immutable-delete
                # triggers; this explicit purge is the approved boundary that
                # removes those device-owned audit rows in the same transaction.
                conn.execute("DROP TRIGGER IF EXISTS trg_device_deletion_audit_immutable_delete")
                conn.execute("DROP TRIGGER IF EXISTS trg_device_maintenance_audit_immutable_delete")
                revision = self._base_revision(conn)
                if revision != str(expected_revision):
                    raise DeviceDeletionRevisionConflictError(
                        "设备或工程关系已变化，请重新确认删除",
                        device_uuids=keys,
                    )
                rows = self._load_deletion_targets(conn, keys)
                missing = [key for key in keys if key not in rows]
                if missing:
                    raise DeviceDeletionTargetNotFoundError(
                        "待删除设备不存在或已被删除", device_uuids=missing
                    )

                items: list[dict[str, object]] = []
                for key in keys:
                    row = rows[key]
                    preview = self._deletion_preview_item(conn, row)
                    self._remove_current_device_state(conn, key)
                    self._delete_device_history(conn, key)
                    deleted = conn.execute(
                        "DELETE FROM devices WHERE device_uuid = ?", (key,)
                    ).rowcount
                    if deleted != 1:
                        raise sqlite3.DatabaseError("设备主体删除后复核失败")
                    self._verify_history_deleted(
                        conn, key, dict(preview["history_counts"])
                    )
                    items.append(
                        {
                            "device_uuid": key,
                            "device_name": str(row["name"] or ""),
                            "primary_address": str(row["primary_address"] or ""),
                            "status": "deleted",
                            "history_counts": preview["history_counts"],
                        }
                    )

                remaining = self._load_deletion_targets(conn, keys)
                if remaining:
                    raise sqlite3.DatabaseError("设备主体批量删除后复核失败")
                result_revision = self._base_revision(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "deleted": len(keys),
            "device_uuids": keys,
            "base_revision": result_revision,
            "items": items,
        }

    @staticmethod
    def _normalize_deletion_targets(device_uuids: Iterable[str]) -> list[str]:
        return list(dict.fromkeys(str(value).strip() for value in device_uuids if str(value).strip()))

    @staticmethod
    def _base_revision(conn: sqlite3.Connection) -> str:
        row = conn.execute(
            "SELECT value FROM schema_metadata WHERE key='base_data_revision'"
        ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("base_data_revision metadata missing")
        return str(row[0])

    @staticmethod
    def _load_deletion_targets(
        conn: sqlite3.Connection, device_uuids: list[str]
    ) -> dict[str, sqlite3.Row]:
        if not device_uuids:
            return {}
        placeholders = ",".join("?" for _ in device_uuids)
        rows = conn.execute(
            "SELECT d.*, f.model AS collected_model, "
            "f.serial_number AS collected_serial_number "
            f"FROM {device_engineering_read_source(conn)} d LEFT JOIN device_facts f ON f.device_uuid=d.device_uuid "
            f"WHERE d.device_uuid IN ({placeholders})",
            device_uuids,
        ).fetchall()
        return {str(row["device_uuid"]): row for row in rows}

    def _deletion_preview_item(
        self, conn: sqlite3.Connection, row: sqlite3.Row
    ) -> dict[str, object]:
        device_uuid = str(row["device_uuid"])
        return {
            "device_uuid": device_uuid,
            "name": str(row["name"] or ""),
            "primary_address": str(row["primary_address"] or ""),
            "vendor": str(row["device_vendor"] or ""),
            "model": str(row["collected_model"] or ""),
            "serial_number": str(row["collected_serial_number"] or ""),
            "history_counts": self._history_counts(conn, device_uuid),
        }

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone() is not None

    def _require_safe_optical_history_deletion(
        self, conn: sqlite3.Connection, device_uuids: list[str],
    ) -> None:
        if not self._table_exists(conn, "device_optical_modules_history"):
            return  # The legacy purge cannot remove a table which is absent.
        affected = [
            key for key in device_uuids
            if conn.execute(
                "SELECT 1 FROM device_optical_modules_history WHERE device_uuid=? LIMIT 1",
                (key,),
            ).fetchone() is not None
        ]
        if affected:
            raise DeviceDeletionOpticalHistoryConflictError(affected)

    def _history_counts(
        self, conn: sqlite3.Connection, device_uuid: str
    ) -> dict[str, int]:
        groups = {
            "fact_history": (
                ("device_facts_history", "device_uuid"),
                ("device_interfaces_history", "device_uuid"),
                ("device_optical_modules_history", "device_uuid"),
                ("device_lldp_neighbors_history", "device_uuid"),
                ("device_fact_recent", "device_uuid"),
            ),
            "ac_history": (
                ("ac_fit_ap_resource_history", "ac_device_uuid"),
                ("ac_fit_ap_connection_history", "ac_device_uuid"),
                ("ac_fit_ap_unauthenticated_history", "ac_device_uuid"),
                ("ac_fit_ap_optical_history", "ac_device_uuid"),
                ("ac_fit_ap_lldp_history", "ac_device_uuid"),
                ("ac_fit_ap_radio_history", "ac_device_uuid"),
                ("fit_ap_resource_recent", "ac_device_uuid"),
                ("fit_ap_unauthenticated_recent", "ac_device_uuid"),
                ("ap_resource_snapshots", "ac_device_uuid"),
            ),
        }
        counts: dict[str, int] = {}
        if self._table_exists(conn, "config_snapshots"):
            config_counts = conn.execute(
                "SELECT SUM(CASE WHEN type='diff' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type<>'diff' THEN 1 ELSE 0 END) "
                "FROM config_snapshots WHERE device_uuid=?",
                (device_uuid,),
            ).fetchone()
            counts["config_diffs"] = int(config_counts[0] or 0)
            counts["config_backups"] = int(config_counts[1] or 0)
        else:
            counts["config_diffs"] = 0
            counts["config_backups"] = 0
        for key, sources in groups.items():
            counts[key] = sum(
                int(
                    conn.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE "{column}"=?',
                        (device_uuid,),
                    ).fetchone()[0]
                )
                for table, column in sources
                if self._table_exists(conn, table)
            )
        ap_uuids = self._related_ap_uuids(conn, device_uuid)
        if ap_uuids:
            placeholders = ",".join("?" for _ in ap_uuids)
            values = sorted(ap_uuids)
            for table in (
                "fit_ap_lldp_history",
                "fit_ap_radio_history",
                "ap_lldp_history",
                "ap_optical_history",
            ):
                if self._table_exists(conn, table):
                    counts["ac_history"] += int(
                        conn.execute(
                            f'SELECT COUNT(*) FROM "{table}" WHERE ap_uuid IN ({placeholders})',
                            values,
                        ).fetchone()[0]
                    )
            if self._table_exists(conn, "optical_history"):
                counts["ac_history"] += int(
                    conn.execute(
                        "SELECT COUNT(*) FROM optical_history WHERE ap_uuid IN ("
                        f"{placeholders}) OR switch_device_id=?",
                        [*values, device_uuid],
                    ).fetchone()[0]
                )
        if self._table_exists(conn, "ap_optical_history"):
            counts["ac_history"] += int(
                conn.execute(
                    "SELECT COUNT(*) FROM ap_optical_history WHERE device_uuid=?",
                    (device_uuid,),
                ).fetchone()[0]
            )
        counts["relation_history"] = int(
            conn.execute(
                "SELECT COUNT(*) FROM rail_infra_relation_history "
                "WHERE source_uid=? OR target_uid=?",
                (device_uuid, device_uuid),
            ).fetchone()[0]
        )
        counts["audit_records"] = sum(
            int(
                conn.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE device_uuid=?',
                    (device_uuid,),
                ).fetchone()[0]
            )
            for table in ("device_deletion_audit", "device_maintenance_audit")
            if self._table_exists(conn, table)
        ) + self._relation_audit_count(conn, device_uuid)
        counts["other_records"] = (
            counts.get("fact_history", 0)
            + counts.get("ac_history", 0)
            + counts.get("relation_history", 0)
        )
        return counts

    @classmethod
    def _table_columns(cls, conn: sqlite3.Connection, table: str) -> set[str]:
        if not cls._table_exists(conn, table):
            return set()
        return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')}

    @classmethod
    def _related_ap_uuids(cls, conn: sqlite3.Connection, device_uuid: str) -> set[str]:
        result: set[str] = set()
        for table in (
            "ac_fit_ap_resources", "ac_fit_ap_details", "ac_fit_ap_radio_details",
            "ac_fit_ap_unauthenticated", "ac_fit_ap_optical", "ap_entities",
            "ap_resource_snapshots", "fit_ap_lldp_current", "fit_ap_radio_current",
            "optical_current", "trackside_ap_view_cache",
        ):
            columns = cls._table_columns(conn, table)
            if "ac_device_uuid" not in columns or "ap_uuid" not in columns:
                continue
            result.update(
                str(row[0])
                for row in conn.execute(
                    f'SELECT ap_uuid FROM "{table}" WHERE ac_device_uuid=?',
                    (device_uuid,),
                ).fetchall()
                if str(row[0] or "")
            )
        return result

    @classmethod
    def _relation_audit_rows(cls, conn: sqlite3.Connection, device_uuid: str) -> list[sqlite3.Row]:
        if not cls._table_exists(conn, "rail_infra_relation_audit"):
            return []
        return conn.execute(
            "SELECT audit_id, event_id, payload_json, response_json "
            "FROM rail_infra_relation_audit "
            "WHERE instr(payload_json, ?) > 0 OR instr(response_json, ?) > 0",
            (device_uuid, device_uuid),
        ).fetchall()

    @classmethod
    def _relation_audit_count(cls, conn: sqlite3.Connection, device_uuid: str) -> int:
        return len(cls._relation_audit_rows(conn, device_uuid))

    @classmethod
    def _remove_device_from_json(cls, value: object, device_uuid: str) -> object:
        identity_keys = ("device_uuid", "device_id", "ac_device_uuid", "source_uid", "target_uid")
        if isinstance(value, list):
            result: list[object] = []
            for item in value:
                if isinstance(item, dict) and any(
                    str(item.get(key) or "") == device_uuid for key in identity_keys
                ):
                    continue
                result.append(cls._remove_device_from_json(item, device_uuid))
            return result
        if isinstance(value, dict):
            if any(str(value.get(key) or "") == device_uuid for key in identity_keys):
                return None
            return {
                key: cls._remove_device_from_json(item, device_uuid)
                for key, item in value.items()
                if not (key in identity_keys and str(item or "") == device_uuid)
            }
        return value

    def _delete_relation_audit_rows(self, conn: sqlite3.Connection, device_uuid: str) -> None:
        for row in self._relation_audit_rows(conn, device_uuid):
            values: dict[str, object] = {}
            for column in ("payload_json", "response_json"):
                try:
                    parsed = json.loads(str(row[column] or ""))
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                scrubbed = self._remove_device_from_json(parsed, device_uuid)
                values[column] = None if scrubbed in (None, [], {}) else json.dumps(
                    scrubbed, ensure_ascii=False, sort_keys=True
                )
            if values.get("payload_json") is None or values.get("response_json") is None:
                conn.execute("DELETE FROM rail_infra_relation_audit WHERE audit_id=?", (row["audit_id"],))
            elif values:
                conn.execute(
                    "UPDATE rail_infra_relation_audit SET payload_json=?, response_json=? WHERE audit_id=?",
                    (values["payload_json"], values["response_json"], row["audit_id"]),
                )

    def _delete_device_history(self, conn: sqlite3.Connection, device_uuid: str) -> None:
        ap_uuids = self._related_ap_uuids(conn, device_uuid)
        relation_events = [
            str(row[0])
            for row in conn.execute(
                "SELECT event_id FROM rail_infra_relation_history "
                "WHERE source_uid=? OR target_uid=?",
                (device_uuid, device_uuid),
            ).fetchall()
        ]
        if relation_events and self._table_exists(conn, "rail_infra_relation_audit"):
            placeholders = ",".join("?" for _ in relation_events)
            conn.execute(
                "DELETE FROM rail_infra_relation_audit WHERE event_id IN ("
                f"{placeholders})",
                relation_events,
            )
        conn.execute(
            "DELETE FROM rail_infra_relation_history WHERE source_uid=? OR target_uid=?",
            (device_uuid, device_uuid),
        )
        self._delete_relation_audit_rows(conn, device_uuid)
        for table, column in (
            ("device_facts_history", "device_uuid"),
            ("device_interfaces_history", "device_uuid"),
            ("device_optical_modules_history", "device_uuid"),
            ("device_lldp_neighbors_history", "device_uuid"),
            ("device_fact_recent", "device_uuid"),
            ("ac_fit_ap_resource_history", "ac_device_uuid"),
            ("ac_fit_ap_connection_history", "ac_device_uuid"),
            ("ac_fit_ap_unauthenticated_history", "ac_device_uuid"),
            ("ac_fit_ap_optical_history", "ac_device_uuid"),
            ("ac_fit_ap_lldp_history", "ac_device_uuid"),
            ("ac_fit_ap_radio_history", "ac_device_uuid"),
            ("fit_ap_resource_recent", "ac_device_uuid"),
            ("fit_ap_unauthenticated_recent", "ac_device_uuid"),
            ("ap_resource_snapshots", "ac_device_uuid"),
            ("trackside_ap_optical_lifecycle", "device_uid"),
        ):
            if self._table_exists(conn, table):
                conn.execute(f'DELETE FROM "{table}" WHERE "{column}"=?', (device_uuid,))
        if ap_uuids:
            placeholders = ",".join("?" for _ in ap_uuids)
            values = sorted(ap_uuids)
            for table in (
                "fit_ap_lldp_history", "fit_ap_radio_history", "ap_lldp_history", "ap_optical_history",
            ):
                if self._table_exists(conn, table) and "ap_uuid" in self._table_columns(conn, table):
                    conn.execute(
                        f'DELETE FROM "{table}" WHERE ap_uuid IN ({placeholders})',
                        values,
                    )
            if self._table_exists(conn, "optical_history"):
                conn.execute(
                    "DELETE FROM optical_history WHERE ap_uuid IN ("
                    f"{placeholders}) OR switch_device_id=?",
                    [*values, device_uuid],
                )
            if self._table_exists(conn, "trackside_ap_optical_lifecycle"):
                conn.execute(
                    "DELETE FROM trackside_ap_optical_lifecycle WHERE ap_uuid IN ("
                    f"{placeholders})",
                    values,
                )
        if self._table_exists(conn, "ap_optical_history"):
            conn.execute("DELETE FROM ap_optical_history WHERE device_uuid=?", (device_uuid,))
        if self._table_exists(conn, "config_snapshots"):
            conn.execute("DELETE FROM config_snapshots WHERE device_uuid=?", (device_uuid,))
        for table in ("device_deletion_audit", "device_maintenance_audit"):
            if self._table_exists(conn, table):
                conn.execute(f'DELETE FROM "{table}" WHERE device_uuid=?', (device_uuid,))

    @staticmethod
    def _relationship_snapshot(
        conn: sqlite3.Connection, device_uuid: str
    ) -> dict[str, list[dict[str, object]]]:
        queries = {
            "device_project": (
                "SELECT * FROM rail_infra_device_project WHERE device_uuid=?",
                (device_uuid,),
            ),
            "device_link": (
                "SELECT * FROM rail_infra_device_link WHERE device_uuid=?",
                (device_uuid,),
            ),
            "device_section": (
                "SELECT * FROM rail_infra_device_section WHERE device_uuid=?",
                (device_uuid,),
            ),
            "ac_service": (
                "SELECT * FROM rail_infra_ac_service WHERE ac_device_uuid=?",
                (device_uuid,),
            ),
            "train_mr": (
                "SELECT * FROM rail_infra_train_mr WHERE device_uuid=?",
                (device_uuid,),
            ),
            "relation_state": (
                "SELECT * FROM rail_infra_relation_state "
                "WHERE source_uid=? OR target_uid=?",
                (device_uuid, device_uuid),
            ),
        }
        return {
            name: [dict(row) for row in conn.execute(sql, params).fetchall()]
            for name, (sql, params) in queries.items()
        }

    def _append_relationship_termination_history(
        self,
        conn: sqlite3.Connection,
        *,
        device_uuid: str,
        relationships: dict[str, list[dict[str, object]]],
        actor: str,
    ) -> list[str]:
        changed_at = datetime.now().isoformat(timespec="seconds")
        event_ids: list[str] = []
        for relation_type, rows in relationships.items():
            if relation_type == "relation_state":
                continue
            for row in rows:
                source_uid, target_uid = self._relationship_endpoints(
                    relation_type, row, device_uuid
                )
                event_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO rail_infra_relation_history "
                    "(event_id,relation_type,relation_id,action,source_uid,target_uid,"
                    "before_json,after_json,reason,actor,changed_at,revision) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        event_id,
                        relation_type,
                        self._relationship_id(relation_type, row),
                        "terminate",
                        source_uid,
                        target_uid,
                        json.dumps(row, ensure_ascii=False, sort_keys=True),
                        "{}",
                        "device_deleted",
                        str(actor or ""),
                        changed_at,
                        self._base_revision(conn),
                    ),
                )
                event_ids.append(event_id)
        return event_ids

    @staticmethod
    def _relationship_endpoints(
        relation_type: str, row: dict[str, object], device_uuid: str
    ) -> tuple[str, str]:
        if relation_type == "device_link":
            return str(row.get("node_uid") or ""), device_uuid
        if relation_type == "train_mr":
            return str(row.get("train_uid") or ""), device_uuid
        if relation_type == "ac_service":
            return device_uuid, str(row.get("node_uid") or "")
        if relation_type == "device_project":
            return device_uuid, str(row.get("project_id") or "")
        return device_uuid, str(row.get("section_uid") or "")

    @staticmethod
    def _relationship_id(relation_type: str, row: dict[str, object]) -> str:
        fields = {
            "device_project": ("device_uuid", "project_id"),
            "device_link": ("node_uid", "device_uuid"),
            "device_section": ("device_uuid", "section_uid"),
            "ac_service": ("ac_device_uuid", "node_uid"),
            "train_mr": ("assignment_id",),
        }[relation_type]
        return f"deleted:{relation_type}:" + ":".join(
            str(row.get(field) or "") for field in fields
        )

    @staticmethod
    def _identity_snapshot(row: sqlite3.Row) -> dict[str, object]:
        fields = (
            "device_uuid",
            "name",
            "system_name",
            "mac_address",
            "station",
            "station_id",
            "location",
            "group_id",
            "device_vendor",
            "device_type",
            "project_phase",
            "work_scope_status",
            "debugging_status",
            "primary_address",
            "normalized_primary_address",
            "backup_address",
            "protocol",
            "port",
            "remark",
            "created_at",
            "updated_at",
            "collected_model",
            "collected_serial_number",
        )
        return {field: row[field] for field in fields}

    def _write_deletion_audit(
        self,
        conn: sqlite3.Connection,
        *,
        row: sqlite3.Row,
        preview: dict[str, object],
        relationships: dict[str, list[dict[str, object]]],
        base_revision: str,
        deleted_by: str,
        site_id: str,
    ) -> None:
        conn.execute(
            "INSERT INTO device_deletion_audit "
            "(audit_id,site_id,device_uuid,device_name,primary_address,device_vendor,"
            "device_model,serial_number,snapshot_json,relationship_snapshot_json,"
            "history_counts_json,base_revision,deleted_by,deleted_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex,
                str(site_id or ""),
                str(row["device_uuid"]),
                str(row["name"] or ""),
                str(row["primary_address"] or ""),
                str(row["device_vendor"] or ""),
                str(row["collected_model"] or ""),
                str(row["collected_serial_number"] or ""),
                json.dumps(self._identity_snapshot(row), ensure_ascii=False, sort_keys=True),
                json.dumps(relationships, ensure_ascii=False, sort_keys=True),
                json.dumps(preview["history_counts"], ensure_ascii=True, sort_keys=True),
                str(base_revision),
                str(deleted_by or ""),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )

    def _remove_current_device_state(
        self, conn: sqlite3.Connection, device_uuid: str
    ) -> None:
        ap_uuids = {
            str(row[0])
            for table in ("ac_fit_ap_resources", "ap_entities")
            if self._table_exists(conn, table)
            for row in conn.execute(
                f'SELECT ap_uuid FROM "{table}" WHERE ac_device_uuid=?',
                (device_uuid,),
            ).fetchall()
            if str(row[0] or "")
        }
        conn.execute(
            "UPDATE device_lldp_neighbors SET neighbor_device_uuid=NULL "
            "WHERE neighbor_device_uuid=? AND device_uuid<>?",
            (device_uuid, device_uuid),
        )
        for table, column in (
            ("ap_identity_entities", "ac_device_uuid"),
            ("ac_ap_summary", "ac_device_uuid"),
            ("ac_fit_ap_details", "ac_device_uuid"),
            ("ac_fit_ap_radio_details", "ac_device_uuid"),
            ("ac_fit_ap_unauthenticated", "ac_device_uuid"),
            ("ac_fit_ap_unauthenticated_summary", "ac_device_uuid"),
            ("ac_fit_ap_optical", "ac_device_uuid"),
            ("fit_ap_lldp_current", "ac_device_uuid"),
            ("ac_fit_ap_resources", "ac_device_uuid"),
            ("ap_entities", "ac_device_uuid"),
        ):
            if self._table_exists(conn, table):
                conn.execute(f'DELETE FROM "{table}" WHERE "{column}"=?', (device_uuid,))
        if ap_uuids:
            placeholders = ",".join("?" for _ in ap_uuids)
            values = sorted(ap_uuids)
            for table in ("fit_ap_radio_current", "optical_current", "trackside_ap_optical_lifecycle"):
                if self._table_exists(conn, table):
                    conn.execute(
                        f'DELETE FROM "{table}" WHERE ap_uuid IN ({placeholders})',
                        values,
                    )
            if self._table_exists(conn, "trackside_ap_view_cache"):
                conn.execute(
                    "DELETE FROM trackside_ap_view_cache "
                    f"WHERE ap_uuid IN ({placeholders})",
                    values,
                )
        if self._table_exists(conn, "trackside_ap_view_cache"):
            conn.execute(
                "DELETE FROM trackside_ap_view_cache WHERE switch_uuid=?", (device_uuid,)
            )
        if self._table_exists(conn, "optical_current"):
            conn.execute(
                "DELETE FROM optical_current WHERE switch_device_id=?", (device_uuid,)
            )
        if self._table_exists(conn, "trackside_ap_optical_lifecycle"):
            conn.execute(
                "DELETE FROM trackside_ap_optical_lifecycle WHERE device_uid=?", (device_uuid,)
            )
        conn.execute(
            "DELETE FROM rail_infra_relation_state WHERE source_uid=? OR target_uid=?",
            (device_uuid, device_uuid),
        )
        for table, column in (
            ("rail_infra_device_project", "device_uuid"),
            ("rail_infra_device_link", "device_uuid"),
            ("rail_infra_device_section", "device_uuid"),
            ("rail_infra_ac_service", "ac_device_uuid"),
            ("rail_infra_train_mr", "device_uuid"),
            ("device_credential_states", "device_uuid"),
            ("device_facts", "device_uuid"),
            ("device_interfaces", "device_uuid"),
            ("device_optical_modules", "device_uuid"),
            ("device_lldp_neighbors", "device_uuid"),
        ):
            conn.execute(f'DELETE FROM "{table}" WHERE "{column}"=?', (device_uuid,))

    def _verify_history_deleted(
        self,
        conn: sqlite3.Connection,
        device_uuid: str,
        before: dict[str, int],
    ) -> None:
        after = self._history_counts(conn, device_uuid)
        remaining = [key for key, count in before.items() if count and after.get(key, 0)]
        if remaining:
            raise sqlite3.DatabaseError(
                "设备历史删除复核失败: " + ", ".join(sorted(remaining))
            )

    def exists_by_uuid(self, device_uuid: str) -> bool:
        with self.database.connect() as conn:
            row = conn.execute("SELECT 1 FROM devices WHERE device_uuid = ? LIMIT 1", (device_uuid,)).fetchone()
        return row is not None

    def find_by_primary_address(
        self,
        primary_address: object,
        *,
        exclude_device_id: int | None = None,
    ) -> Device | None:
        normalized = normalize_ip_address(primary_address)
        if normalized is None:
            return None
        clauses = ["normalized_primary_address = ?"]
        params: list[object] = [normalized]
        if exclude_device_id is not None:
            clauses.append("id <> ?")
            params.append(int(exclude_device_id))
        with self.database.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM {device_engineering_read_source(conn)}
                WHERE {' AND '.join(clauses)}
                ORDER BY id
                LIMIT 2
                """,
                params,
            ).fetchall()
            states = read_device_credential_states(
                conn, [str(row["device_uuid"]) for row in rows]
            )
        if len(rows) > 1:
            first = rows[0]
            raise DevicePrimaryAddressConflictError(
                normalized,
                device_id=int(first["id"]),
                device_name=str(first["name"] or ""),
                site_name=self._site_name(),
            )
        return self._device_from_row(rows[0], states) if rows else None

    def list(
        self,
        search: str | None = None,
        vendor: str | None = None,
        device_type: str | None = None,
        group_filter: int | str | None = None,
        project_phase: str | None = None,
        work_scope_status: str | None = None,
        debugging_status: str | None = None,
        group_values: list[str] | None = None,
        vendor_values: list[str] | None = None,
        device_type_values: list[str] | None = None,
        device_category_values: list[str] | None = None,
        device_subcategory_values: list[str] | None = None,
        project_phase_values: list[str] | None = None,
        work_scope_status_values: list[str] | None = None,
        debugging_status_values: list[str] | None = None,
    ) -> list[Device]:
        clauses: list[str] = []
        params: list[object] = []
        if search:
            like = f"%{search}%"
            clauses.append("(" + " OR ".join(f"{column} LIKE ?" for column in SEARCH_COLUMNS) + ")")
            params.extend([like] * len(SEARCH_COLUMNS))
        if vendor:
            clauses.append("d.device_vendor = ?")
            params.append(vendor)
        if device_type:
            clauses.append("d.device_type = ?")
            params.append(device_type)
        if project_phase and project_phase != "all":
            clauses.append("d.project_phase = ?")
            params.append(normalize_project_phase(project_phase))
        if work_scope_status and work_scope_status != "all":
            clauses.append("d.work_scope_status = ?")
            params.append(normalize_work_scope_status(work_scope_status))
        if debugging_status and debugging_status != "all":
            clauses.append("d.debugging_status = ?")
            params.append(normalize_debugging_status(debugging_status))
        if group_filter == "__ungrouped__":
            clauses.append("d.group_id IS NULL")
        elif group_filter is not None:
            clauses.append("d.group_id = ?")
            params.append(int(group_filter))
        for values, field in (
            (vendor_values, "d.device_vendor"),
            (device_type_values, "d.device_type"),
            (project_phase_values, "d.project_phase"),
            (work_scope_status_values, "d.work_scope_status"),
            (debugging_status_values, "d.debugging_status"),
        ):
            selected = self._normalized_list_filter(values)
            if not selected:
                continue
            if field == "d.project_phase":
                selected = [normalize_project_phase(value) for value in selected]
            elif field == "d.work_scope_status":
                selected = [normalize_work_scope_status(value) for value in selected]
            elif field == "d.debugging_status":
                selected = [normalize_debugging_status(value) for value in selected]
            clauses.append(f"{field} IN ({','.join('?' for _ in selected)})")
            params.extend(selected)
        selected_groups = self._normalized_list_filter(group_values)
        if selected_groups:
            include_ungrouped = "__ungrouped__" in selected_groups
            group_ids: list[int] = []
            for value in selected_groups:
                if value == "__ungrouped__":
                    continue
                if not value.isdecimal() or int(value) <= 0:
                    raise ValueError("设备分组筛选值无效")
                group_ids.append(int(value))
            group_clauses: list[str] = []
            if group_ids:
                group_clauses.append(f"d.group_id IN ({','.join('?' for _ in group_ids)})")
                params.extend(group_ids)
            if include_ungrouped:
                group_clauses.append("d.group_id IS NULL")
            clauses.append("(" + " OR ".join(group_clauses) + ")")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self.database.connect()) as conn, conn:
            rows = conn.execute(
                f"""
                SELECT d.*
                FROM {device_engineering_read_source(conn)} d
                LEFT JOIN device_groups g ON g.id = d.group_id
                {where}
                ORDER BY d.name ASC, d.system_name ASC, d.primary_address ASC, d.id ASC
                """,
                params,
            ).fetchall()
            states = read_device_credential_states(
                conn, [str(row["device_uuid"]) for row in rows]
            )
        devices = [self._device_from_row(row, states) for row in rows]
        if device_category_values or device_subcategory_values:
            devices = [
                device
                for device in devices
                if matches_classification_filters(
                    device.device_vendor,
                    device.device_type,
                    device_category_values,
                    device_subcategory_values,
                )
            ]
        return sorted(devices, key=_device_natural_sort_key)

    @staticmethod
    def _normalized_list_filter(values: object) -> list[str]:
        if values is None:
            return []
        if not isinstance(values, (list, tuple)) or len(values) > 100:
            raise ValueError("设备多选筛选最多支持 100 个值")
        if any(not isinstance(value, str) or len(value) > 200 for value in values):
            raise ValueError("设备多选筛选值无效或过长")
        return list(dict.fromkeys(value.strip() for value in values if value.strip()))

    def update_classification_many(
        self,
        device_uuids: list[str],
        *,
        project_phase: str | None = None,
        work_scope_status: str | None = None,
        debugging_status: str | None = None,
        reason: str | None = None,
        updated_by: str | None = None,
    ) -> int:
        unique_uuids = list(dict.fromkeys(str(value).strip() for value in device_uuids))
        if not unique_uuids:
            raise ValueError("至少选择一台设备")
        assignments: list[str] = []
        params: list[object] = []
        now = datetime.now().isoformat(timespec="seconds")
        if work_scope_status is not None:
            assignments.extend(
                (
                    "work_scope_status = ?",
                    "work_scope_reason = ?",
                    "work_scope_updated_at = ?",
                    "work_scope_updated_by = ?",
                )
            )
            params.extend(
                (
                    normalize_work_scope_status(work_scope_status),
                    str(reason or "").strip() or None,
                    now,
                    str(updated_by or "").strip() or None,
                )
            )
        if debugging_status is not None:
            assignments.extend(("debugging_status = ?",))
            params.append(normalize_debugging_status(debugging_status))
        if not assignments and project_phase is None:
            raise ValueError("未提供要修改的建设阶段、调试状态或收集范围")
        assignments.append("updated_at = ?")
        params.append(now)
        placeholders = ", ".join("?" for _ in unique_uuids)
        with self.database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM devices WHERE device_uuid IN ({placeholders})",
                    unique_uuids,
                ).fetchone()[0]
            )
            if count != len(unique_uuids):
                raise KeyError("部分设备不存在，未修改任何设备")
            if project_phase is not None:
                phase = normalize_project_phase(project_phase)
                if self._table_exists(conn, "rail_device_engineering"):
                    for device_uuid in unique_uuids:
                        save_device_engineering(conn, device_uuid, self.database.path.parent.parent.name, project_phase=phase)
                else:
                    assignments.append("project_phase = ?")
                    params.append(phase)
            cursor = conn.execute(
                f"""
                UPDATE devices
                SET {', '.join(assignments)}
                WHERE device_uuid IN ({placeholders})
                """,
                [*params, *unique_uuids],
            )
            conn.commit()
        return int(cursor.rowcount or 0)

    def update_device_classification_batch(
        self,
        device_uuids: list[str],
        *,
        device_vendor: str | None = None,
        device_category: str | None = None,
        device_subcategory: str | None = None,
        updated_by: str | None = None,
    ) -> list[dict[str, object]]:
        """Apply catalog classification per device and retain partial results.

        Classification is a projection of the existing vendor/role columns. A
        savepoint per device prevents one invalid catalog combination from
        aborting otherwise valid selections while preserving all other device
        fields and their existing UUIDs.
        """

        unique_uuids = list(dict.fromkeys(str(value).strip() for value in device_uuids if str(value).strip()))
        if not unique_uuids:
            raise ValueError("至少选择一台设备")
        requested_vendor = (
            normalize_device_vendor_text(device_vendor)
            if device_vendor is not None
            else None
        )
        requested_category = (
            normalize_category_code(device_category)
            if device_category is not None
            else None
        )
        requested_subcategory = (
            normalize_subcategory_code(device_subcategory)
            if device_subcategory is not None
            else None
        )
        now = datetime.now().isoformat(timespec="seconds")
        results: list[dict[str, object]] = []
        placeholders = ", ".join("?" for _ in unique_uuids)
        with self.database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"SELECT device_uuid, name, device_vendor, device_type FROM devices WHERE device_uuid IN ({placeholders})",
                unique_uuids,
            ).fetchall()
            by_uuid = {str(row[0]): row for row in rows}
            for device_uuid in unique_uuids:
                row = by_uuid.get(device_uuid)
                base = {"device_uuid": device_uuid, "device_name": str(row[1] or "") if row else ""}
                if row is None:
                    results.append({**base, "success": False, "message": "设备不存在"})
                    continue
                current_vendor = str(row[2] or "")
                current_role = str(row[3] or "")
                current = classify_device(current_vendor, current_role)
                target_vendor = requested_vendor or current_vendor
                target_category = requested_category or current.category_code
                target_subcategory = requested_subcategory or current.subcategory_code
                if requested_category is not None and requested_subcategory is None and target_category != UNCLASSIFIED:
                    available = SMART_HUB_CATALOG.get(canonical_vendor_code(target_vendor), {}).get(target_category, ())
                    if target_subcategory not in available:
                        target_subcategory = str(available[0]) if available else target_subcategory
                elif requested_subcategory is not None and requested_category is None and target_subcategory != UNCLASSIFIED:
                    if target_subcategory not in SMART_HUB_CATALOG.get(canonical_vendor_code(target_vendor), {}).get(target_category, ()):
                        target_category = next(
                            (
                                category
                                for category, subcategories in SMART_HUB_CATALOG.get(canonical_vendor_code(target_vendor), {}).items()
                                if target_subcategory in subcategories
                            ),
                            target_category,
                        )
                target_role = current_role
                try:
                    if target_category == UNCLASSIFIED and target_subcategory == UNCLASSIFIED:
                        if requested_vendor is not None and current.category_code != UNCLASSIFIED:
                            raise ValueError("已适配设备不能因只修改厂商而变为未分类")
                    else:
                        roles = writable_roles(target_vendor, target_category, target_subcategory)
                        if not roles:
                            raise ValueError("该 SmartHub 分类当前无法无损写入 NetConsole 业务角色")
                        target_role = current_role if current_role in roles else roles[0]
                    validate_classification_selection(
                        target_vendor,
                        target_category,
                        target_subcategory,
                        target_role,
                    )
                    stored_vendor = PREFERRED_VENDOR_VALUES.get(
                        canonical_vendor_code(target_vendor), target_vendor
                    )
                    conn.execute("SAVEPOINT device_classification")
                    conn.execute(
                        "UPDATE devices SET device_vendor = ?, device_type = ?, updated_at = ? WHERE device_uuid = ?",
                        (stored_vendor, target_role, now, device_uuid),
                    )
                    conn.execute("RELEASE SAVEPOINT device_classification")
                    final = classify_device(stored_vendor, target_role)
                    results.append(
                        {
                            **base,
                            "success": True,
                            "message": "分类已更新",
                            "device_vendor": stored_vendor,
                            "device_category": final.category_code,
                            "device_subcategory": final.subcategory_code,
                        }
                    )
                except (ValueError, sqlite3.Error) as exc:
                    try:
                        conn.execute("ROLLBACK TO SAVEPOINT device_classification")
                        conn.execute("RELEASE SAVEPOINT device_classification")
                    except sqlite3.Error:
                        pass
                    results.append({**base, "success": False, "message": str(exc)})
            conn.commit()
        return results

    def update_group(self, device_id: int, group_id: int | None) -> Device:
        with self.database.connect() as conn:
            conn.execute(
                "UPDATE devices SET group_id = ?, updated_at = ? WHERE id = ?",
                (group_id, datetime.now().isoformat(timespec="seconds"), device_id),
            )
            conn.commit()
        return self.get(device_id)

    def update_https_port(self, device_id: int, https_port: int | None) -> Device:
        if https_port is not None and not 1 <= int(https_port) <= 65535:
            raise ValueError(f"Invalid HTTPS port: {https_port}")
        with self.database.connect() as conn:
            conn.execute(
                "UPDATE devices SET https_port = ?, updated_at = ? WHERE id = ?",
                (https_port, datetime.now().isoformat(timespec="seconds"), device_id),
            )
            conn.commit()
        return self.get(device_id)

    def update_system_name_by_uuid(self, device_uuid: str, system_name: str) -> bool:
        value = str(system_name or "").strip()
        if not device_uuid or not value:
            return False
        with self.database.connect() as conn:
            cursor = conn.execute(
                "UPDATE devices SET system_name = ?, updated_at = ? WHERE device_uuid = ?",
                (value, datetime.now().isoformat(timespec="seconds"), device_uuid),
            )
            conn.commit()
        return cursor.rowcount > 0

    def update_sysname_by_uuid(self, device_uuid: str, sysname: str) -> bool:
        return self.update_system_name_by_uuid(device_uuid, sysname)

    def update_mac_address_by_uuid(self, device_uuid: str, mac_address: str) -> bool:
        value = str(mac_address or "").strip()
        if not device_uuid or not value:
            return False
        with self.database.connect() as conn:
            cursor = conn.execute(
                "UPDATE devices SET mac_address = ?, updated_at = ? WHERE device_uuid = ?",
                (value, datetime.now().isoformat(timespec="seconds"), device_uuid),
            )
            conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _canonical_secret_field(field: str, device: Device) -> str:
        if field != "password":
            return field
        return "telnet_password" if bool(device.telnet_enabled) and not bool(device.ssh_enabled) else "ssh_password"

    @staticmethod
    def _normalize_primary_address(device: Device) -> None:
        normalized = normalize_ip_address(device.primary_address)
        device.primary_address = normalized or ""
        device.normalized_primary_address = normalized

    def _primary_address_conflict(
        self, primary_address: object, conflict: Device | None
    ) -> DevicePrimaryAddressConflictError:
        normalized = normalize_ip_address(primary_address) or ""
        return DevicePrimaryAddressConflictError(
            normalized,
            device_id=int(conflict.id) if conflict and conflict.id is not None else None,
            device_name=str(conflict.name or "") if conflict else "",
            site_name=self._site_name(),
        )

    def _site_name(self) -> str:
        return self.database.path.parent.parent.name

    @staticmethod
    def _is_primary_address_integrity_error(exc: sqlite3.IntegrityError) -> bool:
        message = str(exc).casefold()
        return (
            "uq_devices_normalized_primary_address" in message
            or "devices.normalized_primary_address" in message
        )

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone() is not None

    @staticmethod
    def _device_from_row(
        row: sqlite3.Row,
        states: dict[str, dict[str, CredentialFieldResolution]],
    ) -> Device:
        raw = dict(row)
        device_uuid = str(raw.get("device_uuid") or "")
        values, resolution = resolve_device_credentials(
            raw, states.get(device_uuid, {})
        )
        device = Device.from_mapping(values)
        device.credential_status = resolution.status
        device.credential_source = resolution.source
        device.credential_error_code = resolution.error_code
        device.credential_field_statuses = {
            field: state.status for field, state in resolution.fields.items()
        }
        device.credential_field_sources = {
            field: state.source for field, state in resolution.fields.items()
        }
        device.credential_field_errors = {
            field: state.error_code for field, state in resolution.fields.items()
        }
        return device


def _device_natural_sort_key(device: Device) -> tuple[tuple[object, ...], tuple[object, ...], tuple[object, ...], int]:
    return (
        natural_text_key(device.name),
        natural_text_key(device.system_name),
        natural_text_key(device.primary_address),
        int(device.id or 0),
    )
