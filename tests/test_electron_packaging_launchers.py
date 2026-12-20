"""Exercise the legacy package CLI without building or touching repository artifacts."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "apps" / "desktop_electron" / "scripts"


@pytest.mark.parametrize(
    ("launcher", "args", "valid_legacy_invocation"),
    [
        ("build-edition-installer.mjs", ["v2-rc-test"], False),
        ("build-edition-installer.mjs", ["full", "--v2-rc-test"], False),
        ("package-portable.mjs", ["--v2-rc-test"], False),
        ("build-edition-installer.mjs", ["full"], True),
        ("package-portable.mjs", [], True),
    ],
)
def test_only_valid_legacy_invocations_can_reach_builder(tmp_path, launcher, args, valid_legacy_invocation):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the Electron launcher contract")
    stage = tmp_path / "apps" / "desktop_electron"
    isolated = stage / "scripts"
    isolated.mkdir(parents=True)
    script = isolated / launcher
    shutil.copyfile(_SCRIPTS / launcher, script)
    (stage / "package.json").write_text('{"version":"0.0.0"}', encoding="utf-8")

    # The old launchers must never reach a native builder during this test,
    # even when running the test against the unfixed revision on Windows.
    preload = tmp_path / "no-builder.mjs"
    preload.write_text(
        "import childProcess from 'node:child_process'\n"
        "import { syncBuiltinESMExports } from 'node:module'\n"
        "Object.defineProperty(process, 'platform', {value: 'win32'})\n"
        "childProcess.execFileSync = () => { throw new Error('UNEXPECTED_BUILDER_CALL') }\n"
        "syncBuiltinESMExports()\n",
        encoding="utf-8",
    )
    env = {**os.environ, "NETCONSOLE_PYTHON": node}
    env.pop("NODE_OPTIONS", None)
    result = subprocess.run(
        [node, "--import", preload.as_uri(), str(script), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert ("UNEXPECTED_BUILDER_CALL" in result.stderr) is valid_legacy_invocation
    assert ("NETCONSOLE_PACKAGE_SELECTION_UNSUPPORTED" in result.stderr) is not valid_legacy_invocation
    assert not (tmp_path / "dist").exists()
