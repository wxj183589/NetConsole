"""Durable ordering of switch observations in a site's device database."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from uuid import uuid4

from netconsole.core.database import Database


@dataclass(frozen=True)
class SwitchPublication:
    generation: int
    site_id: str
    device_uuid: str
    task_id: str
    session_id: str
    run_uuid: str
    state: str
    lldp_status: str = ""

    def receipt(self) -> dict[str, object]:
        return {
            "generation": self.generation,
            "site_id": self.site_id,
            "device_uuid": self.device_uuid,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "run_uuid": self.run_uuid,
            "state": self.state,
            "lldp_status": self.lldp_status,
        }


class TracksideSwitchPublicationRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def admit(
        self, site_id: str, device_ids: list[str], task_id: str, session_id: str,
    ) -> dict[str, SwitchPublication]:
        if not device_ids:
            return {}
        if not all((site_id, task_id, session_id, *device_ids)):
            raise ValueError("Incomplete switch publication scope")
        self.database.ensure_trackside_switch_publication_schema()
        admitted: dict[str, SwitchPublication] = {}
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for device_uuid in sorted(set(device_ids)):
                conn.execute(
                    "INSERT INTO trackside_switch_publications"
                    "(site_id, device_uuid, task_id, session_id, run_uuid, state) "
                    "VALUES (?, ?, ?, ?, ?, 'admitted') "
                    "ON CONFLICT(site_id, device_uuid, task_id) DO NOTHING",
                    (site_id, device_uuid, task_id, session_id, uuid4().hex),
                )
                row = conn.execute(
                    "SELECT * FROM trackside_switch_publications "
                    "WHERE site_id=? AND device_uuid=? AND task_id=?",
                    (site_id, device_uuid, task_id),
                ).fetchone()
                if row is None:
                    raise RuntimeError("Switch publication admission was not recorded")
                admitted[device_uuid] = SwitchPublication(**dict(row))
        return admitted

    @staticmethod
    def invalidate_site_in_transaction(conn: sqlite3.Connection, site_id: str) -> None:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='trackside_switch_publications'"
        ).fetchone():
            conn.execute(
                "UPDATE trackside_switch_publications SET state='site_changed' "
                "WHERE site_id=? AND state='admitted'",
                (site_id,),
            )

    def finish(
        self,
        attempt: SwitchPublication,
        *,
        state: str,
        lldp_status: str = "",
        publish: Callable[[sqlite3.Connection], None] | None = None,
        scope_is_current: Callable[[], bool] | None = None,
    ) -> SwitchPublication:
        if state not in {"published", "failed", "cancelled", "site_changed"}:
            raise ValueError("Invalid switch publication outcome")
        if (state == "published") != (publish is not None):
            raise ValueError("Published observations require one transactional writer")
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM trackside_switch_publications WHERE generation=?",
                (attempt.generation,),
            ).fetchone()
            if row is None or any(row[k] != getattr(attempt, k) for k in
                                  ("site_id", "device_uuid", "task_id", "session_id", "run_uuid")):
                raise ValueError("Switch publication scope no longer matches admission")
            if row["state"] != "admitted":
                return SwitchPublication(**dict(row))
            latest = conn.execute(
                "SELECT generation FROM trackside_switch_publications "
                "WHERE site_id=? AND device_uuid=? ORDER BY generation DESC LIMIT 1",
                (attempt.site_id, attempt.device_uuid),
            ).fetchone()
            if latest[0] != attempt.generation:
                state = "superseded"
            elif scope_is_current is not None and not scope_is_current():
                state = "site_changed"
            elif publish is not None:
                publish(conn)
            conn.execute(
                "UPDATE trackside_switch_publications SET state=?, lldp_status=? WHERE generation=?",
                (state, lldp_status, attempt.generation),
            )
            updated = conn.execute(
                "SELECT * FROM trackside_switch_publications WHERE generation=?",
                (attempt.generation,),
            ).fetchone()
        return SwitchPublication(**dict(updated))
