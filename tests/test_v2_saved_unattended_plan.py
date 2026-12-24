"""Saved configuration is canonical, bounded, site-specific and never authority."""
import pytest
from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan, parse_saved_unattended_write


def sample():
    return {"quick_ping_targets":[{"device_id":"11","address_id":"21"},{"device_id":"11","address_id":"22"}],
            "heartbeat_targets":[{"device_id":"9007199254740993","address_id":"9223372036854775807"}],
            "syslog":True,"period_seconds":7}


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


@pytest.mark.parametrize("expected,syslog",[("x", "b"*64),(None,None),(None,"b"*64+"\n")])
def test_rejects_invalid_save_witness(expected,syslog):
    with pytest.raises(ValueError):
        parse_saved_unattended_write({"plan":sample(),"expected_revision":expected,"syslog_revision":syslog})
