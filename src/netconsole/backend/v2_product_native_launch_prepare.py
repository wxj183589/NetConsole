"""Local interactive operator staging for a product launch ID, never a collector grant."""

from collections.abc import Callable
from contextlib import ExitStack
import os
from pathlib import Path
from secrets import token_hex
import sys
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_native_launch import _canonical, _FILENAME, _KIND, _LIMIT, _require_current
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)

_COMMAND = "--v2-native-launch-prepare"
_MODE = "--confirm-prepare"
_TTL_SECONDS = 900


def _require_absent(control, path: Path) -> None:
    """Reject occupied, malformed, inaccessible or ambiguous native objects."""
    with ExitStack() as held:
        try:
            _pin_raw_object(control, path, held)
        except FileNotFoundError:
            return
    raise FileExistsError("native launch intent or consumption proof already exists")


def stage_fixed_product_native_launch(
    operator: Path, *, review: Callable[[int, str, int], None], confirm: Callable[[], bool],
) -> tuple[int, str, int]:
    """Hold the selected enrollment, then commit one newly confirmed launch ID.

    There are no caller-supplied site, launch, duration, grant or DATA fields.
    The local console caller resolves the OS-known operator directory and
    supplies the interactive review/confirmation. No files outside the exact
    protected CONTROL profile are created, and no collector is launched.
    """
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed native operator directory required")
    with _protected_profile(operator) as authority, ExitStack() as selection_hold:
        # The existing reader reopens the same physical selection under this
        # read-share-only pin. Keep it stable throughout review/publication.
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", selection_hold)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("native launch staging requires the fixed primary site")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("native launch authority identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", receipt_hold)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if (
                receipt.primary_site_id is not None or receipt.site_id != selection.site_id
                or receipt.root.is_relative_to(location.directory)
                or location.directory.is_relative_to(receipt.root)
                or (receipt.root_volume_id, receipt.root_file_id) == (control.volume_id, control.file_id)
            ):
                raise PermissionError("native launch receipt differs from independent primary enrollment")
            ticket = location.directory / _FILENAME
            _require_absent(control, ticket)
            launch = token_hex(16)
            if not _hex(launch, 32) or launch == "0" * 32:
                raise ValueError("native launch ID generation unconfirmed")
            proof = location.directory / f"product-native-launch-{launch}-consumed.proof"
            _require_absent(control, proof)

            review(receipt.site_id, launch, _TTL_SECONDS)
            if confirm() is not True:
                raise PermissionError("explicit native launch staging confirmation required")

            # Both original selection and enrollment remain pinned. Revalidate
            # their bytes and independent profile identities before creating.
            if (
                read_fixed_catalog_selection(operator) != selection
                or read_approved_catalog_receipt(
                    location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
                ) != receipt
            ):
                raise PermissionError("native launch enrollment changed during confirmation")
            _require_absent(control, ticket)
            _require_absent(control, proof)
            issued = int(time())
            record = {
                "kind": _KIND, "schema": 1, "site_id": str(receipt.site_id),
                "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
                "ready_marker_sha256": receipt.ready_marker_sha256,
                "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": launch,
                "issued_at_unix": issued, "expires_at_unix": issued + _TTL_SECONDS,
            }
            raw = _canonical(record)
            if len(raw) > _LIMIT:
                raise ValueError("native launch intent too large")
            _require_current(record)
            with ExitStack() as writer:
                handle, file_id = _create_file(
                    control, ticket, writer, {
                        authority.file_id, control.file_id, selection_id, receipt_id, receipt.root_file_id,
                    },
                )
                _write_marker_handle(handle, raw)
            with ExitStack() as reader:
                handle, reopened = _pin_raw_object(control, ticket, reader)
                if reopened != file_id or control.api.read_snapshot(
                    handle, control.api.snapshot_length(handle, _LIMIT),
                ) != raw:
                    raise ValueError("native launch ticket readback unconfirmed")
                _require_current(record)
            return receipt.site_id, launch, record["expires_at_unix"]


def _operator_required() -> int:
    if sys.stderr is not None:
        print("NETCONSOLE_V2_NATIVE_LAUNCH_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
    return 1


def _local_console(*, packaged: bool) -> bool:
    modes = (None, "", "desktop-packaged") if packaged else (None, "", "desktop", "desktop-packaged")
    return (
        sys.platform == "win32" and sys.stdin is not None and sys.stdin.isatty()
        and sys.stdout is not None and sys.stdout.isatty()
        and os.environ.get("NETCONSOLE_RUNTIME_MODE") in modes
        and os.environ.get("NETCONSOLE_STORAGE_MODE") in (None, "", "persistent")
        and all(os.environ.get(key) in (None, "", "0") for key in (
            "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_ALLOW_PRODUCTION_WRITE",
        ))
        and not any(os.environ.get(key) for key in (
            "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
        ))
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != [_MODE] or not _local_console(packaged=False):
        return _operator_required()

    def review(site: int, launch: str, duration: int) -> None:
        print(f"Independently enrolled site: {site}; proposed launch ID: {launch}; validity: {duration} seconds.")
        print("This stages a launch identity only. It does not grant any collection or start any device.")

    try:
        site, launch, expiry = stage_fixed_product_native_launch(
            _windows_operator_directory(), review=review,
            confirm=lambda: input("Stage this exact launch identity? Type PREPARE: ") == "PREPARE",
        )
    except (OSError, RuntimeError, TypeError, ValueError, EOFError):
        print("NETCONSOLE_V2_NATIVE_LAUNCH_UNCONFIRMED; do not overwrite existing or partial tickets.", file=sys.stderr)
        return 1
    print(f"NETCONSOLE_V2_NATIVE_LAUNCH_STAGED site={site} launch={launch} expires_at_unix={expiry}")
    return 0


def packaged_main() -> int:
    if sys.argv[1:] != [_COMMAND, _MODE] or not _local_console(packaged=True):
        return _operator_required()
    # Reuse the existing fixed installed backend check; no alternative binary
    # or operator directory can be supplied through the command line.
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return _operator_required()
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main([_MODE])


if __name__ == "__main__":
    raise SystemExit(main())
