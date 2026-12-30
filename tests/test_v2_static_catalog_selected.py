"""Product Main-owned add-site and export with no per-operation grant files."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from shutil import which
from subprocess import run
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_selected as selected
from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, initialize_integer_site
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import add_fit_ap_mac_period
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
from test_v2_runtime_metadata_write import admitted  # noqa:F401
from test_v2_static_catalog_native_roundtrip import _add_schema9_vehicle_assignment


@pytest.fixture
def session(tmp_path, monkeypatch, request):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    primary_id,candidate_id=9007199254740993,9007199254740994
    operator,root,folder=(tmp_path/name for name in ("operator","business","Downloads"))
    for path in (operator,root,folder): path.mkdir()
    def snapshot(site_id, schema=3):
        seed=tmp_path/f"seed-{site_id}";seed.mkdir()
        site=initialize_integer_site(seed,site_id)
        line=site.register_organization("Synthetic line","line")
        site.register_site_profile(f"Synthetic site {site_id}",line)
        site.register_device(f"Switch {site_id}")
        if schema in (9, 10, 11):
            yard = site.register_organization("Synthetic yard", "parking_yard", parent_id=line)
            vehicle = site.register_vehicle("Vehicle-001", home_org_id=yard)
            _add_schema9_vehicle_assignment(site, yard, vehicle)
            site.set_syslog_settings()
            body = json.loads(site.export_static_snapshot(include_collection_config=True))
            body["schema"] = schema
            return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        if schema == 25:
            site.set_syslog_settings()
            ac = site.register_device("Synthetic AC", kind="ac")
            ap = site.register_device("Synthetic AP", kind="fit_ap")
            site.enroll_fit_ap(ap, ac)
            add_fit_ap_mac_period(
                site, ap, ac, assignment_period=0, vendor="H3C", mac="0211-2233-4400",
                effective_from_ns=None, effective_until_ns=None,
                evidence_reference="synthetic field record", allow_mac_period_schema=True,
            )
            return site._export_complete_static_snapshot()
        return site.export_static_snapshot(include_site_profile=True)
    original, incoming=snapshot(primary_id),snapshot(candidate_id, getattr(request, "param", 3))
    volume_id="12"*8
    root_file_id="34"*16
    primary=bootstrap.IntegerPersistentBootstrapPin(volume_id,root_file_id,str(primary_id),sha256(original).hexdigest())
    marker=bootstrap._marker_bytes(primary,state="READY")
    (root/bootstrap.PERSISTENT_MARKER_NAME).write_bytes(marker)
    (root/str(primary_id)).mkdir()
    bootstrap.foundation._build_integer_site(root/str(primary_id),primary_id,
        snapshot=bootstrap.preflight_static_snapshot(original,expected_site_id=primary_id))
    before={p.relative_to(root):p.read_bytes() for p in root.rglob("*") if p.is_file()}
    receipt=ApprovedCatalogReceipt(root,volume_id,root_file_id,primary_id,3,sha256(original).hexdigest(),sha256(marker).hexdigest())

    class Native:
        @staticmethod
        def open_checked(path,_held,**permissions):
            assert path.exists() and not path.is_symlink()
            return path,SimpleNamespace(volume=int(volume_id,16),file_id=path.stat().st_ino.to_bytes(16,"little"))
        @staticmethod
        def create_empty_raw_slot(path,_held):
            path.touch(exist_ok=False)
            return path,SimpleNamespace(volume=int(volume_id,16),file_id=path.stat().st_ino.to_bytes(16,"little"))
        @staticmethod
        def snapshot_length(path,limit):
            assert path.stat().st_size<=limit
            return path.stat().st_size
        @staticmethod
        def read_snapshot(path,length):
            data=path.read_bytes()
            assert len(data)==length
            return data

    @contextmanager
    def pin(path):
        assert path.is_dir() and not path.is_symlink()
        yield SimpleNamespace(canonical_root=path,volume_id=volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
                              api=Native(),acl=SimpleNamespace(check=lambda *_a,**_kw:None))
    @contextmanager
    def data_pin(path,expected):
        assert path==root and (expected.root_volume_id,expected.root_file_id)==(volume_id,root_file_id)
        yield SimpleNamespace(canonical_root=root,volume_id=volume_id,file_id=root_file_id,api=Native(),
                              acl=SimpleNamespace(check=lambda *_a,**_kw:None))
    def no_clobber(a,b):
        if b.exists(): raise FileExistsError(b)
        if a.is_dir(): a.rename(b)
        else: os.link(a,b);a.unlink()
    monkeypatch.setattr(selected,"pin_selected_windows_directory",pin)
    monkeypatch.setattr(bootstrap,"_open_persistent_root",data_pin)
    monkeypatch.setattr(bootstrap,"_rename_no_replace",no_clobber)
    monkeypatch.setattr(publisher,"_rename_no_replace",no_clobber)
    monkeypatch.setattr(bootstrap,"runtime_mode",lambda:RuntimeMode.SERVER)
    monkeypatch.setattr(bootstrap,"_write_marker_handle",lambda *_a:None)
    ready={"active":True}
    runtime = SimpleNamespace(
        static_receipt=receipt, _selection=SimpleNamespace(location=SimpleNamespace(directory=operator / "control")),
    )
    # Exercise the selected-file checks with an enrolled action. Use the
    # isolated stopped-site constructor as the fixture's publish callback.
    def publish_fixture(site_runtime, *, raw, site_id):
        assert site_runtime is runtime and site_id == candidate_id and raw == incoming
        candidate = bootstrap.IntegerPersistentBootstrapPin(volume_id, root_file_id, str(site_id), sha256(raw).hexdigest())
        plan = bootstrap.IntegerPersistentAddSitePin(primary, candidate, receipt.ready_marker_sha256)
        return bootstrap.IntegerPersistentAddSiteOperator(root, plan, raw).construct()

    monkeypatch.setattr("netconsole.backend.v2_persistent_catalog_child.import_new_product_site", publish_fixture)
    actions=_SelectedStaticActions(operator=operator,receipt=receipt,capture=lambda:original,
                                   verify_owner=lambda:ready["active"],runtime=runtime)
    def command(kind,**args):
        output=StringIO()
        req={"command":kind,"request_id":"1"*32,"site_id":str(primary_id),"launch_id":"2"*32}|args
        assert actions.command(req,site_id=primary_id,launch_id="2"*32,output=output)
        return json.loads(output.getvalue())
    return SimpleNamespace(root=root,operator=operator,folder=folder,receipt=receipt,original=original,incoming=incoming,
        before=before,candidate=candidate_id,command=command,ready=ready,actions=actions)


@pytest.mark.parametrize("filename,incoming_filename",[("Static.json","Other.json"),("杭州9号线-基础资料.json","杭州10号线-基础资料.json")])
def test_selected_native_product_export_and_import_no_external_grant(session,filename,incoming_filename):
    path=session.folder/filename
    assert session.command("export-selected-static",path=str(path))["status"]=="saved"
    assert path.read_bytes()==session.original
    assert session.command("export-selected-static",path=str(path))["status"]=="exists"
    assert session.command("export-selected-static",path=str(session.root/"inside.json"))["status"]=="failed"
    incoming=session.folder/incoming_filename;incoming.write_bytes(session.incoming)
    assert session.command("import-selected-static",preview_id="1"*32)["status"]=="failed"
    expected=selected.preview_selected_static(incoming,operator=session.operator,primary=session.receipt)
    assert expected.preview.site_id==session.candidate
    review=session.command("preview-selected-static",path=str(incoming))
    assert review["status"]=="preview" and review["preview"]["site_id"]==str(session.candidate)
    assert not (session.root/str(session.candidate)).exists()
    assert session.command("import-selected-static",preview_id=review["preview_id"])["status"]=="imported"
    assert session.command("import-selected-static",preview_id=review["preview_id"])["status"]=="failed"
    assert session.command("preview-selected-static",path=str(incoming))["status"]=="exists"
    imported = IntegerCatalog(PersistentIntegerSite(session.root, session.candidate)).list_devices()
    assert [item.name for item in imported.items] == [f"Switch {session.candidate}"]
    assert not imported.has_more
    assert all((session.root/path).read_bytes()==data for path,data in session.before.items())
    assert not list(session.operator.iterdir())  # No auto-generated CONTROL grant or enrollment.
    assert incoming.read_bytes()==session.incoming


@pytest.mark.parametrize("session", [9, 10, 11], indirect=True)
def test_selected_static_preview_keeps_declared_vehicle_package_schema(session):
    incoming = session.folder / "Vehicle.json"
    incoming.write_bytes(session.incoming)
    schema = json.loads(session.incoming)["schema"]
    review = session.command("preview-selected-static", path=str(incoming))
    assert review["status"] == "preview"
    assert review["preview"]["snapshot_schema"] == schema
    assert review["preview"]["vehicle_device_address_assignments"] == 1
    assert not (session.root / str(session.candidate)).exists()
    if schema == 9:
        assert session.command("import-selected-static", preview_id=review["preview_id"], launch_id="3"*32)["status"] == "failed"
        assert not (session.root / str(session.candidate)).exists()
        assert session.command("import-selected-static", preview_id=review["preview_id"])["status"] == "failed"
        confirmed = session.command("preview-selected-static", path=str(incoming), request_id="4"*32)
        assert confirmed["status"] == "preview"
        assert session.command("import-selected-static", preview_id=confirmed["preview_id"])["status"] == "imported"
        assert session.command("import-selected-static", preview_id=confirmed["preview_id"])["status"] == "failed"
        imported = PersistentIntegerSite(session.root, session.candidate)
        with closing(imported._open("static")) as db:
            assert db.execute("SELECT role, effective_from, effective_until FROM vehicle_device_address_assignments").fetchall() == [
                ("PRIMARY", "2026-12-24T00:00:00.000Z", None),
            ]
        assert imported.export_static_snapshot(include_collection_config=True) == session.incoming
    assert all((session.root/path).read_bytes() == data for path, data in session.before.items())


@pytest.mark.parametrize("session", [25], indirect=True)
def test_selected_static_mac_period_preview_is_accepted_by_electron(session):
    node = which("node")
    if node is None:
        pytest.skip("Node is required for the Electron Static import preview check")
    path = session.folder / "Mac-periods.json"
    path.write_bytes(session.incoming)
    review = session.command("preview-selected-static", path=str(path))
    assert review["status"] == "preview"
    assert not (session.root / str(session.candidate)).exists()

    module = Path(__file__).resolve().parents[1] / "apps/desktop_electron/scripts/persistent-catalog-import-action.mjs"
    script = """
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
const { validateStaticImportPreview } = await import(process.argv[1])
const { preview } = JSON.parse(readFileSync(0, 'utf8'))
const verified = validateStaticImportPreview(preview, process.argv[2])
assert.equal(verified.snapshot_schema, 25)
assert.equal(verified.base_snapshot_schema, 4)
assert.equal(verified.fit_ap_mac_periods, 1)
"""
    result = run(
        [node, "--input-type=module", "-e", script, module.as_uri(), str(session.candidate)],
        input=json.dumps(review), capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert session.command("import-selected-static", preview_id=review["preview_id"])["status"] == "imported"
    imported = PersistentIntegerSite(session.root, session.candidate)
    assert imported._export_complete_static_snapshot() == session.incoming


def test_selected_upgrade_adds_first_exact_vehicle_assignment(admitted, monkeypatch, tmp_path):
    from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
    from netconsole.repositories.v2_static_catalog_export import export_static_catalog

    owner, site = admitted.owner, admitted.site
    prior = owner.static_receipt
    base = _static_snapshot(site)
    other_stores = {path: path.read_bytes() for path in site.directory.glob("*.sqlite3") if path.name != "static.sqlite3"}
    source_root = tmp_path / "vehicle-source"
    source_root.mkdir()
    source = initialize_integer_site_from_snapshot(source_root, site.site_id, base)
    yard = source.register_organization("Synthetic yard", "parking_yard", parent_id=admitted.line)
    vehicle = source.register_vehicle("Vehicle-001", home_org_id=yard)
    _add_schema9_vehicle_assignment(source, yard, vehicle)
    target = _static_snapshot(source)
    package = upgrade.create_static_upgrade(base, target, site_id=site.site_id)
    assert json.loads(package)["schema"] == 9
    download = tmp_path / "Selected"
    download.mkdir()
    path = download / "车辆设备地址升级.json"
    path.write_bytes(package)

    @contextmanager
    def pin(folder):
        assert folder == download
        yield SimpleNamespace(canonical_root=folder, volume_id=prior.root_volume_id,
                              file_id=folder.stat().st_ino.to_bytes(16, "little").hex(),
                              api=admitted.Native(), acl=admitted.Acl())

    monkeypatch.setattr(selected, "pin_selected_windows_directory", pin)
    actions = _SelectedStaticActions(operator=admitted.control.parent, receipt=prior,
                                     capture=lambda: _static_snapshot(site), verify_owner=lambda: True, runtime=owner)

    def command(name, **fields):
        output = StringIO()
        message = {"command": name, "request_id": "a" * 32, "site_id": site.site_id, "launch_id": owner.launch_id, **fields}
        assert actions.command(message, site_id=site.site_id, launch_id=owner.launch_id, output=output)
        return json.loads(output.getvalue())

    review = command("preview-selected-static-upgrade", path=str(path))
    assert review["status"] == "preview", review
    assert review["preview"]["counts"] == {"organizations": 1, "vehicles": 1, "devices": 1,
                                             "management_addresses": 1, "vehicle_device_address_assignments": 1}
    assert _static_snapshot(site) == base and owner.static_receipt == prior
    assert command("apply-selected-static-upgrade", preview_id=review["preview_id"])["status"] == "imported"
    assert command("apply-selected-static-upgrade", preview_id=review["preview_id"])["status"] == "failed"
    assert command("preview-selected-static-upgrade", path=str(path))["status"] == "unchanged"
    reopened = admitted.admission()
    assert reopened.static_receipt.static_snapshot_sha256 == sha256(target).hexdigest()
    with reopened.hold_site() as (current, _, __):
        assert export_static_catalog(current, site_id=site.site_id) == target
    assert all(path.read_bytes() == data for path, data in other_stores.items())


def test_selected_import_rejects_changed_file_identity_or_unenrolled_session(session):
    incoming=session.folder/"Other.json";incoming.write_bytes(session.incoming)
    review=session.command("preview-selected-static",path=str(incoming))
    assert review["status"]=="preview"
    replacement=session.folder/"Replacement.json";replacement.write_bytes(session.incoming)
    os.replace(replacement,incoming)  # Same bytes, different native file ID.
    assert session.command("import-selected-static",preview_id=review["preview_id"])["status"]=="failed"
    review=session.command("preview-selected-static",path=str(incoming))
    assert session.command("import-selected-static",preview_id=review["preview_id"],launch_id="3"*32)["status"]=="failed"
    review=session.command("preview-selected-static",path=str(incoming))
    session.ready["active"]=False
    assert session.command("import-selected-static",preview_id=review["preview_id"])["status"]=="failed"
    assert session.command("export-selected-static",path=str(session.folder/"No.json"))["status"]=="failed"
    assert not (session.root/str(session.candidate)).exists()
    assert not list(session.operator.iterdir())


@pytest.mark.parametrize("revoke", ["runtime_missing", "secondary_site"])
def test_selected_static_import_needs_primary_runtime_even_with_prior_preview(session, revoke):
    from dataclasses import replace

    incoming = session.folder / "Selected.json"
    incoming.write_bytes(session.incoming)
    review = session.command("preview-selected-static", path=str(incoming))
    assert review["status"] == "preview"
    if revoke == "runtime_missing":
        session.actions.runtime = None
    else:
        session.actions.receipt = replace(session.receipt, primary_site_id=1)
    assert session.actions.can_import is False
    assert session.command("import-selected-static", preview_id=review["preview_id"])["status"] == "failed"
    assert session.command("preview-selected-static", path=str(incoming))["status"] == "failed"
    assert not (session.root / str(session.candidate)).exists()
    assert incoming.read_bytes() == session.incoming
    assert session.command("export-selected-static", path=str(session.folder / "Export.json"))["status"] == "saved"


@pytest.mark.parametrize("drift",["same-site-unenrolled","owner-stopped","revision-changed"])
def test_selected_static_export_rejects_unconfirmed_capture_before_publication(session,drift):
    from dataclasses import replace
    output=session.folder/"NeverPublish.json"
    previously=session.folder/"Existing.json";previously.write_bytes(b"do not touch")
    target=json.loads(session.original)
    target["records"]["devices"][0]["name"]="Unconfirmed same-site name"
    changed=json.dumps(target,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    def capture():
        if drift=="owner-stopped":
            session.ready["active"]=False
        elif drift=="revision-changed":
            session.actions.receipt=replace(session.receipt,static_snapshot_sha256=sha256(changed).hexdigest())
        return changed if drift=="same-site-unenrolled" else session.original
    session.actions.capture=capture
    assert session.command("export-selected-static",path=str(output))["status"]=="failed"
    assert not output.exists()
    assert sorted(p.name for p in session.folder.iterdir())==["Existing.json"]
    assert previously.read_bytes()==b"do not touch"
    assert all((session.root/path).read_bytes()==data for path,data in session.before.items())


def test_selected_static_export_readback_uncertainty_preserves_published_file(session,monkeypatch):
    path=session.folder/"Published.json"
    real=publisher.verify_published_static_export
    def cannot_read(held,name,data):
        assert path.read_bytes()==data
        original=held.api.read_snapshot
        def fail_after_publish(file,length):
            if file==path:
                raise OSError("injected final read failure")
            return original(file,length)
        with monkeypatch.context() as patch:
            patch.setattr(held.api,"read_snapshot",fail_after_publish)
            real(held,name,data)
    monkeypatch.setattr(publisher,"verify_published_static_export",cannot_read)
    assert session.command("export-selected-static",path=str(path))["status"]=="unconfirmed"
    assert path.read_bytes()==session.original
    assert session.command("export-selected-static",path=str(path))["status"]=="exists"
    assert path.read_bytes()==session.original


def test_selected_static_export_parent_release_failure_preserves_published_result(session,monkeypatch):
    from contextlib import contextmanager
    path=session.folder/"PublishedThenReleaseFailed.json"
    original=selected._selected_parent

    @contextmanager
    def parent_with_release_failure(target, **kwargs):
        with original(target, **kwargs) as hold:
            yield hold
        if target == path:
            assert path.read_bytes()==session.original
            raise FileExistsError("injected post-publication parent release collision")

    monkeypatch.setattr(selected, "_selected_parent", parent_with_release_failure)
    assert session.command("export-selected-static",path=str(path))["status"]=="unconfirmed"
    assert path.read_bytes()==session.original
    assert session.command("export-selected-static",path=str(path))["status"]=="exists"
    assert path.read_bytes()==session.original
    assert all((session.root/file).read_bytes()==data for file,data in session.before.items())


@pytest.mark.parametrize("filename", [
    "../杭9.json", r"子目录\杭9.json", "杭9.json:secret", "杭9 .json",
    "杭9..json", ".杭9.json", "杭9.json.", "杭9.json ", "CON.json",
    "nul.json", "COM1.json", "COM1 .json", "LPT¹.json", "杭\n9.json",
    "杭\u202e9.json", "杭\x009.json", "杭" * 97 + ".json",
])
def test_static_snapshot_filename_rejects_windows_aliases_and_unsafe_names(filename):
    from netconsole.application.rail_transit.v2_static_catalog_import import validate_static_snapshot_filename
    from netconsole.application.rail_transit.v2_static_catalog_publish import publish_static_catalog_export
    with pytest.raises(ValueError, match="invalid Static Snapshot filename"):
        validate_static_snapshot_filename(filename)
    # Rejected before any native pin, stage or payload processing.
    with pytest.raises(ValueError, match="invalid Static Snapshot filename"):
        publish_static_catalog_export(None, filename, b"", site_id=1)
