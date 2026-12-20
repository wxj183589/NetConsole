"""One finite managed TEST run, actual UDP loopback, and the same evidence in History."""

from __future__ import annotations

import os
import socket
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
from pathlib import Path
from queue import Queue
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_ground_wiring as ground
from netconsole.application.rail_transit.v2_native_sender_handoff import _stored_witness, witnessed_syslog_capture
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import CollectionEngine, CollectionMode
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.ground_unattended.syslog_runtime import SyslogUdpReceiver
from netconsole.services.v2_ground_run_registry import GroundRunRegistry, GroundTerminalRunReader
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from tests.test_v2c_ground_syslog_loopback_product import API, LOCAL, SELECTOR, SITE, NoBusiness

PAYLOAD = b"<34>1 2026-02-11T05:42:31.125-03:00 fixture-host service 111 ID47 - managed handoff\n"


@pytest.mark.skipif(os.name != "posix", reason="private TEST archive and Raw authority")
def test_managed_syslog_completion_exports_the_same_raw_observation_replayed_by_product(monkeypatch):
    original_bind, original_send = socket.socket.bind, socket.socket.sendto
    bound = set()

    def deny_connect(*_args, **_kwargs):
        pytest.fail("external device transport is not part of this TEST")

    def bind_loopback(sock, address):
        assert sock.family == socket.AF_INET and sock.type == socket.SOCK_DGRAM
        # The receiver independently probes that its assigned loopback port has been released.
        assert address == (LOCAL, 0) or address in bound
        result = original_bind(sock, address)
        bound.add(sock.getsockname())
        return result

    def send_loopback(sock, payload, address):
        assert sock.getsockname() in bound and address in bound
        return original_send(sock, payload, address)

    monkeypatch.setattr(socket.socket, "bind", bind_loopback)
    monkeypatch.setattr(socket.socket, "sendto", send_loopback)
    monkeypatch.setattr(socket.socket, "connect", deny_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_connect)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for name in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE",
                 "NETCONSOLE_DEV_REAL_DATA"):
        monkeypatch.delenv(name, raising=False)
    base = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "pc14-handoff"
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=base) as sending, TemporaryDirectory(dir=base) as receiving, ExitStack() as resources:
        sender_root, receiver_root = Path(sending), Path(receiving)

        def configure(root):
            active = root / "active"
            shadow = Shadow(root / "v2-shadow", SITE)
            shadow.create()
            monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
            monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
            monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", SITE)
            return active, shadow

        active, _ = configure(sender_root)
        registry_root = sender_root / "v2-run-registry"
        registry_root.mkdir(mode=0o700)
        registry = GroundRunRegistry(registry_root, active_data_root=active)
        resources.callback(registry.close)
        raw_root = sender_root / "v2-capture"
        outgoing = sender_root / "v2-transfer" / "managed.zip"
        outgoing.parent.mkdir(mode=0o700)
        original_archive = ground.export_sealed_transfer
        pins, captured, errors = [], [], []

        def export_with_pin(sink, path):
            assert path == outgoing
            result = original_archive(sink, path)
            pins.append(result.pin)
            return result

        monkeypatch.setattr(ground, "export_sealed_transfer", export_with_pin)

        def open_capture():
            observed = Queue(maxsize=1)
            native = witnessed_syslog_capture(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=raw_root)

            def save(scope, received):
                try:
                    receipt = native.persist(scope, received)
                except Exception as exc:
                    errors.append(("receipt", type(exc).__name__, str(exc)))
                    raise
                observed.put_nowait((received, receipt))
                return receipt

            emitter = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            emitter.bind((LOCAL, 0))
            peer = emitter.getsockname()
            receiver = SyslogUdpReceiver(repository=NoBusiness(), site_id=DEFAULT_SITE,
                                         v2_capture=replace(native, persist=save))
            work = Path(resources.enter_context(TemporaryDirectory(dir="/tmp", prefix="nc-pc14-loopback-")))
            registration = receiver.start(
                run_id="pc14_managed_receipt", run_date=date.today().isoformat(), active_dir=work,
                listen_host=LOCAL, listen_port=0, queue_capacity=100, flush_records=1,
                flush_interval_seconds=.25, event_batch_size=1, event_batch_interval_seconds=.25,
                tcp_enabled=False,
            )
            resources.callback(receiver.stop)
            assert registration.address[0] == peer[0] == LOCAL
            stream = registration.stream_for_peer(peer)
            sink = FileReceiptSink(raw_root, stream)

            def receive(selector, remaining, stop):
                assert selector == SELECTOR and not stop.is_set()
                assert emitter.sendto(PAYLOAD, registration.address) == len(PAYLOAD)
                item, receipt = observed.get(timeout=min(remaining, 2))
                assert item.key.stream == stream and item.capture.payload == PAYLOAD
                captured.append((item, receipt))
                return item

            def confirm(item):
                original, receipt = captured[-1]
                assert original == item
                return receipt

            def close_source():
                outcome = receiver.stop()
                assert outcome["success"] and outcome["data_complete"] and outcome["received_count"] == 1

            return ground.CapturePorts(stream, (SELECTOR,), receive, confirm, segment=sink,
                                       transfer_destination=outgoing, close_source=close_source)

        def capture_with_diagnostics():
            try:
                return open_capture()
            except Exception as exc:
                errors.append(("source", type(exc).__name__, str(exc)))
                raise

        wiring = ground.GroundV2Wiring(DEFAULT_SITE, SITE, CollectionEngine(), capture=capture_with_diagnostics, runs=registry)
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        mode = CollectionMode.COLLECT_ONLY
        scope = {"mode": mode.value, "expected_site_id": DEFAULT_SITE}
        with TestClient(app) as client:
            response = client.post(API + "/start", json=scope)
            assert response.status_code == 202, response.text
            run_id = response.json()["run_id"]
            deadline = monotonic() + 8
            while monotonic() < deadline:
                status = client.get(API + "/execution-runs/" + run_id, params=scope)
                assert status.status_code == 200, status.text
                if status.json()["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                    assert status.json()["state"] == "COMPLETED", (status.json(), errors)
                    break
                sleep(.02)
            else:
                pytest.fail("managed run did not complete with an export")
            report = status.json()["progress"]
            assert report["raw_segment_state"] == "SEALED" and report["raw_transfer_state"] == "EXPORTED"
            terminal_pin = registry.pin_terminal(SITE, DEFAULT_SITE, mode, run_id)
        assert registry.close()
        terminal = GroundTerminalRunReader(registry_root, active, terminal_pin).status(DEFAULT_SITE, mode, run_id)
        assert terminal.state == "COMPLETED" and terminal.progress.persisted == 1
        [(item, receipt)] = captured
        [archive_pin] = pins
        origin, _ = _stored_witness(FileReceiptSink(raw_root, item.key.stream), item.key)
        assert origin.observation == receipt.key == item.key
        assert origin.expected_sha256 == receipt.raw.sha256 and archive_pin.stream == item.key.stream

        active_receiver, shadow = configure(receiver_root)
        staged = receiver_root / "v2-transfer" / "managed.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(outgoing, staged)
        staged.chmod(0o600)
        replay = ground.GroundV2Wiring.for_received_syslog(
            site_alias=DEFAULT_SITE, shadow=shadow, staged=staged, archive_pin=archive_pin, origin=origin,
        )
        receiver_app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active_receiver), ground_v2_wiring=replay)
        with TestClient(receiver_app) as client:
            query = {"projection": "v2_syslog", "data_type": "syslog_parsed", "expected_site_id": DEFAULT_SITE}
            assert client.get(API + "/history", params=query).status_code == 409
            replay_scope = {"mode": CollectionMode.OFFLINE_REPLAY.value, "expected_site_id": DEFAULT_SITE}
            assert client.post(API + "/start", json={**replay_scope, "replay_source": "syslog"}).status_code == 409
            start = client.post(API + "/start", json=replay_scope)
            assert start.status_code == 202, start.text
            history = client.get(API + "/history", params=query)
            assert history.status_code == 200, history.text
            [record] = history.json()["items"]
            assert record["summary"] == "managed handoff"
            assert len(captured) == len(pins) == 1
