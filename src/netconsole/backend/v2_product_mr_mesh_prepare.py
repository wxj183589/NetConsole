"""Independent local operator preparation for one future native MR command.

No endpoint connection, external data import, credentials or renderer-provided
grant. Integer Tasks/session identities are allocated by the existing owner.
"""

from contextlib import ExitStack, closing, contextmanager
from ipaddress import ip_address
import json
import os
from sqlite3 import DatabaseError
import sys
from threading import Event

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _GUARD
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import (
    ApprovedMrMeshProjection, preview_mr_mesh_raw_only, promote_mr_mesh_raw_only,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_mr_mesh_approval as approval
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend.v2_product_heartbeat_prepare import _absent, _primary_control
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_intent import _console_id
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id
from netconsole.repositories.v2_persistent_catalog import (
    TrustedV2CatalogEnrollment, _MAX_MARKER, _ReadOnlySite, _no_live_journals, _ready_marker, _rollback_header,
)
from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, read_collection_history_task
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    IntegerMrMeshTarget, _qualify, current_mr_mesh_address,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex, read_fixed_catalog_selection
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _MAX_PRODUCT_GRANT
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_COMMAND = "--v2-mr-mesh-prepare"
_MODES = ("--preview-run", "--confirm-run", "--preview-recovery", "--confirm-recovery")


@contextmanager
def _scope_for_mesh(operator, target, *, target_type, module, qualify, current_address, device_id):
    if type(target) is not target_type:
        raise PermissionError("explicit Mesh-Link target required")
    with _primary_control(operator) as (selection, receipt, control, control_ids, recheck_control):
        if target.site_id != receipt.site_id:
            raise PermissionError("Mesh-Link exact original-site scope required")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        with (
            _hold_product_grant(selection, receipt, filename=launch._FILENAME, kind=launch._KIND,
                                fields=launch._FIELDS) as (ticket, _),
            pin_persistent_windows_root(receipt.root) as root,
            ExitStack() as held,
        ):
            launch_id = ticket["launch_id"]
            if (
                not _hex(launch_id, 32) or launch_id == "0"*32
                or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256
                or (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id)
            ):
                raise PermissionError("Mesh-Link launch or DATA root differs from enrollment")
            launch._require_current(ticket)
            forbidden = {root.file_id, *control_ids}
            def pin(path, *, directory=False, guard=False, writer=False):
                if writer:
                    h, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
                    root.acl.check(h, protected=False)
                    if f"{int(identity.volume):016x}" != root.volume_id:
                        raise PermissionError("Mesh-Link database crossed its approved volume")
                    f_id = bytes(identity.file_id).hex()
                else:
                    h, f_id = _pin_raw_object(root, path, held, directory=directory, write=guard)
                if f_id in forbidden:
                    raise PermissionError("Mesh-Link protected identity aliases DATA")
                forbidden.add(f_id)
                return h, f_id

            marker, _ = pin(receipt.root / ".netconsole-v2-persistent")
            _ready_marker(enrollment, root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)),
                          root.volume_id, root.file_id)
            directory = receipt.root / str(receipt.site_id)
            pin(directory, directory=True)
            ready, _ = pin(directory / "ready")
            guard, guard_id = pin(directory / _GUARD, guard=True)
            if root.api.snapshot_length(ready, 0) != 0 or root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("Mesh-Link requires unchanged empty ready and collector guard")
            raw_layer = directory / "raw"
            pin(raw_layer, directory=True)
            db_ids = {}
            for domain in ("static", "tasks", "history"):
                path = directory / (domain + ".sqlite3")
                handle, db_ids[domain] = pin(path, writer=domain != "static")
                _no_live_journals(path)
                _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
            site = _ReadOnlySite(directory, receipt.site_id, Event())
            held.callback(site.closed.set)
            with closing(site._open("history")) as db:
                qualify(db, site.site_id)
            address = current_address(site, target)
            endpoint = ip_address(address)
            if str(endpoint) != address or endpoint.is_unspecified or endpoint.is_multicast or address == "255.255.255.255":
                raise ValueError("Mesh-Link current management address is not a usable literal")
            record = {
                "kind": module._KIND, "schema": 1, "site_id": str(receipt.site_id),
                "root_volume_id": root.volume_id, "root_file_id": root.file_id,
                "ready_marker_sha256": receipt.ready_marker_sha256,
                "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": launch_id,
                "source_id": encode_id(target.source.source_id), "generation_id": encode_id(target.source.generation_id),
                "local_device_id": encode_id(target.source.local_device_id), "device_id": encode_id(device_id),
                "address_id": encode_id(target.address_id), "role": target.role, "address": address,
                "sequence": 1, "guard_file_id": guard_id, "static_file_id": db_ids["static"],
                "tasks_file_id": db_ids["tasks"], "history_file_id": db_ids["history"],
            }

            def recheck():
                recheck_control()
                launch._require_current(ticket)
                _absent(control, selection.location.directory / f"product-native-launch-{launch_id}-consumed.proof")
                _absent(control, selection.location.directory / module._FILENAME)
                if current_address(site, target) != address:
                    raise PermissionError("Mesh-Link target changed since operator review")

            recheck()
            yield control, root, site, raw_layer, record, forbidden, recheck

@contextmanager
def _scope(operator, target):
    with _scope_for_mesh(operator, target, target_type=IntegerMrMeshTarget, module=approval,
                         qualify=_qualify, current_address=current_mr_mesh_address,
                         device_id=target.device_id if type(target) is IntegerMrMeshTarget else None) as scope:
        yield scope


def _description(record, *, label="MR"):
    keys = ("site_id", "launch_id", "source_id", "generation_id", "local_device_id", "device_id", "address_id", "role", "address")
    return f"{label} Mesh-Link command only; no device connection or collection during preparation.\n" + json.dumps(
        {key: record[key] for key in keys}, ensure_ascii=True, sort_keys=True,
    )


def preview_fixed_product_mr_mesh(operator, target):
    with _scope(operator, target) as (_control, _root, _site, _raw, record, _forbidden, _recheck):
        return _description(record)


def _confirm_fixed_mesh(operator, target, *, review, confirm, scope, module, label, operation, raw_domain, device_id):
    with scope(operator, target) as (control, root, site, raw_layer, record, forbidden, recheck):
        review(_description(record, label=label))
        if confirm() is not True:
            raise PermissionError("explicit operator Mesh-Link approval required")
        recheck()
        task = admit_collection_task(
            site, operation=operation, session_id=None, source_id=target.source.source_id,
            generation_id=target.source.generation_id, device_id=device_id,
            address_id=target.address_id, role=target.role,
        )
        # No task or slot reuse; partial preparation preserves evidence, never overwrites it.
        domain = raw_layer / raw_domain
        try:
            domain.mkdir()
        except FileExistsError:
            pass
        with ExitStack() as held:
            _, domain_id = _pin_raw_object(root, domain, held, directory=True)
            if domain_id in forbidden:
                raise PermissionError("Mesh-Link Raw container identity aliases DATA")
            forbidden.add(domain_id)
            folder = domain / f"session-{task.session_id}"
            folder.mkdir()
            _, directory_id = _pin_raw_object(root, folder, held, directory=True)
            if directory_id in forbidden:
                raise PermissionError("Mesh-Link Raw folder identity aliases DATA")
            forbidden.add(directory_id)
            files = (folder / "1.raw", folder / "1.receipt")
            ids = []
            with ExitStack() as writers:
                for path in files:
                    handle, file_id = _create_file(root, path, writers, forbidden)
                    _write_marker_handle(handle, b"")
                    ids.append(file_id)
                    forbidden.add(file_id)
            for path, file_id in zip(files, ids, strict=True):
                h, pinned_id = _pin_raw_object(root, path, held)
                if pinned_id != file_id or root.api.snapshot_length(h, 0) != 0:
                    raise PermissionError("Mesh-Link Raw allocation readback unconfirmed")
            record.update(task_id=encode_id(task.task_id), session_id=encode_id(task.session_id),
                          raw_directory_id=directory_id, raw_file_id=ids[0], receipt_file_id=ids[1])
            payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if record.keys() != module._FIELDS or len(payload) > _MAX_PRODUCT_GRANT:
                raise ValueError("Mesh-Link grant exact scope exceeds fixed contract")
            recheck()
            grant_path = control.canonical_root / module._FILENAME
            with ExitStack() as writers:
                handle, file_id = _create_file(control, grant_path, writers, forbidden)
                _write_marker_handle(handle, payload)
            handle, reopened = _pin_raw_object(control, grant_path, held)
            if file_id != reopened or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
                raise PermissionError("Mesh-Link grant flush/readback unconfirmed")
        return record["launch_id"]



def confirm_fixed_product_mr_mesh(operator, target, *, review, confirm):
    return _confirm_fixed_mesh(operator, target, review=review, confirm=confirm, scope=_scope, module=approval,
                               label="MR", operation="MR_MESH_LINK", raw_domain="mr_mesh_link",
                               device_id=target.device_id if type(target) is IntegerMrMeshTarget else None)


@contextmanager
def _closed_projection(operator):
    """Hold the original protected launch/grant and exact positive close evidence."""
    with _primary_control(operator) as (selection, receipt, control, control_ids, recheck):
        with _hold_product_grant(selection, receipt, filename=launch._FILENAME, kind=launch._KIND,
                                 fields=launch._FIELDS) as (ticket, _), ExitStack() as pins:
            launch_id = ticket["launch_id"]
            if (not _hex(launch_id, 32) or launch_id == "0"*32
                or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256):
                raise PermissionError("original MR recovery launch differs from enrollment")
            expected_consumed = launch._consumed_bytes(receipt, launch_id, ticket)
            expected_closed = launch._closed_bytes(receipt, launch_id, ticket, expected_consumed)
            readers = []
            forbidden = {*control_ids, receipt.root_file_id}
            for suffix, expected in (("consumed", expected_consumed), ("closed", expected_closed)):
                path = selection.location.directory / f"product-native-launch-{launch_id}-{suffix}.proof"
                handle, identity = _pin_raw_object(control, path, pins)
                if identity in forbidden:
                    raise PermissionError("MR recovery close proof aliases protected identities")
                forbidden.add(identity)
                readers.append((handle, expected))

            def verify_close():
                recheck()
                for handle, expected in readers:
                    if control.api.read_snapshot(handle, control.api.snapshot_length(handle, launch._LIMIT)) != expected:
                        raise PermissionError("MR recovery requires exact prior positive launch closure")

            verify_close()
            with approval._hold_mr_grant(selection, receipt, launch_id) as binding:
                slot = binding.slot
                with approval.reserve_mr_mesh_scope(slot) as site:
                    item = read_collection_history_task(site, slot.task_id)
                    if item is None or item.outcome not in {"RAW_ONLY", "OBSERVED"}:
                        raise PermissionError("MR recovery has no retained indexed Raw from this grant")
                    projection = ApprovedMrMeshProjection(slot, item.raw_receipt_sha256, item.observed_at_ns)
                yield projection, verify_close


def recover_fixed_product_mr_mesh(operator, *, review, confirm=None):
    """Preview or explicitly promote exactly one stopped, already indexed observation."""
    with _closed_projection(operator) as (projection, verify_close):
        before = preview_mr_mesh_raw_only(projection)
        slot = projection.slot
        review(
            f"MR Mesh-Link prior site {slot.target.site_id}, task {slot.task_id}, session {slot.session_id}; "
            f"state={before[0]}, verified rows={before[1]}. "
            "No connection or recapture. Only this retained Raw may be projected."
        )
        if confirm is None:
            return before
        if confirm() is not True:
            raise PermissionError("explicit MR retained Raw promotion required")
        verify_close()
        if preview_mr_mesh_raw_only(projection) != before:
            raise PermissionError("MR recovery changed during operator review")
        return "COMPLETED", promote_mr_mesh_raw_only(projection)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        return 1
    try:
        operator = _windows_operator_directory()
        if args[0] in {"--preview-recovery", "--confirm-recovery"}:
            os.environ.setdefault("NETCONSOLE_RUNTIME_MODE", "desktop")
            result = recover_fixed_product_mr_mesh(
                operator, review=print,
                confirm=(lambda: input("Project this retained Raw only? Type PROJECT MR: ") == "PROJECT MR")
                if args[0] == "--confirm-recovery" else None,
            )
            print(f"NETCONSOLE_V2_MR_MESH_RECOVERY state={result[0]} rows={result[1]}; no collection started.")
            return 0
        selected = read_fixed_catalog_selection(operator)
        target = IntegerMrMeshTarget(
            selected.site_id, SourceDeviceKey(
                _console_id("Existing source ID: "), _console_id("Current generation ID: "), _console_id("Source local device ID: "),
            ),
            _console_id("MR device ID: "), _console_id("MR management address ID: "), input("Address role (PRIMARY/BACKUP): ").strip(),
        )
        if args[0] == "--preview-run":
            print(preview_fixed_product_mr_mesh(operator, target))
        else:
            launch_id = confirm_fixed_product_mr_mesh(
                operator, target, review=print,
                confirm=lambda: input("Approve this exact finite MR Mesh-Link command? Type APPROVE MR: ") == "APPROVE MR",
            )
            print(f"NETCONSOLE_V2_MR_MESH_APPROVED launch={launch_id}; no collection started.")
    except (OSError, RuntimeError, TypeError, ValueError, DatabaseError, EOFError):
        print("NETCONSOLE_V2_MR_MESH_PREPARATION_UNCONFIRMED; preserve partial allocation.", file=sys.stderr)
        return 1
    return 0


def packaged_main():
    args = sys.argv[1:]
    if len(args) != 2 or args[0] != _COMMAND or args[1] not in _MODES or not _local_console(packaged=True):
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
