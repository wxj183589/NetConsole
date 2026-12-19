"""Existing Ground CapturePorts + real Syslog receiver. All fixture wiring lives here."""

from __future__ import annotations

import json
import os
import socket
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid5

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import CapturePorts, GroundV2Wiring
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import CollectionEngine, CollectionMode
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.ground_unattended import syslog_runtime
from netconsole.services.ground_unattended.syslog_v2 import SyslogV2Capture
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

API = "/api/rail-transit/ground-unattended"
SITE = str(UUID(int=93))
RUN = "ground_http_syslog_fixture"
PAYLOADS = (b"<31>dummy SYSLOG sample\xff\x00\r\n", b"<31>second fixture\n")
SELECTOR = "syslog_udp_application"
LOCAL = "127.0.0.1"


class NoBusiness:
    def __getattr__(self, name):
        pytest.fail(f"COLLECT_ONLY touched the legacy business repository: {name}")


def enroll(root, resources, bindings, commits, fail_second, managed=None):
    # Called exactly once by the actual HTTP work. Never infer or claim durable
    # data from emulator output; only the real receiver can write Raw.
    queue = Queue(maxsize=1)
    workspace = Path(resources.enter_context(TemporaryDirectory(dir="/tmp", prefix="nc-v2-http-syslog-")))
    sender = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    sender.bind((LOCAL, 0))
    peer = sender.getsockname()
    provisional = []

    def persist(scope, item):
        assert (scope.peer_ip, scope.peer_port) == peer
        assert (scope.site_alias, scope.run_id, scope.transport) == (DEFAULT_SITE, RUN, "UDP")
        assert scope.peer_receive_sequence == item.key.sequence == len(commits) + 1
        assert item.key.stream.site_id == SITE and item.selector == SELECTOR
        assert item.capture.format is CaptureFormat.SYSLOG_APPLICATION_BYTES
        assert item.capture.role is TargetRole.UNKNOWN
        assert item.capture.payload == PAYLOADS[item.key.sequence - 1]
        commits.append(item)
        sink = FileReceiptSink(root, item.key.stream)
        receipt = None
        try:
            if fail_second and item.key.sequence == 2:
                raise OSError("simulated second device-independent write failure")
            if managed is not None:
                managed["persisting"].set()
                assert managed["release_receipt"].wait(8)
            receipt = sink.commit(item)
            return receipt
        finally:
            queue.put_nowait((item, receipt))

    receiver = syslog_runtime.SyslogUdpReceiver(
        repository=NoBusiness(), site_id=DEFAULT_SITE,
        v2_capture=SyslogV2Capture(DEFAULT_SITE, SITE, persist, CollectionMode.COLLECT_ONLY),
    )
    receiver.start(
        run_id=RUN, run_date=date.today().isoformat(), active_dir=workspace,
        listen_host=LOCAL, listen_port=0, queue_capacity=100,
        flush_records=1, flush_interval_seconds=0.25, event_batch_size=1,
        event_batch_interval_seconds=0.25, tcp_enabled=False,
    )
    resources.callback(receiver.stop)
    # Test-only introspection of the actual receiver. The production API and
    # existing CapturePorts do not depend on these private receiver fields.
    address = (receiver._listen_host, receiver._listen_port)
    assert address[:1] == (LOCAL,) and address in bindings

    # CapturePorts requires the complete StreamKey before the first HTTP read.
    # Pin its UUIDs using the actual enrolled receiver and the predetermined peer.
    scope = receiver._v2_bound
    key = StreamKey(SITE, str(uuid5(UUID(SITE), json.dumps(
        ["netconsole.syslog.peer.application.v1", "UDP", peer[0], peer[1]],
        separators=(",", ":"),
    ))), scope.session, scope.generation)
    sink = FileReceiptSink(root, key)
    sink.register_source_descriptor({"synthetic": True, "peer_ip": peer[0], "peer_port": peer[1], "transport": "UDP"})
    index = 0

    def read(selector, remaining, stop):
        nonlocal index
        assert not stop.is_set() and selector == SELECTOR
        data = PAYLOADS[index]
        assert sender.sendto(data, address) == len(data)
        original, receipt = queue.get(timeout=min(2, remaining))
        assert original.key.stream == key and original.capture.payload == data
        index += 1
        provisional.append((original, receipt))
        if managed is None and index == len(PAYLOADS):
            outcome = receiver.stop(timeout_seconds=1.5)
            assert outcome["success"] and outcome["data_complete"] is not fail_second
            assert outcome["received_count"] == 2
        return original

    def confirm(observed):
        original, receipt = provisional.pop()
        assert observed == original
        if receipt is None:
            raise OSError("actual receiver did not confirm these bytes")
        stored = sink.replay(original.key)
        assert stored.received == original and stored.receipt.raw == receipt.raw
        assert stored.received.host_received_ns > 0  # source timestamp, not an inferred one
        return receipt  # No second commit or replacement of the source's receipt.

    def close_source():
        assert managed is not None
        result = receiver.stop(timeout_seconds=1.5)
        assert result["success"] and result["data_complete"] and result["received_count"] == 1
        managed["draining"].set()
        assert managed["release_drain"].wait(8)
        if managed["uncertain"]:
            raise OSError("synthetic unconfirmed adapter shutdown")

    options = {"close_source": close_source, "transfer_destination": managed["transfer"]} if managed is not None else {}
    return CapturePorts(key, (SELECTOR,) * len(PAYLOADS), read, confirm, segment=sink, **options)


@pytest.mark.skipif(os.name != "posix", reason="isolated Raw authority requires POSIX")
@pytest.mark.parametrize("scenario", ["complete", "write-failure", "managed-stop", "managed-drain-unconfirmed"])
def test_ground_http_collect_only_uses_actual_syslog_receipts_through_existing_ports(scenario, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for name in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c06-http-syslog"
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=task) as run, ExitStack() as resources:
        root = Path(run)
        active = root / "active"
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        shadow = Shadow(root / "v2-shadow", SITE)
        shadow.create()
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", SITE)
        raw = root / "v2-capture"
        bindings, sends, commits = [], [], []
        fail_second = scenario == "write-failure"
        managed = None
        runs = None
        if scenario.startswith("managed-"):
            managed = {name: Event() for name in ("persisting", "release_receipt", "draining", "release_drain")}
            managed["uncertain"] = scenario == "managed-drain-unconfirmed"
            managed["transfer"] = root / "v2-transfer" / "syslog.zip"
            managed["transfer"].parent.mkdir(mode=0o700)
            registry = root / "v2-run-registry"
            registry.mkdir(mode=0o700)
            runs = GroundRunRegistry(registry, active_data_root=active)
        wiring = GroundV2Wiring(DEFAULT_SITE, SITE, CollectionEngine(), capture=lambda: enroll(
            raw, resources, bindings, commits, fail_second, managed,
        ), runs=runs)
        app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
        service = app.state.ground_unattended_application_service

        def deny(*_a, **_kw):
            pytest.fail("isolated COLLECT_ONLY used legacy parsing, business I/O or a network connection")

        monkeypatch.setattr(service.supervisor, "request", deny)
        monkeypatch.setattr(service.supervisor, "start", deny)
        monkeypatch.setattr(service.supervisor.heartbeat, "start", deny)
        monkeypatch.setattr(syslog_runtime.WmeshRealtimeParser, "parse", deny)
        monkeypatch.setattr(syslog_runtime, "RawCompressionWorker", deny)
        monkeypatch.setattr(syslog_runtime, "RawStreamWriter", deny)
        real_bind, real_send = socket.socket.bind, socket.socket.sendto

        def loopback_bind(sock, addr):
            assert sock.family == socket.AF_INET and sock.type == socket.SOCK_DGRAM and addr[0] == LOCAL
            result = real_bind(sock, addr)
            bindings.append(sock.getsockname())
            return result

        def loopback_send(sock, data, addr):
            assert addr in bindings and addr[0] == sock.getsockname()[0] == LOCAL
            sends.append(data)
            return real_send(sock, data, addr)

        monkeypatch.setattr(socket.socket, "bind", loopback_bind)
        monkeypatch.setattr(socket.socket, "sendto", loopback_send)
        monkeypatch.setattr(socket.socket, "connect", deny)
        monkeypatch.setattr(socket.socket, "connect_ex", deny)
        file_commits = []
        native_commit = FileReceiptSink.commit

        def count_commit(sink, item):
            file_commits.append(item)
            return native_commit(sink, item)

        monkeypatch.setattr(FileReceiptSink, "commit", count_commit)
        body = {"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE}
        with TestClient(app) as client:
            assert client.post(API + "/start").status_code == 409
            assert client.post(API + "/start", json={**body, "expected_site_id": "different-site"}).status_code == 409
            assert client.post(API + "/start", json={**body, "listen_host": "0.0.0.0"}).status_code == 422
            assert client.post(API + "/start", json={**body, "source_path": "/arbitrary"}).status_code == 422
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
            assert client.post(API + "/start", json=body).status_code == 409
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
            assert not bindings and not raw.exists()
            response = client.post(API + "/start", json=body)
            assert response.status_code == 202, response.text
            report = response.json()
            if managed is not None:
                endpoint = API + "/execution-runs/" + report["run_id"]
                try:
                    assert managed["persisting"].wait(8)
                    stop = client.post(endpoint + "/stop", json=body)
                    assert stop.status_code == 200, stop.text
                    assert stop.json()["state"] == "STOP_REQUESTED"
                    managed["release_receipt"].set()
                    assert managed["draining"].wait(4), "engine did not drain the actual receiver"
                    pending = client.get(endpoint, params=body).json()
                    assert pending["state"] == "STOP_REQUESTED"
                    assert pending["progress"]["received"] == pending["progress"]["persisted"] == 1
                finally:
                    managed["release_receipt"].set()
                    managed["release_drain"].set()
                deadline = monotonic() + 8
                while monotonic() < deadline:
                    observed = client.get(endpoint, params=body)
                    assert observed.status_code == 200, observed.text
                    report = observed.json()
                    if report["state"] in {"CANCELLED", "FAILED", "COMPLETED"}:
                        break
                    sleep(0.01)
                else:
                    pytest.fail("managed Syslog stop did not reach terminal state")
                uncertain = managed["uncertain"]
                assert report["state"] == ("FAILED" if uncertain else "CANCELLED")
                p = report["progress"]
                assert (p["received"], p["persisted"], p["parsed"], p["projected"]) == (1, 1, 0, 0)
                assert p["last_issue"] == ("SOURCE_DRAIN_UNCONFIRMED" if uncertain else "CANCELLED")
                assert p["raw_segment_state"] == ("NOT_SEALED" if uncertain else "SEALED_PARTIAL")
                assert p["raw_transfer_state"] == "NOT_EXPORTED" and not managed["transfer"].exists()
                assert sends == [PAYLOADS[0]] and file_commits == commits and len(commits) == 1
                sink = FileReceiptSink(raw, commits[0].key.stream)
                assert sink.inspect_receipt(commits[0].key, max_bytes=128).received == commits[0]
                if uncertain:
                    with pytest.raises(FileNotFoundError):
                        sink.verify_seal()
                    blocked = client.post(API + "/start", json=body)
                    assert blocked.status_code == 409, blocked.text
                    assert blocked.json()["detail"]["code"] == "GROUND_V2_SOURCE_DRAIN_UNCONFIRMED"
                    assert sends == [PAYLOADS[0]]
                else:
                    assert sink.verify_seal().confirmed_count == 1
                return
            assert report["state"] == ("ERROR" if fail_second else "COMPLETED")
            p = report["progress"]
            assert (p["received"], p["persisted"], p["parsed"], p["projected"]) == (
                2, 1 if fail_second else 2, 0, 0,
            )
            assert p["last_issue"] == ("DURABILITY_UNCONFIRMED" if fail_second else None)
            assert p["raw_segment_state"] == ("NOT_SEALED" if fail_second else "SEALED")
            assert sends == list(PAYLOADS) and [c.capture.payload for c in commits] == sends
            assert file_commits == commits[:p["persisted"]]

        sink = FileReceiptSink(raw, commits[0].key.stream)
        for item in commits[:p["persisted"]]:
            assert sink.replay(item.key).received == item
        if fail_second:
            with pytest.raises(FileNotFoundError):
                sink.replay(ObservationKey(sink.stream, 2))
            with pytest.raises(FileNotFoundError):
                sink.verify_seal()
        else:
            seal = sink.verify_seal()
            assert seal.confirmed_count == 2 and seal.raw_byte_count == sum(map(len, PAYLOADS))
