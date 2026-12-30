"""Witnessed native FIT-AP controller registration and reassignment."""
from contextlib import closing
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_static_snapshot_validation import FIT_AP_CONTROLLER_TRANSITION_FIELDS, preflight_static_snapshot


FIT_AP_CONTROLLER_TRANSITION_DDL = """CREATE TABLE fit_ap_controller_transitions (
    transition_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(transition_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_ac(fit_ap_id),
    assignment_period INTEGER NOT NULL CHECK(assignment_period >= 0),
    previous_ac_id INTEGER REFERENCES devices(device_id),
    ac_id INTEGER NOT NULL REFERENCES devices(device_id),
    effective_from_ns INTEGER NOT NULL CHECK(effective_from_ns > 0),
    CHECK((assignment_period=0 AND previous_ac_id IS NULL) OR
          (assignment_period>0 AND previous_ac_id IS NOT NULL AND previous_ac_id<>ac_id)),
    UNIQUE(fit_ap_id,assignment_period)
) STRICT"""
FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS = (
    ("fit_ap_controller_transitions", FIT_AP_CONTROLLER_TRANSITION_FIELDS, (0, 1, 2, 3, 4, 5)),
)
_PAGE_SIZE = 20


class FitApControllerHistorySchemaRequired(ValueError):
    """The first recorded controller change requires a pre-change Static backup."""


def fit_ap_controller_history_schema_present(db):
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='fit_ap_controller_transitions'").fetchone() is None:
        return False
    _verify_exact_table(db, "fit_ap_controller_transitions", FIT_AP_CONTROLLER_TRANSITION_DDL,
                        "Static FIT-AP controller transitions")
    return True


def record_fit_ap_controller_transition(site, db, ap_id, period, previous_ac, next_ac, *, allow_schema):
    """Append the observed transition inside the current assignment transaction."""
    from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
        close_fit_ap_mac_periods_for_lifecycle, fit_ap_mac_period_schema_present,
    )

    if not fit_ap_controller_history_schema_present(db):
        if allow_schema is None and (previous_ac is None or not fit_ap_mac_period_schema_present(db)):
            return
        if not allow_schema:
            raise FitApControllerHistorySchemaRequired()
        db.execute(FIT_AP_CONTROLLER_TRANSITION_DDL)
    changed_at = require_id(time_ns())
    latest = db.execute(
        """SELECT assignment_period,ac_id,effective_from_ns FROM fit_ap_controller_transitions
           WHERE fit_ap_id=? ORDER BY assignment_period DESC LIMIT 1""", (ap_id,),
    ).fetchone()
    if latest is not None and (latest[:2] != (period - 1, previous_ac) or changed_at <= latest[2]):
        raise ValueError("FIT-AP controller transition does not follow the last recorded assignment")
    db.execute(
        """INSERT INTO fit_ap_controller_transitions(fit_ap_id,assignment_period,previous_ac_id,ac_id,effective_from_ns)
           VALUES (?,?,?,?,?)""", (ap_id, period, previous_ac, next_ac, changed_at),
    )
    if previous_ac is not None:
        close_fit_ap_mac_periods_for_lifecycle(db, fit_ap_id=ap_id, at_ns=changed_at)
    preflight_static_snapshot(site._export_complete_static_snapshot(connection=db), expected_site_id=site.site_id)


@dataclass(frozen=True, slots=True)
class FitApControllerTransition:
    assignment_period: int
    previous_ac_id: int | None
    previous_ac_name: str | None
    ac_id: int
    ac_name: str
    effective_from_ns: int
    effective_until_ns: int | None


@dataclass(frozen=True, slots=True)
class FitApUnwitnessedAssignment:
    ac_id: int
    ac_name: str


def read_unwitnessed_fit_ap_assignment(db, ap_id, *, history_present):
    """Read an unchanged V2 assignment whose effective start was never recorded."""
    from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods

    if read_fit_ap_assignment_periods(db, (ap_id,)) or (history_present and db.execute(
        "SELECT 1 FROM fit_ap_controller_transitions WHERE fit_ap_id=? LIMIT 1", (ap_id,),
    ).fetchone() is not None):
        return None
    row = db.execute(
        """SELECT ac.device_id, ac.name
           FROM fit_ap_ac relation JOIN devices ap ON ap.device_id=relation.fit_ap_id
           JOIN devices ac ON ac.device_id=relation.ac_id
           WHERE relation.fit_ap_id=? AND ap.kind='fit_ap' AND ac.kind='ac'""", (ap_id,),
    ).fetchone()
    return FitApUnwitnessedAssignment(*row) if row is not None else None


def read_fit_ap_controller_bounds(db, ap_id: int, ac_id: int, period: int) -> tuple[int | None, int | None] | None:
    """Read exact controller period bounds, retaining an unknown start when necessary."""
    from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods

    current = db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap_id,)).fetchone()
    is_current = current == (ac_id,) and read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0) == period
    if fit_ap_controller_history_schema_present(db):
        bounds = db.execute(
            """SELECT t.effective_from_ns, following.effective_from_ns
               FROM fit_ap_controller_transitions t LEFT JOIN fit_ap_controller_transitions following
                 ON following.fit_ap_id=t.fit_ap_id AND following.assignment_period=t.assignment_period+1
               WHERE t.fit_ap_id=? AND t.assignment_period=? AND t.ac_id=?""",
            (ap_id, period, ac_id),
        ).fetchone()
        if bounds is not None:
            return bounds if bounds[1] is not None or is_current else None
        bounds = db.execute(
            """SELECT NULL, effective_from_ns FROM fit_ap_controller_transitions
               WHERE fit_ap_id=? AND assignment_period-1=? AND previous_ac_id=?""",
            (ap_id, period, ac_id),
        ).fetchone()
        if bounds is not None:
            return bounds
    return (None, None) if is_current else None


def read_fit_ap_controller_history(site, ap_id, *, before_period=None):
    """Read witnessed changes or the unchanged Static assignment on its own."""
    require_id(ap_id)
    args = [ap_id]
    before = ""
    if before_period is not None:
        before = " AND t.assignment_period<?"
        args.append(require_id(before_period))
    args.append(_PAGE_SIZE + 1)
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if db.execute("SELECT kind FROM devices WHERE device_id=?", (ap_id,)).fetchone() != ("fit_ap",):
            return None
        history_present = fit_ap_controller_history_schema_present(db)
        rows = []
        if history_present:
            rows = db.execute(
                """SELECT t.assignment_period,t.previous_ac_id,old.name,t.ac_id,new.name,t.effective_from_ns,
                          following.effective_from_ns
                   FROM fit_ap_controller_transitions t JOIN devices new ON new.device_id=t.ac_id
                   LEFT JOIN devices old ON old.device_id=t.previous_ac_id
                   LEFT JOIN fit_ap_controller_transitions following
                     ON following.fit_ap_id=t.fit_ap_id AND following.assignment_period=t.assignment_period+1
                   WHERE t.fit_ap_id=?""" + before + " ORDER BY t.assignment_period DESC LIMIT ?", args,
            ).fetchall()
        unwitnessed = None
        if not rows and before_period is None:
            unwitnessed = read_unwitnessed_fit_ap_assignment(db, ap_id, history_present=history_present)
    items = [FitApControllerTransition(*row) for row in rows[:_PAGE_SIZE]]
    cursor = items[-1].assignment_period if len(rows) > _PAGE_SIZE else None
    return items, cursor, unwitnessed
