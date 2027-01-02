"""Host-side V2 Static resource pack generation.

This is a wire format for an operator-owned snapshot delta.  It deliberately
contains only integer identities and Static resource fields; it is not the
retired V1 site package format and it never applies an incoming package.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Mapping

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_catalog import CatalogReadScope
from netconsole.repositories.v2_static_catalog_export import export_static_catalog


MAX_PACK_BYTES = 16 * 1024 * 1024
MAX_CHANGES = 50_000
ZERO_DIGEST = "0" * 64
_KIND = "netconsole-v2-static-resource-pack"
_FIELDS = {
    "kind", "schema", "site_id", "source_id", "generation_id",
    "base_revision", "revision", "base_digest", "snapshot_digest", "changes",
}
_CHANGE_FIELDS = {"entity", "local_id", "expected_revision", "op", "fields"}
_ENTITY_FIELDS = {
    "device": frozenset({"name", "kind", "org_id", "retired"}),
    "fit_ap": frozenset({"name", "org_id", "retired", "ac_id"}),
}


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate V2 Static resource pack field")
        result[key] = value
    return result


def _reject_number(value: str) -> None:
    raise ValueError("numeric floating point values are not allowed")


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(snapshot: bytes, *, site_id: int) -> str:
    preflight_static_snapshot(snapshot, expected_site_id=site_id)
    return sha256(snapshot).hexdigest()


class UnsupportedStaticMetadataTransfer(ValueError):
    """Incremental machine resource format cannot carry the new metadata extension."""


def _resource_rows(snapshot: bytes, *, site_id: int) -> dict[tuple[str, int], dict[str, object]]:
    parsed = preflight_static_snapshot(snapshot, expected_site_id=site_id)
    if "fit_ap_controller_transitions" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP controller history; use full Static snapshot")
    if "fit_ap_mac_periods" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP physical MAC evidence; use full Static snapshot")
    if "device_organization_periods" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry device organization periods; use full Static snapshot")
    if "vehicle_operating_stations" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry vehicle operating scope; use full Static snapshot")
    if "fit_ap_point_metadata" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP point metadata; use full Static snapshot")
    if "management_address_periods" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry management address periods; use full Static snapshot")
    if "management_address_role_swaps" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry management address role swaps; use full Static snapshot")
    if "fit_ap_segment_assignment_periods" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP segment periods; use full Static snapshot")
    if "device_replacements" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry device replacements; use full Static snapshot")
    if "unattended_plan_options" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("this Static resource delta cannot represent saved unattended plans; use full Static snapshot")
    if "organization_retirements" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta must not omit organization retirement; use full Static snapshot")
    if "device_metadata" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta does not contain the V2 device metadata extension; use full Static snapshot")
    if "device_engineering_attributes" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta does not contain V2 device engineering attributes; use full Static snapshot")
    if "vehicle_device_address_assignments" in parsed.records:
        raise UnsupportedStaticMetadataTransfer("machine resource delta does not contain vehicle address history; use full Static snapshot")
    devices = {row["device_id"]: row for row in parsed.records.get("devices", ())}
    associations = {row["fit_ap_id"]: row["ac_id"] for row in parsed.records.get("fit_ap_ac", ())}
    resources: dict[tuple[str, int], dict[str, object]] = {}
    for device_id, row in devices.items():
        entity = "fit_ap" if row["kind"] == "fit_ap" else "device"
        fields = {
            "name": row["name"],
            "org_id": row["org_id"],
            "retired": row["retired"],
        }
        if entity == "device":
            fields["kind"] = row["kind"]
        else:
            fields["ac_id"] = associations.get(device_id)
        resources[(entity, device_id)] = fields
    return resources


@dataclass(frozen=True, slots=True)
class StaticResourceChange:
    entity: str
    local_id: int
    expected_revision: int
    operation: str
    fields: Mapping[str, object]

    def __post_init__(self) -> None:
        if self.entity not in _ENTITY_FIELDS:
            raise ValueError("unknown V2 Static resource entity")
        require_id(self.local_id)
        if type(self.expected_revision) is not int or self.expected_revision < 0:
            raise ValueError("invalid Static resource expected revision")
        if self.expected_revision:
            require_id(self.expected_revision)
        if self.operation not in {"upsert", "delete"}:
            raise ValueError("invalid Static resource operation")
        if not isinstance(self.fields, Mapping) or set(self.fields) != (
            set(_ENTITY_FIELDS[self.entity]) if self.operation == "upsert" else set()
        ):
            raise ValueError("Static resource fields do not match the entity")
        if self.operation == "upsert":
            _validate_resource_fields(self.entity, self.fields)


@dataclass(frozen=True, slots=True)
class StaticResourcePack:
    site_id: int
    source_id: int
    generation_id: int
    base_revision: int
    revision: int
    base_digest: str
    snapshot_digest: str
    changes: tuple[StaticResourceChange, ...]

    def __post_init__(self) -> None:
        for value in (self.site_id, self.source_id, self.generation_id, self.revision):
            require_id(value)
        if type(self.base_revision) is not int or self.base_revision < 0:
            raise ValueError("invalid Static resource base revision")
        if self.revision != self.base_revision + 1:
            raise ValueError("Static resource revision must follow its base")
        for name in ("base_digest", "snapshot_digest"):
            value = getattr(self, name)
            if type(value) is not str or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise ValueError("invalid Static resource snapshot digest")
        if type(self.changes) is not tuple or len(self.changes) > MAX_CHANGES:
            raise ValueError("Static resource changes exceed the supported limit")
        keys = [(change.entity, change.local_id) for change in self.changes]
        if keys != sorted(set(keys)):
            raise ValueError("Static resource changes must be uniquely ordered")
        if any(change.expected_revision > self.base_revision for change in self.changes):
            raise ValueError("Static resource change is newer than its base")


def _validate_resource_fields(entity: str, fields: Mapping[str, object]) -> None:
    if type(fields["name"]) is not str or not 1 <= len(fields["name"]) <= 255 or fields["name"] != fields["name"].strip():
        raise ValueError("invalid Static resource name")
    if entity == "device":
        if fields["kind"] not in {"switch", "ac", "mr", "other"}:
            raise ValueError("invalid Static device kind")
    for key in ("org_id", "ac_id"):
        if key in fields and fields[key] is not None:
            require_id(fields[key])
    if type(fields["retired"]) is not bool:
        raise ValueError("invalid Static resource retired flag")


def _wire_change(change: StaticResourceChange) -> dict[str, object]:
    fields = dict(change.fields)
    for key in ("org_id", "ac_id"):
        if key in fields and fields[key] is not None:
            fields[key] = encode_id(fields[key])
    return {
        "entity": change.entity,
        "local_id": encode_id(change.local_id),
        "expected_revision": 0 if change.expected_revision == 0 else encode_id(change.expected_revision),
        "op": change.operation,
        "fields": fields,
    }


def encode_static_resource_pack(pack: StaticResourcePack) -> bytes:
    if type(pack) is not StaticResourcePack:
        raise ValueError("expected a V2 Static resource pack")
    body = {
        "kind": _KIND,
        "schema": 1,
        "site_id": encode_id(pack.site_id),
        "source_id": encode_id(pack.source_id),
        "generation_id": encode_id(pack.generation_id),
        "base_revision": pack.base_revision if pack.base_revision == 0 else encode_id(pack.base_revision),
        "revision": encode_id(pack.revision),
        "base_digest": pack.base_digest,
        "snapshot_digest": pack.snapshot_digest,
        "changes": [_wire_change(change) for change in pack.changes],
    }
    data = _canonical(body)
    if len(data) > MAX_PACK_BYTES:
        raise ValueError("V2 Static resource pack exceeds its byte limit")
    return data


def _decode_digest(value: object, *, allow_zero: bool = False) -> str:
    if type(value) is not str or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("invalid Static resource snapshot digest")
    if not allow_zero and value == ZERO_DIGEST:
        raise ValueError("current Static resource snapshot digest cannot be zero")
    return value


def decode_static_resource_pack(data: bytes) -> StaticResourcePack:
    if type(data) is not bytes or not 0 < len(data) <= MAX_PACK_BYTES:
        raise ValueError("V2 Static resource pack bytes outside the supported limit")
    try:
        body = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_float=_reject_number, parse_constant=_reject_number)
    except (UnicodeDecodeError, UnicodeEncodeError, RecursionError, ValueError) as exc:
        raise ValueError("invalid V2 Static resource pack bytes") from exc
    if (
        type(body) is not dict or body.keys() != _FIELDS or body["kind"] != _KIND
        or type(body["schema"]) is not int or body["schema"] != 1
    ):
        raise ValueError("unrecognized V2 Static resource pack contract")
    if type(body["changes"]) is not list or len(body["changes"]) > MAX_CHANGES:
        raise ValueError("invalid Static resource change list")
    changes: list[StaticResourceChange] = []
    for item in body["changes"]:
        if type(item) is not dict or item.keys() != _CHANGE_FIELDS:
            raise ValueError("invalid Static resource change")
        entity = item["entity"]
        if entity not in _ENTITY_FIELDS or item["op"] not in {"upsert", "delete"} or type(item["fields"]) is not dict:
            raise ValueError("invalid Static resource change operation")
        fields = dict(item["fields"])
        if item["op"] == "upsert":
            if set(fields) != set(_ENTITY_FIELDS[entity]):
                raise ValueError("Static resource fields do not match the entity")
            for key in ("org_id", "ac_id"):
                if key in fields and fields[key] is not None:
                    fields[key] = decode_id(fields[key])
        elif fields:
            raise ValueError("Static resource tombstone must not contain fields")
        changes.append(StaticResourceChange(
            entity, decode_id(item["local_id"]),
            0 if item["expected_revision"] == 0 else decode_id(item["expected_revision"]),
            item["op"], fields,
        ))
    pack = StaticResourcePack(
        decode_id(body["site_id"]), decode_id(body["source_id"]), decode_id(body["generation_id"]),
        0 if body["base_revision"] == 0 else decode_id(body["base_revision"]),
        decode_id(body["revision"]), _decode_digest(body["base_digest"], allow_zero=True),
        _decode_digest(body["snapshot_digest"]), tuple(changes),
    )
    if encode_static_resource_pack(pack) != data:
        raise ValueError("V2 Static resource pack must use canonical bytes")
    return pack


def build_static_resource_pack(
    current_snapshot: bytes,
    *,
    site_id: int,
    source_id: int,
    generation_id: int,
    base_revision: int,
    base_snapshot: bytes | None,
) -> bytes:
    """Build one deterministic full or delta pack from two Static snapshots.

    ``base_snapshot=None`` is only valid for revision one and emits the full
    host resource set. Later calls must provide the exact accepted base bytes;
    the receiver can compare ``base_digest`` before applying the changes.
    """
    site_id, source_id, generation_id = map(require_id, (site_id, source_id, generation_id))
    if type(base_revision) is not int or base_revision < 0:
        raise ValueError("invalid Static resource base revision")
    if (base_revision == 0) != (base_snapshot is None):
        raise ValueError("revision zero requires an absent base snapshot")
    current_digest = _digest(current_snapshot, site_id=site_id)
    current = _resource_rows(current_snapshot, site_id=site_id)
    if base_snapshot is None:
        base_digest = ZERO_DIGEST
        previous: dict[tuple[str, int], dict[str, object]] = {}
    else:
        base_digest = _digest(base_snapshot, site_id=site_id)
        previous = _resource_rows(base_snapshot, site_id=site_id)
    changes: list[StaticResourceChange] = []
    for key in sorted(set(previous) | set(current)):
        old, new = previous.get(key), current.get(key)
        if old == new:
            continue
        entity, local_id = key
        changes.append(StaticResourceChange(
            entity, local_id, 0 if old is None else base_revision,
            "delete" if new is None else "upsert", {} if new is None else new,
        ))
    return encode_static_resource_pack(StaticResourcePack(
        site_id, source_id, generation_id, base_revision, base_revision + 1,
        base_digest, current_digest, tuple(changes),
    ))


def export_static_resource_pack(
    scope: CatalogReadScope,
    *,
    site_id: int,
    source_id: int,
    generation_id: int,
    base_revision: int,
    base_snapshot: bytes | None,
) -> bytes:
    """Export the current authorized host Static catalog, then make its delta."""
    current = export_static_catalog(scope, site_id=site_id)
    return build_static_resource_pack(
        current, site_id=site_id, source_id=source_id, generation_id=generation_id,
        base_revision=base_revision, base_snapshot=base_snapshot,
    )


__all__ = [
    "MAX_PACK_BYTES", "MAX_CHANGES", "StaticResourceChange", "StaticResourcePack",
    "build_static_resource_pack", "decode_static_resource_pack",
    "encode_static_resource_pack", "export_static_resource_pack",
]
