from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from scripts.storage.verify_v1_ping_history import SegmentSelection, verify_segment


@pytest.fixture
def scope():
    records = dict(organizations=[], devices=[{"device_id":5,"org_id":None,"name":"MR","kind":"mr","retired":False}],
                   management_addresses=[{"address_id":10,"device_id":5,"role":"PRIMARY","address":"192.0.2.1"}],
                   ports=[], fit_ap_ac=[])
    snapshot = json.dumps(dict(kind="netconsole-v2-static-snapshot",schema=1,site_id=8,records=records),
                          sort_keys=True,separators=(",",":")).encode()

    def lookup(*, source_site, device_uuid):
        assert source_site == "old-site"
        if device_uuid != "known":
            raise ValueError("unknown device")
        return 5

    return SimpleNamespace(source_site="old-site",target_site=8,target_static_sha256=sha256(snapshot).hexdigest(),
                           source_sha256="a"*64,device_id_for_uuid=lookup), snapshot


def _quick(*, seq=6183, ip="192.0.2.1", role="PRIMARY", uid="known", stamp="2026-12-17T18:59:59.894+08:00"):
    return dict(site_id="old-site",report_schema=2,quick_ping_run_id="old-run",mr_id=uid,address_role=role,
                target_ip=ip,received_at=stamp,sample=dict(seq=seq,target=ip,ts=stamp,ok=False,rtt_ms=None))


def _selected(profile, *rows):
    raw = b"".join(json.dumps(row).encode() + b"\r\n" for row in rows)
    return raw, SegmentSelection(profile,"old-site","old-run",sha256(raw).hexdigest(),len(raw),len(rows))


def test_quick_ping_preserves_exact_binding_raw_sequence_and_clock(scope):
    raw, approved = _selected("QUICK_PING", _quick(seq=0), _quick())
    segment = verify_segment(raw, approved, *scope)
    assert [row.sequence for row in segment.rows] == [0,6183]
    assert [(r.device_id,r.address_id,r.declared_role) for r in segment.rows] == [(5,10,"PRIMARY")] * 2
    assert segment.rows[1].recorded_at == "2026-12-17T18:59:59.894+08:00"
    assert segment.rows[1].utc == "2026-12-17T10:59:59.894Z"
    assert segment.rows[1].offset == len(segment.rows[0].original_line)
    assert b"".join(row.original_line for row in segment.rows) == raw
    assert segment.report()["address_bound"] == 2
    assert segment.report()["source_inventory_sha256"] == "a"*64
    assert not segment.report()["native_history_written"]


@pytest.mark.parametrize("payload,reason", [
    (_quick(uid="unknown"), "DEVICE_UUID_UNRESOLVED"),
    (_quick(role=None), "HISTORICAL_ADDRESS_ROLE_MISSING"),
    (_quick(role="BACKUP"), "HISTORICAL_ADDRESS_NOT_EXACT"),
    (_quick(ip="192.0.2.2"), "HISTORICAL_ADDRESS_NOT_EXACT"),
])
def test_quick_ping_never_falls_back_to_current_static_or_ip_only(scope,payload,reason):
    raw, approved = _selected("QUICK_PING", payload)
    row, = verify_segment(raw, approved, *scope).rows
    assert row.mismatch == reason
    assert row.device_id is row.address_id is None
    assert row.original_line == raw


def test_heartbeat_position_cannot_supply_management_role_and_naive_clock_remains_original(scope):
    stamp = "2026-12-17T18:30:26.237"
    raw, approved = _selected("HEARTBEAT", dict(site_id="old-site",report_schema=2,automation_run_id="old-run",
        mr_role="CT",target_ip="192.0.2.1",device_uuid="known",device_id=5,ts=stamp,seq=0,
        ok=False,rtt_ms=None,warmup_ignored=False,_heartbeat_projection={},sample_id="old-run:192.0.2.1:0"))
    segment = verify_segment(raw, approved, *scope)
    row, = segment.rows
    assert row.mismatch == "HISTORICAL_ADDRESS_ROLE_MISSING"
    assert row.declared_role is row.address_id is row.device_id is row.utc is None
    assert row.original_line == raw and row.recorded_at == stamp and row.sequence == 0
    assert segment.report()["unresolved_clocks"] == 1


def test_verification_rejects_drift_duplicate_coordinates_and_wrong_site(scope):
    raw, approved = _selected("QUICK_PING", _quick())
    with pytest.raises(ValueError, match="complete bytes"):
        verify_segment(raw.replace(b"6183",b"6184"), approved, *scope)
    with pytest.raises(ValueError, match="identity reconciliation"):
        verify_segment(raw, approved, scope[0], scope[1]+b" ")
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, replace(approved, legacy_run="another"), *scope)
    other, selected = _selected("QUICK_PING", _quick() | {"site_id":"elsewhere"})
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(other, selected, *scope)
    duplicate, selected = _selected("QUICK_PING", _quick(), _quick())
    with pytest.raises(ValueError, match="ordinal 2"):
        verify_segment(duplicate, selected, *scope)
