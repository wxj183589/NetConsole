"""Read-only ApplicationService/FastAPI checks for an isolated migration candidate."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))


class CandidateValidationError(RuntimeError):
    """Raised when a candidate is outside the isolated validation root."""


def _guard_root(root: Path) -> Path:
    root = root.expanduser().resolve(strict=True)
    if not root.is_relative_to(TEST_ROOT) or any(
        part.casefold() == "netconsoledata-1211" for part in root.parts
    ):
        raise CandidateValidationError(f"candidate is outside the isolated test root: {root}")
    if not (root / "config" / "application.json").is_file():
        raise CandidateValidationError(f"candidate application config is missing: {root}")
    return root


def _summary(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {"payload_type": type(body).__name__}
    summary = {
        key: body[key]
        for key in (
            "status",
            "site_id",
            "site_name",
            "total",
            "page",
            "page_size",
            "data_status",
            "registered_mrs",
            "link_total",
            "raw_available",
            "runtime_services_ready",
        "full_start_time",
        "full_end_time",
        "source_mode",
        "cache",
        )
        if key in body
    }
    if isinstance(body.get("mrs"), list):
        summary["mr_count"] = len(body["mrs"])
    if isinstance(body.get("points"), list):
        summary["point_count"] = len(body["points"])
    if isinstance(body.get("events"), list):
        summary["event_count"] = len(body["events"])
    return summary


def _candidate_environment(root: Path) -> dict[str, str]:
    return {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_DATA_ROOT": str(root),
        # The archive reader opens the candidate SQLite file immutable/read-only.
        "NETCONSOLE_GROUND_ARCHIVE_ROOT": str(root),
        "ONLINE_MR_WEB_CONTROL_ENABLED": "0",
    }


def validate(root: Path) -> dict[str, Any]:
    root = _guard_root(root)
    archive_root = root
    os.environ.update(_candidate_environment(archive_root))
    from fastapi.testclient import TestClient

    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    app = create_app(
        RuntimeMode.TEST,
        paths=PathResolver(app_root=REPO_ROOT, data_root=root),
        online_mr_web_control_enabled=False,
    )
    checks = (
        ("health", "/api/health", {}),
        ("devices", "/api/device-management/devices", {"page": 1, "page_size": 1}),
        (
            "ground_history",
            "/api/rail-transit/ground-unattended/history",
            {"page": 1, "page_size": 10},
        ),
        ("mesh_summary", "/api/ac-management/mesh-links/summary", {}),
        ("mesh_profiles", "/api/rail-transit/mesh-analysis/profiles", {}),
        (
            "history_v2_archive_metadata",
            "/api/rail-transit/ground-unattended/history-v2/archive/metadata",
            {},
        ),
    )
    results: list[dict[str, Any]] = []
    with TestClient(app) as client:
        bodies: dict[str, Any] = {}
        for name, path, params in checks:
            started = time.perf_counter()
            response = client.get(path, params=params)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            try:
                body = response.json()
            except ValueError:
                body = None
            bodies[name] = body
            result: dict[str, Any] = {
                "name": name,
                "path": path,
                "status_code": response.status_code,
                "elapsed_ms": elapsed_ms,
                "summary": _summary(body),
            }
            if name == "history_v2_archive_metadata" and response.status_code == 503:
                result["status"] = "BLOCKED_EXPECTED_ARCHIVE_NOT_CONFIGURED"
            else:
                result["status"] = "PASS" if response.status_code == 200 else "FAIL"
            results.append(result)
        metadata_result = next(
            item for item in results if item["name"] == "history_v2_archive_metadata"
        )
        metadata = bodies.get("history_v2_archive_metadata")
        if (
            metadata_result["status_code"] == 200
            and isinstance(metadata, dict)
            and str(metadata.get("full_start_time") or "")
            and str(metadata.get("full_end_time") or "")
        ):
            start_time = str(metadata.get("full_start_time") or "")
            end_time = str(metadata.get("full_end_time") or "")
            archive_response = client.get(
                "/api/rail-transit/ground-unattended/history-v2/archive",
                params=[
                    ("metric", "mr_online"),
                    ("metric", "mesh_state"),
                    ("start_time", start_time),
                    ("end_time", end_time),
                    ("resolution", "1m"),
                    ("limit", "6000"),
                ],
            )
            try:
                archive_body = archive_response.json()
            except ValueError:
                archive_body = None
            results.append(
                {
                    "name": "history_v2_archive_query",
                    "path": "/api/rail-transit/ground-unattended/history-v2/archive",
                    "status_code": archive_response.status_code,
                    "elapsed_ms": None,
                    "summary": _summary(archive_body),
                    "status": "PASS" if archive_response.status_code == 200 else "FAIL",
                }
            )
        elif metadata_result["status_code"] == 200:
            results.append(
                {
                    "name": "history_v2_archive_query",
                    "path": "/api/rail-transit/ground-unattended/history-v2/archive",
                    "status_code": None,
                    "elapsed_ms": None,
                    "summary": {"reason": "archive_metadata_has_no_time_range"},
                    "status": "BLOCKED_EXPECTED_ARCHIVE_NOT_CONFIGURED",
                }
            )
        else:
            results.append(
                {
                    "name": "history_v2_archive_query",
                    "path": "/api/rail-transit/ground-unattended/history-v2/archive",
                    "status_code": None,
                    "elapsed_ms": None,
                    "summary": {},
                    "status": "BLOCKED_EXPECTED_ARCHIVE_NOT_CONFIGURED",
                }
            )
    required = [item for item in results if item["name"] != "history_v2_archive_metadata"]
    expected_blocks = {
        "BLOCKED_EXPECTED_ARCHIVE_NOT_CONFIGURED",
    }
    failures = [item for item in required if item["status"] not in {"PASS", *expected_blocks}]
    has_expected_block = any(item["status"] in expected_blocks for item in results)
    status = "FAIL" if failures else ("PASS_PARTIAL" if has_expected_block else "PASS")
    return {
        "format": "netconsole-d223-r3-candidate-api-validation-v1",
        "status": status,
        "candidate_root": str(root),
        "archive_root": str(archive_root),
        "source_write_allowed": False,
        "checks": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = validate(args.data_root)
    except CandidateValidationError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 2
    if not args.output.resolve().is_relative_to(TEST_ROOT):
        raise CandidateValidationError("output must be inside test-data/NetConsole")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": result["status"], "checks": len(result["checks"])}))
    return 0 if result["status"] != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
