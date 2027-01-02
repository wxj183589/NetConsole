"""Evidence checks for restarting an interrupted, fixed V2 Product writer."""

from contextlib import ExitStack, closing
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend import v2_product_native_launch as native
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


def _require_writer_exited(pid: int, creation_stamp: int) -> None:
    if os.name != "nt":
        raise PermissionError("native writer exit can only be verified on Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION. ERROR_INVALID_PARAMETER
    # for this already validated nonzero PID means there is no process object.
    handle = kernel.OpenProcess(0x00101000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:
            return
        raise PermissionError("native writer process state is unavailable")
    try:
        stamps = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(stamp) for stamp in stamps)):
            raise PermissionError("native writer process creation is unavailable")
        started = (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
        if started != creation_stamp or kernel.WaitForSingleObject(handle, 0) != 0:
            raise PermissionError("native writer exit is unconfirmed")
    finally:
        kernel.CloseHandle(handle)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
        ("exe", wintypes.WCHAR * 260),
    ]


def _require_no_writer_children(pid: int) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = kernel.Process32FirstW.argtypes
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise PermissionError("native writer child state is unavailable")
    try:
        item = _ProcessEntry()
        item.size = ctypes.sizeof(item)
        if not kernel.Process32FirstW(snapshot, ctypes.byref(item)):
            raise PermissionError("native writer child state is unavailable")
        while True:
            if item.parent == pid:
                raise PermissionError("native writer child process has not exited")
            if not kernel.Process32NextW(snapshot, ctypes.byref(item)):
                if ctypes.get_last_error() == 18:  # ERROR_NO_MORE_FILES
                    return
                raise PermissionError("native writer child enumeration is incomplete")
    finally:
        kernel.CloseHandle(snapshot)


def verify_abrupt_writer(control, receipt, site, held, *, launch_id, consumed, consumed_id, forbidden):
    """Verify the exact retained writer witness under the already exclusive DATA guard."""
    path = control.canonical_root / f"product-native-launch-{launch_id}-writer.proof"
    handle, writer_id = _pin_raw_object(control, path, held)
    payload = control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT))
    proof = json.loads(payload)
    if type(proof) is not dict or native._canonical(proof) != payload:
        raise PermissionError("native writer evidence format differs")
    with pin_persistent_windows_root(receipt.root) as root, ExitStack() as data_pins:
        if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
            raise PermissionError("native writer DATA root changed")
        _, site_id = _pin_raw_object(root, site.directory, data_pins, directory=True)
        if root.volume_id == control.volume_id:
            forbidden.add(site_id)

        pid, stamp = proof.get("pid"), proof.get("process_creation_stamp")
        if (type(pid) is not int or not 0 < pid < 2**32 or type(stamp) is not str
                or not stamp.isascii() or not stamp.isdecimal() or not 0 < int(stamp) < 2**64
                or str(int(stamp)) != stamp):
            raise PermissionError("native writer process identity differs")
        expected = {
            "kind": "netconsole-v2-product-native-launch-writer", "schema": 1,
            "site_id": str(receipt.site_id), "launch_id": launch_id,
            "control_volume_id": control.volume_id, "control_file_id": control.file_id,
            "root_volume_id": root.volume_id, "root_file_id": root.file_id, "site_file_id": site_id,
            "consumed_file_id": consumed_id, "consumed_sha256": sha256(consumed).hexdigest(),
            "pid": pid, "process_creation_stamp": stamp,
        }
        if native._canonical(expected) != payload or writer_id in forbidden:
            raise PermissionError("native writer evidence differs from consumed launch and site")
        _require_writer_exited(pid, int(stamp))
        _require_no_writer_children(pid)
    forbidden.add(writer_id)


def verify_interrupted_tasks(site, *, prior_launch_id, receipt):
    """An unfinished Task needs a native owner binding before the site can open."""
    from netconsole.backend.v2_local_mesh_log_history import verify_interrupted_local_mesh_task

    for domain in ("static", "dynamic", "history"):
        with closing(site._open(domain)):
            pass
    with closing(site._open("tasks")) as db:
        local_mesh_task_id = verify_interrupted_local_mesh_task(site, db, prior_launch_id=prior_launch_id, receipt=receipt)
        has_exports = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_export_tasks'",
        ).fetchone() is not None
        exports = """
              AND NOT EXISTS (
                SELECT 1 FROM product_export_tasks e
                WHERE e.task_id = t.task_id AND e.site_id = p.site_id AND e.state = t.state
                  AND t.parent_task_id IS NULL
              )
        """ if has_exports else ""
        blocked = db.execute(f"""
            SELECT 1 FROM tasks t CROSS JOIN site_meta p
            WHERE t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED','UNCONFIRMED','PREPARATION_ABANDONED')
              AND t.task_id IS NOT ?
              AND NOT EXISTS (
                SELECT 1 FROM collection_admissions a JOIN sessions s USING (session_id, task_id)
                WHERE a.task_id = t.task_id AND t.parent_task_id IS NULL
                  AND a.source_id IS s.source_id AND a.generation_id IS s.generation_id
                  AND ((t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING') AND a.outcome IS NULL
                        AND a.completed_at_ns IS NULL AND a.fact_count IS NULL AND a.error_code IS NULL
                        AND a.raw_receipt_sha256 IS NULL AND a.raw_file_id IS NULL
                        AND a.receipt_file_id IS NULL AND a.raw_locator IS NULL)
                       OR (a.outcome = t.state AND t.state = 'DRAIN_UNCONFIRMED'))
              )
              AND NOT EXISTS (
                SELECT 1 FROM quick_ping_admissions q JOIN sessions s USING (session_id)
                WHERE s.task_id = t.task_id AND s.source_id IS NOT NULL AND s.generation_id IS NOT NULL
                  AND t.parent_task_id IS NULL AND t.state IN ('ADMITTED','DISPATCH_CLAIMED')
              )
              AND NOT EXISTS (
                SELECT 1 FROM parent_task_journals j
                WHERE j.parent_task_id = t.task_id AND j.site_id = p.site_id AND t.parent_task_id IS NULL
                  AND t.state IN ('ADMITTED','RUNNING') AND j.operation = 'FIT_AP_OPTICAL_PARENT'
                  AND j.aggregate_state IN ('PENDING','RUNNING')
              )
              AND NOT EXISTS (
                SELECT 1 FROM parent_child_attempts a
                JOIN parent_child_journals c USING (parent_task_id, child_ref)
                JOIN parent_task_journals j USING (parent_task_id)
                JOIN sessions s ON s.task_id = t.task_id AND s.session_id = a.owner_session_id
                JOIN collection_admissions n ON n.task_id = t.task_id AND n.session_id = s.session_id
                WHERE a.owner_task_id = t.task_id AND a.parent_task_id = t.parent_task_id
                  AND j.site_id = p.site_id AND j.operation = 'FIT_AP_OPTICAL_PARENT'
                  AND j.aggregate_state IN ('PENDING','RUNNING') AND a.attempt_number = c.latest_attempt
                  AND a.state IN ('RUNNING','DRAIN_UNCONFIRMED') AND a.state = c.state
                  AND s.source_id = a.source_id AND s.generation_id = a.generation_id
                  AND n.source_id = s.source_id AND n.generation_id = s.generation_id
                  AND n.device_id = c.target_id AND n.address_id = c.address_id AND n.role = c.address_role
                  AND n.operation = CASE c.child_kind WHEN 'AC_RESOURCES' THEN 'AC_FIT_AP_RESOURCES' ELSE c.child_kind END
                  AND t.state IN ('ADMITTED','RUNNING','DRAIN_UNCONFIRMED')
              )
              {exports}
            LIMIT 1
        """, (local_mesh_task_id,)).fetchone()
    if blocked is not None:
        raise PermissionError("interrupted writer Task states or owner bindings conflict")
