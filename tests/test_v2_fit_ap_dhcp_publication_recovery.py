"""Native Windows DHCP publication crash proof; only transport is synthetic."""

from contextlib import closing
import ctypes
from ctypes import wintypes
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import sys
from textwrap import dedent

import pytest

from netconsole.backend import v2_product_static_publication as publication
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, initialize_integer_site
from test_v2_device_replacement_publication_recovery import (
    _CHILD, _call, _close, _native_publication_product,
)
from test_v2_product_quick_ping_native_control import control_temp as native_control_temp
from test_v2_product_runtime_ac_resources import _OUTPUTS


def _set_process_default_owner_to_user():
    """Change only this disposable test process token, never existing object ACLs."""
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    adv.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008 | 0x0080, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        user = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, user, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        owner = ctypes.c_void_p.from_buffer(user)
        if not adv.SetTokenInformation(token, 4, ctypes.byref(owner), ctypes.sizeof(owner)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(token)


@pytest.fixture
def control_temp():
    if os.name == "nt":
        _set_process_default_owner_to_user()
    yield from native_control_temp.__wrapped__()


_TRANSPORT = dedent("""
    from contextlib import contextmanager, closing
    from types import SimpleNamespace
    from netconsole.backend import v2_product_ac_resources_approval as ac_approval
    from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog

    @contextmanager
    def synthetic_transport(slot, *, credential_provider, **options):
        assert credential_provider(slot).slot == slot
        outputs = OUTPUTS
        # The parent edits only this synthetic command fixture between observations.
        override = arm.with_name('synthetic-ap-address')
        ip = override.read_text() if override.exists() else '192.0.2.41'
        yield SimpleNamespace(host=slot.capture.approved_address,
            send_command_timing=lambda command, **kwargs: outputs[command].replace('192.0.2.41', ip))

    ac_approval.open_native_ac_resource_ssh_session = synthetic_transport

    @contextmanager
    def app_owner(enrollment, **kwargs):
        runtime = kwargs['runtime_admission']
        with runtime.hold_site() as (site, _, __), closing(site._open('static')) as db:
            ac, endpoint = db.execute("SELECT d.device_id,a.address_id FROM devices d JOIN management_addresses a "
                                     "USING(device_id) WHERE kind='ac'").fetchone()
        try:
            with runtime.hold_site() as (site, _, __), runtime.hold_local_source(site):
                pass
        except (PermissionError, ValueError):
            runtime.register_local_source(ac, endpoint)
        coordinator = kwargs['runtime_finite_owners']['AC_FIT_AP_RESOURCES']
        with open_v2_persistent_catalog(enrollment, **kwargs) as app:
            @app.middleware('http')
            async def prepare_synthetic_transport(request, call_next):
                if request.url.path == '/api/v2/integer/catalog/ac-fit-ap-resources/collect':
                    key = request.headers['x-netconsole-ac-resource-request']
                    scope = coordinator.prepare(ac, endpoint, key)
                    coordinator.provide(key, scope, 22, 'fixture', 'synthetic')
                return await call_next(request)
            yield app
""")


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows CONTROL and actual process exit")
def test_dhcp_publication_recovers_after_actual_writer_exit(control_temp, tmp_path):  # noqa: F811
    _set_process_default_owner_to_user()
    (tmp_path / "source").mkdir()
    source = initialize_integer_site(tmp_path / "source", 1)
    line = source.register_organization("synthetic line", "line")
    source.register_site_profile("synthetic DHCP", line)
    source.set_syslog_settings()
    ac = source.register_device("synthetic controller", kind="ac")
    endpoint = source.register_management_address(ac, "PRIMARY", "192.0.2.20")
    prelude = (f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); "
               "from test_v2_fit_ap_dhcp_publication_recovery import _set_process_default_owner_to_user; "
               "_set_process_default_owner_to_user();\n")
    child = _CHILD.replace("raise SystemExit(managed.serve_from_parent(",
                           "OUTPUTS = " + repr(_OUTPUTS) + "\n" + _TRANSPORT +
                           "\nraise SystemExit(managed.serve_from_parent(").replace(
                               "sys.stdin, sys.stdout, fixed_operator_directory=",
                               "sys.stdin, sys.stdout, app_owner=app_owner, fixed_operator_directory=")
    interpreter = str(Path(sys.base_prefix) / "python.exe")
    start, arm, receipt, selection = _native_publication_product(
        control_temp, snapshot=source._export_complete_static_snapshot(), operation=publication.FIT_AP_ADDRESS_CHANGE,
        child_source=child, process_prelude=prelude, executable=interpreter,
    )
    site = PersistentIntegerSite(receipt().root, 1)
    base = f"/api/v2/integer/catalog/ac-fit-ap-resources?site_id=1&ac_id={ac}&address_id={endpoint}"
    action = "/api/v2/integer/catalog/ac-fit-ap-resources"

    def collect(announced, key):
        # HTTP helper uses the exact same authenticated Product session.
        from test_v2_device_replacement_publication_recovery import _HEADERS
        with closing(http.client.HTTPConnection("127.0.0.1", announced["port"], timeout=20)) as conn:
            conn.request("POST", base.replace("?", "/collect?") + "&requested_launch_id=" + announced["launch_id"],
                         headers=_HEADERS | {"x-netconsole-ac-resource-request": key})
            reply = conn.getresponse()
            result = json.loads(reply.read())
            assert reply.status == 200 and result["status"] == "observed", result
        status, current = _call(announced, "GET", base, launch=True)
        assert status == 200, current
        ap, = current["items"]
        picked = {key: str(current[key]) for key in ("source_id", "generation_id", "observed_at_ns", "evidence")}
        picked.update({key: ap[key] for key in ("ap_name", "ap_mac", "ap_ip", "serial_number")})
        return result, picked | {"ac_id": str(ac), "address_id": str(endpoint), "role": "PRIMARY", "address": "192.0.2.20"}

    pending = publication.pending_publication_path(selection.location.directory, publication.FIT_AP_ADDRESS_CHANGE)
    with start("before-marker") as (child, announced, _):
        assert announced["event"] == "listening", announced
        observed, picked = collect(announced, "c" * 32)
        status, registered = _call(announced, "POST", action + "/register?site_id=1", picked, launch=True)
        assert status == 200, registered
        device, old_id = int(registered["device_id"]), int(registered["address_id"])
        arm.with_name("synthetic-ap-address").write_text("192.0.2.42")
        observed, picked = collect(announced, "d" * 32)
        selected = picked | {"fit_ap_id": str(device), "expected_address_id": str(old_id),
                             "expected_address": "192.0.2.41", "replacement_address": "192.0.2.42"}
        protected = {path: path.read_bytes() for path in site.directory.rglob("*")
                     if path.is_file() and (path.suffix == ".sqlite3" and path.name != "static.sqlite3"
                                            or "raw" in path.relative_to(site.directory).parts)}
        assert any("raw" in path.parts and content for path, content in protected.items())
        arm.touch()
        try:
            unexpected = _call(announced, "POST", action + "/change-address?site_id=1", selected, launch=True)
        except (http.client.RemoteDisconnected, ConnectionResetError):
            pass
        else:
            pytest.fail(f"DHCP did not interrupt the actual writer: {unexpected}")
        assert child.wait(timeout=10) == 73
    proof_raw = pending.read_bytes()
    proof = json.loads(proof_raw)
    assert proof["pid"] == child.pid
    committed = site._export_complete_static_snapshot()
    assert sha256(committed).hexdigest() == json.loads(proof["next_receipt"])["static_snapshot_sha256"]
    assert all(path.read_bytes() == content for path, content in protected.items())
    with closing(site._open("static")) as db:
        rows = db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                          (device,)).fetchall()
        assert len(rows) == 2 and rows[0] == (old_id, "192.0.2.41") and rows[1][1] == "192.0.2.42"
        successor = rows[1][0]
        periods = db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id FROM management_address_periods "
            "WHERE address_id IN (?,?) ORDER BY address_id", (old_id, successor),
        ).fetchall()
        assert len(periods) == 2 and periods[0][0] == old_id
        assert periods[0][2] == periods[1][1] and periods[0][3] == successor
        assert periods[1][0] == successor and periods[1][2:] == (None, None)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] >= 2
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] >= 2
    for attempt in range(2):
        with start("current") as (child, announced, events):
            assert announced["event"] == "listening", announced
            assert _call(announced, "GET", "/api/v2/integer/ready")[1]["metadata_edit_enabled"]
            status, repeated = _call(announced, "POST", action + "/change-address?site_id=1", selected, launch=True)
            assert status == 200 and int(repeated["address_id"]) == successor, repeated
            assert site._export_complete_static_snapshot() == committed
            assert all(path.read_bytes() == content for path, content in protected.items())
            if attempt == 1:
                fresh, _ = collect(announced, "e" * 32)
                assert int(fresh["task_id"]) > int(observed["task_id"])
                status, created = _call(announced, "POST", "/api/v2/integer/catalog/devices?site_id=1", {
                    "name": "post-recovery synthetic switch", "kind": "switch", "org_id": line,
                    "primary_address": "192.0.2.90", "backup_address": None,
                }, launch=True)
                assert status == 200 and int(created["device_id"]) > device, created
            _close(child, events)
    assert not pending.exists()
    archived = selection.location.directory / f"fit-ap-address-change-publication-{proof['publication_id']}.json"
    assert archived.read_bytes() == proof_raw
    with closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                          (device,)).fetchall() == rows
        assert db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id FROM management_address_periods "
            "WHERE address_id IN (?,?) ORDER BY address_id", (old_id, successor),
        ).fetchall() == periods
