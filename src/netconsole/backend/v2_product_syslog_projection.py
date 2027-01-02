"""Explicit local operator publication of one independently retained closed Syslog segment."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
from sqlite3 import DatabaseError
import sys
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    PublishedSyslogFact,
    TrustedPersistentSyslogHistory,
    _held_projection,
    publish_closed_syslog_history,
    read_closed_syslog_history,
)
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.backend.v2_product_syslog_approval import (
    _FIELDS as _NATIVE_FIELDS,
    _FILENAME as _NATIVE_FILENAME,
    _KIND as _NATIVE_KIND,
)
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence
from netconsole.backend.v2_product_syslog_history_approval import _FIELDS, _decode_syslog_native_binding
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import _hex, read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant

_FILENAME = "product-syslog-projection-approval.json"
_KIND = "netconsole-v2-product-syslog-projection-approval"
_WITNESS_FIELDS = {
    "run_directory_id", "raw_file_id", "receipt_file_id", "raw_sha256", "receipt_sha256",
    "closed_marker_id", "closed_marker_sha256", "closed_chain_sha256",
}
_PROJECTION_FIELDS = _FIELDS | _WITNESS_FIELDS | {"issued_at_unix", "expires_at_unix"}
_COMMAND = "--v2-syslog-projection"
_TTL = 900


def _current_intent(grant: dict) -> None:
    issued, expiry = grant["issued_at_unix"], grant["expires_at_unix"]
    if type(issued) is not int or type(expiry) is not int or not 0 < expiry - issued <= 3600 or not issued <= time() < expiry:
        raise PermissionError("Syslog projection approval is not current")


def _selected(operator: Path):
    selection = read_fixed_catalog_selection(operator)
    if selection.additive:
        raise PermissionError("Syslog projection requires the fixed primary site")
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    return selection, receipt


def _witness(approval: TrustedPersistentSyslogHistory) -> dict:
    slot, seal, close = approval.slot, approval.seal, approval.close
    return {
        "run_directory_id": slot.run_directory_id, "raw_file_id": slot.raw_file_id,
        "receipt_file_id": slot.receipt_file_id, "raw_sha256": seal.raw_sha256,
        "receipt_sha256": seal.receipt_sha256, "closed_marker_id": close.marker_file_id,
        "closed_marker_sha256": close.marker_sha256, "closed_chain_sha256": close.chain_sha256,
    }


def _closed_segment(selection, receipt, grant: dict, segment_id: int) -> TrustedPersistentSyslogHistory:
    raw, location = _decode_syslog_native_binding(selection, receipt, grant)
    capture = grant["capture_launch_id"]
    evidence = ProtectedSyslogSegmentEvidence(raw, location, capture)
    evidence.verify_binding(raw, capture)
    static_id, history_id = grant["static_file_id"], grant["history_file_id"]
    closed = evidence.read_close(static_file_id=static_id, history_file_id=history_id)
    segment = evidence.read(segment_id)
    return TrustedPersistentSyslogHistory(segment.slot, segment.seal, closed, static_id, history_id)


@contextmanager
def _native_candidate(operator: Path, capture: str, segment_id: int):
    """Inspect exactly the retained native-run approval and one closed segment."""
    if not _hex(capture, 32):
        raise ValueError("exact original Syslog launch required")
    require_id(segment_id)
    selection, receipt = _selected(operator)
    with _hold_product_grant(
        selection, receipt, filename=_NATIVE_FILENAME, kind=_NATIVE_KIND, fields=_NATIVE_FIELDS,
    ) as (native, control):
        if native["launch_id"] != capture:
            raise PermissionError("original native Syslog approval differs from requested capture")
        # Reuse only the original protected scope, not current listener settings
        # or mutable DATA discoveries. The operator explicitly selects one ID.
        grant = {key: native[key] for key in _FIELDS & _NATIVE_FIELDS}
        grant.update(kind=_KIND, capture_launch_id=capture,
                     static_snapshot_sha256=receipt.static_snapshot_sha256, segment_id=encode_id(segment_id))
        approval = _closed_segment(selection, receipt, grant, segment_id)
        # This uses the existing stopped-site native lease and cold Raw
        # verifier with writer=False. It does not publish or require Facts.
        with _held_projection(approval, writer=False):
            pass
        grant.update(first_sequence=encode_id(approval.slot.first_sequence), count=approval.seal.count, **_witness(approval))
        yield selection, receipt, control, grant, approval


def preview_fixed_product_syslog_segment(
    operator: Path, capture: str, segment_id: int,
) -> TrustedPersistentSyslogHistory:
    """Preview the exact independently retained closed proof, no DATA or CONTROL writes."""
    with _native_candidate(operator, capture, segment_id) as (_selection, _receipt, _control, _grant, approval):
        return approval


def stage_fixed_product_syslog_projection(
    operator: Path, capture: str, segment_id: int, *,
    confirm: Callable[[str, TrustedPersistentSyslogHistory], bool],
) -> TrustedPersistentSyslogHistory:
    """Explicit CREATE_NEW projection approval; never overwrites the original or an old/partial grant."""
    with _native_candidate(operator, capture, segment_id) as (selection, receipt, control, grant, approval):
        if confirm(capture, approval) is not True:
            raise PermissionError("Syslog projection staging requires explicit operator confirmation")
        if _selected(operator) != (selection, receipt) or _closed_segment(selection, receipt, grant, segment_id) != approval:
            raise PermissionError("Syslog projection scope changed during operator confirmation")
        with _held_projection(approval, writer=False):
            pass
        issued = int(time())
        grant.update(issued_at_unix=issued, expires_at_unix=issued + _TTL)
        _current_intent(grant)
        if grant.keys() != _PROJECTION_FIELDS:
            raise ValueError("incomplete Syslog projection approval")
        data = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(data) > _MAX_PRODUCT_GRANT:
            raise ValueError("Syslog projection approval exceeds its bound")
        path = selection.location.directory / _FILENAME
        forbidden = {
            selection.location.file_id, receipt.root_file_id, grant["guard_file_id"], grant["raw_layer_id"],
            grant["static_file_id"], grant["history_file_id"], grant["evidence_file_id"],
            *(grant[key] for key in ("run_directory_id", "raw_file_id", "receipt_file_id", "closed_marker_id")),
        }
        with ExitStack() as writer:
            handle, file_id = _create_file(control, path, writer, forbidden)
            _write_marker_handle(handle, data)
        with ExitStack() as reader:
            handle, reopened = _pin_raw_object(control, path, reader)
            if reopened != file_id or control.api.read_snapshot(
                handle, control.api.snapshot_length(handle, _MAX_PRODUCT_GRANT),
            ) != data:
                raise RuntimeError("Syslog projection approval readback is unconfirmed")
        return approval


def project_fixed_product_syslog_segment(
    operator: Path, *, confirm: Callable[[str, TrustedPersistentSyslogHistory], bool],
) -> tuple[PublishedSyslogFact, ...]:
    """Project one independently approved segment, not a run or implicit History read."""
    selection, receipt = _selected(operator)
    with _hold_product_grant(
        selection, receipt, filename=_FILENAME, kind=_KIND, fields=_PROJECTION_FIELDS,
    ) as (grant, _control):
        _current_intent(grant)
        capture = grant["capture_launch_id"]
        segment_id, first_sequence = (decode_id(grant[key]) for key in ("segment_id", "first_sequence"))
        count = grant["count"]
        if type(count) is not int or not 1 <= count <= 64:
            raise ValueError("invalid approved Syslog projection count")
        approval = _closed_segment(selection, receipt, grant, segment_id)
        if ((approval.slot.first_sequence, approval.seal.count) != (first_sequence, count)
                or _witness(approval) != {key: grant[key] for key in _WITNESS_FIELDS}):
            raise PermissionError("Syslog segment differs from the approved sequence range or closed proof")
        if confirm(capture, approval) is not True:
            raise PermissionError("Syslog projection requires explicit operator confirmation")
        _current_intent(grant)
        # No capture, implicit grant issuance, run scan or automatic retry.
        facts = publish_closed_syslog_history(approval)
        if read_closed_syslog_history(approval) != facts:
            raise RuntimeError("Syslog projection committed Fact readback is unconfirmed")
        return facts


def _show(capture: str, approval: TrustedPersistentSyslogHistory) -> None:
    slot = approval.slot
    scope = slot.scope
    print(f"Site {scope.site_id}; original launch {capture}; run {scope.run_id}; "
          f"session {scope.session_id}; stream {scope.raw_stream_id}; segment {slot.segment_id}")
    print(f"Records {slot.first_sequence} through {slot.first_sequence + approval.seal.count - 1}")


def _operator_required() -> int:
    print("NETCONSOLE_V2_SYSLOG_PROJECTION_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not _local_console(packaged=False):
        return _operator_required()
    try:
        operator = _windows_operator_directory()
        if len(args) == 3 and args[0] in {"--preview-projection", "--prepare-projection"}:
            capture, segment = args[1:]
            if not 1 <= len(segment) <= 19 or not segment.isascii() or not segment.isdecimal() or segment.startswith("0"):
                raise ValueError("canonical integer segment required")
            segment_id = require_id(int(segment))
            if args[0] == "--preview-projection":
                _show(capture, preview_fixed_product_syslog_segment(operator, capture, segment_id))
                print("NETCONSOLE_V2_SYSLOG_PROJECTION_PREVIEW_VERIFIED")
            else:
                def confirm_stage(launch, approval):
                    _show(launch, approval)
                    return input("Stage approval for exactly this segment? Type PREPARE SYSLOG: ") == "PREPARE SYSLOG"
                stage_fixed_product_syslog_projection(operator, capture, segment_id, confirm=confirm_stage)
                print("NETCONSOLE_V2_SYSLOG_PROJECTION_APPROVAL_STAGED")
        elif args == ["--confirm-projection"]:
            def confirm(launch, approval):
                _show(launch, approval)
                return input("Publish Facts for exactly this closed segment? Type PROJECT SYSLOG: ") == "PROJECT SYSLOG"
            facts = project_fixed_product_syslog_segment(operator, confirm=confirm)
            print(f"NETCONSOLE_V2_SYSLOG_PROJECTION_VERIFIED {len(facts)}")
        else:
            return _operator_required()
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_SYSLOG_PROJECTION_UNCONFIRMED; preserve existing and partial approvals.", file=sys.stderr)
        return 1
    return 0


def packaged_main() -> int:
    if sys.argv[1:2] != [_COMMAND] or not _local_console(packaged=True):
        return _operator_required()
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return _operator_required()
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(sys.argv[2:])


if __name__ == "__main__":
    raise SystemExit(main())
