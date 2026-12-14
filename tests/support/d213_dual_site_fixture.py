"""Create a fresh, synthetic D2.13 Electron acceptance root."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.storage_manifest import prepare_storage_manifest
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.ping_loss import PingLossTracker
from netconsole.services.ground_unattended.quick_ping import (
    QuickPingConfig, QuickPingRun, QuickPingStats, QuickPingTarget,
)
from netconsole.services.mesh_catalog_index_service import MeshCatalogIndexService
from netconsole.services.rail_transit.mesh_analysis_query_service import MeshAnalysisQueryService
from netconsole.services.site_storage import SiteApplicationService
from tests.support.mesh_analysis_test_support import create_mesh_analysis_fixture

RUN_ID = "d213-identical-run"
PEER = "000000000010"
MR_ID = "12345678-1234-1234-1234-123456789abc"
SITES = ("synthetic-d213-a", "synthetic-d213-b")
MESH_ZONE = timezone(timedelta(hours=8))


def seed_ping(paths: PathResolver, site: str, start: datetime, count: int, offset: int) -> None:
    targets = (
        QuickPingTarget("192.0.2.10", "synthetic-train", MR_ID, "CT", train_no="01", mr_name=f"合成 CT {site}"),
        QuickPingTarget("192.0.2.11", "synthetic-train", "22345678-1234-1234-1234-123456789abc", "CW", train_no="01", mr_name=f"合成 CW {site}"),
    )
    run = QuickPingRun(
        RUN_ID, site, start.date().isoformat(), targets, QuickPingConfig(interval_ms=1000),
        state="COMPLETED", started_at=start.isoformat(),
        ended_at=(start + timedelta(seconds=count)).isoformat(),
    )
    output = paths.ground_unattended_root(site)
    loss_events = []
    for target, target_count in zip(targets, (count, count - 30), strict=True):
        tracker = PingLossTracker(f"quick_ping:{RUN_ID}:{target.target_ip}")
        identity = dict(run_id=RUN_ID, target_ip=target.target_ip, train_id=target.train_id, mr_id=target.mr_id, mr_role=target.mr_role)
        stats = QuickPingStats()
        run.target_stats[target.target_ip] = stats
        segment = output / "quick_ping" / run.run_date / RUN_ID / f"{target.target_ip}.ndjson"
        segment.parent.mkdir(parents=True, exist_ok=True)
        run.segment_paths.append(segment.relative_to(output).as_posix())
        with segment.open("x", encoding="utf-8") as handle:
            for idx in range(target_count):
                observed_at = start + timedelta(seconds=idx)
                stamp = observed_at.isoformat()
                ok = None if idx == 54 else not 51 <= idx <= 53
                rtt = (600 if idx == 50 else 10 + idx % 7) + offset if ok else None
                sample = FpingV5Sample(stamp, target.target_ip, idx + 1, ok, rtt, 1000, 64, "", "synthetic", "sample", {})
                stats.add(sample)
                run.stats.add(sample)
                tracker.enqueue_observation(loss_events, success=bool(ok), at=observed_at, fields=identity)
                handle.write(json.dumps({
                    "report_schema": 2, "site_id": site, "quick_ping_run_id": RUN_ID,
                    **target.__dict__, "received_at": stamp, "sample": sample.as_dict(),
                }, ensure_ascii=False) + "\n")
    repo = GroundUnattendedRepository(paths.ground_unattended_db_path(site), site_id=site)
    repo.initialize()
    repo.save_quick_ping_state(run.as_dict(), {
        "": run.stats.as_dict(), **{ip: stats.as_dict() for ip, stats in run.target_stats.items()},
    }, {})
    repo.apply_ping_loss_events(loss_events)


def seed_mesh(paths: PathResolver, site: str, start: datetime, count: int, offset: int) -> str:
    _, session, detail, raw, _ = create_mesh_analysis_fixture(paths.data_root, site=site)
    stamps = [(start + timedelta(seconds=i)).astimezone(MESH_ZONE).strftime("%Y-%m-%d %H:%M:%S.000") for i in range(count)]
    raw.write_text("".join(f"[{i}] {stamp} SYNTHETIC {site} MR-CT -> AP-01\n" for i, stamp in enumerate(stamps, 1)), encoding="utf-8")
    with closing(sqlite3.connect(detail)) as db, db:
        db.row_factory = sqlite3.Row
        template = dict(db.execute("SELECT * FROM mesh_links WHERE id=1").fetchone())
        columns = ",".join(template)
        placeholders = ",".join(f":{key}" for key in template)
        initial = [(stamp, i) for i, stamp in enumerate(stamps[:3], 1)]
        db.executemany("UPDATE samples SET sample_time=? WHERE id=?", initial)
        db.execute("UPDATE mesh_links SET sample_time=(SELECT sample_time FROM samples WHERE samples.id=mesh_links.sample_id), source_line_number=sample_id, local_rssi_db=local_rssi_db+?", (offset,))
        db.execute("DELETE FROM active_segments")
        db.executemany("UPDATE active_points SET sample_time=? WHERE id=?", initial)
        db.execute("UPDATE switch_events SET previous_sample_time=?, event_time=?, current_sample_time=? WHERE id=1", (stamps[0], stamps[1], stamps[1]))
        db.execute("UPDATE switch_events SET previous_sample_time=?, event_time=?, current_sample_time=? WHERE id=2", (stamps[1], stamps[2], stamps[2]))
        db.execute("UPDATE diagnosis_events SET event_time=?", (stamps[1],))
        db.executemany("INSERT INTO samples VALUES (?, 1, 1, ?, '')", [(i, stamp) for i, stamp in enumerate(stamps[3:], 4)])
        db.executemany(f"INSERT INTO mesh_links ({columns}) VALUES ({placeholders})", [
            dict(template, id=i+1, sample_id=i, record_seq=i+1, sample_time=stamp,
                 source_line_number=i, local_rssi_db=38+offset+i % 12)
            for i, stamp in enumerate(stamps[3:], 4)
        ])
    source_index = paths.mesh_mr_db_path(site, "列车01-MR-CT")
    with closing(sqlite3.connect(source_index)) as db, db:
        digest = hashlib.sha256(raw.read_bytes()).hexdigest()
        db.execute("ALTER TABLE source_files ADD COLUMN content_sha256 TEXT")
        db.execute("UPDATE source_files SET first_sample_time=?, last_sample_time=?, lines_read=?, records_parsed=?, parsed_db_size=?, file_size=?, sha256=?, content_sha256=?", (stamps[0], stamps[-1], count, count + 1, detail.stat().st_size, raw.stat().st_size, digest, digest))
    with closing(sqlite3.connect(paths.mesh_catalog_path(site))) as db, db:
        db.execute("UPDATE mr_profiles SET earliest_sample_time=?, latest_sample_time=?, sample_count=?, link_record_count=?", (stamps[0], stamps[-1], count, count+1))
    return session


def main() -> None:
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    repo_root = Path(__file__).resolve().parents[2]
    base = repo_root.parent / "test-data" / "NetConsole" / "_runs" / "d213-dual-site"
    if base.resolve() != base:
        raise RuntimeError("The fixture parent is redirected")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    paths = PathResolver(app_root=repo_root, data_root=root)
    prepare_storage_manifest(paths)
    sites = SiteApplicationService(paths)
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=45)
    expected = {}
    for site, count, links, offset, seconds in zip(SITES, (1215, 1345), (215, 245), (0, 47), (0, 15), strict=True):
        sites.create_site(site, f"合成 D2.13 {site[-1].upper()}", remark="SYNTHETIC_FIXTURE")
        first = start + timedelta(seconds=seconds)
        seed_ping(paths, site, first, count, offset)
        session = seed_mesh(paths, site, first, links + 1, offset)
        MeshCatalogIndexService(paths).rebuild_now(site)
        query = MeshAnalysisQueryService(paths, schedule_catalog_index=False)
        assert [row.session_id for row in query.list_analysis_sessions(site).items] == [session]
        assert query.list_link_details(site, session, peer_ap_mac=PEER, exact_ap=True).total == links
        expected[site] = {"quick_ping_samples": count, "mesh_links": links, "session_id": session, "from": first.isoformat(), "peak_rtt_ms": 600 + offset}
    sites.switch_site(SITES[0])
    evidence = {"classification": "SYNTHETIC_FIXTURE", "root": str(root), "run_id": RUN_ID, "peer_ap_mac": PEER, "sites": expected}
    (root / "synthetic-fixture.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
