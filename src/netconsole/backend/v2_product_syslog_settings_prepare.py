"""Explicit local stopped-site Syslog configuration edit; never a collector approval or listener."""
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from netconsole.application.rail_transit.v2_integer_syslog_desktop import syslog_listener_revision
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    _MAX_MARKER, _no_live_journals, _ready_marker, _rollback_header, TrustedV2CatalogEnrollment,
)
from netconsole.repositories.v2_persistent_syslog_settings import save_stopped_syslog_settings
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import (
    _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root

_COMMAND = "--v2-syslog-settings-prepare"


def save_fixed_product_syslog_settings(
    operator: Path, settings: SyslogListenerConfig, *,
    review: Callable[[dict], None], confirm: Callable[[], bool],
) -> dict:
    """Save one selected site's settings while no collector or peer store writer owns it."""
    if type(settings) is not SyslogListenerConfig or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local operator Syslog settings required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        folder = f"catalog-control-{selection.site_id}" if selection.additive else "catalog-control"
        if selection.location.directory != operator / folder:
            raise PermissionError("Syslog settings require fixed selected control")
        with _protected_profile(selection.location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
                raise PermissionError("Syslog settings CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, selection.location.directory / "catalog-enrollment.json", receipt_hold)

            def read_receipt():
                return read_approved_catalog_receipt(
                    selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
                    additive=selection.additive,
                )

            receipt = read_receipt()
            if (receipt.primary_site_id is not None) != selection.additive or receipt.site_id != selection.site_id:
                raise PermissionError("Syslog settings receipt does not bind the selected site")
            enrollment = TrustedV2CatalogEnrollment(
                receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
                receipt.root_file_id, receipt.static_snapshot_sha256, receipt.primary_site_id,
                receipt.primary_ready_marker_sha256,
            )
            with pin_persistent_windows_root(receipt.root) as root, ExitStack() as pins:
                if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
                    raise PermissionError("Syslog settings DATA root identity changed")
                ids = {root.file_id}
                control_ids = {authority.file_id, selection_id, control.file_id, receipt_id}
                if len(control_ids) != 4 or root.volume_id == control.volume_id and ids & control_ids:
                    raise PermissionError("Syslog settings DATA and CONTROL aliases")

                def distinct(identity):
                    if identity in ids or root.volume_id == control.volume_id and identity in control_ids:
                        raise ValueError("Syslog settings DATA file alias")
                    ids.add(identity)

                def pin(path, *, folder=False, write=False):
                    handle, identity = _pin_raw_object(root, path, pins, directory=folder, write=write)
                    distinct(identity)
                    return handle, identity

                directory = root.canonical_root / str(receipt.site_id)
                marker, _ = pin(root.canonical_root / ".netconsole-v2-persistent")
                _ready_marker(enrollment, root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)),
                              root.volume_id, root.file_id, primary=selection.additive)
                if selection.additive:
                    primary = root.canonical_root / str(receipt.primary_site_id)
                    pin(primary, folder=True)
                    primary_ready, _ = pin(primary / "ready")
                    if root.api.snapshot_length(primary_ready, 0) != 0:
                        raise ValueError("primary site readiness invalid")
                _, site_id = pin(directory, folder=True)
                ready, _ = pin(directory / "ready")
                if root.api.snapshot_length(ready, 0) != 0:
                    raise ValueError("site readiness invalid")
                if selection.additive:
                    additive, _ = pin(directory / ".netconsole-v2-site-ready")
                    _ready_marker(enrollment, root.api.read_snapshot(additive, root.api.snapshot_length(additive, _MAX_MARKER)),
                                  root.volume_id, root.file_id)

                # Existing independently constructed guard; no create, no
                # override. Native write reservation excludes every collector
                # and stopped-copy lease for the duration of the transaction.
                guard, guard_id = pin(directory / PERSISTENT_COLLECTOR_GUARD_NAME, write=True)
                if root.api.snapshot_length(guard, 0) != 0:
                    raise ValueError("Syslog settings guard not empty")
                # Peer stores remain pinned read-share-only, and cleanly closed.
                for domain in ("dynamic", "tasks", "history"):
                    path = directory / (domain + ".sqlite3")
                    peer, _ = pin(path)
                    _no_live_journals(path)
                    _rollback_header(next(root.api.snapshot_chunks(peer, root.api.snapshot_length(peer, 1 << 50)), b""))
                path = directory / "static.sqlite3"
                static, identity = root.api.open_checked(path, pins, directory=False, read_control=True, pinned_index=True)
                root.acl.check(static, protected=False)
                static_id = bytes(identity.file_id).hex()
                if f"{int(identity.volume):016x}" != root.volume_id:
                    raise ValueError("Syslog settings Static crossed approved volume")
                distinct(static_id)
                _no_live_journals(path)
                _rollback_header(next(root.api.snapshot_chunks(static, root.api.snapshot_length(static, 1 << 50)), b""))
                result = {
                    "site_id": receipt.site_id, "root_volume_id": root.volume_id, "root_file_id": root.file_id,
                    "site_file_id": site_id, "static_file_id": static_id, "guard_file_id": guard_id,
                    "configuration": asdict(settings), "settings_revision": syslog_listener_revision(receipt.site_id, settings),
                }

                def review_and_confirm(old):
                    review({**result, "previous_configuration": None if old is None else asdict(old)})
                    return confirm()

                def recheck():
                    if read_fixed_catalog_selection(operator) != selection or read_receipt() != receipt:
                        raise PermissionError("Syslog settings enrollment changed during review")
                    if root.api.snapshot_length(guard, 0) != 0:
                        raise PermissionError("Syslog settings guard changed during review")

                save_stopped_syslog_settings(
                    directory, receipt.site_id, settings, confirm=review_and_confirm, before_commit=recheck,
                )
                return result


def _valid_args(args: list[str]) -> bool:
    return (
        len(args) == 9 and args[0] == "--confirm-save"
        and args[1::2] == ["--address", "--port", "--tcp-enabled", "--udp-enabled"]
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not _valid_args(args) or not _local_console(packaged=False):
        print("NETCONSOLE_V2_SYSLOG_SETTINGS_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    try:
        if re.fullmatch(r"[1-9][0-9]{0,4}", args[4]) is None or args[6] not in {"0", "1"} or args[8] not in {"0", "1"}:
            raise ValueError("invalid listener port or protocol flags")
        settings = SyslogListenerConfig(args[2], int(args[4]), args[6] == "1", args[8] == "1")
        print("Stop and drain all collection and close NetConsole before saving. No listener or approval is created.")
        result = save_fixed_product_syslog_settings(
            _windows_operator_directory(), settings,
            review=lambda scope: print(json.dumps(scope, ensure_ascii=True, sort_keys=True)),
            confirm=lambda: input("Confirm stopped and drained site; save this exact configuration? Type SAVE: ") == "SAVE",
        )
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError, EOFError):
        print("NETCONSOLE_V2_SYSLOG_SETTINGS_UNCONFIRMED; retain evidence and verify before retry.", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_SYSLOG_SETTINGS_SAVED " + json.dumps(result, sort_keys=True))
    return 0


def packaged_main() -> int:
    args = sys.argv[1:]
    if not args or args[0] != _COMMAND or not _valid_args(args[1:]) or not _local_console(packaged=True):
        print("NETCONSOLE_V2_SYSLOG_SETTINGS_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        print("NETCONSOLE_V2_SYSLOG_SETTINGS_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
