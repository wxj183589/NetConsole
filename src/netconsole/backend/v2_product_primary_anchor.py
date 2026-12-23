"""Protected forward evidence linking primary Static generations.

An additive site's own READY marker and receipt retain their original anchor.
A new primary generation is accepted only through an exact, independently
pinned chain of successfully published primary metadata successors. No secondary
file, database, identity, or enrollment is rewritten.
"""
from contextlib import ExitStack
from dataclasses import dataclass
import json

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex, _protected_profile, read_approved_catalog_receipt,
)

_MAX_CHAIN = 256
_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class VerifiedPrimaryAnchor:
    primary_site_id: int
    root_volume_id: str
    root_file_id: str
    original_marker_sha256: str
    current_marker_sha256: str
    current_static_sha256: str

    def matches(self, receipt):
        return (
            receipt.primary_site_id == self.primary_site_id
            and receipt.root_volume_id == self.root_volume_id
            and receipt.root_file_id == self.root_file_id
            and receipt.primary_ready_marker_sha256 == self.original_marker_sha256
            and _hex(self.current_marker_sha256, 64) and _hex(self.current_static_sha256, 64)
        )


def enrollment_for_receipt(receipt, *, verified_primary_anchor=None):
    if verified_primary_anchor is not None and (
        type(verified_primary_anchor) is not VerifiedPrimaryAnchor or not verified_primary_anchor.matches(receipt)
    ):
        raise PermissionError("verified primary successor belongs to another additive enrollment")
    return TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256,
        receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        receipt.primary_site_id, receipt.primary_ready_marker_sha256,
        approved_primary_current_marker_sha256=(
            verified_primary_anchor.current_marker_sha256 if verified_primary_anchor is not None else None
        ),
    )


def _wire(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _path(selection, digest):
    if not _hex(digest, 64):
        raise ValueError("primary successor digest invalid")
    return selection.location.directory / f"primary-static-successor-{digest}.json"


def _scope(selection, receipt):
    if (type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
            or selection.additive or receipt.primary_site_id is not None or selection.site_id != receipt.site_id):
        raise PermissionError("primary successor requires independently selected primary enrollment")
    return {
        "kind": "netconsole-v2-primary-static-successor", "schema": 1,
        "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
        "root_file_id": receipt.root_file_id, "control_volume_id": selection.location.volume_id,
        "control_file_id": selection.location.file_id,
    }


def _read_receipt(selection, receipt):
    if read_approved_catalog_receipt(
        selection.location, expected_site_id=receipt.site_id,
        expected_site_schema=receipt.site_schema,
    ) != receipt:
        raise PermissionError("primary successor current receipt changed")


def _read_edge(control, selection, marker_digest, expected, *, read_hold):
    handle, file_id = _pin_raw_object(control, _path(selection, marker_digest), read_hold)
    if file_id in {control.file_id, expected["root_file_id"]}:
        raise PermissionError("primary successor proof aliases enrolled authority")
    raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
    record = json.loads(raw)
    digest_fields = {"previous_marker_sha256", "previous_static_sha256", "next_marker_sha256", "next_static_sha256"}
    if (type(record) is not dict or record.keys() != expected.keys() | digest_fields
            or _wire(record) != raw or any(record[k] != v for k, v in expected.items())
            or not all(_hex(record[key], 64) for key in digest_fields)
            or record["previous_marker_sha256"] != marker_digest
            or record["next_marker_sha256"] == marker_digest
            or record["next_static_sha256"] == record["previous_static_sha256"]):
        raise PermissionError("primary successor proof invalid")
    return record, file_id


def publish_primary_static_successor(selection, previous, successor):
    """Owner callback after actual native marker, receipt, Static digest readback.

    Caller must still hold the primary's existing exclusive native writer scope.
    CREATE_NEW preserves an interrupted or conflicting proof; exact identical
    replay is harmless. No secondary DATA or CONTROL is touched.
    """
    scope = _scope(selection, previous)
    if (_scope(selection, successor) != scope or previous.site_schema != successor.site_schema
            or previous.root != successor.root
            or previous.ready_marker_sha256 == successor.ready_marker_sha256
            or previous.static_snapshot_sha256 == successor.static_snapshot_sha256
            or not all(_hex(value, 64) for value in (
                previous.ready_marker_sha256, previous.static_snapshot_sha256,
                successor.ready_marker_sha256, successor.static_snapshot_sha256,
            ))):
        raise PermissionError("primary successor generation differs from writer receipt")
    _read_receipt(selection, successor)
    record = dict(scope, previous_marker_sha256=previous.ready_marker_sha256,
                  previous_static_sha256=previous.static_snapshot_sha256,
                  next_marker_sha256=successor.ready_marker_sha256,
                  next_static_sha256=successor.static_snapshot_sha256)
    path = _path(selection, previous.ready_marker_sha256)
    payload = _wire(record)
    with _protected_profile(selection.location.directory) as control, ExitStack() as readers:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("primary successor CONTROL identity changed")
        try:
            old, _ = _read_edge(control, selection, previous.ready_marker_sha256, scope, read_hold=readers)
        except FileNotFoundError:
            with ExitStack() as writer:
                handle, file_id = _create_file(control, path, writer, {control.file_id, previous.root_file_id})
                _write_marker_handle(handle, payload)
            actual, read_id = _read_edge(control, selection, previous.ready_marker_sha256, scope, read_hold=readers)
            if actual != record or read_id != file_id:
                raise PermissionError("primary successor native readback changed")
        else:
            if old != record:
                raise PermissionError("conflicting primary successor proof already exists")
        _read_receipt(selection, successor)


def verify_primary_anchor_successor(primary_selection, primary_receipt, additive_receipt):
    """Resolve the original additive anchor only along exact protected forward proofs."""
    scope = _scope(primary_selection, primary_receipt)
    if (type(additive_receipt) is not ApprovedCatalogReceipt
            or additive_receipt.primary_site_id != primary_receipt.site_id
            or (additive_receipt.root, additive_receipt.root_volume_id, additive_receipt.root_file_id)
            != (primary_receipt.root, primary_receipt.root_volume_id, primary_receipt.root_file_id)
            or not _hex(additive_receipt.primary_ready_marker_sha256, 64)):
        raise PermissionError("additive receipt does not refer to this primary enrollment")
    _read_receipt(primary_selection, primary_receipt)
    original = additive_receipt.primary_ready_marker_sha256
    cursor = original
    previous_static = None
    seen = {cursor}
    ids = set()
    if cursor != primary_receipt.ready_marker_sha256:
        with _protected_profile(primary_selection.location.directory) as control, ExitStack() as held:
            if (control.volume_id, control.file_id) != (primary_selection.location.volume_id, primary_selection.location.file_id):
                raise PermissionError("primary successor CONTROL identity changed")
            for _ in range(_MAX_CHAIN):
                edge, identity = _read_edge(control, primary_selection, cursor, scope, read_hold=held)
                if identity in ids or (previous_static is not None and edge["previous_static_sha256"] != previous_static):
                    raise PermissionError("primary successor chain is discontinuous or aliased")
                ids.add(identity)
                cursor, previous_static = edge["next_marker_sha256"], edge["next_static_sha256"]
                if cursor in seen:
                    raise PermissionError("primary successor chain contains a cycle")
                seen.add(cursor)
                if cursor == primary_receipt.ready_marker_sha256:
                    if previous_static != primary_receipt.static_snapshot_sha256:
                        raise PermissionError("primary successor final snapshot differs from receipt")
                    break
            else:
                raise PermissionError("primary successor chain exceeds bounded history")
            _read_receipt(primary_selection, primary_receipt)
    return VerifiedPrimaryAnchor(
        primary_receipt.site_id, primary_receipt.root_volume_id, primary_receipt.root_file_id,
        original, primary_receipt.ready_marker_sha256, primary_receipt.static_snapshot_sha256,
    )


def primary_dependent_ids(root, primary_site_id):
    """Bounded root namespace for the existing writer's exclusive marker gate."""
    import re
    found = set()
    for child in root.iterdir():
        if re.fullmatch(r"\.[1-9][0-9]*\.netconsole-v2-persistent-.+", child.name):
            raise PermissionError("unfinished additive publication prevents primary metadata mutation")
        if child.name.isdecimal() and child.name != str(primary_site_id):
            if re.fullmatch("[1-9][0-9]{0,18}", child.name) is None or not child.is_dir() or child.is_symlink():
                raise PermissionError("unconfirmed dependent site path")
            found.add(int(child.name))
            if len(found) > 8:
                raise PermissionError("dependent roster exceeds bounded selected-site inventory")
    return frozenset(found)


def validate_primary_dependents(primary_selection, primary_receipt):
    """Authorize only known roster dependents before changing primary metadata.

    Caller compares this exact ID set under its exclusive native primary
    marker writer. Any new/unregistered/partially staged site blocks the edit.
    The additive marker and receipt remain immutable; only the primary can
    publish a new forward generation edge.
    """
    from netconsole.repositories.v2_persistent_catalog import _ready_marker, _MAX_MARKER, _ADDITIVE_MARKER
    from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_roster
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    ids = primary_dependent_ids(primary_receipt.root, primary_receipt.site_id)
    if not ids:
        return ids
    roster = read_fixed_catalog_roster(primary_selection.location.directory.parent, primary_receipt.site_id)
    if ids != frozenset(roster):
        raise PermissionError("primary dependent site differs from protected roster")
    _read_receipt(primary_selection, primary_receipt)
    with pin_persistent_windows_root(primary_receipt.root) as root, ExitStack() as held:
        if (root.volume_id, root.file_id) != (primary_receipt.root_volume_id, primary_receipt.root_file_id):
            raise PermissionError("primary dependent root changed")
        primary_marker, primary_id = _pin_raw_object(root, primary_receipt.root / ".netconsole-v2-persistent", held)
        primary_enrollment = enrollment_for_receipt(primary_receipt)
        _ready_marker(primary_enrollment, root.api.read_snapshot(
            primary_marker, root.api.snapshot_length(primary_marker, _MAX_MARKER),
        ), root.volume_id, root.file_id)
        native_ids = {root.file_id, primary_id}
        for site_id in sorted(ids):
            receipt = read_approved_catalog_receipt(
                roster[site_id], expected_site_id=site_id,
                expected_site_schema=primary_receipt.site_schema, additive=True,
            )
            proof = verify_primary_anchor_successor(primary_selection, primary_receipt, receipt)
            enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=proof)
            directory = receipt.root / str(site_id)
            _, directory_id = _pin_raw_object(root, directory, held, directory=True)
            marker, marker_id = _pin_raw_object(root, directory / _ADDITIVE_MARKER, held)
            ready, ready_id = _pin_raw_object(root, directory / "ready", held)
            if len({directory_id, marker_id, ready_id}) != 3 or native_ids & {directory_id, marker_id, ready_id}:
                raise PermissionError("dependent site aliases another native identity")
            native_ids.update((directory_id, marker_id, ready_id))
            if root.api.snapshot_length(ready, 0) != 0:
                raise PermissionError("dependent site ready marker changed")
            _ready_marker(enrollment, root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)),
                          root.volume_id, root.file_id)
        if primary_dependent_ids(primary_receipt.root, primary_receipt.site_id) != ids:
            raise PermissionError("primary dependent namespace changed during preflight")
        _read_receipt(primary_selection, primary_receipt)
    return ids
