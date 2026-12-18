"""Warm-filesystem C14 export, including unchanged publication and archive checks."""
import hashlib
import json
import math
import os
import struct
import sys
import time
from collections import Counter
from dataclasses import replace
from zipfile import ZipFile

import pytest

from netconsole.storage import v2_sealed_transfer as transfer
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_collection_file_raw import item
from test_v2_sealed_transfer import sink as isolated_sink

sink = isolated_sink


def check_archive(path, report, rows, sink):
    assert transfer.verify_sealed_transfer(path, expected=report.pin) == report
    assert hashlib.sha256(path.read_bytes()).hexdigest() == report.archive_sha256
    with ZipFile(path) as archive, archive.open("observations.bin") as frames:
        for row in rows:
            meta_len, body_len = struct.unpack(">II", frames.read(8))
            body, receipt = sink._locations(row.key)
            assert frames.read(meta_len) == receipt.read_bytes()
            assert frames.read(body_len) == body.read_bytes() == row.capture.payload
        assert not frames.read(1)


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX isolated fixture, Linux RSS")
def test_profile_sealed_export(sink, monkeypatch):
    import resource

    full = os.environ.get("NETCONSOLE_E07_PROFILE") == "1"
    count, rounds = (128, 120) if full else (4, 2)
    rows = [
        replace(item(i), capture=replace(item().capture, payload=(bytes([i % 7, 0, 255, 10]) * (1024 + i % 4))))
        for i in range(1, count + 1)
    ]
    sink.register_source_descriptor({"profile": "e07_synthetic"})
    for row in rows:
        ack = sink.commit(row)
        assert ack.key == row.key and not ack.replayed
        assert ack.raw.sha256 == hashlib.sha256(row.capture.payload).hexdigest()
    seal = sink.seal(first_sequence=1, confirmed_count=count)
    target = sink.root.parent / "v2-transfer"
    target.mkdir(mode=0o700)
    calls, costs = Counter(), Counter()

    def probe(name, fn):
        def wrapped(*args, **kwargs):
            t = time.perf_counter_ns()
            try:
                return fn(*args, **kwargs)
            finally:
                costs[name] += time.perf_counter_ns() - t
                calls[name] += 1
        return wrapped

    path = target / "probe.zip"
    with monkeypatch.context() as scope:
        scope.setattr(FileReceiptSink, "_replay_locked", probe("source_pairs", FileReceiptSink._replay_locked))
        scope.setattr(transfer, "_verified", probe("stage_verify", transfer._verified))
        scope.setattr(os, "fsync", probe("fsync", os.fsync))
        initial = transfer.export_sealed_transfer(sink, path)
    assert initial.seal == seal and calls["stage_verify"] == 1 and calls["fsync"] >= 2
    if full:
        # Independently fingerprinted using unmodified 3d122705 and the same inputs.
        assert initial.archive_sha256 == "417638f90c891a57cb6ecd1d507bfc6cd6a0f24605e840114d00fdc2b783c01f"
    check_archive(path, initial, rows, sink)
    path.unlink()
    times = []
    cpus = []
    for _ in range(rounds):
        cpu, wall = time.process_time_ns(), time.perf_counter_ns()
        actual = transfer.export_sealed_transfer(sink, path)
        times.append(time.perf_counter_ns() - wall)
        cpus.append(time.process_time_ns() - cpu)
        assert actual == initial and path.stat().st_size == initial.archive_byte_count
        path.unlink()
    if full:
        print("E07_PROFILE " + json.dumps({
            "count": count, "rounds": rounds, "confirmed": seal.confirmed_count,
            "raw_bytes": seal.raw_byte_count, "zip_bytes": initial.archive_byte_count,
            "zip_sha256": initial.archive_sha256, "receipt_sha256": seal.ordered_receipts_sha256,
            "source_body_sha256": hashlib.sha256(b"".join(r.capture.payload for r in rows)).hexdigest(),
            "p50_p95_p99_ms": [round(sorted(times)[math.ceil(rounds * p) - 1] / 1e6, 3) for p in (.50, .95, .99)],
            "mean_cpu_ms": round(sum(cpus) / rounds / 1e6, 3),
            "rows_per_s": round(count * rounds * 1e9 / sum(times), 1),
            "rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "probe_calls": calls, "probe_ms": {key: round(value / 1e6, 3) for key, value in costs.items()},
        }, sort_keys=True))


def test_late_seal_mismatch_cannot_publish_partially_staged_data(sink):
    sink.commit(item())
    sink.commit(item(2))
    seal = sink.seal(first_sequence=1, confirmed_count=2)
    marker = sink.stream_root / "generation.seal"
    marker.write_bytes(marker.read_bytes().replace(seal.ordered_receipts_sha256.encode(), b"0" * 64))
    target = sink.root.parent / "v2-transfer"
    target.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="confirmed seal"):
        transfer.export_sealed_transfer(sink, target / "invalid.zip")
    assert not list(target.iterdir())
    assert sink.replay(item().key).received == item()


def test_damaged_stage_after_source_read_does_not_publish(sink, monkeypatch):
    from zipfile import BadZipFile

    row = item()
    assert not sink.commit(row).replayed
    sink.seal(first_sequence=1, confirmed_count=1)
    target = sink.root.parent / "v2-transfer"
    target.mkdir(mode=0o700)
    native = transfer._verified

    def damage_then_check(file, **kwargs):
        # Change this tiny synthetic staged ZIP, not the source directory or original receipt.
        file.seek(0)
        at = file.read().index(row.capture.payload)
        file.seek(at)
        file.write(b"!")
        file.flush()
        return native(file, **kwargs)

    monkeypatch.setattr(transfer, "_verified", damage_then_check)
    with pytest.raises((BadZipFile, ValueError)):
        transfer.export_sealed_transfer(sink, target / "damaged.zip")
    assert not list(target.iterdir())
    assert sink.replay(row.key).received == row
