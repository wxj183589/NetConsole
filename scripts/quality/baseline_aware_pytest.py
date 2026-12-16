from __future__ import annotations

import argparse
import os
import subprocess
import sys
import uuid
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.architecture.guard_core import ROOT
from scripts.quality.baseline_debt_audit import _load_manifest, _test_root
from netconsole.core.runtime_environment import test_data_root_base
from netconsole.core.test_storage import run_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the full Python regression while deselecting only exact baseline node IDs."
    )
    parser.add_argument(
        "--manifest",
        default=str(ROOT / "config" / "ci" / "baseline_failures.yaml"),
    )
    args = parser.parse_args()
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = ROOT / manifest_path
    manifest = _load_manifest(manifest_path.resolve())
    nodeids = [str(item["nodeid"]) for item in manifest["python"]]
    token = uuid.uuid4().hex[:8]
    # tests/conftest.py owns the canonical ``_runs/<task>/<run>`` boundary.
    # Keep the wrapper's basetemp inside that same run so migration rehearsals
    # do not reject pytest's temporary source as an out-of-workspace path.
    run_root = run_path(test_data_root_base(repository_root=ROOT), "_runs", "pyreg", token)
    basetemp = run_root / "python-regression"
    basetemp.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--tb=short",
        "--basetemp",
        str(basetemp),
    ]
    for nodeid in nodeids:
        command.extend(("--deselect", nodeid))
    print("BASELINE_EXCLUSIONS=" + str(len(nodeids)))
    for nodeid in nodeids:
        print(f"BASELINE_EXCLUDE_EXACT {nodeid}")
    environment = dict(os.environ)
    # The wrapper owns this isolated run. Short, deterministic identifiers
    # keep nested Git fixture paths below Windows MAX_PATH.
    environment.update({
        "NETCONSOLE_TEST_TASK_ID": "pyreg",
        "NETCONSOLE_TEST_RUN_ID": token,
    })
    result = subprocess.run(command, cwd=ROOT, env=environment, check=False)
    if result.returncode == 0:
        print("PYTHON_REGRESSION_NEW_FAILURES=0")
        print("NEW_FAILURES=0")
    else:
        print(f"PYTHON_REGRESSION_NEW_FAILURES=UNKNOWN exit={result.returncode}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
