"""Explicit local operator publication of one independently retained closed Syslog segment."""

from collections.abc import Callable
from pathlib import Path
from sqlite3 import DatabaseError
import sys
from time import time

from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    PublishedSyslogFact,
    TrustedPersistentSyslogHistory,
    publish_closed_syslog_history,
    read_closed_syslog_history,
)
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence
from netconsole.backend.v2_product_syslog_history_approval import _FIELDS, _decode_syslog_native_binding
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-syslog-projection-approval.json"
_KIND = "netconsole-v2-product-syslog-projection-approval"
_PROJECTION_FIELDS = _FIELDS | {"issued_at_unix", "expires_at_unix"}


def _current_intent(grant: dict) -> None:
    issued, expiry = grant["issued_at_unix"], grant["expires_at_unix"]
    if type(issued) is not int or type(expiry) is not int or not 0 < expiry - issued <= 3600 or not issued <= time() < expiry:
        raise PermissionError("Syslog projection approval is not current")


def project_fixed_product_syslog_segment(
    operator: Path, *, confirm: Callable[[str, TrustedPersistentSyslogHistory], bool],
) -> tuple[PublishedSyslogFact, ...]:
    """Project one approved segment, not a run or implicit History read.

    The separate protected owner record is mandatory even when a capture or
    History-read grant exists. Keep its native read handle through the bounded
    transaction. The original native close and segment proof must both match,
    including the permitted sequence/count, before writing any Facts.
    """
    selection = read_fixed_catalog_selection(operator)
    if selection.additive:
        raise PermissionError("Syslog projection requires the fixed primary site")
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    with _hold_product_grant(
        selection, receipt, filename=_FILENAME, kind=_KIND, fields=_PROJECTION_FIELDS,
    ) as (grant, _control):
        _current_intent(grant)
        raw, location = _decode_syslog_native_binding(selection, receipt, grant)
        capture = grant["capture_launch_id"]
        segment_id, first_sequence = (decode_id(grant[key]) for key in ("segment_id", "first_sequence"))
        count = grant["count"]
        if type(count) is not int or not 1 <= count <= 64:
            raise ValueError("invalid approved Syslog projection count")
        evidence = ProtectedSyslogSegmentEvidence(raw, location, capture)
        evidence.verify_binding(raw, capture)
        static_id, history_id = grant["static_file_id"], grant["history_file_id"]
        closed = evidence.read_close(static_file_id=static_id, history_file_id=history_id)
        segment = evidence.read(segment_id)
        if (segment.slot.first_sequence, segment.seal.count) != (first_sequence, count):
            raise PermissionError("Syslog segment does not match its approved sequence range")
        approval = TrustedPersistentSyslogHistory(segment.slot, segment.seal, closed, static_id, history_id)
        if confirm(capture, approval) is not True:
            raise PermissionError("Syslog projection requires explicit operator confirmation")
        _current_intent(grant)
        # No capture, implicit grant issuance, run scan or automatic retry.
        facts = publish_closed_syslog_history(approval)
        if read_closed_syslog_history(approval) != facts:
            raise RuntimeError("Syslog projection committed Fact readback is unconfirmed")
        return facts


def main() -> int:
    if sys.platform != "win32" or sys.argv[1:] != ["--confirm-projection"] or not sys.stdin.isatty():
        print("NETCONSOLE_V2_SYSLOG_PROJECTION_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1

    def confirm(capture: str, approval: TrustedPersistentSyslogHistory) -> bool:
        slot = approval.slot
        scope = slot.scope
        print(f"Site {scope.site_id}; original launch {capture}; run {scope.run_id}; "
              f"session {scope.session_id}; stream {scope.raw_stream_id}; segment {slot.segment_id}")
        print(f"Records {slot.first_sequence} through {slot.first_sequence + approval.seal.count - 1}")
        return input("Publish Facts for exactly this closed segment? Type PROJECT SYSLOG: ") == "PROJECT SYSLOG"

    try:
        facts = project_fixed_product_syslog_segment(_windows_operator_directory(), confirm=confirm)
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_SYSLOG_PROJECTION_UNCONFIRMED", file=sys.stderr)
        return 1
    print(f"NETCONSOLE_V2_SYSLOG_PROJECTION_VERIFIED {len(facts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
