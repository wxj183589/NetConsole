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


def _device(db, device_id, *, writing=False):
    row = db.execute("SELECT retired FROM devices WHERE device_id=?", (require_id(device_id),)).fetchone()
    if row is None:
        raise LookupError("engineering device not registered")
    if writing and row[0]:
        raise PermissionError("retired device engineering attributes cannot be changed")


def _record(db, device_id):
    if not _table(db):
        return None
    row = db.execute("SELECT project_phase,debugging_status,work_scope_status,updated_at_ns "
                     "FROM device_engineering_attributes WHERE device_id=?", (device_id,)).fetchone()
    if row is None:
        return None
    if row[0] not in _ENUMS["project_phase"] or row[1] not in _ENUMS["debugging_status"] or row[2] not in _ENUMS["work_scope_status"]:
        raise ValueError("invalid persisted device engineering attributes")
    return DeviceEngineeringAttributes(row[0], row[1], row[2], require_id(row[3]))


def _project(record):
    return record or DeviceEngineeringAttributes(**_DEFAULTS, updated_at_ns=None)


def read_device_engineering(site, device_id):
    guard = getattr(site, "transaction_guard", nullcontext)
    with guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _device(db, device_id)
        return _project(_record(db, device_id))


def validate_device_engineering_fields(fields):
    if type(fields) is not dict or set(fields) - set(_ENUMS):
        raise ValueError("unsupported engineering attributes")
    result = {}
    for key, value in fields.items():
        if value is None:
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
            if all(values[key] == getattr(before, key) for key in _ENUMS):
                db.commit()
                return before
            stamp = require_id(max(time_ns(), (prior.updated_at_ns if prior else 0) + 1))
            if not _table(db):
                db.execute(foundation._DEVICE_ENGINEERING_DDL)
                _table(db)
            db.execute("""INSERT INTO device_engineering_attributes
                (device_id,project_phase,debugging_status,work_scope_status,updated_at_ns)
                VALUES (?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET
                project_phase=excluded.project_phase,debugging_status=excluded.debugging_status,
                work_scope_status=excluded.work_scope_status,updated_at_ns=excluded.updated_at_ns""",
                (device_id, values["project_phase"], values["debugging_status"], values["work_scope_status"], stamp))
            result = _record(db, device_id)
            if result != DeviceEngineeringAttributes(values["project_phase"], values["debugging_status"], values["work_scope_status"], stamp):
                raise RuntimeError("device engineering attributes failed transactional readback")
            db.commit()
            return result
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
