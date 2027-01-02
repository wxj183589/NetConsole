"""Pure radio classification on captured H3C fixtures, no field network or DATA."""

from pathlib import Path

import pytest

from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event


def test_h3c_event_projection_preserves_original_link_evidence():
    fixture = Path(__file__).parent / "fixtures" / "ground_unattended" / "h3c_mr_syslog_3cd.txt"
    rows = []
    for payload in fixture.read_bytes().splitlines():
        fields = _payload_fields(payload)
        assert "WMESH/" not in fields["message"]
        rows.append(classify_verified_syslog_radio_event(payload, parsed=True))
    assert [row.state for row in rows] == ["PARSED"] * 5
    assert [row.event_type for row in rows] == [
        "IFNET_PHY_UPDOWN", "MESH_LINKUP", "MESH_ACTIVELINK_SWITCH", "MESH_LINKDOWN", "MESH_ACTIVELINK_SWITCH",
    ]
    assert rows[0].physical_state == "UP" and rows[0].interface_name == "WLAN-Radio1/0/1"
    assert rows[0].interface_type == "RADIO"
    assert rows[1].reported_rssi == 25 and rows[1].peer_mac == "0200-0000-0001"
    assert rows[1].reported_peer_radio_mode == 3
    assert rows[2].old_active_link_missing is True and rows[2].previous_peer_mac is None
    assert rows[2].previous_peer_radio_mac is None and rows[2].peer_radio_mac == "0200-0000-00a1"
    assert (rows[2].reported_peer_quantity, rows[2].reported_link_quantity) == (13, 1)
    assert rows[3].reason_code == "WEAK_RSSI_LOCAL" and rows[3].reason_raw == "Weak RSSI (local)"
    assert (rows[4].previous_reported_rssi, rows[4].reported_rssi) == (15, 56)
    assert rows[4].previous_peer_mac == "0200-0000-0001" and rows[4].peer_mac == "0200-0000-0002"
    assert rows[4].previous_peer_radio_mac == "0200-0000-00a1" and rows[4].peer_radio_mac == "0200-0000-00b1"
    assert (rows[4].reported_peer_quantity, rows[4].reported_link_quantity) == (13, 3)


@pytest.mark.parametrize(("payload", "parsed", "state", "family"), [
    (b"\xff", False, "RAW_ONLY", None),
    (b"<34>ordinary message", True, "UNSUPPORTED", None),
    (b"WMESH/5/MESH_LINKUP: no details", True, "MALFORMED", "WMESH"),
    (b"WMESH/5/MESH_LINKUP: peer TEST-PEER_0200-0000-0001", True, "PARTIAL", "WMESH"),
    (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link from invalid to invalid: "
     b"peer quantity = 1, link quantity = 2, switch reason = 4.", True, "PARTIAL", "WMESH"),
    (b"WMESH/5/MESH_LINKUP: Mesh Link on interface WLAN-MeshLink1 is up: peer MAC = 0200-0000-0001, "
     b"peer radio mode = 3, RSSI = 999999999999999999999999", True, "MALFORMED", "WMESH"),
    (b"IFNET/3/PHY_UPDOWN: missing state", True, "MALFORMED", "IFNET"),
    (b"CFGMAN/5/CFGMAN_CFGCHANGED: unknown", True, "PARTIAL", "CFGMAN"),
])
def test_distinguishes_uninterpreted_unknown_partial_and_malformed(payload, parsed, state, family):
    event = classify_verified_syslog_radio_event(payload, parsed=parsed)
    assert (event.state, event.family) == (state, family)
    if state in {"RAW_ONLY", "UNSUPPORTED", "MALFORMED"}:
        assert event.peer_mac is None and event.reported_rssi is None


def test_radio_report_quantities_keep_zero_and_reject_unbounded_wire_numbers():
    payload = (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link from NA_0000-0000-0000(0) "
               b"to 0200-0000-00a1_0200-0000-0001(15): peer quantity = 0, link quantity = 0, switch reason = 0.")
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    assert event.reported_peer_quantity == event.reported_link_quantity == 0
    assert event.switch_reason_code == 0
    assert event.previous_peer_radio_mac is None
    oversized = payload.replace(b"peer quantity = 0", b"peer quantity = 2147483648")
    malformed = classify_verified_syslog_radio_event(oversized, parsed=True)
    assert malformed.state == "MALFORMED"
    assert malformed.reported_peer_quantity is None and malformed.peer_mac is None


@pytest.mark.parametrize(("payload", "event_type", "ap_name", "reported_state"), [
    (b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went online. State changed to Run.",
     "APMGR_AP_ONLINE", "platform-ap-01", "RUN"),
    (b"APMGR/6/APMGR_AP_OFFLINE: AP platform-ap-01 went offline. State changed to Idle.",
     "APMGR_AP_OFFLINE", "platform-ap-01", "IDLE"),
    (b"APMGR/6/APMGR_LOG_ONLINE: AP ap1 came online. State changed to Run.",
     "APMGR_LOG_ONLINE", "ap1", "RUN"),
    (b"APMGR/6/APMGR_LOG_OFFLINE: AP ap1 went offline. State changed to Idle.",
     "APMGR_LOG_OFFLINE", "ap1", "IDLE"),
])
def test_classifies_reported_ac_ap_state_transition_from_original_syslog(payload, event_type, ap_name, reported_state):
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    assert (event.state, event.family, event.event_type) == ("PARSED", "APMGR", event_type)
    assert (event.ap_name, event.ap_reported_state) == (ap_name, reported_state)
    assert event.peer_mac is None and event.previous_peer_mac is None


@pytest.mark.parametrize("payload", [
    b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went offline. State changed to Idle.",
    b"APMGR/6/APMGR_AP_OFFLINE: AP platform-ap-01 went online. State changed to Run.",
    b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went online. State changed to Idle.",
    b"APMGR/6/APMGR_AP_OFFLINE: AP platform-ap-01 went offline. State changed to Run.",
    b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 changed state.",
    b"APMGR/6/APMGR_LOG_ONLINE: AP ap1 went online. State changed to Run.",
    b"APMGR/6/APMGR_LOG_ONLINE: AP ap1 came online. State changed to Idle.",
    b"APMGR/6/APMGR_LOG_OFFLINE: AP ap1 came online. State changed to Run.",
    b"APMGR/6/APMGR_LOG_OFFLINE: AP ap1 went offline. State changed to Run.",
])
def test_does_not_confirm_inconsistent_or_unrecognized_ac_ap_state_report(payload):
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    assert (event.state, event.family) == ("MALFORMED", "APMGR")
