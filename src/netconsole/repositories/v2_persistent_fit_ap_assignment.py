"""Explicit association changes for existing native AP and AC identities."""
from contextlib import closing
from netconsole.core.v2_integer_identity import require_id,encode_id
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_ASSIGNMENT_PERIOD_DDL, _fit_ap_assignment_schema_present, read_fit_ap_assignment_periods,
)
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
from netconsole.repositories.v2_persistent_fit_ap_controller_history import record_fit_ap_controller_transition
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


def register_fit_ap_controller(site,ap_id,ap_name,ap_org,ac_id,ac_name,ac_org,ac_primary,ac_backup, *, allow_history_schema=None):
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_assignment_targets(db, ap_id, ap_name, ap_org, ac_id, ac_name, ac_org, ac_primary, ac_backup)
        if db.execute("SELECT 1 FROM fit_ap_ac WHERE fit_ap_id=?",(ap_id,)).fetchone():
            raise BatchScopeChanged("FIT-AP already has a registered controller; no replacement allowed")
        db.execute("INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?,?)",(ap_id,ac_id))
        record_fit_ap_controller_transition(site, db, ap_id, 0, None, ac_id, allow_schema=allow_history_schema)
        return ac_id


def replace_fit_ap_controller(
    site, ap_id, ap_name, ap_org, ac_id, ac_name, ac_org, ac_primary, ac_backup, *,
    expected_ac_id, expected_assignment_period, allow_history_schema=None,
):
    expected_ac_id = require_id(expected_ac_id)
    if type(expected_assignment_period) is not int or expected_assignment_period != 0:
        require_id(expected_assignment_period)
    if expected_ac_id == require_id(ac_id):
        raise ValueError("replacement AC must differ from the registered AC")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_assignment_targets(db, ap_id, ap_name, ap_org, ac_id, ac_name, ac_org, ac_primary, ac_backup)
        current_period = read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0)
        if current_period != expected_assignment_period or db.execute(
            "UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=? AND ac_id=?",
            (ac_id, ap_id, expected_ac_id),
        ).rowcount != 1:
            raise BatchScopeChanged("registered FIT-AP controller changed or is missing")
        if not _fit_ap_assignment_schema_present(db):
            db.execute(_FIT_AP_ASSIGNMENT_PERIOD_DDL)
        period = require_id(current_period + 1)
        db.execute(
            """INSERT INTO fit_ap_assignment_periods(fit_ap_id,assignment_period) VALUES (?,?)
               ON CONFLICT(fit_ap_id) DO UPDATE SET assignment_period=excluded.assignment_period""",
            (ap_id, period),
        )
        record_fit_ap_controller_transition(site, db, ap_id, period, expected_ac_id, ac_id, allow_schema=allow_history_schema)
    return ac_id


def _require_assignment_targets(db, ap_id, ap_name, ap_org, ac_id, ac_name, ac_org, ac_primary, ac_backup):
    if db.execute(
        "SELECT name,kind,org_id,retired FROM devices WHERE device_id=?", (require_id(ap_id),),
    ).fetchone() != (ap_name, "fit_ap", ap_org, 0):
        raise BatchScopeChanged("selected FIT-AP identity changed or retired")
    active_address = active_management_address_filter(db)
    controller = db.execute(
        f"""SELECT name,kind,org_id,retired,
           (SELECT address FROM management_addresses a WHERE a.device_id=d.device_id AND a.role='PRIMARY'{active_address}
            ORDER BY a.address_id LIMIT 1),
           (SELECT address FROM management_addresses a WHERE a.device_id=d.device_id AND a.role='BACKUP'{active_address}
            ORDER BY a.address_id LIMIT 1)
           FROM devices d WHERE device_id=?""", (require_id(ac_id),),
    ).fetchone()
    if controller != (ac_name, "ac", ac_org, 0, ac_primary, ac_backup):
        raise BatchScopeChanged("selected AC identity changed or retired")


def readback_fit_ap_controller(site,ap_id,ac_id,committed_period):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        row=db.execute("""SELECT ac.device_id,ac.name FROM fit_ap_ac f JOIN devices ac ON ac.device_id=f.ac_id
        JOIN devices ap ON ap.device_id=f.fit_ap_id
        WHERE f.fit_ap_id=? AND ac.kind='ac' AND ac.retired=0 AND ap.kind='fit_ap' AND ap.retired=0""",(ap_id,)).fetchone()
        if (row is None or row[0] != ac_id
                or read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0) != committed_period):
            raise BatchScopeChanged("FIT-AP controller readback mismatch")
    return {"device_id":encode_id(ap_id),"ac_id":encode_id(ac_id),"controller_name":row[1]}
