"""User-confirmed optional Static device archive facts; no guessed identities."""
from contextlib import closing, nullcontext
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories import v2_integer_foundation as foundation


@dataclass(frozen=True, slots=True)
class DeviceArchiveMetadata:
    vendor: str | None
    model: str | None
    serial: str | None
    source: str
    updated_at_ns: int


class DeviceMetadataConflict(RuntimeError):
    """The user edited a different committed revision."""


def _text(value):
    if value is None:
        return None
    if (type(value) is not str or not 1 <= len(value) <= 255 or value.strip() != value
        or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("device metadata requires normalized nonempty text or null")
    return value


def _table(db):
    existing=db.execute("SELECT type FROM sqlite_schema WHERE name='device_metadata'").fetchone()
    if existing is None:
        return False
    foundation._verify_exact_table(db,"device_metadata",foundation._DEVICE_METADATA_DDL,"Static device archive metadata")
    return True


def _device(db,device_id,*,writing=False):
    row=db.execute("SELECT retired FROM devices WHERE device_id=?",(require_id(device_id),)).fetchone()
    if row is None:
        raise LookupError("archive device not registered")
    if writing and row[0]:
        raise PermissionError("retired device archive cannot be changed")


def _record(db,device_id):
    if not _table(db):
        return None
    row=db.execute("SELECT vendor,model,serial,source,updated_at_ns FROM device_metadata WHERE device_id=?",(device_id,)).fetchone()
    if row is None:
        return None
    if row[3] != "USER_CONFIRMED":
        raise ValueError("unverified Static archive metadata source")
    return DeviceArchiveMetadata(*(_text(v) for v in row[:3]),row[3],require_id(row[4]))


def read_device_metadata(site,device_id):
    guard=getattr(site,"transaction_guard",nullcontext)
    with guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _device(db,device_id)
        return _record(db,device_id)


def validate_device_metadata_values(vendor,model,serial):
    return tuple(_text(value) for value in (vendor,model,serial))


def save_confirmed_device_metadata(db, device_id, *, values, expected_updated_at_ns):
    """Save confirmed archive facts inside the caller's protected Static transaction."""
    _device(db,device_id,writing=True)
    prior=_record(db,device_id)
    if (None if prior is None else prior.updated_at_ns) != expected_updated_at_ns:
        raise DeviceMetadataConflict("archive metadata changed; reread committed data")
    if prior is None and all(v is None for v in values):
        raise ValueError("no confirmed device metadata to save")
    stamp=require_id(time_ns())
    if prior is not None and stamp <= prior.updated_at_ns:
        raise DeviceMetadataConflict("device metadata clock or revision changed")
    if not _table(db):
        db.execute(foundation._DEVICE_METADATA_DDL)
        _table(db)
    db.execute("""INSERT INTO device_metadata(device_id,vendor,model,serial,source,updated_at_ns)
                VALUES(?,?,?,?, 'USER_CONFIRMED',?)
                ON CONFLICT(device_id) DO UPDATE SET vendor=excluded.vendor,model=excluded.model,
                serial=excluded.serial,source=excluded.source,updated_at_ns=excluded.updated_at_ns""",
               (device_id,*values,stamp))
    expected=DeviceArchiveMetadata(*values,"USER_CONFIRMED",stamp)
    if _record(db,device_id)!=expected:
        raise RuntimeError("device archive metadata failed transactional readback")
    return expected


def write_device_metadata(site,device_id,*,vendor,model,serial,expected_updated_at_ns):
    """Only the protected runtime Catalog writer may invoke on a persistent site.

    First extension table creation and row insertion are one transaction,
    after the owning session has verified the independent pre-upgrade backup.
    """
    values=validate_device_metadata_values(vendor,model,serial)
    if expected_updated_at_ns is not None:
        require_id(expected_updated_at_ns)
    with closing(site._open("static",writable=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("device metadata requires V2 rollback Static")
        db.execute("BEGIN IMMEDIATE")
        try:
            expected = save_confirmed_device_metadata(
                db, device_id, values=values, expected_updated_at_ns=expected_updated_at_ns,
            )
            if isinstance(site, foundation.PersistentIntegerSite):
                site._export_complete_static_snapshot(connection=db)
            db.commit()
            return expected
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
