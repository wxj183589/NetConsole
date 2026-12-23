"""Independent protected operator enrollment for a verified whole-site copy."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
from pathlib import Path

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_site_copy_read import (
    TrustedStoppedSiteCopyEnrollment, _MAX_MANIFEST_BYTES, _manifest,
)
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt

_RECEIPT = "catalog-copy-reader.json"
_MANIFEST = "catalog-copy-reader-manifest.json"
_KIND = "netconsole-v2-stopped-site-copy-reader"
_FIELDS = {
    "kind", "schema", "site_id", "directory", "destination_volume_id", "destination_file_id",
    "destination_parent_file_id", "source_manifest_sha256",
}


@contextmanager
def hold_approved_product_copy_reader(operator: Path):
    """Hold the separately approved READ receipt and original manifest; no authority from a copy grant."""
    if not isinstance(operator, Path) or operator.name != "NetConsole-V2-Operator":
        raise PermissionError("copy read requires the fixed native operator profile")
    with pin_operator_private_windows_profile(operator) as root, ExitStack() as held:
        receipt_handle, receipt_id = _pin_raw_object(root, operator / _RECEIPT, held)
        manifest_handle, manifest_id = _pin_raw_object(root, operator / _MANIFEST, held)
        if receipt_id == manifest_id:
            raise PermissionError("copy reader receipt and manifest identities overlap")
        raw = root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, 4096))
        record = json.loads(raw.decode("utf-8"))
        if (
            type(record) is not dict or record.keys() != _FIELDS or record["kind"] != _KIND
            or type(record["schema"]) is not int or record["schema"] != 1
            or json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
            or type(record["directory"]) is not str
        ):
            raise PermissionError("invalid independent stopped-copy read receipt")
        directory = Path(record["directory"])
        if str(directory) != record["directory"] or any((
            directory.is_relative_to(operator), operator.is_relative_to(directory),
        )):
            raise PermissionError("copied site must be independent of the operator profile")
        enrollment = TrustedStoppedSiteCopyEnrollment(
            directory, decode_id(record["site_id"]), record["destination_volume_id"],
            record["destination_file_id"], record["source_manifest_sha256"],
            approved_destination_parent_file_id=record["destination_parent_file_id"],
        )
        manifest = root.api.read_snapshot(manifest_handle, root.api.snapshot_length(manifest_handle, _MAX_MANIFEST_BYTES))
        if sha256(manifest).hexdigest() != enrollment.approved_manifest_sha256:
            raise PermissionError("copy reader manifest differs from the independent source digest")
        _manifest(enrollment, manifest)
        yield enrollment, manifest


def copy_reader_binding(enrollment: TrustedStoppedSiteCopyEnrollment) -> str:
    """Bind the exact independent reader preview selected by the native operator."""
    if type(enrollment) is not TrustedStoppedSiteCopyEnrollment:
        raise ValueError("copy reader binding needs independently approved enrollment")
    return sha256(json.dumps({
        "directory": str(enrollment.directory), "site_id": str(enrollment.site_id),
        "destination_volume_id": enrollment.destination_volume_id,
        "destination_file_id": enrollment.destination_file_id,
        "destination_parent_file_id": enrollment.approved_destination_parent_file_id,
        "source_manifest_sha256": enrollment.approved_manifest_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def copy_origin_binding(receipt: ApprovedCatalogReceipt) -> str:
    """Opaque comparison of the already approved original local READY scope.

    This is not a grant, only the expectation a later independently read
    receipt must match. No path or data identity is inferred from the copy.
    """
    if type(receipt) is not ApprovedCatalogReceipt:
        raise ValueError("copy return requires its actual approved local receipt")
    return sha256(json.dumps({
        "kind": "v2-copy-origin", "root": str(receipt.root),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "site_id": str(receipt.site_id), "site_schema": receipt.site_schema,
        "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "ready_marker_sha256": receipt.ready_marker_sha256,
        "primary_site_id": receipt.primary_site_id,
        "primary_ready_marker_sha256": receipt.primary_ready_marker_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


__all__ = ["hold_approved_product_copy_reader", "copy_reader_binding", "copy_origin_binding"]


@contextmanager
def hold_selected_copy_reader(operator:Path,data_root:Path,directory:Path,manifest_path:Path):
    """Private Main-selected independent source manifest and copied directory."""
    from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory
    from netconsole.repositories.v2_integer_site_copy_read import _entry_parts,_pin_entry
    for path in (directory,manifest_path):
        if not path.is_absolute() or ".." in path.parts or any(
                path.is_relative_to(root) or root.is_relative_to(path) for root in (operator,data_root)):
            raise PermissionError("selected copy evidence overlaps original DATA or CONTROL")
    if manifest_path.is_relative_to(directory) or not manifest_path.name.endswith(".manifest.json"):
        raise ValueError("select independent portable source manifest outside copied Data")
    if len(_entry_parts(directory.name))!=1 or len(_entry_parts(manifest_path.name))!=1:
        raise ValueError("invalid selected copy names")
    with pin_selected_windows_directory(directory.parent) as copied, pin_selected_windows_directory(manifest_path.parent) as evidence:
        if copied.canonical_root!=directory.parent or evidence.canonical_root!=manifest_path.parent:
            raise PermissionError("copy or manifest parent moved")
        _,file_id=_pin_entry(copied,(directory.name,),directory=True)
        handle,manifest_id=_pin_entry(evidence,(manifest_path.name,),directory=False)
        raw=b"".join(evidence.api.snapshot_chunks(handle,evidence.api.snapshot_length(handle,_MAX_MANIFEST_BYTES)))
        site_id=decode_id(json.loads(raw)["site_id"])
        enrollment=TrustedStoppedSiteCopyEnrollment(directory,site_id,copied.volume_id,file_id.hex(),sha256(raw).hexdigest(),
            approved_destination_parent_file_id=copied.file_id)
        _manifest(enrollment,raw)
        binding=sha256(json.dumps({"copied":copy_reader_binding(enrollment),"manifest":str(manifest_path),
            "manifest_volume_id":evidence.volume_id,"manifest_parent_id":evidence.file_id,
            "manifest_file_id":manifest_id.hex()},sort_keys=True,separators=(",",":")).encode()).hexdigest()
        yield enrollment,raw,binding


def preview_selected_copy_reader(runtime,operator:Path,directory:str,manifest_path:str):
    """Preview metadata without launching collection or changing either site."""
    runtime.require_current()
    with hold_selected_copy_reader(operator,runtime._receipt.root,Path(directory),Path(manifest_path)) as (enrollment,raw,binding):
        # Full byte verification is repeated by the fresh child after actual
        # source close. During preview avoid a second long hash scan; source
        # identity, canonical manifest and its independent native pin are held.
        return {"digest":binding,"site_id":str(enrollment.site_id),"directory":str(enrollment.directory),
                "manifest_path":manifest_path,"manifest_sha256":enrollment.approved_manifest_sha256,
                "origin_binding":copy_origin_binding(runtime._receipt)}
