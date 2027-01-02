"""Typed AP address/source contract; does not grant collection or writer authority."""
from contextlib import closing
from dataclasses import dataclass
import ipaddress

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_persistent_fit_ap_catalog import _open_static

_DDL = {
    "fit_ap_management_addresses": """CREATE TABLE fit_ap_management_addresses (
    address_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(address_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id),
    entity_kind TEXT NOT NULL DEFAULT 'FIT_AP' CHECK(entity_kind='FIT_AP'),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    UNIQUE(fit_ap_id,role), UNIQUE(address)
) STRICT""",
    "source_fit_ap_bindings": """CREATE TABLE source_fit_ap_bindings (
    source_id INTEGER NOT NULL,
    generation_id INTEGER NOT NULL,
    local_fit_ap_id INTEGER NOT NULL CHECK(local_fit_ap_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id),
    entity_kind TEXT NOT NULL DEFAULT 'FIT_AP' CHECK(entity_kind='FIT_AP'),
    PRIMARY KEY(source_id,generation_id,local_fit_ap_id),
    UNIQUE(source_id,generation_id,fit_ap_id),
    FOREIGN KEY(source_id,generation_id) REFERENCES source_generations(source_id,generation_id)
) STRICT, WITHOUT ROWID""",
}


def fit_ap_target_schema_present(db):
    """No DDL on read. Older v4 catalogs remain readable without this capability."""
    rows = dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE name IN (?,?)", tuple(_DDL)))
    if not rows:
        return False
    if rows != _DDL:
        raise ValueError("independent FIT-AP target schema is incomplete or incompatible")
    return True


def create_fit_ap_target_schema(db):
    """For the existing fresh-site builder only, never an online migration."""
    for ddl in _DDL.values():
        db.execute(ddl)


@dataclass(frozen=True, slots=True)
class TypedFitApTargetRequest:
    site_id: int
    controller: SourceDeviceKey
    target: SourceDeviceKey
    ac_id: int
    fit_ap_id: int
    address_id: int
    role: str

    def __post_init__(self):
        for value in (self.site_id, self.ac_id, self.fit_ap_id, self.address_id):
            require_id(value)
        if (type(self.controller) is not SourceDeviceKey or type(self.target) is not SourceDeviceKey
                or (self.controller.source_id,self.controller.generation_id)
                != (self.target.source_id,self.target.generation_id)
                or type(self.role) is not str or self.role not in {"PRIMARY","BACKUP"}):
            raise ValueError("typed FIT-AP target requires one source generation and explicit role")
        # Numeric AC/AP and local IDs may coincide: their tables define distinct types.


def read_typed_fit_ap_target(site, request):
    """Resolve under the protected Static lease; result is data, not admission."""
    address, _ = _read_typed_fit_ap_target(site, request)
    return address


def _read_typed_fit_ap_target(site, request, *, include_snapshot=False):
    """Optionally fingerprint the same read transaction as the typed address."""
    if type(request) is not TypedFitApTargetRequest or site.site_id != request.site_id:
        raise PermissionError("typed FIT-AP target site mismatch")
    with site.transaction_guard(), closing(_open_static(site)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [(request.site_id,"static",4)]:
            raise ValueError("typed FIT-AP target requires split Static")
        if not fit_ap_target_schema_present(db):
            raise LookupError("independent FIT-AP address/source binding unavailable")
        source, generation = request.target.source_id, request.target.generation_id
        row = db.execute("""SELECT a.address FROM fit_ap_devices ap
            JOIN devices ac ON ac.device_id=ap.ac_id
            JOIN fit_ap_management_addresses a ON a.fit_ap_id=ap.fit_ap_id
            WHERE ap.fit_ap_id=? AND ap.ac_id=? AND ap.retired=0 AND ac.kind='ac' AND ac.retired=0
            AND a.address_id=? AND a.role=? AND a.entity_kind='FIT_AP'
            AND ?=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)
            AND EXISTS (SELECT 1 FROM source_device_bindings b WHERE b.source_id=?
                AND b.generation_id=? AND b.local_device_id=? AND b.device_id=ac.device_id)
            AND EXISTS (SELECT 1 FROM source_fit_ap_bindings b WHERE b.source_id=?
                AND b.generation_id=? AND b.local_fit_ap_id=? AND b.fit_ap_id=ap.fit_ap_id
                AND b.entity_kind='FIT_AP')""", (
                    request.fit_ap_id, request.ac_id, request.address_id, request.role, generation, source,
                    source, generation, request.controller.local_device_id,
                    source, generation, request.target.local_device_id,
                )).fetchone()
        if row is not None and str(ipaddress.ip_address(row[0])) != row[0]:
            raise ValueError("noncanonical independent FIT-AP management address")
        snapshot_sha256 = None
        if row is not None and include_snapshot:
            from hashlib import sha256

            from netconsole.repositories.v2_integer_foundation import _split_static_bytes

            snapshot_sha256 = sha256(_split_static_bytes(db, request.site_id)).hexdigest()
    if not site.active():
        raise PermissionError("typed FIT-AP target lease ended")
    return (row[0] if row is not None else None), snapshot_sha256
