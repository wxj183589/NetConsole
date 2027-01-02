"""Real product app + existing Ground routes + isolated durable V2 behavior."""

import os
import tempfile
from datetime import UTC, datetime
from hashlib import sha256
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
from netconsole.core.v2_collection_engine import Capture, CollectionEngine, Received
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
from netconsole.storage.v2_sealed_transfer import SealedTransferPin, verify_sealed_transfer

API = "/api/rail-transit/ground-unattended"


def uid(n):
    return str(UUID(int=n))


@pytest.mark.parametrize("case", ["wrong_site", "module_disabled"])
def test_product_rejects_ground_wiring_that_cannot_bind(monkeypatch, case):
    from netconsole.core.feature_flags import FeatureGate

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c03-wiring-eligibility"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as temporary:
        root = Path(temporary).resolve()
        active = root / "active"
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
        if case == "module_disabled":
            original_is_enabled = FeatureGate.is_enabled

            def disable_ground(self, feature):
                return False if feature == "module.ground_unattended" else original_is_enabled(self, feature)

            monkeypatch.setattr(FeatureGate, "is_enabled", disable_ground)
        alias = "other-isolated-fixture" if case == "wrong_site" else DEFAULT_SITE
        def deny_capture():
            pytest.fail("Invalid application wiring must not invoke capture")

        wiring = GroundV2Wiring(alias, shadow.site, CollectionEngine(), capture=deny_capture)
        message = "matching active site" if case == "wrong_site" else "enabled Ground module"
        with pytest.raises(ValueError, match=message):
            create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        assert not tuple(active.glob("sites/*/db/devices.db")), "rejected wiring initialized the active device store"


@pytest.mark.skipif(os.name != "posix", reason="product Raw slice is POSIX TEST only")
@pytest.mark.parametrize("transfer_case", ["export", "write_failure", "pressure_after_seal", "cancel_at_seal", "old_receipt"])
def test_real_product_modes_use_durable_scope_and_actual_parser(monkeypatch, transfer_case):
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
        transfer = root / "v2-transfer" / "ground-fixture.zip"
        transfer.parent.mkdir(mode=0o700)
        if transfer_case == "write_failure":
            def unavailable_export(*_args):
                raise OSError("simulated archive publication failure")

            monkeypatch.setattr("netconsole.application.rail_transit.v2_ground_wiring.export_sealed_transfer",
                                unavailable_export)
        fixture = b'{"resp":{"host":"192.0.2.11","seq":1,"rtt":2.5}}\r\n'
        calls = []
        stops = []
        probe = None
        if transfer_case in {"pressure_after_seal", "cancel_at_seal"}:
            from threading import Event

            from netconsole.services.v2_collection_resource_probe import IsolatedResourceProbe, PipelineSignals
            pressure = Event()
            probe = IsolatedResourceProbe(sink.root, signals=lambda: PipelineSignals(write_failed=pressure.is_set()))
            seal_original = FileReceiptSink.seal

            def seal_then_interrupt(*args, **kwargs):
                seal = seal_original(*args, **kwargs)
                if transfer_case == "cancel_at_seal":
                    stops[0].set()
                else:
                    pressure.set()
                return seal

            monkeypatch.setattr(FileReceiptSink, "seal", seal_then_interrupt)

        def receive(selector, _timeout, stop):
            calls.append(("read", selector))
            stops.append(stop)
            return Capture(fixture, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY)

        def confirm(response):
            if transfer_case == "old_receipt":
                # Simulate a callback returning an earlier, otherwise byte-identical observation.
                return sink.commit(Received(response.key, response.selector, response.attempt, response.capture, 7))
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
            capture=lambda: CapturePorts(stream, ("fixture_probe",), receive, confirm, segment=sink,
                                         transfer_destination=transfer),
            replay=lambda: ReplayPorts(stream, lambda: (sink.replay(key),), parse, project),
            resource_probe=probe,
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
            assert collected.status_code == 202
            assert collected.json()["state"] == ("COMPLETED" if transfer_case == "export" else "ERROR"), collected.text
            stage = collected.json()["progress"]
            if transfer_case == "old_receipt":
                assert (stage["received"], stage["persisted"], stage["last_issue"]) == (
                    1, 0, "DURABILITY_UNCONFIRMED",
                )
                assert (stage["raw_segment_state"], stage["raw_transfer_state"]) == ("NOT_SEALED", "NOT_EXPORTED")
                with pytest.raises(FileNotFoundError):
                    sink.verify_seal()
                assert sink.replay(key).received.host_received_ns == 7
                assert not transfer.exists()
                return
            assert stage["raw_segment_state"] == "SEALED"
            transfer_status, expected_issue = {
                "export": ("EXPORTED", None),
                "write_failure": ("EXPORT_UNCONFIRMED", "EXPORT_UNCONFIRMED"),
                "pressure_after_seal": ("NOT_EXPORTED", "RESOURCE_STOP"),
                "cancel_at_seal": ("NOT_EXPORTED", "CANCELLED"),
            }[transfer_case]
            assert (stage["raw_transfer_state"], stage["last_issue"]) == (transfer_status, expected_issue)
            seal = sink.verify_seal()
            assert seal.confirmed_count == 1
            if transfer_case != "export":
                assert not transfer.exists()
                if transfer_case == "pressure_after_seal":
                    pressure.clear()
            else:
                pin = SealedTransferPin(stream, seal.ordered_receipts_sha256, sha256(transfer.read_bytes()).hexdigest())
                assert verify_sealed_transfer(transfer, expected=pin).seal == seal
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


@pytest.mark.skipif(os.name != "posix", reason="product Raw slice is POSIX TEST only")
def test_product_offline_optical_readback_and_repeat_never_invoke_capture(monkeypatch):
    from netconsole.adapters.trackside_switch import H3CTracksideSwitchAdapter
    from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding
    from netconsole.models.device import Device
    from netconsole.services.h3c_command_journal import IsolatedH3CJournal
    from netconsole.services.v2_h3c_optical_replay import PARSER, H3COpticalReplay, OpticalReplayPin

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    monkeypatch.delenv("NETCONSOLE_SITE_DATA_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_PROFILE", raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c11-optical-product"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as temporary, tempfile.TemporaryDirectory(prefix="nc-optical-", dir="/tmp") as raw:
        root = Path(temporary).resolve()
        active = root / "active"
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
        stream = StreamKey(*(uid(i) for i in (1, 2, 3, 4)))
        binding = LocalDeviceBinding(uid(6), 12, DeviceKey(uid(1), uid(5)), uid(7), "switch")
        shadow.register_binding(binding)
        journal = IsolatedH3CJournal(Path(raw).resolve())
        channel_text = ("GigabitEthernet1/0/1 transceiver diagnostic information:\r\n"
                        "RX Power: -3.25 dBm\r\nTX Power: 0.01 dBm\r\n")

        class CaptureFixture:
            def send_command_timing(self, command, **_kw):
                return channel_text if command == "display transceiver diagnosis interface" else ""

        session = "pin-optical-session"
        H3CTracksideSwitchAdapter(
            Device(device_uuid=binding.device.device_id, name="fixture", device_vendor="H3C", device_type="SW")
        ).collect(CaptureFixture(), response_sink=journal.bind(DEFAULT_SITE, session, binding.device.device_id))
        pin = OpticalReplayPin(DEFAULT_SITE, session, binding, stream,
                               "GigabitEthernet1/0/1", uid(10), sha256(channel_text.encode()).hexdigest())

        def no_capture():
            pytest.fail("offline replay must not request any live capability")

        wiring = GroundV2Wiring(DEFAULT_SITE, shadow.site, CollectionEngine(), capture=no_capture,
                                optical_replay=H3COpticalReplay(journal, shadow, pin))
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        with TestClient(app) as client:
            for projected in (1, 0):
                response = client.post(API + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
                assert response.status_code == 202 and response.json()["state"] == "COMPLETED", response.text
                progress = response.json()["progress"]
                assert (progress["received"], progress["persisted"], progress["projected"],
                        progress["duplicate_raw_receipts"]) == (1, 1, projected, 0)
        fact = shadow.find_fact(ObservationKey(stream, 3), FactKind.OPTICAL, uid(10), PARSER)
        assert fact["rx_power"] == "-3.25 dBm" and fact["raw_sha256"] == pin.expected_sha256


@pytest.mark.skipif(os.name != "posix", reason="product managed runs and disk probe are POSIX TEST")
@pytest.mark.parametrize("seal_fault", [None, "before-publication", "after-publication"])
def test_managed_ground_stop_distinguishes_seal_failure_from_raw_loss(monkeypatch, seal_fault):
    from threading import Event
    from time import monotonic, sleep

    from netconsole.core.v2_collection_engine import CollectionMode
    from netconsole.core.v2_collection_resources import ResourceBudget
    from netconsole.services.v2_collection_resource_probe import IsolatedResourceProbe, PipelineSignals
    from netconsole.services.v2_ground_run_registry import GroundRunRegistry, GroundTerminalRunReader
    from netconsole.storage import v2_generation_seal

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    monkeypatch.delenv("NETCONSOLE_SITE_DATA_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_PROFILE", raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c13-managed-ground"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as temporary:
        root = Path(temporary).resolve()
        active = root / "active"
        active.mkdir()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
        stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
        raw = root / "v2-capture"
        receipt_store = FileReceiptSink(raw, stream)
        raw_payload = b"already received; drain before stopping\n"
        publish_seal = v2_generation_seal.atomic_write_bytes
        if seal_fault:
            def fail_seal_publication(path, contents):
                if seal_fault == "after-publication":
                    publish_seal(path, contents)
                raise OSError("synthetic failure at generation seal publication")

            monkeypatch.setattr(v2_generation_seal, "atomic_write_bytes", fail_seal_publication)
        transfer = root / "v2-transfer" / "incomplete.zip"
        transfer.parent.mkdir(mode=0o700)
        run_root = root / "v2-run-registry"
        run_root.mkdir(mode=0o700)
        runs = GroundRunRegistry(run_root, active_data_root=active)
        entered, write_failed, confirming, release_write = Event(), Event(), Event(), Event()
        probe = IsolatedResourceProbe(raw, signals=lambda: PipelineSignals(write_failed=write_failed.is_set()))
        acquired = []

        def receive(selector, _timeout, stop):
            acquired.append(selector)
            entered.set()
            assert stop.wait(4)
            return Capture(raw_payload, CaptureFormat.PROCESS_OUTPUT_BYTES,
                           TargetRole.PRIMARY)

        def confirm(received):
            confirming.set()
            assert release_write.wait(4)
            return receipt_store.commit(received)

        wiring = GroundV2Wiring(
            DEFAULT_SITE, shadow.site, CollectionEngine(),
            capture=lambda: CapturePorts(stream, ("first", "second"), receive, confirm, segment=receipt_store,
                                         transfer_destination=transfer),
            runs=runs, resource_probe=probe,
            budget=ResourceBudget(disk_reserve_bytes=1, disk_soft_bytes=2),
        )
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        payload = {"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE}

        def result(client, run_id):
            url = API + "/execution-runs/" + run_id
            deadline = monotonic() + 4
            while monotonic() < deadline:
                response = client.get(url, params=payload)
                assert response.status_code == 200, response.text
                if response.json()["state"] in ("COMPLETED", "FAILED", "CANCELLED"):
                    return response.json()
                sleep(0.01)
            pytest.fail("isolated managed run did not terminate")

        with TestClient(app) as client:
            caps = client.get(API + "/execution-modes").json()
            assert caps["can_resources"] is True
            collect = next(row for row in caps["modes"] if row["mode"] == "COLLECT_ONLY")
            resource_url = API + "/execution-resources"
            stats = client.get(resource_url, params={"expected_site_id": DEFAULT_SITE})
            assert stats.status_code == 200, stats.text
            assert stats.json()["disk_free_bytes"] > 0 and stats.json()["sqlite_lock_wait_ms"] is None
            assert client.get(resource_url, params={"expected_site_id": "different"}).status_code == 409
            assert collect["can_status"] and collect["can_stop"]
            started = client.post(API + "/start", json=payload)
            assert started.status_code == 202 and entered.wait(4), started.text
            run_id = started.json()["run_id"]
            stopped = client.post(API + "/execution-runs/" + run_id + "/stop", json=payload)
            assert stopped.status_code == 200 and stopped.json()["state"] == "STOP_REQUESTED"
            try:
                assert confirming.wait(4)
                in_flight = client.get(API + "/execution-runs/" + run_id, params=payload)
                p = in_flight.json()["progress"]
                assert in_flight.json()["state"] == "STOP_REQUESTED"
                assert p["received"] == 1 and p["persisted"] == 0
            finally:
                release_write.set()
            ended = result(client, run_id)
            assert ended["state"] == ("FAILED" if seal_fault else "CANCELLED")
            progress = ended["progress"]
            assert (progress["received"], progress["persisted"], progress["projected"]) == (1, 1, 0)
            assert progress["last_issue"] == ("SEAL_FAILED" if seal_fault else "CANCELLED")
            assert progress["raw_segment_state"] == ("SEAL_FAILED" if seal_fault else "SEALED_PARTIAL")
            assert progress["raw_transfer_state"] == "NOT_EXPORTED" and not transfer.exists()
            key = ObservationKey(stream, 1)
            receipt = receipt_store.inspect_receipt(key, max_bytes=1024)
            assert receipt.received.capture.payload == raw_payload
            assert receipt.receipt.raw.sha256 == sha256(raw_payload).hexdigest()
            if seal_fault == "before-publication":
                with pytest.raises(FileNotFoundError):
                    receipt_store.verify_seal()
            else:
                assert receipt_store.verify_seal().confirmed_count == 1
            if seal_fault is None:
                write_failed.set()
                second = client.post(API + "/start", json=payload)
                assert second.status_code == 202
                held = result(client, second.json()["run_id"])
                assert held["state"] == "FAILED" and held["progress"]["last_issue"] == "RESOURCE_STOP"
                assert held["progress"]["received"] == 0 and acquired == ["first"]
                assert held["progress"]["raw_segment_state"] == "NOT_SEALED"
                relocated = raw.with_name("temporarily-unavailable-raw")
                raw.rename(relocated)
                try:
                    failed_sample = client.get(resource_url, params={"expected_site_id": DEFAULT_SITE})
                    assert failed_sample.status_code == 503 and str(raw) not in failed_sample.text
                finally:
                    relocated.rename(raw)
            pin = runs.pin_terminal(shadow.site, DEFAULT_SITE, CollectionMode.COLLECT_ONLY, run_id)

        ledger_before = (run_root / "runs.json").read_bytes()
        restarted = create_app(
            RuntimeMode.TEST, paths=PathResolver(data_root=active),
            ground_v2_terminal_reader=GroundTerminalRunReader(run_root, active, pin),
        )
        with TestClient(restarted) as client:
            recovered = client.get(API + "/execution-runs/" + run_id, params=payload)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json() == ended
        assert (run_root / "runs.json").read_bytes() == ledger_before


@pytest.mark.skipif(os.name != "posix", reason="product Raw slice is POSIX TEST only")
@pytest.mark.parametrize("failure", [None, "parser", "sink"])
def test_product_isolated_standard_strict_body_receipts_before_real_parser_and_projection(monkeypatch, failure):
    from threading import get_ident

    from netconsole.application.rail_transit.v2_ground_wiring import StandardPorts
    from netconsole.core.v2_projection_dispatch import Ticket

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for stale in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(stale, raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c03-standard"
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
        samples = (
            ("synthetic_reply", Capture(b'{"resp":{"host":"192.0.2.9","seq":1,"rtt":2.5}}\r\n',
                                        CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY)),
            ("synthetic_second", Capture(
                b"unrecognized data\r\n" if failure == "parser"
                else b'{"resp":{"host":"192.0.2.9","seq":2,"rtt":3.5}}\r\n',
                CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY,
            )),
        )
        parsed_on, factory_threads, failures = [], [], []

        def parse(item):
            assert sink.replay(item.key).received == item
            parsed_on.append(get_ident())
            collected = datetime.fromtimestamp(item.host_received_ns / 1e9, UTC).isoformat()
            sample = parse_fping_v5_json_line(item.capture.payload.decode("utf-8"), collected, 100)
            if sample is None:
                raise ValueError("no recognized synthetic fping JSON")
            return sample

        def project(ticket: Ticket, sample):
            assert ticket.version == "v1" and ticket.parser == "fixture.fping"
            item = sink.replay(ticket.observation).received
            shadow.record(ObservationEnvelope(
                ticket.observation, ticket.raw, item.capture.format, "c03.standard-synthetic",
                item.capture.role, immutable_metadata_digest({"selector": item.selector}),
            ))
            shadow.fact(ticket.observation, FactKind.STATE, uid(5), "fixture.fping.v1",
                        {"sample_ok": sample.ok, "rtt_ms": sample.rtt_ms})

        def fixture_ports():
            factory_threads.append(get_ident())
            return StandardPorts(
                sink, samples, "fixture.fping", "v1", parse,
                lambda ticket: shadow.find_fact(ticket.observation, FactKind.STATE, uid(5), "fixture.fping.v1") is not None,
                project, lambda ticket, reason: failures.append((ticket.observation.sequence, reason)),
            )

        wiring = GroundV2Wiring(DEFAULT_SITE, shadow.site, CollectionEngine(), standard=fixture_ports)
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        service = app.state.ground_unattended_application_service

        def forbidden(*_a, **_kw):
            pytest.fail("legacy device/supervisor must not run during isolated STANDARD")

        monkeypatch.setattr(service.supervisor, "request", forbidden)
        monkeypatch.setattr(service.supervisor, "start", forbidden)
        monkeypatch.setattr(service.supervisor.heartbeat, "start", forbidden)
        body = {"mode": "STANDARD", "expected_site_id": DEFAULT_SITE, "isolated_v2": True}
        if failure == "sink":
            real_commit = FileReceiptSink.commit

            def fail_second(self, item):
                if item.key.sequence == 2:
                    raise OSError("synthetic disk write error")
                return real_commit(self, item)

            monkeypatch.setattr(FileReceiptSink, "commit", fail_second)
        with TestClient(app) as client:
            availability = client.get(API + "/execution-modes").json()
            assert availability["isolated_standard_available"] is True
            assert {m["mode"]: m["available"] for m in availability["modes"]} == {
                "STANDARD": False, "COLLECT_ONLY": False, "OFFLINE_REPLAY": False,
            }
            assert client.post(API + "/start").status_code == 409
            assert client.post(API + "/start", json={"mode": "STANDARD"}).status_code == 409
            assert client.post(API + "/start", json={**body, "mode": "COLLECT_ONLY"}).status_code == 422
            assert client.post(API + "/start", json={**body, "mode": "unknown"}).status_code == 422
            assert client.post(API + "/start", json={**body, "isolated_v2": "true"}).status_code == 422
            assert client.post(API + "/start", json={**body, "expected_site_id": "different"}).status_code == 409
            assert client.post(API + "/start", json={**body, "expected_site_id": ""}).status_code == 422
            assert client.post(API + "/start", json={**body, "source_path": "/etc/passwd"}).status_code == 422
            assert client.post(API + "/start?isolated_v2=true", json=body).status_code == 422
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
            assert client.post(API + "/start", json=body).status_code == 409
            assert "isolated_standard_available" not in client.get(API + "/execution-modes").json()
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
            assert not parsed_on and not factory_threads
            response = client.post(API + "/start", json=body)
            assert response.status_code == 202, response.text
            observed = response.json()
            assert observed["mode"] == "STANDARD"
            assert observed["state"] == ("ERROR" if failure else "COMPLETED")
            p = observed["progress"]
            expected = {
                None: (2, 2, 2, 2, None),
                "parser": (2, 2, 1, 1, "PARSE_FAILED"),
                "sink": (2, 1, 1, 1, "DURABILITY_UNCONFIRMED"),
            }[failure]
            assert (p["received"], p["persisted"], p["parsed"], p["projected"], p["last_issue"]) == expected
            assert failures == ([(2, "PARSE_FAILED")] if failure == "parser" else [])
            assert len(parsed_on) == (1 if failure == "sink" else 2) and set(parsed_on).isdisjoint(factory_threads)
            for n, (_, original) in enumerate(samples[:p["persisted"]], 1):
                assert sink.replay(ObservationKey(stream, n)).received.capture == original
            if failure == "sink":
                with pytest.raises(FileNotFoundError):
                    sink.replay(ObservationKey(stream, 2))
            assert shadow.find_fact(ObservationKey(stream, 1), FactKind.STATE, uid(5), "fixture.fping.v1") == {
                "sample_ok": True, "rtt_ms": 2.5,
            }
            second = shadow.find_fact(ObservationKey(stream, 2), FactKind.STATE, uid(5), "fixture.fping.v1")
            assert second == (None if failure else {"sample_ok": True, "rtt_ms": 3.5})
        count_at_shutdown = len(factory_threads)
        after_shutdown = wiring.ports(DEFAULT_SITE).isolated_standard(DEFAULT_SITE)
        assert after_shutdown.state == "ERROR" and after_shutdown.progress.last_issue.value == "CANCELLED"
        assert len(factory_threads) == count_at_shutdown


@pytest.mark.skipif(os.name != "posix", reason="product multi-source capture requires isolated POSIX")
@pytest.mark.parametrize("binding", ["direct", "wrapper", "missing", "stale"])
def test_actual_ground_managed_mode_starts_two_scoped_sources_in_one_task(monkeypatch, binding):
    from threading import Barrier
    from time import monotonic, sleep

    from netconsole.application.rail_transit.v2_multi_source_capture import CaptureLane, MultiSourceCapturePlan
    from netconsole.services.v2_ground_run_registry import GroundRunRegistry

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c13-multi-source-product"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as tmp, tempfile.TemporaryDirectory(dir=task) as other:
        root = Path(tmp).resolve()
        active, job_dir = root / "active", root / "jobs"
        job_dir.mkdir(mode=0o700)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
        runs = GroundRunRegistry(job_dir, active_data_root=active)
        both_running = Barrier(2, timeout=3)
        payload = b"same bytes, noninterchangeable source roles\r\n"
        lanes = []
        old = None
        for name, source, role, kind in (
            ("quick_ping", 2, TargetRole.PRIMARY, CaptureFormat.PROCESS_OUTPUT_BYTES),
            ("syslog", 5, TargetRole.UNKNOWN, CaptureFormat.SYSLOG_APPLICATION_BYTES),
        ):
            scope = StreamKey(shadow.site, uid(source), uid(3), uid(4))
            sink = FileReceiptSink(root / "v2-capture", scope)

            def read(selector, _timeout, _stop, *, source_name=name, f=kind, r=role):
                assert selector == source_name
                both_running.wait()
                return Capture(payload, f, r)

            confirm = sink.commit
            if name == "syslog" and binding != "direct":
                destination = sink if binding == "wrapper" else FileReceiptSink(Path(other) / "v2-capture", scope)
                if binding == "stale":
                    # Same key, bytes, role and selector. Only the receive clock differs.
                    old = Received(ObservationKey(scope, 1), name, 1, Capture(payload, kind, role), 1234)
                    sink.commit(old)

                def confirm(item, *, store=destination):
                    return store.commit(item)

            lanes.append(CaptureLane(name, scope, (name,), read, confirm, kind, role, segment=sink))
        plan = MultiSourceCapturePlan(shadow.site, tuple(lanes))
        wiring = GroundV2Wiring(DEFAULT_SITE, shadow.site, CollectionEngine(), capture_plan=lambda: plan, runs=runs)
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        params = {"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE}
        with TestClient(app) as client:
            started = client.post(API + "/start", json=params)
            assert started.status_code == 202, started.text
            run_url = API + "/execution-runs/" + started.json()["run_id"]
            deadline = monotonic() + 5
            while monotonic() < deadline:
                action = client.get(run_url, params=params).json()
                if action["state"] in ("COMPLETED", "FAILED", "CANCELLED"):
                    break
                sleep(0.02)
            good = binding in {"direct", "wrapper"}
            assert action["state"] == ("COMPLETED" if good else "FAILED"), action
            progress = action["progress"]
            assert (progress["received"], progress["persisted"], progress["parsed"], progress["projected"]) == (
                2, 2 if good else 1, 0, 0,
            )
            assert "raw_segment_state" not in progress and "raw_transfer_state" not in progress
            assert [(item["name"], item["persisted"], item["raw_segment_state"]) for item in progress["source_counts"]] == [
                ("quick_ping", 1, "SEALED"), ("syslog", 1 if good else 0, "SEALED" if good else "NOT_SEALED")
            ]
            if not good:
                assert progress["failed"] == 1 and progress["last_issue"] == "DURABILITY_UNCONFIRMED"
                assert progress["source_counts"][1]["last_issue"] == "DURABILITY_UNCONFIRMED"
        for lane in lanes:
            if lane.name == "syslog" and not good:
                with pytest.raises(FileNotFoundError):
                    lane.segment.verify_seal()
                alternate = destination.replay(ObservationKey(lane.stream, 1)).received
                assert alternate.capture.payload == payload
                if old is None:
                    with pytest.raises(FileNotFoundError):
                        lane.segment.replay(ObservationKey(lane.stream, 1))
                else:
                    assert lane.segment.replay(old.key).received == old
                    assert alternate.host_received_ns != old.host_received_ns
                continue
            assert lane.segment.verify_seal().confirmed_count == 1
            item = lane.segment.replay(ObservationKey(lane.stream, 1)).received
            assert (item.capture.format, item.capture.role, item.capture.payload) == (
                lane.expected_format, lane.expected_role, payload,
            )


def test_product_close_revokes_stale_capture_and_replay_ports(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in (
        "NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE",
        "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_DEV_REAL_DATA",
    ):
        monkeypatch.delenv(key, raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "pc14-owner-close"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as temporary:
        root = Path(temporary).resolve()
        active = root / "active"
        shadow = Shadow(root / "v2-shadow", uid(1))
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)

        def reject_late_factory():
            pytest.fail("an ended owner must not construct a new capture or replay")

        wiring = GroundV2Wiring(
            DEFAULT_SITE, shadow.site, CollectionEngine(),
            capture=reject_late_factory, replay=reject_late_factory,
        )
        paths = PathResolver(data_root=active)
        app = create_app(RuntimeMode.TEST, paths=paths, ground_v2_wiring=wiring)
        with TestClient(app):
            ports = app.state.ground_unattended_application_service.v2_mode_ports
            assert callable(ports.collect_only) and callable(ports.offline_replay)

        for start in (ports.collect_only, ports.offline_replay):
            result = start(DEFAULT_SITE)
            assert not result.accepted and result.state == "ERROR"
            assert result.progress.last_issue == "CANCELLED"
            assert result.progress.received == result.progress.persisted == result.progress.projected == 0

        # Verify native release without discarding app/port references.
        tasks = paths.site_tasks_db_path(DEFAULT_SITE)
        assert tasks.is_file()
        if os.name == "nt":
            moved = tasks.with_name("tasks.closed.db")
            tasks.rename(moved)
            moved.rename(tasks)
