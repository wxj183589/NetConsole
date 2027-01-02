"""Windows-native CONTROL only: a disposable owner fixture, never DATA or a device."""

from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

import pytest

from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.backend import v2_product_quick_ping_prepare as host
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing
from netconsole.storage.v2_catalog_operator_receipt import TrustedCatalogReceiptLocation, _parse
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl

windows_control = pytest.mark.skipif(os.name != "nt", reason="requires real Windows NTFS CONTROL handles")


def _acl(path, *, shared=False):
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = adv.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = wintypes.BOOL
    set_security = adv.SetFileSecurityW
    set_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    set_security.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    propagation = "OICI" if path.is_dir() else ""
    everyone = "(A;;FR;;;WD)" if shared else ""
    sddl = f"D:P(A;{propagation};FA;;;{_PrivateCaptureAcl()._owner}){everyone}"
    sd = ctypes.c_void_p()
    if not convert(sddl, 1, ctypes.byref(sd), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not set_security(str(path), 4 | 0x80000000, sd):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(sd)


def _record(path, **fields):
    path.write_bytes(json.dumps(fields, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode())


def _records(root, volume, profile_id, grant_id):
    site_id = 51
    root_pin = dict(root_volume_id=volume, root_file_id="d" * 32, ready_marker_sha256="f" * 64)
    # Catalog uses the compact integer wire codec; the product grant
    # contract separately specifies a decimal string for the same site.
    selection = dict(kind="netconsole-v2-catalog-selection", schema=1,
                     site_id=encode_id(site_id), volume_id=volume, file_id=profile_id)
    enrollment = dict(kind="netconsole-v2-catalog-enrollment", schema=1, site_id=encode_id(site_id),
                      state="READY", root=str(root / "never-created-data"), site_schema=3,
                      static_snapshot_sha256="e" * 64, **root_pin)
    intent = dict(
        kind="netconsole-v2-product-quick-ping-preparation", schema=1, site_id=str(site_id), **root_pin,
        static_file_id="1" * 32, guard_file_id="2" * 32, tasks_file_id="3" * 32, history_file_id="4" * 32,
        raw_layer_id="5" * 32, grant_file_id=grant_id, slot_count=4,
        admission_id=10, source_id=11, generation_id=12, device_id=13, address_id=14,
        role="PRIMARY", approved_address="192.0.2.1", issued_at_unix=1000, expires_at_unix=1200,
    )
    return selection, enrollment, intent


def test_native_fixture_uses_distinct_canonical_catalog_and_product_id_types():
    tmp_path = Path(Path.cwd().anchor) / "synthetic-control-fixture"
    selection, enrollment, intent = _records(tmp_path, "1" * 16, "c" * 32, "6" * 32)
    site_id = decode_id(selection["site_id"])
    assert site_id == 51
    location = TrustedCatalogReceiptLocation(
        tmp_path / "NetConsole-V2-Operator" / "catalog-control", selection["volume_id"], selection["file_id"],
    )
    raw = json.dumps(enrollment, separators=(",", ":"), sort_keys=True).encode()
    receipt = _parse(raw, location, site_id, 3)
    assert intent["site_id"] == str(receipt.site_id)
    assert intent.keys() == host._INTENT_FIELDS
    assert tuple(decode_id(intent[key]) for key in host._REQUEST_FIELDS) == (10, 11, 12, 13, 14)


class _ControlRetention:
    """Default to retaining CONTROL unless every phase and owned exit is known."""

    def __init__(self, path, nodeid):
        self.path = path
        self.nodeid = nodeid
        info = path.stat()
        self.identity = (info.st_dev, info.st_ino)
        self.outcomes = {}
        self.processes = []

    def watch_process(self, process):
        # Keep the actual Popen object, not a PID lookup susceptible to reuse.
        self.processes.append((process, process.pid))

    def pytest_runtest_logreport(self, report):
        if report.nodeid != self.nodeid:
            return
        self.outcomes[report.when] = report.outcome
        if report.when != "teardown":
            return
        try:
            info = self.path.stat()
            removable = (
                self.outcomes == dict.fromkeys(("setup", "call", "teardown"), "passed")
                and bool(self.processes)
                and all(p.pid == pid and p.poll() == 0 for p, pid in self.processes)
                and safe_path(self.path) == self.path
                and (info.st_dev, info.st_ino) == self.identity
            )
            if removable:
                shutil.rmtree(self.path)
            else:
                print(f"Native CONTROL evidence retained: {self.path}")
        except (OSError, ValueError):
            # A changed/occupied path is evidence, not permission to force cleanup.
            print(f"Native CONTROL cleanup refused; evidence retained: {self.path}")


@pytest.fixture()
def control_temp(request):
    # Normal pytest basetemp remains in the named TEST tree. Only this
    # synthetic CONTROL fixture runs in the separately approved workspace temp.
    if os.environ.get("NETCONSOLE_TEST_WINDOWS_CONTROL") != "1":
        pytest.skip("requires explicit native CONTROL opt-in and disposable workspace temp")
    workspace_temp = safe_path(repository_workspace_root() / "temp")
    configured = Path(os.environ.get("NETCONSOLE_TEST_WINDOWS_CONTROL_DIR", ""))
    if (
        not configured.is_absolute()
        or configured.parent != workspace_temp
        or re.fullmatch(r"nc-v2-native-control-[a-zA-Z0-9_-]{1,64}", configured.name) is None
        or not workspace_temp.is_dir()
        or safe_path(configured).parent != workspace_temp
    ):
        pytest.fail("native CONTROL needs a new nc-v2-native-control-* child of workspace/temp")
    # The configured path is a batch prefix, never an adopted directory.
    # Retained evidence from one node must not block the next parameter node.
    if configured.exists():
        pytest.fail("native CONTROL batch prefix already exists; refusing reuse")
    configured = configured.with_name(configured.name[:52] + "-" + uuid4().hex)
    # Each node still exclusively creates a fresh, bounded workspace child.
    configured.mkdir(exist_ok=False)
    retention = _ControlRetention(configured, request.node.nodeid)
    # Report delivery happens after all fixture finalizers, including this one.
    # Callers may register owned Popen objects here; absent a witness we retain.
    request.node._native_control_retention = retention
    request.config.pluginmanager.register(retention)
    yield configured


@pytest.fixture()
def control(control_temp, monkeypatch):
    tmp_path = control_temp
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    profile = operator / "catalog-control"
    profile.mkdir()
    _acl(profile)
    grant = profile / host._GRANT
    grant.touch(exist_ok=False)
    with pin_operator_private_windows_profile(profile) as pinned, ExitStack() as held:
        _, grant_identity = pinned.api.open_checked(grant, held, directory=False, read_control=True, snapshot_reader=True)
        volume, profile_id, grant_id = pinned.volume_id, pinned.file_id, bytes(grant_identity.file_id).hex()
    selection, enrollment, intent = _records(tmp_path, volume, profile_id, grant_id)
    _record(operator / "catalog-selection.json", **selection)
    _record(profile / "catalog-enrollment.json", **enrollment)
    calls = []
    admitted = AdmittedQuickPing(51, 10, 15, 16)

    def admit(approval):
        assert approval.approved_address == "192.0.2.1"
        calls.append("admission")
        return admitted

    def allocate(start, *, approved_raw_layer_id, slot_count):
        assert approved_raw_layer_id == "5" * 32 and slot_count == 4
        calls.append("allocation")
        return tuple(TrustedQuickPingRawSlot(start, i, "7" * 32, f"{2*i:032x}", f"{2*i+1:032x}")
                     for i in range(1, slot_count + 1))

    monkeypatch.setattr(host, "time", lambda: 1100)
    monkeypatch.setattr(host, "_verify_preparation_data", lambda _approval, _raw: None)
    monkeypatch.setattr(host, "prepare_persistent_quick_ping", admit)
    monkeypatch.setattr(host, "provision_persistent_quick_ping_raw", allocate)
    return operator, profile / host._INTENT, intent, grant, calls


@windows_control
def test_native_control_needs_protected_exact_intent_and_local_confirmation(control):
    operator, path, intent, grant, calls = control

    def never_confirm(_):
        pytest.fail("invalid approval reached confirmation")

    with pytest.raises(FileNotFoundError):
        host.prepare_fixed_product_quick_ping(operator, confirm=never_confirm)
    _record(path, **{**intent, "root_file_id": "c" * 32})
    with pytest.raises(ValueError, match="invalid product grant"):
        host.prepare_fixed_product_quick_ping(operator, confirm=never_confirm)
    _record(path, **{**intent, "grant_file_id": "6" * 32})
    with pytest.raises(PermissionError, match="grant slot"):
        host.prepare_fixed_product_quick_ping(operator, confirm=never_confirm)
    _record(path, **intent)
    _acl(path, shared=True)
    with pytest.raises(ValueError, match="unrelated identity"):
        host.prepare_fixed_product_quick_ping(operator, confirm=never_confirm)
    _acl(path)
    assert "device 13, address 14 (PRIMARY 192.0.2.1)" in host.inspect_fixed_product_quick_ping(operator)
    assert grant.read_bytes() == b"" and calls == []
    with pytest.raises(PermissionError, match="explicit operator confirmation"):
        host.prepare_fixed_product_quick_ping(operator, confirm=lambda _: False)
    assert grant.read_bytes() == b"" and calls == []

    result = host.prepare_fixed_product_quick_ping(operator, confirm=lambda _: True)
    published = json.loads(grant.read_bytes())
    assert (published["kind"], published["approved_address"], published["task_id"], published["session_id"]) == (
        host._KIND, "192.0.2.1", result.task_id, result.session_id,
    )
    assert calls == ["admission", "allocation"]
    with pytest.raises((ValueError, PermissionError), match="read limit|already occupied"):
        host.prepare_fixed_product_quick_ping(operator, confirm=never_confirm)
    assert calls == ["admission", "allocation"]


@windows_control
def test_native_control_never_admits_reserved_test_data_path(tmp_path):
    reserved = tmp_path / "test-data" / "NetConsole-V2-Operator"
    with pytest.raises(ValueError, match="cannot overlap TEST"):
        with pin_operator_private_windows_profile(reserved):
            pytest.fail("TEST admitted as production CONTROL")
