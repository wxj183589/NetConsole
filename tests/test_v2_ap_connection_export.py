import base64
from contextlib import contextmanager
from hashlib import sha256
import json

from netconsole.backend import v2_wmesh_event_export as export
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event


def test_ap_connection_export_keeps_only_apmgr_events_and_verified_payload(monkeypatch):
    payload = b"<189>Dec 24 08:00:00 host APMGR/6/APMGR_AP_ONLINE: AP platform-ap-01 went online. State changed to Run."
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    received_ns = 1_798_099_200_000_000_000
    row = (3, 4, 5, 6, 7, "UDP", "192.0.2.5", 514, received_ns, len(payload),
           sha256(payload).hexdigest(), "b" * 64, "PARSED", "H3C", 6, payload.decode(),
           "Dec 24 08:00:00", None, 11, 22, "MAPPED")

    class Site:
        site_id = 19

        @staticmethod
        def active():
            return True

    class Runtime:
        @contextmanager
        def hold_site(self, *, exclusive):
            assert exclusive is True
            yield Site(), object(), None

    monkeypatch.setattr(export, "_require_enrolled_history_target", lambda *_args: None)
    monkeypatch.setattr(export, "read_held_enrolled_syslog_page",
                        lambda *_args, **_kwargs: ([row], False, ["NATIVE_CAPTURE"], [event], [(payload, (1, 2))]))

    spool = export.build_wmesh_event_export(Runtime(), device_id=11, address_id=22, role="BACKUP",
        from_at="2026-12-24T00:00:00.000Z", before_at="2026-12-25T00:00:00.000Z", event_type="APMGR_ALL")
    try:
        document = json.loads(spool.read())
    finally:
        spool.close()

    assert document["model"] == "netconsole-v2-ap-connection-history"
    assert document["current_catalog_role"] == "BACKUP"
    assert document["summary"] == {"scanned_committed_rows": 1, "matched_rows": 1, "complete_selected_committed_range": True}
    assert document["items"][0]["radio_event"]["event_type"] == "APMGR_AP_ONLINE"
    assert document["items"][0]["radio_event"]["ap_name"] == "platform-ap-01"
    assert base64.b64decode(document["items"][0]["original_payload_base64"]) == payload
    assert document["items"][0]["raw_sha256"] == sha256(payload).hexdigest()
