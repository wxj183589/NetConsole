"""Register a discovered FIT-AP or explicitly replace a retired installation."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.repositories.v2_integer_foundation import (
    _insert_device_with_addresses, _validate_managed_device_addresses, _validate_managed_device_target,
    fit_ap_point_metadata_projections, fit_ap_point_metadata_schema, fit_ap_segment_period_schema_present,
    read_fit_ap_assignment_periods,
)
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
from netconsole.repositories.v2_persistent_device_metadata import (
    _table as device_metadata_present, save_confirmed_device_metadata, validate_device_metadata_values,
)
from netconsole.repositories.v2_persistent_device_replacement import (
    DEVICE_REPLACEMENTS_DDL, read_device_replacement_ids, replacement_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import record_fit_ap_controller_transition
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    FIT_AP_MAC_RETIREMENT_EVIDENCE, _preflight, fit_ap_mac_period_schema_present, insert_fit_ap_mac_period,
)
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter
from netconsole.repositories.v2_persistent_rail_placement import _assignment_timestamp, open_fit_ap_segment_periods


def _serial_claimants(db, serial):
    if not device_metadata_present(db):
        return ()
    key = fit_ap_serial_identity_key(serial)
    rows = db.execute(
        """SELECT d.device_id, m.serial FROM device_metadata m JOIN devices d USING(device_id)
           WHERE d.kind='fit_ap' AND m.source='USER_CONFIRMED' AND m.serial IS NOT NULL""",
    )
    return tuple(device_id for device_id, stored in rows if fit_ap_serial_identity_key(stored) == key)


@dataclass(frozen=True, slots=True)
class RetiredFitApInstallation:
    device_id: int
    address_id: int
    mac: str
    serial: str


def _require_unclaimed_installation(db, *, ac_id, name, ip, predecessor=None):
    active_addresses = active_management_address_filter(db)
    conflicts = {row[0] for row in db.execute(
        f"""SELECT a.device_id FROM management_addresses a WHERE a.address=?{active_addresses}
            UNION SELECT f.fit_ap_id FROM fit_ap_ac f JOIN devices d ON d.device_id=f.fit_ap_id
            WHERE f.ac_id=? AND d.name=?""", (ip, ac_id, name),
    )}
    while predecessor is not None and conflicts:
        conflicts.discard(predecessor)
        predecessor, _ = read_device_replacement_ids(db, predecessor)
    if conflicts:
        raise BatchScopeChanged("同一地址或该 AC 下的同名 AP 已有登记，请先核对既有设备")


def _replacement_candidate(db, *, ac_id, ip, mac, serial, observed_at_ns, retired_device_id):
    old_id = retired_device_id
    _, successor = read_device_replacement_ids(db, old_id)
    conflict_message = "所选设备须为此 AC 下已退役且尚未替换的 FIT-AP"
    if successor is not None or not fit_ap_mac_period_schema_present(db) or not device_metadata_present(db):
        raise BatchScopeChanged(conflict_message)
    active_addresses = active_management_address_filter(db)
    old = db.execute(
        f"""SELECT a.address_id, d.name, m.serial FROM devices d JOIN fit_ap_ac f ON f.fit_ap_id=d.device_id
           JOIN management_addresses a ON a.device_id=d.device_id JOIN device_metadata m ON m.device_id=d.device_id
           WHERE d.device_id=? AND d.kind='fit_ap' AND d.retired=1 AND f.ac_id=?
             AND a.role='PRIMARY'{active_addresses} AND m.vendor='H3C' AND m.source='USER_CONFIRMED' LIMIT 2""",
        (old_id, ac_id),
    ).fetchall()
    if len(old) != 1:
        raise BatchScopeChanged(conflict_message)
    old_address, old_name, old_serial = old[0]
    _require_unclaimed_installation(db, ac_id=ac_id, name=old_name, ip=ip, predecessor=old_id)
    period = read_fit_ap_assignment_periods(db, (old_id,)).get(old_id, 0)
    prior = db.execute(
        """SELECT vendor, mac, effective_until_ns, closed_at_ns, close_evidence_reference FROM fit_ap_mac_periods
           WHERE fit_ap_id=? AND ac_id=? AND assignment_period=?
           ORDER BY effective_from_ns DESC LIMIT 1""", (old_id, ac_id, period),
    ).fetchone()
    if (not fit_ap_serial_identity_key(old_serial) or _serial_claimants(db, old_serial) != (old_id,)
            or _serial_claimants(db, serial) or prior is None):
        raise BatchScopeChanged("退役 FIT-AP 缺少可核对的独立序列号或 MAC 证据")
    vendor, old_mac, end, closed, evidence = prior
    if (vendor != "H3C" or end is None or end != closed or end >= observed_at_ns
            or evidence != FIT_AP_MAC_RETIREMENT_EVIDENCE
            or old_mac == mac or db.execute("SELECT 1 FROM fit_ap_mac_periods WHERE mac=? LIMIT 1", (mac,)).fetchone()
            or db.execute("SELECT 1 FROM fit_ap_mac_periods WHERE mac=? AND fit_ap_id<>? LIMIT 1",
                          (old_mac, old_id)).fetchone()):
        raise BatchScopeChanged("当前观测无法证明退役后的不同物理 FIT-AP")
    return RetiredFitApInstallation(old_id, old_address, old_mac, old_serial)


def read_fit_ap_discovery_replacement(site, **evidence):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return _replacement_candidate(db, **evidence)


def _inherit_fit_ap_placement(db, predecessor, successor):
    pairs = tuple((successor, segment_id) for (segment_id,) in db.execute(
        "SELECT segment_id FROM fit_ap_segments WHERE fit_ap_id=? ORDER BY segment_id", (predecessor,),
    ))
    db.executemany("INSERT INTO fit_ap_segments VALUES (?, ?)", pairs)
    if pairs and fit_ap_segment_period_schema_present(db):
        open_fit_ap_segment_periods(db, pairs, _assignment_timestamp(), allow_period_schema=False)
    for table, (_, *columns), _ in fit_ap_point_metadata_projections(fit_ap_point_metadata_schema(db)):
        fields = ",".join(columns)
        db.execute(f"INSERT INTO {table}(fit_ap_id,{fields}) SELECT ?,{fields} FROM {table} WHERE fit_ap_id=?",
                   (successor, predecessor))


def read_discovered_fit_ap_registration(
    site, *, ac_id: int, ip: str, mac: str, serial: str, expected_reference=None, expected_predecessor=None,
    allow_legacy_replay=False,
):
    """Read back the same physical AP only when its current registered scope still agrees."""
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if not fit_ap_mac_period_schema_present(db):
            return None
        rows = db.execute(
            """SELECT fit_ap_id, ac_id, assignment_period, effective_until_ns, evidence_reference
               FROM fit_ap_mac_periods WHERE mac=? ORDER BY period_id DESC LIMIT 2""", (mac,),
        ).fetchall()
        if not rows:
            return None
        ap_id, associated_ac, period, closed_at, reference = rows[0]
        active = active_management_address_filter(db)
        endpoint = db.execute(
            f"""SELECT a.address_id FROM fit_ap_ac f JOIN devices d ON d.device_id=f.fit_ap_id
                JOIN management_addresses a ON a.device_id=d.device_id AND a.role='PRIMARY'{active}
                WHERE f.fit_ap_id=? AND f.ac_id=? AND d.kind='fit_ap' AND d.retired=0
                  AND a.address=?""", (ap_id, ac_id, ip),
        ).fetchall()
        if expected_predecessor is not None:
            predecessor, _ = read_device_replacement_ids(db, ap_id)
            # B206 confirmations can be read back before a write. Only a structured edge can authorize continuation.
            if predecessor != expected_predecessor and not (
                allow_legacy_replay and predecessor is None and expected_reference is not None
            ):
                raise BatchScopeChanged("已登记 FIT-AP 的前序设备与确认身份不一致")
        if (len(rows) != 1 or associated_ac != ac_id or closed_at is not None or len(endpoint) != 1
                or _serial_claimants(db, serial) != (ap_id,)
                or read_fit_ap_assignment_periods(db, (ap_id,)).get(ap_id, 0) != period
                or expected_reference is not None and reference != expected_reference):
            raise BatchScopeChanged("已有该 FIT-AP 物理 MAC 的登记证据，请先核对设备身份与归属")
        return ap_id, endpoint[0][0]


def register_discovered_fit_ap(
    site, *, ac_id: int, name: str, ip: str, mac: str, serial: str, evidence_reference: str,
    allow_history_schema: bool, allow_mac_period_schema: bool, before_commit, observed_at_ns: int, replacement=None,
) -> int:
    values = validate_device_metadata_values("H3C", None, serial)
    with closing(site._open("static", writable=True)) as db, db:
        if replacement is not None:
            db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM devices WHERE device_id=? AND kind='ac' AND retired=0", (ac_id,),
        ).fetchone() is None:
            raise BatchScopeChanged("采集 AC 已变更或退役")
        _validate_managed_device_addresses(ip, None)
        org_id = None
        if replacement is None:
            _require_unclaimed_installation(db, ac_id=ac_id, name=name, ip=ip)
            _validate_managed_device_target(db, name, "fit_ap", None, ip, None)
        else:
            if _replacement_candidate(db, ac_id=ac_id, ip=ip, mac=mac, serial=serial, observed_at_ns=observed_at_ns,
                                      retired_device_id=replacement.device_id) != replacement:
                raise BatchScopeChanged("退役 FIT-AP 身份或确认范围已变更")
            name, org_id = db.execute("SELECT name,org_id FROM devices WHERE device_id=?",
                                      (replacement.device_id,)).fetchone()
        if _serial_claimants(db, serial):
            raise BatchScopeChanged("该 FIT-AP 序列号已有登记，请先核对既有设备")
        ap_id = _insert_device_with_addresses(db, name, "fit_ap", org_id, ip, None)
        db.execute("INSERT INTO fit_ap_ac(fit_ap_id, ac_id) VALUES (?, ?)", (ap_id, ac_id))
        record_fit_ap_controller_transition(site, db, ap_id, 0, None, ac_id, allow_schema=allow_history_schema)
        if replacement is not None:
            if not replacement_schema_present(db):
                db.execute(DEVICE_REPLACEMENTS_DDL)
            db.execute("INSERT INTO device_replacements VALUES (?, ?)", (replacement.device_id, ap_id))
            _inherit_fit_ap_placement(db, replacement.device_id, ap_id)
        insert_fit_ap_mac_period(
            db, ap_id, ac_id, assignment_period=0, vendor="H3C", mac=mac, effective_from_ns=None,
            effective_until_ns=None, evidence_reference=evidence_reference, allow_mac_period_schema=allow_mac_period_schema,
        )
        save_confirmed_device_metadata(db, ap_id, values=values, expected_updated_at_ns=None)
        _preflight(site, db, before_commit)
        return ap_id
