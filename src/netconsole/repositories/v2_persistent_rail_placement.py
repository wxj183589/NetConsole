"""Native engineering placement of registered FIT-APs on registered rail segments."""
from contextlib import closing
from datetime import UTC, datetime

from netconsole.core.v2_history_index_scope import _format_history_utc, history_utc_millis
from netconsole.repositories.v2_integer_foundation import (
    PersistentIntegerSite, _FIT_AP_SEGMENT_PERIOD_DDL, _verify_org_retirement_schema, encode_id,
    fit_ap_segment_period_schema_present, require_id,
)

_MAX = 5000


class FitApSegmentPeriodSchemaRequired(ValueError):
    """A validated placement needs the Catalog writer's first-use backup."""


def _assignment_timestamp() -> str:
    return _format_history_utc(datetime.now(UTC))


def _check_rail_placement_snapshot_capacity(site, db) -> None:
    if isinstance(site, PersistentIntegerSite):
        site._export_complete_static_snapshot(connection=db)


def open_fit_ap_segment_periods(
    db, pairs: tuple[tuple[int, int], ...], effective_from: str, *, allow_period_schema: bool,
) -> None:
    if not fit_ap_segment_period_schema_present(db):
        if not allow_period_schema:
            raise FitApSegmentPeriodSchemaRequired("first FIT-AP segment period requires Catalog backup")
        db.execute(_FIT_AP_SEGMENT_PERIOD_DDL)
    for fit_ap_id, segment_id in pairs:
        if db.execute("""SELECT 1 FROM fit_ap_segment_assignment_periods
                WHERE fit_ap_id=? AND segment_id=? AND (effective_until IS NULL OR effective_until>?) LIMIT 1""",
            (fit_ap_id, segment_id, effective_from),
        ).fetchone() is not None:
            raise ValueError("FIT-AP segment effective time overlaps existing evidence")
    db.executemany("""INSERT INTO fit_ap_segment_assignment_periods(fit_ap_id,segment_id,effective_from)
        VALUES (?,?,?)""", ((*pair, effective_from) for pair in pairs))


def _close_fit_ap_segment_period(db, fit_ap_id: int, segment_id: int, effective_until: str) -> None:
    if not fit_ap_segment_period_schema_present(db):
        return
    periods = db.execute("""SELECT period_id,effective_from FROM fit_ap_segment_assignment_periods
        WHERE fit_ap_id=? AND segment_id=? AND effective_until IS NULL LIMIT 2""", (fit_ap_id, segment_id)).fetchall()
    if not periods:
        return
    if len(periods) != 1 or effective_until <= periods[0][1]:
        raise ValueError("FIT-AP segment effective interval must be unique and non-empty")
    db.execute("UPDATE fit_ap_segment_assignment_periods SET effective_until=? WHERE period_id=?",
               (effective_until, periods[0][0]))


def _read_fit_ap_segment_assignments(site, fit_ap_id, times, *, limit):
    require_id(fit_ap_id)
    results = {at: () for at in times}
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if fit_ap_segment_period_schema_present(db):
            for at in results:
                results[at] = tuple(db.execute("""SELECT p.segment_id,s.from_org_id,s.to_org_id
                    FROM fit_ap_segment_assignment_periods p JOIN rail_segments s USING(segment_id)
                    WHERE p.fit_ap_id=? AND p.effective_from<=? AND (p.effective_until IS NULL OR p.effective_until>?)
                    ORDER BY p.segment_id LIMIT ?""", (fit_ap_id, at, at, limit)))
    if not site.active():
        raise PermissionError("FIT-AP segment history scope ended")
    return results


def read_fit_ap_segment_assignments_at(site, *, fit_ap_id: int, at: str) -> tuple[tuple[int, int, int], ...]:
    """Read verified segment IDs and their registered station endpoints at an absolute time."""
    at = history_utc_millis(at)
    rows = _read_fit_ap_segment_assignments(site, fit_ap_id, (at,), limit=_MAX + 1)[at]
    if len(rows) > _MAX or len({row[0] for row in rows}) != len(rows):
        raise ValueError("FIT-AP segment history evidence exceeds bound or overlaps")
    return rows


def read_fit_ap_segment_candidates_at_times(site, *, fit_ap_id: int, times: tuple[str, ...]):
    """Read up to two candidates per observation in one bounded Static snapshot."""
    if not 1 <= len(times) <= 8:
        raise ValueError("FIT-AP segment History page exceeds its time bound")
    times = tuple(history_utc_millis(at) for at in times)
    return _read_fit_ap_segment_assignments(site, fit_ap_id, times, limit=2)


def _has_organization_retirements(db) -> bool:
    present = db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'",
    ).fetchone() is not None
    if present:
        _verify_org_retirement_schema(db)
    return present


def read_active_rail_stations(db, *, limit: int, offset: int = 0) -> list[tuple[int, str]]:
    """Apply the caller's bound to active identities; retained rows stay in Static."""
    query = "SELECT o.org_id,o.name FROM organizations o WHERE o.kind='station'"
    if _has_organization_retirements(db):
        query += " AND NOT EXISTS (SELECT 1 FROM organization_retirements r WHERE r.org_id=o.org_id)"
    return db.execute(query + " ORDER BY o.org_id LIMIT ? OFFSET ?", (limit, offset)).fetchall()


def _active_station_ids(db, identities: tuple[int,...]) -> set[int]:
    """The V2 optional retirement extension may be absent on existing roots."""
    active=set(identities)
    if _has_organization_retirements(db):
        for offset in range(0,len(identities),500):
            batch=identities[offset:offset+500]
            placeholders=",".join("?" for _ in batch)
            active.difference_update(r[0] for r in db.execute(
                f"SELECT org_id FROM organization_retirements WHERE org_id IN ({placeholders})",batch,
            ))
    return active


def _read_rail_placements_db(db) -> dict:
    stations = read_active_rail_stations(db, limit=_MAX+1)
    segments = db.execute("SELECT segment_id,from_org_id,to_org_id,direction FROM rail_segments ORDER BY segment_id LIMIT ?", (_MAX+1,)).fetchall()
    aps = db.execute("SELECT d.device_id,d.name,o.name,ac.name FROM devices d             LEFT JOIN organizations o ON o.org_id=d.org_id             LEFT JOIN fit_ap_ac link ON link.fit_ap_id=d.device_id             LEFT JOIN devices ac ON ac.device_id=link.ac_id             WHERE d.kind='fit_ap' AND d.retired=0 ORDER BY d.device_id LIMIT ?", (_MAX+1,)).fetchall()
    assignments = db.execute("""SELECT f.fit_ap_id,f.segment_id FROM fit_ap_segments f
        JOIN devices d ON d.device_id=f.fit_ap_id WHERE d.kind='fit_ap' AND d.retired=0
        ORDER BY f.fit_ap_id,f.segment_id LIMIT ?""", (_MAX*4+1,)).fetchall()
    if max(len(stations),len(segments),len(aps))>_MAX or len(assignments)>_MAX*4:
        raise ValueError("rail placement scope exceeds bounded engineering workspace")
    station_ids={r[0] for r in stations}
    segment_ids={r[0] for r in segments}
    if any(a not in station_ids or b not in station_ids for _,a,b,_ in segments) or any(s not in segment_ids for _,s in assignments):
        raise ValueError("rail placement contains invalid references")
    return {"stations":[{"org_id":encode_id(i),"name":n} for i,n in stations],
            "segments":[{"segment_id":encode_id(i),"from_org_id":encode_id(a),"to_org_id":encode_id(b),"direction":d} for i,a,b,d in segments],
            "aps":[{"device_id":encode_id(i),"name":n,"organization":o,"controller":a} for i,n,o,a in aps],
            "placements":[{"device_id":encode_id(i),"segment_id":encode_id(s)} for i,s in assignments]}


def read_rail_placements(site) -> dict:
    if not site.active():
        raise ValueError("rail placement scope ended")
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        data=_read_rail_placements_db(db)
    if not site.active():
        raise ValueError("rail placement scope ended")
    return data


def add_rail_placement(site, device_id: int, segment_id: int, *, allow_period_schema: bool = False) -> bool:
    """Add one explicit association; never overwrite other existing placement."""
    device_id,segment_id=require_id(device_id),require_id(segment_id)
    with closing(site._open("static",writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if site._require_current_device(db,device_id)!="fit_ap":
            raise ValueError("placement requires an active FIT-AP")
        endpoints=db.execute("""SELECT s.from_org_id,s.to_org_id FROM rail_segments s
            JOIN organizations a ON a.org_id=s.from_org_id AND a.kind='station'
            JOIN organizations b ON b.org_id=s.to_org_id AND b.kind='station'
            WHERE segment_id=?""",(segment_id,)).fetchone()
        if endpoints is None or _active_station_ids(db,endpoints)!=set(endpoints):
            raise ValueError("active registered station segment required")
        if read_active_rail_stations(db, limit=1, offset=_MAX):
            raise ValueError("rail placement workspace limit exceeded")
        if any(db.execute(sql).fetchone()[0]>_MAX for sql in (
            "SELECT count(*) FROM rail_segments",
            "SELECT count(*) FROM devices WHERE kind='fit_ap' AND retired=0",
        )):
            raise ValueError("rail placement workspace limit exceeded")
        if db.execute("SELECT 1 FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?",(device_id,segment_id)).fetchone():
            return False
        if db.execute("SELECT count(*) FROM fit_ap_segments f JOIN devices d ON d.device_id=f.fit_ap_id WHERE d.kind='fit_ap' AND d.retired=0").fetchone()[0]>=_MAX*4:
            raise ValueError("rail placement workspace limit exceeded")
        open_fit_ap_segment_periods(db, ((device_id, segment_id),), _assignment_timestamp(),
                                    allow_period_schema=allow_period_schema)
        db.execute("INSERT INTO fit_ap_segments VALUES (?,?)", (device_id, segment_id))
        _check_rail_placement_snapshot_capacity(site, db)
        return True


def replace_rail_placement(
    site,
    device_id: int,
    expected_segment_id: int,
    replacement_device_id: int,
    replacement_segment_id: int,
    *, allow_period_schema: bool = False,
) -> bool:
    """Atomically move an explicit association after checking its exact preimage."""
    device_id = require_id(device_id)
    expected_segment_id = require_id(expected_segment_id)
    replacement_device_id = require_id(replacement_device_id)
    replacement_segment_id = require_id(replacement_segment_id)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?",
            (device_id, expected_segment_id),
        ).fetchone() is None:
            raise ValueError("expected AP interval association changed")
        # History resolves retired APs through their retained segment association.
        if site._require_current_device(db, device_id) != "fit_ap":
            raise ValueError("placement requires an active FIT-AP")
        if site._require_current_device(db, replacement_device_id) != "fit_ap":
            raise ValueError("placement requires an active FIT-AP")
        endpoints = db.execute("""SELECT s.from_org_id,s.to_org_id FROM rail_segments s
            JOIN organizations a ON a.org_id=s.from_org_id AND a.kind='station'
            JOIN organizations b ON b.org_id=s.to_org_id AND b.kind='station'
            WHERE s.segment_id=?""", (replacement_segment_id,)).fetchone()
        if endpoints is None or _active_station_ids(db, endpoints) != set(endpoints):
            raise ValueError("active registered station segment required")
        if (replacement_device_id, replacement_segment_id) != (device_id, expected_segment_id):
            count = db.execute("SELECT count(*) FROM fit_ap_segments").fetchone()[0]
            if count > _MAX * 4:
                raise ValueError("rail placement workspace limit exceeded")
            if db.execute(
                "SELECT 1 FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?",
                (replacement_device_id, replacement_segment_id),
            ).fetchone() is not None:
                raise ValueError("replacement AP interval association already exists")
            timestamp = _assignment_timestamp()
            _close_fit_ap_segment_period(db, device_id, expected_segment_id, timestamp)
            open_fit_ap_segment_periods(db, ((replacement_device_id, replacement_segment_id),), timestamp,
                                        allow_period_schema=allow_period_schema)
            db.execute("DELETE FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?", (device_id, expected_segment_id))
            db.execute("INSERT INTO fit_ap_segments(fit_ap_id,segment_id) VALUES (?,?)", (replacement_device_id, replacement_segment_id))
            _check_rail_placement_snapshot_capacity(site, db)
        return True


def remove_rail_placement(site, device_id: int, segment_id: int) -> bool:
    """Remove one exact AP/segment association, retaining both referenced resources."""
    device_id, segment_id = require_id(device_id), require_id(segment_id)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?",
            (device_id, segment_id),
        ).fetchone() is None:
            return False
        if site._require_current_device(db, device_id) != "fit_ap":
            raise ValueError("placement requires an active FIT-AP")
        _close_fit_ap_segment_period(db, device_id, segment_id, _assignment_timestamp())
        cursor = db.execute(
            "DELETE FROM fit_ap_segments WHERE fit_ap_id=? AND segment_id=?",
            (device_id, segment_id),
        )
        _check_rail_placement_snapshot_capacity(site, db)
        return cursor.rowcount == 1


def normalize_rail_direction(value: str) -> str:
    return {"上行":"UP","下行":"DOWN"}.get(value,value.upper())


def register_rail_placement_segment(site, from_org_id: int, to_org_id: int, direction: str) -> int:
    """Create only a user-confirmed directed pair of existing station identities."""
    start,end=require_id(from_org_id),require_id(to_org_id)
    if start==end or type(direction) is not str or not 1<=len(direction)<=32 or direction.strip()!=direction or any(ord(c)<32 or ord(c)==127 for c in direction):
        raise ValueError("distinct station endpoints and explicit direction required")
    with closing(site._open("static",writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT count(*) FROM organizations WHERE org_id IN (?,?) AND kind='station'",(start,end)).fetchone()[0]!=2 or _active_station_ids(db,(start,end))!={start,end}:
            raise ValueError("registered station endpoints required")
        # Canonical UI sends uppercase UP/DOWN; imported explicit case variants
        # must not accidentally create a second copy of the same directed pair.
        prior=db.execute("SELECT segment_id,direction FROM rail_segments WHERE from_org_id=? AND to_org_id=?",(start,end)).fetchall()
        if any(normalize_rail_direction(existing)==normalize_rail_direction(direction) for _,existing in prior):
            raise ValueError("equivalent directed station segment already registered")
        if db.execute("SELECT count(*) FROM rail_segments").fetchone()[0]>=_MAX:
            raise ValueError("rail placement workspace limit exceeded")
        if read_active_rail_stations(db, limit=1, offset=_MAX):
            raise ValueError("rail placement workspace limit exceeded")
        if db.execute("SELECT count(*) FROM devices WHERE kind='fit_ap' AND retired=0").fetchone()[0]>_MAX:
            raise ValueError("rail placement workspace limit exceeded")
        if db.execute("SELECT count(*) FROM fit_ap_segments f JOIN devices d ON d.device_id=f.fit_ap_id WHERE d.kind='fit_ap' AND d.retired=0").fetchone()[0]>_MAX*4:
            raise ValueError("rail placement workspace limit exceeded")
        cursor=db.execute("INSERT INTO rail_segments(from_org_id,to_org_id,direction) VALUES (?,?,?)",(start,end,direction))
        _check_rail_placement_snapshot_capacity(site, db)
        return require_id(cursor.lastrowid)


class RailSegmentConflict(ValueError):
    """The registered segment changed after the editor loaded its snapshot."""


def update_rail_placement_segment(site, segment_id: int, expected_direction: str, direction: str) -> int:
    segment_id=require_id(segment_id)
    if (type(expected_direction) is not str or not 1<=len(expected_direction)<=32
            or expected_direction.strip()!=expected_direction
            or type(direction) is not str or not 1<=len(direction)<=32
            or direction.strip()!=direction or any(ord(c)<32 or ord(c)==127 for c in direction)):
        raise ValueError("explicit current and replacement direction required")
    with closing(site._open("static",writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT from_org_id,to_org_id,direction FROM rail_segments WHERE segment_id=?",(segment_id,)).fetchone()
        if row is None:
            raise ValueError("registered rail segment required")
        start,end,current=row
        if current!=expected_direction:
            raise RailSegmentConflict("registered rail segment direction changed")
        if db.execute("SELECT count(*) FROM organizations WHERE org_id IN (?,?) AND kind='station'",(start,end)).fetchone()[0]!=2 or _active_station_ids(db,(start,end))!={start,end}:
            raise ValueError("active registered station endpoints required")
        prior=db.execute("SELECT segment_id,direction FROM rail_segments WHERE from_org_id=? AND to_org_id=? AND segment_id<>?",(start,end,segment_id)).fetchall()
        if any(normalize_rail_direction(existing)==normalize_rail_direction(direction) for _,existing in prior):
            raise ValueError("equivalent directed station segment already registered")
        db.execute("UPDATE rail_segments SET direction=? WHERE segment_id=?",(direction,segment_id))
        _check_rail_placement_snapshot_capacity(site, db)
        return segment_id
