"""Device membership changes are ordinary master/slave Static resource updates."""
from contextlib import closing,contextmanager
from hashlib import sha256
from io import StringIO
import json
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_static_catalog_selected as files
from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_device_batch import (
    move_device_organizations, readback_device_organizations, BatchScopeChanged,
)
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_static_upgrade_transfers_real_batch_device_membership(admitted,monkeypatch):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        old=w.mutate(lambda s:s.register_managed_organization("原车站","station",admitted.line))
        new=w.mutate(lambda s:s.register_managed_organization("目标车站","station",admitted.line))
        ac=w.mutate(lambda s:s.create_managed_device("AC",kind="ac",org_id=old,primary_address="192.0.2.60",backup_address=None))
        ap=w.mutate(lambda s:s.create_managed_device("FIT-AP",kind="fit_ap",org_id=old,primary_address="192.0.2.61",backup_address="192.0.2.62"))
        other=w.mutate(lambda s:s.create_managed_device("未分组设备",kind="other",org_id=None,primary_address="192.0.2.63",backup_address=None))
        w.mutate(lambda s:s.enroll_fit_ap(ap,ac))
        port=w.mutate(lambda s:s.register_port(ap,"Radio-1"))
        peer=w.mutate(lambda s:s.register_source("peer"))
        generation=w.mutate(lambda s:s.enroll_source_generation(peer))
        w.mutate(lambda s:s.bind_source_device(SourceDeviceKey(peer,generation,99),ap))
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'historical')",(ap,))
    raw=admitted.site.directory/"raw"/"retained.bin";raw.write_bytes(b"prior original")
    before={p:p.read_bytes() for p in [raw,*[admitted.site.directory/f"{store}.sqlite3" for store in ("dynamic","tasks","history")]]}
    with closing(admitted.site._open("static")) as db:
        prior_addresses=db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"source-device-move";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    targets=[(ac,"AC","ac",old,"192.0.2.60",None),(ap,"FIT-AP","fit_ap",old,"192.0.2.61","192.0.2.62"),
             (other,"未分组设备","other",None,"192.0.2.63",None)]
    destination=(new,"目标车站","station",admitted.line)
    changed=move_device_organizations(source,targets,destination)
    assert changed==[ac,ap,other]
    assert readback_device_organizations(source,targets,destination,changed)["org_id"]==new
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==2
    with pytest.raises(ValueError,match="cannot modify"):
        upgrade.compare_static_upgrade(base,target,site_id=8,allow_existing=False)
    downloads=admitted.root.parent/"SelectedDeviceMove";downloads.mkdir()
    selected=downloads/"设备归属增量.json";selected.write_bytes(package)
    base_path=downloads/"原资料.json";base_path.write_bytes(base)
    export_path=downloads/"导出增量.json"
    prior=owner.static_receipt
    @contextmanager
    def pin(path):
        assert path==downloads
        yield SimpleNamespace(canonical_root=path,volume_id=prior.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
            api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",pin)
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator,"_reject_test_promotion",staticmethod(lambda:None))
    monkeypatch.setattr(publisher,"_rename_no_replace",lambda a,b:a.rename(b) if not b.exists() else pytest.fail("overwrite"))
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=prior,
        capture=lambda:writer._static_snapshot(admitted.site),verify_owner=lambda:True,runtime=owner)
    def command(kind,**fields):
        output=StringIO()
        message={"command":kind,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    review=command("preview-selected-static-upgrade",path=str(selected))
    assert review["status"]=="preview",review
    assert review["preview"]["counts"]=={"device_organization_moves":3}
    details=review["preview"]["review"]
    assert all(row[0]=="device_organization_moves" and "目标车站" in row[2] for row in details)
    assert any("未分组" in row[1] for row in details) and any("原车站" in row[1] for row in details)
    assert writer._static_snapshot(admitted.site)==base
    assert command("apply-selected-static-upgrade",preview_id=review["preview_id"])["status"]=="imported"
    assert command("preview-selected-static-upgrade",path=str(selected))["status"]=="unchanged"
    assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(export_path))["status"]=="saved"
    assert export_path.read_bytes()==package==selected.read_bytes()
    assert owner.static_receipt.static_snapshot_sha256==sha256(target).hexdigest()
    with admitted.admission().hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,org_id FROM devices WHERE device_id IN (?,?,?) ORDER BY device_id",(ac,ap,other)).fetchall()==[(i,new) for i in (ac,ap,other)]
            assert db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()==prior_addresses
            assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?",(ap,)).fetchone()==(ac,)
            assert db.execute("SELECT port_id FROM ports WHERE device_id=? AND name='Radio-1'",(ap,)).fetchone()==(port,)
            assert db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=99",(peer,generation)).fetchone()==(ap,)
    assert all(p.read_bytes()==value for p,value in before.items())


def _new_site(tmp_path,monkeypatch):
    monkeypatch.setattr(foundation,"test_data_root_base",lambda:tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    folder=tmp_path/"_runs"/"device-upgrade"/"scope";folder.mkdir(parents=True)
    site=foundation.initialize_integer_site(folder,8)
    line=site.register_organization("Line","line")
    site.register_site_profile("Line",line)
    site.set_syslog_settings()
    old=site.register_managed_organization("Old","station",line)
    new=site.register_managed_organization("New","station",line)
    return folder,site,line,old,new


@pytest.mark.parametrize("retired_peer",[False,True])
def test_device_membership_upgrade_rejects_native_primary_collision_even_if_backup_differs(tmp_path,monkeypatch,retired_peer):
    _,site,line,old,new=_new_site(tmp_path,monkeypatch)
    first=site.create_managed_device("Switch",kind="switch",org_id=old,primary_address="192.0.2.3",backup_address="192.0.2.4")
    second=site.create_managed_device("Switch",kind="switch",org_id=new,primary_address="192.0.2.3",backup_address="192.0.2.5")
    if retired_peer:
        assert site.retire_managed_device(second)
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    with pytest.raises(BatchScopeChanged,match="identity conflict"):
        move_device_organizations(site,[(first,"Switch","switch",old,"192.0.2.3","192.0.2.4")],(new,"New","station",line))
    base=writer._static_snapshot(site)
    target=json.loads(base)
    for row in target["records"]["devices"]:
        if row["device_id"]==first:row["org_id"]=new
    target_raw=upgrade._canonical(target)
    with pytest.raises(ValueError,match="batch destination device identity conflict"):
        upgrade.create_static_upgrade(base,target_raw,site_id=8)
    # Even an attacker-provided canonical upgrade with exact base/target
    # digests cannot bypass the native identity protection.
    forged=upgrade._canonical({"kind":"netconsole-v2-static-upgrade","schema":2,"site_id":8,
        "base_snapshot_sha256":sha256(base).hexdigest(),"target_snapshot_sha256":sha256(target_raw).hexdigest(),"target":target})
    with pytest.raises(ValueError,match="batch destination device identity conflict"):
        upgrade.apply_static_upgrade(site,forged,expected_base=sha256(base).hexdigest())
    assert all(p.read_bytes()==value for p,value in before.items())


def test_retired_device_membership_cannot_be_edited(tmp_path,monkeypatch):
    _,site,line,old,new=_new_site(tmp_path,monkeypatch)
    device=site.create_managed_device("Retired",kind="switch",org_id=old,primary_address="192.0.2.3",backup_address=None)
    assert site.retire_managed_device(device)
    base=writer._static_snapshot(site)
    target=json.loads(base)
    target["records"]["devices"][0]["org_id"]=new
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    with pytest.raises(BatchScopeChanged,match="retired"):
        move_device_organizations(site,[(device,"Retired","switch",old,"192.0.2.3",None)],(new,"New","station",line))
    with pytest.raises(ValueError,match="cannot modify"):
        upgrade.create_static_upgrade(base,upgrade._canonical(target),site_id=8)
    assert all(p.read_bytes()==value for p,value in before.items())


def test_device_upgrade_can_unassign_an_addressless_imported_identity(tmp_path,monkeypatch):
    folder,host,line,old,new=_new_site(tmp_path,monkeypatch)
    # Existing verified imported resources can lack a management address.
    # No ordinary new-device creation is exposed for addressless identities.
    device=host.save_device("Observed FIT-AP",kind="fit_ap",org_id=old)
    base=writer._static_snapshot(host)
    source_dir=folder/"source";source_dir.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_dir,8,base)
    assert move_device_organizations(source,[(device,"Observed FIT-AP","fit_ap",old,None,None)],None)==[device]
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=8)
    assert upgrade.apply_static_upgrade(host,package,expected_base=sha256(base).hexdigest())=={"device_organization_moves":1}
    assert writer._static_snapshot(host)==target
    with closing(host._open("static")) as db:
        assert db.execute("SELECT org_id FROM devices WHERE device_id=?",(device,)).fetchone()==(None,)
        assert db.execute("SELECT count(*) FROM management_addresses WHERE device_id=?",(device,)).fetchone()==(0,)
