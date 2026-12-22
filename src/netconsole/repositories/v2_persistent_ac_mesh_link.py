"""Positive AC Mesh-Link observations in the native V2 History domain."""

from contextlib import closing
from dataclasses import dataclass
import sqlite3

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals

# Exact schema must be pre-provisioned; neither reading nor publishing creates it.
AC_MESH_LINK_DDL = """CREATE TABLE ac_mesh_link_observations (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    received_ns INTEGER NOT NULL CHECK(received_ns > 0),
    device_clock TEXT,
    local_ap_name TEXT NOT NULL CHECK(length(local_ap_name) BETWEEN 1 AND 256),
    peer_name TEXT NOT NULL CHECK(length(peer_name) <= 256),
    peer_mac TEXT NOT NULL CHECK(length(peer_mac) = 17),
    local_mac TEXT NOT NULL CHECK(length(local_mac) = 17),
    reported_state TEXT NOT NULL CHECK(length(reported_state) BETWEEN 1 AND 40),
    rssi INTEGER,
    rx_packets INTEGER NOT NULL CHECK(rx_packets >= 0),
    tx_packets INTEGER NOT NULL CHECK(tx_packets >= 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    PRIMARY KEY(session_id,sequence,ordinal)
) STRICT, WITHOUT ROWID"""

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
    with closing(site._open("static")) as db:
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


def _qualify(db, site_id):
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise ValueError("AC Mesh-Link History identity mismatch")
    if db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='ac_mesh_link_observations'").fetchone() != (AC_MESH_LINK_DDL,) or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='ac_mesh_link_observations'",
    ).fetchone() is not None:
        raise ValueError("AC Mesh-Link History was not independently provisioned")


def publish_ac_mesh_observations(site, rows):
    if not site.active() or not 1 <= len(rows) <= 256 or any(row[:2] != rows[0][:2] for row in rows):
        raise ValueError("AC Mesh-Link publication requires a bounded verified response")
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
            if existing and existing != rows:
                raise ValueError("AC Mesh-Link response identity conflicts with earlier observations")
            if not existing:
                db.executemany(f"INSERT INTO ac_mesh_link_observations ({_COLUMNS}) VALUES ({','.join('?' for _ in range(18))})", rows)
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
    with closing(site._open("history")) as db:
        _qualify(db, site.site_id)
        rows = tuple(db.execute(_READ, expected[0][:2]).fetchall())
    if rows != expected:
        raise ValueError("AC Mesh-Link committed observations differ from verified Raw")
    return rows
