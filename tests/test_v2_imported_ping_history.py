from contextlib import closing
from dataclasses import asdict, replace
from gzip import compress
from hashlib import sha256
import json
import os
from pathlib import Path
from subprocess import run
import sys

import pytest

from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.repositories import v2_imported_ping_history as history
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, initialize_integer_site


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    return initialize_integer_site(tmp_path, 81)


def _quick(stamp="2026-12-09T08:00:00", *, seq=0, ok=None, rtt=None):
    target = "192.0.2.45"
    sample = FpingV5Sample(stamp, target, seq, ok, rtt, 500, 56, "", "fping_v5_json", "result", {})
    return {
        "report_schema": 2, "quick_ping_run_id": "quick-ping-1", "site_id": "site-a", "target_ip": target,
        "train_id": "vehicle", "train_no": "01", "mr_id": "unknown-old-device", "mr_name": "车载设备",
        "mr_role": "A", "address_role": "BACKUP", "received_at": stamp, "sample": sample.as_dict(),
    }


def _heartbeat(*, seq=0, ok=False, rtt=None):
    stamp = "2026-12-09T08:00:00.003+08:00"
    return {
        "report_schema": 2, "automation_run_id": "heartbeat-resident", "site_id": "site-a",
        "target_ip": "192.0.2.46", "sample_id": f"heartbeat-resident:192.0.2.46:1:{seq}:{stamp}", "ts": stamp,
        "mr_role": "A", "seq": seq, "ok": ok, "rtt_ms": rtt, "warmup_ignored": True,
        "_heartbeat_projection": {"issue": "Heartbeat state unavailable at collection"},
    }


def _raw(*rows):
    return b"".join(json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n" for row in rows)


def _approval(raw, kind="QUICK_PING", *, name="export-001", site=81):
    return history.V1PingHistoryApproval(
        site, kind, "verified-operator", "site-a", "quick-ping-1" if kind == "QUICK_PING" else "heartbeat-resident",
        name, sha256(raw).hexdigest(), len(raw), raw.count(b"\n"),
    )


def _rows(site):
    with closing(site._open("history")) as db:
        return db.execute(
            "SELECT ordinal,byte_offset,byte_length,line_digest,address_role,recorded_time,recorded_utc,"
            "legacy_sample_id,probe_sequence,ok,rtt_ms,warmup_ignored "
            "FROM imported_v1_ping_samples ORDER BY segment_id,ordinal"
        ).fetchall()


def test_two_real_writer_shapes_persist_exact_raw_and_historical_facts(site):
    quick = _raw(_quick(), _quick("2026-12-09T08:00:01.123+08:00", seq=1, ok=True, rtt=0.2))
    heartbeat = _raw(_heartbeat())
    ping, beat = _approval(quick), _approval(heartbeat, "HEARTBEAT")
    first = history.adopt_v1_ping_history(site, ping, quick)
    second = history.adopt_v1_ping_history(site, beat, heartbeat)
    assert first.inserted and second.inserted and first.segment_id != second.segment_id
    assert history.read_v1_ping_history(site, ping) == quick
    assert history.read_v1_ping_history(site, beat) == heartbeat
    assert (site.directory / "raw" / f"v1-ping-history-{ping.sha256}.ndjson").read_bytes() == quick
    a, b, c = _rows(site)
    line = quick.splitlines(keepends=True)[0]
    assert a == (1, 0, len(line), sha256(line).hexdigest(), "BACKUP", "2026-12-09T08:00:00",
                 None, None, 0, None, None, None)
    assert b[0:2] == (2, len(line))
    assert b[4:] == ("BACKUP", "2026-12-09T08:00:01.123+08:00", "2026-12-09T00:00:01.123Z", None, 1, 1, 0.2, None)
    assert c[4:] == (None, "2026-12-09T08:00:00.003+08:00", "2026-12-09T00:00:00.003Z",
                     _heartbeat()["sample_id"], 0, 0, None, 1)
    page, more = history.query_v1_ping_history(site, ping, limit=1)
    assert more and page[0].ordinal == 1 and page[0].reported_ok is None
    page, more = history.query_v1_ping_history(site, ping, after_ordinal=page[0].ordinal, limit=1)
    assert not more and page[0].ordinal == 2 and page[0].rtt_ms == 0.2
    assert history.query_v1_ping_history(site, ping, after_ordinal=page[0].ordinal) == ((), False)
    with pytest.raises(ValueError, match="invalid V1 ping History page"):
        history.query_v1_ping_history(site, ping, after_ordinal=3)
    assert history.adopt_v1_ping_history(site, ping, quick) == replace(first, inserted=False)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
    with closing(site._open("history")) as db:
        assert set(row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")) & {
            "quick_ping_facts", "heartbeat_facts",
        } == set()


@pytest.mark.parametrize("invalid", ["other-site", "bad-tail", "wrong-type", "not-heartbeat", "duplicate-json", "wrong-pin"])
def test_rejects_entire_bad_segment_before_any_storage(site, invalid):
    profile = "QUICK_PING"
    if invalid == "other-site":
        raw = _raw(_quick(), {**_quick(), "site_id": "site-b"})
    elif invalid == "bad-tail":
        raw = _raw(_quick()) + b"{\n"
    elif invalid == "wrong-type":
        raw = _raw(_heartbeat())
    elif invalid == "not-heartbeat":
        profile = "HEARTBEAT"
        generic = _heartbeat()
        del generic["_heartbeat_projection"]
        raw = _raw(generic)
    elif invalid == "duplicate-json":
        raw = _raw(_quick()).replace(b'"site_id":', b'"site_id":"site-a","site_id":')
    else:
        raw = _raw(_quick())
    approval = _approval(raw, profile)
    if invalid == "wrong-pin":
        approval = replace(approval, sha256="0" * 64)
    with pytest.raises(ValueError, match="invalid V1|complete approved bytes"):
        history.adopt_v1_ping_history(site, approval, raw)
    assert list((site.directory / "raw").iterdir()) == []
    with closing(site._open("history")) as db:
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name LIKE 'imported_v1_ping_%'").fetchone() is None


def test_alias_conflict_and_readback_corruption_fail_closed(site):
    raw = _raw(_quick())
    approval = _approval(raw)
    receipt = history.adopt_v1_ping_history(site, approval, raw)
    with pytest.raises(ValueError, match="different pins"):
        history.adopt_v1_ping_history(site, replace(approval, source_name="second-name"), raw)
    divergent = _raw(_quick(ok=True, rtt=1))
    with pytest.raises(ValueError, match="different pins"):
        history.adopt_v1_ping_history(site, _approval(divergent), divergent)
    with closing(site._open("history", writable=True)) as db, db:
        db.execute("UPDATE imported_v1_ping_samples SET ok=1 WHERE segment_id=?", (receipt.segment_id,))
    with pytest.raises(ValueError, match="projection differs"):
        history.read_v1_ping_history(site, approval)
    with pytest.raises(ValueError, match="projection differs"):
        history.adopt_v1_ping_history(site, approval, raw)


def test_v1_files_with_same_basename_at_different_source_paths(site):
    raw = _raw(_quick())
    other = _raw(_quick(seq=12))
    for label, payload in (("target-1/hour.ndjson.gz", raw), ("target-2/hour.ndjson.gz", other)):
        assert history.adopt_v1_ping_history(site, _approval(payload, name=label), payload).inserted
    for label in ("../hour.ndjson.gz", "target-1//hour.ndjson.gz", "/hour.ndjson.gz"):
        with pytest.raises(ValueError, match="source name"):
            _approval(raw, name=label)


def test_v1_unicode_site_and_segment_name(site):
    raw = _raw({**_quick(), "site_id": "杭州地铁九号线"})
    approval = replace(_approval(raw, name="列车一/片段.ndjson.gz"), legacy_site="杭州地铁九号线")
    assert history.adopt_v1_ping_history(site, approval, raw).inserted
    assert history.read_v1_ping_history(site, approval) == raw


@pytest.mark.parametrize("kind,maker", [("QUICK_PING", _quick), ("HEARTBEAT", _heartbeat)])
def test_overlap_cannot_create_duplicate_history_facts(site, kind, maker):
    raw = _raw(maker())
    original = _approval(raw, kind)
    history.adopt_v1_ping_history(site, original, raw)
    overlap = _raw(maker(seq=6), {**maker(), "station": "new log enrichment"})
    with pytest.raises(ValueError, match="overlapping or ambiguous"):
        history.adopt_v1_ping_history(site, _approval(overlap, kind, name="different-segment"), overlap)
    assert len(_rows(site)) == 1
    assert len(list((site.directory / "raw").iterdir())) == 1
    within = _raw(maker(seq=3), maker(seq=3))
    with pytest.raises(ValueError, match="overlapping or ambiguous"):
        history.adopt_v1_ping_history(site, _approval(within, kind, name="duplicated-within-segment"), within)


def test_retries_after_history_rollback_without_rewriting_raw(site, monkeypatch):
    raw = _raw(_quick())
    approval = _approval(raw)
    original_verify = history._verify_rows

    def fault(*_args):
        raise RuntimeError("simulated fault before commit")

    monkeypatch.setattr(history, "_verify_rows", fault)
    with pytest.raises(RuntimeError, match="before commit"):
        history.adopt_v1_ping_history(site, approval, raw)
    raw_file = site.directory / "raw" / f"v1-ping-history-{approval.sha256}.ndjson"
    assert raw_file.read_bytes() == raw
    old_file = raw_file.stat()
    with pytest.raises(ValueError, match="schema is missing"):
        history.read_v1_ping_history(site, approval)
    monkeypatch.setattr(history, "_verify_rows", original_verify)
    assert history.adopt_v1_ping_history(site, approval, raw).inserted
    assert history.read_v1_ping_history(site, approval) == raw
    assert (raw_file.stat().st_ino, raw_file.stat().st_mtime_ns) == (old_file.st_ino, old_file.st_mtime_ns)


def test_reopens_delete_journal_after_process_exit(site):
    previous = _raw(_quick())
    raw = _raw(*(_heartbeat(seq=seq) for seq in range(30)))
    approval = _approval(raw, "HEARTBEAT")
    history.adopt_v1_ping_history(site, _approval(previous), previous)
    child = """
import json, os, sys
from pathlib import Path
from netconsole.repositories import v2_imported_ping_history as h
from netconsole.repositories.v2_integer_foundation import IntegerSite

def fault(*_args):
    os._exit(73)

h._verify_rows = fault
request = json.load(sys.stdin)
h.adopt_v1_ping_history(IntegerSite(Path(request['root']), 81),
                        h.V1PingHistoryApproval(**request['approval']), bytes.fromhex(request['raw']))
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    process = run(
        [sys.executable, "-B", "-c", child], env=env, capture_output=True, text=True, check=False,
        input=json.dumps({"root": str(site.root), "approval": asdict(approval), "raw": raw.hex()}),
        timeout=30,
    )
    assert process.returncode == 73, process.stderr
    journal = site.directory / "history.sqlite3-journal"
    assert journal.is_file() and journal.stat().st_size > 0
    raw_file = site.directory / "raw" / f"v1-ping-history-{approval.sha256}.ndjson"
    before = raw_file.stat()
    with pytest.raises(ValueError, match="closed, checkpointed"):
        history.read_v1_ping_history(site, approval)
    assert history.adopt_v1_ping_history(site, approval, raw).inserted
    assert not journal.exists()
    assert history.read_v1_ping_history(site, approval) == raw
    assert history.read_v1_ping_history(site, _approval(previous)) == previous
    assert (raw_file.stat().st_ino, raw_file.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


@pytest.mark.parametrize("suffix", ["-wal", "-shm"])
def test_recovery_never_adopts_wal_or_shm_sidecars(site, suffix):
    raw = _raw(_quick())
    sidecar = site.directory / ("history.sqlite3" + suffix)
    sidecar.write_bytes(b"unowned sidecar")
    try:
        with pytest.raises(ValueError, match="cannot recover a WAL or SHM"):
            history.adopt_v1_ping_history(site, _approval(raw), raw)
        assert sidecar.read_bytes() == b"unowned sidecar"
    finally:
        sidecar.unlink()


def test_only_explicit_isolated_site_and_exact_scope_allowed(site, monkeypatch):
    raw = _raw(_quick())
    with pytest.raises(PermissionError):
        history.adopt_v1_ping_history(site, _approval(raw, site=82), raw)
    with pytest.raises(PermissionError):
        history.adopt_v1_ping_history(PersistentIntegerSite(site.root, site.site_id), _approval(raw), raw)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated TEST run"):
        history.adopt_v1_ping_history(site, _approval(raw), raw)


def test_v1_gzip_preflight_verifies_closed_segment_and_both_hashes(site):
    raw = _raw(_quick())
    approval = _approval(raw)
    compressed = compress(raw, mtime=0)
    digest = sha256(compressed).hexdigest()
    assert history.decode_v1_ping_history_gzip(compressed, approval, compressed_sha256=digest) == raw
    with pytest.raises(ValueError, match="compressed history differs"):
        history.decode_v1_ping_history_gzip(compressed, approval, compressed_sha256="0" * 64)
    for altered in (compressed[:-2], compressed + compress(raw, mtime=0)):
        with pytest.raises(ValueError, match="gzip stream|complete approved bytes"):
            history.decode_v1_ping_history_gzip(altered, approval, compressed_sha256=sha256(altered).hexdigest())
    assert not tuple((site.directory / "raw").iterdir())
