"""TEST-only completion ledger for the managed integer switch LLDP owner."""

from contextlib import closing
from dataclasses import dataclass
import json

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite


@dataclass(frozen=True, slots=True)
class SwitchLldpCurrent:
    run_id: int
    neighbors: tuple[dict[str, object | None], ...]
    raw_session: str



@dataclass(frozen=True, slots=True)
class SwitchLldpAttempt:
    run_id: int
    status: str
    failure_code: str | None
    raw_session: str
    # STARTED may also survive an interrupted publication with replayable Raw.
    raw_persisted: bool | None


@dataclass(frozen=True, slots=True)
class SwitchLldpRead:
    latest_attempt: SwitchLldpAttempt | None
    current: SwitchLldpCurrent | None

@dataclass(frozen=True, slots=True)
class SwitchLldpPortCursor:
    site_id: int
    device_id: int
    address_id: int
    port_id: int
    run_id: int
    offset: int


@dataclass(frozen=True, slots=True)
class SwitchLldpPortPage:
    latest_attempt: SwitchLldpAttempt | None
    current_run_id: int | None
    current_raw_session: str | None
    neighbors: tuple[dict[str, object | None], ...]
    next_cursor: SwitchLldpPortCursor | None


def begin_switch_lldp_run(
    site: IntegerSite, *, device_id: int, address_id: int, source_id: int,
    generation_id: int, local_device_id: int, raw_session: str,
) -> int:
    # IntegerSite._open applies TEST-only path and site/domain/schema admission.
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS switch_lldp_test_runs_v1 (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id INTEGER NOT NULL CHECK(device_id > 0),
                address_id INTEGER NOT NULL CHECK(address_id > 0),
                source_id INTEGER NOT NULL CHECK(source_id > 0),
                generation_id INTEGER NOT NULL CHECK(generation_id > 0),
                local_device_id INTEGER NOT NULL CHECK(local_device_id > 0),
                raw_session TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK(status IN ('STARTED','PUBLISHED','FAILED','CANCELLED','STALE')),
                raw_persisted INTEGER NOT NULL DEFAULT 0 CHECK(raw_persisted IN (0,1)),
                failure_code TEXT,
                neighbors TEXT,
                CHECK((status = 'PUBLISHED') = (neighbors IS NOT NULL)),
                CHECK(status <> 'PUBLISHED' OR raw_persisted = 1)
            ) STRICT
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS switch_lldp_test_runs_scope_v1
            ON switch_lldp_test_runs_v1(device_id, address_id, run_id)
        """)
        run = db.execute("""
            INSERT INTO switch_lldp_test_runs_v1
                (device_id, address_id, source_id, generation_id, local_device_id, raw_session, status)
            VALUES (?, ?, ?, ?, ?, ?, 'STARTED')
            RETURNING run_id
        """, (device_id, address_id, source_id, generation_id, local_device_id, raw_session)).fetchone()
        return int(run[0])


def finish_switch_lldp_run(
    site: IntegerSite, run_id: int, *, neighbors: tuple[dict[str, object | None], ...] | None,
    raw_persisted: int, failure_code: str | None,
) -> str:
    if neighbors is not None and (raw_persisted != 1 or failure_code is not None):
        raise ValueError("LLDP publication requires one durable Raw receipt and successful parsing")
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT r.status, (
                SELECT n.run_id FROM switch_lldp_test_runs_v1 n
                WHERE n.device_id = r.device_id AND n.address_id = r.address_id
                ORDER BY n.run_id DESC LIMIT 1
            )
            FROM switch_lldp_test_runs_v1 r WHERE r.run_id = ?
        """, (require_id(run_id),)).fetchone()
        if row is None or row[0] != "STARTED":
            raise ValueError("LLDP run is not pending")
        if failure_code == "CANCELLED":
            status = "CANCELLED"
        elif neighbors is None:
            status = "FAILED"
        elif row[1] != run_id:
            status, failure_code = "STALE", "SUPERSEDED_RUN"
        else:
            status = "PUBLISHED"
        encoded = json.dumps(neighbors, separators=(",", ":")) if status == "PUBLISHED" else None
        db.execute("""
            UPDATE switch_lldp_test_runs_v1
            SET status = ?, raw_persisted = ?, failure_code = ?, neighbors = ?
            WHERE run_id = ?
        """, (status, raw_persisted, failure_code, encoded, run_id))
        return status


def read_switch_lldp_result(
    site: IntegerSite, device_id: int, address_id: int,
) -> SwitchLldpRead:
    """Read the latest attempt and last published result from one TEST snapshot."""
    scope = require_id(device_id), require_id(address_id)
    with closing(site._open("dynamic")) as db, db:
        db.execute("BEGIN")
        if db.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'switch_lldp_test_runs_v1'
        """).fetchone() is None:
            return SwitchLldpRead(None, None)
        row = db.execute("""
            SELECT a.run_id, a.status, a.failure_code, a.raw_session, a.raw_persisted,
                   p.run_id, p.neighbors, p.raw_session
            FROM switch_lldp_test_runs_v1 a
            LEFT JOIN switch_lldp_test_runs_v1 p ON p.run_id = (
                SELECT run_id FROM switch_lldp_test_runs_v1
                WHERE device_id = a.device_id AND address_id = a.address_id AND status = 'PUBLISHED'
                ORDER BY run_id DESC LIMIT 1
            )
            WHERE a.run_id = (
                SELECT run_id FROM switch_lldp_test_runs_v1
                WHERE device_id = ? AND address_id = ?
                ORDER BY run_id DESC LIMIT 1
            )
        """, scope).fetchone()
    if row is None:
        return SwitchLldpRead(None, None)
    run_id, status, failure, raw_session, persisted, current_id, neighbors, current_raw_session = row
    return SwitchLldpRead(
        SwitchLldpAttempt(run_id, status, failure, raw_session, None if status == "STARTED" else bool(persisted)),
        None if current_id is None else SwitchLldpCurrent(current_id, tuple(json.loads(neighbors)), current_raw_session),
    )


def read_switch_lldp_current(
    site: IntegerSite, device_id: int, address_id: int,
) -> SwitchLldpCurrent | None:
    return read_switch_lldp_result(site, device_id, address_id).current


def _read_switch_lldp_port_page(
    site: IntegerSite, device_id: int, address_id: int, port_id: int, *,
    limit: int = 50, cursor: SwitchLldpPortCursor | None = None,
) -> SwitchLldpPortPage:
    """Serve one bounded TEST page, pinned to the exact published LLDP result."""
    scope = site.site_id, require_id(device_id), require_id(address_id), require_id(port_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("LLDP interface page limit must be in [1, 100]")
    start = 0
    if cursor is not None:
        if (
            type(cursor) is not SwitchLldpPortCursor
            or (cursor.site_id, cursor.device_id, cursor.address_id, cursor.port_id) != scope
        ):
            raise ValueError("LLDP interface cursor is bound to another scope")
        start = require_id(cursor.offset)
    snapshot = read_switch_lldp_result(site, device_id, address_id)
    current = snapshot.current
    if cursor is not None and (current is None or require_id(cursor.run_id) != current.run_id):
        raise ValueError("LLDP interface cursor is stale; restart at the first page")
    if current is None:
        return SwitchLldpPortPage(snapshot.latest_attempt, None, None, (), None)
    # The existing TEST owner bounds the incoming reply. Filter only authoritative
    # local bindings; unregistered/ambiguous and historical unmapped rows stay out.
    matching = tuple(
        row for row in current.neighbors
        if row.get("local_port_binding") == "BOUND"
        and type(row.get("local_port_id")) is int and row.get("local_port_id") == port_id
    )
    end = start + limit
    continuation = SwitchLldpPortCursor(*scope, current.run_id, end) if end < len(matching) else None
    return SwitchLldpPortPage(
        snapshot.latest_attempt, current.run_id, current.raw_session, matching[start:end], continuation,
    )
