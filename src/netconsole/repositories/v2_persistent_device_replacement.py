"""Explicit replacement of a retired V2 device without transferring its evidence."""

from contextlib import closing
from typing import TYPE_CHECKING

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter

if TYPE_CHECKING:
    from netconsole.repositories.v2_integer_foundation import IntegerSite


DEVICE_REPLACEMENTS_DDL = """CREATE TABLE device_replacements (
    old_device_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    new_device_id INTEGER NOT NULL UNIQUE REFERENCES devices(device_id),
    CHECK(old_device_id < new_device_id)
) STRICT"""
DEVICE_REPLACEMENT_PROJECTIONS = (
    ("device_replacements", ("old_device_id", "new_device_id"), (0, 1)),
)


def replacement_schema_present(db) -> bool:
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table

    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='device_replacements'").fetchone() is None:
        return False
    _verify_exact_table(db, "device_replacements", DEVICE_REPLACEMENTS_DDL, "Static device replacement")
    return True


def read_device_replacement_ids(db, device_id: int) -> tuple[int | None, int | None]:
    if not replacement_schema_present(db):
        return None, None
    predecessor, successor = db.execute(
        """SELECT (SELECT old_device_id FROM device_replacements WHERE new_device_id=?),
                  (SELECT new_device_id FROM device_replacements WHERE old_device_id=?)""",
        (device_id, device_id),
    ).fetchone()
    return (None if predecessor is None else require_id(predecessor),
            None if successor is None else require_id(successor))


def register_device_replacement(
    site: "IntegerSite", old_device_id: int, *, expected_primary_address_id: int | None,
    name: str, kind: str, org_id: int | None, primary_address: str | None, backup_address: str | None,
    expected_backup_address_id: int | None = None, allow_organization_period_schema: bool | None = None,
    before_commit=None,
) -> int:
    from netconsole.repositories.v2_integer_foundation import (
        DeviceEditConflict, _insert_device_with_addresses, _validate_managed_device_addresses,
    )

    from netconsole.repositories.v2_persistent_device_organization_periods import record_device_organization_periods

    old_device_id = require_id(old_device_id)
    if expected_primary_address_id is not None:
        require_id(expected_primary_address_id)
    if expected_backup_address_id is not None:
        require_id(expected_backup_address_id)
    if expected_primary_address_id is None and expected_backup_address_id is None:
        raise ValueError("replacement requires an exact current management address identity")
    if org_id is not None:
        org_id = require_id(org_id)
    if kind == "fit_ap":
        raise ValueError("FIT-AP replacement is managed by AC discovery")
    identity_role = "PRIMARY" if primary_address is not None else "BACKUP"
    identity_address = primary_address if primary_address is not None else backup_address
    _validate_managed_device_addresses(identity_address, backup_address)
    expected_addresses = {role: address for role, address in (("PRIMARY", primary_address), ("BACKUP", backup_address))
                          if address is not None}
    with closing(site._open("static", writable=True)) as db, db:
        if before_commit is not None:
            db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT name, kind, org_id, retired FROM devices WHERE device_id=?", (old_device_id,),
        ).fetchone()
        if old != (name, kind, org_id, 1):
            raise DeviceEditConflict("replacement requires the exact retired device and its installation metadata")
        active = active_management_address_filter(db)
        addresses = db.execute(
            f"SELECT address_id, role, address FROM management_addresses a WHERE device_id=?{active} LIMIT 3",
            (old_device_id,),
        ).fetchall()
        address_ids = {role: address_id for address_id, role, _ in addresses}
        if (len(addresses) != len(expected_addresses)
                or {role: address for _, role, address in addresses} != expected_addresses
                or address_ids.get("PRIMARY") != expected_primary_address_id
                or (expected_backup_address_id is not None and address_ids.get("BACKUP") != expected_backup_address_id)):
            raise DeviceEditConflict("the retired device's exact management address binding is required")
        schema_present = replacement_schema_present(db)
        if schema_present and db.execute(
            "SELECT 1 FROM device_replacements WHERE old_device_id=?", (old_device_id,),
        ).fetchone() is not None:
            raise DeviceEditConflict("this retired device already has a registered replacement")
        if db.execute(
            f"""SELECT 1 FROM devices d JOIN management_addresses a USING (device_id)
               WHERE d.retired=0 AND d.name=? AND d.kind=? AND d.org_id IS ?
                 AND a.role=? AND a.address=?{active} LIMIT 1""",
            (name, kind, org_id, identity_role, identity_address),
        ).fetchone() is not None:
            raise DeviceEditConflict("an active device already uses this installation identity")
        if not schema_present:
            db.execute(DEVICE_REPLACEMENTS_DDL)
        new_id = _insert_device_with_addresses(db, name, kind, org_id, primary_address, backup_address)
        db.execute("INSERT INTO device_replacements VALUES (?, ?)", (old_device_id, new_id))
        periods_changed = record_device_organization_periods(
            site, db, device_ids=(new_id,), allow_schema=allow_organization_period_schema,
        )
        if not periods_changed or before_commit is not None:
            snapshot = site._export_complete_static_snapshot(connection=db)
            if before_commit is not None:
                before_commit(snapshot)
        return new_id
