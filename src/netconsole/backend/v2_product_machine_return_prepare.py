"""Explicit stopped local operator preparation for collection result return.

This issues neither acquisition nor Static-write authority. No supplied site,
source ID, destination path, environment override or Renderer action can mint
the protected grant.
"""
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import sqlite3
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_machine_return_approval import _approval_bytes, _RETURN_GRANT, _LLDP_RETURN_GRANT, _OPTICAL_RETURN_GRANT
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.application.rail_transit.v2_static_catalog_publish import open_static_export_destination
from netconsole.backend.v2_product_native_launch_prepare import _local_console, _require_absent
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.storage.v2_catalog_operator_receipt import (
    _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)

_COMMAND = "--v2-machine-return-prepare"
_MODE = "--confirm-return-approval"
_OPTICAL_MODE = "--confirm-optical-return-approval"
_LLDP_MODE = "--confirm-lldp-return-approval"
_LIMIT = 4096


def _single_source(site):
    with closing(site._open("static")) as db:
        scopes = db.execute(
            "SELECT source_id,generation_id FROM source_generations ORDER BY source_id,generation_id LIMIT 2",
        ).fetchall()
    if len(scopes) != 1:
        raise PermissionError("machine return requires exactly one enrolled source generation")
    return scopes[0]


def prepare_fixed_machine_return_approval(operator: Path, *, review, confirm, lldp: bool = False, optical: bool = False) -> dict:
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed native operator profile required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        folder = f"catalog-control-{selection.site_id}" if selection.additive else "catalog-control"
        if selection.location.directory != operator / folder:
            raise PermissionError("machine return requires fixed selected CONTROL profile")
        with _protected_profile(selection.location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
                raise PermissionError("machine return selected CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, selection.location.directory / "catalog-enrollment.json", receipt_hold)
            def current_receipt():
                return read_approved_catalog_receipt(
                    selection.location, expected_site_id=selection.site_id,
                    expected_site_schema=_SCHEMA_VERSION, additive=selection.additive,
                )
            receipt = current_receipt()
            enrollment = TrustedV2CatalogEnrollment(
                receipt.root, receipt.site_id, receipt.ready_marker_sha256,
                receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
                receipt.primary_site_id, receipt.primary_ready_marker_sha256,
            )
            with open_pinned_catalog_scope(enrollment) as site, open_static_export_destination(operator, receipt.root) as destination:
                source_id, generation_id = _single_source(site)
                ticket = operator / (_OPTICAL_RETURN_GRANT if optical else _LLDP_RETURN_GRANT if lldp else _RETURN_GRANT)
                _require_absent(authority, ticket)
                raw = _approval_bytes(destination, enrollment, source_id, generation_id, lldp=lldp, optical=optical)
                if len(raw) > _LIMIT:
                    raise ValueError("machine return grant exceeds its bounded size")
                record = json.loads(raw)
                review(json.loads(raw))
                if confirm() is not True:
                    raise PermissionError("explicit machine return operator approval is required")
                if (
                    read_fixed_catalog_selection(operator) != selection or current_receipt() != receipt
                    or _single_source(site) != (source_id, generation_id)
                ):
                    raise PermissionError("machine return enrollment changed during review")
                _require_absent(authority, ticket)
                with ExitStack() as writer:
                    handle, grant_id = _create_file(authority, ticket, writer, {
                        authority.file_id, selection_id, control.file_id, receipt_id,
                        receipt.root_file_id, destination.file_id,
                    })
                    _write_marker_handle(handle, raw)
                with ExitStack() as verification:
                    handle, reopened = _pin_raw_object(authority, ticket, verification)
                    if reopened != grant_id or authority.api.read_snapshot(
                        handle, authority.api.snapshot_length(handle, _LIMIT),
                    ) != raw:
                        raise ValueError("machine return approval readback unconfirmed")
                return record


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([_MODE], [_LLDP_MODE], [_OPTICAL_MODE]) or not _local_console(packaged=False):
        print("NETCONSOLE_V2_MACHINE_RETURN_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    try:
        lldp = args == [_LLDP_MODE]
        optical = args == [_OPTICAL_MODE]
        scope = "FIT-AP optical result return and verified receipt-bound import" if optical else "switch LLDP result return and verified receipt-bound import" if lldp else "AC/FIT-AP and switch-port result return"
        word = "APPROVE OPTICAL RETURN" if optical else "APPROVE LLDP RETURN" if lldp else "APPROVE RETURN"
        print(f"Stop/drain collectors and close NetConsole. This grants only completed {scope}.")
        record = prepare_fixed_machine_return_approval(
            _windows_operator_directory(),
            review=lambda scope: print(json.dumps(scope, ensure_ascii=True, sort_keys=True)),
            confirm=lambda: input(f"Approve this exact site, source and destination? Type {word}: ") == word,
            lldp=lldp, optical=optical,
        )
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError, EOFError):
        print("NETCONSOLE_V2_MACHINE_RETURN_APPROVAL_UNCONFIRMED; retain existing evidence.", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_MACHINE_RETURN_APPROVAL_SAVED " + json.dumps(record, ensure_ascii=True, sort_keys=True))
    return 0


def packaged_main() -> int:
    args = sys.argv[1:]
    if args not in ([_COMMAND, _MODE], [_COMMAND, _LLDP_MODE], [_COMMAND, _OPTICAL_MODE]) or not _local_console(packaged=True):
        print("NETCONSOLE_V2_MACHINE_RETURN_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        print("NETCONSOLE_V2_MACHINE_RETURN_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
