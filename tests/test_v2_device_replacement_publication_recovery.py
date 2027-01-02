"""Managed Windows replacement crash windows with isolated four-store DATA."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
from textwrap import dedent
from threading import Thread

import pytest

from netconsole.backend import v2_product_static_publication as recovery
from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _SCHEMA_VERSION
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_windows_capture_probe import _Win32
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

_TOKEN = "synthetic-replacement-recovery-session"
_HEADERS = {"x-netconsole-session": _TOKEN, "Content-Type": "application/json"}
_DEVICES = "/api/v2/integer/catalog/devices"

_CHILD = dedent("""
    import json
    import os
    from pathlib import Path
    import sys
    import traceback

    from netconsole.backend import v2_persistent_catalog_child as managed
    from netconsole.backend import v2_persistent_catalog_writer as writer
    from netconsole.backend import v2_product_static_publication as recovery
    from netconsole.backend import v2_product_primary_anchor as anchor
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider, _bind_product_catalog_write_owner

    mode, arm = sys.argv[3], Path(sys.argv[4])
    pending = recovery.pending_publication_path(Path(sys.argv[1]) / 'catalog-control', sys.argv[5])
    write = writer._write_marker_handle
    stage = recovery.stage_pending_publication
    retire = recovery.retire_pending_publication
    recover = recovery.recover_pending_publication
    publish_generation = writer.PersistentCatalogWriteSession._publish_generation
    publish_lineage = anchor.publish_site_static_successor

    def stage_then_exit(*args):
        result = stage(*args)
        if mode == 'pre-commit':
            os._exit(73)
        return result

    def generation_then_exit(session, *handles):
        if arm.is_file() and mode == 'before-marker':
            os._exit(73)
        return publish_generation(session, *handles)

    def write_then_exit(handle, data):
        if mode in ('before-receipt', 'partial-receipt') and arm.is_file() and pending.is_file():
            if data == json.loads(pending.read_bytes())['next_receipt'].encode():
                if mode == 'partial-receipt':
                    write(handle, data[:41])
                os._exit(73)
        return write(handle, data)

    def lineage_then_exit(*args, **kwargs):
        if arm.is_file() and mode == 'before-lineage':
            os._exit(73)
        return publish_lineage(*args, **kwargs)

    def retire_then_exit(*args):
        if mode == 'after-lineage':
            os._exit(73)
        return retire(*args)

    def explain_recovery_failure(*args):
        try:
            return recover(*args)
        except Exception:
            traceback.print_exc()
            raise

    recovery.stage_pending_publication = stage_then_exit
    writer.PersistentCatalogWriteSession._publish_generation = generation_then_exit
    writer._write_marker_handle = write_then_exit
    anchor.publish_site_static_successor = lineage_then_exit
    recovery.retire_pending_publication = retire_then_exit
    recovery.recover_pending_publication = explain_recovery_failure
    raise SystemExit(managed.serve_from_parent(
        sys.stdin, sys.stdout, fixed_operator_directory=Path(sys.argv[1]), bundled_renderer_root=Path(sys.argv[2]),
        product_approval_provider=ProductCollectorApprovalProvider(catalog_write_owner_factory=_bind_product_catalog_write_owner),
    ))
""")


@pytest.fixture
def product(control_temp):  # noqa: F811
    return _native_publication_product(control_temp)


def _native_publication_product(fixture_root, *, snapshot=None, operation=recovery.DEVICE_REPLACEMENT,
                                child_source=None, executable=None):
    _acl(fixture_root)
    operator = fixture_root / "NetConsole-V2-Operator"
    business, renderer = fixture_root / "business", fixture_root / "renderer"
    business.mkdir()
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    env = os.environ.copy()
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
               NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    if executable is not None:
        from site import getsitepackages

        # Direct interpreter startup must retain this pytest venv's dependencies.
        env["PYTHONPATH"] = os.pathsep.join((env["PYTHONPATH"], *getsitepackages()))
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_STORAGE_MODE"):
        env.pop(key, None)
    first = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profiles, v2_product_first_run as first; "
        "profiles._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32; raise SystemExit(first.main())"
    )
    preview = {"command": "preview-first-empty", "display_name": "Replacement fixture", "data_parent": str(business)}
    if snapshot is not None:
        inbox = fixture_root / "incoming"
        inbox.mkdir()
        _acl(inbox)
        package = inbox / "Static.json"
        package.write_bytes(snapshot)
        preview = {"command": "preview-first-import", "data_parent": str(business), "package": str(package)}
    steps = [preview, {"command": "confirm-first-import", "preview_id": "a" * 32}]
    created = subprocess.run([executable or sys.executable, "-B", "-c", first, str(operator)],
                             input="".join(json.dumps(step) + "\n" for step in steps),
                             env=env, capture_output=True, encoding="utf-8", timeout=20)
    assert created.returncode == 0, created.stdout + created.stderr
    selection = controls.read_fixed_catalog_selection(operator)

    def receipt():
        return controls.read_approved_catalog_receipt(selection.location, expected_site_id=1,
                                                      expected_site_schema=_SCHEMA_VERSION)

    arm = fixture_root / "interrupt-publication"
    wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
            "session_token": _TOKEN, "launch_id": "b" * 32}

    @contextmanager
    def start(mode):
        command = [executable or sys.executable, "-B", "-c", child_source or _CHILD,
                   str(operator), str(renderer), mode, str(arm), operation]
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as child:
            events = Queue()

            def pump():
                for line in child.stdout:
                    events.put(json.loads(line))

            reader = Thread(target=pump, daemon=True)
            reader.start()
            try:
                child.stdin.write(json.dumps(wire) + "\n")
                child.stdin.flush()
                yield child, events.get(timeout=25), events
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                reader.join(timeout=2)

    return start, arm, receipt, selection


def _call(announcement, method, path, payload=None, *, launch=False):
    if launch:
        path += "&requested_launch_id=" + announcement["launch_id"]
    with closing(http.client.HTTPConnection("127.0.0.1", announcement["port"], timeout=15)) as conn:
        conn.request(method, path, headers=_HEADERS, body=None if payload is None else json.dumps(payload))
        reply = conn.getresponse()
        return reply.status, json.loads(reply.read())


def _close(child, events):
    child.stdin.close()
    assert child.wait(timeout=20) == 0
    assert events.get(timeout=5) == {"event": "closed"}


@pytest.mark.skipif(os.name != "nt", reason="requires native protected Windows startup and exclusive guards")
@pytest.mark.parametrize("fault", ["pre-commit", "before-marker", "before-receipt", "partial-receipt", "before-lineage",
                                   "after-lineage", "no-proof", "wrong-static", "guard-held"])
def test_replacement_recovers_only_the_committed_native_generation(product, fault):
    start, arm, receipt, selection = product
    initial = receipt()
    site = PersistentIntegerSite(initial.root, initial.site_id)
    control = selection.location.directory
    pending = recovery.pending_publication_path(control, recovery.DEVICE_REPLACEMENT)
    marker = initial.root / ".netconsole-v2-persistent"
    enrollment = control / "catalog-enrollment.json"
    base = {"name": "Synthetic replacement", "kind": "switch", "org_id": 1,
            "primary_address": "192.0.2.12", "backup_address": None}

    with start("before-marker" if fault in {"no-proof", "wrong-static", "guard-held"} else fault) as (child, announced, _):
        assert announced["event"] == "listening", announced
        assert _call(announced, "GET", "/api/v2/integer/ready")[1]["metadata_edit_enabled"]
        status, device = _call(announced, "POST", f"{_DEVICES}?site_id=1", base, launch=True)
        assert status == 200, device
        original = device["device_id"]
        status, result = _call(announced, "DELETE", f"{_DEVICES}/{original}?site_id=1")
        assert status == 200, result
        previous = receipt()
        previous_marker = marker.read_bytes()
        previous_receipt = enrollment.read_bytes()
        protected = {path: path.read_bytes() for path in site.directory.glob("*.sqlite3")
                     if path.name != "static.sqlite3"}
        arm.touch()
        try:
            unexpected = _call(announced, "POST", f"{_DEVICES}/{original}/replace?site_id=1",
                               {**base, "expected_primary_address_id": 1}, launch=True)
        except (http.client.RemoteDisconnected, ConnectionResetError):
            pass
        else:
            pytest.fail(f"replacement did not reach the interruption: {unexpected}")
        assert child.wait(timeout=10) == 73

    proof = json.loads(pending.read_bytes())
    assert proof["previous_marker"].encode() == previous_marker
    assert proof["previous_receipt"].encode() == previous_receipt
    if fault in {"pre-commit", "before-marker", "no-proof", "wrong-static", "guard-held"}:
        assert marker.read_bytes() == previous_marker and enrollment.read_bytes() == previous_receipt
    elif fault == "before-receipt":
        assert marker.read_bytes() == proof["next_marker"].encode() and enrollment.read_bytes() == previous_receipt
    if fault == "no-proof":
        pending.rename(pending.with_suffix(".retained"))
        marker.write_bytes(recovery._blocked_marker(previous_marker))
    if fault == "wrong-static":
        with closing(sqlite3.connect(site.directory / "static.sqlite3")) as db, db:
            db.execute("UPDATE devices SET name='unexpected' WHERE device_id=?", (int(original),))
    if fault == "guard-held":
        with ExitStack() as held:
            _Win32().open_checked(site.directory / recovery.PERSISTENT_COLLECTOR_GUARD_NAME,
                                  held, directory=False, raw_writer=True)
            with start("current") as (child, announced, _):
                assert announced == {"event": "startup-blocked"}
                assert child.wait(timeout=10) == 1
            assert marker.read_bytes() == previous_marker and enrollment.read_bytes() == previous_receipt

    if fault in {"pre-commit", "no-proof", "wrong-static"}:
        files = [marker, enrollment, site.directory / "static.sqlite3", *protected]
        if fault == "pre-commit":
            files.extend((pending, site.directory / "static.sqlite3-journal"))
        before = {path: path.read_bytes() for path in files}
        with start("current") as (child, announced, _):
            assert announced == {"event": "startup-blocked"}
            assert child.wait(timeout=10) == 1
        assert all(path.read_bytes() == content for path, content in before.items())
        return

    with start("current") as (child, announced, events):
        assert announced["event"] == "listening", announced
        status, ready = _call(announced, "GET", "/api/v2/integer/ready")
        assert status == 200 and ready["metadata_edit_enabled"], ready
        assert not pending.exists()
        after = receipt()
        snapshot = site._export_complete_static_snapshot()
        assert sha256(snapshot).hexdigest() == after.static_snapshot_sha256
        assert sha256(marker.read_bytes()).hexdigest() == after.ready_marker_sha256
        assert marker.read_bytes() == proof["next_marker"].encode()
        assert enrollment.read_bytes() == proof["next_receipt"].encode()
        verify_site_static_ancestor(selection, after, previous.ready_marker_sha256, previous.static_snapshot_sha256)
        with closing(site._open("static")) as db:
            rows = db.execute("SELECT device_id, retired, address_id FROM devices JOIN management_addresses USING(device_id) ORDER BY device_id").fetchall()
            assert rows == [(1, 1, 1), (2, 0, 2)]
        assert all(path.read_bytes() == prior for path, prior in protected.items())
        _close(child, events)
    stable = marker.read_bytes(), enrollment.read_bytes(), snapshot
    with start("current") as (child, announced, events):
        assert announced["event"] == "listening", announced
        assert _call(announced, "GET", "/api/v2/integer/ready")[1]["metadata_edit_enabled"]
        assert stable == (marker.read_bytes(), enrollment.read_bytes(), site._export_complete_static_snapshot())
        _close(child, events)
