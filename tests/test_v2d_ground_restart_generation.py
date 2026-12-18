"""D10: crash between an actual partial seal and the managed terminal ledger."""
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import CapturePorts, GroundV2Wiring
from netconsole.application.rail_transit.v2_multi_source_capture import CaptureLane, MultiSourceCapturePlan
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2d_ground_terminal_receipt import API, MODE, SITE, V2, get, pytestmark, uid  # noqa: F401
import test_v2d_ground_terminal_receipt as terminal_evidence

setup = terminal_evidence.setup

BODY = {"expected_site_id": SITE, "mode": MODE.value}
FMT, ROLE = CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY
PAYLOAD = b"one confirmed synthetic observation\r\n"


def terminal(client, run):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        reply = get(client, run)
        assert reply.status_code == 200, reply.text
        row = reply.json()
        if row["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return row
        sleep(0.01)
    raise AssertionError("finite isolated job did not settle")


def start(client):
    response = client.post(API + "/start", json=BODY)
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def crash_child():
    import socket
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    def no_network(*args, **kwargs):
        raise AssertionError("synthetic capture cannot use network")

    socket.getaddrinfo = socket.socket.connect = socket.socket.connect_ex = socket.socket.bind = no_network
    active = Path(os.environ["NETCONSOLE_DATA_ROOT"])
    registry = GroundRunRegistry(active.parent / "ground-run-ledger", active_data_root=active)
    stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
    sink = FileReceiptSink(active.parent / "v2-capture", stream)
    started = Event()

    def read(selector, *_):
        assert started.wait(5)
        if selector == "two":
            raise OSError("finite synthetic response unavailable")
        return Capture(PAYLOAD, FMT, ROLE)

    seal = sink.seal

    def interrupted(**kw):
        actual = seal(**kw)
        assert actual.confirmed_count == 1
        os._exit(73)  # after fsync; before the worker publishes terminal state

    sink.seal = interrupted
    wiring = GroundV2Wiring(SITE, V2, CollectionEngine(), runs=registry,
                            capture=lambda: CapturePorts(stream, ("one", "two"), read, sink.commit, segment=sink))
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring)
    with TestClient(app) as client:
        print("RUN", start(client), os.getpid(), flush=True)
        started.set()
        Event().wait(8)
    raise AssertionError("worker did not reach interruption boundary")


def test_actual_crashed_partial_generation_is_not_reacquired(setup):
    app, _, _, active, ledger = setup
    child = subprocess.run([sys.executable, __file__, "crash"], capture_output=True, text=True, timeout=35)
    assert child.returncode == 73, child.stderr
    run_line, = [line.split() for line in child.stdout.splitlines() if line.startswith("RUN ")]
    _, old_run, crash_pid = run_line
    assert int(crash_pid) != os.getpid()
    writer = GroundRunRegistry(ledger, active_data_root=active)
    stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
    old = FileReceiptSink(active.parent / "v2-capture", stream)
    assert old.verify_seal().confirmed_count == 1
    assert old.replay(ObservationKey(stream, 1)).received.capture.payload == PAYLOAD

    def snapshot():
        return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in old.stream_root.iterdir()}

    before = snapshot()
    reads = []
    sink = old

    def read(label, *_):
        reads.append(label)
        return Capture(PAYLOAD, FMT, ROLE)

    def capture():
        return CapturePorts(sink.stream, ("one",), read, sink.commit, segment=sink)

    wiring = GroundV2Wiring(SITE, V2, CollectionEngine(), runs=writer, capture=capture)
    with TestClient(app(ground_v2_wiring=wiring)) as client:
        original = terminal(client, old_run)
        assert original["state"] == "FAILED" and original["progress"] is None
        status = terminal(client, start(client))
        assert not reads
        assert status["state"] == "FAILED"
        p = status["progress"]
        assert (p["received"], p["persisted"], p["failed"], p["last_issue"]) == (
            0, 0, 1, "CAPTURE_GENERATION_UNAVAILABLE")
        assert not p.get("raw_segment_state")
        sink = FileReceiptSink(active.parent / "v2-capture", replace(stream, generation_id=uid(8)))
        status = terminal(client, start(client))
        assert status["state"] == "COMPLETED" and status["progress"]["raw_segment_state"] == "SEALED"
        assert reads == ["one"]
        assert terminal(client, old_run) == original
        assert snapshot() == before
    assert sink.verify_seal().confirmed_count == 1


def test_closed_lane_skips_read_without_holding_back_independent_source(setup):
    app, _, _, active, ledger = setup
    writer = GroundRunRegistry(ledger, active_data_root=active)
    def sink(n):
        return FileReceiptSink(active.parent / "v2-capture", StreamKey(*(uid(x) for x in (1, n, 3, 4))))
    old, fresh = sink(2), sink(5)
    old.seal(first_sequence=1, confirmed_count=0)
    reads = []
    def lane(store, label):
        def read(*_):
            reads.append(label)
            return Capture(PAYLOAD, FMT, ROLE)
        return CaptureLane(label, store.stream, ("one",), read, store.commit, FMT, ROLE, store)
    plan = MultiSourceCapturePlan(V2, (lane(old, "closed"), lane(fresh, "fresh")))
    wiring = GroundV2Wiring(SITE, V2, CollectionEngine(), runs=writer, capture_plan=lambda: plan)
    with TestClient(app(ground_v2_wiring=wiring)) as client:
        row = terminal(client, start(client))
        assert reads == ["fresh"]
        assert row["state"] == "FAILED"
        sources = {s["name"]: s for s in row["progress"]["source_counts"]}
        assert sources["closed"]["last_issue"] == "CAPTURE_GENERATION_UNAVAILABLE"
        assert sources["closed"]["received"] == 0 and sources["fresh"]["persisted"] == 1
    assert old.verify_seal().confirmed_count == 0 and fresh.verify_seal().confirmed_count == 1


def test_preflight_does_not_repair_or_claim_an_unsealed_interrupted_store(setup):
    _, _, _, active, _ = setup
    stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
    store = FileReceiptSink(active.parent / "v2-capture", stream)
    # Model an interruption between publishing raw and its receipt.
    orphan = store.stream_root / "1.raw"
    orphan.write_bytes(PAYLOAD)
    store.require_open_for_capture()
    assert set(store.stream_root.iterdir()) == {orphan}
    assert orphan.read_bytes() == PAYLOAD
    marker = store.stream_root / "generation.seal"
    marker.write_bytes(b"unconfirmed marker")
    with pytest.raises(ValueError):
        store.require_open_for_capture()
    assert marker.read_bytes() == b"unconfirmed marker"
    assert orphan.read_bytes() == PAYLOAD


if __name__ == "__main__":
    crash_child()
