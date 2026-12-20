"""Only the trusted Windows TEST fixture may stage and compare RC owner metadata."""
from __future__ import annotations

from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
from uuid import uuid4

from netconsole.core.rc_storage_admission import RcStorageRejected, admit_owned_rc_storage
from netconsole.storage.v2_windows_capture_acl import _function
from netconsole.storage.v2_windows_rc_test_preflight import RcTestRole, _PrivateCaptureAcl, _Win32, _test_run
from scripts.build import prepare_rc_stage

_CHECKOUT = Path(prepare_rc_stage.__file__).resolve().parents[2]


def _strict_json(raw: bytes):
    def fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise RcStorageRejected("duplicate RC metadata field")
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=fields)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RcStorageRejected("invalid RC TEST JSON metadata") from exc


def _create_owned_stage_leaf(role: RcTestRole, run_id: str, acl: _PrivateCaptureAcl) -> Path:
    """Called only under the live protected parent pin; no generic path input."""
    parent = _test_run(role, run_id) / "stage-source" / "dist" / "_v2_rc_isolated_stages"

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]

    native = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = _function(
        native, "ConvertStringSecurityDescriptorToSecurityDescriptorW", wintypes.BOOL,
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
    )
    create = _function(kernel, "CreateDirectoryW", wintypes.BOOL, wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes))
    free = _function(kernel, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
    descriptor = ctypes.c_void_p()
    owner = acl._owner
    # Explicit, protected, inheritable actual user SID; never the OW placeholder.
    if not convert(f"O:{owner}D:P(A;OICI;FA;;;{owner})", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        for _ in range(8):
            stage = parent / f"{role.value}-{uuid4().hex}"
            if create(str(stage), ctypes.byref(attributes)):
                return stage
            error = ctypes.get_last_error()
            if error not in (80, 183):  # Existing name; never open or overwrite it.
                raise ctypes.WinError(error)
        raise FileExistsError("RC TEST unique staging leaf could not be allocated")
    finally:
        if free(descriptor):
            raise ctypes.WinError(ctypes.get_last_error())

def verify_rc_owned_stage(role: RcTestRole, run_id: str) -> None:
    """Exercise the real closed staging/admission contracts under same-directory pins.

    No caller paths, supplied manifests, process starts, or reusable authority.
    This can only make a fresh source-only stage in a prepared repository TEST fixture.
    """
    run = _test_run(role, run_id)
    api, acl = _Win32(), _PrivateCaptureAcl()
    with ExitStack() as held:
        ancestry = tuple(reversed(run.parents))
        drive, identity = api.open_checked(ancestry[0], held, directory=True)
        api._require_local_ntfs(ancestry[0].anchor, drive)
        volume = identity.volume

        def pin(path, *, directory, private=True, protected=False):
            handle, current = api.open_checked(
                path, held, directory=directory, read_control=private, snapshot_reader=not directory,
            )
            if current.volume != volume:
                raise RcStorageRejected("RC TEST stage crossed a volume boundary")
            if private:
                acl.check(handle, protected=protected)
            return handle, bytes(current.file_id)

        def snapshot(path, limit):
            handle, identity = pin(path, directory=False)
            return api.read_snapshot(handle, api.snapshot_length(handle, limit)), identity

        for ancestor in ancestry[1:]:
            pin(ancestor, directory=True, private=False)
        _, run_id_native = pin(run, directory=True, protected=True)

        # Test-only staging source has its own layout, never the profile or backend.
        project = run / "stage-source"
        manifest_path = project / prepare_rc_stage._IDENTITY_PATH
        for folder in reversed(manifest_path.parents):
            if folder.is_relative_to(project):
                pin(folder, directory=True)
        stage_parent = project / "dist" / "_v2_rc_isolated_stages"
        pin(stage_parent.parent, directory=True)
        pin(stage_parent, directory=True, protected=True)
        canonical = (_CHECKOUT / prepare_rc_stage._IDENTITY_PATH).read_bytes()
        source, _ = snapshot(manifest_path, 16 * 1024)
        if source != canonical:
            raise RcStorageRejected("RC TEST stage manifest differs from the trusted checkout")
        manifest = _strict_json(source)
        plan = prepare_rc_stage.identity_plan(manifest, role.value)
        paired = {key: plan[key] for key in ("schemaVersion", "flavor", "artifactKind", "appId")}

        roots = (run / plan["profileNamespace"], run / plan["backendDataNamespace"])
        identities = {run: run_id_native}
        for directory, kind in zip(roots, ("profile", "backend"), strict=True):
            _, identities[directory] = pin(directory, directory=True, protected=True)
            marker = directory / ".netconsole-rc-owner.json"
            marker_bytes, identities[marker] = snapshot(marker, 2048)
            if _strict_json(marker_bytes) != {**paired, "namespace": directory.name, "role": kind}:
                raise RcStorageRejected("RC TEST owner marker differs from the generated identity")
        if len(set(identities.values())) != len(identities):
            raise RcStorageRejected("RC TEST directories and markers must be distinct")
        accepted = admit_owned_rc_storage(run, plan)
        if (accepted.profile, accepted.backend) != roots:
            raise RcStorageRejected("RC TEST admission escaped the native pins")
        # Re-open the exact core-admitted objects while the original handles
        # still prevent replacement or marker writes.
        for path, expected_id in identities.items():
            directory = path == run or path in roots
            _, current_id = pin(path, directory=directory, protected=directory)
            if current_id != expected_id:
                raise RcStorageRejected("RC TEST admission identity changed within its scope")

        stage = _create_owned_stage_leaf(role, run_id, acl)
        if stage.parent != stage_parent:
            raise RcStorageRejected("RC TEST generated stage escaped the pinned output")
        _, stage_identity = pin(stage, directory=True, protected=True)
        if stage_identity in identities.values() or any(stage.iterdir()):
            raise RcStorageRejected("RC TEST stage is not a fresh empty directory")
        prepare_rc_stage._write_closed_stage(stage, plan, manifest[role.value]["packageName"])
        received, _ = snapshot(stage / "rc-stage.json", 16 * 1024)
        package, _ = snapshot(stage / "electron-package-metadata.json", 16 * 1024)
        stub, _ = snapshot(stage / "rc_backend_entry.py", 16 * 1024)
        if (
            _strict_json(received) != {**plan, "freezePlan": prepare_rc_stage._freeze_plan(plan)}
            or _strict_json(package) != {"name": manifest[role.value]["packageName"], "netconsoleRcTestIdentity": paired}
            or stub.decode("utf-8").replace("\r\n", "\n") != prepare_rc_stage._BOOTSTRAP.format(identity=repr(plan))
        ):
            raise RcStorageRejected("generated closed RC TEST identities did not match their pinned owners")
