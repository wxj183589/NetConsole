"""Synthetic product clean-close proof, native-copy contract and independent cold read."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from time import time
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_closed_site_copy as closed_copy
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend import v2_product_stopped_site_copy as product_source
from netconsole.repositories import v2_integer_site_copy_read as copy_read
from netconsole.repositories import v2_integer_site_copy_source as copy_source
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.storage import v2_host_operator_approval as grants
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory
from test_v2_integer_site_copy_read import (
    _SyntheticNative, _directory_rows, _wire,
    copied_site, copy_destination, stopped_source,  # noqa: F401
)

_LAUNCH = "a"*32


@pytest.fixture
def approved_closed_copy(copy_destination, tmp_path, monkeypatch):  # noqa: F811
    initial, _, _, destination, destination_native, acl, _ = copy_destination
    formal = tmp_path / "formal-data"
    formal.mkdir()
    directory = formal / str(initial.site_id)
    initial.directory.rename(directory)
    root_id = "ee"*16
    source = replace(initial, directory=directory, approved_data_root_file_id=root_id)
    operator = tmp_path / "NetConsole-V2-Operator"
    control = operator / "catalog-control"
    control.mkdir(parents=True)
    control_id = "ac"*16
    # Synthetic profile only; no actual product TEST role admission.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control, source.source_volume_id, control_id), source.site_id,
    )
    marker=_wire({"kind":"netconsole-v2-persistent","schema":1,"state":"READY","profile":"integer-v2","site_schema":3,
        "site_id":str(source.site_id),"root_volume_id":source.source_volume_id,"root_file_id":root_id,"static_snapshot_sha256":"f"*64})
    (formal/".netconsole-v2-persistent").write_bytes(marker)
    receipt = ApprovedCatalogReceipt(
        formal, source.source_volume_id, root_id, source.site_id, 3, "f"*64, sha256(marker).hexdigest(),
    )
    active = {"guard": False}
    held_profiles = []

    class Native(_SyntheticNative):
        def open_checked(self, path, held, *, directory, read_control, snapshot_reader=None, raw_writer=False):
            if not path.exists():
                raise FileNotFoundError(path)
            if path == source.directory / copy_source._GUARD and active["guard"]:
                raise PermissionError("collector guard busy")
            handle, _ = super().open_checked(path, held, directory=directory, read_control=read_control,
                                               snapshot_reader=not directory if snapshot_reader is None else snapshot_reader)
            guess = {
                source.directory: bytes.fromhex(source.source_file_id),
                source.directory / copy_source._GUARD: bytes.fromhex(source.approved_guard_file_id),
            }.get(path, path.stat().st_ino.to_bytes(16, "little"))
            return handle, SimpleNamespace(volume=int(source.source_volume_id, 16), file_id=guess)

        def create_empty_raw_slot(self, path, held):
            handle = held.enter_context(path.open("xb+"))
            return handle, SimpleNamespace(volume=int(source.source_volume_id, 16),
                                           file_id=path.stat().st_ino.to_bytes(16, "little"))

        @staticmethod
        def read_snapshot(handle, length):
            return handle.read(length)

    driver = Native()

    @contextmanager
    def control_pin(path):
        assert path == control
        held_profiles.append(path)
        try:
            with ExitStack() as held:
                yield HeldPrivateWindowsDirectory(path, driver, acl, held, source.source_volume_id, control_id)
        finally:
            held_profiles.pop()

    @contextmanager
    def source_pin(path):
        assert path == formal and held_profiles
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(path, driver, acl, held, source.source_volume_id, root_id)

    @contextmanager
    def destination_pin(path):
        assert path == destination.parent
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(
                path, destination_native, acl, held, destination.approved_parent_volume_id,
                destination.approved_parent_file_id,
            )

    monkeypatch.setattr(grants, "_protected_profile", control_pin)
    monkeypatch.setattr(product_source, "pin_persistent_windows_root", source_pin)
    monkeypatch.setattr(copy_source, "pin_persistent_windows_root", source_pin)
    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", destination_pin)
    monkeypatch.setattr(launch, "_write_marker_handle", lambda handle, data: (handle.write(data), handle.flush()))
    fields = {
        "schema": 1, "site_id": str(source.site_id), "root_volume_id": source.source_volume_id,
        "root_file_id": root_id, "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
    }
    now = int(time())
    intent = {
        **fields, "kind": launch._KIND, "issued_at_unix": now - 1, "expires_at_unix": now + 60,
    }
    (control / launch._FILENAME).write_bytes(_wire(intent))
    approval = {
        **fields, "kind": closed_copy._KIND, "source_file_id": source.source_file_id,
        "guard_file_id": source.approved_guard_file_id,
        "destination_parent": str(destination.parent), "destination_name": destination.name,
        "destination_volume_id": destination.approved_parent_volume_id,
        "destination_parent_file_id": destination.approved_parent_file_id,
    }
    approval_path = control / closed_copy._FILENAME

    def stage(value):
        approval_path.write_bytes(_wire(value))

    stage(approval)
    return SimpleNamespace(
        consume=lambda: launch.consume_product_native_launch(selection, receipt),
        source=source, destination=destination, receipt=receipt, selection=selection,
        control=control, driver=driver, intent=intent, approval=approval, stage=stage,
        source_pin=source_pin,destination_pin=destination_pin,
        active=active, held_profiles=held_profiles,
        copy=lambda: closed_copy.copy_closed_product_site(selection, receipt, _LAUNCH),
        close=lambda: launch.persist_product_native_launch_closed(selection, receipt, _LAUNCH),
        approval_path=approval_path,
    )


def test_real_copy_pipeline_only_after_current_clean_close_and_cold_reads_complete_data(approved_closed_copy):
    f = approved_closed_copy
    target = f.destination.parent / f.destination.name
    original = _directory_rows(f.source.directory)
    assert f.consume() == _LAUNCH
    with pytest.raises(FileNotFoundError):
        f.copy()
    assert not target.exists()
    # The product's real callback is invoked by the test after its synthetic
    # writer fixture has closed. It is not a native Windows shutdown proof.
    f.close()
    result = f.copy()
    assert result.directory == target and result.manifest_sha256 == sha256(result.manifest).hexdigest()
    assert _directory_rows(f.source.directory) == original
    enrollment = copy_read.TrustedStoppedSiteCopyEnrollment(
        result.directory, result.site_id, result.destination_volume_id, result.destination_file_id,
        result.manifest_sha256, approved_destination_parent_file_id=f.destination.approved_parent_file_id,
    )
    with copy_read.open_verified_stopped_site_copy(enrollment, result.manifest) as site:
        assert IntegerCatalog(site).list_devices().items[0].name == "Copied switch"
        with closing(site._open("history")) as history:
            assert history.execute("SELECT event_kind FROM device_events").fetchone() == ("link-event",)
        assert (site.directory / "raw" / "capture.sealed").read_bytes() == b"test evidence"
    assert not site.active()
    with pytest.raises(FileExistsError):
        f.copy()
    assert not f.held_profiles and _directory_rows(f.source.directory) == original


@pytest.mark.parametrize("fault", ["missing-approval", "old-launch", "rotated-intent", "changed-consumed", "changed-proof", "wrong-source",
                                    "active-writer", "overlapping-data", "overlapping-control"])
def test_refuses_unapproved_stale_or_active_copy_before_destination_creation(approved_closed_copy, fault):
    f = approved_closed_copy
    assert f.consume() == _LAUNCH
    f.close()
    if fault == "missing-approval":
        f.approval_path.unlink()
    elif fault == "old-launch":
        f.stage({**f.approval, "launch_id": "b"*32})
    elif fault == "rotated-intent":
        (f.control / launch._FILENAME).write_bytes(_wire({**f.intent, "launch_id": "b"*32}))
    elif fault == "changed-consumed":
        (f.control / f"product-native-launch-{_LAUNCH}-consumed.proof").write_bytes(b"stale")
    elif fault == "changed-proof":
        path = f.control / f"product-native-launch-{_LAUNCH}-closed.proof"
        path.write_bytes(b"stale")
    elif fault == "wrong-source":
        f.stage({**f.approval, "source_file_id": "ff"*16})
    elif fault == "active-writer":
        f.active["guard"] = True
    elif fault == "overlapping-data":
        f.stage({**f.approval, "destination_parent": str(f.receipt.root)})
    elif fault == "overlapping-control":
        f.stage({**f.approval, "destination_parent": str(f.control.parent)})
    with pytest.raises((OSError, ValueError)):
        f.copy()
    assert not list(f.destination.parent.iterdir())
    assert not f.held_profiles



@pytest.mark.parametrize("mode", ["copy", "ordinary-close", "wrong-launch", "failed-drain", "proof-failure", "grant-changed"])
def test_real_child_pipe_copies_only_after_lease_exit_and_proof(approved_closed_copy, monkeypatch, mode):
    import json
    from io import StringIO
    import os
    from threading import Event, Thread
    import uvicorn
    from fastapi import FastAPI
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider
    from netconsole.storage import v2_persistent_bootstrap as native

    f = approved_closed_copy
    ready, stopped, lease_closed = Event(), Event(), Event()
    calls = []

    @contextmanager
    def owner(_enrollment, **kwargs):
        assert kwargs["launch_id"] == _LAUNCH
        app = FastAPI()
        app.state.request_quick_ping_shutdown = stopped.set
        app.state.probe_owned_shutdown = lambda: "closed" if stopped.is_set() and mode != "failed-drain" else "failed"
        try:
            yield app
        finally:
            lease_closed.set()

    @contextmanager
    def runtime(_path):
        yield

    @contextmanager
    def log_root(path):
        assert path == f.receipt.root
        yield SimpleNamespace(canonical_root=path, volume_id=f.receipt.root_volume_id,
                              file_id=f.receipt.root_file_id)

    def missing(*_args):
        raise FileNotFoundError

    real_copy = child.copy_closed_product_site
    def copy_after_close(*args, **kwargs):
        assert stopped.is_set() and lease_closed.is_set()
        assert (f.control / f"product-native-launch-{_LAUNCH}-closed.proof").exists()
        calls.append("copy")
        return real_copy(*args, **kwargs)

    # This independent fixed-copy fixture uses a placeholder ROOT marker and
    # does not supply an ordinary runtime admission. Make that existing scope
    # unavailable at its real native pin boundary, not through a fake runtime.
    from netconsole.backend import v2_product_runtime_admission as runtime_admission
    monkeypatch.setattr(runtime_admission, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    monkeypatch.setattr(runtime_admission, "pin_persistent_windows_root", lambda *_: (_ for _ in ()).throw(ValueError("fixed-copy fixture has no ordinary runtime root")))
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda *_: None)
    monkeypatch.setattr(child, "open_static_export_destination", missing)
    monkeypatch.setattr(child, "read_static_catalog_import_approval", missing)
    monkeypatch.setattr(child, "rotate_stopped_product_native_launch", missing)
    monkeypatch.setattr(native, "pin_operator_private_windows_profile", runtime)
    monkeypatch.setattr(native, "pin_persistent_windows_root", log_root)
    monkeypatch.setattr(child, "copy_closed_product_site", copy_after_close)
    if mode == "proof-failure":
        monkeypatch.setattr(child, "persist_product_native_launch_closed", missing)
    real_startup = uvicorn.Server.startup

    async def startup(server, *args, **kwargs):
        await real_startup(server, *args, **kwargs)
        if server.started:
            ready.set()
    monkeypatch.setattr(uvicorn.Server, "startup", startup)

    input_read, input_write = os.pipe()
    output, result = StringIO(), []
    with os.fdopen(input_read) as incoming, os.fdopen(input_write, "w") as sender:
        receiver = Thread(target=lambda: result.append(child.serve_from_parent(
            incoming, output, app_owner=owner, product_approval_provider=ProductCollectorApprovalProvider(),
        )), daemon=True)
        receiver.start()
        try:
            sender.write(json.dumps({
                "schema": 1, "profile": "persistent-readonly", "session_token": "synthetic-copy-session-token-32chars",
                "operator_directory": str(f.control.parent), "launch_id": "b"*32,
            }) + "\n")
            sender.flush()
            assert ready.wait(5), output.getvalue()
            assert not calls and not (f.destination.parent / f.destination.name).exists()
            if mode == "grant-changed":
                f.stage({**f.approval, "destination_name": "different-target"})
            request = {"command": "shutdown"} if mode == "ordinary-close" else {
                "command": "stop-and-copy-site", "request_id": "c"*32, "site_id": str(f.source.site_id),
                "launch_id": "b"*32 if mode == "wrong-launch" else _LAUNCH,
            }
            sender.write(json.dumps(request) + "\n")
            sender.flush()
            receiver.join(10)
        finally:
            sender.close()
            receiver.join(10)
    assert not receiver.is_alive() and result == [0]
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    target = f.destination.parent / f.destination.name
    assert events[0]["stopped_site_copy_target"] == str(target)
    assert events[-1] == {"event": "closed"}
    if mode == "ordinary-close":
        assert len(events) == 2 and not calls
    else:
        assert events[1] == {
            "event": "stopped-site-copy", "request_id": "c"*32,
            "status": "saved" if mode == "copy" else "unconfirmed" if mode == "grant-changed" else "failed",
        }
        assert calls == (["copy"] if mode in {"copy", "grant-changed"} else [])
    assert target.exists() is (mode == "copy")
    assert not (target.parent / "different-target").exists()
    manifest = f.control / f"product-stopped-site-copy-{_LAUNCH}.manifest.json"
    result_proof = f.control / f"product-stopped-site-copy-{_LAUNCH}-result.proof"
    if mode == "copy":
        proof = json.loads(result_proof.read_bytes())
        assert proof["manifest_sha256"] == sha256(manifest.read_bytes()).hexdigest()
        assert proof["destination"] == str(target)
        enrollment = copy_read.TrustedStoppedSiteCopyEnrollment(
            target, f.source.site_id, proof["destination_volume_id"], proof["destination_file_id"],
            proof["manifest_sha256"], approved_destination_parent_file_id=proof["destination_parent_file_id"],
        )
        with copy_read.open_verified_stopped_site_copy(enrollment, manifest.read_bytes()) as site:
            assert IntegerCatalog(site).list_devices().items[0].name == "Copied switch"
    else:
        assert not manifest.exists() and not result_proof.exists()

@pytest.mark.parametrize("sidecar_collision", ["none", "before", "after"])
def test_ordinary_selected_copy_no_manual_grant_actual_closed_manifest_and_cold_read(approved_closed_copy,monkeypatch,sidecar_collision):
    from netconsole.storage import v2_persistent_bootstrap as bootstrap
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
    f=approved_closed_copy
    f.approval_path.unlink()
    monkeypatch.setattr(bootstrap,"pin_selected_windows_directory",f.destination_pin)
    monkeypatch.setattr(bootstrap,"pin_persistent_windows_root",f.source_pin)
    monkeypatch.setattr(controls,"read_approved_catalog_receipt",lambda *a,**kw:f.receipt)
    r=f.receipt
    enrollment=TrustedV2CatalogEnrollment(r.root,r.site_id,r.ready_marker_sha256,r.root_volume_id,r.root_file_id,r.static_snapshot_sha256)
    def file_id(name):return (f.source.directory/name).stat().st_ino.to_bytes(16,"little").hex()
    runtime=SimpleNamespace(_receipt=r,_selection=f.selection,launch_id=_LAUNCH,enrollment=enrollment,
        require_current=lambda:None,pins=SimpleNamespace(reservation=SimpleNamespace(guard_file_id=f.source.approved_guard_file_id),
        static_file_id=file_id("static.sqlite3"),dynamic_file_id=file_id("dynamic.sqlite3"),
        tasks_file_id=file_id("tasks.sqlite3"),history_file_id=file_id("history.sqlite3"),raw_layer_id=file_id("raw")))
    assert f.consume()==_LAUNCH
    # Production runtime's root pin has already proven source identity. This
    # fixture requires protected launch scope during its native source seam.
    with grants._protected_profile(f.control):
        action=closed_copy.prepare_selected_stopped_copy(runtime,str(f.destination.parent))
    target=action.destination.parent/action.destination.name
    original=_directory_rows(f.source.directory)
    with pytest.raises(FileNotFoundError):
        closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
    assert not target.exists()
    f.close()
    f.active["guard"]=True
    with pytest.raises(PermissionError):
        closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
    assert not target.exists()
    f.active["guard"]=False
    sidecar=target.parent/(target.name+".manifest.json")
    if sidecar_collision=="before":
        sidecar.write_bytes(b"independent existing sidecar")
        with pytest.raises(FileExistsError):
            closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
        assert not target.exists()
        assert sidecar.read_bytes()==b"independent existing sidecar"
        assert _directory_rows(f.source.directory)==original
        return
    if sidecar_collision=="after":
        # Inject a competing manifest just after Data and the protected result
        # receipt have been published. The real exclusive file creation must
        # fail, and the caller must not report an ordinary no-copy collision.
        from netconsole.application.rail_transit import v2_stopped_site_copy as store
        original_write=store._write_new_file
        def write_with_collision(parent,path,*args,**kwargs):
            if path==sidecar:
                assert target.is_dir()
                sidecar.write_bytes(b"independent competing sidecar")
            return original_write(parent,path,*args,**kwargs)
        monkeypatch.setattr(store,"_write_new_file",write_with_collision)
        with pytest.raises(OSError,match="publication or source manifest is unconfirmed") as uncertain:
            closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
        assert not isinstance(uncertain.value,FileExistsError)
        assert isinstance(uncertain.value.__cause__,FileExistsError)
        assert sidecar.read_bytes()==b"independent competing sidecar"
        assert (target/"raw"/"capture.sealed").read_bytes()==b"test evidence"
        assert _directory_rows(f.source.directory)==original
        manifest=f.control/f"product-stopped-site-copy-{_LAUNCH}.manifest.json"
        protected=f.control/f"product-stopped-site-copy-{_LAUNCH}-result.proof"
        import json
        proof=json.loads(protected.read_bytes())
        reader=copy_read.TrustedStoppedSiteCopyEnrollment(target,r.site_id,proof["destination_volume_id"],proof["destination_file_id"],
            proof["manifest_sha256"],approved_destination_parent_file_id=action.destination.approved_parent_file_id)
        with copy_read.open_verified_stopped_site_copy(reader,manifest.read_bytes()) as site:
            assert IntegerCatalog(site).list_devices().items[0].name=="Copied switch"
        return
    result=closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
    assert result.directory==target and _directory_rows(f.source.directory)==original
    proof=f.control/f"product-stopped-site-copy-{_LAUNCH}-result.proof"
    assert proof.exists()
    reader=copy_read.TrustedStoppedSiteCopyEnrollment(target,r.site_id,result.destination_volume_id,result.destination_file_id,
        result.manifest_sha256,approved_destination_parent_file_id=action.destination.approved_parent_file_id)
    with copy_read.open_verified_stopped_site_copy(reader,result.manifest) as site:
        assert IntegerCatalog(site).list_devices().items[0].name=="Copied switch"
        assert (site.directory/"raw"/"capture.sealed").read_bytes()==b"test evidence"
        with closing(site._open("history")) as db:
            assert db.execute("SELECT event_kind FROM device_events").fetchone()==("link-event",)
    with pytest.raises(FileExistsError):
        closed_copy.copy_selected_closed_product_site(f.selection,r,_LAUNCH,action)
    # Native ordinary selection of independent moved copy and SOURCE manifest.
    from netconsole.backend.v2_product_copy_reader import hold_selected_copy_reader,preview_selected_copy_reader
    from netconsole.backend.v2_persistent_copy_catalog import open_v2_stopped_copy_catalog
    from fastapi.testclient import TestClient
    sidecar=target.parent/(target.name+".manifest.json")
    assert sidecar.read_bytes()==result.manifest
    moved=target.with_name("relocated-copy");target.rename(moved)
    preview=preview_selected_copy_reader(runtime,f.control.parent,str(moved),str(sidecar))
    assert preview["site_id"]==str(r.site_id) and preview["manifest_sha256"]==result.manifest_sha256
    before=_directory_rows(moved)
    with hold_selected_copy_reader(f.control.parent,r.root,moved,sidecar) as (reader,raw,binding):
        assert binding==preview["digest"]
        with open_v2_stopped_copy_catalog(reader,raw,session_token="x"*32,launch_id="b"*32,pin_destination=f.destination_pin) as app:
            with TestClient(app) as client:
                response=client.get("/api/v2/integer/ready",headers={"X-NetConsole-Session":"x"*32})
                assert response.status_code==200 and response.json()["stopped_copy_readonly"] is True
                denied=client.post("/api/v2/integer/catalog/devices",headers={"X-NetConsole-Session":"x"*32},json={})
                assert denied.status_code==405
        with copy_read.open_verified_stopped_site_copy(reader,raw,pin_destination=f.destination_pin) as site:
            assert (site.directory/"raw"/"capture.sealed").read_bytes()==b"test evidence"
            for domain in ("static","dynamic","tasks","history"):
                with closing(site._open(domain)):pass
    assert _directory_rows(moved)==before and _directory_rows(f.source.directory)==original
    from netconsole.backend import v2_product_verified_copy_recovery as recovery
    monkeypatch.setattr(recovery,"pin_selected_windows_directory",f.destination_pin)
    runtime.static_receipt=r
    selected=recovery.preview_copy_recovery(runtime,f.control.parent,moved,sidecar,f.destination.parent)
    assert not selected.target.exists()
    binary=moved/"raw"/"capture.sealed"
    binary.write_bytes(b"tampered backup")
    with pytest.raises(ValueError):
        recovery.recover_verified_copy(runtime,f.control.parent,selected)
    assert not selected.target.exists()
    binary.write_bytes(b"test evidence")
    restored=recovery.recover_verified_copy(runtime,f.control.parent,selected)
    restored_manifest=restored.directory.parent/(restored.directory.name+".manifest.json")
    assert restored_manifest.read_bytes()==result.manifest
    assert _directory_rows(restored.directory)==before
    assert _directory_rows(moved)==before and _directory_rows(f.source.directory)==original
    assert not (restored.directory/".netconsole-v2-collector.guard").exists()
    with hold_selected_copy_reader(f.control.parent,r.root,restored.directory,restored_manifest) as (new_admission,raw,_):
        with copy_read.open_verified_stopped_site_copy(new_admission,raw,pin_destination=f.destination_pin) as site:
            assert (site.directory/"raw"/"capture.sealed").read_bytes()==b"test evidence"
            with closing(site._open("history")) as db:
                assert db.execute("SELECT event_kind FROM device_events").fetchone()==("link-event",)
    with pytest.raises(FileExistsError):
        recovery.recover_verified_copy(runtime,f.control.parent,selected)
    sidecar.write_bytes(b"{}")
    with pytest.raises((ValueError,KeyError)):
        preview_selected_copy_reader(runtime,f.control.parent,str(moved),str(sidecar))
