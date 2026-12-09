"""Persistence for field-level engineering overrides on device interfaces."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from netconsole.core.database import Database
from netconsole.services.interface_engineering_scope import (
    _DEBUGGING,
    _PHASES,
    normalize_override,
    resolve_interface_engineering_scope,
)
from netconsole.repositories.rail_device_engineering_repository import device_engineering_read_source
from netconsole.utils.interface_normalize import normalize_interface_name


class DeviceInterfaceEngineeringRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def list_overrides(self, device_uuid: str) -> dict[str, dict[str, object | None]]:
        if not self.database.exists():
            return {}
        with self.database.connect_readonly() as conn:
            tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "rail_device_interface_engineering" not in tables:
                return {}
            rows = conn.execute(
                "SELECT * FROM rail_device_interface_engineering WHERE device_uuid=?",
                (str(device_uuid),),
            ).fetchall()
        return {
            str(row["interface_key"]): dict(row)
            for row in rows
        }

    def save_override(
        self,
        *,
        device_uuid: str,
        interface_name: str,
        project_phase_override: str | None = None,
        debugging_status_override: str | None = None,
        collect_enabled_override: bool | None = None,
        reason: str = "",
        updated_by: str = "local_user",
    ) -> dict[str, object | None]:
        clean_name = str(interface_name or "").strip()
        interface_key = normalize_interface_name(clean_name).casefold()
        if not clean_name or not interface_key:
            raise ValueError("接口名称不能为空")
        phase = normalize_override(project_phase_override, _PHASES)
        if project_phase_override is not None and phase is None:
            raise ValueError("接口建设阶段无效")
        debugging = normalize_override(debugging_status_override, _DEBUGGING)
        if debugging_status_override is not None and debugging is None:
            raise ValueError("接口调试状态无效")
        if collect_enabled_override is not None and not isinstance(collect_enabled_override, bool):
            raise ValueError("接口收集状态无效")
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        values = (
            str(device_uuid), clean_name, interface_key, phase, debugging,
            None if collect_enabled_override is None else int(collect_enabled_override),
            str(reason or "").strip(), str(updated_by or "").strip(), timestamp,
        )
        with self.database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM devices WHERE device_uuid=?", (device_uuid,)).fetchone() is None:
                raise KeyError(device_uuid)
            conn.execute(
                """
                INSERT INTO rail_device_interface_engineering(
                    device_uuid, interface_name, interface_key,
                    project_phase_override, debugging_status_override,
                    collect_enabled_override, reason, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_uuid, interface_key) DO UPDATE SET
                    interface_name=excluded.interface_name,
                    project_phase_override=excluded.project_phase_override,
                    debugging_status_override=excluded.debugging_status_override,
                    collect_enabled_override=excluded.collect_enabled_override,
                    reason=excluded.reason,
                    updated_by=excluded.updated_by,
                    updated_at=excluded.updated_at
                """,
                values,
            )
            row = conn.execute(
                "SELECT * FROM rail_device_interface_engineering WHERE device_uuid=? AND interface_key=?",
                (device_uuid, interface_key),
            ).fetchone()
            conn.commit()
        return dict(row) if row is not None else {}

    def clear_override(self, *, device_uuid: str, interface_name: str) -> None:
        interface_key = normalize_interface_name(interface_name).casefold()
        if not interface_key:
            return
        with self.database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM rail_device_interface_engineering WHERE device_uuid=? AND interface_key=?",
                (device_uuid, interface_key),
            )
            conn.commit()

    def effective_scope(self, *, device_uuid: str, interface_name: str) -> dict[str, object]:
        interface_key = normalize_interface_name(interface_name).casefold()
        if not interface_key:
            raise ValueError("接口名称不能为空")
        with self.database.connect_readonly() as conn:
            device = conn.execute(
                f"SELECT project_phase, work_scope_status FROM {device_engineering_read_source(conn)} d WHERE d.device_uuid=?",
                (device_uuid,),
            ).fetchone()
            if device is None:
                raise KeyError(device_uuid)
            statuses: set[str] = set()
            tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"rail_infra_device_project", "rail_infra_project"} <= tables:
                statuses = {
                    str(row[0] or "").strip().casefold()
                    for row in conn.execute(
                        "SELECT engineering_status FROM rail_infra_device_project WHERE device_uuid=?",
                        (device_uuid,),
                    )
                    if str(row[0] or "").strip().casefold() in _DEBUGGING
                    and str(row[0] or "").strip().casefold() != "unspecified"
                }
            debugging = next(iter(statuses)) if len(statuses) == 1 else "unspecified"
            override = conn.execute(
                "SELECT * FROM rail_device_interface_engineering WHERE device_uuid=? AND interface_key=?",
                (device_uuid, interface_key),
            ).fetchone()
        return resolve_interface_engineering_scope(
            device_project_phase=device["project_phase"],
            device_debugging_status=debugging,
            device_collect_enabled=str(device["work_scope_status"] or "included") == "included",
            override=dict(override) if override is not None else None,
        )
