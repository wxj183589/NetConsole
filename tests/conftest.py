from __future__ import annotations

import gc
import json
import os
import shutil
import stat
import tempfile
import time
import uuid
import atexit
from datetime import datetime, timezone
from pathlib import Path

import pytest

from netconsole.core.runtime_environment import test_data_root_base
from netconsole.core.test_storage import inventory_owned_tree, retention_candidates, run_path, safe_path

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
if _EVIDENCE_ROOT.exists():
    raise RuntimeError(f"pytest run evidence already exists: {_EVIDENCE_ROOT}")
_TEST_RUN_ROOT.mkdir(parents=True, exist_ok=False)
(_TEST_RUN_ROOT / "temp").mkdir()
tempfile.tempdir = str(_TEST_RUN_ROOT / "temp")
os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
os.environ["NETCONSOLE_STORAGE_MODE"] = "persistent"
os.environ["NETCONSOLE_DATA_ROOT"] = str(_TEST_RUN_ROOT / "session")


def _cleanup_test_run_root() -> None:
    global _CLEANUP_DONE
    if _CLEANUP_DONE:
        return
    # Tests may retain a short-lived SQLite connection through a local object
    # after the test body returns. Collect those objects before fail-closed
    # cleanup so a Windows file lock is not mistaken for an owned-path escape.
    gc.collect()
    preserve_basetemp = os.environ.get("NETCONSOLE_PRESERVE_TEST_BASETEMP") == "1"
    if not preserve_basetemp:
        _cleanup_owned_test_path(_TEST_BASETEMP_ROOT)
    if not (
        preserve_basetemp and _TEST_BASETEMP_ROOT
        and _TEST_BASETEMP_ROOT.is_relative_to(_TEST_RUN_ROOT)
    ):
        _cleanup_owned_test_path(_TEST_RUN_ROOT)
    _CLEANUP_DONE = True


def _cleanup_owned_test_path(target: Path | None) -> None:
    if target is None:
        return
    target = safe_path(Path(target))
    base = _TEST_BASE_ROOT.resolve()
    if target == base or not target.is_relative_to(base):
        raise RuntimeError(f"pytest cleanup path escapes the owned test root: {target}")
    if not target.exists():
        return
    if not target.is_dir():
        raise RuntimeError(f"pytest cleanup target is not a directory: {target}")
    inventory = inventory_owned_tree(target, list_symlinks=True)
    # Ephemeral pytest scratch belongs to this run and is reproducible from the
    # test selection. Keep its file inventory and the post-cleanup count.
    evidence = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, _RUN_ID)
    evidence.mkdir(parents=True, exist_ok=True)
    report = evidence / ("run-cleanup.json" if target == _TEST_RUN_ROOT else "basetemp-cleanup.json")
    with report.open("x", encoding="utf-8") as stream:
        json.dump({"files_before": inventory}, stream)

    def clear_readonly_and_retry(function, path, error):
        if not isinstance(error, PermissionError):
            raise error
        safe_path(Path(path))
        os.chmod(path, stat.S_IWRITE)
        function(path)

    last_error: PermissionError | None = None
    # Windows can briefly retain a handle after a test closes its SQLite or
    # background-worker resource. Retry only owned paths, then fail loudly.
    delays = (0.0, 0.02, 0.05, 0.1, 0.2, 0.5)
    for index, delay in enumerate(delays):
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(target, onexc=clear_readonly_and_retry)
            last_error = None
            break
        except PermissionError as exc:
            last_error = exc
            gc.collect()
            if index == len(delays) - 1:
                raise RuntimeError(
                    f"pytest cleanup remained locked after {len(delays)} attempts: {target}"
                ) from exc
    if last_error is not None:
        raise last_error
    if target.exists():
        raise RuntimeError(f"pytest cleanup did not remove its owned path: {target}")
    with report.open("w", encoding="utf-8") as stream:
        json.dump({"files_before": inventory, "files_after": 0,
                   "bytes_removed": sum(item["bytes"] for item in inventory)}, stream)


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


def pytest_sessionfinish(session, exitstatus):
    evidence = run_path(_TEST_BASE_ROOT, "_evidence", _TASK_ID, _RUN_ID)
    evidence.mkdir(parents=True, exist_ok=True)
    result = {
        "run_id": _RUN_ID,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": {0: "PASS", 1: "FAIL", 5: "NOT RUN"}.get(exitstatus, "PARTIAL"),
        "selection": list(session.config.invocation_params.args),
        "failures": _FAILED_REPORTS,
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

    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
