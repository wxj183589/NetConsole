"""Deterministic TEST-planning semantics for host foundation-data exchange.

No files, database or default product route are changed. Raw observations use
their separate source/sequence contract and are not members of a foundation map.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from netconsole.core.v2_identity_contract import DeviceKey, _hash, _num, _token, _uuid, immutable_metadata_digest

Scalar = str | int | bool | None


def _field_items(fields: tuple[tuple[str, Scalar], ...]) -> None:
    if type(fields) is not tuple or len(fields) > 128:
        raise ValueError("expected a bounded ordered tuple of fields")
    previous = ""
    for entry in fields:
        if type(entry) is not tuple or len(entry) != 2:
            raise ValueError("invalid field entry")
        key, value = entry
        _token(key)
        if key <= previous or (type(value) is str and len(value) > 4096):
            raise ValueError("fields must be unique, sorted and bounded")
        previous = key
    immutable_metadata_digest(dict(fields))


@dataclass(frozen=True, slots=True)
class FoundationEntity:
    key: DeviceKey
    owner_id: str
    fields: tuple[tuple[str, Scalar], ...]
    retired: bool = False

    def __post_init__(self) -> None:
        if type(self.key) is not DeviceKey or type(self.retired) is not bool:
            raise ValueError("typed key and retired marker required")
        _uuid(self.owner_id)
        _field_items(self.fields)


@dataclass(frozen=True, slots=True)
class HostChange:
    key: DeviceKey
    owner_id: str
    old_revision: int
    new_revision: int
    # None plus no tombstone means omission, not removal.
    authoritative: FoundationEntity | None = None
    tombstone: bool = False

    def __post_init__(self) -> None:
        if type(self.key) is not DeviceKey or type(self.tombstone) is not bool:
            raise ValueError("typed key and tombstone flag required")
        _uuid(self.owner_id)
        _num(self.old_revision, 0)
        _num(self.new_revision)
        if self.old_revision >= self.new_revision:
            raise ValueError("revision must advance")
        if self.authoritative is not None and (
            type(self.authoritative) is not FoundationEntity
            or self.authoritative.key != self.key
            or self.authoritative.owner_id != self.owner_id
            or self.authoritative.retired
            or self.tombstone
        ):
            raise ValueError("host payload conflicts with its authority or action")


class Decision(Enum):
    APPLY = "APPLY"
    UNCHANGED = "UNCHANGED"
    CONFLICT = "CONFLICT"


@dataclass(frozen=True, slots=True)
class FoundationPreview:
    status: Decision
    result: FoundationEntity | None
    conflicts: tuple[str, ...] = ()


_ABSENT = object()


def _same(a: object, b: object) -> bool:
    # True and 1 must not compare equal on the wire.
    return type(a) is type(b) and a == b


def _verify_entity(
    expected_site: str, key: DeviceKey, entity: FoundationEntity | None
) -> None:
    if entity is not None and (
        type(entity) is not FoundationEntity
        or entity.key.site_id != expected_site or entity.key != key
    ):
        raise ValueError("wrong site or wrong entity key")


def preview_host_change(
    *,
    expected_site: str,
    expected_authority: str,
    accepted_revision: int,
    base: FoundationEntity | None,
    current: FoundationEntity | None,
    incoming: HostChange,
) -> FoundationPreview:
    """Preview one authority change against an explicitly selected base revision.

    Maintaining a verified package/epoch pin before advancing revision, and
    atomically publishing the resulting plan, belong to the import layer.
    """
    _uuid(expected_site)
    _uuid(expected_authority)
    _num(accepted_revision, 0)
    if (
        type(incoming) is not HostChange
        or incoming.key.site_id != expected_site or incoming.owner_id != expected_authority
        or incoming.old_revision != accepted_revision
    ):
        raise ValueError("host change has wrong site, authority or base revision")
    _verify_entity(expected_site, incoming.key, base)
    _verify_entity(expected_site, incoming.key, current)
    if incoming.authoritative is None and not incoming.tombstone:
        return FoundationPreview(Decision.UNCHANGED, current)
    if base is not None and base.owner_id != expected_authority:
        raise ValueError("base snapshot is not owned by expected authority")
    if current is not None and current.owner_id != expected_authority:
        return FoundationPreview(Decision.CONFLICT, current, ("authority_collision",))
    if incoming.tombstone:
        if base is None:
            return FoundationPreview(Decision.CONFLICT, current, ("tombstone_without_base",))
        if current is None or current.retired:
            return FoundationPreview(Decision.UNCHANGED, current)
        if immutable_metadata_digest(dict(current.fields)) != immutable_metadata_digest(dict(base.fields)):
            return FoundationPreview(Decision.CONFLICT, current, ("tombstone_local_change",))
        retired = FoundationEntity(current.key, current.owner_id, current.fields, True)
        return FoundationPreview(Decision.APPLY, retired)
    host = incoming.authoritative
    assert host is not None
    if current is None:
        return FoundationPreview(Decision.APPLY, host)
    if current.retired:
        return FoundationPreview(Decision.CONFLICT, current, ("resurrection_requires_review",))
    if base is None:
        identical = immutable_metadata_digest(dict(host.fields)) == immutable_metadata_digest(dict(current.fields))
        return FoundationPreview(Decision.UNCHANGED if identical else Decision.CONFLICT,
                                 current, () if identical else ("entity_collision",))
    original, local, remote = map(dict, (base.fields, current.fields, host.fields))
    result = dict(local)
    conflicting = []
    # An omitted field isn't a deletion either; clear a value with explicit null.
    for field, value in remote.items():
        old = original.get(field, _ABSENT)
        now = local.get(field, _ABSENT)
        if _same(value, old) or _same(value, now):
            continue
        if not _same(now, old):
            conflicting.append(field)
        else:
            result[field] = value
    merged = FoundationEntity(host.key, host.owner_id, tuple(sorted(result.items())))
    if conflicting:
        # Hold the entire entity; a group commit must not apply clean fields
        # before a conflict is resolved and a verified plan is published.
        return FoundationPreview(Decision.CONFLICT, current, tuple(sorted(conflicting)))
    unchanged = immutable_metadata_digest(dict(merged.fields)) == immutable_metadata_digest(dict(current.fields))
    return FoundationPreview(Decision.UNCHANGED if unchanged else Decision.APPLY, merged)


@dataclass(frozen=True, slots=True)
class FoundationManifest:
    site_id: str
    issuer_id: str
    old_revision: int
    new_revision: int
    changes: tuple[HostChange, ...]

    def __post_init__(self) -> None:
        _uuid(self.site_id)
        _uuid(self.issuer_id)
        _num(self.old_revision, 0)
        _num(self.new_revision)
        if self.new_revision <= self.old_revision or type(self.changes) is not tuple or len(self.changes) > 256:
            raise ValueError("invalid foundation revision or unbounded changes")
        before = ""
        for c in self.changes:
            if (
                type(c) is not HostChange or c.owner_id != self.issuer_id or c.key.site_id != self.site_id
                or (c.old_revision, c.new_revision) != (self.old_revision, self.new_revision)
                or c.key.device_id <= before
            ):
                raise ValueError("foundation changes must be unique, ordered and match the manifest")
            before = c.key.device_id


def foundation_manifest_sha256(manifest: FoundationManifest) -> str:
    """Domain-tagged complete manifest pin; use independently trusted SHA."""
    import json
    from hashlib import sha256

    if type(manifest) is not FoundationManifest:
        raise ValueError("typed foundation manifest required")
    rows = [
        [c.key.device_id, c.tombstone, dict(c.authoritative.fields) if c.authoritative is not None else None]
        for c in manifest.changes
    ]
    body = [1, manifest.site_id, manifest.issuer_id, manifest.old_revision, manifest.new_revision, rows]
    return sha256(
        b"netconsole:v2:foundation-manifest:v1\0"
        + json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class FoundationReceipt:
    site_id: str
    issuer_id: str
    revision: int
    manifest_sha256: str

    def __post_init__(self) -> None:
        _uuid(self.site_id)
        _uuid(self.issuer_id)
        _num(self.revision)
        _hash(self.manifest_sha256)


@dataclass(frozen=True, slots=True)
class ManifestPreview:
    results: tuple[tuple[DeviceKey, FoundationPreview], ...]
    identical_replay: bool
    candidate_receipt: FoundationReceipt | None


def preview_foundation_manifest(
    manifest: FoundationManifest,
    *,
    expected_site: str,
    expected_authority: str,
    expected_sha256: str,
    accepted_revision: int,
    latest_receipt: FoundationReceipt | None,
    baseline: dict[DeviceKey, FoundationEntity],
    current: dict[DeviceKey, FoundationEntity],
) -> ManifestPreview:
    """Hold the whole import on conflict; never implicitly release a receipt."""
    _uuid(expected_site)
    _uuid(expected_authority)
    _hash(expected_sha256)
    _num(accepted_revision, 0)
    if type(manifest) is not FoundationManifest or (manifest.site_id, manifest.issuer_id) != (
        expected_site, expected_authority
    ):
        raise ValueError("wrong foundation site or authority")
    incoming_sha = foundation_manifest_sha256(manifest)
    if incoming_sha != expected_sha256:
        raise ValueError("independent foundation manifest mismatch")
    if latest_receipt is not None and (
        type(latest_receipt) is not FoundationReceipt
        or (latest_receipt.site_id, latest_receipt.issuer_id, latest_receipt.revision) !=
        (expected_site, expected_authority, accepted_revision)
    ):
        raise ValueError("latest receipt does not match the selected scope or revision")
    if manifest.new_revision == accepted_revision:
        if latest_receipt is None or latest_receipt.manifest_sha256 != incoming_sha:
            raise ValueError("same revision contains conflicting foundation evidence")
        return ManifestPreview((), True, None)
    if manifest.old_revision != accepted_revision:
        raise ValueError("foundation revision chain is stale or incomplete")
    results = tuple(
        (
            c.key,
            preview_host_change(expected_site=expected_site, expected_authority=expected_authority,
                                accepted_revision=accepted_revision, base=baseline.get(c.key),
                                current=current.get(c.key), incoming=c),
        )
        for c in manifest.changes
    )
    if any(v.status is Decision.CONFLICT for _, v in results):
        return ManifestPreview(results, False, None)
    return ManifestPreview(results, False, FoundationReceipt(
        expected_site, expected_authority, manifest.new_revision, incoming_sha,
    ))
