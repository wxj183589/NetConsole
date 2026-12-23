"""Restore a verified portable Data backup to a NEW independent read-only copy.

Native historical file identities are not transferable. This creates no
writable site enrollment, collector authority, or history rewrite.
"""
from contextlib import ExitStack,contextmanager
from dataclasses import dataclass,replace
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _require_absent
from netconsole.application.rail_transit.v2_stopped_site_copy import (
    TrustedNewSiteCopyDestination,_publish_verified_copy_plan,_write_new_file,
)
from netconsole.backend.v2_product_copy_reader import hold_selected_copy_reader
from netconsole.repositories.v2_integer_site_copy_read import (
    _manifest,_pin_entry,_MAX_MANIFEST_BYTES,open_verified_stopped_site_copy,
)
from netconsole.repositories.v2_integer_site_copy_source import HeldStoppedSiteCopyPlan
from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory


@dataclass(frozen=True,slots=True)
class SelectedCopyRecovery:
    directory:Path
    manifest_path:Path
    source_binding:str
    manifest_sha256:str
    site_id:int
    destination:TrustedNewSiteCopyDestination

    @property
    def target(self):
        return self.destination.parent/self.destination.name


@contextmanager
def _hold_selection(runtime,operator,directory,manifest_path,destination_parent):
    runtime.require_current()
    data_root=runtime.static_receipt.root
    parent_path=Path(destination_parent)
    if not parent_path.is_absolute() or ".." in parent_path.parts or any(
            parent_path.is_relative_to(root) or root.is_relative_to(parent_path) for root in (operator,data_root)):
        raise PermissionError("recovery destination must be independent of current DATA and CONTROL")
    with hold_selected_copy_reader(operator,data_root,Path(directory),Path(manifest_path)) as (source,manifest,binding), \
            pin_selected_windows_directory(parent_path) as parent:
        if parent.canonical_root!=parent_path:
            raise PermissionError("recovery target parent changed")
        name=f"NetConsole-V2-recovered-{source.site_id}-{binding[:16]}"
        destination=TrustedNewSiteCopyDestination(parent_path,name,parent.volume_id,parent.file_id)
        target=parent_path/name
        if target.is_relative_to(source.directory) or source.directory.is_relative_to(target) or Path(manifest_path).is_relative_to(target):
            raise PermissionError("recovery target overlaps source")
        _require_absent(target)
        _require_absent(parent_path/(name+".manifest.json"))
        selection=SelectedCopyRecovery(source.directory,Path(manifest_path),binding,source.approved_manifest_sha256,source.site_id,destination)
        yield selection,source,manifest,parent


def preview_copy_recovery(runtime,operator,directory,manifest_path,destination_parent):
    with _hold_selection(runtime,operator,directory,manifest_path,destination_parent) as (selection,_,__,___):
        return selection


def recover_verified_copy(runtime,operator,selection):
    """Recheck selected native identities, hold immutable source snapshot,
    restore exact bytes and independently open recovered copy before success.
    """
    if type(selection) is not SelectedCopyRecovery:
        raise PermissionError("confirmed recovery selection required")
    with _hold_selection(runtime,operator,selection.directory,selection.manifest_path,selection.destination.parent) as (current,source,manifest,parent):
        if current!=selection:
            raise PermissionError("recovery selection or parent changed since confirmation")
        entries=_manifest(source,manifest)
        plan=HeldStoppedSiteCopyPlan(source.directory,source.site_id,manifest,source.approved_manifest_sha256,
            sum(e.length or 0 for e in entries),len(entries),(),entries)
        # All input files are pinned, verified by the independently supplied
        # ORIGINAL manifest, and opened only read-only.
        with open_verified_stopped_site_copy(source,manifest,pin_destination=pin_selected_windows_directory):
            result=_publish_verified_copy_plan(parent,selection.target,plan,source.destination_volume_id,source.destination_file_id)
        sidecar=selection.destination.parent/(selection.destination.name+".manifest.json")
        identity=_write_new_file(parent,sidecar,(manifest,),len(manifest))
        with ExitStack() as held:
            handle,reopened=_pin_entry(replace(parent,held=held),(sidecar.name,),directory=False)
            if reopened!=identity or b"".join(parent.api.snapshot_chunks(handle,parent.api.snapshot_length(handle,_MAX_MANIFEST_BYTES)))!=manifest:
                raise PermissionError("recovered source manifest readback differs")
        # Independently reopen new directory plus original manifest; do not
        # derive a new trusted manifest by scanning the restored destination.
        from netconsole.repositories.v2_integer_site_copy_read import TrustedStoppedSiteCopyEnrollment
        recovered=TrustedStoppedSiteCopyEnrollment(result.directory,source.site_id,result.destination_volume_id,
            result.destination_file_id,source.approved_manifest_sha256,approved_destination_parent_file_id=parent.file_id)
        with open_verified_stopped_site_copy(recovered,manifest,pin_destination=pin_selected_windows_directory):
            pass
        return result
