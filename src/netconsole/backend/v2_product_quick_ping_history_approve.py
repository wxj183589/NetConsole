"""Explicit local operator issuance of one protected, read-only History authorization."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
from sqlite3 import DatabaseError
import sys
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingCompletedReadApproval, read_completed_quick_ping_history,
)
from netconsole.backend.v2_product_quick_ping_approval import (
    _HISTORY_FIELDS, _HISTORY_FILENAME, _HISTORY_KIND, _decode_completed_quick_ping_approval,
)
from netconsole.backend.v2_product_quick_ping_completion import _WITNESS_FILENAME as _WITNESS, _WITNESS_KIND
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant

_INTENT = "product-quick-ping-history-issuance.json"
_INTENT_KIND = "netconsole-v2-product-quick-ping-history-issuance"
_INTENT_FIELDS = _HISTORY_FIELDS | {"destination_file_id", "issued_at_unix", "expires_at_unix"}
_COMMAND = "--v2-quick-ping-history-approve"
_MODES = ("--preview-history", "--stage-history", "--confirm-history")
_TTL_SECONDS = 900


def _require_current_intent(record: dict) -> None:
    issued, expiry = record["issued_at_unix"], record["expires_at_unix"]
    if type(issued) is not int or type(expiry) is not int or not 0 < expiry - issued <= 3600 or not issued <= time() < expiry:
        raise PermissionError("Quick Ping History issuance intent is not current")



def _absent(control, path):
    with ExitStack() as held:
        try:
            _pin_raw_object(control, path, held)
        except FileNotFoundError:
            return
    raise FileExistsError("Quick Ping History intent or grant is already occupied")


@contextmanager
def _hold_history_stage(operator):
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local Quick Ping History operator required")
    with _protected_profile(operator) as authority, ExitStack() as selected:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", selected)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("Quick Ping History requires the selected primary site")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as pins:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Quick Ping History CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", pins)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if (
                receipt.primary_site_id is not None or receipt.site_id != selection.site_id
                or receipt.root.is_relative_to(location.directory)
                or location.directory.is_relative_to(receipt.root)
            ):
                raise PermissionError("Quick Ping History requires independent primary enrollment")
            _, witness_id = _pin_raw_object(control, location.directory / _WITNESS, pins)
            with _hold_product_grant(
                selection, receipt, filename=_WITNESS, kind=_WITNESS_KIND, fields=_HISTORY_FIELDS,
            ) as (witness, _):
                approval = _decode_completed_quick_ping_approval(receipt, witness)
                data_ids = {receipt.root_file_id, approval.reservation.guard_file_id, approval.static_file_id,
                            approval.tasks_file_id, approval.history_file_id}
                control_ids = {authority.file_id, control.file_id, selection_id, receipt_id, witness_id}
                if len(data_ids) != 5 or len(control_ids) != 5 or (
                    receipt.root_volume_id == control.volume_id and data_ids & control_ids
                ):
                    raise PermissionError("Quick Ping History CONTROL/DATA objects alias")
                _absent(control, location.directory / _INTENT)
                _absent(control, location.directory / _HISTORY_FILENAME)
                facts = read_completed_quick_ping_history(approval)
                # The existing completion writer publishes its independent
                # witness only after Raw receipts and Facts were verified.
                # The cold read checks the original content digest (includes
                # receipt/run digests), not current target IP or dispatch data.
                if tuple(probe.probe_sequence for probe in facts) != (0, 1, 2):
                    raise PermissionError("Quick Ping prior-run witness lacks exact bounded Facts")
                yield selection, receipt, control, witness, approval, facts, data_ids | control_ids


def _describe(approval):
    a, target = approval.admitted, approval.request
    return (
        f"Site {a.site_id}, source {target.source_id}/{target.generation_id}, "
        f"device {target.device_id}, address ID {target.address_id} {target.role}, "
        f"task {a.task_id}, session {a.session_id}\n"
        f"Original launch {approval.prior_launch_id}; verified committed Facts digest "
        f"{approval.expected_facts_sha256}; 3 probes. Original role/address identity, not a current IP inference.\n"
        "Read-only issuance staging creates no collection authority and no History data."
    )


def preview_fixed_product_quick_ping_history(operator):
    with _hold_history_stage(operator) as (_s, _r, _c, _w, approval, _f, _ids):
        return _describe(approval)


def stage_fixed_product_quick_ping_history(operator, *, review, confirm):
    """Create only a new issuance intent and an empty read grant destination."""
    with _hold_history_stage(operator) as (selection, receipt, control, witness, approval, facts, forbidden):
        review(_describe(approval))
        if confirm() is not True:
            raise PermissionError("explicit Quick Ping History intent confirmation required")
        if (
            read_fixed_catalog_selection(operator) != selection
            or read_approved_catalog_receipt(selection.location, expected_site_id=receipt.site_id,
                                            expected_site_schema=_SCHEMA_VERSION) != receipt
            or read_completed_quick_ping_history(approval) != facts
        ):
            raise PermissionError("Quick Ping History prior-run scope changed during review")
        profile = selection.location.directory
        intent, grant = profile / _INTENT, profile / _HISTORY_FILENAME
        _absent(control, intent)
        _absent(control, grant)
        with ExitStack() as writer:
            handle, grant_id = _create_file(control, grant, writer, forbidden)
            _write_marker_handle(handle, b"")
        with ExitStack() as read:
            handle, reopened = _pin_raw_object(control, grant, read)
            if reopened != grant_id or control.api.snapshot_length(handle, 0) != 0:
                raise PermissionError("Quick Ping History empty read-grant slot unconfirmed")
            now = int(time())
            record = dict(witness, kind=_INTENT_KIND, destination_file_id=grant_id,
                          issued_at_unix=now, expires_at_unix=now+_TTL_SECONDS)
            if record.keys() != _INTENT_FIELDS or _decode_completed_quick_ping_approval(receipt, record) != approval:
                raise PermissionError("Quick Ping History issuance intent scope changed")
            raw = json.dumps(record, separators=(",", ":"), sort_keys=True).encode()
            if len(raw) > _MAX_PRODUCT_GRANT:
                raise ValueError("Quick Ping History issuance intent too large")
            _require_current_intent(record)
            with ExitStack() as writer:
                handle, intent_id = _create_file(control, intent, writer, forbidden | {grant_id})
                _write_marker_handle(handle, raw)
            handle, reopened = _pin_raw_object(control, intent, read)
            if reopened != intent_id or control.api.read_snapshot(
                handle, control.api.snapshot_length(handle, len(raw)),
            ) != raw:
                raise PermissionError("Quick Ping History issuance intent readback unconfirmed")
            _require_current_intent(record)
            return approval

def approve_fixed_product_quick_ping_history(
    operator: Path, *, confirm: Callable[[TrustedQuickPingCompletedReadApproval], bool],
) -> TrustedQuickPingCompletedReadApproval:
    """Consume a separate owner-issued persisted completion witness and publication intent.

    Neither the live dispatch grant nor mutable SQLite rows can supply the
    expected original launch or digest. The protected issuance record must
    carry the owner-persisted completion proof, enrollment, scope, expiration
    and approved empty destination identity. Verify the actual cold read
    before issuing the final read-only grant, with no collection or DB writes.
    """
    selection = read_fixed_catalog_selection(operator)
    if selection.additive:
        raise PermissionError("Quick Ping History issuance requires the fixed primary site")
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    with _hold_product_grant(
        selection, receipt, filename=_INTENT, kind=_INTENT_KIND, fields=_INTENT_FIELDS,
    ) as (intent, control), _hold_product_grant(
        selection, receipt, filename=_WITNESS, kind=_WITNESS_KIND, fields=_HISTORY_FIELDS,
    ) as (witness, _witness_control), ExitStack() as writer:
        _require_current_intent(intent)
        approval = _decode_completed_quick_ping_approval(receipt, witness)
        if _decode_completed_quick_ping_approval(receipt, intent) != approval:
            raise PermissionError("Quick Ping History issuance intent does not match the owner completion witness")
        destination_id = intent["destination_file_id"]
        if not _hex(destination_id, 32) or destination_id in {
            selection.location.file_id, receipt.root_file_id, approval.reservation.guard_file_id,
            approval.static_file_id, approval.tasks_file_id, approval.history_file_id,
        }:
            raise PermissionError("Quick Ping History issuance requires an independent destination")
        destination = selection.location.directory / _HISTORY_FILENAME
        handle, identity = control.api.open_checked(
            destination, writer, directory=False, read_control=True, raw_writer=True,
        )
        control.acl.check(handle, protected=False)
        if (
            f"{int(identity.volume):016x}" != control.volume_id
            or bytes(identity.file_id).hex() != destination_id
            or control.api.snapshot_length(handle, 0) != 0
        ):
            raise PermissionError("Quick Ping History grant slot differs or is already occupied")
        if confirm(approval) is not True:
            raise PermissionError("Quick Ping History issuance requires explicit operator confirmation")
        _require_current_intent(intent)
        read_completed_quick_ping_history(approval)
        grant = {key: witness[key] for key in _HISTORY_FIELDS}
        grant["kind"] = _HISTORY_KIND
        data = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(data) > _MAX_PRODUCT_GRANT or control.api.snapshot_length(handle, 0) != 0:
            raise PermissionError("Quick Ping History grant cannot be published")
        _require_current_intent(intent)
        # The native read handle excludes this exclusive writer. Preserve any
        # ambiguous/partial value on error and never retry or overwrite it.
        _write_marker_handle(handle, data)
        control.api.rewind(handle)
        if control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(data))) != data:
            raise RuntimeError("Quick Ping History grant readback is unconfirmed")
        return approval



def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        print("NETCONSOLE_V2_QUICK_PING_HISTORY_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1

    def confirm(approval: TrustedQuickPingCompletedReadApproval) -> bool:
        print(_describe(approval))
        return input("Permit read-only access to exactly this completed run? Type APPROVE HISTORY: ") == "APPROVE HISTORY"

    try:
        operator = _windows_operator_directory()
        if args[0] == "--preview-history":
            print(preview_fixed_product_quick_ping_history(operator))
            print("NETCONSOLE_V2_QUICK_PING_HISTORY_PREVIEW; no read grant created.")
        elif args[0] == "--stage-history":
            stage_fixed_product_quick_ping_history(
                operator, review=print,
                confirm=lambda: input("Stage this exact read issuance? Type STAGE HISTORY: ") == "STAGE HISTORY",
            )
            print("NETCONSOLE_V2_QUICK_PING_HISTORY_INTENT_STAGED; separately confirm with --confirm-history.")
        else:
            approve_fixed_product_quick_ping_history(operator, confirm=confirm)
            print("NETCONSOLE_V2_QUICK_PING_HISTORY_APPROVED")
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_QUICK_PING_HISTORY_APPROVAL_UNCONFIRMED", file=sys.stderr)
        return 1
    return 0


def packaged_main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != _COMMAND or sys.argv[2] not in _MODES or not _local_console(packaged=True):
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main([sys.argv[2]])


if __name__ == "__main__":
    raise SystemExit(main())
