"""Resolve one explicitly scoped FIT-AP target in protected Static."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


@dataclass(frozen=True, slots=True)
class IntegerFitApRequest:
    """An exact AC/FIT-AP pair and address, not keys inferred from CLI text."""

    site_id: int
    controller: SourceDeviceKey
    target: SourceDeviceKey
    ac_id: int
    fit_ap_id: int
    address_id: int
    role: str

    def __post_init__(self) -> None:
        for value in (self.site_id, self.ac_id, self.fit_ap_id, self.address_id):
            require_id(value)
        if (
            type(self.controller) is not SourceDeviceKey or type(self.target) is not SourceDeviceKey
            or (self.controller.source_id, self.controller.generation_id)
            != (self.target.source_id, self.target.generation_id)
            or self.controller.local_device_id == self.target.local_device_id
            or self.ac_id == self.fit_ap_id
            or type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}
        ):
            raise ValueError("FIT-AP requires distinct integer AC/AP identities in one source generation and explicit role")


def _read_current_fit_ap_address(site: _ReadOnlySite, request: IntegerFitApRequest) -> str | None:
    if type(site) is not _ReadOnlySite or not site.active() or site.site_id != request.site_id:
        raise PermissionError("FIT-AP Static scope is not active for this site")
    if site.site_schema == FIT_AP_SPLIT_SITE_VERSION:
        raise PermissionError("Split Static requires an independent FIT-AP target binding")
    source_id, generation_id = request.target.source_id, request.target.generation_id
    # A single statement observes the parent, both bindings and the address in
    # the same Static snapshot. A historical binding must not admit a new run.
    with site.transaction_guard(), closing(site._open("static")) as db, closing(db.execute(
        f"""SELECT a.address
           FROM fit_ap_ac AS relation
           JOIN devices AS ap ON ap.device_id=relation.fit_ap_id
           JOIN devices AS ac ON ac.device_id=relation.ac_id
           JOIN management_addresses AS a ON a.device_id=ap.device_id
           WHERE ap.device_id=? AND ap.kind='fit_ap' AND ap.retired=0
             AND ac.device_id=? AND ac.kind='ac' AND ac.retired=0
             AND a.address_id=? AND a.role=? {active_management_address_filter(db)}
             AND ?=(SELECT max(generation_id) FROM source_generations JOIN sources USING(source_id)
                    WHERE source_id=?)
             AND EXISTS (SELECT 1 FROM source_device_bindings
                 WHERE source_id=? AND generation_id=? AND local_device_id=? AND device_id=ac.device_id)
             AND EXISTS (SELECT 1 FROM source_device_bindings
                 WHERE source_id=? AND generation_id=? AND local_device_id=? AND device_id=ap.device_id)""",
        (
            request.fit_ap_id, request.ac_id, request.address_id, request.role,
            generation_id, source_id, source_id, generation_id, request.controller.local_device_id,
            source_id, generation_id, request.target.local_device_id,
        ),
    )) as cursor:
        row = cursor.fetchone()
    return row[0] if row is not None else None
