"""Semantic and algorithmic regression for large native Static upgrades."""
import builtins
import json
from hashlib import sha256
import pytest
from netconsole.application.rail_transit import v2_static_catalog_upgrade as upgrade


def synthetic_static_snapshot(amount):
    value={"kind":"netconsole-v2-static-snapshot","schema":4,"site_id":1,
        "records":{key:[] for key in ("organizations","devices","management_addresses","ports","fit_ap_ac",
                                    "rail_segments","fit_ap_segments","site_profile","vehicles","syslog_settings")}}
    records=value["records"]
    records["organizations"]=[{"org_id":1,"name":"Synthetic performance test","kind":"line","parent_org_id":None}]
    records["site_profile"]=[{"site_id":1,"display_name":"Synthetic performance test","line_org_id":1}]
    records["syslog_settings"]=[{"site_id":1,"bind_address":"0.0.0.0","port":514,"tcp_enabled":True,"udp_enabled":True}]
    for device_id in range(1,amount+1):
        records["devices"].append({"device_id":device_id,"kind":"switch","org_id":1,
                                    "name":f"synthetic-switch-{device_id}","retired":False})
        for p in range(1,5):
            records["ports"].append({"port_id":(device_id-1)*4+p,"device_id":device_id,"name":f"Gi1/0/{p}"})
    return upgrade._canonical(value)


def test_static_upgrade_old_maximum_scanned_once_per_table_and_exact_delta(monkeypatch):
    n=300
    before,after=synthetic_static_snapshot(n),synthetic_static_snapshot(2*n)
    consumed=[]
    def counted_max(values,*,default):
        ids=list(values)
        consumed.append(len(ids))
        return builtins.max(ids,default=default)
    monkeypatch.setattr(upgrade,"max",counted_max,raising=False)
    previous,target,delta=upgrade.compare_additive_static(before,after,site_id=1)
    # Every old ID is visited once for each table with new allocated rows,
    # regardless of the number of new rows.
    assert consumed==[n,4*n]
    assert tuple(delta["devices"])==target.records["devices"][n:]
    assert tuple(delta["ports"])==target.records["ports"][4*n:]
    assert all(not rows for table,rows in delta.items() if table not in ("devices","ports"))
    assert target.records["devices"][:n]==previous.records["devices"]
    assert target.records["ports"][:4*n]==previous.records["ports"]



@pytest.mark.parametrize("existing_change", [False, True])
def test_export_upgrade_preflights_each_snapshot_once_and_preserves_exact_wire_schema(monkeypatch, existing_change):
    before = synthetic_static_snapshot(300)
    value = json.loads(synthetic_static_snapshot(350))
    if existing_change:
        value["records"]["devices"][299]["name"] = "changed original label"
        value["records"]["devices"][299]["retired"] = True
    after=upgrade._canonical(value)

    # Prior production algorithm is the independent semantic oracle.
    try:
        upgrade.compare_additive_static(before,after,site_id=1)
        previous_schema=1
    except ValueError:
        upgrade.compare_static_upgrade(before,after,site_id=1,allow_existing=True)
        previous_schema=2
    expected=upgrade._canonical({
        "kind":upgrade._KIND,"schema":previous_schema,"site_id":1,
        "base_snapshot_sha256":sha256(before).hexdigest(),
        "target_snapshot_sha256":sha256(after).hexdigest(),"target":value,
    })
    actual_preflight=upgrade.preflight_static_snapshot
    validated=[]
    def counted(snapshot,**kwargs):
        validated.append(snapshot)
        return actual_preflight(snapshot,**kwargs)
    monkeypatch.setattr(upgrade,"preflight_static_snapshot",counted)
    raw=upgrade.create_static_upgrade(before,after,site_id=1)
    assert validated==[before,after]
    assert raw==expected
    assert json.loads(raw)["schema"]==(2 if existing_change else 1)


def test_export_single_preflight_preserves_refusal_of_protected_existing_identity_change():
    before=synthetic_static_snapshot(300)
    value=json.loads(synthetic_static_snapshot(350))
    value["records"]["devices"][10]["kind"]="ac"
    after=upgrade._canonical(value)
    with pytest.raises(ValueError,match="cannot modify"):
        upgrade.create_static_upgrade(before,after,site_id=1)


def test_schema8_upgrade_carries_new_device_engineering_attributes():
    before_value=json.loads(synthetic_static_snapshot(2))
    before_value["schema"]=8
    before_value["records"]["device_engineering_attributes"]=[
        {"device_id":device_id,"project_phase":"unspecified","debugging_status":"unspecified",
         "work_scope_status":"included","updated_at_ns":updated_at}
        for device_id,updated_at in ((1,11),(2,22))
    ]
    after_value=json.loads(json.dumps(before_value))
    after_value["records"]["devices"].append({"device_id":3,"name":"synthetic-switch-3","kind":"switch",
                                                   "org_id":1,"retired":False})
    after_value["records"]["device_engineering_attributes"].append(
        {"device_id":3,"project_phase":"phase_1","debugging_status":"included",
         "work_scope_status":"included","updated_at_ns":33}
    )
    before=upgrade._canonical(before_value)
    after=upgrade._canonical(after_value)
    _previous,_target,delta=upgrade.compare_additive_static(before,after,site_id=1)
    assert delta["device_engineering_attributes"] == [after_value["records"]["device_engineering_attributes"][-1]]
    package=upgrade.create_static_upgrade(before,after,site_id=1)
    assert json.loads(package)["schema"] == 1


def test_schema8_upgrade_carries_existing_device_engineering_revision():
    before_value=json.loads(synthetic_static_snapshot(2))
    before_value["schema"]=8
    before_value["records"]["device_engineering_attributes"]=[
        {"device_id":device_id,"project_phase":"unspecified","debugging_status":"unspecified",
         "work_scope_status":"included","updated_at_ns":updated_at}
        for device_id,updated_at in ((1,11),(2,22))
    ]
    after_value=json.loads(json.dumps(before_value))
    after_value["records"]["device_engineering_attributes"][0].update(
        project_phase="phase_2", work_scope_status="excluded", updated_at_ns=33
    )
    before=upgrade._canonical(before_value)
    after=upgrade._canonical(after_value)
    with pytest.raises(ValueError,match="cannot modify"):
        upgrade.compare_additive_static(before,after,site_id=1)
    _previous,_target,delta=upgrade.compare_static_upgrade(before,after,site_id=1,allow_existing=True)
    assert delta["device_engineering_updates"] == [after_value["records"]["device_engineering_attributes"][0]]
    package=upgrade.create_static_upgrade(before,after,site_id=1)
    assert json.loads(package)["schema"] == 2


def test_schema8_upgrade_applies_existing_device_engineering_revision(tmp_path):
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot

    before_value=json.loads(synthetic_static_snapshot(2))
    before_value["schema"]=8
    before_value["records"]["device_engineering_attributes"]=[
        {"device_id":device_id,"project_phase":"unspecified","debugging_status":"unspecified",
         "work_scope_status":"included","updated_at_ns":updated_at}
        for device_id,updated_at in ((1,11),(2,22))
    ]
    after_value=json.loads(json.dumps(before_value))
    after_value["records"]["device_engineering_attributes"][0].update(
        project_phase="phase_2", work_scope_status="excluded", updated_at_ns=33
    )
    before=upgrade._canonical(before_value)
    after=upgrade._canonical(after_value)
    root=tmp_path / "site"
    root.mkdir()
    site=initialize_integer_site_from_snapshot(root, 1, before)
    package=upgrade.create_static_upgrade(before,after,site_id=1)
    result=upgrade.apply_static_upgrade(site,package,expected_base=sha256(before).hexdigest())
    assert result["device_engineering_updates"] == 1
    exported=json.loads(site.export_static_snapshot())
    assert exported["schema"] == 8
    assert exported["records"]["device_engineering_attributes"] == after_value["records"]["device_engineering_attributes"]


def test_schema9_adds_vehicle_assignment_table_without_inventing_old_bindings(tmp_path):
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot

    before_value=json.loads(synthetic_static_snapshot(2))
    before=upgrade._canonical(before_value)
    after_value=json.loads(before)
    after_value["schema"]=9
    after_value["records"]["devices"].append(
        {"device_id":3,"name":"synthetic-mr","kind":"mr","org_id":1,"retired":False}
    )
    after_value["records"]["management_addresses"].append(
        {"address_id":1,"device_id":3,"role":"PRIMARY","address":"192.0.2.3"}
    )
    after_value["records"]["vehicles"].append(
        {"vehicle_id":1,"fleet_code":"Train-001","home_org_id":None}
    )
    after_value["records"]["vehicle_device_address_assignments"]=[
        {"assignment_id":1,"vehicle_id":1,"device_id":3,"address_id":1,"role":"PRIMARY",
         "effective_from":"2026-12-24T00:00:00.000Z","effective_until":None}
    ]
    after=upgrade._canonical(after_value)
    package=upgrade.create_static_upgrade(before,after,site_id=1)
    assert json.loads(package)["schema"]==9
    root=tmp_path/"site"
    root.mkdir()
    site=initialize_integer_site_from_snapshot(root,1,before)
    assert b"vehicle_device_address_assignments" not in site.export_static_snapshot()
    result=upgrade.apply_static_upgrade(site,package,expected_base=sha256(before).hexdigest())
    assert result["vehicle_device_address_assignments"]==1
    exported=json.loads(site.export_static_snapshot())
    assert exported["schema"]==9
    assert exported["records"]["vehicle_device_address_assignments"]==after_value["records"]["vehicle_device_address_assignments"]


def test_schema9_rejects_overlapping_vehicle_assignment_ranges():
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot

    value=json.loads(synthetic_static_snapshot(2))
    value["schema"]=9
    value["records"]["devices"].append(
        {"device_id":3,"name":"synthetic-mr","kind":"mr","org_id":1,"retired":False}
    )
    value["records"]["management_addresses"].append(
        {"address_id":1,"device_id":3,"role":"PRIMARY","address":"192.0.2.3"}
    )
    value["records"]["vehicles"].append(
        {"vehicle_id":1,"fleet_code":"Train-001","home_org_id":None}
    )
    value["records"]["vehicle_device_address_assignments"]=[
        {"assignment_id":1,"vehicle_id":1,"device_id":3,"address_id":1,"role":"PRIMARY",
         "effective_from":"2026-12-24T00:00:00.000Z","effective_until":"2026-12-25T00:00:00.000Z"},
        {"assignment_id":2,"vehicle_id":1,"device_id":3,"address_id":1,"role":"PRIMARY",
         "effective_from":"2026-12-24T12:00:00.000Z","effective_until":None},
    ]
    with pytest.raises(ValueError,match="effective intervals overlap"):
        preflight_static_snapshot(upgrade._canonical(value),expected_site_id=1)
