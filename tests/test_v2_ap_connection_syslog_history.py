"""Verify H3C AP state reports through the ordinary committed native Syslog routes."""

import base64
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import socket
import sqlite3

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_raw_pair as pair,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_segment as segment,
)
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_persistent_syslog_raw_run import runtime_syslog_test_receive_bounds
from test_v2_product_runtime_syslog import _port, _wait, enrolled, runtime_site_fixture  # noqa: F401


@pytest.mark.parametrize("rfc5424, stamps, device_times, old_times", [
    pytest.param(False, ("Dec 28 12:00:00", "Dec 28 12:00:01"), (None, None), None, id="rfc3164"),
    pytest.param(True, ("2026-12-28T12:00:00.000002+08:00", "2026-12-28T04:00:00.000001Z"),
                 ("2026-12-28T12:00:00.000002+08:00", "2026-12-28T04:00:00.000001+00:00"),
                 None,
                 id="rfc5424-out-of-order-device-clock"),
    pytest.param(True, ("2026-12-28T12:00:00+00:60", "2026-12-28T12:00:01+12:99"),
                 (None, None), None, id="rfc5424-invalid-offsets"),
    pytest.param(True, ("2026-12-28T12:00:00+00:60", "2026-12-28T12:00:01-12:99"),
                 (None, None), ("2026-12-28T12:00:00+01:00", "2026-12-28T12:00:01-13:39"),
                 id="rfc5424-old-normalized-invalid-offsets"),
])
def test_h3c_apmgr_log_state_reports_survive_native_capture_history_and_export(
    monkeypatch, tmp_path, enrolled, rfc5424, stamps, device_times, old_times,
):
    owned, leaf, _, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay, controls):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs:
        pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    owned.register_local_source(11, 22)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    url = "/api/v2/integer/syslog"
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    # H3C WX2800X/WSG1800X System Log Messages Reference, APMGR section (CHID=1079431).
    payloads = {}
    for (tag, message), stamp in zip((
        ("APMGR_LOG_ONLINE", "AP ap1 came online. State changed to Run."),
        ("APMGR_LOG_OFFLINE", "AP ap1 went offline. State changed to Idle."),
    ), stamps, strict=True):
        envelope = f"<190>1 {stamp} ac APMGR - - -" if rfc5424 else f"<190>{stamp} ac"
        payloads[tag] = f"{envelope} APMGR/6/{tag}: {message}".encode("ascii")
    with catalog.open_v2_persistent_catalog(owned.enrollment, session_token=token, launch_id=owned.launch_id,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        def status():
            return client.get(url + "/status", params=scope, headers=headers).json()

        saved = client.put(url + "/config", params=scope, headers=headers, json={
            **config.as_settings(), "expected_revision": status()["saved_listener"]["revision"],
        })
        assert saved.status_code == 200, saved.text
        opened = client.post(url + "/reopen", params=scope, headers=headers)
        assert opened.status_code == 200, opened.text
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind(("127.0.0.1", 0))
            for payload in payloads.values():
                udp.sendto(payload, (config.address, config.port))
            _wait(lambda: status()["storage"]["sealed_records"] == len(payloads))
        stopped = client.post(url + "/stop", params=scope, headers=headers)
        assert stopped.status_code == 200 and stopped.json()["confirmed_facts"] == len(payloads), stopped.text

    db_path = leaf / "history.sqlite3"
    saved = "SELECT reported_time_text,device_time_with_offset FROM syslog_facts ORDER BY sequence"
    with closing(sqlite3.connect(db_path)) as db, db:
        assert db.execute(saved).fetchall() == list(zip(stamps, device_times, strict=True))
        if old_times is not None:
            db.executemany("UPDATE syslog_facts SET device_time_with_offset=? WHERE sequence=?",
                           zip(old_times, (1, 2), strict=True))

    cold = ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    low, high = runtime_syslog_test_receive_bounds(leaf)
    selection = {"site_id": str(cold.enrollment.site_id), "requested_launch_id": cold.launch_id,
                 "device_id": "11", "address_id": "22", "role": "BACKUP"}
    query = selection | {"received_from_ns": str(low), "received_before_ns": str(high + 1)}
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    from_at = (epoch + timedelta(milliseconds=low // 1_000_000)).isoformat(timespec="milliseconds")
    before_at = (epoch + timedelta(milliseconds=high // 1_000_000 + 1)).isoformat(timespec="milliseconds")
    export_query = selection | {"from_at": from_at, "before_at": before_at, "format": "json"}
    export_path = "/api/v2/integer/history-index/wmesh-event-export"
    path = "/api/v2/integer/history-index/ap-connection-events"
    with catalog.open_v2_persistent_catalog(cold.enrollment, session_token=token, launch_id=cold.launch_id,
            runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment) as app, TestClient(app) as client:
        general = client.get(export_path, params=export_query | {"event_type": "SYSLOG_ALL"}, headers=headers)
        assert general.status_code == 200, general.text
        assert {base64.b64decode(row["original_payload_base64"]) for row in general.json()["items"]} == set(payloads.values())
        response = client.get(path, params=query, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["scanned_count"] == len(payloads) and not page["has_more"]
        assert [row["reported_event_type"] for row in page["items"]] == list(payloads)
        assert [row["reported_time_text"] for row in page["items"]] == list(stamps)
        assert [row["device_time_with_offset"] for row in page["items"]] == list(device_times)
        assert int(page["items"][0]["received_ns"]) < int(page["items"][1]["received_ns"])
        assert {row["source_ip"] for row in page["items"]} == {"127.0.0.1"}
        rows = {row["reported_event_type"]: row for row in page["items"]}
        assert set(rows) == set(payloads)
        for tag, kind, state in (("APMGR_LOG_ONLINE", "AP_ONLINE", "RUN"),
                                 ("APMGR_LOG_OFFLINE", "AP_OFFLINE", "IDLE")):
            row = rows[tag]
            assert (row["event_kind"], row["evidence_state"], row["ap_name"], row["ap_reported_state"]) == (kind, "PARSED", "ap1", state)
            assert row["ap_identity_state"] == "UNKNOWN" and row["ap_device_id"] is None
            assert row["raw_sha256"] == sha256(payloads[tag]).hexdigest()
            exact = query | {name: str(row[key]) for name, key in {
                "source_id": "source_id", "generation_id": "generation_id", "raw_task_id": "task_id",
                "raw_task_session_id": "task_session_id", "raw_session_id": "raw_session_id", "raw_stream_id": "raw_stream_id",
                "raw_sequence": "sequence", "raw_sha256": "raw_sha256", "segment_receipt_sha256": "segment_receipt_sha256",
            }.items()}
            readback = client.get(path, params=exact, headers=headers)
            assert readback.status_code == 200 and readback.content == payloads[tag]
        selected = client.get(export_path, params=export_query | {"event_type": "APMGR_ALL"}, headers=headers)
        assert selected.status_code == 200, selected.text
        assert {row["radio_event"]["event_type"]: base64.b64decode(row["original_payload_base64"])
                for row in selected.json()["items"]} == payloads
        assert [row["device_time_with_offset"] for row in selected.json()["items"]] == list(device_times)

        if old_times is not None:
            with closing(sqlite3.connect(db_path)) as db, db:
                assert db.execute(saved).fetchall() == list(zip(stamps, old_times, strict=True))
                db.execute("UPDATE syslog_facts SET device_time_with_offset=? WHERE sequence=1",
                           ("2026-12-28T12:00:00+02:00",))
            assert client.get(path, params=query, headers=headers).status_code == 503
