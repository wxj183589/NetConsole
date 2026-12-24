"""A normal same-line organization move must be included in a V2 version upgrade."""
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
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_organization_move import move_organization
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_exact_version_upgrade_carries_native_organization_move_without_changing_history(admitted,monkeypatch):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        parent=session.mutate(lambda site:site.register_managed_organization("原区域","other",admitted.line))
        destination=session.mutate(lambda site:site.register_managed_organization("目标区域","other",admitted.line))
        station=session.mutate(lambda site:site.register_managed_organization("车站","station",parent))
        child=session.mutate(lambda site:site.register_managed_organization("子节点","other",station))
        endpoint=session.mutate(lambda site:site.register_managed_organization("另一站","station",admitted.line))
        segment=session.mutate(lambda site:site.register_rail_segment(station,endpoint,"UP"))
        device=session.mutate(lambda site:site.create_managed_device("站控交换机",kind="switch",org_id=station,
            primary_address="192.0.2.60",backup_address=None))
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'historical')",(device,))
    raw=admitted.site.directory/"raw"/"original.bin";raw.write_bytes(b"original")
    before={path:path.read_bytes() for path in [raw,*[admitted.site.directory/f"{domain}.sqlite3"
        for domain in ("dynamic","tasks","history")]]}
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"source-upgrade";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    # The very repository operation through the mature organization move
    # route; no synthetic target JSON to represent a valid normal move.
    assert move_organization(source,station,("车站","station",parent),destination,("目标区域","other",admitted.line))==station
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==2
    with pytest.raises(ValueError,match="cannot modify"):
        upgrade.compare_static_upgrade(base,target,site_id=8,allow_existing=False)
    download=admitted.root.parent/"Selected";download.mkdir()
    upgrade_path=download/"组织移动升级.json";upgrade_path.write_bytes(package)
    base_path=download/"基础版本.json";base_path.write_bytes(base)
    output_path=download/"导出升级.json"
    receipt=owner.static_receipt
    @contextmanager
    def pin(path):
        assert path==download
        yield SimpleNamespace(canonical_root=path,volume_id=receipt.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
            api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",pin)
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator,"_reject_test_promotion",staticmethod(lambda:None))
    monkeypatch.setattr(publisher,"_rename_no_replace",lambda a,b:a.rename(b) if not b.exists() else pytest.fail("overwrite"))
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=receipt,
        capture=lambda:writer._static_snapshot(admitted.site),verify_owner=lambda:True,runtime=owner)
    def command(name,**fields):
        output=StringIO()
        message={"command":name,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    review=command("preview-selected-static-upgrade",path=str(upgrade_path))
    assert review["status"]=="preview",review
    assert review["preview"]["counts"]=={"organization_moves":1}
    kind,old_label,new_label=review["preview"]["review"][0]
    assert kind=="organization_moves" and "原区域" in old_label and "目标区域" in new_label and "车站" in old_label
    assert writer._static_snapshot(admitted.site)==base
    assert command("apply-selected-static-upgrade",preview_id=review["preview_id"])["status"]=="imported"
    assert command("preview-selected-static-upgrade",path=str(upgrade_path))["status"]=="unchanged"
    assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(output_path))["status"]=="saved"
    assert output_path.read_bytes()==package==upgrade_path.read_bytes()
    assert owner.static_receipt.static_snapshot_sha256==sha256(target).hexdigest()
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?",(station,)).fetchone()==(destination,)
            assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?",(child,)).fetchone()==(station,)
            assert db.execute("SELECT org_id FROM devices WHERE device_id=?",(device,)).fetchone()==(station,)
            assert db.execute("SELECT from_org_id,to_org_id FROM rail_segments WHERE segment_id=?",(segment,)).fetchone()==(station,endpoint)
    assert all(path.read_bytes()==value for path,value in before.items())


@pytest.mark.parametrize("invalid,expected",[
    ("cross_line","cross-line"),("cycle","cycle"),("duplicate","duplicates"),("root","root"),
    ("retired_source","retired"),("retired_parent","retired"),
])
def test_organization_upgrade_declines_invalid_identity_changes_before_any_write(tmp_path,monkeypatch,invalid,expected):
    monkeypatch.setattr(foundation,"test_data_root_base",lambda:tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    folder=tmp_path/"_runs"/"upgrade"/"scope";folder.mkdir(parents=True)
    site=foundation.initialize_integer_site(folder,8)
    line=site.register_organization("Line A","line")
    site.register_site_profile("Line A",line)
    site.set_syslog_settings()
    region=site.register_managed_organization("Region A","other",line)
    source=site.register_managed_organization("Station","station",region)
    child=site.register_managed_organization("Child","other",source)
    duplicate_parent=site.register_managed_organization("Region B","other",line)
    site.register_managed_organization("Station","station",duplicate_parent)
    retired=site.register_managed_organization("Retired","other",line)
    assert site.retire_unused_organization(retired,expected_name="Retired",expected_kind="other",expected_parent_id=line)
    another_line=site.register_organization("Line B","line")
    foreign=site.register_managed_organization("Foreign","other",another_line)
    base=writer._static_snapshot(site)
    snapshot=json.loads(base)
    replacements={
        "cross_line":(source,foreign),"cycle":(source,child),"duplicate":(source,duplicate_parent),
        "root":(line,foreign),"retired_source":(retired,region),"retired_parent":(source,retired),
    }
    moving,parent=replacements[invalid]
    for org in snapshot["records"]["organizations"]:
        if org["org_id"]==moving:
            org["parent_org_id"]=parent
    target=upgrade._canonical(snapshot)
    with pytest.raises(ValueError,match=expected):
        upgrade.create_static_upgrade(base,target,site_id=8)
    forged=upgrade._canonical({"kind":"netconsole-v2-static-upgrade","schema":2,"site_id":8,
        "base_snapshot_sha256":sha256(base).hexdigest(),"target_snapshot_sha256":sha256(target).hexdigest(),"target":snapshot})
    before={path:path.read_bytes() for path in site.directory.glob("*.sqlite3")}
    with pytest.raises(ValueError,match=expected):
        upgrade.apply_static_upgrade(site,forged,expected_base=sha256(base).hexdigest())
    assert all(path.read_bytes()==data for path,data in before.items())


def test_organization_move_and_new_parent_can_be_applied_in_one_version(tmp_path,monkeypatch):
    monkeypatch.setattr(foundation,"test_data_root_base",lambda:tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    folder=tmp_path/"_runs"/"new-parent";folder.mkdir(parents=True)
    host_dir=folder/"host";host_dir.mkdir()
    host=foundation.initialize_integer_site(host_dir,8)
    line=host.register_organization("Line","line")
    host.register_site_profile("Line",line)
    host.set_syslog_settings()
    old_parent=host.register_managed_organization("Old","other",line)
    station=host.register_managed_organization("Station","station",old_parent)
    base=writer._static_snapshot(host)
    source_dir=folder/"source";source_dir.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_dir,8,base)
    new_parent=source.register_managed_organization("New","other",line)
    assert move_organization(source,station,("Station","station",old_parent),new_parent,("New","other",line))==station
    assert source.rename_organization(station,"Renamed",expected_name="Station",expected_kind="station",expected_parent_id=new_parent)==station
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=8)
    before={path:path.read_bytes() for path in host.directory.glob("*.sqlite3") if path.name!="static.sqlite3"}
    assert upgrade.apply_static_upgrade(host,package,expected_base=sha256(base).hexdigest())=={
        "organizations":1,"organization_moves":1,"organization_renames":1,
    }
    assert writer._static_snapshot(host)==target
    assert all(path.read_bytes()==data for path,data in before.items())
