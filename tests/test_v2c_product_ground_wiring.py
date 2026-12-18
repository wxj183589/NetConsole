"""Real product app + existing Ground routes + isolated durable V2 behavior."""

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import CapturePorts, GroundV2Wiring, ReplayPorts
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    StreamKey,
    TargetRole,
    immutable_metadata_digest,
)
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

API = "/api/rail-transit/ground-unattended"


def uid(n):
    return str(UUID(int=n))


@pytest.mark.skipif(os.name != "posix", reason="product Raw slice is POSIX TEST only")
def test_real_product_modes_use_durable_scope_and_actual_parser(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    monkeypatch.delenv("NETCONSOLE_SITE_DATA_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_PROFILE", raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c03-product"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as temporary:
        root = Path(temporary).resolve()
        active = root / "active"
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
        stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
        sink = FileReceiptSink(root / "v2-capture", stream)
        fixture = b'{"resp":{"host":"192.0.2.11","seq":1,"rtt":2.5}}\r\n'
        calls = []

        def receive(selector, _timeout, _stop):
            calls.append(("read", selector))
            return Capture(fixture, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY)

        def confirm(response):
            receipt = sink.commit(response)
            shadow.record(ObservationEnvelope(
                response.key, receipt.raw, response.capture.format, "c03.test-fping", response.capture.role,
                immutable_metadata_digest({"selector": response.selector, "host_ns": str(response.host_received_ns)}),
            ))
            return receipt

        def parse(response):
            calls.append(("parse", response.selector))
            received = datetime.fromtimestamp(response.host_received_ns / 1e9, UTC).isoformat()
            return parse_fping_v5_json_line(response.capture.payload.decode("utf-8"), received, 100)

        def project(key, sample):
            shadow.fact(key, FactKind.STATE, uid(5), "c03.test-fping-v1",
                        {"sample_ok": sample.ok, "rtt_ms": sample.rtt_ms})
            shadow.rebuild_current()

        key = ObservationKey(stream, 1)
        wiring = GroundV2Wiring(
            DEFAULT_SITE, shadow.site, CollectionEngine(),
            capture=lambda: CapturePorts(stream, ("fixture_probe",), receive, confirm),
            replay=lambda: ReplayPorts(stream, lambda: (sink.replay(key),), parse, project),
        )
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        service = app.state.ground_unattended_application_service

        def legacy_worker(*_a, **_kw):
            pytest.fail("live legacy supervisor used from isolated Ground")

        monkeypatch.setattr(service.supervisor, "request", legacy_worker)
        monkeypatch.setattr(service.supervisor, "start", legacy_worker)
        monkeypatch.setattr(service.supervisor.heartbeat, "start", legacy_worker)
        with TestClient(app) as client:
            status = client.get(API + "/execution-modes")
            assert status.status_code == 200 and status.json()["site_id"] == DEFAULT_SITE
            assert {row["mode"]: row["available"] for row in status.json()["modes"]} == {
                "STANDARD": False, "COLLECT_ONLY": True, "OFFLINE_REPLAY": True,
            }
            assert client.post(API + "/start", json={"mode": "COLLECT_ONLY", "expected_site_id": "different"}).status_code == 409
            assert client.post(API + "/start").status_code == 409
            assert not calls

            collected = client.post(API + "/start", json={"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE})
            assert collected.status_code == 202 and collected.json()["state"] == "COMPLETED", collected.text
            assert calls == [("read", "fixture_probe")]
            assert sink.replay(key).received.capture.payload == fixture
            catalog = "/api/v2/sites/" + shadow.site + "/observations/" + "/".join(uid(n) for n in (2, 3, 4)) + "/1"
            stored = client.get(catalog)
            assert stored.status_code == 200 and stored.json()["byte_length"] == len(fixture)
            assert shadow.find_fact(key, FactKind.STATE, uid(5), "c03.test-fping-v1") is None

            for _ in range(2):
                offline = client.post(API + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
                assert offline.status_code == 202 and offline.json()["state"] == "COMPLETED", offline.text
            assert calls == [("read", "fixture_probe"), ("parse", "fixture_probe"), ("parse", "fixture_probe")]
            assert shadow.find_fact(key, FactKind.STATE, uid(5), "c03.test-fping-v1") == {
                "sample_ok": True, "rtt_ms": 2.5,
            }
            assert sink.replay(key).received.capture.payload == fixture
        assert wiring.ports("different") is None
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "standard")
        with pytest.raises(ValueError, match="disabled legacy"):
            create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
