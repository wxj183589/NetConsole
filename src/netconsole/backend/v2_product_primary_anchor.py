"""Protected forward evidence linking selected-site Static generations.

An additive site's own READY marker and receipt retain their original anchor.
A new primary generation is accepted only through an exact, independently
pinned chain of successfully published primary metadata successors. No secondary
file, database, identity, or enrollment is rewritten.
"""
from contextlib import ExitStack, contextmanager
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
        site_schema=receipt.site_schema,
    )


def _wire(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _path(selection, digest):
    if not _hex(digest, 64):
        raise ValueError("Static successor digest invalid")
    prefix = "additive" if selection.additive else "primary"
    return selection.location.directory / f"{prefix}-static-successor-{digest}.json"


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


def _static_successor_scope(selection, receipt):
    if type(selection) is ApprovedCatalogSelection and selection.additive:
        if (type(receipt) is not ApprovedCatalogReceipt or selection.site_id != receipt.site_id
                or receipt.primary_site_id is None or receipt.primary_site_id == receipt.site_id
                or not _hex(receipt.primary_ready_marker_sha256, 64)):
            raise PermissionError("additive successor requires independently selected enrollment")
        return {
            "kind": "netconsole-v2-additive-static-successor", "schema": 1,
            "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
            "root_file_id": receipt.root_file_id, "control_volume_id": selection.location.volume_id,
            "control_file_id": selection.location.file_id, "primary_site_id": str(receipt.primary_site_id),
            "primary_ready_marker_sha256": receipt.primary_ready_marker_sha256,
        }
    return _scope(selection, receipt)


def _read_receipt(selection, receipt):
    if read_approved_catalog_receipt(
        selection.location, expected_site_id=receipt.site_id,
        expected_site_schema=receipt.site_schema, additive=selection.additive,
    ) != receipt:
        raise PermissionError("Static successor current receipt changed")


def _read_edge(control, selection, marker_digest, expected, *, read_hold):
    handle, file_id = _pin_raw_object(control, _path(selection, marker_digest), read_hold)
    if file_id in {control.file_id, expected["root_file_id"]}:
        raise PermissionError("Static successor proof aliases enrolled authority")
    raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
    record = json.loads(raw)
    digest_fields = {"previous_marker_sha256", "previous_static_sha256", "next_marker_sha256", "next_static_sha256"}
    if (type(record) is not dict or record.keys() != expected.keys() | digest_fields
            or _wire(record) != raw or any(record[k] != v for k, v in expected.items())
            or not all(_hex(record[key], 64) for key in digest_fields)
            or record["previous_marker_sha256"] != marker_digest
            or record["next_marker_sha256"] == marker_digest
            or record["next_static_sha256"] == record["previous_static_sha256"]):
        raise PermissionError("Static successor proof invalid")
    return record, file_id


def publish_site_static_successor(selection, previous, successor, *, atomic=False):
    """Owner callback after actual native marker, receipt, Static digest readback.

    Caller must still hold the selected site's exclusive native writer scope.
    CREATE_NEW preserves an interrupted or conflicting proof; exact identical
    replay is harmless.
    """
    scope = _static_successor_scope(selection, previous)
    if (_static_successor_scope(selection, successor) != scope or previous.site_schema != successor.site_schema
            or previous.root != successor.root
            or previous.ready_marker_sha256 == successor.ready_marker_sha256
            or previous.static_snapshot_sha256 == successor.static_snapshot_sha256
            or not all(_hex(value, 64) for value in (
                previous.ready_marker_sha256, previous.static_snapshot_sha256,
                successor.ready_marker_sha256, successor.static_snapshot_sha256,
            ))):
        raise PermissionError("Static successor generation differs from writer receipt")
    _read_receipt(selection, successor)
    record = dict(scope, previous_marker_sha256=previous.ready_marker_sha256,
                  previous_static_sha256=previous.static_snapshot_sha256,
                  next_marker_sha256=successor.ready_marker_sha256,
                  next_static_sha256=successor.static_snapshot_sha256)
    path = _path(selection, previous.ready_marker_sha256)
    payload = _wire(record)
    with _protected_profile(selection.location.directory) as control, ExitStack() as readers:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("Static successor CONTROL identity changed")
        try:
            old, _ = _read_edge(control, selection, previous.ready_marker_sha256, scope, read_hold=readers)
        except FileNotFoundError:
            forbidden = {control.file_id, previous.root_file_id}
            if atomic:
                from netconsole.backend.v2_product_static_publication import publish_control_record

                file_id = publish_control_record(control, path, payload, forbidden)
            else:
                with ExitStack() as writer:
                    handle, file_id = _create_file(control, path, writer, forbidden)
                    _write_marker_handle(handle, payload)
            actual, read_id = _read_edge(control, selection, previous.ready_marker_sha256, scope, read_hold=readers)
            if actual != record or read_id != file_id:
                raise PermissionError("Static successor native readback changed")
        else:
            if old != record:
                raise PermissionError("conflicting Static successor proof already exists")
        _read_receipt(selection, successor)


def verify_primary_anchor_successor(primary_selection, primary_receipt, additive_receipt):
    """Resolve the original additive anchor only along exact protected forward proofs."""
    return _verify_primary_anchor_successor(primary_selection, primary_receipt, additive_receipt)


def _verify_primary_anchor_successor(primary_selection, primary_receipt, additive_receipt, *, check_live_receipt=True):
    scope = _scope(primary_selection, primary_receipt)
    if (type(additive_receipt) is not ApprovedCatalogReceipt
            or additive_receipt.primary_site_id != primary_receipt.site_id
            or (additive_receipt.root, additive_receipt.root_volume_id, additive_receipt.root_file_id)
            != (primary_receipt.root, primary_receipt.root_volume_id, primary_receipt.root_file_id)
            or not _hex(additive_receipt.primary_ready_marker_sha256, 64)):
        raise PermissionError("additive receipt does not refer to this primary enrollment")
    original = additive_receipt.primary_ready_marker_sha256
    _verify_static_chain(primary_selection, primary_receipt, original, None, scope, check_live_receipt=check_live_receipt)
    return VerifiedPrimaryAnchor(
        primary_receipt.site_id, primary_receipt.root_volume_id, primary_receipt.root_file_id,
        original, primary_receipt.ready_marker_sha256, primary_receipt.static_snapshot_sha256,
    )


def verify_site_static_ancestor(selection, receipt, marker_sha256, static_sha256):
    """Confirm a retained selected-site generation against the current receipt.

    Older protected proofs retain the READY digest alone. The first protected
    edge supplies the matching Static digest for those proofs.
    """
    scope = _static_successor_scope(selection, receipt)
    if not _hex(marker_sha256, 64) or (static_sha256 is not None and not _hex(static_sha256, 64)):
        raise PermissionError("Static ancestor generation differs from retained proof")
    _verify_static_chain(selection, receipt, marker_sha256, static_sha256, scope)


def _verify_static_chain(selection, receipt, cursor, previous_static, scope, *, check_live_receipt=True):
    if check_live_receipt:
        _read_receipt(selection, receipt)
    if cursor == receipt.ready_marker_sha256:
        if previous_static is not None and previous_static != receipt.static_snapshot_sha256:
            raise PermissionError("Static ancestor snapshot differs from receipt")
        return
    seen = {cursor}
    ids = set()
    with _protected_profile(selection.location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("Static successor CONTROL identity changed")
        for _ in range(_MAX_CHAIN):
            edge, identity = _read_edge(control, selection, cursor, scope, read_hold=held)
            if identity in ids or (previous_static is not None and edge["previous_static_sha256"] != previous_static):
                raise PermissionError("Static successor chain is discontinuous or aliased")
            ids.add(identity)
            cursor, previous_static = edge["next_marker_sha256"], edge["next_static_sha256"]
            if cursor in seen:
                raise PermissionError("Static successor chain contains a cycle")
            seen.add(cursor)
            if cursor == receipt.ready_marker_sha256:
                if previous_static != receipt.static_snapshot_sha256:
                    raise PermissionError("Static successor final snapshot differs from receipt")
                if check_live_receipt:
                    _read_receipt(selection, receipt)
                return
        raise PermissionError("Static successor chain exceeds bounded history")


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
    """Read-only readiness check; writer must use held variant below."""
    with hold_primary_dependents(primary_selection, primary_receipt) as ids:
        return ids


@contextmanager
def hold_primary_dependents(primary_selection, primary_receipt, *, pending_replacement_marker=None):
    """Retain roster, each additive receipt/directory/READY native pin through write.

    Primary READY and primary receipt read pins are deliberately *not* retained
    across yield. The existing writer needs exclusive primary handles to
    publish the next generation. Secondary objects remain no-delete/read-only
    pinned until publication and the caller compares the numeric site set
    under the exclusive primary marker writer.
    """
    from netconsole.repositories.v2_persistent_catalog import _ready_marker, _MAX_MARKER, _ADDITIVE_MARKER
    from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_roster
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    _scope(primary_selection, primary_receipt)
    ids = primary_dependent_ids(primary_receipt.root, primary_receipt.site_id)
    operator = primary_selection.location.directory.parent
    roster_path = operator / "catalog-site-roster.json"
    if not ids:
        try:
            roster_path.lstat()
        except FileNotFoundError:
            yield ids
            if primary_dependent_ids(primary_receipt.root, primary_receipt.site_id) != ids:
                raise PermissionError("primary dependent namespace changed while writing")
            try:
                roster_path.lstat()
            except FileNotFoundError:
                return
            raise PermissionError("protected roster appeared while primary metadata was writing")
        # A present roster without corresponding DATA is not an empty site
        # root. Continue into protected roster verification and reject mismatch.
    with _protected_profile(operator) as authority, pin_persistent_windows_root(primary_receipt.root) as root, ExitStack() as held:
        roster_handle, roster_id = _pin_raw_object(authority, roster_path, held)
        if roster_id == authority.file_id:
            raise PermissionError("protected roster aliases operator profile")
        roster_bytes = authority.api.read_snapshot(roster_handle, authority.api.snapshot_length(roster_handle, _LIMIT))
        roster = read_fixed_catalog_roster(operator, primary_receipt.site_id)
        if ids != frozenset(roster):
            raise PermissionError("primary dependent site differs from protected roster")
        if (root.volume_id, root.file_id) != (primary_receipt.root_volume_id, primary_receipt.root_file_id):
            raise PermissionError("primary dependent root changed")
        if pending_replacement_marker is None:
            _read_receipt(primary_selection, primary_receipt)
        with ExitStack() as primary_read:
            if pending_replacement_marker is None:
                primary_marker, primary_id = _pin_raw_object(
                    root, primary_receipt.root / ".netconsole-v2-persistent", primary_read,
                )
                primary_bytes = root.api.read_snapshot(primary_marker, root.api.snapshot_length(primary_marker, _MAX_MARKER))
            else:
                # The recovery writer has independently pinned both primary approval files.
                primary_id, primary_bytes = pending_replacement_marker
            primary_enrollment = enrollment_for_receipt(primary_receipt)
            _ready_marker(primary_enrollment, primary_bytes, root.volume_id, root.file_id)
            native_ids = {(root.volume_id, root.file_id), (root.volume_id, primary_id),
                          (authority.volume_id, authority.file_id), (authority.volume_id, roster_id)}
            dependents = []
            for site_id in sorted(ids):
                receipt_control = held.enter_context(_protected_profile(roster[site_id].directory))
                if (receipt_control.volume_id, receipt_control.file_id) != (
                    roster[site_id].volume_id, roster[site_id].file_id,
                ):
                    raise PermissionError("dependent CONTROL native identity changed")
                receipt_path = roster[site_id].directory / "catalog-enrollment.json"
                receipt_handle, receipt_id = _pin_raw_object(receipt_control, receipt_path, held)
                receipt_bytes = receipt_control.api.read_snapshot(
                    receipt_handle, receipt_control.api.snapshot_length(receipt_handle, _LIMIT),
                )
                receipt = read_approved_catalog_receipt(
                    roster[site_id], expected_site_id=site_id,
                    expected_site_schema=primary_receipt.site_schema, additive=True,
                )
                proof = _verify_primary_anchor_successor(
                    primary_selection, primary_receipt, receipt, check_live_receipt=pending_replacement_marker is None,
                )
                enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=proof)
                directory = receipt.root / str(site_id)
                _, directory_id = _pin_raw_object(root, directory, held, directory=True)
                marker, marker_id = _pin_raw_object(root, directory / _ADDITIVE_MARKER, held)
                ready, ready_id = _pin_raw_object(root, directory / "ready", held)
                objects = {(root.volume_id, directory_id), (root.volume_id, marker_id), (root.volume_id, ready_id),
                           (receipt_control.volume_id, receipt_control.file_id), (receipt_control.volume_id, receipt_id)}
                if len(objects) != 5 or native_ids & objects:
                    raise PermissionError("dependent site aliases another native identity")
                native_ids.update(objects)
                if root.api.snapshot_length(ready, 0) != 0:
                    raise PermissionError("dependent site ready marker changed")
                marker_bytes = root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER))
                _ready_marker(enrollment, marker_bytes, root.volume_id, root.file_id)
                dependents.append((directory, directory_id, marker_id, ready_id, marker_bytes,
                                   receipt_control, receipt_path, receipt_id, receipt_bytes, receipt))
            if primary_dependent_ids(primary_receipt.root, primary_receipt.site_id) != ids:
                raise PermissionError("primary dependent namespace changed during preflight")
            if pending_replacement_marker is None:
                _read_receipt(primary_selection, primary_receipt)
        # Primary READY snapshot handle has now been released; secondary
        # handles and protected roster stay pinned while writer publishes.
        yield ids
        if primary_dependent_ids(primary_receipt.root, primary_receipt.site_id) != ids:
            raise PermissionError("primary dependent namespace changed while writing")
        with ExitStack() as verify:
            roster_again, current_roster_id = _pin_raw_object(authority, roster_path, verify)
            if (current_roster_id != roster_id or authority.api.read_snapshot(
                roster_again, authority.api.snapshot_length(roster_again, _LIMIT),
            ) != roster_bytes or read_fixed_catalog_roster(operator, primary_receipt.site_id) != roster):
                raise PermissionError("protected dependent roster changed while writing")
            for directory, directory_id, marker_id, ready_id, marker_bytes, control, path, receipt_id, receipt_bytes, receipt in dependents:
                _, actual_dir = _pin_raw_object(root, directory, verify, directory=True)
                marker, actual_marker = _pin_raw_object(root, directory / _ADDITIVE_MARKER, verify)
                ready, actual_ready = _pin_raw_object(root, directory / "ready", verify)
                source, actual_receipt = _pin_raw_object(control, path, verify)
                if ((actual_dir, actual_marker, actual_ready, actual_receipt)
                        != (directory_id, marker_id, ready_id, receipt_id)
                        or root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)) != marker_bytes
                        or root.api.snapshot_length(ready, 0) != 0
                        or control.api.read_snapshot(source, control.api.snapshot_length(source, _LIMIT)) != receipt_bytes
                        or read_approved_catalog_receipt(
                            roster[receipt.site_id], expected_site_id=receipt.site_id,
                            expected_site_schema=primary_receipt.site_schema, additive=True,
                        ) != receipt):
                    raise PermissionError("dependent native identity changed while writing")
