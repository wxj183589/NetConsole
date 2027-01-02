"""One command for the bounded native Ground sender-to-product acceptance (POSIX TEST)."""
from __future__ import annotations

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp


def main() -> int:
    if sys.argv[1:] or sys.platform != "linux" or sys.version_info < (3, 13):
        print("Usage: Python 3.13+ (project test environment) scripts/dev/run_v2_native_ground_acceptance.py on Linux",
              file=sys.stderr)
        return 2
    checkout = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(checkout / "src"))
    from netconsole.core.runtime_environment import repository_workspace_root
    from netconsole.core.test_storage import safe_path

    # No caller-controlled fixture path, destination or mode; write only in managed TEST runs.
    base = safe_path(repository_workspace_root(checkout) / "test-data" / "NetConsole" / "_runs" / "f12-native-ground")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = Path(mkdtemp(prefix="acceptance-", dir=base))
    active = result / "active"
    active.mkdir(mode=0o700)
    report = result / "results.junit.xml"
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("NETCONSOLE_", "PYTEST_"))}
    env.update(NETCONSOLE_RUNTIME_MODE="test", NETCONSOLE_COLLECTION_MODE="disabled", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0",
               NETCONSOLE_DATA_ROOT=str(active), PYTHONPATH=str(checkout / "src"), PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    print(f"Running synthetic Ground acceptance in {result}", flush=True)
    tests = [
        "tests/test_v2f_native_sender_witness.py",
        "tests/test_v2f_ground_replay_preflight.py::test_bounded_product_workflow_at_32_plus_1_reopens_with_no_hidden_state",
    ]
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--show-capture=no", "--tb=short", "-p", "no:cacheprovider",
             "-o", "junit_family=xunit1", "-o", "junit_logging=no", f"--junitxml={report}", *tests],
            cwd=checkout, env=env, check=False, timeout=180,
        )
    except subprocess.TimeoutExpired:
        print("Timed out; no acceptance PASS", file=sys.stderr)
        return 124
    if not report.is_file():
        print("Missing test evidence; use the installed project test environment.", file=sys.stderr)
        return proc.returncode or 1
    digest = sha256(report.read_bytes()).hexdigest()
    (result / "SHA256SUMS").write_text(f"{digest}  results.junit.xml\n", encoding="ascii")
    outcome = "PASS" if proc.returncode == 0 else f"FAIL (exit {proc.returncode})"
    print(f"{outcome}: {report}")
    print(f"SHA-256: {digest}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
