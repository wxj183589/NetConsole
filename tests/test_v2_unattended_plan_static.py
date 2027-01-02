"""Native integer plan persistence, exact schema-7 Static and controlled upgrades."""
from contextlib import closing,contextmanager
from hashlib import sha256
from io import StringIO
import json
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_static_catalog_selected as files
from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
from netconsole.core.v2_static_snapshot_validation import PLAN_GENERATION_SNAPSHOT_SCHEMA, preflight_static_snapshot
from netconsole.core.v2_unattended_plan_contract import PLAN_GENERATION_TABLE
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_collector_source import _validate as validate_collector_store
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_persistent_unattended_plan import (
    _OPTIONS_DDL, delete_unattended_plan, plan_digest, read_unattended_plan, read_unattended_plan_generation,
    save_unattended_plan, unattended_plan_schema_present,
)
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def _plan(site,device):
    with closing(site._open("static")) as db:
        address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'",(device,)).fetchone()[0]
    return {"site_id":site.site_id,"syslog_enabled":True,"period_seconds":None,
        "quick_ping":[{"device_id":device,"address_id":address}],"heartbeat":[{"device_id":device,"address_id":address}],"mr_mesh_link":[]}


def test_delete_plan_native_writer_preserves_authority_and_invalidates_same_content_witness(admitted):  # noqa: F811
    site, owner = admitted.site, admitted.owner
    assert read_unattended_plan_generation(site) == 1
    plan = _plan(site, admitted.device)
    digest = plan_digest(plan)
    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda current: save_unattended_plan(current, plan, None), unattended_plan=True)
    before = {path: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
    prior, marker_bytes, receipt_bytes = owner.static_receipt, admitted.marker.read_bytes(), admitted.receipt_path.read_bytes()
    delete = {"unattended_plan": True, "unattended_plan_generation": True}
    with owner.metadata_writer().open(runtime=owner) as session:
        assert session.mutate(lambda current: delete_unattended_plan(current, digest, 1), **delete) == 2

    backup = admitted.control / f"unattended-plan-generation-before-{site.site_id}-{prior.ready_marker_sha256}.sqlite3"
    assert backup.read_bytes() == before[site.directory / "static.sqlite3"]
    proof = json.loads(backup.with_suffix(".json").read_bytes())
    assert proof["backup_sha256"] == sha256(backup.read_bytes()).hexdigest()
    assert proof["marker"].encode() == marker_bytes and proof["receipt"].encode() == receipt_bytes
    deleted_snapshot = writer._static_snapshot(site)
    assert owner.static_receipt.static_snapshot_sha256 == sha256(deleted_snapshot).hexdigest()
    assert all(path.read_bytes() == data for path, data in before.items() if path.name != "static.sqlite3")
    reopened = admitted.admission()
    with reopened.hold_site() as (scope, _, __):
        assert read_unattended_plan(scope) is None and read_unattended_plan_generation(scope) == 2
        assert export_static_catalog(scope, site_id=site.site_id) == deleted_snapshot

    with reopened.metadata_writer().open(runtime=reopened) as session:
        with pytest.raises(ValueError, match="changed"):
            session.mutate(lambda current: delete_unattended_plan(current, digest, 2), **delete)
        session.mutate(lambda current: save_unattended_plan(current, plan, None), unattended_plan=True)
        assert read_unattended_plan_generation(site) == 2
        receipt = reopened.static_receipt
        for expected_digest, generation in ((digest, 1), ("0" * 64, 2)):
            with pytest.raises(ValueError, match="changed"):
                session.mutate(lambda current: delete_unattended_plan(current, expected_digest, generation), **delete)
            assert read_unattended_plan(site) == plan and reopened.static_receipt == receipt
        session.mutate(lambda current: save_unattended_plan(current, plan, digest), unattended_plan=True)
        assert read_unattended_plan_generation(site) == 2 and reopened.static_receipt == receipt
        assert session.mutate(lambda current: delete_unattended_plan(current, digest, 2), **delete) == 3
    assert list(admitted.control.glob("unattended-plan-generation-before-*.sqlite3")) == [backup]


def test_delete_preserves_target_schemas_and_rejects_generation_changes_in_static_upgrade(admitted, tmp_path):  # noqa: F811
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    site = admitted.site
    old_ac = site.register_device("Old controller", kind="ac")
    ac = site.register_device("Controller", kind="ac")
    ap = site.register_device("FIT-AP", kind="fit_ap")
    mr = site.register_device("MR", kind="mr")
    site.register_management_address(old_ac, "PRIMARY", "192.0.2.43")
    ac_address = site.register_management_address(ac, "PRIMARY", "192.0.2.44")
    mr_address = site.register_management_address(mr, "PRIMARY", "192.0.2.45")
    site.enroll_fit_ap(ap, old_ac)
    replace_fit_ap_controller(site, ap, "FIT-AP", None, ac, "Controller", None, "192.0.2.44", None,
                              expected_ac_id=old_ac, expected_assignment_period=0, allow_history_schema=True)
    plan = {**_plan(site, admitted.device), "period_seconds": 5}
    ac_endpoint = {"device_id": ac, "address_id": ac_address, "role": "PRIMARY", "address": "192.0.2.44"}
    plan.update(
        mr_mesh_link=[{"device_id": mr, "address_id": mr_address}],
        ac_fit_ap_resources=[ac_endpoint], ac_mesh_link=[ac_endpoint],
        switch_targets=[{"operation": "SWITCH_LLDP", "device_id": admitted.device,
                         "address_id": plan["quick_ping"][0]["address_id"], "role": "PRIMARY", "address": "192.0.2.1"}],
    )
    save_unattended_plan(site, plan, None)
    prior = writer._static_snapshot(site)
    assert delete_unattended_plan(site, plan_digest(plan), 1) == 2
    deleted = writer._static_snapshot(site)
    records = preflight_static_snapshot(deleted, expected_site_id=site.site_id).records
    old = preflight_static_snapshot(prior, expected_site_id=site.site_id).records
    target_tables = {table for table in old if table.startswith("unattended_plan_")}
    assert len(target_tables) == 6
    assert all(old[table] and records[table] == () for table in target_tables)
    assert records["fit_ap_controller_transitions"] == old["fit_ap_controller_transitions"]
    assert records[PLAN_GENERATION_TABLE] == ({"site_id": site.site_id, "generation": 2},)
    assert json.loads(deleted)["schema"] == PLAN_GENERATION_SNAPSHOT_SCHEMA

    for previous, following in ((prior, deleted), (deleted, prior)):
        with pytest.raises(ValueError, match="local unattended plan generation"):
            upgrade.create_static_upgrade(previous, following, site_id=site.site_id)

    replica_root = tmp_path / "deleted-plan-replica"
    replica_root.mkdir()
    replica = foundation.initialize_integer_site_from_snapshot(replica_root, site.site_id, deleted)
    assert writer._static_snapshot(replica) == deleted
    assert read_unattended_plan(replica) is None and read_unattended_plan_generation(replica) == 2
    with closing(replica._open("static")) as db:
        validate_collector_store(db, site.site_id, "static")

    site.register_device("Independent new device", kind="other")
    added = writer._static_snapshot(site)
    package = upgrade.create_static_upgrade(deleted, added, site_id=site.site_id)
    assert upgrade.apply_static_upgrade(replica, package, expected_base=sha256(deleted).hexdigest()) == {"devices": 1}
    assert writer._static_snapshot(replica) == added and read_unattended_plan_generation(replica) == 2
    save_unattended_plan(site, plan, None)
    recreated = writer._static_snapshot(site)
    package = upgrade.create_static_upgrade(added, recreated, site_id=site.site_id)
    assert upgrade.apply_static_upgrade(replica, package, expected_base=sha256(added).hexdigest()) == {
        "unattended_plan_changes": 1,
    }
    assert read_unattended_plan(replica) == plan and read_unattended_plan_generation(replica) == 2

    for rows in ([], [{"site_id": site.site_id, "generation": 1}], [{"site_id": 999, "generation": 2}]):
        invalid = json.loads(deleted)
        invalid["records"][PLAN_GENERATION_TABLE] = rows
        with pytest.raises(ValueError, match="generation is inconsistent"):
            preflight_static_snapshot(upgrade._canonical(invalid), expected_site_id=site.site_id)
    orphan = json.loads(deleted)
    orphan["records"]["unattended_plan_mesh_targets"] = json.loads(prior)["records"]["unattended_plan_mesh_targets"]
    with pytest.raises(ValueError, match="targets require saved options"):
        preflight_static_snapshot(upgrade._canonical(orphan), expected_site_id=site.site_id)


def test_delete_plan_rolls_back_on_lock_or_pending_snapshot_failure(admitted, monkeypatch):  # noqa: F811
    site = foundation.PersistentIntegerSite(admitted.root, admitted.site.site_id)
    plan = _plan(site, admitted.device)
    save_unattended_plan(site, plan, None)
    before = writer._static_snapshot(site)
    original_open = foundation.PersistentIntegerSite._open
    original_snapshot = foundation.PersistentIntegerSite._export_complete_static_snapshot

    def open_with_short_timeout(current, domain, *, writable=False):
        db = original_open(current, domain, writable=writable)
        db.execute("PRAGMA busy_timeout=30")
        return db

    def reject_pending_snapshot(current, *, connection=None):
        if connection is not None:
            raise ValueError("fixture snapshot rejection")
        return original_snapshot(current)

    monkeypatch.setattr(foundation.PersistentIntegerSite, "_open", open_with_short_timeout)
    with closing(site._open("static", writable=True)) as contender:
        contender.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            delete_unattended_plan(site, plan_digest(plan), 1)
    assert writer._static_snapshot(site) == before
    monkeypatch.setattr(foundation.PersistentIntegerSite, "_export_complete_static_snapshot", reject_pending_snapshot)
    with pytest.raises(ValueError, match="fixture snapshot rejection"):
        delete_unattended_plan(site, plan_digest(plan), 1)
    assert writer._static_snapshot(site) == before
    assert read_unattended_plan(site) == plan and read_unattended_plan_generation(site) == 1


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


def test_switch_plan_survives_static_export_import_upgrade_and_first_source_gate(admitted, tmp_path):
    from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
    from netconsole.core.v2_static_snapshot_validation import SWITCH_UNATTENDED_SNAPSHOT_SCHEMA
    from netconsole.repositories.v2_persistent_collector_source import _validate

    site = admitted.site
    base = writer._static_snapshot(site)
    with closing(site._open("static")) as db:
        address_id, role, address = db.execute(
            "SELECT address_id,role,address FROM management_addresses WHERE device_id=?", (admitted.device,),
        ).fetchone()
    endpoint = {"device_id": admitted.device, "address_id": address_id, "role": role, "address": address}
    targets = [endpoint | {"operation": operation} for operation in ("SWITCH_PORT_INVENTORY", "SWITCH_LLDP")]
    plan = {"site_id": site.site_id, "syslog_enabled": False, "period_seconds": 17, "quick_ping": [], "heartbeat": [],
            "mr_mesh_link": [], "switch_targets": targets}
    source_root = tmp_path / "switch-plan-source"
    source_root.mkdir()
    source = foundation.initialize_integer_site_from_snapshot(source_root, site.site_id, base)
    save_unattended_plan(source, plan, None)
    target = writer._static_snapshot(source)
    assert json.loads(target)["schema"] == SWITCH_UNATTENDED_SNAPSHOT_SCHEMA
    preflight = preflight_static_snapshot(target, expected_site_id=site.site_id)
    assert preflight.records["unattended_plan_switch_targets"] == tuple(
        row | {"position": pos} for pos, row in enumerate(targets)
    )
    preview = _snapshot_preview(target, preflight, "Static.json")
    assert preview.snapshot_schema == SWITCH_UNATTENDED_SNAPSHOT_SCHEMA and preview.unattended_plan_switch_targets == 2
    bad = json.loads(target)
    bad["records"]["unattended_plan_switch_targets"][1]["position"] = 3
    with pytest.raises(ValueError, match="positions are not continuous"):
        preflight_static_snapshot(json.dumps(bad, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
                                  expected_site_id=site.site_id)

    package = upgrade.create_static_upgrade(base, target, site_id=site.site_id)
    for label, data in (("cold-import", target), ("upgrade", base)):
        root = tmp_path / label
        root.mkdir()
        replica = foundation.initialize_integer_site_from_snapshot(root, site.site_id, data)
        if data == base:
            assert upgrade.apply_static_upgrade(replica, package, expected_base=sha256(base).hexdigest()) == {
                "unattended_plan_changes": 1,
            }
        assert writer._static_snapshot(replica) == target
        assert read_unattended_plan(replica) == plan
        with closing(replica._open("static")) as db:
            _validate(db, site.site_id, "static")


@pytest.mark.parametrize("source_field", ("fit_ap_optical_targets", "ac_mesh_link"))
def test_dedicated_plan_survives_static_round_trip_and_exact_catalog_drift(admitted, tmp_path, source_field):
    from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
    from netconsole.backend.v2_unattended_plan import reviewed_unattended_plan
    from netconsole.core.v2_static_snapshot_validation import DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA
    from netconsole.repositories.v2_persistent_collector_source import _validate
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    site_id = admitted.site.site_id
    fixture_root = tmp_path / "source"
    fixture_root.mkdir()
    site = foundation.initialize_integer_site_from_snapshot(fixture_root, site_id, writer._static_snapshot(admitted.site))
    old_ac = site.register_device("Old controller", kind="ac")
    ac = site.register_device("New controller", kind="ac")
    ap = site.register_device("Trackside FIT-AP", kind="fit_ap")
    ap_address = site.register_management_address(ap, "PRIMARY", "192.0.2.12")
    ac_address = site.register_management_address(ac, "PRIMARY", "192.0.2.44")
    site.register_management_address(old_ac, "PRIMARY", "192.0.2.43")
    site.enroll_fit_ap(ap, old_ac)
    replace_fit_ap_controller(site, ap, "Trackside FIT-AP", None, ac, "New controller", None, "192.0.2.44", None,
                              expected_ac_id=old_ac, expected_assignment_period=0, allow_history_schema=True)
    old_plan = _plan(site, admitted.device)
    save_unattended_plan(site, old_plan, None)
    base = writer._static_snapshot(site)
    optical = source_field == "fit_ap_optical_targets"
    endpoint = {"device_id": ac, "address_id": ac_address, "role": "PRIMARY", "address": "192.0.2.44"}
    if optical:
        endpoint.update(device_id=ap, address_id=ap_address, address="192.0.2.12", ac_id=ac,
                        ac_address_id=ac_address, ac_address="192.0.2.44")
    plan = {"site_id": site_id, "syslog_enabled": False, "period_seconds": 5, "quick_ping": [], "heartbeat": [],
            "mr_mesh_link": [], source_field: [endpoint]}
    save_unattended_plan(site, plan, plan_digest(old_plan))
    target = writer._static_snapshot(site)
    checked = preflight_static_snapshot(target, expected_site_id=site_id)
    assert checked.schema == DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA
    assert checked.records["fit_ap_controller_transitions"]
    assert _snapshot_preview(target, checked, "Static.json").unattended_plan_dedicated_targets == 1
    package = upgrade.create_static_upgrade(base, target, site_id=site_id)
    for label, snapshot in (("cold-import", target), ("upgrade", base)):
        root = tmp_path / label
        root.mkdir()
        replica = foundation.initialize_integer_site_from_snapshot(root, site_id, snapshot)
        if snapshot == base:
            assert upgrade.apply_static_upgrade(replica, package, expected_base=sha256(base).hexdigest()) == {
                "unattended_plan_changes": 1,
            }
        assert writer._static_snapshot(replica) == target
        assert read_unattended_plan(replica) == plan
        with closing(replica._open("static")) as db:
            _validate(db, site_id, "static")

    wire_field = source_field if optical else "ac_mesh_targets"
    ready, = reviewed_unattended_plan(site, plan, schema_ready=True)["plan"][wire_field]
    assert ready["state"] == "READY"
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.45", ac_address))
    changed, = reviewed_unattended_plan(site, read_unattended_plan(site), schema_ready=True)["plan"][wire_field]
    assert changed["state"] == "UNAVAILABLE"
    assert changed["reason"] == ("AC_ENDPOINT_UNAVAILABLE" if optical else "ADDRESS_CHANGED")
    if optical:
        replace_fit_ap_controller(site, ap, "Trackside FIT-AP", None, old_ac, "Old controller", None, "192.0.2.43", None,
                                  expected_ac_id=ac, expected_assignment_period=1)
        reassigned, = reviewed_unattended_plan(site, read_unattended_plan(site), schema_ready=True)["plan"][wire_field]
        assert reassigned["state"] == "UNAVAILABLE" and reassigned["reason"] == "AC_ASSIGNMENT_CHANGED"


def test_maximum_mixed_dedicated_plan_saves_exports_and_reopens(admitted, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import v2_static_catalog_import as importer
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_unattended_plan import endpoint_plan_wire, optical_plan_wire
    from netconsole.core.v2_unattended_plan_contract import (
        AC_MESH_PLAN_FIELD, AC_MESH_WIRE_FIELD, DEDICATED_PLAN_TABLE, OPTICAL_PLAN_FIELD,
    )
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    owner, site_id = admitted.owner, admitted.site.site_id

    def create_targets(site):
        def endpoint(name, kind, suffix):
            device_id = site.register_device(name, kind=kind)
            address = f"192.0.2.{suffix}"
            address_id = site.register_management_address(device_id, "PRIMARY", address)
            return {"device_id": device_id, "address_id": address_id, "role": "PRIMARY", "address": address}

        former = endpoint("Former controller", "ac", 30)
        controller = endpoint("Optical controller", "ac", 31)
        optical = []
        for position in range(32):
            ap = endpoint(f"Trackside AP {position}", "fit_ap", position + 100)
            site.enroll_fit_ap(ap["device_id"], (controller if position else former)["device_id"])
            optical.append(ap | {"ac_id": controller["device_id"], "ac_address_id": controller["address_id"],
                                 "ac_address": controller["address"]})
        mesh = [endpoint("Mesh controller B", "ac", 33), endpoint("Mesh controller A", "ac", 32)]
        return optical, mesh, former, controller

    with owner.metadata_writer().open(runtime=owner) as session:
        optical, mesh, former, controller = session.mutate(create_targets)
        session.mutate(lambda site, **options: replace_fit_ap_controller(
            site, optical[0]["device_id"], "Trackside AP 0", None, controller["device_id"], "Optical controller", None,
            controller["address"], None, expected_ac_id=former["device_id"], expected_assignment_period=0, **options,
        ), fit_ap_controller_history=True)
    initial = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": False,
               "period_seconds": 5, OPTICAL_PLAN_FIELD: [optical_plan_wire(row) for row in optical]}
    mixed = initial | {AC_MESH_WIRE_FIELD: [endpoint_plan_wire(row) for row in mesh]}
    save_path = "/api/v2/integer/unattended/plan"
    snapshot_path = "/api/v2/integer/static-snapshot"
    headers = {"x-netconsole-session": "a" * 32}
    params = {"site_id": str(site_id), "launch_id": owner.launch_id}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        payload = {"plan": initial, "expected_revision": None, "syslog_revision": None}
        single = client.put(save_path, params=params, headers=headers, json=payload)
        assert single.status_code == 200, single.text
        payload.update(plan=mixed, expected_revision=single.json()["revision"])
        previous = client.get(snapshot_path, params={"site_id": str(site_id)}, headers=headers)
        assert previous.status_code == 200, previous.text
        previous_snapshot = preflight_static_snapshot(previous.content, expected_site_id=site_id)
        assert len(previous_snapshot.records[DEDICATED_PLAN_TABLE]) == 32
        files = [*admitted.site.directory.glob("*.sqlite3"), admitted.marker, admitted.receipt_path]
        before = {path: path.read_bytes() for path in files}
        before_receipt = owner.static_receipt
        with monkeypatch.context() as limits:
            limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(previous.content))
            rejected = client.put(save_path, params=params, headers=headers, json=payload)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED", rejected.text
            assert all(path.read_bytes() == raw for path, raw in before.items())
            assert owner.static_receipt == before_receipt
        saved = client.put(save_path, params=params, headers=headers, json=payload)
        assert saved.status_code == 200, saved.text
        saved_plan = saved.json()["plan"]
        expected_rows = optical + mesh
        actual_rows = saved_plan[OPTICAL_PLAN_FIELD] + saved_plan[AC_MESH_WIRE_FIELD]
        assert [(int(row["device_id"]), row["state"]) for row in actual_rows] == [
            (row["device_id"], "READY") for row in expected_rows
        ]
        assert client.put(save_path, params=params | {"site_id": str(site_id + 1)}, headers=headers, json=payload).status_code == 409
        snapshot = client.get(snapshot_path, params={"site_id": str(site_id)}, headers=headers)
        assert snapshot.status_code == 200, snapshot.text

    assert all(path.read_bytes() == raw for path, raw in before.items() if path.name in {
        "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    })
    validated = preflight_static_snapshot(snapshot.content, expected_site_id=site_id)
    assert validated.schema == 24
    assert validated.records["fit_ap_controller_transitions"] == previous_snapshot.records["fit_ap_controller_transitions"]
    targets = validated.records[DEDICATED_PLAN_TABLE]
    assert [(row["operation"], row["position"]) for row in targets] == [
        ("AC_MESH_LINK", 0), ("AC_MESH_LINK", 1), *[("FIT_AP_OPTICAL", i) for i in range(32)],
    ]
    malformed = json.loads(snapshot.content)
    records = malformed["records"][DEDICATED_PLAN_TABLE]
    records[2:3] = [records[1] | {"position": 2}]
    with pytest.raises(ValueError, match="dedicated target position"):
        preflight_static_snapshot(json.dumps(malformed, sort_keys=True, separators=(",", ":")).encode(), expected_site_id=site_id)
    with pytest.raises(ValueError, match="different site"):
        preflight_static_snapshot(snapshot.content, expected_site_id=site_id + 1)

    inbox, restored_root = tmp_path / "approved-inbox", tmp_path / "restored"
    inbox.mkdir()
    restored_root.mkdir()
    filename = f"NetConsole-V2-Static-{site_id}.json"
    (inbox / filename).write_bytes(snapshot.content)
    pin = bootstrap.IntegerPersistentBootstrapPin("17" * 8, "31" * 16, site_id, sha256(snapshot.content).hexdigest())

    @contextmanager
    def hold_inbox(path):
        assert path == inbox
        yield SimpleNamespace(canonical_root=path, volume_id=pin.root_volume_id, file_id="61" * 16, api=admitted.Native(), acl=admitted.Acl())

    monkeypatch.setattr(importer, "pin_operator_private_windows_profile", hold_inbox)
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator, "_reject_test_promotion", staticmethod(lambda: None))
    preview = importer.preview_approved_static_snapshot(restored_root, pin, inbox=inbox, inbox_volume_id=pin.root_volume_id,
                                                       inbox_file_id="61" * 16, filename=filename)
    assert preview.unattended_plan_dedicated_targets == 34 and preview.snapshot_sha256 == pin.static_snapshot_sha256
    assert not list(restored_root.iterdir())
    restored = foundation.initialize_integer_site_from_snapshot(restored_root, site_id, snapshot.content)
    upgraded_root = tmp_path / "upgraded"
    upgraded_root.mkdir()
    upgraded = foundation.initialize_integer_site_from_snapshot(upgraded_root, site_id, previous.content)
    package = upgrade.create_static_upgrade(previous.content, snapshot.content, site_id=site_id)
    assert upgrade.apply_static_upgrade(upgraded, package, expected_base=sha256(previous.content).hexdigest()) == {
        "unattended_plan_changes": 1,
    }
    reopened = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, "b" * 32)
    with reopened.hold_site() as (live, _, __):
        live_plan = read_unattended_plan(live)
        assert live_plan[OPTICAL_PLAN_FIELD] == optical and live_plan[AC_MESH_PLAN_FIELD] == mesh
        assert read_unattended_plan(restored) == read_unattended_plan(upgraded) == live_plan
        assert export_static_catalog(live, site_id=site_id) == snapshot.content
        assert writer._static_snapshot(restored) == writer._static_snapshot(upgraded) == snapshot.content
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        restored_plan = client.get(save_path, params=params | {"launch_id": reopened.launch_id}, headers=headers)
        assert restored_plan.status_code == 200, restored_plan.text
        assert restored_plan.json()["plan"] == saved_plan


@pytest.mark.parametrize("with_assignment_period", [False, True])
def test_selected_version_upgrade_can_introduce_and_replace_saved_plan(admitted, monkeypatch, with_assignment_period):
    owner=admitted.owner
    site=admitted.site
    plan=_plan(site,admitted.device)
    previous = None
    if with_assignment_period:
        from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
        from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda current: write_device_metadata(
                current, admitted.device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
            ), device_metadata=True)
            old_ac = session.mutate(lambda current: current.save_device("Old AC", kind="ac", primary_address="192.0.2.10"))
            ac = session.mutate(lambda current: current.save_device("Current AC", kind="ac", primary_address="192.0.2.20"))
            ap = session.mutate(lambda current: current.save_device("AP", kind="fit_ap"))
            mr = session.mutate(lambda current: current.save_device("MR", kind="mr", primary_address="192.0.2.30"))
            session.mutate(lambda current: current.enroll_fit_ap(ap, old_ac))
            session.mutate(lambda current: replace_fit_ap_controller(
                current, ap, "AP", None, ac, "Current AC", None, "192.0.2.20", None, expected_ac_id=old_ac, expected_assignment_period=0,
            ))
            with closing(site._open("static")) as db:
                ac_address = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (ac,)).fetchone()[0]
                mr_address = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (mr,)).fetchone()[0]
                switch_id = admitted.device
                switch_address, role, address = db.execute(
                    "SELECT address_id,role,address FROM management_addresses WHERE device_id=?", (switch_id,),
                ).fetchone()
            previous = plan | {"period_seconds": 17,
                               "ac_fit_ap_resources": [{"device_id": ac, "address_id": ac_address,
                                                        "role": "PRIMARY", "address": "192.0.2.20"}],
                               "mr_mesh_link": [{"device_id": mr, "address_id": mr_address}]}
            session.mutate(lambda current: save_unattended_plan(current, previous, None),
                           unattended_plan=True, unattended_ac_plan=True)
        switch = {"device_id": switch_id, "address_id": switch_address, "role": role, "address": address}
        plan = previous | {"switch_targets": [switch | {"operation": op} for op in ("SWITCH_PORT_INVENTORY", "SWITCH_LLDP")]}

    before={p:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    base=writer._static_snapshot(site)
    source_root=admitted.root.parent/"source-plan";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,site.site_id,base)
    save_unattended_plan(source,plan,plan_digest(previous) if previous else None)
    target=writer._static_snapshot(source)
    package=upgrade.create_static_upgrade(base,target,site_id=site.site_id)
    assert json.loads(package)["schema"] == (15 if with_assignment_period else 2)
    if with_assignment_period:
        from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
        from netconsole.repositories.v2_persistent_collector_source import _validate

        assert json.loads(base)["schema"] == 14
        preflight = preflight_static_snapshot(target, expected_site_id=site.site_id)
        assert preflight.records["fit_ap_assignment_periods"] == ({"fit_ap_id": ap, "assignment_period": 1},)
        preview = _snapshot_preview(target, preflight, "Static.json")
        assert (preview.snapshot_schema, preview.fit_ap_assignment_periods,
                preview.unattended_plan_ac_targets, preview.unattended_plan_switch_targets) == (15, 1, 1, 2)
        replica_root = admitted.root.parent / "plan-schema15-first-import"
        replica_root.mkdir()
        replica = foundation.initialize_integer_site_from_snapshot(replica_root, site.site_id, target)
        assert writer._static_snapshot(replica) == target
        assert read_unattended_plan(replica) == plan
        with closing(replica._open("static")) as db:
            _validate(db, site.site_id, "static")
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
    assert "Heartbeat 1" in review["preview"]["review"][0][2]
    if not with_assignment_period:
        assert "未设置" in review["preview"]["review"][0][1]
    assert unattended_plan_schema_present(site) is with_assignment_period
    if with_assignment_period:
        assert "LLDP" in review["preview"]["review"][0][2] and address in review["preview"]["review"][0][2]
    assert command("apply-selected-static-upgrade",preview_id=review["preview_id"])["status"]=="imported"
    assert command("preview-selected-static-upgrade",path=str(package_path))["status"]=="unchanged"
    assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(export))["status"]=="saved"
    assert export.read_bytes()==package
    backup_prefix = "unattended-switch-plan-before" if with_assignment_period else "unattended-plan-before"
    backup, = admitted.control.glob(f"{backup_prefix}-*.sqlite3")
    assert backup.read_bytes() == before[site.directory / "static.sqlite3"]
    assert read_unattended_plan(site)==plan
    updated={**plan,"quick_ping":[],"heartbeat":[],"period_seconds":23 if with_assignment_period else None}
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

    if with_assignment_period:
        _run_first_switch_round_from_imported_plan(admitted, monkeypatch, updated)


def _run_first_switch_round_from_imported_plan(admitted, monkeypatch, plan):
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import v2_persistent_switch_ports as port_commands
    from netconsole.backend import v2_catalog_switch_parent_child_adapter as switch_adapter
    from netconsole.backend import v2_ground_switch_cycle as ground, v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_local_source as local_source
    from netconsole.backend import v2_product_switch_lldp_approval as lldp, v2_product_switch_ports_approval as ports
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from test_v2_ground_switch_cycle import _use_native_fixture
    from test_v2_ground_switch_launch import _GROUND, _TOKEN, _wait
    from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL

    receipt = admitted.admission().static_receipt
    cold = ProductRuntimeAdmission(admitted.selection, receipt, "b" * 32)
    _use_native_fixture(monkeypatch)
    monkeypatch.setattr(local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    import netconsole.backend.v2_product_runtime_admission as admission
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    connections = []

    class Credentials:
        def __init__(self, runtime):
            assert runtime is cold

        def status(self, device_id, address_id):
            target = cold.preview_target(device_id, address_id)
            return {"configured": True, "unreadable": False, "role": target.role,
                    "address": target.address, "scope_key": str(address_id)}

        def resolve(self, device_id, address_id, *, expected_scope):
            assert expected_scope == str(address_id)
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    def session_for(operation, outputs):
        @contextmanager
        def open_session(slot, *, credential_provider, **_kwargs):
            assert credential_provider(slot).slot is slot
            connections.append((operation, slot.approved_address))
            yield SimpleNamespace(host=slot.approved_address, send_command_timing=lambda command, **_: outputs(command))
        return open_session

    monkeypatch.setattr(ground, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(switch_adapter, "ProductSshCredentialStore", Credentials)
    port_outputs = dict(zip(port_commands._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    monkeypatch.setattr(ports, "open_native_switch_ssh_session", session_for("SWITCH_PORT_INVENTORY", port_outputs.__getitem__))
    monkeypatch.setattr(lldp, "open_native_switch_ssh_session", session_for("SWITCH_LLDP", lambda _: (_HEADER + _ROW + _END).decode()))
    budget = ResourceBudget()
    sample = lambda: ResourceSample(budget.disk_soft_bytes + 1)
    owners = {
        "SWITCH_PORT_INVENTORY": ProductRuntimeSwitchPortCoordinator(cold, "SWITCH_PORT_INVENTORY", budget=budget, sample=sample),
        "SWITCH_LLDP": ProductRuntimeSwitchLldpCoordinator(cold, "SWITCH_LLDP", budget=budget, sample=sample),
    }

    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token=_TOKEN, launch_id=cold.launch_id, live_static_enrollment=cold.live_static_enrollment,
        runtime_admission=cold, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, suffix, **kwargs):
            return client.request(method, _GROUND + suffix, params={"site_id": str(admitted.site.site_id), "launch_id": cold.launch_id},
                                  headers={"x-netconsole-session": _TOKEN}, **kwargs)

        response = request("GET", "/plan")
        assert response.status_code == 200, response.text
        reviewed = response.json()["plan"]["switch_targets"]
        assert all(target["state"] == "READY" for target in reviewed)
        assert not connections and cold.read_resident_plan_intent() is None
        exact_targets = [{key: str(row[key]) for key in ("operation", "device_id", "address_id", "role", "address")} for row in reviewed]
        assert exact_targets == [{key: str(value) for key, value in row.items()} for row in plan["switch_targets"]]
        selected = exact_targets[0]
        registered = client.post("/api/v2/integer/runtime/local-source", params={
            "site_id": str(admitted.site.site_id), "launch_id": cold.launch_id,
        }, headers={"x-netconsole-session": _TOKEN}, json={key: selected[key] for key in ("device_id", "address_id")})
        assert registered.status_code == 200, registered.text
        try:
            started = request("POST", "/start", json={
                "switch_targets": exact_targets, "period_seconds": plan["period_seconds"],
                "quick_ping_targets": [], "heartbeat_targets": [], "syslog": False, "syslog_revision": None,
            })
            assert started.status_code == 202, started.text
            result = _wait(lambda: request("GET", "/status").json(),
                           lambda row: row["cycle"]["state"] in {"WAITING", "FAILED"})
            assert result["cycle"]["state"] == "WAITING", result
            first_round, = result["cycle"]["last_results"]
            assert first_round["status"] == "COMPLETED"
            assert [item["outcome"] for item in first_round["items"]] == ["OBSERVED", "OBSERVED"]
            assert connections == [(target["operation"], target["address"]) for target in exact_targets]
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)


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
