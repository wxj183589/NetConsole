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
