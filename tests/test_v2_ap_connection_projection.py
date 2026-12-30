from hashlib import sha256

import pytest

from netconsole.application.rail_transit.v2_ap_connection_evidence import (
    describe_wmesh_switch_position, project_verified_syslog_ap_connection,
    reported_wmesh_switch_time_ns, resolve_reported_switch_vehicle,
)
from netconsole.core.v2_history_index_scope import history_epoch_nanos
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.services.local_network_services.v2_syslog_radio_event import (
    SyslogRadioEvent,
    classify_verified_syslog_radio_event,
)


@pytest.mark.parametrize(("changes", "reason"), [
    ({"event_kind": None}, "SWITCH_UNCONFIRMED"),
    ({"device_time_with_offset": None}, "DEVICE_TIME_UNAVAILABLE"),
    ({"peer_radio_mac": None}, "PEER_RADIO_UNAVAILABLE"),
    ({"peer_radio_mac": "0100-0000-0003"}, "PEER_RADIO_UNAVAILABLE"),
    ({"reporter_vehicle_location": {"status": "UNLOCATED"}}, "REPORTER_VEHICLE_UNCONFIRMED"),
    ({}, "EVENT_TIME_ASSOCIATIONS_UNAVAILABLE"),
    ({"reported_switch_vehicle": {"status": "MATCHED"}}, "PEER_RADIO_PERIOD_UNAVAILABLE"),
])
def test_switch_position_depends_on_event_time_evidence(changes, reason):
    item = {
        "event_kind": "ACTIVE_LINK_SWITCH",
        "device_time_with_offset": "2026-12-30T12:00:00+08:00",
        "peer_mac": "0200-0000-0003",
        "peer_radio_mac": "0200-0000-00a3",
        "reporter_vehicle_location": {"status": "MATCHED", "vehicle_id": 7},
    }
    assert describe_wmesh_switch_position(item | changes) == {"status": "UNKNOWN", "reason": reason}


def test_reported_switch_vehicle_requires_one_address_and_assignment_covering_both_times():
    item = {"event_kind": "ACTIVE_LINK_SWITCH", "device_time_with_offset": "2026-12-30T12:00:00+08:00",
            "received_ns": str(history_epoch_nanos("2026-12-30T04:00:01Z"))}
    reported = reported_wmesh_switch_time_ns(item)
    received = int(item["received_ns"])
    assert reported == history_epoch_nanos("2026-12-30T04:00:00Z")
    record = {"vehicle_id": 7, "fleet_code": "Train-7", "effective_from": "2026-12-30T04:00:00.000Z",
              "effective_until": None, "address_period": (reported, None)}
    interval = dict(reported_ns=reported, received_ns=received)
    assert resolve_reported_switch_vehicle([record], **interval) == {
        "status": "MATCHED", "vehicle_id": 7, "fleet_code": "Train-7",
        "effective_from": record["effective_from"], "effective_until": None,
    }
    for changes in ({"address_period": None}, {"address_period": (None, None)},
                    {"address_period": (reported + 1, None)}, {"address_period": (1, received)},
                    {"effective_from": "2026-12-30T04:00:00.001Z"},
                    {"effective_until": "2026-12-30T04:00:01.000Z"}):
        assert resolve_reported_switch_vehicle([record | changes], **interval) == {"status": "UNKNOWN"}
    assert resolve_reported_switch_vehicle([record, record | {"vehicle_id": 8}], **interval) == {"status": "AMBIGUOUS"}
    cutover = "2026-12-30T04:00:00.500Z"
    first = record | {"effective_until": cutover}
    second = record | {"vehicle_id": 8, "effective_from": cutover}
    assert resolve_reported_switch_vehicle([first, second], **interval) == {"status": "UNKNOWN"}
    assert reported_wmesh_switch_time_ns(item | {"received_ns": str(reported - 1)}) is None


def _evidence():
    payload = b"WMESH/5/MESH_LINKUP: peer MAC = 0200-0000-0003"
    digest = sha256(payload).hexdigest()
    receipt = "b" * 64
    row = (
        3, 4, 5, 6, 1, "UDP", "127.0.0.1", 514, 123456789, len(payload),
        digest, receipt, "PARSED", "RFC5424", 5, "Dec 22 12:00:00", None,
        None, 11, 22, "MAPPED",
    )
    bound = CollectionHistoryItem(
        task_id=31, session_id=32, site_id=8, operation="SYSLOG",
        source_id=None, generation_id=None, device_id=None, address_id=None, role=None,
        observed_at_ns=123456789, outcome="OBSERVED", fact_count=1,
        raw_receipt_sha256=receipt, raw_file_id=None, receipt_file_id=None,
        raw_locator="syslog/run-6-session-3-stream-4/1.raw",
    )
    event = SyslogRadioEvent("PARSED", "WMESH", "MESH_LINKUP", peer_mac="0200-0000-0003")
    return payload, row, bound, event, digest, receipt


def test_projects_verified_reported_link_event_without_ap_identity_inference():
    payload, row, bound, event, digest, receipt = _evidence()
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert item["event_kind"] == "LINK_UP"
    assert item["source_id"] == 41 and item["generation_id"] == 42
    assert item["raw_sha256"] == digest and item["segment_receipt_sha256"] == receipt
    assert item["ap_identity_state"] == "UNKNOWN"

    with pytest.raises(ValueError, match="payload or receipt"):
        project_verified_syslog_ap_connection(
            site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
            original=(payload + b"tampered", (41, 42)), bound=bound, current_role="BACKUP",
        )

@pytest.mark.parametrize(("event_type", "peer_mac", "previous_peer_mac", "old_missing"), [
    ("MESH_LINKUP", "0000-0000-0000", None, None),
    ("MESH_LINKDOWN", "00:00:00:00:00:00", None, None),
    ("MESH_ACTIVELINK_SWITCH", "0200-0000-0003", "0000.0000.0000", False),
])
def test_zero_mac_endpoint_keeps_report_evidence_without_confirming_transition(event_type, peer_mac, previous_peer_mac, old_missing):
    payload, row, bound, _event, _digest, _receipt = _evidence()
    event = SyslogRadioEvent(
        "PARSED", "WMESH", event_type, peer_mac=peer_mac,
        previous_peer_mac=previous_peer_mac, old_active_link_missing=old_missing,
    )
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert item["reported_event_type"] == event_type
    assert item["event_kind"] is None
    assert item["evidence_state"] == "PARTIAL"

@pytest.mark.parametrize(("payload", "event_type", "kind", "state"), [
    (b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went online. State changed to Run.",
     "APMGR_AP_ONLINE", "AP_ONLINE", "RUN"),
    (b"APMGR/6/APMGR_AP_OFFLINE: AP platform-ap-01 went offline. State changed to Idle.",
     "APMGR_AP_OFFLINE", "AP_OFFLINE", "IDLE"),
])
def test_projects_reported_apmgr_transition_without_inventing_integer_ap_identity(payload, event_type, kind, state):
    _old_payload, old_row, bound, _old_event, _digest, receipt = _evidence()
    digest = sha256(payload).hexdigest()
    row = (*old_row[:9], len(payload), digest, receipt, *old_row[12:])
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert (item["event_kind"], item["reported_event_type"]) == (kind, event_type)
    assert (item["ap_name"], item["ap_reported_state"]) == ("platform-ap-01", state)
    assert item["ap_device_id"] is None and item["ap_identity_state"] == "UNKNOWN"


def test_projects_malformed_apmgr_evidence_without_confirming_transition():
    payload = b"APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went offline. State changed to Idle."
    _old_payload, old_row, bound, _old_event, _digest, receipt = _evidence()
    digest = sha256(payload).hexdigest()
    row = (*old_row[:9], len(payload), digest, receipt, *old_row[12:])
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert item["event_kind"] is None
    assert item["evidence_state"] == "MALFORMED"
    assert item["ap_identity_state"] == "UNKNOWN"


@pytest.mark.parametrize(("payload", "kind", "peer", "previous", "old_missing"), [
    (b"WMESH/5/MESH_LINKDOWN: Mesh link on interface WLAN-MeshLink1 is down: "
     b"peer MAC = 0000-0000-0000, RSSI = 15, reason: Weak RSSI (local).",
     None, "0000-0000-0000", None, None),
    (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link "
     b"from 0200-0000-00a1_0000-0000-0000(15) to 0200-0000-00b1_0200-0000-0002(25): "
     b"peer quantity = 1, link quantity = 2, switch reason = 4.",
     None, "0200-0000-0002", "0000-0000-0000", False),
    (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link "
     b"from NA_0000-0000-0000(0) to 0200-0000-00b1_0000-0000-0000(25): "
     b"peer quantity = 1, link quantity = 2, switch reason = 4.",
     None, "0000-0000-0000", None, True),
    (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link "
     b"from NA_0000-0000-0000(0) to 0200-0000-00b1_0200-0000-0002(25): "
     b"peer quantity = 1, link quantity = 2, switch reason = 4.",
     "ACTIVE_LINK_SWITCH", "0200-0000-0002", None, True),
    (b"WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link "
     b"from 0200-0000-00a1_0200-0000-0001(15) to 0200-0000-00b1_0200-0000-0002(25): "
     b"peer quantity = 1, link quantity = 2, switch reason = 4.",
     "ACTIVE_LINK_SWITCH", "0200-0000-0002", "0200-0000-0001", False),
])
def test_unknown_peer_does_not_confirm_a_reported_transition(payload, kind, peer, previous, old_missing):
    _, fixture, bound, _, _, receipt = _evidence()
    digest = sha256(payload).hexdigest()
    row = (*fixture[:9], len(payload), digest, *fixture[11:])
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    assert event.state == "PARSED"
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert item["event_kind"] == kind
    assert item["evidence_state"] == ("PARTIAL" if kind is None else "PARSED")
    assert (item["peer_mac"], item["previous_peer_mac"], item["old_active_link_missing"]) == (peer, previous, old_missing)
    assert item["raw_sha256"] == digest and item["segment_receipt_sha256"] == receipt
    assert (item["source_id"], item["generation_id"], item["task_id"], item["task_session_id"]) == (41, 42, 31, 32)
    assert item["ap_device_id"] is None and item["previous_ap_device_id"] is None
