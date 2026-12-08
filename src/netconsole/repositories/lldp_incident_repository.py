"""Site-local LLDP incident queries and operator actions."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import datetime

from netconsole.core.database import Database
from netconsole.models.api.lldp_incident import (
    DeviceLldpIncidentActionDTO,
    DeviceLldpIncidentActionRequest,
    DeviceLldpIncidentDTO,
    DeviceLldpIncidentPageDTO,
)


class LldpIncidentClosedError(Exception):
    """The incident was already closed."""


class LldpIncidentRepository:
    def __init__(self, database: Database, site_id: str) -> None:
        self.database = database
        self.site_id = site_id

    def list(self, device_uuid: str, page: int, page_size: int) -> DeviceLldpIncidentPageDTO:
        with closing(self.database.connect_readonly()) as conn, conn:
            conn.execute("BEGIN")
            scope = (self.site_id, device_uuid)
            self._require_device(conn, device_uuid)
            total = conn.execute(
                "SELECT COUNT(*) FROM device_lldp_incidents WHERE site_id=? AND device_uuid=?",
                scope,
            ).fetchone()[0]
            rows = conn.execute(
                """SELECT id, local_interface, neighbor_sysname, neighbor_interface,
                          neighbor_mac, opened_at, recovered_at, status
                   FROM device_lldp_incidents WHERE site_id=? AND device_uuid=?
                   ORDER BY id DESC LIMIT ? OFFSET ?""",
                (*scope, page_size, (page - 1) * page_size),
            ).fetchall()
            return DeviceLldpIncidentPageDTO(
                items=self._with_actions(conn, rows), total=total, page=page, page_size=page_size
            )

    def append_action(
        self, device_uuid: str, incident_id: int, request: DeviceLldpIncidentActionRequest,
        *, actor: str | None,
    ) -> DeviceLldpIncidentDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_device(conn, device_uuid)
            row = conn.execute(
                """SELECT id, local_interface, neighbor_sysname, neighbor_interface,
                          neighbor_mac, opened_at, recovered_at, status FROM device_lldp_incidents
                   WHERE site_id=? AND device_uuid=? AND id=?""",
                (self.site_id, device_uuid, incident_id),
            ).fetchone()
            if row is None:
                raise KeyError(incident_id)
            if row["status"] == "closed":
                raise LldpIncidentClosedError(incident_id)
            conn.execute(
                """INSERT INTO device_lldp_incident_actions
                    (incident_id, action, note, created_at, actor, actor_source)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    incident_id, request.action, request.note, datetime.now().astimezone().isoformat(),
                    actor, "local_desktop_account" if actor else "unavailable",
                ),
            )
            next_status = row["status"]
            if request.action == "close":
                next_status = "closed"
            elif request.action == "processing" and next_status == "open":
                next_status = "processing"
            incident = dict(row)
            if next_status != row["status"]:
                conn.execute(
                    "UPDATE device_lldp_incidents SET status=? WHERE id=?",
                    (next_status, incident_id),
                )
                incident["status"] = next_status
            return self._with_actions(conn, [incident])[0]

    @staticmethod
    def _require_device(conn: sqlite3.Connection, device_uuid: str) -> None:
        if conn.execute(
            "SELECT 1 FROM devices WHERE device_uuid=?", (device_uuid,)
        ).fetchone() is None:
            raise KeyError(device_uuid)

    @staticmethod
    def _with_actions(
        conn: sqlite3.Connection, rows: Sequence[sqlite3.Row | Mapping[str, object]]
    ) -> list[DeviceLldpIncidentDTO]:
        if not rows:
            return []
        actions: dict[int, list[DeviceLldpIncidentActionDTO]] = {row["id"]: [] for row in rows}
        placeholders = ", ".join("?" for _ in actions)
        for action in conn.execute(
            f"""SELECT id, incident_id, action, note, created_at, actor, actor_source
                FROM device_lldp_incident_actions WHERE incident_id IN ({placeholders})
                ORDER BY id""",
            tuple(actions),
        ):
            action_data = dict(action)
            incident_id = action_data.pop("incident_id")
            actions[incident_id].append(DeviceLldpIncidentActionDTO.model_validate(action_data))
        return [
            DeviceLldpIncidentDTO.model_validate({**dict(row), "actions": actions[row["id"]]})
            for row in rows
        ]
