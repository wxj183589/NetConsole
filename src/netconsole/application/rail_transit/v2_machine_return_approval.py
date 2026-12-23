"""Distinct protected native authority for exported collection results.

A Static destination grants no permission to return Raw history. The operator
must separately authorize this exact local site/source generation and the
already pinned export folder. No UI/IPC field can confer that authority.
"""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path

from netconsole.core.v2_integer_identity import encode_id
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

_RETURN_GRANT = "catalog-machine-return-approval.json"
_OPTICAL_RETURN_GRANT = "catalog-machine-return-optical-approval.json"
_LLDP_RETURN_GRANT = "catalog-machine-return-lldp-approval.json"
_RETURN_OPERATIONS = [
    "AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "MR_MESH_LINK", "AC_MESH_LINK",
]


def _approval_bytes(destination, enrollment, source_id: int, generation_id: int, *, lldp: bool = False, optical: bool = False) -> bytes:
    if lldp and optical:
        raise ValueError("machine return approval must select exactly one operation scope")
    if enrollment.approved_root_volume_id is None or enrollment.approved_root_file_id is None:
        raise ValueError("machine return requires independently pinned DATA root")
    return json.dumps({
        "kind": "netconsole-v2-machine-return-optical-approval" if optical else "netconsole-v2-machine-return-lldp-approval" if lldp else "netconsole-v2-machine-return-approval", "schema": 1,
        "site_id": encode_id(enrollment.site_id), "root_volume_id": enrollment.approved_root_volume_id,
        "root_file_id": enrollment.approved_root_file_id,
        "source_id": encode_id(source_id), "generation_id": encode_id(generation_id),
        "directory": str(destination.canonical_root), "volume_id": destination.volume_id,
        "file_id": destination.file_id, "operations": ["FIT_AP_OPTICAL"] if optical else ["SWITCH_LLDP"] if lldp else _RETURN_OPERATIONS,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


@contextmanager
def hold_machine_return_approval(
    operator: Path, destination, enrollment, *, source_id: int, generation_id: int, lldp: bool = False, optical: bool = False,
):
    """Keep the independent approval pinned throughout one explicit export."""
    with pin_operator_private_windows_profile(operator) as control, ExitStack() as held:
        handle, identity = control.api.open_checked(
            operator / (_OPTICAL_RETURN_GRANT if optical else _LLDP_RETURN_GRANT if lldp else _RETURN_GRANT), held, directory=False, read_control=True, snapshot_reader=True,
        )
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise ValueError("machine return approval crossed authority volume")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
        if raw != _approval_bytes(destination, enrollment, source_id, generation_id, lldp=lldp, optical=optical):
            raise ValueError("machine return approval scope differs")
        yield
