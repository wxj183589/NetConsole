"""Saved configuration is canonical, bounded, site-specific and never authority."""
from hashlib import sha256
import json

import pytest
from netconsole.backend.v2_persistent_unattended import parse_unattended_selection
from netconsole.backend.v2_unattended_plan import (
    parse_saved_unattended_plan, parse_saved_unattended_write, require_distinct_mixed_plan_resources,
)


def sample():
    return {"quick_ping_targets":[{"device_id":"11","address_id":"21"},{"device_id":"11","address_id":"22"}],
            "heartbeat_targets":[{"device_id":"9007199254740993","address_id":"9223372036854775807"}],
            "mr_mesh_targets":[],"syslog":True,"period_seconds":7}


def test_plan_exact_roundtrip_revisions_and_no_authority():
    raw=sample()
    plan,previous,syslog=parse_saved_unattended_write({"plan":raw,"expected_revision":None,"syslog_revision":"b"*64})
    assert plan.payload()==raw and previous is None and syslog=="b"*64
    assert plan.revision(8)==parse_saved_unattended_plan(raw).revision(8)
    assert plan.revision(8)!=plan.revision(9)
    assert plan.revision(8)!=parse_saved_unattended_plan(raw|{"period_seconds":8}).revision(8)
    assert plan.revision(8)!=parse_saved_unattended_plan(raw|{"quick_ping_targets":list(reversed(raw["quick_ping_targets"]))}).revision(8)
    assert "syslog_revision" not in plan.payload() and "expected_revision" not in plan.payload()


@pytest.mark.parametrize("mutation",[
    {"quick_ping_targets":[{"device_id":"11","address_id":"21"}]*2},
    {"heartbeat_targets":[{"device_id":str(i+1),"address_id":str(i+1)} for i in range(65)]},
    {"heartbeat_targets":[{"device_id":"011","address_id":"22"}]},
    {"heartbeat_targets":[{"device_id":"11\n","address_id":"22"}]},
    {"heartbeat_targets":[{"device_id":"11","address_id":"9223372036854775808"}]},
    {"period_seconds":True},{"period_seconds":0},{"period_seconds":3601},{"syslog":1},
    {"quick_ping_targets":[],"heartbeat_targets":[],"syslog":False},
    {"quick_ping_targets":[],"heartbeat_targets":[],"period_seconds":5},
    {"credential":"must not be accepted"},{"auto_start":True},
])
def test_rejects_invalid_saved_selection(mutation):
    with pytest.raises(ValueError):
        parse_saved_unattended_plan(sample()|mutation)


def test_mr_mesh_saved_selection_has_bounded_distinct_mr_devices_and_five_second_period():
    valid={"quick_ping_targets":[],"heartbeat_targets":[],"mr_mesh_targets":[{"device_id":"11","address_id":"21"}],
        "syslog":False,"period_seconds":5}
    assert parse_saved_unattended_plan(valid).payload()==valid
    for mutation in ({"period_seconds":4},{"mr_mesh_targets":[{"device_id":"11","address_id":"21"}]*2},
        {"mr_mesh_targets":[{"device_id":str(i+11),"address_id":str(i+21)} for i in range(3)]}):
        with pytest.raises(ValueError):parse_saved_unattended_plan(valid|mutation)


def test_optional_mr_radio_preserves_existing_plan_revisions():
    previous = {"site_id": 8, "syslog_enabled": True, "period_seconds": 7,
                "quick_ping": [{"device_id": 11, "address_id": 21}, {"device_id": 11, "address_id": 22}],
                "heartbeat": [{"device_id": 9007199254740993, "address_id": 9223372036854775807}], "mr_mesh_link": []}
    old_revision = sha256(json.dumps(previous, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    for payload in (sample(), sample() | {"mr_radio_targets": []}):
        plan = parse_saved_unattended_plan(payload)
        assert plan.repository_payload(8) == previous
        assert plan.payload() == sample()
        assert plan.revision(8) == old_revision


def test_saved_mr_radio_requires_one_exact_standalone_target():
    from netconsole.core.v2_unattended_plan_contract import validate_unattended_plan

    target = {"device_id": "9007199254740993", "address_id": "21", "role": "BACKUP", "address": "192.0.2.12", "radio": 3}
    wire = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [],
            "syslog": False, "period_seconds": 5, "mr_radio_targets": [target]}
    plan = parse_saved_unattended_plan(wire)
    assert plan.payload() == wire
    saved = plan.repository_payload(8)
    assert saved["mr_radio_statistics"] == [target | {"device_id": 9007199254740993, "address_id": 21}]
    assert validate_unattended_plan(saved) == saved
    assert plan.revision(8) != parse_saved_unattended_plan(wire | {"mr_radio_targets": [target | {"radio": 2}]}).revision(8)
    for invalid in (
        {"mr_radio_targets": [target, target]},
        {"mr_radio_targets": [target | {"device_id": "01"}]},
        {"mr_radio_targets": [target | {"address": "239.0.0.1"}]},
        {"mr_radio_targets": [target | {"role": "AUTO"}]},
        {"mr_radio_targets": [target | {"radio": True}]},
        {"mr_radio_targets": [target | {"radio": 4}]},
        {"period_seconds": 4}, {"period_seconds": None}, {"syslog": True},
        {"quick_ping_targets": [{"device_id": "11", "address_id": "21"}]},
    ):
        with pytest.raises(ValueError):
            parse_saved_unattended_plan(wire | invalid)


@pytest.mark.parametrize("expected,syslog",[("x", "b"*64),(None,None),(None,"b"*64+"\n")])
def test_rejects_invalid_save_witness(expected,syslog):
    with pytest.raises(ValueError):
        parse_saved_unattended_write({"plan":sample(),"expected_revision":expected,"syslog_revision":syslog})


def test_combined_dedicated_plan_keeps_exact_targets_and_rejects_ac_dependency_conflict():
    optical = {"device_id": "40", "address_id": "50", "ac_id": "41", "ac_address_id": "51",
               "role": "PRIMARY", "address": "192.0.2.40", "ac_address": "192.0.2.41"}
    ac_mesh = {"device_id": "42", "address_id": "52", "role": "BACKUP", "address": "192.0.2.42"}
    payload = sample() | {"fit_ap_optical_targets": [optical], "ac_mesh_targets": [ac_mesh]}
    plan = parse_saved_unattended_plan(payload)
    assert plan.payload() == payload
    require_distinct_mixed_plan_resources(plan.repository_payload(8))
    selection = parse_unattended_selection(payload | {"syslog_revision": "b" * 64})
    assert selection[-3:] == (plan.fit_ap_optical_targets, plan.ac_mesh_targets, ())

    overlapping = payload | {"ac_mesh_targets": [ac_mesh | {"device_id": optical["ac_id"]}]}
    with pytest.raises(ValueError, match="competing collection owners"):
        require_distinct_mixed_plan_resources(parse_saved_unattended_plan(overlapping).repository_payload(8))
    with pytest.raises(ValueError, match="at least five seconds"):
        parse_saved_unattended_plan(payload | {"period_seconds": 4})


@pytest.mark.parametrize("damage",["single","wrong_ddl","unknown","orphan_target"])
def test_native_source_schema_gate_rejects_incomplete_corrupt_or_unknown_plan_extension(tmp_path,damage):
    from contextlib import closing
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site
    from netconsole.repositories.v2_persistent_collector_source import _validate
    from netconsole.repositories.v2_persistent_unattended_plan import _OPTIONS_DDL,_TARGETS_DDL,_create_unattended_plan_schema
    root=tmp_path/"schema7-gate";root.mkdir()
    site=initialize_integer_site(root,8)
    org=site.register_organization("line","line")
    device=site.save_device("fixture",kind="switch",org_id=org,primary_address="192.0.2.1")
    with closing(site._open("static",writable=True)) as db,db:
        _validate(db,8,"static")
        if damage=="single":
            db.execute(_OPTIONS_DDL)
        elif damage=="wrong_ddl":
            db.execute(_OPTIONS_DDL.replace("1 AND 3600","1 AND 7200"))
            db.execute(_TARGETS_DDL)
        elif damage=="unknown":
            _create_unattended_plan_schema(db)
            _validate(db,8,"static")
            db.execute("CREATE TABLE unexpected_new_table (id INTEGER)")
        else:
            _create_unattended_plan_schema(db)
            addr=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(device,)).fetchone()[0]
            db.execute("INSERT INTO unattended_plan_targets VALUES ('QUICK_PING',0,?,?)",(device,addr))
        with pytest.raises(ValueError):
            _validate(db,8,"static")
