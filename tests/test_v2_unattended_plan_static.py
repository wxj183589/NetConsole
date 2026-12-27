"""Native integer plan persistence, exact schema-7 Static and controlled upgrades."""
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
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_persistent_unattended_plan import (
    _OPTIONS_DDL, read_unattended_plan, save_unattended_plan, unattended_plan_schema_present, plan_digest,
)
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def _plan(site,device):
    with closing(site._open("static")) as db:
        address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'",(device,)).fetchone()[0]
    return {"site_id":site.site_id,"syslog_enabled":True,"period_seconds":None,
        "quick_ping":[{"device_id":device,"address_id":address}],"heartbeat":[{"device_id":device,"address_id":address}],"mr_mesh_link":[]}


def test_first_explicit_plan_save_backs_up_static_and_survives_cold_export_import(admitted):
    owner=admitted.owner
    site=admitted.site
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    prior=owner.static_receipt
    old_snapshot=writer._static_snapshot(site)
    assert json.loads(old_snapshot)["schema"]==4
    assert not unattended_plan_schema_present(site) and read_unattended_plan(site) is None
    assert all(p.read_bytes()==data for p,data in before.items())
    plan=_plan(site,admitted.device)
    with owner.metadata_writer().open(runtime=owner) as session:
        assert session.mutate(lambda current:save_unattended_plan(current,plan,None),unattended_plan=True)==plan
    backup=admitted.control/f"unattended-plan-before-{site.site_id}-{prior.ready_marker_sha256}.sqlite3"
    proof=backup.with_suffix(".json")
    assert backup.read_bytes()==before[site.directory/"static.sqlite3"]
    saved=json.loads(proof.read_bytes())
    assert saved["backup_sha256"]==sha256(backup.read_bytes()).hexdigest()
    assert saved["kind"]=="netconsole-v2-unattended-plan-before"
    assert read_unattended_plan(site)==plan and unattended_plan_schema_present(site)
    new_snapshot=writer._static_snapshot(site)
    body=json.loads(new_snapshot)
    assert body["schema"]==10
    assert set(body["records"])==set(json.loads(old_snapshot)["records"])|{"unattended_plan_options","unattended_plan_targets","unattended_plan_mesh_targets"}
    assert owner.static_receipt.static_snapshot_sha256==sha256(new_snapshot).hexdigest()
    assert all(p.read_bytes()==data for p,data in before.items() if p.name!="static.sqlite3")
    reopened=admitted.admission()
    with reopened.hold_site() as (scope,_,__):
        assert read_unattended_plan(scope)==plan
        assert export_static_catalog(scope,site_id=site.site_id)==new_snapshot
    # Both first-site snapshot versions can initialize independent roots;
    # importing an old package must not implicitly install the plan extension.
    for label,snapshot,expected in (("old",old_snapshot,None),("with-plan",new_snapshot,plan)):
        root=admitted.root.parent/(label+"-plan-import");root.mkdir()
        replica=foundation.initialize_integer_site_from_snapshot(root,site.site_id,snapshot)
        assert read_unattended_plan(replica)==expected
        assert unattended_plan_schema_present(replica)==(expected is not None)
        assert writer._static_snapshot(replica)==snapshot

    # Repeating the exact saved plan is a semantic no-op, stale revision
    # cannot write, and subsequent edits must not create another first backup.
    after=site.directory/"static.sqlite3"
    static_before=after.read_bytes()
    receipt_before=reopened.static_receipt
    with reopened.metadata_writer().open(runtime=reopened) as session:
        with pytest.raises(ValueError,match="changed"):
            session.mutate(lambda current:save_unattended_plan(current,plan,None),unattended_plan=True)
        assert session.mutate(lambda current:save_unattended_plan(current,plan,plan_digest(plan)),unattended_plan=True)==plan
    assert after.read_bytes()==static_before and reopened.static_receipt==receipt_before
    updated={**plan,"period_seconds":5,"heartbeat":[]}
    with reopened.metadata_writer().open(runtime=reopened) as session:
        assert session.mutate(lambda current:save_unattended_plan(current,updated,plan_digest(plan)),unattended_plan=True)==updated
    assert read_unattended_plan(site)==updated
    assert list(admitted.control.glob("unattended-plan-before-*.sqlite3"))==[backup]
    assert all(p.read_bytes()==data for p,data in before.items() if p.name!="static.sqlite3")


def test_mr_mesh_plan_requires_mr_identity_and_exports_exact_mesh_targets(admitted):
    from netconsole.backend.v2_unattended_plan import reviewed_unattended_plan
    owner,site=admitted.owner,admitted.site
    with owner.metadata_writer().open(runtime=owner) as session:
        mr_device=session.mutate(lambda current:current.save_device("MR fixture",kind="mr",org_id=admitted.line,
            primary_address="192.0.2.88"))
    with closing(site._open("static")) as db:
        mr_address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(mr_device,)).fetchone()[0]
        switch_address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(admitted.device,)).fetchone()[0]
    plan={"site_id":site.site_id,"syslog_enabled":False,"period_seconds":5,"quick_ping":[],"heartbeat":[],
        "mr_mesh_link":[{"device_id":mr_device,"address_id":mr_address}]}
    with owner.metadata_writer().open(runtime=owner) as session:
        assert session.mutate(lambda current:save_unattended_plan(current,plan,None),unattended_plan=True)==plan
    snapshot=writer._static_snapshot(site)
    validated=preflight_static_snapshot(snapshot,expected_site_id=site.site_id)
    assert validated.records["unattended_plan_mesh_targets"]==({"position":0,"device_id":mr_device,"address_id":mr_address},)
    assert read_unattended_plan(site)==plan
    review=reviewed_unattended_plan(site,plan,schema_ready=True)["plan"]
    assert review["mr_mesh_targets"][0]["state"]=="READY"
    wrong_kind={**plan,"mr_mesh_link":[{"device_id":admitted.device,"address_id":switch_address}]}
    wrong_review=reviewed_unattended_plan(site,wrong_kind,schema_ready=True)["plan"]
    assert wrong_review["mr_mesh_targets"][0]["reason"]=="TARGET_KIND_MISMATCH"
    for invalid in ({**plan,"period_seconds":4},{**plan,"mr_mesh_link":plan["mr_mesh_link"]*3}):
        with pytest.raises(ValueError):save_unattended_plan(site,invalid,plan_digest(plan))


def test_selected_version_upgrade_can_introduce_and_replace_saved_plan(admitted,monkeypatch):
    owner=admitted.owner
    site=admitted.site
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    base=writer._static_snapshot(site)
    source_root=admitted.root.parent/"source-plan";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,site.site_id,base)
    plan=_plan(source,admitted.device)
    save_unattended_plan(source,plan,None)
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=site.site_id)
    assert json.loads(package)["schema"]==2
    with pytest.raises(ValueError,match="schema|extension"):
        upgrade.compare_static_upgrade(base,target,site_id=site.site_id,allow_existing=False)
    downloads=admitted.root.parent/"selected-plan";downloads.mkdir()
    package_path=downloads/"无人值守基础方案升级.json";package_path.write_bytes(package)
    base_path=downloads/"原始基础资料.json";base_path.write_bytes(base)
    export=downloads/"无人值守方案导出.json"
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
        capture=lambda:writer._static_snapshot(site),verify_owner=lambda:True,runtime=owner)
    def command(kind,**fields):
        output=StringIO(); message={"command":kind,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    review=command("preview-selected-static-upgrade",path=str(package_path))
    assert review["status"]=="preview",review
    assert review["preview"]["counts"]=={"unattended_plan_changes":1}
    assert "未设置" in review["preview"]["review"][0][1] and "Heartbeat 1" in review["preview"]["review"][0][2]
    assert not unattended_plan_schema_present(site)
    assert command("apply-selected-static-upgrade",preview_id=review["preview_id"])["status"]=="imported"
    assert command("preview-selected-static-upgrade",path=str(package_path))["status"]=="unchanged"
    assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(export))["status"]=="saved"
    assert export.read_bytes()==package
    assert list(admitted.control.glob("unattended-plan-before-*.sqlite3"))
    assert read_unattended_plan(site)==plan
    updated={**plan,"quick_ping":[],"heartbeat":[],"period_seconds":None}
    save_unattended_plan(source,updated,plan_digest(plan))
    later=writer._static_snapshot(source)
    package_two=downloads/"更新方案.json"
    package_two.write_bytes(upgrade.create_static_upgrade(target,later,site_id=site.site_id))
    review=command("preview-selected-static-upgrade",path=str(package_two))
    assert review["status"]=="preview" and review["preview"]["counts"]=={"unattended_plan_changes":1}
    assert command("apply-selected-static-upgrade",preview_id=review["preview_id"])["status"]=="imported"
    with admitted.admission().hold_site() as (scope,_,__):
        assert read_unattended_plan(scope)==updated
        assert export_static_catalog(scope,site_id=site.site_id)==later
    assert all(p.read_bytes()==data for p,data in before.items() if p.name!="static.sqlite3")


def test_invalid_plan_does_not_install_schema_or_change_site(admitted):
    site=admitted.site
    good=_plan(site,admitted.device)
    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    invalid=[{**good,"quick_ping":[{"device_id":admitted.device,"address_id":999}]},
             {**good,"quick_ping":good["quick_ping"]*2},
             {**good,"quick_ping":[],"heartbeat":[],"syslog_enabled":False},
             {**good,"quick_ping":[],"heartbeat":[],"period_seconds":3},
             {**good,"quick_ping":[{"device_id":admitted.device,"address_id":True}]}]
    for bad in invalid:
        with pytest.raises((ValueError,PermissionError)):
            save_unattended_plan(site,bad,None)
        assert not unattended_plan_schema_present(site)
    assert all(p.read_bytes()==data for p,data in before.items())
    # An incomplete/foreign extension is not reported as an empty plan.
    with closing(site._open("static",writable=True)) as db,db:db.execute(_OPTIONS_DDL)
    with pytest.raises(ValueError,match="incomplete"):
        read_unattended_plan(site)


@pytest.mark.parametrize("prior_schema",[5,6])
def test_plan_schema_preserves_independently_installed_extensions_and_retired_targets(admitted,prior_schema):
    from netconsole.repositories import v2_persistent_device_metadata as metadata
    owner=admitted.owner
    site=admitted.site
    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda current:metadata.write_device_metadata(current,admitted.device,
            vendor="Vendor",model="Model",serial="Serial",expected_updated_at_ns=None),device_metadata=True)
        if prior_schema==6:
            unused=session.mutate(lambda current:current.register_managed_organization("Unused","other",admitted.line))
            session.mutate(lambda current:current.retire_unused_organization(unused,expected_name="Unused",expected_kind="other",
                expected_parent_id=admitted.line),organization_retirement=True)
    old=json.loads(writer._static_snapshot(site))
    assert old["schema"]==prior_schema
    plan=_plan(site,admitted.device)
    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda current:save_unattended_plan(current,plan,None),unattended_plan=True)
        # Later device retirement is ordinary business metadata; it does not
        # cancel, delete or silently rewrite the saved configuration.
        assert session.mutate(lambda current:current.retire_managed_device(admitted.device))
    raw=writer._static_snapshot(site)
    current=json.loads(raw)
    assert current["schema"]==10
    assert current["records"]["device_metadata"]==old["records"]["device_metadata"]
    if prior_schema==6:
        assert current["records"]["organization_retirements"]==old["records"]["organization_retirements"]
    else:
        assert "organization_retirements" not in current["records"]
    assert read_unattended_plan(site)==plan
    assert preflight_static_snapshot(raw,expected_site_id=site.site_id).records["unattended_plan_targets"]
    assert preflight_static_snapshot(raw,expected_site_id=site.site_id).records["unattended_plan_mesh_targets"]==()
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(ValueError,match="retired"):
            session.mutate(lambda current:save_unattended_plan(current,plan,plan_digest(plan)),unattended_plan=True)
    assert writer._static_snapshot(site)==raw


def test_stopped_copy_can_independently_read_persistent_plan_without_writing(admitted,tmp_path):
    from contextlib import ExitStack
    import shutil
    from netconsole.repositories import v2_integer_site_copy_read as copy_read
    from test_v2_integer_site_copy_read import (
        _SyntheticNative,_manifest,_wire,_directory_rows,_DESTINATION_VOLUME,_DESTINATION_FILE,
    )
    owner=admitted.owner;site=admitted.site
    plan=_plan(site,admitted.device)
    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda current:save_unattended_plan(current,plan,None),unattended_plan=True)
    original=_directory_rows(site.directory)
    # Test seam only: copy already closed database/Raw bytes; the real
    # production read lease independently verifies every manifest file.
    destination=tmp_path/"plan-copy"
    shutil.copytree(site.directory,destination,ignore=shutil.ignore_patterns(".netconsole-v2-collector.guard"))
    # The ordinary product source excludes its guard, not business contents.
    manifest=_manifest(destination);manifest["site_id"]=site.site_id
    encoded=_wire(manifest)
    enrollment=copy_read.TrustedStoppedSiteCopyEnrollment(destination,site.site_id,_DESTINATION_VOLUME,
        _DESTINATION_FILE,sha256(encoded).hexdigest())
    native=_SyntheticNative()
    @contextmanager
    def pin(path):
        assert path==destination
        with ExitStack() as held:
            yield SimpleNamespace(canonical_root=path,volume_id=_DESTINATION_VOLUME,file_id=_DESTINATION_FILE,
                api=native,acl=SimpleNamespace(check=lambda handle,protected:None),held=held)
    before=_directory_rows(destination)
    with copy_read.open_verified_stopped_site_copy(enrollment,encoded,pin_destination=pin) as copied:
        assert read_unattended_plan(copied)==plan
        assert unattended_plan_schema_present(copied)
    assert _directory_rows(destination)==before
    assert _directory_rows(site.directory)==original
