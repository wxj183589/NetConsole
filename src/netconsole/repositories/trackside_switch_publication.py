"""Durable ordering of trackside observation streams in a site database."""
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
    def __init__(self, database: Database, *, stream: str = "switch") -> None:
        self.database = database
        self._table = {
            "switch": "trackside_switch_publications",
            "fit_ap_optical": "trackside_fit_ap_publications",
            "ac_resources": "trackside_ac_resource_publications",
        }[stream]

    def latest_published_revision(self, site_id: str, device_uuid: str) -> tuple[int, str] | None:
        """Read the latest successful publication, not the latest attempt."""
        if not self.database.path.is_file():
            return None
        with closing(self.database.connect_readonly()) as conn:
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (self._table,),
            ).fetchone() is None:
                return None
            row = conn.execute(
                f"SELECT generation, run_uuid FROM {self._table} "
                "WHERE site_id=? AND device_uuid=? AND state='published' ORDER BY generation DESC LIMIT 1",
                (site_id, device_uuid),
            ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]))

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
                    f"INSERT INTO {self._table}"
                    "(site_id, device_uuid, task_id, session_id, run_uuid, state) "
                    "VALUES (?, ?, ?, ?, ?, 'admitted') "
                    "ON CONFLICT(site_id, device_uuid, task_id) DO NOTHING",
                    (site_id, device_uuid, task_id, session_id, uuid4().hex),
                )
                row = conn.execute(
                    f"SELECT * FROM {self._table} "
                    "WHERE site_id=? AND device_uuid=? AND task_id=?",
                    (site_id, device_uuid, task_id),
                ).fetchone()
                if row is None:
                    raise RuntimeError("Switch publication admission was not recorded")
                admitted[device_uuid] = SwitchPublication(**dict(row))
        return admitted

    @staticmethod
    def invalidate_site_in_transaction(conn: sqlite3.Connection, site_id: str) -> None:
        for table in ("trackside_switch_publications", "trackside_fit_ap_publications", "trackside_ac_resource_publications"):
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,),
            ).fetchone():
                conn.execute(
                    f"UPDATE {table} SET state='site_changed' WHERE site_id=? AND state='admitted'",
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
                f"SELECT * FROM {self._table} WHERE generation=?",
                (attempt.generation,),
            ).fetchone()
            if row is None or any(row[k] != getattr(attempt, k) for k in
                                  ("site_id", "device_uuid", "task_id", "session_id", "run_uuid")):
                raise ValueError("Switch publication scope no longer matches admission")
            if row["state"] != "admitted":
                return SwitchPublication(**dict(row))
            latest = conn.execute(
                f"SELECT generation FROM {self._table} "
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
                f"UPDATE {self._table} SET state=?, lldp_status=? WHERE generation=?",
                (state, lldp_status, attempt.generation),
            )
            updated = conn.execute(
                f"SELECT * FROM {self._table} WHERE generation=?",
                (attempt.generation,),
            ).fetchone()
        return SwitchPublication(**dict(updated))

    def project_current(
        self, attempt: SwitchPublication, scope_is_current: Callable[[], bool],
        projection: Callable[[], None],
    ) -> bool:
        """Serialize an independently recoverable sidecar with newer admissions."""
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                f"SELECT generation, run_uuid, state FROM {self._table} "
                "WHERE site_id=? AND device_uuid=? ORDER BY generation DESC LIMIT 1",
                (attempt.site_id, attempt.device_uuid),
            ).fetchone()
            if (
                current is None or current["generation"] != attempt.generation
                or current["run_uuid"] != attempt.run_uuid or current["state"] != "published"
                or not scope_is_current()
            ):
                return False
            projection()
        return True
