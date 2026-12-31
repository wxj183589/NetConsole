"""Recover an authorized Static publication after its native writer exits."""

from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from os import getpid
import sqlite3
from uuid import uuid4

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    PERSISTENT_COLLECTOR_GUARD_NAME, _rename_no_replace, _write_marker_handle,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_abrupt_writer_recovery import _require_no_writer_children, _require_writer_exited
from netconsole.backend.v2_product_launch_rotation import _move_ticket, _rename_ticket
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    StaticPublicationUnconfirmed, _no_live_journals, _ready_marker, _rollback_header,
)
from netconsole.services.ground_unattended.quick_ping_ownership import process_identity
from netconsole.storage.v2_catalog_operator_receipt import _hex, _protected_profile
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

DEVICE_REPLACEMENT = "device-replacement"
FIT_AP_MAC_PERIOD = "fit-ap-mac-period"
FIT_AP_ADDRESS_CHANGE = "fit-ap-address-change"
FIT_AP_SPLIT_REGISTRATION = "fit-ap-split-registration"
MANAGEMENT_ADDRESS_ROLE_SWAP = "management-address-role-swap"
_OPERATIONS = (DEVICE_REPLACEMENT, FIT_AP_MAC_PERIOD, FIT_AP_ADDRESS_CHANGE, MANAGEMENT_ADDRESS_ROLE_SWAP,
               FIT_AP_SPLIT_REGISTRATION)
_LIMIT = 24 * 1024
_DOMAINS = ("static", "dynamic", "tasks", "history")
_NATIVE_DATA = {"directory", "marker", "guard", "raw", *_DOMAINS}
_FIELDS = {"schema", "kind", "control_volume_id", "control_file_id", "pid", "process_creation_stamp",
           "launch_id", "publication_id", "data_ids", "receipt_id", "previous_marker", "previous_receipt",
           "next_marker", "next_receipt"}


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _read(native, handle, limit=_LIMIT):
    native.api.rewind(handle)
    return native.api.read_snapshot(handle, native.api.snapshot_length(handle, limit))


def catalog_successor_bytes(marker, receipt_raw, digest):
    from netconsole.backend.v2_persistent_catalog_writer import _MAX_MARKER

    marker_raw = _wire({**marker, "static_snapshot_sha256": digest,
                        "catalog_generation": require_id(marker.get("catalog_generation", 0) + 1)})
    receipt_raw = _wire({**json.loads(receipt_raw), "static_snapshot_sha256": digest,
                         "ready_marker_sha256": sha256(marker_raw).hexdigest()})
    if max(len(marker_raw), len(receipt_raw)) > _MAX_MARKER:
        raise ValueError("persistent Catalog generation is too large")
    return marker_raw, receipt_raw


def publish_control_record(control, path, payload, forbidden):
    """Flush a complete, private CREATE_NEW record before publishing its name."""
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.part")
    with ExitStack() as writing:
        handle, file_id = _create_file(control, temporary, writing, forbidden)
        _write_marker_handle(handle, payload)
        if _read(control, handle) != payload:
            raise OSError("protected Catalog record staging readback differs")
    _rename_no_replace(temporary, path)
    with ExitStack() as reading:
        handle, reopened = _pin_raw_object(control, path, reading)
        if reopened != file_id or _read(control, handle) != payload:
            raise OSError("protected Catalog record publication readback differs")
    return file_id


@dataclass(frozen=True, slots=True)
class PendingStaticPublication:
    operation: str
    payload: bytes
    file_id: str


def pending_publication_path(directory, operation):
    if operation not in _OPERATIONS:
        raise ValueError("unsupported protected Static publication")
    return directory / f"{operation}-publication-pending.json"


def _pending_publication(directory):
    pending = []
    for operation in _OPERATIONS:
        path = pending_publication_path(directory, operation)
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        pending.append((operation, path))
    if len(pending) > 1:
        raise StaticPublicationUnconfirmed("multiple pending Static publications have no verified ordering")
    return pending[0] if pending else None


def require_no_pending_publication(directory):
    if _pending_publication(directory) is not None:
        raise StaticPublicationUnconfirmed("Static publication requires stopped writer recovery")


def stage_pending_publication(session, marker_raw, receipt_raw, digest, operation):
    """Issue exact successor authority from the still-open SQLite transaction."""
    pins = session.runtime_pins
    if (pins is None or session.grant_id is not None and operation != FIT_AP_SPLIT_REGISTRATION
            or digest == session.receipt.static_snapshot_sha256):
        raise PermissionError("Static publication requires the selected native runtime and a new snapshot")
    pid = getpid()
    stamp = process_identity(pid)
    if not stamp.isascii() or not stamp.isdecimal() or not 0 < int(stamp) < 2**64:
        raise PermissionError("Static writer process identity unavailable")
    next_marker, next_receipt = catalog_successor_bytes(session.marker_value, receipt_raw, digest)
    data_ids = {domain: getattr(pins, f"{domain}_file_id") for domain in _DOMAINS}
    data_ids.update(directory=bytes(session.directory_id.file_id).hex(), marker=bytes(session.marker_id.file_id).hex(),
                    guard=pins.reservation.guard_file_id, raw=pins.raw_layer_id)
    control = session.control
    record = dict(schema=1, kind=f"netconsole-v2-{operation}-publication", publication_id=uuid4().hex,
                  control_volume_id=control.volume_id, control_file_id=control.file_id,
                  pid=pid, process_creation_stamp=stamp, launch_id=session.launch_id,
                  previous_marker=marker_raw.decode(), previous_receipt=receipt_raw.decode(),
                  next_marker=next_marker.decode(), next_receipt=next_receipt.decode(),
                  data_ids=data_ids, receipt_id=bytes(session.receipt_id).hex())
    payload = _wire(record)
    if len(payload) > _LIMIT:
        raise ValueError("Static publication record is too large")
    forbidden = {control.file_id, record["receipt_id"]}
    if session.root.volume_id == control.volume_id:
        forbidden.update({session.root.file_id, *data_ids.values()})
    require_no_pending_publication(control.canonical_root)
    file_id = publish_control_record(control, pending_publication_path(control.canonical_root, operation), payload, forbidden)
    return PendingStaticPublication(operation, payload, file_id)


def retire_pending_publication(control, witness):
    record = json.loads(witness.payload)
    pending = pending_publication_path(control.canonical_root, witness.operation)
    archive = pending.with_name(f"{witness.operation}-publication-{record['publication_id']}.json")
    with _rename_ticket(control, pending) as (handle, reopened):
        if reopened != witness.file_id or _read(control, handle) != witness.payload:
            raise PermissionError("Static publication proof changed before retirement")
        _move_ticket(handle, archive)


def _parse_pending(selection, raw, operation):
    from netconsole.backend.v2_persistent_catalog_writer import _parse_marker, _parse
    from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt

    value = json.loads(raw)
    if (type(value) is not dict or value.keys() != _FIELDS or _wire(value) != raw
            or value["kind"] != f"netconsole-v2-{operation}-publication"
            or type(value["schema"]) is not int or value["schema"] != 1
            or not _hex(value["publication_id"], 32) or not _hex(value["launch_id"], 32)
            or (value["control_volume_id"], value["control_file_id"]) != (
                selection.location.volume_id, selection.location.file_id)
            or type(value["pid"]) is not int or not 0 < value["pid"] < 2**32
            or type(value["process_creation_stamp"]) is not str
            or not value["process_creation_stamp"].isascii() or not value["process_creation_stamp"].isdecimal()
            or not 0 < int(value["process_creation_stamp"]) < 2**64
            or str(int(value["process_creation_stamp"])) != value["process_creation_stamp"]
            or type(value["data_ids"]) is not dict or value["data_ids"].keys() != _NATIVE_DATA
            or not all(_hex(ident, 32) for ident in (*value["data_ids"].values(), value["receipt_id"]))
            or any(type(value[key]) is not str for key in ("previous_marker", "previous_receipt",
                                                           "next_marker", "next_receipt"))):
        raise PermissionError("pending Static publication proof is invalid")
    old_marker, old_raw = value["previous_marker"].encode(), value["previous_receipt"].encode()
    new_marker, new_raw = value["next_marker"].encode(), value["next_receipt"].encode()
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    version = FIT_AP_SPLIT_SITE_VERSION if operation == FIT_AP_SPLIT_REGISTRATION else _SCHEMA_VERSION
    if operation == FIT_AP_SPLIT_REGISTRATION and selection.additive:
        raise PermissionError("split registration publication requires the primary site")
    old = _parse(old_raw, selection.location, selection.site_id, version, additive=selection.additive)
    new = _parse(new_raw, selection.location, selection.site_id, version, additive=selection.additive)
    old_value = _parse_marker(old_marker, enrollment_for_receipt(old), old.root_volume_id, old.root_file_id)
    _parse_marker(new_marker, enrollment_for_receipt(new), old.root_volume_id, old.root_file_id)
    if (sha256(old_marker).hexdigest() != old.ready_marker_sha256
            or sha256(new_marker).hexdigest() != new.ready_marker_sha256
            or replace(old, ready_marker_sha256=new.ready_marker_sha256,
                       static_snapshot_sha256=new.static_snapshot_sha256) != new
            or new.static_snapshot_sha256 == old.static_snapshot_sha256
            or catalog_successor_bytes(old_value, old_raw, new.static_snapshot_sha256) != (new_marker, new_raw)):
        raise PermissionError("pending Static publication proof does not identify one Catalog generation")
    return value, old, new


def _partial_write(actual, *versions):
    # The native publisher truncates first, then writes one canonical byte stream.
    return any(version.startswith(actual) for version in versions)


def _blocked_marker(raw):
    return _wire({**json.loads(raw), "state": "INCOMPLETE"})


def recover_pending_publication(operator, selection):
    """Recover the selected Catalog generation without replaying its business write."""
    from netconsole.backend.v2_persistent_catalog_writer import _ADDITIVE_MARKER, _MARKER, _MAX_MARKER, _RECEIPT
    from netconsole.backend.v2_persistent_catalog_writer import _require_no_additive_successor, hold_additive_writer_anchor
    from netconsole.backend.v2_product_first_run import verify_first_run_completion
    from netconsole.backend.v2_product_primary_anchor import (
        enrollment_for_receipt, hold_primary_dependents, publish_site_static_successor, verify_primary_anchor_successor,
    )
    from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection

    found = _pending_publication(selection.location.directory)
    if found is None:
        return
    operation, pending = found
    with _protected_profile(selection.location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("Static publication recovery CONTROL identity changed")
        with ExitStack() as initial:
            handle, pending_id = _pin_raw_object(control, pending, initial)
            payload = _read(control, handle)
        record, previous, successor = _parse_pending(selection, payload, operation)
        actual_primary = read_fixed_catalog_selection(operator)
        if selection.additive:
            primary = read_approved_catalog_receipt(actual_primary.location, expected_site_id=actual_primary.site_id,
                                                    expected_site_schema=previous.site_schema)
            anchor = verify_primary_anchor_successor(actual_primary, primary, previous)
            held.enter_context(hold_additive_writer_anchor(selection, previous,
                               enrollment_for_receipt(previous, verified_primary_anchor=anchor)))
        elif actual_primary != selection:
            raise PermissionError("Static publication recovery fixed selection changed")
        else:
            verify_first_run_completion(operator, previous)

        site = PersistentIntegerSite(previous.root, previous.site_id)
        root = held.enter_context(pin_persistent_windows_root(previous.root))
        receipt_path = control.canonical_root / _RECEIPT
        scope = record["data_ids"]
        if (root.volume_id, root.file_id) != (previous.root_volume_id, previous.root_file_id):
            raise PermissionError("Static publication recovery DATA root identity changed")
        if (len({root.file_id, *scope.values()}) != 1 + len(scope)
                or len({control.file_id, pending_id, record["receipt_id"]}) != 3
                or (root.volume_id == control.volume_id
                    and {root.file_id, *scope.values()} & {control.file_id, pending_id, record["receipt_id"]})):
            raise PermissionError("Static publication recovery native identities alias")
        _, directory_id = _pin_raw_object(root, site.directory, held, directory=True)
        guard, guard_id = _pin_raw_object(root, site.directory / PERSISTENT_COLLECTOR_GUARD_NAME, held, write=True)
        if (directory_id, guard_id) != (scope["directory"], scope["guard"]) or root.api.snapshot_length(guard, 0) != 0:
            raise PermissionError("Static publication recovery site guard identity changed")
        _require_writer_exited(record["pid"], int(record["process_creation_stamp"]))
        _require_no_writer_children(record["pid"])
        with ExitStack() as checked:
            handle, current_pending = _pin_raw_object(control, pending, checked)
            if current_pending != pending_id or _read(control, handle) != payload:
                raise PermissionError("pending Static publication proof changed during recovery")
        ready, ready_id = _pin_raw_object(root, site.directory / "ready", held)
        _, raw_id = _pin_raw_object(root, site.directory / "raw", held, directory=True)
        if raw_id != scope["raw"] or ready_id in {root.file_id, *scope.values()} or root.api.snapshot_length(ready, 0) != 0:
            raise PermissionError("Static publication recovery site readiness or Raw identity changed")
        for domain in _DOMAINS:
            path = site.directory / f"{domain}.sqlite3"
            _no_live_journals(path)
            handle, file_id = _pin_raw_object(root, path, held)
            if file_id != scope[domain]:
                raise PermissionError("Static publication recovery database identity changed")
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
            _no_live_journals(path)
        if operation == FIT_AP_SPLIT_REGISTRATION:
            from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site
            from netconsole.repositories.v2_integer_foundation import _split_static_bytes, _verify_split_static_ddl

            _require_no_additive_successor(root.canonical_root, site.site_id)
            _verify_built_site(site.directory, site.site_id, require_collector_guard=True,
                               site_schema=previous.site_schema)
            with closing(sqlite3.connect((site.directory / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
                _verify_split_static_ddl(db)
                digest = sha256(_split_static_bytes(db, site.site_id)).hexdigest()
        else:
            site.verify_ready()
            digest = sha256(site._export_complete_static_snapshot()).hexdigest()
        selected_marker = site.directory / _ADDITIVE_MARKER if selection.additive else root.canonical_root / _MARKER
        old_marker, old_receipt = record["previous_marker"].encode(), record["previous_receipt"].encode()
        new_marker, new_receipt = record["next_marker"].encode(), record["next_receipt"].encode()
        with ExitStack() as dependencies, ExitStack() as writing:
            mh, marker_id = _pin_raw_object(root, selected_marker, writing, write=True)
            rh, receipt_id = _pin_raw_object(control, receipt_path, writing, write=True)
            if (marker_id, receipt_id) != (scope["marker"], record["receipt_id"]):
                raise PermissionError("Static publication files changed identity")
            current_marker, current_receipt = _read(root, mh, _MAX_MARKER), _read(control, rh, _MAX_MARKER)
            if digest == previous.static_snapshot_sha256:
                if (current_marker, current_receipt) != (old_marker, old_receipt):
                    raise PermissionError("uncommitted Static publication does not match its predecessor")
            elif digest == successor.static_snapshot_sha256:
                if not (_partial_write(current_marker, old_marker, new_marker, _blocked_marker(old_marker),
                                       _blocked_marker(new_marker)) and _partial_write(current_receipt, old_receipt, new_receipt)):
                    raise PermissionError("committed Static publication differs from the authorized write")
            else:
                raise PermissionError("Static database matches neither authorized publication generation")
            if not selection.additive and operation != FIT_AP_SPLIT_REGISTRATION:
                dependencies.enter_context(hold_primary_dependents(
                    selection, previous, pending_replacement_marker=(marker_id, old_marker),
                ))
            if digest == successor.static_snapshot_sha256:
                if current_marker != new_marker:
                    _write_marker_handle(mh, new_marker)
                if current_receipt != new_receipt:
                    _write_marker_handle(rh, new_receipt)
                if (_read(root, mh, _MAX_MARKER), _read(control, rh, _MAX_MARKER)) != (new_marker, new_receipt):
                    raise OSError("Static publication recovery could not verify readback")
                _ready_marker(enrollment_for_receipt(successor), new_marker, root.volume_id, root.file_id)
                writing.close()
                if operation != FIT_AP_SPLIT_REGISTRATION:
                    publish_site_static_successor(selection, previous, successor, atomic=True)
        retire_pending_publication(control, PendingStaticPublication(operation, payload, pending_id))
