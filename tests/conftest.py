from __future__ import annotations

import gc
import json
import os
import shutil
import tempfile
import time
import uuid
import atexit
from datetime import datetime, timezone
from pathlib import Path

import pytest

from netconsole.core.runtime_environment import test_data_root_base, validate_data_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import (
    active_sqlite_paths, check_space, inventory_owned_tree, probe_cleanup_entry,
    remove_manifest_entry, retention_candidates, run_path, safe_path,
)

# conftest 会在测试模块收集前加载。测试根固定在仓库工作区父目录的
# test-data/NetConsole 下，并在会话结束时清理。标准主仓库与其 managed
# worktree 都解析到 Workspace/test-data/NetConsole；GitHub Actions checkout
# 则解析到 runner checkout 对应的隔离工作区，不依赖固定盘符或机器路径。
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_TEST_BASE_ROOT = test_data_root_base(repository_root=_REPOSITORY_ROOT)
_TASK_ID = os.environ.get("NETCONSOLE_TEST_TASK_ID") or "pytest"
_RUN_ID = os.environ.get("NETCONSOLE_TEST_RUN_ID") or uuid.uuid4().hex
_TEST_RUN_ROOT = run_path(_TEST_BASE_ROOT, "_runs", _TASK_ID, _RUN_ID)
_EVIDENCE_ROOT = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, _RUN_ID)
_TEST_BASETEMP_ROOT: Path | None = None
_FAILED_REPORTS: list[dict[str, str]] = []
_CLEANUP_DONE = False
_FAILED_ROOTS: set[Path] = set()
_UNKNOWN_FAILURES: set[str] = set()
_RUN_PASSED = False
if _EVIDENCE_ROOT.exists():
    raise RuntimeError(f"pytest run evidence already exists: {_EVIDENCE_ROOT}")
check_space(_TEST_RUN_ROOT)
_TEST_RUN_ROOT = validate_data_root(_TEST_RUN_ROOT, mode=RuntimeMode.TEST)
_TEST_RUN_ROOT.mkdir(parents=True, exist_ok=False)
(_TEST_RUN_ROOT / "temp").mkdir()
tempfile.tempdir = str(_TEST_RUN_ROOT / "temp")
os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
os.environ["NETCONSOLE_STORAGE_MODE"] = "persistent"
_TEST_DATA_ROOT = validate_data_root(_TEST_RUN_ROOT / "session", mode=RuntimeMode.TEST)
os.environ["NETCONSOLE_DATA_ROOT"] = str(_TEST_DATA_ROOT)


def _cleanup_test_run_root() -> None:
    global _CLEANUP_DONE
    if _CLEANUP_DONE:
        return
    _CLEANUP_DONE = True
    gc.collect()
    evidence = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, _RUN_ID)
    evidence.mkdir(parents=True, exist_ok=True)
    preserve_requested = os.environ.get("NETCONSOLE_PRESERVE_TEST_BASETEMP") == "1"
    attached_basetemp = _TEST_BASETEMP_ROOT and _TEST_BASETEMP_ROOT.is_relative_to(_TEST_RUN_ROOT)
    roots = {"run": _TEST_RUN_ROOT}
    if _TEST_BASETEMP_ROOT and not attached_basetemp:
        roots["basetemp"] = _TEST_BASETEMP_ROOT
    for name, root in roots.items():
        preserve = preserve_requested and (name == "basetemp" or attached_basetemp)
        _finish_owned_tree(root, evidence / f"{name}-cleanup.json", preserve=bool(preserve))


def _finish_owned_tree(root: Path, report: Path, *, preserve: bool) -> None:
    manifest = {
        "path": str(root),
        "status": "BLOCKED",
        "free_bytes_before": shutil.disk_usage(_TEST_BASE_ROOT).free,
        "files_before": [],
        "removed_files": 0,
        "removed_bytes": 0,
        "removed_allocated_bytes": 0,
    }
    flags = "x"
    try:
        root = safe_path(root)
        if not root.is_relative_to(_TEST_BASE_ROOT) or root == _TEST_BASE_ROOT:
            raise ValueError(f"Cleanup root escapes isolated test storage: {root}")
        if not root.exists():
            manifest["status"] = "NOT CREATED"
            return
        initial_stat = root.stat()
        entries = inventory_owned_tree(
            root,
            list_symlinks=True,
            manifest=True,
            preserve_unowned=True,
        )
        manifest["files_before"] = entries
        manifest["allocated_bytes_before"] = sum(entry.get("allocated_bytes", 0) for entry in entries)
        manifest["sqlite_bytes_before"] = sum(
            entry["bytes"] for entry in entries if entry["type"] == "sqlite"
        )
        occupants = active_sqlite_paths(
            entries, successful_owned_root=_TEST_BASETEMP_ROOT if _RUN_PASSED else None,
        )
        retained = {
            Path(str(entry["path"])) for entry in entries
            if any(Path(str(entry["path"])).is_relative_to(folder) for folder in _FAILED_ROOTS)
        } | occupants | {
            Path(str(entry["path"])) for entry in entries if entry["type"] == "unowned"
        }
        retained.update(parent for path in tuple(retained) for parent in path.parents
                        if parent.is_relative_to(root))
        manifest["failed_items_without_attributed_files"] = sorted(_UNKNOWN_FAILURES)
        manifest["preserved_paths"] = sorted(map(str, retained))
        manifest["active_sqlite_paths"] = sorted(map(str, occupants))
        manifest["status"] = "PRESERVED" if preserve else "PLANNED"
        with report.open(flags, encoding="utf-8") as stream:
            json.dump(manifest, stream)
        flags = "w"
        if preserve:
            return
        probe_cleanup_entry(root, directory=True)
        for entry in entries:
            path = Path(str(entry["path"]))
            if path not in retained and entry["type"] != "symlink":
                probe_cleanup_entry(path, directory=entry["type"] == "directory")
        for entry in entries:
            if Path(str(entry["path"])) in retained:
                continue
            for attempt in range(6):
                try:
                    remove_manifest_entry(root, entry)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.02 * (2 ** attempt))
            if entry["type"] != "directory":
                manifest["removed_files"] += 1
                manifest["removed_bytes"] += entry["bytes"]
                manifest["removed_allocated_bytes"] += entry["allocated_bytes"]
        if not os.path.samestat(initial_stat, safe_path(root).stat()):
            raise ValueError(f"Cleanup root identity changed: {root}")
        if retained:
            manifest["status"] = "PARTIAL"
        else:
            root.rmdir()
            manifest["status"] = "REMOVED"
    except (OSError, ValueError) as exc:
        manifest["status"] = "BLOCKED"
        manifest["error"] = str(exc)
        raise
    finally:
        manifest["free_bytes_after"] = shutil.disk_usage(_TEST_BASE_ROOT).free
        with report.open(flags, encoding="utf-8") as stream:
            json.dump(manifest, stream)


atexit.register(_cleanup_test_run_root)


def pytest_configure(config):
    global _TEST_BASETEMP_ROOT
    configured = safe_path(Path(config.option.basetemp)) if config.option.basetemp else _TEST_RUN_ROOT / "pytest"
    base = _TEST_BASE_ROOT.resolve()
    if configured == base or not configured.is_relative_to(base):
        raise pytest.UsageError(
            f"pytest --basetemp 必须位于 {base}{os.sep}<run-id>"
        )
    if not configured.is_relative_to(_TEST_RUN_ROOT) and any(
        configured.is_relative_to(base / section)
        for section in ("fixtures", "_active", "_runs", "_evidence", "_archive")
    ):
        raise pytest.UsageError(f"pytest --basetemp is in reserved test storage: {configured}")
    if config.option.basetemp and not configured.is_relative_to(_TEST_RUN_ROOT):
        # pytest recreates its basetemp. Keep the caller's directory and give
        # pytest a unique child so teardown can only remove this session's files.
        configured = safe_path(configured / f"pytest-{_RUN_ID}")
    if configured.exists() or configured in (_TEST_RUN_ROOT, *_TEST_RUN_ROOT.parents):
        raise pytest.UsageError(f"pytest run directory must be new: {configured}")
    _TEST_BASETEMP_ROOT = configured
    config.option.basetemp = str(configured)


def pytest_unconfigure(config):
    del config
    _cleanup_test_run_root()


def pytest_runtest_logreport(report):
    if report.failed and len(_FAILED_REPORTS) < 20:
        _FAILED_REPORTS.append({
            "nodeid": report.nodeid,
            "phase": report.when,
            "details": report.longreprtext[:8000],
        })


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.failed:
        path = item.funcargs.get("tmp_path")
        if isinstance(path, Path):
            folder = safe_path(path)
            if _TEST_BASETEMP_ROOT and folder != _TEST_BASETEMP_ROOT and folder.is_relative_to(_TEST_BASETEMP_ROOT):
                _FAILED_ROOTS.add(folder)
                return
        _UNKNOWN_FAILURES.add(item.nodeid)


def pytest_sessionfinish(session, exitstatus):
    global _RUN_PASSED
    _RUN_PASSED = exitstatus == 0
    evidence = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, _RUN_ID)
    evidence.mkdir(parents=True, exist_ok=True)
    result = {
        "run_id": _RUN_ID,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": {0: "PASS", 1: "FAIL", 5: "NOT RUN"}.get(exitstatus, "PARTIAL"),
        "selection": list(session.config.invocation_params.args),
        "failures": _FAILED_REPORTS,
        "failed_items_without_attributed_files": sorted(_UNKNOWN_FAILURES),
        "owned": True,
        "reproducible": True,
        "release_candidate": False,
        "has_unique_evidence": bool(_FAILED_REPORTS) or exitstatus != 0,
        "final_evidence": False,
    }
    with (evidence / "result.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream)
    records = []
    for entry in evidence.parent.iterdir():
        try:
            manifest = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, entry.name) / "result.json"
            manifest = safe_path(manifest)
            if manifest.is_file() and manifest.lstat().st_nlink == 1:
                record = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(record, dict) and record.get("run_id") == entry.name:
                    records.append(record)
        except (OSError, ValueError):
            continue
    with (evidence / "retention-review.json").open("x", encoding="utf-8") as stream:
        json.dump({"eligible_for_review": retention_candidates(records)}, stream)


@pytest.fixture(autouse=True)
def _isolate_test_data_root(tmp_path, monkeypatch):
    """每个测试使用独立数据根，避免旧 PathResolver(app_root) 调用共享状态。"""

    resolved = validate_data_root(Path(tmp_path).resolve(), mode=RuntimeMode.TEST)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(resolved))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    # In-process maintenance CLIs may directly set the write grant. Record it
    # in the fixture so pytest restores it even when such a CLI exits early.
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    assert Path(os.environ["NETCONSOLE_DATA_ROOT"]).resolve() == resolved


@pytest.fixture
def finite_catalog_scheduler():
    """Actual bounded product scheduler for direct approved-owner route fixtures."""
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler

    with open_catalog_collection_scheduler() as scheduler:
        yield scheduler
