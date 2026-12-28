"""Native Static engineering attributes keyed only by site-local integer device IDs."""
from contextlib import closing, nullcontext
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories import v2_integer_foundation as foundation

_ENUMS = {
    "project_phase": frozenset(("phase_1", "phase_2", "phase_3", "other", "unspecified")),
    "debugging_status": frozenset(("included", "excluded", "unspecified")),
    "work_scope_status": frozenset(("included", "excluded")),
}
_DEFAULTS = {"project_phase": "unspecified", "debugging_status": "unspecified", "work_scope_status": "included"}


@dataclass(frozen=True, slots=True)
class DeviceEngineeringAttributes:
    project_phase: str
    debugging_status: str
    work_scope_status: str
    work_scope_reason: str | None
    updated_at_ns: int | None


class DeviceEngineeringConflict(RuntimeError):
    """The submitted Static engineering revision is stale."""


def _table(db):
    existing = db.execute("SELECT type FROM sqlite_schema WHERE name='device_engineering_attributes'").fetchone()
    if existing is None:
        return False
    foundation._verify_exact_table(db, "device_engineering_attributes", foundation._DEVICE_ENGINEERING_DDL,
                                   "Static device engineering attributes")
    return True


def _table_reason(db):
    existing = db.execute("SELECT type FROM sqlite_schema WHERE name='device_engineering_reasons'").fetchone()
    if existing is None:
        return False
    foundation._verify_exact_table(db, "device_engineering_reasons", foundation._DEVICE_ENGINEERING_REASON_DDL,
                                   "Static device engineering reasons")
    return True


def _device(db, device_id, *, writing=False):
    row = db.execute("SELECT retired FROM devices WHERE device_id=?", (require_id(device_id),)).fetchone()
    if row is None:
        raise LookupError("engineering device not registered")
    if writing and row[0]:
        raise PermissionError("retired device engineering attributes cannot be changed")


def _record(db, device_id):
    attribute_row = None
    if _table(db):
        attribute_row = db.execute("SELECT project_phase,debugging_status,work_scope_status,updated_at_ns "
                                   "FROM device_engineering_attributes WHERE device_id=?", (device_id,)).fetchone()
    reason = None
    reason_stamp = None
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_reasons'").fetchone():
        foundation._verify_exact_table(db, "device_engineering_reasons", foundation._DEVICE_ENGINEERING_REASON_DDL,
                                       "Static device engineering reasons")
        reason_row = db.execute("SELECT work_scope_reason,updated_at_ns FROM device_engineering_reasons WHERE device_id=?",
                                (device_id,)).fetchone()
        if reason_row is not None:
            reason, reason_stamp = reason_row[0] or None, reason_row[1]
    if attribute_row is None and reason_stamp is None:
        return None
    if attribute_row is None:
        return DeviceEngineeringAttributes(**_DEFAULTS, work_scope_reason=reason, updated_at_ns=require_id(reason_stamp))
    if attribute_row[0] not in _ENUMS["project_phase"] or attribute_row[1] not in _ENUMS["debugging_status"] or attribute_row[2] not in _ENUMS["work_scope_status"]:
        raise ValueError("invalid persisted device engineering attributes")
    if reason_stamp is not None and reason_stamp != attribute_row[3]:
        raise ValueError("persisted device engineering revisions disagree")
    return DeviceEngineeringAttributes(attribute_row[0], attribute_row[1], attribute_row[2], reason,
                                       require_id(attribute_row[3]))


def _project(record):
    return record or DeviceEngineeringAttributes(**_DEFAULTS, work_scope_reason=None, updated_at_ns=None)


def read_device_engineering(site, device_id):
    guard = getattr(site, "transaction_guard", nullcontext)
    with guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _device(db, device_id)
        return _project(_record(db, device_id))


def validate_device_engineering_fields(fields):
    if type(fields) is not dict or set(fields) - (set(_ENUMS) | {"work_scope_reason"}):
        raise ValueError("unsupported engineering attributes")
    result = {}
    for key, value in fields.items():
        if value is None:
            if key == "work_scope_reason":
                result[key] = None
            continue
        if key == "work_scope_reason":
            if type(value) is not str or len(value) > 2000 or chr(0) in value:
                raise ValueError("invalid device work scope reason")
            result[key] = value
            continue
        if type(value) is not str or value not in _ENUMS[key]:
            raise ValueError("invalid device engineering attribute")
        result[key] = value
    return result


def write_device_engineering(site, device_id, *, fields, expected_updated_at_ns):
    """Apply one compare-and-swap item in a single Static transaction."""
    device_id = require_id(device_id)
    if expected_updated_at_ns is not None:
        require_id(expected_updated_at_ns)
    updates = validate_device_engineering_fields(fields)
    with closing(site._open("static", writable=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("device engineering attributes require V2 rollback Static")
        db.execute("BEGIN IMMEDIATE")
        try:
            _device(db, device_id, writing=True)
            prior = _record(db, device_id)
            if (None if prior is None else prior.updated_at_ns) != expected_updated_at_ns:
                raise DeviceEngineeringConflict("device engineering attributes changed")
            before = _project(prior)
            values = {key: getattr(before, key) for key in _ENUMS}
            values.update(updates)
            reason = updates.get("work_scope_reason", before.work_scope_reason)
            if all(values[key] == getattr(before, key) for key in _ENUMS) and reason == before.work_scope_reason:
                db.commit()
                return before
            stamp = require_id(max(time_ns(), (prior.updated_at_ns if prior else 0) + 1))
            engineering_table_present = _table(db)
            if updates.keys() & _ENUMS.keys() and not engineering_table_present:
                db.execute(foundation._DEVICE_ENGINEERING_DDL)
                _table(db)
            if engineering_table_present or updates.keys() & _ENUMS.keys():
                db.execute("""INSERT INTO device_engineering_attributes
                (device_id,project_phase,debugging_status,work_scope_status,updated_at_ns)
                VALUES (?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET
                project_phase=excluded.project_phase,debugging_status=excluded.debugging_status,
                work_scope_status=excluded.work_scope_status,updated_at_ns=excluded.updated_at_ns""",
                (device_id, values["project_phase"], values["debugging_status"], values["work_scope_status"], stamp))
            reason_table_present = _table_reason(db)
            if "work_scope_reason" in updates or reason_table_present:
                if not reason_table_present:
                    db.execute(foundation._DEVICE_ENGINEERING_REASON_DDL)
                db.execute("INSERT INTO device_engineering_reasons(device_id,work_scope_reason,updated_at_ns) VALUES (?,?,?) "
                           "ON CONFLICT(device_id) DO UPDATE SET work_scope_reason=excluded.work_scope_reason,updated_at_ns=excluded.updated_at_ns",
                           (device_id, reason or "", stamp))
            result = _record(db, device_id)
            if result != DeviceEngineeringAttributes(values["project_phase"], values["debugging_status"], values["work_scope_status"], reason, stamp):
                raise RuntimeError("device engineering attributes failed transactional readback")
            db.commit()
            return result
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
