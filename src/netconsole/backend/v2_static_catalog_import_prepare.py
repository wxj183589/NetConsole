"""Prepare one exact exported Static Snapshot in the approved import inbox."""

from collections.abc import Callable
from contextlib import ExitStack
from hashlib import sha256
import sys
from pathlib import Path

from netconsole.application.rail_transit.v2_static_catalog_import_approval import (
    ApprovedStaticCatalogImport,
    hold_first_static_catalog_import_approval,
    read_static_catalog_import_approval,
)
from netconsole.application.rail_transit.v2_static_catalog_publish import (
    open_static_export_destination,
    publish_static_catalog_export,
)
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_static_snapshot_validation import MAX_SNAPSHOT_BYTES, preflight_static_snapshot
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import (
    read_approved_catalog_receipt,
    read_fixed_catalog_selection,
)
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

_COMMAND = "--v2-static-import-prepare"
_MODE = "--confirm-prepare"
_FIRST_MODE = "--confirm-first-import"


def _read_approved_import(operator: Path) -> tuple[object, object, ApprovedStaticCatalogImport]:
    selection = read_fixed_catalog_selection(operator)
    if selection.additive or selection.location.directory != operator / "catalog-control":
        raise PermissionError("Static import preparation requires the fixed primary Catalog")
    primary = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    return selection, primary, read_static_catalog_import_approval(operator, primary)


def _read_exported_snapshot(export, filename: str, site_id: int) -> bytes:
    with ExitStack() as held:
        handle, identity = export.api.open_checked(
            export.canonical_root / filename, held,
            directory=False, read_control=True, snapshot_reader=True,
        )
        export.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != export.volume_id:
            raise ValueError("Static export crossed its approved volume")
        raw = export.api.read_snapshot(handle, export.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
    snapshot = preflight_static_snapshot(raw, expected_site_id=site_id)
    if not snapshot.records.get("site_profile"):
        raise ValueError("Static import requires a schema 3, 4, 5 or 6 Static Snapshot")
    return raw


def _readback_snapshot(inbox, filename: str, expected: bytes) -> None:
    with ExitStack() as held:
        handle, identity = inbox.api.open_checked(
            inbox.canonical_root / filename, held,
            directory=False, read_control=True, snapshot_reader=True,
        )
        inbox.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != inbox.volume_id:
            raise ValueError("Static import file crossed its approved inbox volume")
        actual = inbox.api.read_snapshot(handle, inbox.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
    if actual != expected:
        raise ValueError("Static import inbox readback differs from the approved snapshot")


def prepare_static_catalog_import(
    operator: Path,
    filename: str,
    *,
    review: Callable[[ApprovedStaticCatalogImport, str], None],
    confirm: Callable[[], bool],
) -> tuple[int, str, str]:
    """Copy one approved export into its fixed inbox; never edits DATA."""
    if not isinstance(operator, Path) or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed native operator directory required")
    if type(filename) is not str:
        raise ValueError("exact exported Static filename is required")

    selection, primary, approval = _read_approved_import(operator)
    if filename != approval.filename:
        raise ValueError("exact approved Static export filename is required")

    with open_static_export_destination(operator, primary.root) as export:
        with pin_operator_private_windows_profile(approval.inbox) as inbox:
            if (inbox.volume_id, inbox.file_id) != (approval.volume_id, approval.file_id):
                raise ValueError("Static import inbox identity changed")
            if (
                export.canonical_root.is_relative_to(inbox.canonical_root)
                or inbox.canonical_root.is_relative_to(export.canonical_root)
            ):
                raise ValueError("Static export and import inbox must be separate")
            raw = _read_exported_snapshot(export, filename, approval.target_site_id)
            digest = sha256(raw).hexdigest()
            if digest != approval.plan.candidate.static_snapshot_sha256:
                raise ValueError("exported Static snapshot does not match the approved digest")
            destination = inbox.canonical_root / filename
            try:
                destination.lstat()
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError("approved Static import inbox already contains this filename")

            review(approval, digest)
            if confirm() is not True:
                raise PermissionError("explicit Static import preparation confirmation required")

            current_selection, current_primary, current = _read_approved_import(operator)
            if (current_selection, current_primary, current) != (selection, primary, approval):
                raise PermissionError("Static import approval changed during confirmation")
            confirmed_raw = _read_exported_snapshot(export, filename, current.target_site_id)
            if confirmed_raw != raw or sha256(confirmed_raw).hexdigest() != digest:
                raise PermissionError("exported Static snapshot changed during confirmation")
            publish_static_catalog_export(inbox, filename, confirmed_raw, site_id=current.target_site_id)
            _readback_snapshot(inbox, filename, confirmed_raw)
            return approval.target_site_id, filename, digest



def import_first_approved_static_catalog(
    operator: Path, *, review: Callable[[str, str], None], confirm: Callable[[], bool],
):
    """Local explicit first-site import with the same independent inbox grant."""
    if not isinstance(operator, Path) or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed native operator directory required")
    with hold_first_static_catalog_import_approval(operator) as (approval, revalidate):
        with pin_operator_private_windows_profile(approval.inbox) as inbox:
            if (inbox.volume_id, inbox.file_id) != (approval.volume_id, approval.file_id):
                raise ValueError("Static import inbox identity changed")
            raw = _read_exported_snapshot(inbox, approval.filename, approval.target_site_id)
            if sha256(raw).hexdigest() != approval.plan.static_snapshot_sha256:
                raise ValueError("first Static snapshot does not match the approved digest")
            snapshot = preflight_static_snapshot(raw, expected_site_id=approval.target_site_id)
            review(approval.filename, snapshot.records["site_profile"][0]["display_name"])
            if confirm() is not True:
                raise PermissionError("explicit first Static import confirmation required")
            revalidate()
            # The existing importer independently repeats identity, digest and
            # empty-root verification. No Catalog enrollment is produced here.
            return approval.apply()


def _operator_required() -> int:
    print("NETCONSOLE_V2_STATIC_IMPORT_PREPARE_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([_MODE], [_FIRST_MODE]) or not _local_console(packaged=False):
        return _operator_required()
    if args == [_FIRST_MODE]:
        try:
            def review_first(filename: str, display_name: str) -> None:
                print(f"Approved first-site package: {filename}; site: {display_name!r}.")
                print("This imports only into the independently approved empty DATA root; no collection or launch is granted.")

            import_first_approved_static_catalog(
                _windows_operator_directory(), review=review_first,
                confirm=lambda: input("Import this approved package? Type IMPORT: ") == "IMPORT",
            )
        except (OSError, PermissionError, RuntimeError, TypeError, ValueError, EOFError):
            print("NETCONSOLE_V2_FIRST_STATIC_IMPORT_UNCONFIRMED; retain partial or existing DATA.", file=sys.stderr)
            return 1
        print("NETCONSOLE_V2_FIRST_STATIC_IMPORTED; separate READY enrollment is required before launch.")
        return 0
    try:
        filename = input("Enter the exact approved exported filename: ")

        def review(approval: ApprovedStaticCatalogImport, digest: str) -> None:
            print(
                f"Approved new site: {approval.target_site_id}; filename: {approval.filename}; "
                f"snapshot SHA-256: {digest}."
            )
            print("This copies only into the approved import inbox; it does not edit DATA or enable the site.")

        site_id, prepared, digest = prepare_static_catalog_import(
            _windows_operator_directory(), filename, review=review,
            confirm=lambda: input("Prepare this exact Static import? Type PREPARE: ") == "PREPARE",
        )
    except (OSError, PermissionError, RuntimeError, TypeError, ValueError, EOFError):
        print(
            "NETCONSOLE_V2_STATIC_IMPORT_PREPARE_UNCONFIRMED; do not overwrite existing or partial inbox files.",
            file=sys.stderr,
        )
        return 1
    print(f"NETCONSOLE_V2_STATIC_IMPORT_PREPARED site={site_id} filename={prepared} sha256={digest}")
    return 0


def packaged_main() -> int:
    if sys.argv[1:] not in ([_COMMAND, _MODE], [_COMMAND, _FIRST_MODE]) or not _local_console(packaged=True):
        return _operator_required()
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return _operator_required()
    return main(sys.argv[2:])


if __name__ == "__main__":
    raise SystemExit(main())
