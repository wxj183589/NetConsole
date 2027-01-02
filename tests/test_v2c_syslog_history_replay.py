"""Actual C06 durable port and pure Syslog parser into isolated History only."""

from __future__ import annotations

import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID

import pytest

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import CollectionIssue, CollectionMode
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.ground_unattended.syslog_v2 import SyslogCaptureScope, SyslogV2Capture
from netconsole.services.v2_syslog_history_replay import PARSER, SyslogHistoryReplay, SyslogReplayPin
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

SITE = str(UUID(int=67))
WHEN = "2026-12-18T08:00:00.123+08:00"
RECEIVED_NS = 1780000000000000042


@pytest.fixture
def capture(monkeypatch):
    if os.name != "posix":
        pytest.skip("C06 POSIX TEST scope")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c11-syslog"
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir="/tmp") as work, TemporaryDirectory(dir=task) as run:
        root = Path(run)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        shadow = Shadow(root / "v2-shadow", SITE)
        shadow.create()
        stores = {}

        def commit(_scope, item):
            sink = FileReceiptSink(root / "v2-capture", item.key.stream)
            stores[item.key.stream] = sink
            return sink.commit(item)

        bindings = {}

        def write(payload, transport="TCP", ordinal=1, site_alias="test-site"):
            if site_alias not in bindings:
                cap = SyslogV2Capture(site_alias, SITE, commit, CollectionMode.COLLECT_ONLY)
                bindings[site_alias] = cap.bind(site_alias, "test-run", Path(work), "127.0.0.1")
            scope = SyslogCaptureScope(site_alias, "test-run", transport, "192.0.2.4", 5514, ordinal, WHEN)
            receipt = bindings[site_alias].commit(scope, ordinal, payload, RECEIVED_NS)
            # Fixture pins are derived from preexisting, independent input bytes,
            # not from the returned body or a digest loaded from the same store.
            pin = SyslogReplayPin(receipt.key, scope, sha256(payload).hexdigest(), len(payload), RECEIVED_NS)
            return stores[receipt.key.stream], shadow, pin

        yield write


def fact(shadow, pin):
    return shadow.find_fact(pin.observation, FactKind.SYSLOG_EVENT, pin.observation.stream.source_id, PARSER)


def test_c06_tcp_and_udp_remain_distinct_history_events_without_a_device_clock(capture):
    payload = b"<34>1 2026-02-11T05:42:31.125-03:00 claimed-host daemon 111 ID47 - fixture event\r\n\x00"
    tcp = capture(payload, "TCP")
    udp = capture(payload, "UDP")
    assert tcp[2].observation.stream.source_id != udp[2].observation.stream.source_id
    for sink, shadow, pin in (tcp, udp):
        replay = SyslogHistoryReplay(sink, shadow, pin)
        count, stats = replay.run()
        assert (count.dispatched, stats.parsed, stats.projected, stats.failures) == (1, 1, 1, 0)
        event = fact(shadow, pin)
        assert event["raw_sha256"] == sha256(payload).hexdigest()
        assert event["raw_byte_length"] == len(payload)
        assert event["transport"] == pin.scope.transport
        assert (event["format"], event["reported_hostname"], event["reported_app_name"]) == (
            "rfc5424", "claimed-host", "daemon",
        )
        assert (event["priority"], event["facility"], event["severity"]) == (34, 4, 2)
        assert event["message"] == "fixture event"
        assert event["reported_time_text"] == "2026-02-11T05:42:31.125-03:00"
        assert event["source_time"] is event["source_timezone"] is None
        assert event["excluded_terminal_bytes"] == 3 and "device_id" not in event
        assert event["host_received_ns"] == str(RECEIVED_NS)
        assert sink.replay(pin.observation).received.capture.payload == payload
        reopened = Shadow(shadow.root, SITE)
        _, duplicate = SyslogHistoryReplay(sink, reopened, pin).run()
        assert (duplicate.duplicates, duplicate.parsed, duplicate.projected) == (1, 0, 0)
        assert fact(reopened, pin) == event and replay.failure_receipts() == {}
        with pytest.raises(ValueError, match="not a device"):
            shadow.fact(pin.observation, FactKind.SYSLOG_EVENT, str(UUID(int=81)), PARSER, event)
        assert reopened.rebuild_current() == 0
        assert reopened.current(pin.observation, FactKind.SYSLOG_EVENT, pin.observation.stream.source_id, PARSER) is None


def test_missing_priority_rfc3164_date_and_unstructured_hostname_stay_unconfirmed(capture):
    sink, shadow, pin = capture(b"Mar  7 01:23:45 fake-name worker: observed", "UDP", 1)
    assert SyslogHistoryReplay(sink, shadow, pin).run()[1].projected == 1
    event = fact(shadow, pin)
    assert event["format"] == "rfc3164"
    assert event["priority"] is event["facility"] is event["severity"] is None
    assert event["reported_time_text"] == "Mar  7 01:23:45"
    assert event["source_time"] is event["source_timezone"] is None
    sink, shadow, pin = capture(b"first-token is text not a hostname", "UDP", 2)
    assert SyslogHistoryReplay(sink, shadow, pin).run()[1].projected == 1
    event = fact(shadow, pin)
    assert event["reported_hostname"] is event["reported_time_text"] is None
    assert event["message"] == "first-token is text not a hostname"
    sink, shadow, pin = capture(b"<13>1 - - - - - - No clock available", "TCP", 3)
    assert SyslogHistoryReplay(sink, shadow, pin).run()[1].projected == 1
    event = fact(shadow, pin)
    assert event["reported_app_name"] is event["reported_hostname"] is event["reported_time_text"] is None


@pytest.mark.parametrize("payload", [
    b"\xff\x00\r\n", b"\r\n\x00", b"<191>" + b"x"*2049,
    b"<13>1 - host app - - - " + b"a"*1501, b"<192> invalid priority",
])
def test_failed_parse_is_durable_idempotent_and_preserves_source_bytes(capture, payload):
    sink, shadow, pin = capture(payload)
    first = SyslogHistoryReplay(sink, shadow, pin)
    _, stats = first.run()
    assert (stats.last_failure, stats.projected) == ("PARSE_FAILED", 0)
    before = first.failure_receipts()
    assert set(before) == {"PARSE_FAILED"}
    assert fact(shadow, pin) is None
    assert shadow.locate(pin.observation)[0] == sha256(payload).hexdigest()
    reopened = Shadow(shadow.root, SITE)
    service = SyslogHistoryReplay(sink, reopened, pin)
    assert service.failure_receipts() == before
    assert service.run()[1].last_failure == "PARSE_FAILED"
    assert service.failure_receipts() == before
    assert sink.replay(pin.observation).received.capture.payload == payload


def test_wrong_transport_origin_digest_and_clock_do_not_create_catalog_or_parse_failure(capture):
    sink, shadow, pin = capture(b"<13>ok")
    with pytest.raises(ValueError, match="C06 stream"):
        replace(pin, scope=replace(pin.scope, transport="UDP"))
    with pytest.raises(ValueError, match="C06 stream"):
        replace(pin, scope=replace(pin.scope, peer_port=999))
    with pytest.raises(ValueError, match="C06 stream"):
        replace(pin, scope=replace(pin.scope, run_id="other-capture"))
    for wrong in (replace(pin, expected_sha256="0" * 64),
                  replace(pin, expected_length=pin.expected_length + 1),
                  replace(pin, host_received_ns=RECEIVED_NS + 1)):
        with pytest.raises(ValueError, match="receipt pin mismatch"):
            SyslogHistoryReplay(sink, shadow, wrong).run()
    assert shadow.locate(pin.observation) is None
    assert SyslogHistoryReplay(sink, shadow, pin).failure_receipts() == {}
    stopped = Event()
    stopped.set()
    progress, stats = SyslogHistoryReplay(sink, shadow, pin).run(stop=stopped)
    assert progress.last_issue is CollectionIssue.CANCELLED and stats.projected == 0
    assert shadow.locate(pin.observation) is None


def test_failed_history_commit_retains_receipt_and_can_retry(capture, monkeypatch):
    sink, shadow, pin = capture(b"<13>text")
    service = SyslogHistoryReplay(sink, shadow, pin)

    def fail(*_args, **_kwargs):
        raise OSError("synthetic history write failure")

    with monkeypatch.context() as patch:
        patch.setattr(Shadow, "fact", fail)
        assert service.run()[1].last_failure == "PROJECT_FAILED"
    assert set(service.failure_receipts()) == {"PROJECT_FAILED"}
    assert fact(shadow, pin) is None
    assert service.run()[1].projected == 1
    assert fact(shadow, pin)["message"] == "text"
    assert set(service.failure_receipts()) == {"PROJECT_FAILED"}


@pytest.mark.parametrize("fault, expected_issue", [
    (None, None),
    ("ledger", "ANALYSIS_LEDGER_FAILED"),
    ("failure-receipt", "FAILURE_RECEIPT_FAILED"),
])
def test_profile_runs_through_real_ground_product_offline_action(capture, monkeypatch, fault, expected_issue):
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.site_identity import DEFAULT_SITE
    from netconsole.core.v2_collection_engine import CollectionEngine
    from netconsole.core.v2_identity_contract import CaptureFormat

    payload = b"<34>1 2026-02-11T05:42:31.125-03:00 claimed-host daemon 111 ID47 - api fixture event\r\n"
    sink, shadow, pin = capture(payload, site_alias=DEFAULT_SITE)
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    monkeypatch.delenv("NETCONSOLE_SITE_DATA_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_PROFILE", raising=False)

    def unavailable_transport():
        pytest.fail("offline Syslog must not acquire live data")

    target = SyslogHistoryReplay(sink, shadow, pin)
    with pytest.raises(ValueError, match="site pins"):
        GroundV2Wiring("wrong-site", shadow.site, CollectionEngine(), syslog_replay=target)
    wiring = GroundV2Wiring(DEFAULT_SITE, shadow.site, CollectionEngine(), capture=unavailable_transport,
                            syslog_replay=target)
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=shadow.root.parent / "active"),
                     ground_v2_wiring=wiring)
    with TestClient(app) as client:
        if fault is not None:
            def fail(*_args, **_kwargs):
                raise OSError("synthetic isolated storage failure")

            with monkeypatch.context() as patch:
                if fault == "ledger":
                    patch.setattr(Shadow, "find_fact", fail)
                else:
                    patch.setattr(Shadow, "fact", fail)
                    patch.setattr(Shadow, "record_parser_failure", fail)
                response = client.post("/api/rail-transit/ground-unattended/start",
                                       json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
            assert response.status_code == 202 and response.json()["state"] == "ERROR", response.text
            progress = response.json()["progress"]
            assert progress["last_issue"] == expected_issue
            assert (progress["persisted"], progress["projected"], progress["failed"]) == (1, 0, 1)
            assert sink.replay(pin.observation).received.capture.payload == payload
            assert fact(shadow, pin) is None
            assert set(target.failure_receipts()) == ({"LEDGER_FAILED"} if fault == "ledger" else set())
        # Remove the outage: replay succeeds exactly once against the same pinned Raw.
        for projected in (1, 0):
            response = client.post("/api/rail-transit/ground-unattended/start",
                                   json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
            assert response.status_code == 202, response.text
            assert response.json()["state"] == "COMPLETED" and response.json()["progress"]["projected"] == projected
    assert sink.replay(pin.observation).received.capture.format is CaptureFormat.SYSLOG_APPLICATION_BYTES
    event = fact(shadow, pin)
    assert event["message"] == "api fixture event"
    assert event["source_time"] is None and "device_id" not in event
    assert shadow.rebuild_current() == 0


def test_d04_existing_history_http_reads_only_materialized_syslog_with_exact_times(capture, monkeypatch):
    import json
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.site_identity import DEFAULT_SITE
    from netconsole.core.v2_collection_engine import CollectionEngine
    from netconsole.services import v2_syslog_history_replay as replay_module
    from netconsole.services.ground_unattended.history_query import GroundHistoryQueryService

    payload = b"<34>1 2026-02-11T05:42:31.125-03:00 claimed-host daemon 111 ID47 - d04 synthetic event\r\n\x00"
    sink, shadow, pin = capture(payload, site_alias=DEFAULT_SITE)
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    for name in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)

    def forbidden(*_args, **_kwargs):
        pytest.fail("History GET must not replay, parse, write, or fall back to legacy on a V2 request")

    wiring = GroundV2Wiring(
        DEFAULT_SITE, shadow.site, CollectionEngine(),
        syslog_replay=SyslogHistoryReplay(sink, shadow, pin), capture=forbidden,
    )
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=shadow.root.parent / "active"),
                     ground_v2_wiring=wiring)
    base = "/api/rail-transit/ground-unattended"
    query = {"projection": "v2_syslog", "data_type": "syslog_parsed", "expected_site_id": DEFAULT_SITE}

    with TestClient(app) as client:
        def get(**params):
            return client.get(base + "/history", params={**query, **params})

        availability = client.get(base + "/execution-modes")
        assert availability.status_code == 200
        assert availability.json()["site_id"] == DEFAULT_SITE
        assert availability.json()["v2_syslog_history_available"] is True
        for write_gate in ("1", ""):
            with monkeypatch.context() as off:
                off.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", write_gate)
                unavailable = client.get(base + "/execution-modes")
                assert unavailable.status_code == 200
                assert "v2_syslog_history_available" not in unavailable.json()
                assert get().status_code == 409

        baseline = client.get(base + "/history", params={"data_type": "syslog_parsed"}).json()
        assert baseline["items"] == []
        assert get().status_code == 409  # Raw exists; no projection yet.
        response = client.post(base + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
        assert response.status_code == 202 and response.json()["progress"]["projected"] == 1, response.text

        raw_path = sink.stream_root / "1.raw"
        sidecar = sink.stream_root / "1.json"
        files = [raw_path, sidecar, *shadow.root.glob("*.sqlite")]
        before = {p: sha256(p.read_bytes()).hexdigest() for p in files}

        with monkeypatch.context() as no_mutation:
            for cls, name in (
                (SyslogHistoryReplay, "run"), (FileReceiptSink, "commit"), (FileReceiptSink, "replay"),
                (FileReceiptSink, "_validated"), (Shadow, "record"), (Shadow, "fact"),
                (Shadow, "record_parser_failure"), (replay_module, "_payload_fields"),
                (GroundHistoryQueryService, "query"),
            ):
                no_mutation.setattr(cls, name, forbidden)

            expected_ts = datetime.fromtimestamp(RECEIVED_NS // 10**9, UTC).strftime("%Y-%m-%dT%H:%M:%S")
            expected_ts += ".000000042Z"
            reply = get()
            assert reply.status_code == 200, reply.text
            page = reply.json()
            assert page["total_exact"] and page["total"] == 1 and not page["has_more"] and not page["next_cursor"]
            [item] = page["items"]
            assert item["ts"] == expected_ts and item["status"] == "OBSERVED" and item["event_type"] == "SYSLOG_MESSAGE"
            assert item["run_id"] == pin.scope.run_id and item["summary"] == "d04 synthetic event"
            assert item["mr_id"] == item["train_id"] == item["mr_role"] == ""
            detail = item["details"]
            assert detail["site_uuid"] == SITE and detail["source_id"] == pin.observation.stream.source_id
            assert detail["raw_sha256"] == sha256(payload).hexdigest() and detail["raw_byte_length"] == len(payload)
            assert detail["capture_format"] == "syslog_application_bytes"
            assert detail["transport"] == "TCP" and detail["peer_receive_sequence"] == 1
            assert detail["capture_receive_time"] == WHEN and detail["host_received_ns"] == str(RECEIVED_NS)
            assert detail["reported_time_text"] == "2026-02-11T05:42:31.125-03:00"
            assert detail["reported_hostname"] == "claimed-host" and detail["reported_app_name"] == "daemon"
            assert (detail["priority"], detail["facility"], detail["severity"]) == (34, 4, 2)
            assert detail["source_time"] is detail["source_timezone"] is detail["device_id"] is None
            assert detail["device_state"] == "UNKNOWN" and detail["gap_state"] == "UNASSESSED"

            assert get(start_at=expected_ts, end_at=expected_ts).json()["total"] == 1
            assert get(start_at=expected_ts.replace("042Z", "043Z")).json()["items"] == []
            assert get(end_at=expected_ts.replace("042Z", "041Z")).json()["items"] == []
            assert get(end_at=expected_ts.replace("Z", "+00:00")).json()["total"] == 1
            assert get(page=2).json()["items"] == [] and get(page=2).json()["total"] == 1
            assert get(include_total="false").json()["total_exact"] is False

            for bad in (
                {"data_type": "timeline"}, {"mr_id": "claimed-host"}, {"event_type": "OFFLINE"},
                {"start_at": expected_ts[:-1]}, {"start_at": expected_ts.replace("Z", "-00:00")},
                {"start_at": expected_ts, "end_at": expected_ts.replace("042Z", "041Z")},
                {"cursor": "old-cursor"}, {"expected_site_id": ""}, {"source": "/tmp/not-a-source"},
            ):
                assert get(**bad).status_code == 422
            assert client.get(base + "/history", params=list(query.items()) + [("projection", "legacy")]).status_code == 422
            assert get(projection="unknown").status_code == 422
            assert get(expected_site_id="another-site").status_code == 409
            assert get(run_id="another-run").status_code == 409
            assert {p: sha256(p.read_bytes()).hexdigest() for p in files} == before

            for path in (raw_path, sidecar):
                original = path.read_bytes()
                path.unlink()
                assert get().status_code == 409
                # A missing half was not recreated and never counted as a gap.
                assert not path.exists()
                path.write_bytes(original)
            expected_meta = sidecar.read_bytes()
            replacement = b"X" + payload[1:]
            raw_path.write_bytes(replacement)
            assert get().status_code == 409
            changed = json.loads(expected_meta)
            changed["raw"]["sha256"] = sha256(replacement).hexdigest()
            sidecar.write_bytes(json.dumps(changed, sort_keys=True, separators=(",", ":")).encode())
            assert get().status_code == 409  # Self-consistent replacement cannot match the independent sender SHA.
            raw_path.write_bytes(payload)
            sidecar.write_bytes(expected_meta)
            alternate = raw_path.with_suffix(".alternate")
            alternate.write_bytes(payload)
            raw_path.unlink()
            raw_path.symlink_to(alternate)
            assert get().status_code == 409 and raw_path.is_symlink()
            raw_path.unlink()
            raw_path.write_bytes(payload)
            alternate.unlink()
            mutated = json.loads(expected_meta)
            mutated["host_received_ns"] += 1
            sidecar.write_bytes(json.dumps(mutated, sort_keys=True, separators=(",", ":")).encode())
            assert get().status_code == 409
            sidecar.write_bytes(expected_meta)
            with monkeypatch.context() as corrupt:
                real_find = Shadow.find_fact

                def changed_fact(*args, **kwargs):
                    return {**real_find(*args, **kwargs), "message": "unverified replacement"}

                corrupt.setattr(Shadow, "find_fact", changed_fact)
                assert get().status_code == 409
            assert get().status_code == 200

        # Removing the explicit opt-in does not require a migration or side effect.
        assert client.get(base + "/history", params={"data_type": "syslog_parsed"}).json() == baseline
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        assert get().status_code == 409


def test_default_product_does_not_advertise_or_select_pinned_syslog(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.site_identity import DEFAULT_SITE

    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    for name in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_V2_REPOSITORY_ROOT",
                 "NETCONSOLE_V2_SITE_UUID", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=tmp_path))
    base = "/api/rail-transit/ground-unattended"
    with TestClient(app) as client:
        modes = client.get(base + "/execution-modes")
        assert modes.status_code == 200
        assert "v2_syslog_history_available" not in modes.json()
        assert client.get(base + "/history", params={
            "expected_site_id": DEFAULT_SITE, "projection": "v2_syslog", "data_type": "syslog_parsed",
        }).status_code == 409
        assert client.get(base + "/history", params={"data_type": "syslog_parsed"}).status_code == 200
