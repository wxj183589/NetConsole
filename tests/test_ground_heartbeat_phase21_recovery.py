from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.heartbeat_recovery import recover_heartbeat_projections
from netconsole.services.ground_unattended.syslog_runtime import RawStreamWriter, recover_raw_files


RUN = "heartbeat-resident"
SITE = "isolated"
MR = "mr-1"
TRAIN = "train-1"
IP = "127.0.0.1"
START = datetime(2026, 12, 1, 23, 59, 58, tzinfo=timezone.utc)


def _raw(probe: int, at: datetime) -> dict:
    sample_id = f"fixture-{probe}"
    event_key = f"heartbeat:{MR}:{IP}:episode"
    stamp = at.isoformat()
    action = ("OPEN", "UPDATE", "UPDATE", "RECOVER")[probe]
    status = ("OFFLINE_PENDING", "OFFLINE_PENDING", "OFFLINE", "ONLINE")[probe]
    events = [] if probe < 2 else [{
        "run_id": RUN, "ts": stamp, "mr_id": MR, "train_id": TRAIN,
        "event_type": "mr_offline" if probe == 2 else "mr_recovered",
        "dedup_key": f"heartbeat:sample:{sample_id}:test",
        "details": {"sample_id": sample_id},
    }]
    return {
        "sample_id": sample_id, "ts": stamp, "site_id": SITE, "automation_run_id": RUN,
        "target_ip": IP, "mr_id": MR, "train_id": TRAIN, "mr_role": "CT", "ok": probe == 3,
        "_heartbeat_projection": {
            "snapshots": [{"entity_type": "MR", "entity_id": MR,
                           "snapshot": {"mr_uuid": MR, "status": status, "projection_order": probe + 1}}],
            "events": events,
            "loss": [{
                "event_key": event_key, "run_id": RUN, "action": action, "target_ip": IP,
                "train_id": TRAIN, "mr_id": MR, "mr_role": "CT", "started_at": START.isoformat(),
                "observed_at": stamp, "ended_at": stamp if probe == 3 else "",
                "recovered_at": stamp if probe == 3 else "",
                "duration_seconds": probe, "loss_count": min(probe + 1, 3),
                "sent_count": probe + 1, "success_count": int(probe == 3),
            }],
        },
    }


def _crash_worker(db: Path, boundary: str) -> None:
    import os

    repo = GroundUnattendedRepository(db, site_id=SITE)
    writer = RawStreamWriter(
        root=db.parent / "heartbeat", repository=repo, site_id=SITE, run_id=RUN, run_date="resident",
        data_type="ping", directory_name="fleet_ping",
    )
    rows = []
    for probe in range(4):
        at = START + timedelta(seconds=probe)
        raw = _raw(probe, at)
        file_id, line_number = writer.write(raw, at)
        rows.append({"file_id": file_id, "line_number": line_number,
                     "sample_id": raw["sample_id"], "projection": raw["_heartbeat_projection"]})
    writer.flush_through({row["file_id"]: row["line_number"] for row in rows}, durable=True)
    assert writer.flush_metadata()
    if boundary == "raw":
        os._exit(23)
    if boundary == "state":
        repo._insert_timeline_events = lambda *_: os._exit(23)
    elif boundary == "event":
        repo._apply_ping_loss_events = lambda *_, **_kw: os._exit(23)
    repo.apply_heartbeat_projections(RUN, rows)
    os._exit(23)


@pytest.mark.parametrize("boundary", ["raw", "state", "event", "commit"])
def test_projection_recovers_raw_state_events_and_cursor_after_process_exit(tmp_path: Path, boundary: str) -> None:
    db = tmp_path / "index.sqlite"
    repo = GroundUnattendedRepository(db, site_id=SITE)
    child = subprocess.run([
        sys.executable, "-c",
        "import runpy,sys; m=runpy.run_path(sys.argv[1]); m['_crash_worker'](m['Path'](sys.argv[2]),sys.argv[3])",
        str(Path(__file__).resolve()), str(db), boundary,
    ], timeout=20, check=False)
    assert child.returncode == 23
    assert bool(repo.heartbeat_projection_checkpoints(RUN)) == (boundary == "commit")
    assert bool(repo.list_heartbeat_snapshots(RUN)) == (boundary == "commit")
    assert bool(repo.list_events(RUN)) == (boundary == "commit")
    recover_raw_files(active_dir=tmp_path / "heartbeat", repository=repo, run_id=RUN)
    assert recover_heartbeat_projections(repo, RUN) == 4
    assert recover_heartbeat_projections(repo, RUN) == 4
    cursors = repo.heartbeat_projection_checkpoints(RUN)
    assert sorted(count for count, _ in cursors.values()) == [2, 2]
    events = repo.list_events(RUN)
    assert {event["details"]["sample_id"] for event in events} == {"fixture-2", "fixture-3"}
    assert len(events) == 2
    state = repo.list_heartbeat_snapshots(RUN)[0]["snapshot"]
    assert state["status"] == "ONLINE"
    assert "projection_order" not in state
    interval = repo.list_ping_loss_intervals(RUN)[0]
    assert (interval["state"], interval["loss_count"], interval["success_count"]) == ("RECOVERED", 3, 1)
    actual = []
    for segment in repo.list_raw_files_for_run(RUN):
        with (tmp_path / segment["relative_path"]).open(encoding="utf-8") as source:
            actual.extend(json.loads(line)["sample_id"] for line in source)
    assert sorted(actual) == [f"fixture-{index}" for index in range(4)]


def test_out_of_order_segments_and_invalid_rows_are_idempotent(tmp_path: Path) -> None:
    repo = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id=SITE)
    writer = RawStreamWriter(
        root=tmp_path / "heartbeat", repository=repo, site_id=SITE, run_id=RUN, run_date="resident",
        data_type="ping", directory_name="fleet_ping",
    )
    writer.write(_raw(3, START), START)
    later = START + timedelta(hours=1)
    invalid = _raw(1, later)
    invalid["_heartbeat_projection"]["loss"][0]["duration_seconds"] = "invalid"
    writer.write(invalid, later)
    writer.write(_raw(0, later), later)
    writer.close()
    assert writer.flush_metadata()
    assert recover_heartbeat_projections(repo, RUN) == 4
    assert recover_heartbeat_projections(repo, RUN) == 4
    [interval] = repo.list_ping_loss_intervals(RUN)
    assert (interval["state"], interval["sent_count"]) == ("RECOVERED", 4)
    assert {row["event_type"] for row in repo.list_events(RUN)} == {
        "mr_recovered", "heartbeat_projection_input_invalid",
    }
    assert sum(count for count, _ in repo.heartbeat_projection_checkpoints(RUN).values()) == 3

def test_duplicate_projection_batch_skips_writes_and_entity_selects(tmp_path: Path) -> None:
    repo = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id=SITE)
    rows = [
        {
            "file_id": "segment", "line_number": number, "sample_id": str(number),
            "projection": {"snapshots": [{
                "entity_type": "MR", "entity_id": str(number),
                "snapshot": {"status": "ONLINE", "projection_order": number},
            }]},
        }
        for number in range(1, 65)
    ]
    statements = []
    repo.set_transaction_observability(True)
    repo._trace_transaction_sql = statements.append
    assert repo.apply_heartbeat_projections(RUN, rows) == 64
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    affected = repo.transaction_metrics_snapshot()["transaction_rows_affected"]
    assert repo.apply_heartbeat_projections(RUN, rows) == 0
    assert repo.transaction_metrics_snapshot()["transaction_rows_affected"] == affected
