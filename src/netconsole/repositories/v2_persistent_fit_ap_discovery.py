"""Register one local FIT-AP without modifying any existing Static identity."""

from contextlib import closing

from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.repositories.v2_integer_foundation import (
    _insert_device_with_addresses, _validate_managed_device_target, read_fit_ap_assignment_periods,
)
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
from netconsole.repositories.v2_persistent_device_metadata import (
    _table as device_metadata_present, save_confirmed_device_metadata, validate_device_metadata_values,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import record_fit_ap_controller_transition
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    _preflight, fit_ap_mac_period_schema_present, insert_fit_ap_mac_period,
)
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


def _serial_claimants(db, serial):
    if not device_metadata_present(db):
        return ()
    key = fit_ap_serial_identity_key(serial)
    rows = db.execute(
        """SELECT d.device_id, m.serial FROM device_metadata m JOIN devices d USING(device_id)
           WHERE d.kind='fit_ap' AND m.source='USER_CONFIRMED' AND m.serial IS NOT NULL""",
    )
    return tuple(device_id for device_id, stored in rows if fit_ap_serial_identity_key(stored) == key)


def read_discovered_fit_ap_registration(site, *, ac_id: int, name: str, ip: str, mac: str, serial: str):
    """Read back the same physical AP only when its current registered scope still agrees."""
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if not fit_ap_mac_period_schema_present(db):
            return None
        rows = db.execute(
            """SELECT fit_ap_id, ac_id, assignment_period, effective_until_ns
               FROM fit_ap_mac_periods WHERE mac=? ORDER BY period_id DESC LIMIT 2""", (mac,),
        ).fetchall()
        if not rows:
            return None
        ap_id, associated_ac, period, closed_at = rows[0]
        active = active_management_address_filter(db)
        endpoint = db.execute(
            f"""SELECT a.address_id FROM fit_ap_ac f JOIN devices d ON d.device_id=f.fit_ap_id
                JOIN management_addresses a ON a.device_id=d.device_id AND a.role='PRIMARY'{active}
                WHERE f.fit_ap_id=? AND f.ac_id=? AND d.kind='fit_ap' AND d.retired=0
                  AND d.name=? AND a.address=?""", (ap_id, ac_id, name, ip),
        ).fetchall()
        if (len(rows) != 1 or associated_ac != ac_id or closed_at is not None or len(endpoint) != 1
                or _serial_claimants(db, serial) != (ap_id,)
                or read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0) != period):
            raise BatchScopeChanged("已有该 FIT-AP 物理 MAC 的登记证据，请先核对设备身份与归属")
        return ap_id, endpoint[0][0]


def register_discovered_fit_ap(
    site, *, ac_id: int, name: str, ip: str, mac: str, serial: str, evidence_reference: str,
    allow_history_schema: bool, allow_mac_period_schema: bool, before_commit,
) -> int:
    values = validate_device_metadata_values("H3C", None, serial)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM devices WHERE device_id=? AND kind='ac' AND retired=0", (ac_id,),
        ).fetchone() is None:
            raise BatchScopeChanged("采集 AC 已变更或退役")
        _validate_managed_device_target(db, name, "fit_ap", None, ip, None)
        if db.execute(
            """SELECT 1 FROM management_addresses WHERE address=?
               UNION ALL SELECT 1 FROM fit_ap_ac f JOIN devices d ON d.device_id=f.fit_ap_id
               WHERE f.ac_id=? AND d.name=? LIMIT 1""", (ip, ac_id, name),
        ).fetchone() is not None:
            raise BatchScopeChanged("同一地址或该 AC 下的同名 AP 已有登记，请先核对既有设备")
        if _serial_claimants(db, serial):
            raise BatchScopeChanged("该 FIT-AP 序列号已有登记，请先核对既有设备")
        ap_id = _insert_device_with_addresses(db, name, "fit_ap", None, ip, None)
        db.execute("INSERT INTO fit_ap_ac(fit_ap_id, ac_id) VALUES (?, ?)", (ap_id, ac_id))
        record_fit_ap_controller_transition(site, db, ap_id, 0, None, ac_id, allow_schema=allow_history_schema)
        insert_fit_ap_mac_period(
            db, ap_id, ac_id, assignment_period=0, vendor="H3C", mac=mac, effective_from_ns=None,
            effective_until_ns=None, evidence_reference=evidence_reference, allow_mac_period_schema=allow_mac_period_schema,
        )
        save_confirmed_device_metadata(db, ap_id, values=values, expected_updated_at_ns=None)
        _preflight(site, db, before_commit)
        return ap_id
