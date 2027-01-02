"""Closed, canonical wire format for an independently pinned foundation preview.

This is not a raw collection Bundle, does not access the filesystem, and does
not publish, import or advance the accepted revision by itself.
"""

from __future__ import annotations

import json
from hashlib import sha256

from netconsole.core.v2_basic_exchange import (
    FoundationEntity,
    FoundationManifest,
    FoundationReceipt,
    HostChange,
    ManifestPreview,
    foundation_manifest_sha256,
    preview_foundation_manifest,
)
from netconsole.core.v2_identity_contract import DeviceKey, _hash, _uuid

_MAX_PACKAGE = 2 * 1024 * 1024


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def build_foundation_package(manifest: FoundationManifest) -> bytes:
    pin = foundation_manifest_sha256(manifest)
    package = {
        "kind": "netconsole-v2-foundation",
        "schema": 1,
        "site_id": manifest.site_id,
        "issuer_id": manifest.issuer_id,
        "base_revision": manifest.old_revision,
        "new_revision": manifest.new_revision,
        "manifest_sha256": pin,
        "entities": [
            {"device_id": c.key.device_id, "tombstone": c.tombstone,
             "fields": None if c.authoritative is None else dict(c.authoritative.fields)}
            for c in manifest.changes
        ],
    }
    raw = _json(package)
    if len(raw) > _MAX_PACKAGE:
        raise ValueError("foundation package is too large")
    return raw


def _pairs(items):
    parsed = {}
    for key, val in items:
        if key in parsed:
            raise ValueError("duplicate JSON key")
        parsed[key] = val
    return parsed


def _deny_float(value: str):
    raise ValueError("non-integer number in foundation package")


def read_foundation_package(
    raw: bytes, *, expected_wire_sha256: str, site_id: str, issuer_id: str,
) -> FoundationManifest:
    _hash(expected_wire_sha256)
    _uuid(site_id)
    _uuid(issuer_id)
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_PACKAGE:
        raise ValueError("bad foundation package size")
    if sha256(raw).hexdigest() != expected_wire_sha256:
        raise ValueError("foundation package SHA-256 mismatch")
    try:
        root = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_float=_deny_float, parse_constant=_deny_float)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError("invalid foundation package JSON") from exc
    expected_fields = {"kind", "schema", "site_id", "issuer_id", "base_revision", "new_revision",
                       "manifest_sha256", "entities"}
    if (type(root) is not dict or set(root) != expected_fields or root["kind"] != "netconsole-v2-foundation"
            or type(root["schema"]) is not int or root["schema"] != 1 or (root["site_id"], root["issuer_id"])
            != (site_id, issuer_id) or type(root["entities"]) is not list or len(root["entities"]) > 256):
        raise ValueError("invalid foundation schema, site, issuer or member count")
    changes = []
    for row in root["entities"]:
        if type(row) is not dict or set(row) != {"device_id", "fields", "tombstone"}:
            raise ValueError("invalid foundation member")
        key = DeviceKey(site_id, row["device_id"])
        fields = row["fields"]
        if fields is not None and type(fields) is not dict:
            raise ValueError("foundation fields must be an object")
        entity = FoundationEntity(key, issuer_id, tuple(sorted(fields.items()))) if fields is not None else None
        changes.append(HostChange(key, issuer_id, root["base_revision"], root["new_revision"], entity, row["tombstone"]))
    manifest = FoundationManifest(site_id, issuer_id, root["base_revision"], root["new_revision"], tuple(changes))
    if foundation_manifest_sha256(manifest) != root["manifest_sha256"]:
        raise ValueError("foundation semantic manifest SHA-256 mismatch")
    if build_foundation_package(manifest) != raw:
        raise ValueError("noncanonical foundation package")
    return manifest


def preview_foundation_package(
    raw: bytes, *, expected_wire_sha256: str, site_id: str, issuer_id: str, accepted_revision: int,
    latest_receipt: FoundationReceipt | None, baseline: dict[DeviceKey, FoundationEntity],
    current: dict[DeviceKey, FoundationEntity],
) -> ManifestPreview:
    manifest = read_foundation_package(raw, expected_wire_sha256=expected_wire_sha256,
                                       site_id=site_id, issuer_id=issuer_id)
    return preview_foundation_manifest(
        manifest, expected_site=site_id, expected_authority=issuer_id,
        expected_sha256=foundation_manifest_sha256(manifest), accepted_revision=accepted_revision,
        latest_receipt=latest_receipt, baseline=baseline, current=current,
    )
