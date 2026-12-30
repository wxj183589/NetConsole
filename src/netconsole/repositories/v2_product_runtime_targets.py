"""Exact native runtime target resolution under a held site lease."""
from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_management_address import (
    management_address_is_closed, read_management_address_role_revision,
)
from netconsole.repositories.v2_persistent_quick_ping_admission import QuickPingAdmission, _admit_under_held_pins


@dataclass(frozen=True, slots=True)
class RuntimeCollectionTarget:
    device_id: int
    address_id: int
    source_id: int
    generation_id: int
    local_device_id: int
    role: str
    address: str
    kind: str


def resolve_runtime_target(site, device_id: int, address_id: int, *, source_id: int, generation_id: int) -> RuntimeCollectionTarget:
    require_id(device_id)
    require_id(address_id)
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("BEGIN")
        rows = db.execute(
            """SELECT d.device_id,a.address_id,b.source_id,b.generation_id,b.local_device_id,
                      a.role,a.address,d.kind
               FROM management_addresses a JOIN devices d USING(device_id)
               JOIN source_device_bindings b USING(device_id)
               WHERE d.device_id=? AND a.address_id=? AND d.retired=0
                 AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(g.generation_id) FROM source_generations g
                                      WHERE g.source_id=b.source_id)
               LIMIT 2""", (device_id, address_id, require_id(source_id), require_id(generation_id)),
        ).fetchall()
        if len(rows) != 1:
            raise PermissionError("runtime target has no unique current registered source binding")
        if management_address_is_closed(db, address_id):
            raise PermissionError("runtime target management address is closed")
    target = RuntimeCollectionTarget(*rows[0])
    address = ip_address(target.address)
    if str(address) != target.address or address.is_unspecified or address.is_multicast:
        raise PermissionError("runtime target is not a usable canonical management address")
    return target


def admit_runtime_quick_ping(
    site, target: RuntimeCollectionTarget, *, runtime_launch_id: str | None = None, resident_execution=None,
):
    """Allocate a never-reused local admission while the native site guard is held."""
    with site.transaction_guard():
        with site.transaction_guard(), closing(site._open("tasks")) as db:
            next_id = require_id(db.execute(
                "SELECT COALESCE(MAX(admission_id),0)+1 FROM quick_ping_admissions"
            ).fetchone()[0])
        request = QuickPingAdmission(
            site.site_id, next_id, target.source_id, target.generation_id,
            target.device_id, target.address_id, target.role,
        )
        return request, _admit_under_held_pins(
            site, request, approved_address=target.address, runtime_launch_id=runtime_launch_id,
            resident_execution=resident_execution,
        )

def preview_runtime_target(site, device_id: int, address_id: int):
    require_id(device_id)
    require_id(address_id)
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("BEGIN")
        row = db.execute(
            """SELECT d.device_id,a.address_id,a.role,a.address,d.kind
               FROM management_addresses a JOIN devices d USING(device_id)
               WHERE d.device_id=? AND a.address_id=? AND d.retired=0""", (device_id,address_id),
        ).fetchone()
        if row is None or management_address_is_closed(db, address_id):
            raise PermissionError("selected management address is not current")
        role_revision = read_management_address_role_revision(db, device_id, address_id)
    address = ip_address(row[3])
    if str(address) != row[3] or address.is_unspecified or address.is_multicast:
        raise PermissionError("selected address is not a usable canonical management address")
    return RuntimeTargetPreview(*row, role_revision)

@dataclass(frozen=True, slots=True)
class RuntimeTargetPreview:
    device_id: int
    address_id: int
    role: str
    address: str
    kind: str
    role_revision: int | None = None
