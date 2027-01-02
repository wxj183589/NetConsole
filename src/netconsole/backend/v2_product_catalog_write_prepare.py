"""Explicit local operator preparation of the existing primary Static write grant."""

from collections.abc import Callable
from contextlib import ExitStack
from hashlib import sha256
import os
from pathlib import Path
from sqlite3 import DatabaseError
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _GUARD
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_persistent_catalog_writer import _GRANT, _MAX_MARKER, _parse_grant, _static_snapshot
from netconsole.backend.v2_product_heartbeat_prepare import _primary_control
from netconsole.backend.v2_product_native_launch import _FILENAME as _LAUNCH_INTENT, _canonical
from netconsole.backend.v2_product_native_launch_prepare import _local_console, _require_absent
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_COMMAND = "--v2-catalog-write-prepare"
_MODE = "--confirm-prepare"


def prepare_fixed_product_catalog_write(
    operator: Path, *, review: Callable[[ApprovedCatalogReceipt], None], confirm: Callable[[], bool],
) -> int:
    """Stage only the already-defined protected grant, before a managed launch.

    No caller-provided root, site, grant bytes or renderer authority is accepted.
    All DATA access is read-only, except an exclusive empty collector guard
    reservation. Never overwrite a previous, partial or mismatched grant.
    """
    if not isinstance(operator, Path) or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local operator directory required")
    with _primary_control(operator) as (selection, receipt, control, control_ids, recheck_control):
        location = selection.location
        path = location.directory / _GRANT
        intent = location.directory / _LAUNCH_INTENT
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        # The current product launch must not race this preparation. Keep
        # the existing primary receipt and every closed DATA file pinned.
        _require_absent(control, path)
        _require_absent(control, intent)
        with (
            open_pinned_catalog_scope(enrollment) as scope,
            pin_persistent_windows_root(receipt.root) as root,
            ExitStack() as held,
        ):
            if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
                raise PermissionError("Catalog grant root identity changed")
            if scope.site_id != receipt.site_id or scope.directory != receipt.root / str(receipt.site_id):
                raise PermissionError("Catalog grant scope differs from approved primary receipt")
            guard, guard_id = _pin_raw_object(root, scope.directory / _GUARD, held, write=True)
            if guard_id == root.file_id or (
                root.volume_id == control.volume_id and ({guard_id, root.file_id} & control_ids)
            ) or root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("Catalog grant requires an independent empty collector guard")
            site = PersistentIntegerSite(receipt.root, receipt.site_id)

            def recheck():
                recheck_control()
                _require_absent(control, path)
                _require_absent(control, intent)
                if sha256(_static_snapshot(site)).hexdigest() != receipt.static_snapshot_sha256:
                    raise PermissionError("Catalog grant Static generation differs from READY receipt")

            recheck()
            review(receipt)
            if confirm() is not True:
                raise PermissionError("explicit primary Catalog write approval required")
            recheck()
            raw = _canonical({
                "kind": "netconsole-v2-product-catalog-write-approval", "schema": 1,
                "site_id": str(receipt.site_id), "root_volume_id": receipt.root_volume_id,
                "root_file_id": receipt.root_file_id, "ready_marker_sha256": receipt.ready_marker_sha256,
            })
            _parse_grant(raw, receipt)
            with ExitStack() as writer:
                handle, file_id = _create_file(
                    control, path, writer, control_ids | {root.file_id, guard_id},
                )
                _write_marker_handle(handle, raw)
            with ExitStack() as reader:
                handle, reopened = _pin_raw_object(control, path, reader)
                actual = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX_MARKER))
                if reopened != file_id or actual != raw:
                    raise PermissionError("Catalog grant publication readback unconfirmed")
                _parse_grant(actual, receipt)
            return receipt.site_id


def _operator_required() -> int:
    print("NETCONSOLE_V2_CATALOG_WRITE_PREPARE_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != [_MODE] or not _local_console(packaged=False):
        return _operator_required()

    def review(receipt: ApprovedCatalogReceipt) -> None:
        print(f"Approved primary site: {receipt.site_id}; DATA: {str(receipt.root)!r}.")
        print(f"READY SHA-256: {receipt.ready_marker_sha256}.")
        print("This enables native Static Catalog edits across subsequent valid generations and launches.")
        print("It does not authorize collection, network devices, another site or a copied DATA root.")

    try:
        site_id = prepare_fixed_product_catalog_write(
            _windows_operator_directory(), review=review,
            confirm=lambda: input("Approve this exact Catalog write scope? Type APPROVE CATALOG: ") == "APPROVE CATALOG",
        )
    except (OSError, RuntimeError, TypeError, ValueError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_CATALOG_WRITE_PREPARATION_UNCONFIRMED; preserve any existing or partial grant.", file=sys.stderr)
        return 1
    print(f"NETCONSOLE_V2_CATALOG_WRITE_PREPARED site={site_id}; no launch or collection started.")
    return 0


def packaged_main() -> int:
    if sys.argv[1:] != [_COMMAND, _MODE] or not _local_console(packaged=True):
        return _operator_required()
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return _operator_required()
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main([_MODE])


if __name__ == "__main__":
    raise SystemExit(main())
