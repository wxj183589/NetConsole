"""Build a multi-site candidate DataRoot from isolated site candidates.

Only already-created candidates under the Workspace test root are accepted.
The operation creates a new destination, preserves each site directory, and
rewrites only the candidate-level application/storage metadata.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()


class CandidateIntegrationError(RuntimeError):
    """Raised when an integration candidate cannot be created safely."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _guard(path: Path, *, must_exist: bool = False) -> Path:
    resolved = path.resolve(strict=must_exist)
    if not resolved.is_relative_to(TEST_ROOT):
        raise CandidateIntegrationError(f"path is outside isolated test root: {resolved}")
    if any(part.casefold() == "netconsoledata-1211" for part in resolved.parts):
        raise CandidateIntegrationError("D1211 is outside integration scope")
    return resolved


def _reject_reparse(path: Path) -> None:
    if path.is_symlink():
        raise CandidateIntegrationError(f"reparse/symlink is not allowed: {path}")
    try:
        if path.lstat().st_file_attributes & 0x400:  # type: ignore[attr-defined]
            raise CandidateIntegrationError(f"reparse point is not allowed: {path}")
    except AttributeError:
        return


def _copy_tree(source: Path, target: Path) -> int:
    count = 0
    for current, directories, files in os.walk(source, followlinks=False):
        current_path = Path(current)
        _reject_reparse(current_path)
        kept: list[str] = []
        for name in directories:
            path = current_path / name
            _reject_reparse(path)
            kept.append(name)
            (target / path.relative_to(source)).mkdir(parents=True, exist_ok=True)
        directories[:] = kept
        for name in files:
            path = current_path / name
            _reject_reparse(path)
            destination = target / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            shutil.copystat(path, destination)
            count += 1
    return count


def _single_site(candidate: Path) -> tuple[str, Path]:
    sites = [item for item in (candidate / "sites").iterdir() if item.is_dir()]
    if len(sites) != 1:
        raise CandidateIntegrationError(f"candidate must contain exactly one site: {candidate}")
    return sites[0].name, sites[0]


def integrate(candidates: list[Path], destination: Path) -> dict[str, Any]:
    if not candidates:
        raise CandidateIntegrationError("at least one candidate is required")
    sources = [_guard(candidate, must_exist=True) for candidate in candidates]
    destination = _guard(destination)
    if destination.exists():
        raise CandidateIntegrationError(f"destination already exists; refusing overwrite: {destination}")
    site_entries: list[tuple[str, Path, Path]] = []
    seen_sites: set[str] = set()
    for candidate in sources:
        site_id, site_root = _single_site(candidate)
        key = site_id.casefold()
        if key in seen_sites:
            raise CandidateIntegrationError(f"duplicate site identity: {site_id}")
        seen_sites.add(key)
        site_entries.append((site_id, candidate, site_root))

    destination.mkdir(parents=True)
    copied_files = 0
    base = sources[0]
    for name in ("config", "migrations"):
        source = base / name
        if source.is_dir():
            copied_files += _copy_tree(source, destination / name)
    (destination / "runtime").mkdir()
    (destination / "backups").mkdir()
    (destination / "staging").mkdir()
    (destination / "runtime_mode.json").write_text(
        json.dumps(
            {"mode": "development", "created_from": "d225-integrated-candidate", "created_time": _now(), "readonly_warning": False},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    for site_id, _candidate, site_root in site_entries:
        copied_files += _copy_tree(site_root, destination / "sites" / site_id)

    application_path = destination / "config" / "application.json"
    application = json.loads(application_path.read_text(encoding="utf-8"))
    active = site_entries[0][0]
    application.update({"current_site": active, "active_site_id": active, "recent_sites": [entry[0] for entry in site_entries]})
    application_path.write_text(json.dumps(application, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    registry_path = destination / "config" / "site_registry.json"
    registry = (
        json.loads(registry_path.read_text(encoding="utf-8"))
        if registry_path.is_file()
        else {"schema_version": 2}
    )
    registry_entries: list[dict[str, Any]] = []
    for site_id, candidate, _site_root in site_entries:
        candidate_registry_path = candidate / "config" / "site_registry.json"
        candidate_registry = (
            json.loads(candidate_registry_path.read_text(encoding="utf-8"))
            if candidate_registry_path.is_file()
            else {}
        )
        entry = next(
            (
                dict(item)
                for item in candidate_registry.get("sites", [])
                if isinstance(item, dict) and item.get("site_id") == site_id
            ),
            {
                "site_id": site_id,
                "display_name": site_id,
                "relative_path": f"sites/{site_id}",
            },
        )
        entry["site_id"] = site_id
        entry["relative_path"] = f"sites/{site_id}"
        registry_entries.append(entry)
    registry["schema_version"] = int(registry.get("schema_version") or 2)
    registry["updated_at"] = _now()
    registry["sites"] = registry_entries
    registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest_path = destination / "config" / "storage-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update({"data_root": str(destination), "installation_id": uuid.uuid4().hex, "last_opened_at": _now()})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "format": "netconsole-d225-integrated-candidate-v1",
        "status": "PASS",
        "destination": str(destination),
        "source_candidates": [str(item) for item in sources],
        "sites": [{"site_id": site_id, "source_candidate": str(candidate)} for site_id, candidate, _ in site_entries],
        "site_registry_ids": [site_id for site_id, _candidate, _site_root in site_entries],
        "copied_file_count": copied_files,
        "source_mutation": "NONE",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", action="append", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = integrate(args.candidate, args.destination)
        output = _guard(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except (CandidateIntegrationError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": result["status"], "sites": result["sites"], "files": result["copied_file_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
