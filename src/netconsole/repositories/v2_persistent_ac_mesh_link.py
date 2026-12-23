"""Positive AC Mesh-Link observations in the native V2 History domain."""

from contextlib import closing
from dataclasses import dataclass
import sqlite3

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_integer_foundation import _AC_MESH_LINK_DDL, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals

# Exact schema must be pre-provisioned; neither reading nor publishing creates it.


_COLUMNS = ("session_id,sequence,ordinal,ac_id,address_id,source_id,generation_id,received_ns,"
            "device_clock,local_ap_name,peer_name,peer_mac,local_mac,reported_state,rssi,rx_packets,tx_packets,evidence")
_READ = f"SELECT {_COLUMNS} FROM ac_mesh_link_observations WHERE session_id=? AND sequence=? ORDER BY ordinal"


@dataclass(frozen=True, slots=True)
class IntegerAcMeshTarget:
    site_id: int
    source: SourceDeviceKey
    ac_id: int
    address_id: int
    role: str

    def __post_init__(self):
        for value in (self.site_id, self.ac_id, self.address_id):
            require_id(value)
        if type(self.source) is not SourceDeviceKey or type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("AC Mesh-Link requires an exact integer controller and address role")


def current_ac_mesh_address(site: _ReadOnlySite, request: IntegerAcMeshTarget) -> str | None:
    if type(site) is not _ReadOnlySite or not site.active() or request.site_id != site.site_id:
        raise PermissionError("AC Mesh-Link site scope is not active")
    key = request.source
    with site.transaction_guard(), closing(site._open("static")) as db:
        row = db.execute(
            """SELECT a.address FROM devices d JOIN management_addresses a ON a.device_id=d.device_id
               WHERE d.device_id=? AND d.kind='ac' AND d.retired=0 AND a.address_id=? AND a.role=?
               AND ?=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)
               AND EXISTS(SELECT 1 FROM source_device_bindings b WHERE b.device_id=d.device_id
                          AND b.source_id=? AND b.generation_id=? AND b.local_device_id=?)""",
            (request.ac_id, request.address_id, request.role, key.generation_id, key.source_id,
             key.source_id, key.generation_id, key.local_device_id),
        ).fetchone()
    return row[0] if row else None


def exact_ac_mesh_task_state(site: _ReadOnlySite, request: IntegerAcMeshTarget, task_id: int, session_id: int) -> str:
    # Tasks relation is necessary, but only the Host approves the profile,
    # exact device/address and Raw slots.
    require_id(task_id)
    require_id(session_id)
    if type(site) is not _ReadOnlySite or not site.active() or site.site_id != request.site_id:
        raise PermissionError("AC Mesh-Link task scope is not active")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        row = db.execute(
            """SELECT t.state FROM tasks AS t JOIN sessions AS s ON s.task_id=t.task_id
               JOIN collection_admissions ca ON ca.task_id=t.task_id AND ca.session_id=s.session_id
               WHERE t.task_id=? AND s.session_id=? AND s.source_id=? AND s.generation_id=?
                 AND ca.operation='AC_MESH_LINK' AND ca.source_id=s.source_id AND ca.generation_id=s.generation_id
                 AND ca.device_id=? AND ca.address_id=? AND ca.role=?""",
            (task_id, session_id, request.source.source_id, request.source.generation_id, request.ac_id, request.address_id, request.role),
        ).fetchone()
    if row is None or type(row[0]) is not str:
        raise PermissionError("AC Mesh-Link approved task and session identity changed")
    return row[0]


def read_exact_ac_mesh_task(site: _ReadOnlySite, request: IntegerAcMeshTarget, task_id: int, session_id: int):
    address = current_ac_mesh_address(site, request)
    if address is None:
        raise PermissionError("AC Mesh-Link source or management address changed")
    state = exact_ac_mesh_task_state(site, request, task_id, session_id)
    status = read_collection_task(site, task_id)
    if status is None or (status.session_id, status.operation, status.state) != (session_id, "AC_MESH_LINK", state):
        raise PermissionError("AC Mesh-Link exact task readback changed")
    return address, status


def current_ac_mesh_scope(site: _ReadOnlySite, request: IntegerAcMeshTarget, task_id: int, session_id: int,
                          *, preclaim=False):
    address, status = read_exact_ac_mesh_task(site, request, task_id, session_id)
    allowed = {"ADMITTED"} if preclaim else {"DISPATCH_CLAIMED", "RUNNING", "COMPLETED"}
    if status.state not in allowed:
        raise PermissionError("AC Mesh-Link approved task/session state changed")
    return address, status.state


def _qualify(db, site_id):
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise ValueError("AC Mesh-Link History identity mismatch")
    if db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='ac_mesh_link_observations'").fetchone() != (_AC_MESH_LINK_DDL,) or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='ac_mesh_link_observations'",
    ).fetchone() is not None:
        raise ValueError("AC Mesh-Link History was not independently provisioned")


def publish_ac_mesh_observations(site, rows):
    if not site.active() or not 1 <= len(rows) <= 256 or any(row[:2] != rows[0][:2] for row in rows):
        raise ValueError("AC Mesh-Link publication requires a bounded verified response")
    with site.transaction_guard():
        path = site.directory / "history.sqlite3"
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("AC Mesh-Link requires rollback-format History")
            db.execute("BEGIN IMMEDIATE")
            try:
                _qualify(db, site.site_id)
                existing = tuple(db.execute(_READ, rows[0][:2]).fetchall())
                expected_by_key = {row[:3]: row for row in rows}
                existing_by_key = {row[:3]: row for row in existing}
                if len(expected_by_key) != len(rows) or len(existing_by_key) != len(existing):
                    raise ValueError("AC Mesh-Link response contains duplicate observation identity")
                if any(expected_by_key.get(key) != row for key, row in existing_by_key.items()):
                    raise ValueError("AC Mesh-Link response identity conflicts with earlier observations")
                missing = [row for key, row in expected_by_key.items() if key not in existing_by_key]
                if missing:
                    db.executemany(f"INSERT INTO ac_mesh_link_observations ({_COLUMNS}) VALUES ({','.join('?' for _ in range(18))})", missing)
                if not site.active():
                    raise PermissionError("AC Mesh-Link collector scope ended")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        read_ac_mesh_observations(site, rows)
    return len(rows)


def read_ac_mesh_observations(site, expected):
    """Only the independently re-verified exact response may be returned."""
    if not expected or not site.active():
        raise PermissionError("AC Mesh-Link exact observation scope required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        _qualify(db, site.site_id)
        rows = tuple(db.execute(_READ, expected[0][:2]).fetchall())
    if rows != expected:
        raise ValueError("AC Mesh-Link committed observations differ from verified Raw")
    return rows
