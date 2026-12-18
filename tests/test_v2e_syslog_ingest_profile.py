"""E06: known application bytes across the guarded C06 receiver; no sockets or SQLite."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import pytest

import test_v2_syslog_product as c06
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.services.ground_unattended.syslog_v2 import BoundSyslogCapture, SyslogV2Capture
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

isolated = c06.isolated


def digest(parts):
    h = hashlib.sha256()
    for part in parts:
        h.update(len(part).to_bytes(4, "big"))
        h.update(part)
    return h.hexdigest()


def io_counters():
    return {k: int(v) for k, v in (line.split(":") for line in Path("/proc/self/io").read_text().splitlines())
            if k in {"read_bytes", "write_bytes"}}


def stats(pairs):
    walls = sorted(w for w, _ in pairs)
    return dict(calls=len(pairs), wall_ms=round(sum(walls) / 1e6, 3),
                caller_cpu_ms=round(sum(c for _, c in pairs) / 1e6, 3),
                p50_p95_p99_ms=[round(walls[math.ceil(len(walls) * p) - 1] / 1e6, 3) for p in (.5, .95, .99)])


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux RSS and I/O counters")
def test_c06_syslog_ingest_with_readback(isolated, monkeypatch):
    import resource

    work, raw = isolated
    full = os.environ.get("NETCONSOLE_E06_PROFILE") == "1"
    count = 128 if full else 4
    payloads = [(b"<34>1 - - - - - - E06 " + bytes([i % 13, 0, 255]) + b"x" * (11 + i % 7))
                for i in range(count)]
    expected = digest(payloads)
    frames = [str(len(p)).encode("ascii") + b" " + p for p in payloads]
    captured = []
    timings = defaultdict(list)

    def wrap(label, native):
        def measure(*args, **kwargs):
            w, c = time.perf_counter_ns(), time.thread_time_ns()
            try:
                return native(*args, **kwargs)
            finally:
                timings[label].append((time.perf_counter_ns() - w, time.thread_time_ns() - c))
        return measure

    c06.install_fake_transports(monkeypatch, [])
    # Same explicit TEST composition as C06: peer scope sidecar plus raw+receipt.
    persist = c06.recording_sink(raw, captured)
    capture = SyslogV2Capture("lab", c06.SITE, wrap("scope_and_sink", persist), CollectionMode.COLLECT_ONLY)
    receiver = c06.runtime.SyslogUdpReceiver(repository=object(), site_id="lab", v2_capture=capture)
    c06.start_receiver(receiver, work)
    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(os, "fsync", wrap("fsync", os.fsync))
            scoped.setattr(FileReceiptSink, "__init__", wrap("sink_init", FileReceiptSink.__init__))
            scoped.setattr(FileReceiptSink, "commit", wrap("sink_commit", FileReceiptSink.commit))
            scoped.setattr(BoundSyslogCapture, "commit", wrap("bound_commit", BoundSyslogCapture.commit))
            # A persistent TCP stream, not one fresh handler/peer sequence per frame.
            receive = receiver._tcp_server.enqueue
            scoped.setattr(receiver._tcp_server, "enqueue", wrap("ingress", receive))
            wire = b"".join(frames)
            before = io_counters()
            process_cpu = time.process_time_ns()
            wall = time.perf_counter_ns()
            c06.receive_tcp(receiver, wire)
            wall = time.perf_counter_ns() - wall
            process_cpu = time.process_time_ns() - process_cpu
            after = io_counters()
        health = receiver.health_snapshot()
    finally:
        stopped = receiver.stop()
    assert stopped["success"] and stopped["data_complete"]
    assert health["received"] == health["v2_raw_persisted"] == count == len(captured)
    assert health["v2_raw_failed"] == health["parsed"] == health["queue_accepted_count"] == 0
    assert len(timings["ingress"]) == len(timings["sink_commit"]) == count
    assert len(timings["fsync"]) >= count  # not a target: keep the real default policy

    sink = FileReceiptSink(raw, captured[0][1].key.stream)
    reread = []
    check_start = time.perf_counter_ns()
    for i, (scope, item, sidecar) in enumerate(captured, 1):
        assert scope.peer_receive_sequence == item.key.sequence == i and scope.transport == "TCP"
        assert (scope.peer_ip, scope.peer_port) == c06.PEER
        assert item.key.stream == sink.stream and item.capture.payload == payloads[i - 1]
        stored = sink.replay(item.key)
        assert stored.received == item and stored.receipt.replayed
        assert json.loads(sidecar.read_bytes()) == asdict(scope)
        reread.append(stored.received.capture.payload)
    replay_ms = (time.perf_counter_ns() - check_start) / 1e6
    assert digest(reread) == expected
    if full:
        print("E06_PROFILE " + json.dumps({
            "records": count, "received": health["received"], "durable": health["v2_raw_persisted"],
            "parsed": health["parsed"], "input_bytes": sum(map(len, payloads)), "framed_bytes": len(wire),
            "framed_sha256": hashlib.sha256(wire).hexdigest(), "application_digest": expected,
            "readback_digest": digest(reread), "wall_ms": round(wall / 1e6, 3),
            "process_cpu_ms": round(process_cpu / 1e6, 3), "records_per_s": round(count * 1e9 / wall, 2),
            "readback_check_ms": round(replay_ms, 3),
            "process_highwater_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "ingest_process_io_bytes": {k: after[k] - before[k] for k in after},
            "stages_inclusive": {k: stats(v) for k, v in timings.items()},
        }, sort_keys=True))
