"""Independent local operator approval of one exact native Syslog run; no listener."""

from contextlib import ExitStack, contextmanager
import json
import os
import re
from sqlite3 import DatabaseError
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _GUARD
from netconsole.application.rail_transit.v2_integer_syslog_desktop import syslog_listener_revision
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend import v2_product_syslog_approval as approval
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_intent import _console_id
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_native_syslog_listener_settings, require_unused_native_syslog_scope,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _MAX_PRODUCT_GRANT
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.storage.v2_operator_evidence_profile import create_syslog_evidence_profile

_COMMAND = "--v2-syslog-prepare"
_MODES = ("--preview-run", "--confirm-run", "--prepare-evidence")
_REVISION_FILE = "product-syslog-approval.json"
_RUN_NAME = re.compile(r"run-([1-9][0-9]*)-session-([1-9][0-9]*)-stream-([1-9][0-9]*)")


def _absent(root, path, *, directory=False):
    with ExitStack() as held:
        try:
            _pin_raw_object(root, path, held, directory=directory)
        except FileNotFoundError:
            return
    raise FileExistsError("Syslog scope or protected approval already occupied")


def _configuration(site):
    address, port, tcp, udp = read_native_syslog_listener_settings(site)
    return SyslogListenerConfig(address, port, tcp, udp)


@contextmanager
def _scope(operator, request):
    if type(request) is not IntegerSyslogRawAdmission or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("explicit fixed native Syslog operator required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.site_id != request.site_id or selection.location.directory != operator / "catalog-control":
            raise PermissionError("Syslog requires fixed primary selection")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", receipt_hold)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=request.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if receipt.primary_site_id is not None or receipt.site_id != request.site_id or (
                receipt.root.is_relative_to(location.directory) or location.directory.is_relative_to(receipt.root)
            ):
                raise PermissionError("Syslog requires independent primary receipt")
            enrollment = TrustedV2CatalogEnrollment(
                receipt.root, receipt.site_id, receipt.ready_marker_sha256,
                receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
            )
            with (
                _hold_product_grant(selection, receipt, filename=launch._FILENAME, kind=launch._KIND,
                                    fields=launch._FIELDS) as (ticket, _),
                open_pinned_catalog_scope(enrollment) as site,
                pin_persistent_windows_root(receipt.root) as root,
                _protected_profile(location.directory / "syslog-evidence") as proof,
                ExitStack() as pins,
            ):
                launch_id = ticket["launch_id"]
                if not _hex(launch_id, 32) or launch_id == "0"*32 or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
                    raise PermissionError("Syslog launch differs from enrolled site")
                launch._require_current(ticket)
                claim = location.directory / f"product-native-launch-{launch_id}-consumed.proof"
                if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
                    raise PermissionError("Syslog DATA root identity changed")
                if site.directory != receipt.root / str(request.site_id) or site.site_id != request.site_id:
                    raise PermissionError("Syslog DATA site changed")
                leaf = site.directory
                _, leaf_id = _pin_raw_object(root, leaf, pins, directory=True)
                guard, guard_id = _pin_raw_object(root, leaf / _GUARD, pins)
                if root.api.snapshot_length(guard, 0) != 0:
                    raise PermissionError("Syslog collector guard not empty")
                _, raw_id = _pin_raw_object(root, leaf / "raw", pins, directory=True)
                _, static_id = _pin_raw_object(root, leaf / "static.sqlite3", pins)
                _, history_id = _pin_raw_object(root, leaf / "history.sqlite3", pins)
                ids = {root.file_id, leaf_id, guard_id, raw_id, static_id, history_id}
                control_ids = {authority.file_id, control.file_id, selection_id, receipt_id, proof.file_id}
                if len(ids) != 6 or len(control_ids) != 5 or proof.volume_id != control.volume_id or (
                    root.volume_id == control.volume_id and ids & control_ids
                ):
                    raise PermissionError("Syslog DATA/CONTROL objects alias")
                config = _configuration(site)
                revision = syslog_listener_revision(site.site_id, config)
                base = dict(schema=1, site_id=str(receipt.site_id), root_volume_id=root.volume_id,
                            root_file_id=root.file_id, ready_marker_sha256=receipt.ready_marker_sha256,
                            settings_revision=revision)
                record = dict(
                    base, kind=approval._KIND, launch_id=launch_id, run_id=request.run_id,
                    session_id=request.session_id, raw_stream_id=request.raw_stream_id,
                    guard_file_id=guard_id, raw_layer_id=raw_id, static_file_id=static_id,
                    history_file_id=history_id, evidence_volume_id=proof.volume_id, evidence_file_id=proof.file_id,
                )
                revision_record = dict(base, kind="netconsole-v2-product-syslog-approval")
                stream = leaf / "raw" / "syslog"

                def recheck():
                    launch._require_current(ticket)
                    _absent(control, claim)
                    _absent(control, location.directory / approval._FILENAME)
                    if _configuration(site) != config:
                        raise PermissionError("Syslog saved listener changed")
                    require_unused_native_syslog_scope(site, request.run_id, request.session_id, request.raw_stream_id)
                    with ExitStack() as stream_hold:
                        try:
                            _pin_raw_object(root, stream, stream_hold, directory=True)
                        except FileNotFoundError:
                            return
                        # Raw may exist before a segment ever reaches History.
                        # Compare identities even when the old run directory has
                        # a different composite name; don't read message bytes.
                        for old in stream.iterdir():
                            match = _RUN_NAME.fullmatch(old.name)
                            if match and any(
                                old_id == str(new_id) for old_id, new_id in zip(match.groups(), (
                                    request.run_id, request.session_id, request.raw_stream_id,
                                ), strict=True)
                            ):
                                raise FileExistsError("Syslog Raw run/session/stream identity already occupied")

                # Reuse an already valid exact revision grant, never overwrite
                # or adopt malformed/partial files from an interrupted attempt.
                existing_revision = None
                try:
                    with _hold_product_grant(
                        selection, receipt, filename=_REVISION_FILE, kind=revision_record["kind"],
                        fields=set(revision_record),
                    ) as (existing, _):
                        if existing != revision_record:
                            raise PermissionError("Syslog saved revision differs from prior approval")
                        # Keep the revision object pinned through the grant publication.
                        _, revision_id = _pin_raw_object(control, location.directory / _REVISION_FILE, pins)
                        if revision_id in ids | control_ids:
                            raise PermissionError("Syslog revision object aliases pinned scope")
                        control_ids.add(revision_id)
                        existing_revision = revision_id
                except FileNotFoundError:
                    _absent(control, location.directory / _REVISION_FILE)
                recheck()
                yield selection, receipt, control, config, record, revision_record, existing_revision, ids | control_ids, recheck


def _description(receipt, config, record):
    return (
        f"Site {receipt.site_id}; root {json.dumps(str(receipt.root))}; launch {record['launch_id']}; "
        f"run {record['run_id']}, session {record['session_id']}, Raw stream {record['raw_stream_id']}\n"
        f"Saved listener {config.address}:{config.port}; TCP={config.tcp_enabled}; UDP={config.udp_enabled}.\n"
        "Approving grants this exact future product listener only; no socket is opened now. "
        "Incoming sources are mapped by existing Static management IP, not an assumed device."
    )


def preview_fixed_product_syslog_run(operator, request):
    with _scope(operator, request) as (_s, receipt, _c, config, record, *_rest):
        return _description(receipt, config, record)


def _publish(control, path, record, forbidden):
    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    if len(payload) > _MAX_PRODUCT_GRANT:
        raise ValueError("Syslog grant too large")
    with ExitStack() as writers:
        handle, identity = _create_file(control, path, writers, forbidden)
        _write_marker_handle(handle, payload)
    with ExitStack() as readers:
        handle, reopened = _pin_raw_object(control, path, readers)
        if identity != reopened or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
            raise PermissionError("Syslog grant native flush/readback unconfirmed")
    return identity


def confirm_fixed_product_syslog_run(operator, request, *, review, confirm):
    with _scope(operator, request) as (selection, receipt, control, config, record, revision, existing, forbidden, recheck):
        review(_description(receipt, config, record))
        if confirm() is not True:
            raise PermissionError("explicit Syslog listener/run confirmation required")
        if (
            read_fixed_catalog_selection(operator) != selection
            or read_approved_catalog_receipt(selection.location, expected_site_id=request.site_id,
                                            expected_site_schema=_SCHEMA_VERSION) != receipt
        ):
            raise PermissionError("Syslog enrollment changed during review")
        recheck()
        profile = selection.location.directory
        with ExitStack() as held:
            if existing is None:
                expected = _publish(control, profile / _REVISION_FILE, revision, forbidden)
                _, actual = _pin_raw_object(control, profile / _REVISION_FILE, held)
                if actual != expected:
                    raise PermissionError("Syslog revision identity changed")
                forbidden.add(expected)
            # Existing exact revision is already held by _scope.
            with _hold_product_grant(selection, receipt, filename=_REVISION_FILE,
                                    kind=revision["kind"], fields=set(revision)) as (current, _):
                if current != revision:
                    raise PermissionError("Syslog revision bytes changed")
                recheck()
                _publish(control, profile / approval._FILENAME, record, forbidden)
        return record["launch_id"]



def prepare_fixed_syslog_evidence(operator, *, review, confirm):
    """Provision only a fresh protected CONTROL subdirectory, not a grant."""
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local operator required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("Syslog evidence requires selected primary")
        with _protected_profile(selection.location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
                raise PermissionError("Syslog evidence CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, selection.location.directory / "catalog-enrollment.json", receipt_hold)
            receipt = read_approved_catalog_receipt(
                selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if (
                receipt.primary_site_id is not None or receipt.site_id != selection.site_id
                or receipt.root.is_relative_to(selection.location.directory)
                or selection.location.directory.is_relative_to(receipt.root)
            ):
                raise PermissionError("Syslog evidence requires independent primary receipt")
            forbidden = {authority.file_id, control.file_id, selection_id, receipt_id, receipt.root_file_id}
            if len(forbidden) != 5:
                raise PermissionError("Syslog evidence CONTROL aliases enrolled DATA")
            path = selection.location.directory / "syslog-evidence"
            _absent(control, path, directory=True)
            review(f"Site {receipt.site_id}; create new protected Syslog evidence directory only: {json.dumps(str(path))}")
            if confirm() is not True:
                raise PermissionError("explicit evidence profile creation required")
            if (
                read_fixed_catalog_selection(operator) != selection
                or read_approved_catalog_receipt(selection.location, expected_site_id=selection.site_id,
                                                expected_site_schema=_SCHEMA_VERSION) != receipt
            ):
                raise PermissionError("Syslog evidence enrollment changed during review")
            _absent(control, path, directory=True)
            return create_syslog_evidence_profile(control, forbidden=forbidden)

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        return 1
    try:
        operator = _windows_operator_directory()
        if args[0] == "--prepare-evidence":
            volume, identity = prepare_fixed_syslog_evidence(
                operator, review=print,
                confirm=lambda: input("Create protected evidence directory? Type CREATE EVIDENCE: ") == "CREATE EVIDENCE",
            )
            print(f"NETCONSOLE_V2_SYSLOG_EVIDENCE_READY volume={volume} identity={identity}; no grant or collection.")
            return 0
        selected = read_fixed_catalog_selection(operator)
        request = IntegerSyslogRawAdmission(selected.site_id, _console_id("Unused run ID: "),
                                            _console_id("Unused session ID: "), _console_id("Unused Raw stream ID: "))
        if args[0] == "--preview-run":
            print(preview_fixed_product_syslog_run(operator, request))
        else:
            launch_id = confirm_fixed_product_syslog_run(
                operator, request, review=print,
                confirm=lambda: input("Approve this exact future Syslog listener? Type APPROVE SYSLOG: ") == "APPROVE SYSLOG",
            )
            print(f"NETCONSOLE_V2_SYSLOG_APPROVED launch={launch_id}; no collection started.")
    except (OSError, ValueError, TypeError, RuntimeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_SYSLOG_PREPARATION_UNCONFIRMED; verify prerequisites, preserve existing/partial grant.", file=sys.stderr)
        return 1
    return 0


def packaged_main():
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
