"""Independent local operator first-source enrollment; no collector grant or run."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _create_empty_collector_guard
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _DATA_LAYERS, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    _MAX_MARKER, _no_live_journals, _ready_marker, _rollback_header, TrustedV2CatalogEnrollment,
)
from netconsole.repositories.v2_persistent_collector_source import (
    FirstCollectorSource, SourceDeviceReview, register_first_collector_source, require_unused_peer_stores,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root


@dataclass(frozen=True, slots=True)
class FirstSourceResult:
    site_id: int
    root_volume_id: str
    root_file_id: str
    site_file_id: str
    static_file_id: str
    guard_file_id: str
    source_id: int
    generation_id: int
    device_id: int
    local_device_id: int


def prepare_first_product_collector_source(
    operator: Path, request: FirstCollectorSource, *,
    review: Callable[[dict], None], confirm: Callable[[], bool],
) -> FirstSourceResult:
    """One-time fresh-site identity provisioning; explicit native operator only."""
    if type(request) is not FirstCollectorSource or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("explicit fixed local operator source registration required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("only the independently enrolled primary site is supported")
        with _protected_profile(selection.location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
                raise ValueError("collector source operator control identity changed")
            _pin_raw_object(control, selection.location.directory / "catalog-enrollment.json", receipt_hold)
            receipt = read_approved_catalog_receipt(
                selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            enrollment = TrustedV2CatalogEnrollment(
                receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
                receipt.root_file_id, receipt.static_snapshot_sha256,
            )
            if receipt.primary_site_id is not None or receipt.site_id != selection.site_id:
                raise PermissionError("only primary site source registration is supported")
            with pin_persistent_windows_root(receipt.root) as root, ExitStack() as data_hold:
                if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
                    raise ValueError("collector source root differs from independent enrollment")
                directory = receipt.root / str(receipt.site_id)
                identities = {root.file_id}

                def pin(path: Path, *, folder=False, guard=False) -> tuple[int, str]:
                    handle, identity = _pin_raw_object(root, path, data_hold, directory=folder, write=guard)
                    if identity in identities:
                        raise ValueError("collector source registration contains aliased DATA files")
                    identities.add(identity)
                    return handle, identity

                marker, _ = pin(receipt.root / ".netconsole-v2-persistent")
                _ready_marker(enrollment, root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)),
                              root.volume_id, root.file_id)
                _, site_id = pin(directory, folder=True)
                ready, _ = pin(directory / "ready")
                if root.api.snapshot_length(ready, 0) != 0:
                    raise ValueError("invalid site readiness marker")
                for layer in _DATA_LAYERS:
                    pin(directory / layer, folder=True)

                def require_empty_layers():
                    if any(next((directory / layer).iterdir(), None) is not None for layer in _DATA_LAYERS):
                        raise ValueError("source registration requires unused Raw/Facts/Derived/Archive")

                require_empty_layers()
                for domain in ("dynamic", "tasks", "history"):
                    path = directory / (domain + ".sqlite3")
                    handle, _ = pin(path)
                    _no_live_journals(path)
                    _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
                path = directory / "static.sqlite3"
                handle, identity = root.api.open_checked(path, data_hold, directory=False, read_control=True, pinned_index=True)
                root.acl.check(handle, protected=False)
                static_id = bytes(identity.file_id).hex()
                if f"{int(identity.volume):016x}" != root.volume_id or static_id in identities:
                    raise ValueError("collector source Static native identity changed")
                identities.add(static_id)
                _no_live_journals(path)
                _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))

                guard_path = directory / PERSISTENT_COLLECTOR_GUARD_NAME
                guard_id = None
                try:
                    guard, guard_id = pin(guard_path, guard=True)
                except FileNotFoundError:
                    pass
                else:
                    if root.api.snapshot_length(guard, 0) != 0:
                        raise ValueError("existing collector guard is not empty")
                require_unused_peer_stores(directory, receipt.site_id)

                def review_and_confirm(device: SourceDeviceReview) -> bool:
                    review({
                        "site_id": receipt.site_id, "root_volume_id": root.volume_id, "root_file_id": root.file_id,
                        "site_file_id": site_id, "static_file_id": static_id, "guard_file_id": guard_id,
                        "create_local_guard": guard_id is None, "source_name": request.source_name,
                        "device_id": request.device_id, "local_device_id": request.local_device_id,
                        "device_name": device.name, "device_kind": device.kind, "addresses": device.addresses,
                    })
                    return confirm()

                def before_commit():
                    nonlocal guard_id
                    if (
                        read_fixed_catalog_selection(operator) != selection
                        or read_approved_catalog_receipt(
                            selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
                        ) != receipt
                    ):
                        raise PermissionError("collector source enrollment changed during review")
                    require_empty_layers()
                    require_unused_peer_stores(directory, receipt.site_id)
                    if guard_id is None:
                        created = _create_empty_collector_guard(root, directory, site_id)
                        guard, guard_id = pin(guard_path, guard=True)
                        if guard_id != created or root.api.snapshot_length(guard, 0) != 0:
                            raise ValueError("collector guard ownership unconfirmed")

                source, generation = register_first_collector_source(
                    directory, receipt.site_id, request, confirm=review_and_confirm, before_commit=before_commit,
                )
                if guard_id is None:
                    raise RuntimeError("collector source guard not confirmed")
                return FirstSourceResult(
                    receipt.site_id, root.volume_id, root.file_id, site_id, static_id, guard_id,
                    source, generation, request.device_id, request.local_device_id,
                )


def _parse_id(value: str) -> int:
    if not isinstance(value, str) or re.fullmatch("[1-9][0-9]{0,18}", value) is None:
        raise ValueError("positive decimal integer device ID required")
    return require_id(int(value))


_COMMAND = "--v2-collector-source-prepare"


def _valid_args(args: list[str]) -> bool:
    return (
        len(args) == 7 and args[0] == "--confirm-register"
        and args[1::2] == ["--source-name", "--device-id", "--local-device-id"]
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not _local_console(packaged=False) or not _valid_args(args):
        print("NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    try:
        request = FirstCollectorSource(args[2], _parse_id(args[4]), _parse_id(args[6]))
        print("Close NetConsole before registering the first source. No collection or collector grant is created.")
        result = prepare_first_product_collector_source(
            _windows_operator_directory(), request,
            review=lambda scope: print(json.dumps(scope, ensure_ascii=True, sort_keys=True)),
            confirm=lambda: input("Register this exact first collector source and binding? Type REGISTER: ") == "REGISTER",
        )
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError, EOFError):
        print("NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_UNCONFIRMED; retain existing evidence.", file=sys.stderr)
        return 1
    from dataclasses import asdict

    print("NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_REGISTERED " + json.dumps(asdict(result), sort_keys=True))
    return 0


def packaged_main() -> int:
    args = sys.argv[1:]
    if not args or args[0] != _COMMAND or not _valid_args(args[1:]) or not _local_console(packaged=True):
        print("NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        print("NETCONSOLE_V2_FIRST_COLLECTOR_SOURCE_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
