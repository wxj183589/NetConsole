from hashlib import sha256

import pytest

from netconsole.application.rail_transit.v2_ap_connection_evidence import project_verified_syslog_ap_connection
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.services.local_network_services.v2_syslog_radio_event import SyslogRadioEvent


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
    event = SyslogRadioEvent("PARSED", "APMGR", event_type, ap_name="platform-ap-01", ap_reported_state=state)
    item = project_verified_syslog_ap_connection(
        site_id=8, row=row, event=event, origin="NATIVE_CAPTURE",
        original=(payload, (41, 42)), bound=bound, current_role="BACKUP",
    )
    assert item is not None
    assert (item["event_kind"], item["reported_event_type"]) == (kind, event_type)
    assert (item["ap_name"], item["ap_reported_state"]) == ("platform-ap-01", state)
    assert item["ap_device_id"] is None and item["ap_identity_state"] == "UNKNOWN"
