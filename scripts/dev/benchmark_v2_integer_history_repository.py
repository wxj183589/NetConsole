"""Reproduce Linux repository-layer cost at 100k/1M synthetic V2 History rows.

From a source checkout:
PYTHONPATH=src:. NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 \
  python scripts/dev/benchmark_v2_integer_history_repository.py --reads 1000 --writes 100

Seeds canonical isolated TEST schema, exercises actual repository
cold-connection reads and commits; no field/Raw/native authority simulation.
Synthetic rows have deterministic provenance hashes, not real Raw receipts.
"""
import argparse
import cProfile
import pstats
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import resource
import sqlite3
import shutil
import subprocess
import tempfile
from threading import Event
from time import perf_counter_ns, process_time_ns

from netconsole.core.runtime_environment import test_data_root_base
from netconsole.core.v2_history_index_scope import HistoryIndexSelection, history_epoch_millis, history_utc_millis
from netconsole.core.test_storage import safe_path
from netconsole.repositories.v2_integer_foundation import (
    _FORMAL_QUICK_PING_SCHEMA,
    _build_integer_site,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories import v2_persistent_history_index as history_index
from netconsole.repositories import v2_persistent_history_index_upgrade as history_upgrade
from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing, QuickPingAdmission
from netconsole.repositories import v2_persistent_quick_ping_facts as qp
from netconsole.repositories import v2_persistent_heartbeat_facts as hb

SITE = 12
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
QP_INSERT = "INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
HB_INSERT = "INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def digest(value):
    return sha256(str(value).encode("ascii")).hexdigest()


def target(i):
    device = i % 1000 + 1
    backup = i % 7 == 0
    return device, device * 2 + int(backup), "BACKUP" if backup else "PRIMARY"


def qp_rows(session):
    device, address, role = target(session)
    launch = digest(f"launch:{session}")[:32]
    run_sha = digest(f"synthetic-qp-run:{session}")
    for seq in range(3):
        received = (START + timedelta(seconds=session * 2, milliseconds=seq * 100)).isoformat(timespec="milliseconds")
        reply = (session + seq) % 17 != 0
        yield (session, seq, SITE, session, 1, 1, device, address, role, received,
               "REPLY" if reply else "NO_REPLY", (session % 90 + seq) / 10 if reply else None,
               digest(f"synthetic-qp-receipt:{session}:{seq}"), run_sha, launch)


def hb_row(i):
    run, seq = (i - 1) // 32 + 1, (i - 1) % 32 + 1
    device, address, role = target(run)
    received = (START + timedelta(seconds=i * 2)).isoformat(timespec="milliseconds")
    reply = i % 17 != 0
    return (run, seq, SITE, 1, 1, device, address, role, f"192.0.2.{device % 250 + 1}",
            received, seq - 1, "REPLY" if reply else "NO_REPLY", i % 90 / 10 if reply else None, 500,
            digest(f"synthetic-hb-receipt:{run}:{seq}"))


def prepare_qp(session):
    rows = tuple(qp_rows(session))
    admitted = AdmittedQuickPing(SITE, session, session, session)
    device, address, role = target(session)
    request = QuickPingAdmission(SITE, session, 1, 1, device, address, role)
    return rows, admitted, request, qp._facts_content_sha256(rows)


def query_qp(site, prepared):
    rows, admitted, request, witness = prepared
    return qp._read_published_facts(site, admitted, request, rows[0][-1], expected_facts_sha256=witness)


def verify_qp(got, prepared):
    rows = prepared[0]
    assert [(row.probe_sequence, row.received_at, row.outcome, row.rtt_ms, row.receipt_sha256) for row in got] == [
        (row[1], row[9], row[10], row[11], row[12]) for row in rows
    ]


def query_hb(site, row):
    return hb.read_native_heartbeat_fact(site, row[:2], row)


def verify_hb(got, row):
    assert got == (row,)


def io_counts():
    values = dict(line.split(": ", 1) for line in Path("/proc/self/io").read_text().splitlines())
    return {key: int(values[key]) for key in ("read_bytes", "write_bytes", "cancelled_write_bytes")}


def io_delta(before):
    after = io_counts()
    return {key: after[key] - value for key, value in before.items()}


def milliseconds(start):
    return (perf_counter_ns() - start) / 1e6


def metrics(times, cp, rows):
    ordered = sorted(times)
    def quantile(p):
        return round(ordered[max(0, math.ceil(len(ordered) * p) - 1)], 5)
    elapsed = sum(times)
    return {"samples": len(times), "p50_ms": quantile(.5), "p95_ms": quantile(.95),
            "p99_ms": quantile(.99), "cpu_ms": round(cp / 1e6, 3),
            "ops_per_s": round(len(times) * 1e3 / elapsed, 1),
            "fact_rows_per_s": round(len(times) * rows * 1e3 / elapsed, 1)}


def measure(samples, fn, rows, verify=lambda _got, _arg: None):
    times = []
    cp = process_time_ns()
    before_io = io_counts()
    for arg in samples:
        start = perf_counter_ns()
        got = fn(arg)
        times.append(milliseconds(start))
        verify(got, arg)
    return {**metrics(times, process_time_ns() - cp, rows), "process_io_bytes": io_delta(before_io)}


# Candidate only: precompute fixed schema text (never cache mutable DB metadata).
# Original equality, parameterization, trigger check, exceptions and transaction
# semantics remain exactly the same. Embedded experiment, not product change.
NORMALIZED = {domain: (table, re.sub(r"\s+", " ", ddl))
              for domain, (table, ddl) in _FORMAL_QUICK_PING_SCHEMA.items()}


def candidate_verify(db, domain):
    table, ddl = NORMALIZED[domain]
    schema = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
    if schema is None or re.sub(r"\s+", " ", schema[0]) != ddl:
        raise ValueError(f"Quick Ping {domain} schema not independently provisioned; existing data was not upgraded")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,)).fetchone():
        raise ValueError(f"Quick Ping {domain} schema cannot contain triggers")


def ab_read(site, sessions):
    original = qp._verify_formal_quick_ping_schema
    times = [[], []]
    cpu = [0, 0]
    output_hashes = [sha256(), sha256()]
    before_io = io_counts()
    try:
        for i, session in enumerate(sessions):
            # Alternate order, same selected keys, same database, full existing validation.
            for variant in ((0, 1) if i % 2 == 0 else (1, 0)):
                qp._verify_formal_quick_ping_schema = (original, candidate_verify)[variant]
                start, cp = perf_counter_ns(), process_time_ns()
                got = query_qp(site, session)
                times[variant].append(milliseconds(start))
                cpu[variant] += process_time_ns() - cp
                verify_qp(got, session)
                output_hashes[variant].update(repr(got).encode("utf-8"))
    finally:
        qp._verify_formal_quick_ping_schema = original
    a, b = [item.hexdigest() for item in output_hashes]
    assert a == b
    return {"baseline": metrics(times[0], cpu[0], 3), "candidate": metrics(times[1], cpu[1], 3),
            "identical_digest": a, "combined_process_io_bytes": io_delta(before_io)}


def profile(samples, fn):
    profiler = cProfile.Profile()
    profiler.enable()
    for sample in samples:
        fn(sample)
    profiler.disable()
    stats = pstats.Stats(profiler)
    ordered = sorted(stats.stats.items(), key=lambda item: item[1][2], reverse=True)
    return {"samples": len(samples), "profiled_total_s": round(stats.total_tt, 6),
            "top_exclusive": [{"function": f"{Path(file).name}:{line} {name}", "calls": data[1],
                               "self_s": round(data[2], 6), "cumulative_s": round(data[3], 6)}
                              for (file, line, name), data in ordered[:10]]}


def run(folder, qp_sessions, hb_rows_count, reads, writes):
    folder.mkdir()
    _build_integer_site(folder, SITE, include_formal_quick_ping=True, include_formal_heartbeat=True)
    history = folder / "history.sqlite3"
    site = _ReadOnlySite(folder, SITE, Event())
    with closing(sqlite3.connect(history)) as db:
        db.execute("PRAGMA synchronous=FULL")
        start = perf_counter_ns()
        for begin in range(1, qp_sessions + 1, 1024):
            with db:
                db.executemany(QP_INSERT, (row for session in range(begin, min(qp_sessions + 1, begin + 1024)) for row in qp_rows(session)))
        for begin in range(1, hb_rows_count + 1, 3072):
            with db:
                db.executemany(HB_INSERT, (hb_row(i) for i in range(begin, min(hb_rows_count + 1, begin + 3072))))
        seed_ms = milliseconds(start)
        assert db.execute("SELECT COUNT(*) FROM quick_ping_facts").fetchone() == (qp_sessions * 3,)
        assert db.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone() == (hb_rows_count,)
        plans = {"quick_ping_exact": db.execute("EXPLAIN QUERY PLAN " + qp._SELECT, (1,)).fetchall(),
                 "heartbeat_exact": db.execute("EXPLAIN QUERY PLAN SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=? LIMIT 2", (1, 1)).fetchall()}
    initial_bytes = history.stat().st_size
    rng = random.Random(69417)
    sessions = [prepare_qp(rng.randint(1, qp_sessions)) for _ in range(reads)]
    heartbeat = [hb_row(rng.randint(1, hb_rows_count)) for _ in range(reads)]
    qp_writes = [tuple(qp_rows(i)) for i in range(qp_sessions + 1, qp_sessions + writes + 1)]
    hb_writes = [hb_row(i) for i in range(hb_rows_count + 1, hb_rows_count + writes + 1)]
    result = {
        "quick_ping_rows": qp_sessions * 3, "heartbeat_rows": hb_rows_count, "history_bytes_before_writes": initial_bytes,
        "seed_ms_excluded_from_latency": round(seed_ms, 3), "query_plans": plans,
        "qp_exact_read_ab": ab_read(site, sessions),
        "hb_exact_read": measure(heartbeat, lambda row: query_hb(site, row), 1,
            verify_hb),
        "qp_publish_3": measure(qp_writes,
            lambda rows: qp._publish_verified_facts(site, history, rows[0][0], rows), 3),
        "hb_publish_1": measure(hb_writes,
            lambda row: hb.publish_native_heartbeat_fact(site, history, row[:2], row), 1),
        "qp_read_profile": profile(sessions[:200], lambda prepared: query_qp(site, prepared)),
        "hb_read_profile": profile(heartbeat[:200], lambda row: query_hb(site, row)),
    }
    for i in range(qp_sessions + 1, qp_sessions + writes + 1):
        prepared = prepare_qp(i)
        verify_qp(query_qp(site, prepared), prepared)
    for i in range(hb_rows_count + 1, hb_rows_count + writes + 1):
        row = hb_row(i)
        assert query_hb(site, row) == (row,)
    with closing(sqlite3.connect(history)) as db:
        assert db.execute("SELECT COUNT(*) FROM quick_ping_facts").fetchone() == ((qp_sessions + writes) * 3,)
        assert db.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone() == (hb_rows_count + writes,)
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    result.update(history_bytes_after_writes=history.stat().st_size, integrity="PASS",
                  process_max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return result



def run_heartbeat_selection(folder, reads):
    """Compare actual exact per-slot repository read vs one bounded snapshot."""
    folder.mkdir()
    _build_integer_site(folder, SITE, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    site = _ReadOnlySite(folder, SITE, Event())
    # Generate roughly 500k unrelated observations; two RAW_ONLY slots in
    # every selected 32-slot run deliberately have no committed Fact.
    count = 500000
    runs = count // 32
    rng = random.Random(44912)
    requested_runs = [rng.randint(1, runs) for _ in range(reads)]
    selected_runs = set(requested_runs)

    def raw_only(row):
        return row[0] in selected_runs and row[1] in (7, 23)

    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        for begin in range(1, count + 1, 3072):
            with db:
                db.executemany(HB_INSERT, (row for row in (
                    hb_row(i) for i in range(begin, min(count + 1, begin + 3072))
                ) if not raw_only(row)))
        rows = db.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone()[0]
        assert rows == count - 2 * len(selected_runs)
    times, cpu = [[], []], [0, 0]
    digests = [sha256(), sha256()]
    io_before = io_counts()
    for i, run_id in enumerate(requested_runs):
        selected = tuple((row[:2], None if raw_only(row) else row) for row in (
            hb_row(j) for j in range((run_id - 1) * 32 + 1, run_id * 32 + 1)
        ))
        expected = tuple(() if row is None else (row,) for _key, row in selected)
        for variant in ((0, 1) if i % 2 == 0 else (1, 0)):
            start, cp = perf_counter_ns(), process_time_ns()
            if variant == 0:
                actual = tuple(hb.read_native_heartbeat_fact(site, key, row) for key, row in selected)
            else:
                actual = hb.read_native_heartbeat_facts(site, selected)
            times[variant].append(milliseconds(start))
            cpu[variant] += process_time_ns() - cp
            assert actual == expected
            digests[variant].update(repr(actual).encode("utf-8"))
    a, b = [item.hexdigest() for item in digests]
    assert a == b
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone() == (rows,)
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    return {
        "history_rows": rows, "history_bytes": path.stat().st_size, "selection_slots": 32,
        "fact_rows_per_selection": 30, "raw_only_slots_per_selection": 2,
        "baseline": metrics(times[0], cpu[0], 30), "candidate": metrics(times[1], cpu[1], 30),
        "identical_digest": a, "combined_process_io_bytes": io_delta(io_before),
        "process_max_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "integrity": "PASS", "scope": "Same 32-slot exact selection; repository read only. Baseline 32 separate read-only connections, candidate one read-only transaction. No cache, real Raw bytes or native Windows authority benchmark."
    }


def run_history_range(folder, volume, reads):
    """Indexed real metadata page vs a same-data hypothetical scan, not old product."""
    folder.mkdir()
    _build_integer_site(folder, SITE, include_formal_quick_ping=True, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    site = _ReadOnlySite(folder, SITE, Event())
    offsets = (timezone.utc, timezone(timedelta(hours=8)), timezone(timedelta(hours=-5)))

    def with_offset(row, n):
        stamp = datetime.fromisoformat(row[9]).astimezone(offsets[n % 3]).isoformat(timespec="milliseconds")
        return (*row[:9], stamp, *row[10:])

    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        started = perf_counter_ns()
        sessions = (volume + 2) // 3
        for begin in range(1, sessions + 1, 1024):
            with db:
                db.executemany(QP_INSERT, (with_offset(row, session + row[1])
                    for session in range(begin, min(sessions + 1, begin + 1024)) for row in qp_rows(session)))
        for begin in range(1, volume + 1, 3072):
            with db:
                db.executemany(HB_INSERT, (with_offset(hb_row(i), i) for i in range(begin, min(volume + 1, begin + 3072))))
        seed_ms = milliseconds(started)
    size = path.stat().st_size
    device, address, role = target(17)
    result = {"history_bytes_with_indexes": size, "heartbeat_rows": volume, "quick_ping_rows": sessions * 3,
              "seed_ms_with_indexes": round(seed_ms, 3)}
    for kind in ("QUICK_PING", "HEARTBEAT"):
        table, index, _ddl, key, seq, task, launch = history_index._KINDS[kind]
        expr = history_index._HISTORY_RECEIVED_MS
        window = HistoryIndexSelection(kind, device, address, role,
                                       history_utc_millis(START.isoformat()),
                                       history_utc_millis((START + timedelta(days=14)).isoformat()))
        fields = f"{key},{seq},site_id,source_id,generation_id,device_id,address_id,role,received_at,{expr},{task},{launch}"
        predicate = f"WHERE device_id=? AND address_id=? AND role=? AND {expr}>=? AND {expr}<?"
        args = (device, address, role, history_epoch_millis(window.received_from), history_epoch_millis(window.received_before))
        scan = f"SELECT {fields} FROM {table} NOT INDEXED {predicate}"
        order = f" ORDER BY {expr},{key},{seq}"
        indexed = scan.replace("NOT INDEXED", f"INDEXED BY {index}")
        with closing(site._open("history")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            expected = tuple(history_index._item_from_row(row) for row in db.execute(scan + order, args))
            plans = {"scan": db.execute("EXPLAIN QUERY PLAN " + scan + order + " LIMIT 33", args).fetchall(),
                     "indexed": db.execute("EXPLAIN QUERY PLAN " + indexed + order + " LIMIT 33", args).fetchall()}
            assert len(expected) > 32
        times, cpu = [[], []], [0, 0]
        hashes = [sha256(), sha256()]
        positions = [0, len(expected) // 2, max(0, len(expected) - 20)]
        for i in range(reads):
            position = positions[i % len(positions)]
            cursor = expected[position - 1].cursor() if position else None
            params = args
            where = ""
            if cursor is not None:
                where = f" AND ({expr},{key},{seq})>(?,?,?)"
                ms = history_epoch_millis(cursor.received_utc)
                params = (*args[:3], ms, args[4], ms, cursor.collection_id, cursor.sequence)
            for variant in ((0, 1) if i % 2 == 0 else (1, 0)):
                cp, start = process_time_ns(), perf_counter_ns()
                if variant == 0:
                    with closing(site._open("history")) as db:
                        db.execute("PRAGMA trusted_schema=OFF")
                        data = db.execute(scan + where + order + " LIMIT 33", params).fetchall()
                    actual = tuple(history_index._item_from_row(row) for row in data[:32]), len(data) > 32
                else:
                    actual = history_index.read_history_index(site, window, after=cursor, limit=32)
                times[variant].append(milliseconds(start))
                cpu[variant] += process_time_ns() - cp
                assert actual == (expected[position:position + 32], position + 32 < len(expected))
                hashes[variant].update(repr(actual).encode("utf-8"))
        assert hashes[0].hexdigest() == hashes[1].hexdigest()
        page_sizes = [len(expected[p:p + 32]) for p in positions]
        averages = sum(page_sizes[i % 3] for i in range(reads)) / reads
        result[kind] = {"matched_rows": len(expected), "page_sizes": page_sizes,
                        "scan": metrics(times[0], cpu[0], averages),
                        "indexed": metrics(times[1], cpu[1], averages), "identical_digest": hashes[0].hexdigest(),
                        "query_plans": plans}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        db.execute("DROP INDEX quick_ping_history_range")
        db.execute("DROP INDEX heartbeat_history_range")
        db.commit()
        db.execute("VACUUM")
    result["history_bytes_after_drop_and_vacuum"] = path.stat().st_size
    result["index_and_layout_delta_bytes"] = size - path.stat().st_size
    result["integrity"] = "PASS"
    result["process_max_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result


def run_history_upgrade(folder):
    """Actual index-only transaction expense on 100k synthetic formal rows."""
    folder.mkdir()
    _build_integer_site(folder, SITE, include_formal_quick_ping=True, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    site = _ReadOnlySite(folder, SITE, Event())
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP INDEX heartbeat_history_range")
        db.execute("DROP INDEX quick_ping_history_range")
        db.commit()
        for begin in range(1, 16668, 1024):
            with db:
                db.executemany(QP_INSERT, (row for session in range(begin, min(16668, begin+1024))
                                          for row in qp_rows(session)))
        for begin in range(1, 50001, 3072):
            with db:
                db.executemany(HB_INSERT, (hb_row(i) for i in range(begin, min(50001, begin+3072))))
    backup_folder = folder.parent / "history-backup"
    backup_folder.mkdir()
    backup_path = backup_folder / path.name
    shutil.copyfile(path, backup_path)

    def fingerprint(file):
        digest = sha256()
        with file.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    size_before = path.stat().st_size
    backup_bytes = fingerprint(backup_path)
    kinds = ("HEARTBEAT", "QUICK_PING")
    started = perf_counter_ns()
    backup = history_upgrade.read_history_logical_snapshot(_ReadOnlySite(backup_folder, SITE, Event()), kinds)
    backup_ms = milliseconds(started)
    io_before, started, cpu = io_counts(), perf_counter_ns(), process_time_ns()
    result = history_upgrade._upgrade_history_indexes(site, path, kinds, backup=backup,
                                      require_original_backup_bytes=lambda: fingerprint(path) == backup_bytes)
    elapsed, cpu_ms, io = milliseconds(started), (process_time_ns()-cpu)/1e6, io_delta(io_before)
    after_bytes = fingerprint(path)
    started = perf_counter_ns()
    repeated = history_upgrade._upgrade_history_indexes(site, path, kinds, backup=backup,
                                      require_original_backup_bytes=lambda: False)
    repeat_ms = milliseconds(started)
    assert result.logical == backup == repeated.logical and not repeated.created
    assert fingerprint(path) == after_bytes and fingerprint(backup_path) == backup_bytes
    return {"backup_snapshot_ms": round(backup_ms,3), "upgrade_ms": round(elapsed,3),
            "upgrade_cpu_ms": round(cpu_ms,3), "repeated_no_op_ms": round(repeat_ms,3),
            "process_io_bytes": io, "process_max_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "history_bytes_before": size_before, "history_bytes_after": path.stat().st_size,
            "logical_sha256": result.logical.digest, "rows": dict(result.logical.row_counts),
            "created": result.created, "schema_cookie_before": result.schema_version_before,
            "schema_cookie_after": result.schema_version_after, "backup_and_repeat_byte_equality": True,
            "integrity": "PASS", "scope": "Linux actual repository transaction; synthetic History copy, separate native stopped/backup and failure behavior verified by portable native fixture. Not ROG DATA or power-loss evidence."}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reads", type=int, default=1000)
    parser.add_argument("--writes", type=int, default=100)
    parser.add_argument("--history-upgrade-only", action="store_true",
                        help="Measure actual stopped index-only repository transaction on synthetic History")
    parser.add_argument("--history-range-only", action="store_true",
                        help="Measure actual indexed metadata range vs equivalent hypothetical scan")
    parser.add_argument("--heartbeat-selections-only", action="store_true",
                        help="Compare the real bounded 32-slot exact History read on a fresh synthetic store")
    args = parser.parse_args()
    if (platform.system() != "Linux" or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or not 50 <= args.reads <= 5000 or not 10 <= args.writes <= 200):
        raise SystemExit("Require Linux TEST, production write denial and bounded sample counts")
    checkout = Path(__file__).resolve().parents[2]
    root = safe_path(test_data_root_base(checkout) / "_runs" / "history-perf-synthetic")
    root.mkdir(parents=True, exist_ok=True)
    git = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=checkout).strip()
    report = {"commit": git, "kernel": platform.platform(), "python": platform.python_version(),
              "sqlite": sqlite3.sqlite_version, "cpu_count": os.cpu_count(),
              "scope": "Repository calls with new SQLite connection each read and FULL/DELETE commit, OS filesystem cache uncontrolled; not Windows native Raw or real devices / end-to-end. Deterministic synthetic receipt strings, exact Fact content validated; same database for read A/B. Timed calls exclude synthetic argument construction and output digest/outer equality checks. Linux /proc/self/io bytes are process-attributed filesystem I/O, not physical device telemetry."}
    with tempfile.TemporaryDirectory(prefix="history-", dir=root) as temp:
        if args.history_upgrade_only:
            report["scope"] = "Actual index-only repository transaction and exact logical/byte repeat verification on generated History; no native Windows or actual DATA."
            report["history_upgrade"] = run_history_upgrade(Path(temp) / "upgrade")
        elif args.history_range_only:
            report["scope"] = ("Same generated History and exact absolute offset-aware target/range/cursor metadata. "
                               "Baseline is an equivalent hypothetical SQL scan, not a pre-existing product route. "
                               "Candidate actual repository includes scope/index verification; no native Windows/Raw/device timing. "
                               "OS filesystem cache uncontrolled; storage delta includes VACUUM layout.")
            report["100k_per_kind"] = run_history_range(Path(temp) / "range100k", 100000, args.reads)
            report["500k_per_kind"] = run_history_range(Path(temp) / "range500k", 500000, args.reads)
        elif args.heartbeat_selections_only:
            report["heartbeat_selection"] = run_heartbeat_selection(Path(temp) / "hb-selection", args.reads)
        else:
            report["100k"] = run(Path(temp) / "100k", 16667, 50000, args.reads, args.writes)
            report["1m"] = run(Path(temp) / "1m", 166667, 500000, args.reads, args.writes)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
