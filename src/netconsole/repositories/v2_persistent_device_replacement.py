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
    site: "IntegerSite", old_device_id: int, *, expected_primary_address_id: int,
    name: str, kind: str, org_id: int | None, primary_address: str, backup_address: str | None,
) -> int:
    from netconsole.repositories.v2_integer_foundation import (
        DeviceEditConflict, _insert_device_with_addresses, _validate_managed_device_addresses,
    )

    old_device_id = require_id(old_device_id)
    expected_primary_address_id = require_id(expected_primary_address_id)
    if org_id is not None:
        org_id = require_id(org_id)
    if kind == "fit_ap":
        raise ValueError("FIT-AP replacement is managed by AC discovery")
    _validate_managed_device_addresses(primary_address, backup_address)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT name, kind, org_id, retired FROM devices WHERE device_id=?", (old_device_id,),
        ).fetchone()
        if old != (name, kind, org_id, 1):
            raise DeviceEditConflict("replacement requires the exact retired device and its installation metadata")
        active = active_management_address_filter(db)
        addresses = db.execute(
            f"SELECT address_id, role, address FROM management_addresses a WHERE device_id=?{active} ORDER BY role",
            (old_device_id,),
        ).fetchall()
        if ([(role, address) for _, role, address in addresses]
                != ([("BACKUP", backup_address)] if backup_address else []) + [("PRIMARY", primary_address)]
                or addresses[-1][0] != expected_primary_address_id):
            raise DeviceEditConflict("the retired device's exact management address binding is required")
        schema_present = replacement_schema_present(db)
        if schema_present and db.execute(
            "SELECT 1 FROM device_replacements WHERE old_device_id=?", (old_device_id,),
        ).fetchone() is not None:
            raise DeviceEditConflict("this retired device already has a registered replacement")
        if db.execute(
            f"""SELECT 1 FROM devices d JOIN management_addresses a USING (device_id)
               WHERE d.retired=0 AND d.name=? AND d.kind=? AND d.org_id IS ?
                 AND a.role='PRIMARY' AND a.address=?{active} LIMIT 1""",
            (name, kind, org_id, primary_address),
        ).fetchone() is not None:
            raise DeviceEditConflict("an active device already uses this installation identity")
        if not schema_present:
            db.execute(DEVICE_REPLACEMENTS_DDL)
        new_id = _insert_device_with_addresses(db, name, kind, org_id, primary_address, backup_address)
        db.execute("INSERT INTO device_replacements VALUES (?, ?)", (old_device_id, new_id))
        return new_id
