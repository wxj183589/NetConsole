"""Private post-close product caller; no renderer or CLI authorization surface."""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _require_absent
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.repositories.v2_integer_site_copy_read import _MAX_MANIFEST_BYTES
from netconsole.application.rail_transit.v2_stopped_site_copy import (
    StoppedSiteCopyResult, TrustedNewSiteCopyDestination, _copy_site_from_held_plan,
)
from netconsole.backend import v2_product_native_launch as native_launch
from netconsole.backend.v2_product_stopped_site_copy import build_stopped_site_copy_source
from netconsole.repositories.v2_integer_site_copy_source import HeldStoppedOwnerEvidence, _prepare_stopped_copy_plan
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-stopped-site-copy-approval.json"
_KIND = "netconsole-v2-product-stopped-site-copy-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_file_id", "guard_file_id",
    "destination_parent", "destination_name", "destination_volume_id", "destination_parent_file_id",
}


@dataclass(frozen=True, slots=True)
class ApprovedStoppedCopyAction:
    target: str
    approval_sha256: str


def _destination(approval, selection, receipt, launch_id):
    if (
        approval["launch_id"] != launch_id
        or approval["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        or not _hex(approval["source_file_id"], 32) or not _hex(approval["guard_file_id"], 32)
        or type(approval["destination_parent"]) is not str
    ):
        raise PermissionError("closed product copy approval does not match the current launch")
    parent = Path(approval["destination_parent"])
    if str(parent) != approval["destination_parent"] or any(
        parent.is_relative_to(path) or path.is_relative_to(parent)
        for path in (receipt.root, selection.location.directory.parent)
    ):
        raise PermissionError("closed product copy destination overlaps source or control")
    return TrustedNewSiteCopyDestination(
        parent, approval["destination_name"], approval["destination_volume_id"],
        approval["destination_parent_file_id"],
    )


def preview_stopped_product_copy(selection, receipt, launch_id):
    """A native menu can offer only a matching independent grant; never create one."""
    if not _hex(launch_id, 32) or launch_id == "0"*32:
        raise PermissionError("copy preview requires a native launch")
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (approval, _):
        destination = _destination(approval, selection, receipt, launch_id)
        target = str(destination.parent / destination.name)
        if len(target) > 2048:
            raise ValueError("copy destination exceeds native control limit")
        return ApprovedStoppedCopyAction(target, sha256(native_launch._canonical(approval)).hexdigest())


def _persist_copy_result(control, launch_id, result, destination, forbidden):
    """Retain source manifest and exact destination evidence in protected CONTROL."""
    if not 1 <= len(result.manifest) <= _MAX_MANIFEST_BYTES or sha256(result.manifest).hexdigest() != result.manifest_sha256:
        raise ValueError("copy manifest evidence differs from the source")
    manifest_path = control.canonical_root / f"product-stopped-site-copy-{launch_id}.manifest.json"
    result_path = control.canonical_root / f"product-stopped-site-copy-{launch_id}-result.proof"
    payload = native_launch._canonical({
        "kind": "netconsole-v2-product-stopped-site-copy-result", "schema": 1,
        "site_id": str(result.site_id), "launch_id": launch_id,
        "destination": str(result.directory), "destination_volume_id": result.destination_volume_id,
        "destination_file_id": result.destination_file_id,
        "destination_parent_file_id": destination.approved_parent_file_id,
        "manifest_sha256": result.manifest_sha256,
    })
    with ExitStack() as readers:
        for path, raw in ((manifest_path, result.manifest), (result_path, payload)):
            with ExitStack() as writer:
                handle, identity = native_launch._create_file(control, path, writer, forbidden)
                native_launch._write_marker_handle(handle, raw)
            reopened, reopened_id = _pin_raw_object(control, path, readers)
            if reopened_id != identity or control.api.read_snapshot(
                reopened, control.api.snapshot_length(reopened, _MAX_MANIFEST_BYTES),
            ) != raw:
                raise PermissionError("copy result proof readback unconfirmed")
            forbidden.add(identity)


def copy_closed_product_site(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
    *, action: ApprovedStoppedCopyAction | None = None,
) -> StoppedSiteCopyResult:
    """Copy only from an independently approved consumed-and-cleanly-closed product launch.

    The trusted child calls this after actual drain and lease exit. Re-read
    and retain the current launch intent and both immutable proofs throughout
    the native guarded copy; a prior launch's receipt cannot substitute.
    The destination is selected exclusively by the separately protected
    whole-site-copy record, never by the renderer or Static export grant.
    """
    if (
        type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
        or not _hex(launch_id, 32) or launch_id == "0"*32 or selection.additive
        or receipt.primary_site_id is not None or selection.site_id != receipt.site_id
    ):
        raise PermissionError("closed product copy requires the exact approved primary launch")

    with (
        _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (
            approval, _,
        ),
        _hold_product_grant(
            selection, receipt, filename=native_launch._FILENAME, kind=native_launch._KIND, fields=native_launch._FIELDS,
        ) as (intent, control),
        ExitStack() as readers,
    ):
        if (
            intent["launch_id"] != launch_id
            or intent["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        ):
            raise PermissionError("closed product copy approval does not match the current launch")
        destination = _destination(approval, selection, receipt, launch_id)
        if action is not None:
            if type(action) is not ApprovedStoppedCopyAction or action != ApprovedStoppedCopyAction(
                str(destination.parent / destination.name), sha256(native_launch._canonical(approval)).hexdigest(),
            ):
                raise PermissionError("copy grant changed after the native user confirmation")
            for name in (f"product-stopped-site-copy-{launch_id}.manifest.json",
                         f"product-stopped-site-copy-{launch_id}-result.proof"):
                _require_absent(control.canonical_root / name)
        consumed_path = selection.location.directory / f"product-native-launch-{launch_id}-consumed.proof"
        closed_path = selection.location.directory / f"product-native-launch-{launch_id}-closed.proof"
        consumed_handle, consumed_id = _pin_raw_object(control, consumed_path, readers)
        closed_handle, closed_id = _pin_raw_object(control, closed_path, readers)
        consumed = control.api.read_snapshot(consumed_handle, control.api.snapshot_length(consumed_handle, native_launch._LIMIT))
        closed = control.api.read_snapshot(closed_handle, control.api.snapshot_length(closed_handle, native_launch._LIMIT))
        if (
            consumed_id == closed_id
            or consumed != native_launch._consumed_bytes(receipt, launch_id, intent)
            or closed != native_launch._closed_bytes(receipt, launch_id, intent, consumed)
        ):
            raise PermissionError("current product launch clean-close proof is unconfirmed")

        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        reservation = ApprovedV2CollectorReservation(enrollment, approval["guard_file_id"])
        source = build_stopped_site_copy_source(receipt, reservation)
        if source.source_file_id != approval["source_file_id"]:
            raise PermissionError("closed product copy source differs from independently approved native site")

        # Evidence originates only from the positively closed exact launch
        # held above, not a mock RegisteredStoppedSiteWriter. The existing
        # source plan pins the guard against all real collector writers,
        # rejects live journals and verifies four databases and every file.
        evidence = HeldStoppedOwnerEvidence(source.site_id, source.source_volume_id, source.source_file_id)
        result = _copy_site_from_held_plan(
            source, destination, lambda: _prepare_stopped_copy_plan(source, evidence),
        )
        if action is not None:
            try:
                _persist_copy_result(control, launch_id, result, destination, {
                    control.file_id, receipt.root_file_id, source.source_file_id,
                    source.approved_guard_file_id, consumed_id, closed_id,
                })
            except Exception as exc:
                raise RuntimeError("copy published but result evidence is unconfirmed") from exc
        return result


__all__ = ["ApprovedStoppedCopyAction", "preview_stopped_product_copy", "copy_closed_product_site"]

@dataclass(frozen=True, slots=True)
class SelectedStoppedCopyAction:
    receipt: ApprovedCatalogReceipt
    launch_id: str
    enrollment: TrustedV2CatalogEnrollment
    source: object
    file_ids: tuple[str,...]
    destination: TrustedNewSiteCopyDestination

    @property
    def target(self):
        return str(self.destination.parent / self.destination.name)


def prepare_selected_stopped_copy(runtime, parent_path: str) -> SelectedStoppedCopyAction:
    """Private Main selected local parent; does not mutate or stop the site."""
    from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory
    if type(parent_path) is not str or not 1<=len(parent_path)<=2048 or "\0" in parent_path:
        raise ValueError("invalid selected copy parent")
    runtime.require_current()
    receipt=runtime._receipt
    selection=runtime._selection
    parent=Path(parent_path)
    if not parent.is_absolute() or ".." in parent.parts or any(
        parent.is_relative_to(path) or path.is_relative_to(parent)
        for path in (receipt.root,selection.location.directory.parent)
    ):
        raise PermissionError("copy target must be independent of DATA and CONTROL")
    with pin_selected_windows_directory(parent) as held:
        if held.canonical_root!=parent:
            raise PermissionError("selected copy parent changed")
        destination=TrustedNewSiteCopyDestination(parent,
            f"NetConsole-V2-copy-{receipt.site_id}-{runtime.launch_id[:16]}",held.volume_id,held.file_id)
        _require_absent(parent/destination.name)
        _require_absent(parent/(destination.name+".manifest.json"))
    reservation=ApprovedV2CollectorReservation(
        TrustedV2CatalogEnrollment(receipt.root,receipt.site_id,receipt.ready_marker_sha256,
            receipt.root_volume_id,receipt.root_file_id,receipt.static_snapshot_sha256,
            receipt.primary_site_id,receipt.primary_ready_marker_sha256),
        runtime.pins.reservation.guard_file_id)
    source=build_stopped_site_copy_source(receipt,reservation)
    p=runtime.pins
    return SelectedStoppedCopyAction(receipt,runtime.launch_id,runtime.enrollment,source,
        (p.static_file_id,p.dynamic_file_id,p.tasks_file_id,p.history_file_id,p.raw_layer_id),destination)


def copy_selected_closed_product_site(selection, original, launch_id, action, *, catalog_successor=None,runtime_successor=False):
    """Actual positively closed native launch, never a renderer supplied grant."""
    from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt
    from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory,pin_persistent_windows_root
    from netconsole.repositories.v2_persistent_catalog import _ready_marker,_MAX_MARKER,_ADDITIVE_MARKER
    from netconsole.repositories.v2_integer_site_copy_source import _pin_stopped_copy_source,_GUARD,_plan_with_held_source
    from contextlib import contextmanager
    current=catalog_successor or original
    if type(action) is not SelectedStoppedCopyAction or (action.receipt,action.launch_id)!=(current,launch_id):
        raise PermissionError("selected whole-site copy changed after confirmation")
    with native_launch._hold_launch_record(selection,original,**({"current_receipt":current} if selection.additive else {})) as (record,control),ExitStack() as readers:
        if record["launch_id"]!=launch_id or read_approved_catalog_receipt(selection.location,expected_site_id=current.site_id,
                expected_site_schema=current.site_schema,additive=selection.additive)!=current:
            raise PermissionError("closed selected launch differs")
        def pinned(path):
            handle,file_id=_pin_raw_object(control,path,readers)
            return control.api.read_snapshot(handle,control.api.snapshot_length(handle,native_launch._LIMIT)),file_id
        consumed,consumed_id=pinned(control.canonical_root/f"product-native-launch-{launch_id}-consumed.proof")
        closed,closed_id=pinned(control.canonical_root/f"product-native-launch-{launch_id}-closed.proof")
        expected=(native_launch._closed_bytes(original,launch_id,record,consumed) if catalog_successor is None else
                  native_launch._catalog_successor_closed_bytes(original,launch_id,record,consumed,current,runtime_successor=runtime_successor))
        if consumed_id==closed_id or consumed!=native_launch._consumed_bytes(original,launch_id,record) or closed!=expected:
            raise PermissionError("selected copy requires actual persisted clean close")
        if catalog_successor is not None:
            native_launch._hold_catalog_successor(control,selection,current,readers,runtime_successor=runtime_successor)
        source=action.source
        for name in (f"product-stopped-site-copy-{launch_id}.manifest.json",f"product-stopped-site-copy-{launch_id}-result.proof"):
            _require_absent(control.canonical_root/name)

        @contextmanager
        def prepare():
            # Native root READY and the exact original collector guard remain
            # pinned until the copied payload has itself been verified.
            with pin_persistent_windows_root(current.root) as data, _pin_stopped_copy_source(source) as site, ExitStack() as held:
                if (data.volume_id,data.file_id)!=(current.root_volume_id,current.root_file_id):
                    raise PermissionError("copy DATA root changed")
                marker,_=_pin_raw_object(data,current.root/".netconsole-v2-persistent",held)
                _ready_marker(action.enrollment,data.api.read_snapshot(marker,data.api.snapshot_length(marker,_MAX_MARKER)),
                              data.volume_id,data.file_id,primary=selection.additive)
                if selection.additive:
                    marker,_=_pin_raw_object(data,source.directory/_ADDITIVE_MARKER,held)
                    _ready_marker(action.enrollment,data.api.read_snapshot(marker,data.api.snapshot_length(marker,_MAX_MARKER)),
                                  data.volume_id,data.file_id)
                guard,guard_id=_pin_raw_object(site,source.directory/_GUARD,held)
                if guard_id!=source.approved_guard_file_id or site.api.snapshot_length(guard,0)!=0:
                    raise PermissionError("copy stopped source guard changed")
                for name,expected in zip(("static.sqlite3","dynamic.sqlite3","tasks.sqlite3","history.sqlite3","raw"), action.file_ids,strict=True):
                    if _pin_raw_object(site,source.directory/name,held,directory=name=="raw")[1]!=expected:
                        raise PermissionError("copy source native index changed")
                with contextmanager(_plan_with_held_source)(source,site) as plan:
                    yield plan
        sidecar=action.destination.parent/(action.destination.name+".manifest.json")
        # Before any new publication, an existing destination is a clean
        # refusal. Once publication starts, a collision can instead occur
        # after Data, a READY marker, or the protected receipt is written.
        _require_absent(action.destination.parent/action.destination.name)
        _require_absent(sidecar)
        try:
            result=_copy_site_from_held_plan(source,action.destination,prepare,pin_destination=pin_selected_windows_directory)
            _persist_copy_result(control,launch_id,result,action.destination,{control.file_id,current.root_file_id,
                source.source_file_id,source.approved_guard_file_id,consumed_id,closed_id})
            # Separate portable SOURCE manifest, kept outside the strictly
            # verified Data inventory. Never derive it from copied payload.
            with pin_selected_windows_directory(action.destination.parent) as parent:
                if (parent.volume_id,parent.file_id)!=(action.destination.approved_parent_volume_id,
                        action.destination.approved_parent_file_id):
                    raise PermissionError("copy manifest parent changed")
                from netconsole.application.rail_transit.v2_stopped_site_copy import _write_new_file
                identity=_write_new_file(parent,sidecar,(result.manifest,),len(result.manifest))
                from netconsole.repositories.v2_integer_site_copy_read import _pin_entry
                from dataclasses import replace
                with ExitStack() as verify:
                    handle,reopened=_pin_entry(replace(parent,held=verify),(sidecar.name,),directory=False)
                    raw=b"".join(parent.api.snapshot_chunks(handle,parent.api.snapshot_length(handle,_MAX_MANIFEST_BYTES)))
                    if reopened!=identity or raw!=result.manifest:
                        raise PermissionError("portable source manifest readback unconfirmed")
            return result
        except FileExistsError as exc:
            raise OSError("selected copy publication or source manifest is unconfirmed; preserve evidence") from exc
