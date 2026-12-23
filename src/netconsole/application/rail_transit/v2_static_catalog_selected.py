"""One-use ordinary Static file choices from the trusted Electron Main owner.

The active enrolled session, native file chooser and explicit confirmation
supply the operation authority. No external per-action grant or Raw/History
capability is created. Native DATA and CONTROL enrollment remain independent.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSiteOperator, IntegerPersistentAddSitePin, IntegerPersistentBootstrapOperator,
    IntegerPersistentBootstrapPin,
)
from netconsole.application.rail_transit.v2_static_catalog_import import (
    StaticCatalogImportPreview, _snapshot_preview, validate_static_snapshot_filename,
)
from netconsole.application.rail_transit.v2_static_catalog_publish import publish_static_catalog_export
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.core.v2_static_snapshot_validation import MAX_SNAPSHOT_BYTES, preflight_static_snapshot
from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory


@contextmanager
def _selected_parent(path: Path, *, operator: Path, data_root: Path):
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise ValueError("Static file requires a fully qualified local path")
    filename = validate_static_snapshot_filename(path.name)
    with pin_selected_windows_directory(path.parent) as parent:
        if any(parent.canonical_root.is_relative_to(root) or root.is_relative_to(parent.canonical_root)
               for root in (operator, data_root)):
            raise ValueError("Static selected file overlaps CONTROL or DATA")
        if parent.canonical_root / filename != path:
            raise ValueError("Static selected path is not canonical")
        yield parent, filename


def export_selected_static(path: Path, *, operator: Path, data_root: Path, site_id: int, capture):
    with _selected_parent(path, operator=operator, data_root=data_root) as (parent, filename):
        publish_static_catalog_export(parent, filename, capture(), site_id=site_id)


@dataclass(frozen=True, slots=True)
class SelectedStaticImport:
    path: Path
    directory_volume_id: str
    directory_file_id: str
    file_id: str
    preview: StaticCatalogImportPreview


@contextmanager
def _read_selected(path: Path, *, operator: Path, data_root: Path):
    IntegerPersistentBootstrapOperator._reject_test_promotion()
    with _selected_parent(path, operator=operator, data_root=data_root) as (parent, filename), ExitStack() as files:
        handle, identity = parent.api.open_checked(
            parent.canonical_root / filename, files, directory=False, read_control=True, snapshot_reader=True,
        )
        parent.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != parent.volume_id:
            raise ValueError("Static selected file crossed native volume")
        raw = parent.api.read_snapshot(handle, parent.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
        try:
            body = json.loads(raw)
            candidate = decode_id(body["site_id"])
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ValueError("selected file is not a V2 Static snapshot") from None
        snapshot = preflight_static_snapshot(raw, expected_site_id=candidate)
        if not snapshot.records.get("site_profile"):
            raise ValueError("Static import requires complete V2 site profile")
        selection = SelectedStaticImport(
            path, parent.volume_id, parent.file_id, bytes(identity.file_id).hex(),
            _snapshot_preview(raw, snapshot, filename),
        )
        yield selection, raw


def preview_selected_static(path: Path, *, operator: Path, primary) -> SelectedStaticImport:
    if primary.primary_site_id is not None:
        raise PermissionError("only an enrolled primary may add a distinct site")
    with _read_selected(path, operator=operator, data_root=primary.root) as (selected, _):
        if selected.preview.site_id == primary.site_id or (primary.root / str(selected.preview.site_id)).exists():
            raise FileExistsError("Static import target exists")
        return selected


def apply_selected_static(selected: SelectedStaticImport, *, operator: Path, primary, runtime=None):
    """Reopen the same native file identity, reverify digest, create new site only."""
    if type(selected) is not SelectedStaticImport or primary.primary_site_id is not None:
        raise PermissionError("only an enrolled primary may add a distinct site")
    with _read_selected(selected.path, operator=operator, data_root=primary.root) as (confirmed, raw):
        if confirmed != selected or sha256(raw).hexdigest() != selected.preview.snapshot_sha256:
            raise ValueError("Static selected snapshot changed after review")
        if runtime is not None:
            from netconsole.backend.v2_product_site_create import import_new_product_site
            if runtime.static_receipt != primary or runtime._selection.location.directory.parent != operator:
                raise PermissionError("selected Static import runtime enrollment changed")
            return import_new_product_site(runtime,raw=raw,site_id=selected.preview.site_id)
        plan = IntegerPersistentAddSitePin(
            IntegerPersistentBootstrapPin(primary.root_volume_id, primary.root_file_id,
                                          encode_id(primary.site_id), primary.static_snapshot_sha256),
            IntegerPersistentBootstrapPin(primary.root_volume_id, primary.root_file_id,
                                          encode_id(selected.preview.site_id), selected.preview.snapshot_sha256),
            primary.ready_marker_sha256,
        )
        return IntegerPersistentAddSiteOperator(primary.root, plan, raw).construct()
