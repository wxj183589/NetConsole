"""Explicit local operator issuance of one protected, read-only History authorization."""

from collections.abc import Callable
from contextlib import ExitStack
import json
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
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import _hex, read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant

_INTENT = "product-quick-ping-history-issuance.json"
_INTENT_KIND = "netconsole-v2-product-quick-ping-history-issuance"
_INTENT_FIELDS = _HISTORY_FIELDS | {"destination_file_id", "issued_at_unix", "expires_at_unix"}


def _require_current_intent(record: dict) -> None:
    issued, expiry = record["issued_at_unix"], record["expires_at_unix"]
    if type(issued) is not int or type(expiry) is not int or not 0 < expiry - issued <= 3600 or not issued <= time() < expiry:
        raise PermissionError("Quick Ping History issuance intent is not current")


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


def main() -> int:
    if sys.platform != "win32" or sys.argv[1:] != ["--confirm-history"] or not sys.stdin.isatty():
        print("NETCONSOLE_V2_QUICK_PING_HISTORY_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1

    def confirm(approval: TrustedQuickPingCompletedReadApproval) -> bool:
        a, target = approval.admitted, approval.request
        print(f"Site {a.site_id}, source {target.source_id}/{target.generation_id}, "
              f"device {target.device_id}/{target.address_id} {target.role}, task {a.task_id}, session {a.session_id}")
        print(f"Original launch {approval.prior_launch_id}; committed Facts digest {approval.expected_facts_sha256}")
        return input("Permit read-only access to exactly this completed run? Type APPROVE HISTORY: ") == "APPROVE HISTORY"

    try:
        approve_fixed_product_quick_ping_history(_windows_operator_directory(), confirm=confirm)
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_QUICK_PING_HISTORY_APPROVAL_UNCONFIRMED", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_QUICK_PING_HISTORY_APPROVED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
