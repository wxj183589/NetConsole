"""Saved configuration is canonical, bounded, site-specific and never authority."""
import pytest
from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan, parse_saved_unattended_write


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


@pytest.mark.parametrize("expected,syslog",[("x", "b"*64),(None,None),(None,"b"*64+"\n")])
def test_rejects_invalid_save_witness(expected,syslog):
    with pytest.raises(ValueError):
        parse_saved_unattended_write({"plan":sample(),"expected_revision":expected,"syslog_revision":syslog})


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
