"""Phase C synthetic storage/startup micro-benchmark.

This tool deliberately creates only disposable fixtures below the NetConsole
workspace. It never discovers or opens either real NetConsole data root.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = ROOT.parent
DEFAULT_OUTPUT = ROOT / "docs" / "research" / "nc-storage-startup-audit" / "phase-c-benchmark.json"
DEFAULT_PROFILE = ROOT / "docs" / "research" / "nc-storage-startup-audit" / "phase-c-startup-profile.jsonl"
TEMP_PARENT = WORKSPACE / "test-data" / "NetConsole" / "_runs" / "phase-c-storage-startup"
SITE_ID = "phase-c-synthetic"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from netconsole.core.database import Database  # noqa: E402
from netconsole.core.paths import PathResolver  # noqa: E402
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository  # noqa: E402
from netconsole.repositories.mesh_catalog_repository import MeshCatalogRepository  # noqa: E402
from netconsole.repositories.mesh_mr_repository import MeshMrRepository  # noqa: E402
from netconsole.models.mesh_log_models import MeshMrProfile  # noqa: E402
from netconsole.services.ground_unattended.quick_ping import QuickPingService  # noqa: E402
from netconsole.services.mesh_catalog_index_service import MeshCatalogIndexService  # noqa: E402
from netconsole.services.online_mr.query_service import OnlineMrQueryService  # noqa: E402
from netconsole.core.startup_detailed_profile import reset_startup_profile_for_tests  # noqa: E402


SCALES: dict[str, dict[str, int]] = {
    "small": {"device_rows": 100, "ground_rows": 100, "manifests": 10, "sessions": 10, "raw_lines": 1_000, "mesh_profiles": 1},
    "medium": {"device_rows": 1_000, "ground_rows": 1_000, "manifests": 50, "sessions": 50, "raw_lines": 5_000, "mesh_profiles": 3},
    "large": {"device_rows": 5_000, "ground_rows": 5_000, "manifests": 200, "sessions": 200, "raw_lines": 20_000, "mesh_profiles": 8},
}


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
    return round(ordered[index], 3)


def _summary(values: list[float]) -> dict[str, float]:
    return {
        "min_ms": round(min(values), 3),
        "p50_ms": round(statistics.median(values), 3),
        "p95_ms": _percentile(values, 0.95),
        "max_ms": round(max(values), 3),
    }


def _git_revision() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _sqlite_metrics(path: Path, table: str | None = None) -> dict[str, Any]:
    if not path.is_file():
        return {"path": path.as_posix(), "exists": False}
    with closing(sqlite3.connect(path)) as conn:
        metrics: dict[str, Any] = {
            "path": path.as_posix(),
            "exists": True,
            "bytes": path.stat().st_size,
            "page_count": int(conn.execute("PRAGMA page_count").fetchone()[0]),
            "page_size": int(conn.execute("PRAGMA page_size").fetchone()[0]),
            "freelist_count": int(conn.execute("PRAGMA freelist_count").fetchone()[0]),
            "journal_mode": str(conn.execute("PRAGMA journal_mode").fetchone()[0]),
        }
        if table:
            metrics["row_count"] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            order_clause = "started_at DESC, run_id DESC" if table == "ground_unattended_quick_ping_runs" else "updated_at DESC"
            metrics["query_plan"] = [
                list(row)
                for row in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE site_id=? ORDER BY {order_clause} LIMIT ?",
                    (SITE_ID, 25),
                )
            ]
        return metrics


def _file_metrics(path: Path) -> dict[str, Any]:
    return {"path": path.as_posix(), "exists": path.is_file(), "bytes": path.stat().st_size if path.is_file() else 0}


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _prepare_device_db(root: Path, rows: int) -> Path:
    path = root / "sites" / SITE_ID / "db" / "devices.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    Database(path).initialize()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS phase_c_device_facts (id INTEGER PRIMARY KEY, site_id TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_phase_c_device_facts_site_updated ON phase_c_device_facts(site_id, updated_at DESC)")
        existing = int(conn.execute("SELECT COUNT(*) FROM phase_c_device_facts").fetchone()[0])
        if existing < rows:
            conn.executemany(
                "INSERT INTO phase_c_device_facts(id, site_id, value, updated_at) VALUES (?, ?, ?, ?)",
                ((index, SITE_ID, f"device-{index:06d}", f"2026-12-11T00:{index % 60:02d}:00Z") for index in range(existing + 1, rows + 1)),
            )
        conn.commit()
    return path


def _prepare_ground_db(root: Path, rows: int) -> Path:
    path = root / "sites" / SITE_ID / "files" / "rail_transit" / "ground_unattended" / "index.sqlite"
    GroundUnattendedRepository(path, site_id=SITE_ID)
    with closing(sqlite3.connect(path)) as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO ground_unattended_quick_ping_runs(site_id, run_id, run_date, state, started_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ((SITE_ID, f"phase-c-run-{index:06d}", "2026-12-11", "COMPLETED", f"2026-12-11T00:{index % 60:02d}:00Z", f"2026-12-11T00:{index % 60:02d}:00Z") for index in range(rows)),
        )
        conn.commit()
    return path


def _prepare_quick_ping(root: Path, manifests: int) -> Path:
    output_root = root / "sites" / SITE_ID / "files" / "rail_transit" / "ground_unattended"
    manifest_root = output_root / "quick_ping" / "2026-12-11" / "runs"
    manifest_root.mkdir(parents=True, exist_ok=True)
    target = {
        "target_ip": "192.0.2.10",
        "train_id": "synthetic-train",
        "mr_id": "synthetic-mr",
        "address_role": "PRIMARY",
    }
    for index in range(manifests):
        payload = {
            "run_id": f"phase-c-manifest-{index:06d}",
            "site_id": SITE_ID,
            "run_date": "2026-12-11",
            "targets": [target],
            "config": {"interval_ms": 200, "timeout_ms": 1000, "packet_size": 64, "max_in_flight": 1},
            "state": "COMPLETED",
            "started_at": "2026-12-11T00:00:00+00:00",
            "ended_at": "2026-12-11T00:00:01+00:00",
            "stats": {},
            "target_stats": {"192.0.2.10": {}},
            "target_runtime": {"192.0.2.10": {"state": "COMPLETED"}},
            "segment_paths": [],
            "recent_samples": [],
        }
        _write_json(manifest_root / f"phase-c-manifest-{index:06d}.json", payload)
    return output_root


def _prepare_online_mr(root: Path, sessions: int) -> PathResolver:
    paths = PathResolver(data_root=root)
    for index in range(sessions):
        session = paths.online_mr_session_dir(SITE_ID, "synthetic-mr", f"session-{index:06d}")
        session.mkdir(parents=True, exist_ok=True)
        _write_json(
            session / "session_meta.json",
            {
                "session_id": session.name,
                "site": SITE_ID,
                "mr_id": "synthetic-mr",
                "mr_name": "synthetic-mr",
                "device_name": f"MR-{index:06d}",
                "status": "COMPLETED",
                "started_at": (datetime(2026, 12, 11) + timedelta(seconds=index)).isoformat(sep=" "),
                "ended_at": (datetime(2026, 12, 11) + timedelta(seconds=index + 1)).isoformat(sep=" "),
            },
        )
    return paths


def _prepare_mesh(root: Path, profiles: int) -> PathResolver:
    paths = PathResolver(data_root=root)
    catalog = MeshCatalogRepository(paths.mesh_catalog_path(SITE_ID))
    now = datetime(2026, 12, 11)
    for index in range(profiles):
        mr_id = f"synthetic-mr-{index:04d}"
        safe_name = f"synthetic-mr-{index:04d}"
        catalog.create_profile(
            MeshMrProfile(
                mr_id=mr_id,
                display_name=mr_id,
                safe_folder_name=safe_name,
                relative_folder_path=f"mr_raw_mesh/{safe_name}",
                created_at=now,
                updated_at=now,
            )
        )
        mesh_path = paths.mesh_mr_db_path(SITE_ID, safe_name)
        repository = MeshMrRepository(mesh_path, index_database=True)
        raw_path = paths.mesh_mr_raw_dir(SITE_ID, safe_name) / f"source-{index:04d}.log"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text("synthetic mesh source\n", encoding="utf-8")
        repository.insert_file_result(
            mr_id,
            raw_path,
            raw_path,
            f"{index + 1:064x}",
            raw_path.stat().st_size,
            now,
            "phase-c",
            "parsed",
            now,
            now,
            1,
            0,
            0,
            0,
            0,
            "",
            [],
            [],
            [],
        )
    return paths


def _prepare_raw(root: Path, lines: int) -> Path:
    path = root / "sites" / SITE_ID / "files" / "rail_transit" / "ground_unattended" / "active" / "2026-12-11" / "synthetic.ndjson"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for index in range(lines):
            handle.write(json.dumps({"ts": index, "kind": "synthetic", "value": index % 17}) + "\n")
    return path


def _measure(name: str, runs: int, function: Callable[[], dict[str, Any]], profile_handle: Any) -> dict[str, Any]:
    durations: list[float] = []
    run_metrics: list[dict[str, Any]] = []
    for run_index in range(1, runs + 1):
        correlation_id = f"phase-c-{name}-{run_index}-{uuid.uuid4().hex[:8]}"
        os.environ["NETCONSOLE_STARTUP_DETAILED_PROFILE"] = "1"
        os.environ["NETCONSOLE_STARTUP_CORRELATION_ID"] = correlation_id
        reset_startup_profile_for_tests()
        started = perf_counter()
        with redirect_stdout(profile_handle):
            metrics = function()
        duration_ms = (perf_counter() - started) * 1000
        durations.append(duration_ms)
        run_metrics.append({"run": run_index, "correlation_id": correlation_id, "duration_ms": round(duration_ms, 3), "metrics": metrics})
        profile_handle.flush()
    return {"status": "PASS", "runs": run_metrics, "summary": _summary(durations)}


def _device_operation(path: Path) -> dict[str, Any]:
    Database(path).initialize()
    with closing(sqlite3.connect(path)) as conn:
        return {"row_count": int(conn.execute("SELECT COUNT(*) FROM phase_c_device_facts WHERE site_id=?", (SITE_ID,)).fetchone()[0])}


def _ground_operation(path: Path) -> dict[str, Any]:
    GroundUnattendedRepository(path, site_id=SITE_ID)
    with closing(sqlite3.connect(path)) as conn:
        return {"row_count": int(conn.execute("SELECT COUNT(*) FROM ground_unattended_quick_ping_runs WHERE site_id=?", (SITE_ID,)).fetchone()[0])}


def _quick_ping_operation(output_root: Path) -> dict[str, Any]:
    QuickPingService(site_id=SITE_ID, output_root=output_root, repository=None)
    manifests = list((output_root / "quick_ping").glob("*/runs/*.json"))
    return {"manifest_count": len(manifests), "manifest_bytes": sum(path.stat().st_size for path in manifests)}


def _online_mr_operation(paths: PathResolver) -> dict[str, Any]:
    result = OnlineMrQueryService(paths).list_sessions(SITE_ID, limit=25)
    return {"result_count": len(result)}


def _mesh_operation(paths: PathResolver) -> dict[str, Any]:
    MeshCatalogIndexService(paths).rebuild_now(SITE_ID)
    with closing(sqlite3.connect(paths.mesh_catalog_path(SITE_ID))) as conn:
        row = conn.execute("SELECT indexed_session_count FROM mesh_catalog_index_state WHERE singleton=1").fetchone()
    return {"indexed_session_count": int(row[0] if row else 0)}


def _raw_operation(path: Path) -> dict[str, Any]:
    bytes_read = 0
    line_count = 0
    with path.open("rb") as handle:
        for line in handle:
            bytes_read += len(line)
            line_count += 1
    return {"line_count": line_count, "bytes_read": bytes_read}


def run_benchmark(*, scales: list[str], runs: int, output: Path, profile_output: Path) -> dict[str, Any]:
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    TEMP_PARENT.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    profile_output.parent.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "schema_version": 1,
        "task": "NetConsole old version Phase C isolated storage/startup benchmark",
        "generated_at": datetime.now().astimezone().isoformat(),
        "repository": str(ROOT),
        "git_revision": _git_revision(),
        "environment": {"python": sys.version, "platform": platform.platform(), "runtime_mode": "test"},
        "safety": {"synthetic_only": True, "real_data_roots_opened": False, "commit_or_push": False},
        "runs_per_operation": runs,
        "scales": {},
    }
    with tempfile.TemporaryDirectory(prefix="phase-c-", dir=TEMP_PARENT) as temp_dir, profile_output.open("w", encoding="utf-8") as profile_handle:
        isolated_root = Path(temp_dir)
        result["isolation_root"] = isolated_root.as_posix()
        for scale in scales:
            config = SCALES[scale]
            scale_root = isolated_root / scale
            device_path = _prepare_device_db(scale_root, config["device_rows"])
            ground_path = _prepare_ground_db(scale_root, config["ground_rows"])
            quick_ping_root = _prepare_quick_ping(scale_root, config["manifests"])
            online_paths = _prepare_online_mr(scale_root, config["sessions"])
            mesh_paths = _prepare_mesh(scale_root, config["mesh_profiles"])
            raw_path = _prepare_raw(scale_root, config["raw_lines"])
            fixture = {
                **config,
                "device_db": _sqlite_metrics(device_path, "phase_c_device_facts"),
                "ground_db": _sqlite_metrics(ground_path, "ground_unattended_quick_ping_runs"),
                "quick_ping_manifest_bytes": sum(path.stat().st_size for path in (quick_ping_root / "quick_ping").glob("*/runs/*.json")),
                "online_mr_session_count": len(list(online_paths.online_mr_root(SITE_ID).glob("*/sessions/*"))),
                "mesh_profile_count": len(list(mesh_paths.mesh_mr_root(SITE_ID, "synthetic-mr-0000").parent.glob("synthetic-mr-*"))),
                "raw_file": _file_metrics(raw_path),
            }
            operations = {
                "devices_database_initialize": _measure("devices_database_initialize_" + scale, runs, lambda path=device_path: _device_operation(path), profile_handle),
                "ground_repository_initialize": _measure("ground_repository_initialize_" + scale, runs, lambda path=ground_path: _ground_operation(path), profile_handle),
                "quick_ping_manifest_restore": _measure("quick_ping_manifest_restore_" + scale, runs, lambda path=quick_ping_root: _quick_ping_operation(path), profile_handle),
                "online_mr_session_list": _measure("online_mr_session_list_" + scale, runs, lambda paths=online_paths: _online_mr_operation(paths), profile_handle),
                "mesh_catalog_backfill": _measure("mesh_catalog_backfill_" + scale, runs, lambda paths=mesh_paths: _mesh_operation(paths), profile_handle),
                "ground_raw_ndjson_scan": _measure("ground_raw_ndjson_scan_" + scale, runs, lambda path=raw_path: _raw_operation(path), profile_handle),
            }
            result["scales"][scale] = {"fixture": fixture, "operations": operations}
        gc.collect()
    _write_json(output, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES) + ("all",), default="all")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--profile-output", type=Path, default=DEFAULT_PROFILE)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be >= 1")
    scales = list(SCALES) if args.scale == "all" else [args.scale]
    report = run_benchmark(scales=scales, runs=args.runs, output=args.output, profile_output=args.profile_output)
    for scale, value in report["scales"].items():
        print(f"{scale}: " + ", ".join(f"{name} p95={data['summary']['p95_ms']:.3f}ms" for name, data in value["operations"].items()))
    print(f"report: {args.output}")
    print(f"profile: {args.profile_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
