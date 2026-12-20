"""Generate a distinct, closed RC stage; never invoke a freezer or old builder."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import stat
from tempfile import mkdtemp


_KINDS = ("installed", "portable")
_IDENTITY_PATH = Path("apps/desktop_electron/build/rc-test-identity.json")
_SAFE_WINDOWS_STEM = re.compile(r"NetConsoleV2Rc[A-Za-z0-9]+")
_BOOTSTRAP = '''"""Generated RC Backend entrypoint; no legacy runtime dispatch."""
import json
import sys

_IDENTITY = {identity}

def main():
    if sys.argv[1:] == ["--describe-rc-backend"]:
        if sys.stdout is not None:
            print(json.dumps(_IDENTITY, sort_keys=True))
        return 0
    if sys.stderr is not None:
        print("NETCONSOLE_RC_BACKEND_STARTUP_BLOCKED", file=sys.stderr)
    return 78

if __name__ == "__main__":
    raise SystemExit(main())
'''


def identity_plan(manifest: dict, kind: str) -> dict:
    if (kind not in _KINDS or manifest.get("schemaVersion") != 1
            or manifest.get("flavor") != "v2-rc-test"):
        raise ValueError("Unexpected RC identity contract")
    variants = [manifest[variant] for variant in _KINDS]
    for key in ("backendExecutableName", "packageName", "appId", "profileNamespace", "backendDataNamespace"):
        values = [record[key] for record in variants]
        if any(not isinstance(value, str) or not value for value in values):
            raise ValueError(f"Missing RC identity field: {key}")
        if values[0].casefold() == values[1].casefold():
            raise ValueError(f"Colliding RC identities: {key}")
    for variant in variants:
        if (not _SAFE_WINDOWS_STEM.fullmatch(variant["backendExecutableName"])
                or not _SAFE_WINDOWS_STEM.fullmatch(variant["backendDataNamespace"])
                or not _SAFE_WINDOWS_STEM.fullmatch(variant["profileNamespace"])
                or variant["profileNamespace"].casefold() == variant["backendDataNamespace"].casefold()
                or not variant["packageName"].startswith("netconsole-desktop-v2-rc-")
                or not variant["appId"].startswith("com.loveok.netconsole.v2rc.")):
            raise ValueError("Expected a distinct Windows RC identity")
    variant = manifest[kind]
    return {
        "schemaVersion": 1,
        "flavor": "v2-rc-test",
        "artifactKind": kind,
        "appId": variant["appId"],
        "backendExecutableName": variant["backendExecutableName"],
        "backendDataNamespace": variant["backendDataNamespace"],
        "profileNamespace": variant["profileNamespace"],
        "buildEnabled": False,
    }


def _freeze_plan(identity: dict) -> dict:
    name = identity["backendExecutableName"]
    return {
        "enabled": False,
        "analysisEntryPoint": "rc_backend_entry.py",
        "specFile": f"{name}.spec",
        "exeName": name,
        "collectName": name,
        "workPath": "_rc_freeze_work",
        "distPath": "_rc_frozen",
        "analysisToc": f"_rc_freeze_work/{name}/Analysis-00.toc",
        "expectedExecutable": f"_rc_frozen/{name}/{name}.exe",
    }


def _ensure_plain_directory(path: Path) -> None:
    path.mkdir(exist_ok=True)
    try:
        info = path.lstat()
        reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        if not stat.S_ISDIR(info.st_mode) or reparse or path.resolve(strict=True) != path:
            raise ValueError("RC staging directory must not be redirected")
    except (OSError, RuntimeError) as exc:
        raise ValueError("RC staging directory cannot be verified") from exc


def prepare_stage(project_root: Path, kind: str) -> Path:
    root = project_root.resolve(strict=True)
    manifest = json.loads((root / _IDENTITY_PATH).read_text(encoding="utf-8"))
    plan = identity_plan(manifest, kind)
    # This is a sibling of, not a child of, the existing release or
    # PyInstaller tree. A new leaf prevents overwriting previous stages.
    dist = root / "dist"
    _ensure_plain_directory(dist)
    stage_parent = dist / "_v2_rc_isolated_stages"
    _ensure_plain_directory(stage_parent)
    stage = Path(mkdtemp(prefix=f"{kind}-", dir=stage_parent))
    _write_closed_stage(stage, plan, manifest[kind]["packageName"])
    return stage


def _write_closed_stage(stage: Path, plan: dict, package_name: str) -> None:
    """Write only the closed source-stage files into a fresh owned leaf."""
    pair_identity = {field: plan[field] for field in ("schemaVersion", "flavor", "artifactKind", "appId")}
    package_metadata = {
        "name": package_name,
        "netconsoleRcTestIdentity": pair_identity,
    }
    for name, value in (
        ("rc_backend_entry.py", _BOOTSTRAP.format(identity=repr(plan))),
        ("electron-package-metadata.json", json.dumps(package_metadata, indent=2) + "\n"),
        # Written last; partial stages have no stage descriptor.
        ("rc-stage.json", json.dumps({**plan, "freezePlan": _freeze_plan(plan)}, indent=2) + "\n"),
    ):
        with (stage / name).open("x", encoding="utf-8") as file:
            file.write(value)


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--kind", choices=_KINDS, required=True)
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[2]
    stage = prepare_stage(project_root, args.kind)
    print(stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
