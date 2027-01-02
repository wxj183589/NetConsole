"""Frozen all-site optical target identity from the V2 Static authority.

This module intentionally captures only Static catalog facts.  A caller may
intersect FIT-AP identities with later Dynamic AC resource evidence, but that
evidence is never part of this snapshot.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.core.v2_static_snapshot_validation import StaticSnapshotPreflight, preflight_static_snapshot
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_static_catalog_export import export_static_catalog

_ADDRESS_ROLES = frozenset({"PRIMARY", "BACKUP"})
_OPTICAL_KINDS = frozenset({"switch", "fit_ap"})
_SCOPE_KIND = "all-site-optical-devices"
_SCOPE_HASH_DOMAIN = b"netconsole-v2-frozen-static-scope-v1:"


@dataclass(frozen=True, slots=True)
class FrozenStaticAddress:
    address_id: str
    role: str
    address: str


@dataclass(frozen=True, slots=True)
class FrozenStaticOpticalTarget:
    device_id: str
    kind: str
    name: str
    organization_id: str | None
    addresses: tuple[FrozenStaticAddress, ...]
    address_state: str
    ac_id: str | None
    ac_name: str | None
    ac_organization_id: str | None
    ac_state: str

    @property
    def ready(self) -> bool:
        return self.address_state == "ready" and self.ac_state in (
            "not_applicable",
            "ready",
        )


@dataclass(frozen=True, slots=True)
class FrozenStaticScopeSnapshot:
    site_id: str
    address_role: str
    static_revision: str
    scope_snapshot_id: str
    targets: tuple[FrozenStaticOpticalTarget, ...]


class FrozenStaticScopeDriftError(ValueError):
    """The exact all-site Static membership or identity changed after capture."""

    def __init__(self, expected_id: str, actual_id: str) -> None:
        super().__init__("frozen Static all-site scope changed")
        self.expected_scope_snapshot_id = expected_id
        self.actual_scope_snapshot_id = actual_id


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _id(value: object) -> str:
    if type(value) is not int or value <= 0:
        raise ValueError("Static snapshot contains an invalid V2 identity")
    return str(value)


def _target_payload(target: FrozenStaticOpticalTarget) -> dict[str, object]:
    return {
        "ac_id": target.ac_id,
        "ac_name": target.ac_name,
        "ac_organization_id": target.ac_organization_id,
        "ac_state": target.ac_state,
        "address_state": target.address_state,
        "addresses": [
            {
                "address": address.address,
                "address_id": address.address_id,
                "role": address.role,
            }
            for address in target.addresses
        ],
        "device_id": target.device_id,
        "kind": target.kind,
        "name": target.name,
        "organization_id": target.organization_id,
    }


def current_snapshot_addresses(snapshot: StaticSnapshotPreflight, *, role: str) -> Iterator[dict[str, object]]:
    """Select the requested active role without removing historical endpoints from Static."""
    closed = {row["address_id"] for row in snapshot.records.get("management_address_periods", ())
              if row["closed_at_ns"] is not None}
    return (row for row in snapshot.records["management_addresses"]
            if row["role"] == role and row["address_id"] not in closed)


def capture_frozen_static_scope(
    site: IntegerSite | _ReadOnlySite,
    *,
    address_role: str = "PRIMARY",
) -> FrozenStaticScopeSnapshot:
    """Capture all active switches and FIT-APs from one canonical Static read.

    Targets without the requested management address or a usable FIT-AP to AC
    relation remain visible with an explicit state.  They are never silently
    removed from the frozen membership.
    """
    if type(site) not in {IntegerSite, _ReadOnlySite}:
        raise TypeError("an integer site or a pinned Catalog read scope is required")
    if address_role not in _ADDRESS_ROLES:
        raise ValueError("address_role must be PRIMARY or BACKUP")

    if isinstance(site, _ReadOnlySite):
        raw = export_static_catalog(site, site_id=site.site_id)
    else:
        raw = site.export_static_snapshot()
    preflight = preflight_static_snapshot(raw, expected_site_id=site.site_id)
    devices = {row["device_id"]: row for row in preflight.records["devices"]}

    addresses_by_device: dict[int, list[FrozenStaticAddress]] = {}
    for row in current_snapshot_addresses(preflight, role=address_role):
        addresses_by_device.setdefault(row["device_id"], []).append(
            FrozenStaticAddress(_id(row["address_id"]), row["role"], row["address"])
        )
    for rows in addresses_by_device.values():
        rows.sort(key=lambda item: (item.address_id, item.address))

    ac_by_fit_ap = {
        row["fit_ap_id"]: row["ac_id"] for row in preflight.records["fit_ap_ac"]
    }
    targets: list[FrozenStaticOpticalTarget] = []
    for device in preflight.records["devices"]:
        if device["kind"] not in _OPTICAL_KINDS or device["retired"]:
            continue
        device_id = device["device_id"]
        addresses = tuple(addresses_by_device.get(device_id, ()))
        address_state = (
            "ready"
            if len(addresses) == 1
            else "missing"
            if not addresses
            else "ambiguous"
        )

        ac_id: str | None = None
        ac_name: str | None = None
        ac_organization_id: str | None = None
        if device["kind"] == "switch":
            ac_state = "not_applicable"
        else:
            associated_ac_id = ac_by_fit_ap.get(device_id)
            if associated_ac_id is None:
                ac_state = "missing"
            else:
                ac = devices[associated_ac_id]
                ac_id = _id(associated_ac_id)
                ac_name = ac["name"]
                ac_organization_id = None if ac["org_id"] is None else _id(ac["org_id"])
                ac_state = "retired" if ac["retired"] else "ready"

        targets.append(
            FrozenStaticOpticalTarget(
                device_id=_id(device_id),
                kind=device["kind"],
                name=device["name"],
                organization_id=None
                if device["org_id"] is None
                else _id(device["org_id"]),
                addresses=addresses,
                address_state=address_state,
                ac_id=ac_id,
                ac_name=ac_name,
                ac_organization_id=ac_organization_id,
                ac_state=ac_state,
            )
        )

    # Static snapshot rows are already canonical, but this explicit sort keeps
    # the public frozen order independent from repository projection details.
    targets.sort(key=lambda item: (item.kind, int(item.device_id)))
    scope_body = {
        "address_role": address_role,
        "kind": _SCOPE_KIND,
        "site_id": _id(preflight.site_id),
        "targets": [_target_payload(target) for target in targets],
        "version": 1,
    }
    scope_snapshot_id = sha256(
        _SCOPE_HASH_DOMAIN + _canonical_json(scope_body)
    ).hexdigest()
    return FrozenStaticScopeSnapshot(
        site_id=_id(preflight.site_id),
        address_role=address_role,
        static_revision=sha256(raw).hexdigest(),
        scope_snapshot_id=scope_snapshot_id,
        targets=tuple(targets),
    )


def revalidate_frozen_static_scope(
    site: IntegerSite | _ReadOnlySite,
    expected: FrozenStaticScopeSnapshot,
) -> FrozenStaticScopeSnapshot:
    """Re-read the same Static scope and reject any membership or identity drift."""
    if type(expected) is not FrozenStaticScopeSnapshot:
        raise TypeError("expected must be a FrozenStaticScopeSnapshot")
    if _id(site.site_id) != expected.site_id:
        raise ValueError("frozen Static scope belongs to a different site")
    actual = capture_frozen_static_scope(site, address_role=expected.address_role)
    if actual.scope_snapshot_id != expected.scope_snapshot_id:
        raise FrozenStaticScopeDriftError(
            expected.scope_snapshot_id, actual.scope_snapshot_id
        )
    return actual


__all__ = [
    "FrozenStaticAddress",
    "FrozenStaticOpticalTarget",
    "FrozenStaticScopeDriftError",
    "FrozenStaticScopeSnapshot",
    "capture_frozen_static_scope",
    "revalidate_frozen_static_scope",
]
