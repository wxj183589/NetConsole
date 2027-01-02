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
from test_v2_product_fit_ap_discovery import discovered  # noqa:F401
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


@pytest.mark.parametrize("with_mac_and_return", [False, True])
def test_selected_upgrade_reassigns_witnessed_fit_ap_and_keeps_local_evidence(
    admitted, monkeypatch, tmp_path, with_mac_and_return,  # noqa: F811
):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
    from test_v2_runtime_metadata_write import _capture_native_fit_ap, _configure_native_fit_ap_fixture

    owner, peer = admitted.owner, admitted.site
    with owner.metadata_writer().open(runtime=owner) as writer:
        old_ac = writer.mutate(lambda site: site.save_device("Old AC", kind="ac", primary_address="192.0.2.51"))
        new_ac = writer.mutate(lambda site: site.save_device("New AC", kind="ac", primary_address="192.0.2.52"))
        third_ac = writer.mutate(lambda site: site.save_device("Other AC", kind="ac", primary_address="192.0.2.53"))
        ap = writer.mutate(lambda site: site.save_device("AP", kind="fit_ap", primary_address="192.0.2.24"))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, old_ac))
        writer.mutate(lambda site: write_device_metadata(site, ap, vendor="H3C", model="Rig AP", serial="unit-01",
                                                        expected_updated_at_ns=None), device_metadata=True)
        if with_mac_and_return:
            other_ap = writer.mutate(lambda site: site.save_device("Other AP", kind="fit_ap"))
            writer.mutate(lambda site: site.enroll_fit_ap(other_ap, old_ac))
    with closing(peer._open("static")) as db:
        address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (ap,)).fetchone()
    configure = _configure_native_fit_ap_fixture(monkeypatch)
    owner.register_local_source(ap, address)
    coordinator = configure(owner)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(peer.site_id), "fit_ap_id": str(ap), "address_id": str(address)}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=headers["x-netconsole-session"], launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        if with_mac_and_return:
            for device, mac in ((ap, "021122334400"), (other_ap, "021122334410")):
                registration = client.post(f"/api/v2/integer/catalog/devices/{device}/fit-ap-mac-period",
                    params={"site_id": str(peer.site_id), "requested_launch_id": owner.launch_id,
                            "ac_id": str(old_ac), "assignment_period": "0"}, headers=headers,
                    json={"vendor": "H3C", "mac": mac, "evidence_reference": "Synthetic witness"})
                assert registration.status_code == 200, registration.text
        old_task = _capture_native_fit_ap(client, coordinator, scope | {"requested_launch_id": owner.launch_id},
                                          headers, "c" * 32, old_ac)
    with owner.hold_site() as (held_site, _, __):
        local_evidence = read_collection_raw_evidence(held_site, old_task)
    with closing(peer._open("static")) as db:
        bound = tuple(db.execute("SELECT * FROM source_device_bindings"))

    base = _static_snapshot(peer)
    source_root = tmp_path / "static-source"
    source_root.mkdir()
    host = initialize_integer_site_from_snapshot(source_root, peer.site_id, base)
    replace_fit_ap_controller(host, ap, "AP", None, new_ac, "New AC", None, "192.0.2.52", None,
                              expected_ac_id=old_ac, expected_assignment_period=0, allow_history_schema=True)
    if with_mac_and_return:
        replace_fit_ap_controller(host, ap, "AP", None, old_ac, "Old AC", None, "192.0.2.51", None,
                                  expected_ac_id=new_ac, expected_assignment_period=1, allow_history_schema=True)
    target = _static_snapshot(host)

    download = tmp_path / "Selected"
    download.mkdir()
    base_path = download / "FIT-AP-base.json"
    base_path.write_bytes(base)
    path = download / "FIT-AP-upgrade.json"
    prior = owner.static_receipt

    @contextmanager
    def pin(folder):
        assert folder == download
        yield SimpleNamespace(canonical_root=folder, volume_id=prior.root_volume_id,
                              file_id=folder.stat().st_ino.to_bytes(16, "little").hex(),
                              api=admitted.Native(), acl=admitted.Acl())

    def publish_without_replacing(source, destination):
        os.link(source, destination)
        source.unlink()

    monkeypatch.setattr(selected, "pin_selected_windows_directory", pin)
    monkeypatch.setattr(publisher, "_rename_no_replace", publish_without_replacing)
    coordinator = configure(owner)
    actions = _SelectedStaticActions(operator=admitted.control.parent, receipt=prior,
                                     capture=lambda: _static_snapshot(peer), verify_owner=lambda: True, runtime=owner,
                                     fit_ap_reassignment_guard=coordinator.hold_fit_ap_reassignment)
    host_receipt = replace(prior, root=source_root, static_snapshot_sha256=sha256(target).hexdigest())
    host_runtime = SimpleNamespace(enrollment=host_receipt, static_receipt=host_receipt)
    host_actions = _SelectedStaticActions(operator=admitted.control.parent, receipt=host_receipt,
                                          capture=lambda: _static_snapshot(host), verify_owner=lambda: True,
                                          runtime=host_runtime)

    def command(name, *, selected_actions=actions, **fields):
        output = StringIO()
        message = {"command": name, "request_id": "a" * 32, "site_id": peer.site_id,
                   "launch_id": owner.launch_id, **fields}
        assert selected_actions.command(message, site_id=peer.site_id, launch_id=owner.launch_id, output=output)
        return json.loads(output.getvalue())

    with monkeypatch.context() as patch:
        patch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
        exported = command("export-selected-static-upgrade", selected_actions=host_actions,
                           base_path=str(base_path), path=str(path))
    assert exported["status"] == "saved", exported
    package = path.read_bytes()
    assert json.loads(package)["schema"] == 2

    def all_stores():
        result = {}
        for domain in ("static", "dynamic", "tasks", "history"):
            with closing(peer._open(domain)) as db:
                result[domain] = tuple(db.iterdump())
        return result

    before = all_stores()
    decoded = json.loads(package)
    broken = json.loads(package)["target"]
    changed_rows = broken["records"]["fit_ap_controller_transitions"]
    changed_rows[0]["assignment_period"] = 3
    if with_mac_and_return:
        changed_rows[1]["assignment_period"] = 4
    broken["records"]["fit_ap_assignment_periods"][0]["assignment_period"] = changed_rows[-1]["assignment_period"]
    canonical_broken = upgrade._canonical(broken)
    invalid_packages = [
        dict(decoded, schema=1),
        dict(decoded, base_snapshot_sha256="0" * 64),
        dict(decoded, target=broken, target_snapshot_sha256=sha256(canonical_broken).hexdigest()),
    ]
    if not with_mac_and_return:
        mismatched = json.loads(package)["target"]
        mismatched["records"]["fit_ap_controller_transitions"][0]["previous_ac_id"] = third_ac
        mismatched_raw = upgrade._canonical(mismatched)
        assert upgrade.preflight_static_snapshot(mismatched_raw, expected_site_id=peer.site_id)
        invalid_packages.append(dict(decoded, target=mismatched, target_snapshot_sha256=sha256(mismatched_raw).hexdigest()))
        reidentified = json.loads(package)["target"]
        archive = reidentified["records"]["device_metadata"][0]
        archive["serial"] = "other-unit"
        archive["updated_at_ns"] = str(int(archive["updated_at_ns"]) + 1)
        reidentified_raw = upgrade._canonical(reidentified)
        assert upgrade.preflight_static_snapshot(reidentified_raw, expected_site_id=peer.site_id)
        invalid_packages.append(dict(decoded, target=reidentified,
                                     target_snapshot_sha256=sha256(reidentified_raw).hexdigest()))
    for invalid in invalid_packages:
        path.write_bytes(upgrade._canonical(invalid))
        assert command("preview-selected-static-upgrade", path=str(path))["status"] == "failed"
        assert all_stores() == before and owner.static_receipt == prior
    path.write_bytes(package)
    review = command("preview-selected-static-upgrade", path=str(path))
    assert review["status"] == "preview", review
    expected_period = 2 if with_mac_and_return else 1
    key = "fit_ap_controller_reassignments"
    assert review["preview"]["counts"] == {key: expected_period}
    assert review["preview"]["review"][0] == [key, "AP / Old AC", "New AC"]
    if with_mac_and_return:
        assert review["preview"]["review"][1] == [key, "AP / New AC", "Old AC"]

    pending = "e" * 32
    coordinator.prepare(ap, address, pending)
    try:
        while_prepared = all_stores()
        assert command("apply-selected-static-upgrade", preview_id=review["preview_id"])["status"] == "failed"
        assert all_stores() == while_prepared and owner.static_receipt == prior
    finally:
        assert coordinator.cancel(pending)
    before = all_stores()
    review = command("preview-selected-static-upgrade", path=str(path))

    verify_rows = upgrade._verify_rows

    def fail_after_updates(db, snapshot):
        verify_rows(db, snapshot)
        if snapshot.records.get("fit_ap_controller_transitions"):
            raise ValueError("injected Static readback failure")

    with monkeypatch.context() as patch:
        patch.setattr(upgrade, "_verify_rows", fail_after_updates)
        assert command("apply-selected-static-upgrade", preview_id=review["preview_id"])["status"] == "failed"
    assert all_stores() == before and owner.static_receipt == prior
    review = command("preview-selected-static-upgrade", path=str(path))
    assert command("apply-selected-static-upgrade", preview_id=review["preview_id"])["status"] == "imported"
    assert _static_snapshot(peer) == target
    with closing(peer._open("static")) as db:
        assert tuple(db.execute("SELECT * FROM source_device_bindings")) == bound
        if with_mac_and_return:
            transitions = db.execute("""SELECT assignment_period,previous_ac_id,ac_id,effective_from_ns
                                         FROM fit_ap_controller_transitions WHERE fit_ap_id=? ORDER BY assignment_period""",
                                     (ap,)).fetchall()
            assert [row[:3] for row in transitions] == [(1, old_ac, new_ac), (2, new_ac, old_ac)]
            assert transitions[0][3] < transitions[1][3]
            periods = db.execute("SELECT fit_ap_id,effective_until_ns FROM fit_ap_mac_periods ORDER BY period_id").fetchall()
            assert periods == [(ap, transitions[0][3]), (other_ap, None)]
    after = all_stores()
    assert all(after[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
    applied_receipt = owner.static_receipt
    assert command("preview-selected-static-upgrade", path=str(path))["status"] == "unchanged"
    assert owner.static_receipt == applied_receipt

    cold = admitted.admission()
    assert cold.static_receipt.static_snapshot_sha256 == sha256(target).hexdigest()
    coordinator = configure(cold)
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token=headers["x-netconsole-session"], launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
        runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        new_task = _capture_native_fit_ap(client, coordinator, scope | {"requested_launch_id": cold.launch_id},
                                          headers, "d" * 32, old_ac if with_mac_and_return else new_ac)
    assert new_task != old_task
    with cold.hold_site() as (held_site, _, __):
        assert read_collection_raw_evidence(held_site, old_task) == local_evidence
        assert json.loads(read_collection_raw_evidence(held_site, new_task)[2])["assignment_period"] == expected_period


@pytest.mark.parametrize("peer_state", ["exact", "local-archive", "consumed-mac-id", "interrupted-publication"])
def test_selected_upgrade_fit_ap_replacement_preserves_the_peer_owned_history(
    request, admitted, tmp_path, monkeypatch, peer_state,  # noqa: F811
):
    from base64 import urlsafe_b64encode
    from dataclasses import replace
    from time import time_ns

    from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade
    from netconsole.backend import v2_product_first_run as first_run
    from netconsole.backend import v2_product_runtime_admission as admission_module
    from netconsole.backend import v2_product_static_publication as publication
    from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteSession, _static_snapshot
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_fit_ap_discovery import (
        read_fit_ap_discovery_replacement, register_discovered_fit_ap,
    )
    from netconsole.storage import v2_catalog_operator_receipt as controls
    from test_v2_product_fit_ap_discovery import _place_registered_fit_ap, _stores

    fixture = request.getfixturevalue("discovered")
    peer, owner = fixture.site, fixture.owner
    old_task, observed = fixture.collect("b" * 32)
    registration = fixture.register(observed)
    assert registration.status_code == 200, registration.text
    predecessor = int(registration.json()["device_id"])
    station, segment = _place_registered_fit_ap(fixture, predecessor)
    source_id = peer.register_source("Peer-owned fixture source")
    generation = peer.enroll_source_generation(source_id)
    source_key = SourceDeviceKey(source_id, generation, 901)
    peer.bind_source_device(source_key, predecessor)
    with owner.hold_site() as (site, _, __):
        original = read_collection_raw_evidence(site, old_task)

    def bindings(site):
        with closing(site._open("static")) as db:
            return db.execute("SELECT * FROM source_device_bindings ORDER BY source_id,generation_id,local_device_id").fetchall()

    peer_bindings = bindings(peer)
    assert (source_id, generation, 901, predecessor) in peer_bindings
    folder = tmp_path / "Selected"
    folder.mkdir()
    base_path = folder / "FIT-AP-base.json"

    @contextmanager
    def pin(path):
        assert path == folder
        yield SimpleNamespace(canonical_root=folder, volume_id=owner.static_receipt.root_volume_id,
                              file_id=folder.stat().st_ino.to_bytes(16, "little").hex(),
                              api=admitted.Native(), acl=admitted.Acl())

    def rename_without_replacing(source, target):
        os.link(source, target)
        source.unlink()

    monkeypatch.setattr(selected, "pin_selected_windows_directory", pin)
    monkeypatch.setattr(publisher, "_rename_no_replace", rename_without_replacing)
    operator = admitted.control.parent

    def command(actions, name, **fields):
        output = StringIO()
        assert actions.command({"command": name, "request_id": "e" * 32, "site_id": peer.site_id,
                                "launch_id": owner.launch_id, **fields}, site_id=peer.site_id,
                               launch_id=owner.launch_id, output=output)
        return json.loads(output.getvalue())

    expected_links = []
    for number, mac in enumerate(("001122334466", "001122334477"), 2):
        active_base = _static_snapshot(peer)
        with owner.metadata_writer().open(runtime=owner) as writer:
            assert writer.mutate(lambda site: site.retire_device(predecessor))
        base = _static_snapshot(peer)
        base_path.write_bytes(base)
        host_root = tmp_path / f"origin-{number}"
        host_root.mkdir()
        origin = initialize_integer_site_from_snapshot(host_root, peer.site_id, base)
        assert not bindings(origin)
        evidence = {"ac_id": fixture.ac_id, "ip": f"192.0.2.{41 + number}",
                    "mac": mac, "serial": f"SN-ORIGIN-{number}", "observed_at_ns": time_ns()}
        retired = read_fit_ap_discovery_replacement(origin, **evidence, retired_device_id=predecessor)
        assert retired.device_id == predecessor
        retired_identity = json.dumps((retired.mac, retired.serial)).encode("ascii")
        proof = urlsafe_b64encode(sha256(retired_identity).digest()).decode("ascii").rstrip("=")
        # Reuse the peer's numeric Task/Session IDs with an unrelated receipt
        # digest to exercise independent evidence namespaces across machines.
        reference = (f"AC_FIT_AP_RESOURCES task={old_task} session={original[0].session_id} receipt={'b' * 64}"
                     f" replaces={retired.device_id}/{retired.address_id}/{proof}")
        successor = register_discovered_fit_ap(origin, **evidence, name=f"Reported AP {number}", replacement=retired,
            evidence_reference=reference,
            allow_history_schema=False, allow_mac_period_schema=False, before_commit=None)
        target = _static_snapshot(origin)
        with pytest.raises(ValueError, match="already-retired installation"):
            upgrade.create_static_upgrade(active_base, target, site_id=peer.site_id)

        prior = owner.static_receipt
        origin_receipt = replace(prior, root=host_root, static_snapshot_sha256=sha256(target).hexdigest())
        origin_runtime = SimpleNamespace(enrollment=origin_receipt, static_receipt=origin_receipt)
        origin_actions = _SelectedStaticActions(operator=operator, receipt=origin_receipt,
            capture=lambda: _static_snapshot(origin), verify_owner=lambda: True, runtime=origin_runtime)
        peer_actions = _SelectedStaticActions(operator=operator, receipt=prior,
            capture=lambda: _static_snapshot(peer), verify_owner=lambda: True, runtime=owner)
        path = folder / f"FIT-AP-replacement-{number}.json"
        with monkeypatch.context() as patch:
            patch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
            exported = command(origin_actions, "export-selected-static-upgrade", base_path=str(base_path), path=str(path))
        assert exported["status"] == "saved", exported
        package = path.read_bytes()

        def preview():
            return command(peer_actions, "preview-selected-static-upgrade", path=str(path))

        def apply(review):
            return command(peer_actions, "apply-selected-static-upgrade", preview_id=review["preview_id"])

        before = _stores(peer)
        if peer_state == "local-archive":
            with owner.metadata_writer().open(runtime=owner) as writer:
                writer.mutate(lambda site: write_device_metadata(site, fixture.other_ac, vendor="H3C", model="Local",
                    serial="PEER-ONLY", expected_updated_at_ns=None), device_metadata=True)
            before = _stores(peer)
            local_receipt = owner.static_receipt
            assert preview()["status"] == "failed"
            assert _stores(peer) == before and owner.static_receipt == local_receipt
            break
        if peer_state == "consumed-mac-id":
            with closing(peer._open("static", writable=True)) as db, db:
                db.execute("UPDATE sqlite_sequence SET seq=seq+1 WHERE name='fit_ap_mac_periods'")
            before = _stores(peer)
            review = preview()
            assert review["status"] == "preview"
            assert apply(review)["status"] == "failed"
            assert _stores(peer) == before and owner.static_receipt == prior
            break

        review = preview()
        assert review["status"] == "preview", review
        assert review["preview"]["counts"] == {"device_replacements": 1, "devices": 1, "management_addresses": 1,
                                               "fit_ap_ac": 1, "device_metadata": 1,
                                               "fit_ap_segments": 1, "fit_ap_point_metadata": 1}
        assert review["preview"]["review"] == [["device_replacements", str(predecessor), str(successor)]]
        if peer_state == "interrupted-publication":
            marker_bytes = admitted.marker.read_bytes()
            receipt_bytes = admitted.receipt_path.read_bytes()

            def stop_after_commit(*_):
                raise OSError("synthetic interruption after Static commit")

            with monkeypatch.context() as patch:
                patch.setattr(PersistentCatalogWriteSession, "_publish_generation", stop_after_commit)
                assert apply(review)["status"] == "unconfirmed"
            assert _static_snapshot(peer) == target
            pending = publication.pending_publication_path(admitted.control, publication.FIT_AP_MAC_PERIOD)
            pending_bytes = pending.read_bytes()
            publication_proof = json.loads(pending_bytes)
            assert publication_proof["previous_marker"].encode() == marker_bytes
            assert publication_proof["previous_receipt"].encode() == receipt_bytes
            assert json.loads(publication_proof["next_receipt"])["static_snapshot_sha256"] == sha256(target).hexdigest()

            monkeypatch.setattr(publication, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
            monkeypatch.setattr(publication, "_protected_profile", controls._protected_profile)
            monkeypatch.setattr(controls, "read_fixed_catalog_selection", lambda _: admitted.selection)
            monkeypatch.setattr(first_run, "verify_first_run_completion", lambda *_: None)
            monkeypatch.setattr(publication, "_require_writer_exited", lambda *_: None)
            monkeypatch.setattr(publication, "_require_no_writer_children", lambda *_: None)
            publication.recover_pending_publication(operator, admitted.selection)
            publication.recover_pending_publication(operator, admitted.selection)
            assert not pending.exists()
            archive = admitted.control / f"fit-ap-mac-period-publication-{publication_proof['publication_id']}.json"
            assert archive.read_bytes() == pending_bytes
            owner = admitted.admission()
            peer_actions = _SelectedStaticActions(operator=operator, receipt=owner.static_receipt,
                capture=lambda: _static_snapshot(peer), verify_owner=lambda: True, runtime=owner)
            assert preview()["status"] == "unchanged"
            assert bindings(peer) == peer_bindings
            after = _stores(peer)
            assert all(after[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
            expected_links.append((predecessor, successor))
            break
        invalid = json.loads(package)
        next_archive = invalid["target"]["records"]["device_metadata"][-1]
        next_archive["serial"] = observed["serial_number"]
        invalid["target_snapshot_sha256"] = sha256(upgrade._canonical(invalid["target"])).hexdigest()
        path.write_bytes(upgrade._canonical(invalid))
        assert apply(review)["status"] == "failed"
        assert preview()["status"] == "failed"
        assert _stores(peer) == before and owner.static_receipt == prior
        path.write_bytes(package)
        review = preview()
        assert review["status"] == "preview"
        assert apply(review)["status"] == "imported"
        assert preview()["status"] == "unchanged"
        assert _static_snapshot(peer) == target and bindings(peer) == peer_bindings
        after = _stores(peer)
        assert all(after[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
        expected_links.append((predecessor, successor))
        predecessor = successor

    cold = admitted.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert read_collection_raw_evidence(site, old_task) == original
        assert bindings(site) == peer_bindings
        if expected_links:
            assert db.execute("SELECT old_device_id,new_device_id FROM device_replacements ORDER BY old_device_id").fetchall() == expected_links
            for _, successor in expected_links:
                assert db.execute("SELECT name,org_id FROM devices WHERE device_id=?", (successor,)).fetchone() == (
                    "Registered AP Name", station,
                )
                assert db.execute("SELECT segment_id FROM fit_ap_segments WHERE fit_ap_id=?", (successor,)).fetchone() == (segment,)
    assert len(expected_links) == {"exact": 2, "interrupted-publication": 1}.get(peer_state, 0)
    assert cold.static_receipt == owner.static_receipt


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
