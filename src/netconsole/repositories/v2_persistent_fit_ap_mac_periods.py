"""Permission-scoped Static records for confirmed FIT-AP MAC assignments."""

from contextlib import closing
from dataclasses import replace
from time import time_ns

from netconsole.core.v2_fit_ap_mac_period import (
    FIT_AP_MAC_PERIOD_FIELDS, FIT_AP_MESH_PEER_MAC_KINDS, FitApMacPeriod, _h3c_chassis_candidates,
    h3c_fit_ap_radio_mac, require_fit_ap_mac, require_fit_ap_mac_evidence,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_persistent_fit_ap_controller_history import read_fit_ap_controller_bounds

FIT_AP_MAC_PERIODS_DDL = """CREATE TABLE fit_ap_mac_periods (
    period_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(period_id>0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_ac(fit_ap_id),
    ac_id INTEGER NOT NULL REFERENCES devices(device_id),
    assignment_period INTEGER NOT NULL CHECK(assignment_period>=0),
    vendor TEXT NOT NULL CHECK(length(vendor) BETWEEN 1 AND 64),
    mac TEXT NOT NULL CHECK(length(mac)=12 AND mac NOT GLOB '*[^0-9a-f]*'
        AND substr(mac,2,1) IN ('0','2','4','6','8','a','c','e') AND mac<>'000000000000'),
    effective_from_ns INTEGER NOT NULL CHECK(effective_from_ns>0),
    effective_until_ns INTEGER CHECK(effective_until_ns>effective_from_ns),
    evidence_reference TEXT NOT NULL CHECK(length(evidence_reference) BETWEEN 1 AND 255),
    recorded_at_ns INTEGER NOT NULL CHECK(recorded_at_ns>=effective_from_ns),
    close_evidence_reference TEXT CHECK(length(close_evidence_reference) BETWEEN 1 AND 255),
    closed_at_ns INTEGER CHECK(closed_at_ns>=recorded_at_ns AND effective_until_ns<=closed_at_ns),
    CHECK((closed_at_ns IS NULL)=(close_evidence_reference IS NULL)),
    CHECK(closed_at_ns IS NULL OR effective_until_ns IS NOT NULL),
    UNIQUE(mac,effective_from_ns)
) STRICT"""
FIT_AP_MAC_PERIOD_PROJECTIONS = (
    ("fit_ap_mac_periods", FIT_AP_MAC_PERIOD_FIELDS, (0, 1, 2, 3, 6, 7, 9, 11)),
)
_FIELDS = ",".join(FIT_AP_MAC_PERIOD_FIELDS)


class FitApMacPeriodSchemaRequired(ValueError):
    """The first MAC period registration requires the Native Catalog backup."""


class FitApMacPeriodConflict(ValueError):
    """The requested MAC interval or the expected AP assignment conflicts."""


def fit_ap_mac_period_schema_present(db) -> bool:
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    objects = db.execute(
        """SELECT type,name FROM sqlite_schema
           WHERE name='fit_ap_mac_periods' OR (tbl_name='fit_ap_mac_periods' AND sql IS NOT NULL)""",
    ).fetchall()
    if not objects:
        return False
    if objects != [("table", "fit_ap_mac_periods")]:
        raise ValueError("Static FIT-AP MAC periods contain unexpected schema objects")
    _verify_exact_table(db, "fit_ap_mac_periods", FIT_AP_MAC_PERIODS_DDL, "Static FIT-AP MAC periods")
    return True


def _read_period(db, period_id: int) -> FitApMacPeriod | None:
    row = db.execute(f"SELECT {_FIELDS} FROM fit_ap_mac_periods WHERE period_id=?", (period_id,)).fetchone()
    return None if row is None else FitApMacPeriod(*row)


def _require_assignment(db, period: FitApMacPeriod) -> None:
    record = db.execute(
        """SELECT ap.retired,ac.retired FROM devices ap CROSS JOIN devices ac
           WHERE ap.device_id=? AND ap.kind='fit_ap' AND ac.device_id=? AND ac.kind='ac'""",
        (period.fit_ap_id, period.ac_id),
    ).fetchone()
    bounds = read_fit_ap_controller_bounds(db, period.fit_ap_id, period.ac_id, period.assignment_period)
    if record is None or bounds is None:
        raise FitApMacPeriodConflict("FIT-AP controller assignment has changed or lacks evidence")
    opened, closed = bounds
    start, end = period.effective_from_ns, period.effective_until_ns
    if (opened is None and start != period.recorded_at_ns
            or opened is not None and start < opened
            or closed is not None and (start >= closed or end is None or end > closed)
            or closed is None and record != (0, 0)):
        raise FitApMacPeriodConflict("FIT-AP MAC evidence exceeds the verified controller assignment")


def _preflight(site, db, before_commit=None) -> None:
    snapshot = site._export_complete_static_snapshot(connection=db)
    preflight_static_snapshot(snapshot, expected_site_id=site.site_id)
    if before_commit is not None:
        before_commit(snapshot)


FIT_AP_MAC_REASSIGNMENT_EVIDENCE = "Native Static FIT-AP controller reassignment"
FIT_AP_MAC_RETIREMENT_EVIDENCE = "Native Static device retirement"


def close_fit_ap_mac_periods_for_lifecycle(
    db, *, fit_ap_id: int | None = None, retired_device_ids: tuple[int, ...] = (), at_ns: int | None = None,
) -> bool:
    """End live evidence in the same Static transaction as its witnessed lifecycle change."""
    if not fit_ap_mac_period_schema_present(db):
        return False
    changed_at = require_id(time_ns() if at_ns is None else at_ns)
    if fit_ap_id is not None:
        scope, args, evidence = "fit_ap_id=?", (fit_ap_id,), FIT_AP_MAC_REASSIGNMENT_EVIDENCE
    else:
        params = ",".join("?" for _ in retired_device_ids)
        scope = f"(fit_ap_id IN ({params}) OR ac_id IN ({params}))"
        args, evidence = retired_device_ids * 2, FIT_AP_MAC_RETIREMENT_EVIDENCE
    return bool(db.execute(
        f"""UPDATE fit_ap_mac_periods SET effective_until_ns=?,close_evidence_reference=?,closed_at_ns=?
            WHERE {scope} AND (effective_until_ns IS NULL OR effective_until_ns>?)""",
        (changed_at, evidence, changed_at, *args, changed_at),
    ).rowcount)


def record_fit_ap_mac_device_retirement(site, db, *, device_ids: tuple[int, ...]) -> None:
    from netconsole.repositories.v2_persistent_device_organization_periods import record_device_organization_periods

    closed = close_fit_ap_mac_periods_for_lifecycle(db, retired_device_ids=device_ids)
    if not record_device_organization_periods(site, db, device_ids=device_ids) and closed:
        _preflight(site, db)


def add_fit_ap_mac_period(
    site, fit_ap_id: int, ac_id: int, *, assignment_period: int, vendor: str, mac: str,
    effective_from_ns: int | None, effective_until_ns: int | None, evidence_reference: str,
    allow_mac_period_schema: bool = False, before_commit=None,
) -> FitApMacPeriod:
    """Register an operator-verified interval with the exact FIT-AP controller scope."""
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        period = insert_fit_ap_mac_period(
            db, fit_ap_id, ac_id, assignment_period=assignment_period, vendor=vendor, mac=mac,
            effective_from_ns=effective_from_ns, effective_until_ns=effective_until_ns,
            evidence_reference=evidence_reference, allow_mac_period_schema=allow_mac_period_schema,
        )
        _preflight(site, db, before_commit)
        return period


def insert_fit_ap_mac_period(
    db, fit_ap_id: int, ac_id: int, *, assignment_period: int, vendor: str, mac: str,
    effective_from_ns: int | None, effective_until_ns: int | None, evidence_reference: str,
    allow_mac_period_schema: bool,
) -> FitApMacPeriod:
    """Insert into a caller's Static transaction after checking the associated AP."""
    key = require_fit_ap_mac("AP_CHASSIS_MAC", mac)
    recorded = require_id(time_ns())
    start = recorded if effective_from_ns is None else effective_from_ns
    period = FitApMacPeriod(1, fit_ap_id, ac_id, assignment_period, vendor, key,
                           start, effective_until_ns, evidence_reference, recorded, None, None)
    _require_assignment(db, period)
    if not fit_ap_mac_period_schema_present(db):
        if not allow_mac_period_schema:
            raise FitApMacPeriodSchemaRequired()
        db.execute(FIT_AP_MAC_PERIODS_DDL)
    if db.execute(
        """SELECT 1 FROM fit_ap_mac_periods WHERE (mac=? OR fit_ap_id=?)
           AND (? IS NULL OR effective_from_ns<?) AND (effective_until_ns IS NULL OR effective_until_ns>?) LIMIT 1""",
        (key, fit_ap_id, effective_until_ns, effective_until_ns, start),
    ).fetchone() is not None:
        raise FitApMacPeriodConflict("FIT-AP physical MAC evidence overlaps existing evidence")
    cursor = db.execute(
        """INSERT INTO fit_ap_mac_periods(fit_ap_id,ac_id,assignment_period,vendor,mac,
               effective_from_ns,effective_until_ns,evidence_reference,recorded_at_ns) VALUES (?,?,?,?,?,?,?,?,?)""",
        (fit_ap_id, ac_id, assignment_period, vendor, key, start, effective_until_ns,
         evidence_reference, recorded),
    )
    return _read_period(db, cursor.lastrowid)


def close_fit_ap_mac_period(
    site, period_id: int, *, fit_ap_id: int, ac_id: int, assignment_period: int,
    effective_until_ns: int | None = None, evidence_reference: str, before_commit=None,
) -> FitApMacPeriod:
    """Close an exact open interval while preserving its registration audit."""
    require_id(period_id)
    require_fit_ap_mac_evidence(evidence_reference)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = _read_period(db, period_id) if fit_ap_mac_period_schema_present(db) else None
        closed = require_id(time_ns())
        end = closed if effective_until_ns is None else require_id(effective_until_ns)
        if (prior is None or (prior.fit_ap_id, prior.ac_id, prior.assignment_period) != (fit_ap_id, ac_id, assignment_period)
                or prior.effective_until_ns is not None and prior.effective_until_ns <= closed):
            raise FitApMacPeriodConflict("the selected open FIT-AP MAC period has changed")
        period = replace(prior, effective_until_ns=end, close_evidence_reference=evidence_reference, closed_at_ns=closed)
        _require_assignment(db, period)
        db.execute("""UPDATE fit_ap_mac_periods SET effective_until_ns=?,close_evidence_reference=?,closed_at_ns=?
                      WHERE period_id=?""", (end, evidence_reference, closed, period_id))
        _preflight(site, db, before_commit)
        return period


def read_current_fit_ap_mac_period(site, fit_ap_id: int, ac_id: int, assignment_period: int) -> FitApMacPeriod | None:
    at_ns = require_id(time_ns())
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        bounds = read_fit_ap_controller_bounds(db, fit_ap_id, ac_id, assignment_period)
        if bounds is None or bounds[1] is not None:
            raise FitApMacPeriodConflict("FIT-AP controller assignment has changed or lacks evidence")
        row = None
        if fit_ap_mac_period_schema_present(db):
            row = db.execute(f"""SELECT {_FIELDS} FROM fit_ap_mac_periods
                WHERE fit_ap_id=? AND ac_id=? AND assignment_period=? AND effective_from_ns<=?
                  AND (effective_until_ns IS NULL OR effective_until_ns>?)
                ORDER BY effective_from_ns DESC LIMIT 1""", (fit_ap_id, ac_id, assignment_period, at_ns, at_ns)).fetchone()
    if not site.active():
        raise PermissionError("FIT-AP MAC evidence read lease ended")
    return None if row is None else FitApMacPeriod(*row)


def _read_active_mac_candidates(db, key: str, at_ns: int) -> tuple[FitApMacPeriod, ...]:
    return tuple(FitApMacPeriod(*row) for row in db.execute(
        f"""SELECT {_FIELDS} FROM fit_ap_mac_periods
            WHERE mac=? AND effective_from_ns<=? AND (effective_until_ns IS NULL OR effective_until_ns>?)
            ORDER BY effective_from_ns DESC LIMIT 2""", (key, at_ns, at_ns),
    ))


def _candidate_has_controller_at(db, period: FitApMacPeriod, at_ns: int) -> bool:
    bounds = read_fit_ap_controller_bounds(db, period.fit_ap_id, period.ac_id, period.assignment_period)
    if bounds is None:
        return False
    opened, closed = bounds
    if ((opened is None and period.effective_from_ns != period.recorded_at_ns)
            or (opened is not None and period.effective_from_ns < opened)
            or (closed is not None and at_ns >= closed)):
        return False
    if closed is not None or period.effective_until_ns is not None:
        return True
    return db.execute(
        """SELECT ap.retired,ac.retired FROM devices ap CROSS JOIN devices ac
           WHERE ap.device_id=? AND ap.kind='fit_ap' AND ac.device_id=? AND ac.kind='ac'""",
        (period.fit_ap_id, period.ac_id),
    ).fetchone() == (0, 0)


def _read_matching_mac_periods(db, mac_kind: str, key: str, at_ns: int) -> tuple[FitApMacPeriod, ...]:
    physical = tuple(row for row in _read_active_mac_candidates(db, key, at_ns)
                     if _candidate_has_controller_at(db, row, at_ns))
    if mac_kind == "AP_CHASSIS_MAC":
        return physical
    derived = []
    for radio_id, chassis in _h3c_chassis_candidates(key):
        for row in _read_active_mac_candidates(db, chassis, at_ns):
            if (h3c_fit_ap_radio_mac(row.vendor, row.mac, radio_id) == key
                    and _candidate_has_controller_at(db, row, at_ns)):
                derived.append(replace(row, matched_radio_id=radio_id))
                if len(derived) == 2:
                    return tuple(derived)
    if derived:
        derived.extend(row for row in physical if row.fit_ap_id != derived[0].fit_ap_id)
    return tuple(derived[:2])


def read_fit_ap_mac_periods_at(site, *, mac_kind: str, mac: str, at_ns: int) -> tuple[FitApMacPeriod, ...]:
    """Return exact chassis or verified H3C Radio candidates from one Static snapshot."""
    key = require_fit_ap_mac(mac_kind, mac)
    require_id(at_ns)
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = ()
        if fit_ap_mac_period_schema_present(db) and (mac_kind == "AP_CHASSIS_MAC" or mac_kind in FIT_AP_MESH_PEER_MAC_KINDS):
            rows = _read_matching_mac_periods(db, mac_kind, key, at_ns)
    if not site.active():
        raise PermissionError("FIT-AP MAC evidence read lease ended")
    return rows
