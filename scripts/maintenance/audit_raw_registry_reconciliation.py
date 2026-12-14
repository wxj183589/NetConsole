"""Read-only reconciliation of physical Raw files and database registries.

The report deliberately keeps three counts separate: physical files, registry
rows, and effective references whose file exists and whose stored hash agrees.
It never registers, copies, deletes, or rewrites a Raw file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from scripts.maintenance.raw_registry_migration import (  # noqa: E402
    GROUND_DB,
    MESH_ROOT,
    _rebased_mesh_path,
    _row_value,
    _safe_relative,
)

DATABASE_SUFFIXES = {".sqlite", ".sqlite3", ".db"}


def _is_database_artifact(path: Path) -> bool:
    name = path.name.casefold()
    return path.suffix.casefold() in DATABASE_SUFFIXES or name.endswith(("-wal", "-shm", "-journal"))


class RawAuditError(RuntimeError):
    """Raised when a read-only Raw audit cannot prove its scope."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _guard_root(root: Path) -> Path:
    resolved = root.resolve(strict=True)
    if any(part.casefold() == "netconsoledata-1211" for part in resolved.parts):
        raise RawAuditError("D1211 is outside the audit scope")
    return resolved


def _physical_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and not _is_database_artifact(path)
    )


def _relative_or_none(path: Path, site_root: Path) -> str | None:
    try:
        return path.resolve().relative_to(site_root).as_posix()
    except ValueError:
        return None


def _ground_refs(site_root: Path, db: Path, records: list[dict[str, Any]]) -> None:
    if not db.is_file():
        return
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ground_unattended_raw_files'"
        ).fetchone()
        if exists is None:
            return
        for row in connection.execute("SELECT * FROM ground_unattended_raw_files ORDER BY rowid"):
            relative = _safe_relative(_row_value(row, "relative_path"))
            path = (site_root / GROUND_DB.parent / relative).resolve()
            records.append(
                {
                    "registry": "ground_unattended_raw_files",
                    "registry_id": str(_row_value(row, "file_id") or ""),
                    "relative_path": _relative_or_none(path, site_root),
                    "path": str(path),
                    "expected_sha256": str(_row_value(row, "sha256") or ""),
                }
            )


def _mesh_refs(site_root: Path, databases: list[Path], records: list[dict[str, Any]]) -> None:
    for db in databases:
        if not db.is_file():
            continue
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_files'"
            ).fetchone()
            if exists is None:
                continue
            for row in connection.execute("SELECT * FROM source_files ORDER BY id"):
                path = None
                for name in ("raw_relative_path", "archived_path", "original_path"):
                    path = _rebased_mesh_path(site_root, _row_value(row, name))
                    if path is not None:
                        break
                records.append(
                    {
                        "registry": "mesh.source_files",
                        "registry_id": str(_row_value(row, "id") or ""),
                        "relative_path": _relative_or_none(path, site_root) if path else None,
                        "path": str(path) if path else "",
                        "expected_sha256": str(
                            _row_value(row, "raw_sha256") or _row_value(row, "sha256") or ""
                        ),
                    }
                )


def audit(site_root: Path, *, mesh_databases: list[str | Path] = ()) -> dict[str, Any]:
    site_root = _guard_root(site_root)
    ground_root = site_root / GROUND_DB.parent
    mesh_root = site_root / MESH_ROOT
    physical = _physical_files(ground_root) + _physical_files(mesh_root)
    refs: list[dict[str, Any]] = []
    _ground_refs(site_root, site_root / GROUND_DB, refs)
    _mesh_refs(site_root, [site_root / Path(value) for value in mesh_databases], refs)

    by_path: dict[str, list[dict[str, Any]]] = {}
    for record in refs:
        path = record.get("path") or ""
        if path:
            by_path.setdefault(str(Path(path).resolve()).casefold(), []).append(record)
    checked: list[dict[str, Any]] = []
    effective: list[dict[str, Any]] = []
    for record in refs:
        path = Path(str(record.get("path") or ""))
        item = dict(record)
        item["exists"] = path.is_file()
        item["actual_sha256"] = _sha256(path) if path.is_file() else ""
        expected = str(item.get("expected_sha256") or "")
        item["hash_matches"] = not expected or item["actual_sha256"].casefold() == expected.casefold()
        checked.append(item)
        if item["exists"] and item["hash_matches"]:
            effective.append(item)

    unique_checked: dict[str, dict[str, Any]] = {}
    for item in checked:
        key = str(Path(str(item.get("path") or "")).resolve()).casefold()
        if key not in unique_checked:
            unique_checked[key] = item
    unique_effective = [item for item in unique_checked.values() if item["exists"] and item["hash_matches"]]
    orphaned = [
        str(path)
        for path in physical
        if str(path.resolve()).casefold() not in by_path
    ]
    missing = [item for item in checked if not item.get("exists")]
    mismatched = [item for item in checked if item.get("exists") and not item.get("hash_matches")]
    status = "PASS" if not missing and not mismatched else "BLOCKED"
    if status == "PASS" and orphaned:
        status = "PASS_PARTIAL"
    return {
        "format": "netconsole-d225-raw-registry-reconciliation-v1",
        "status": status,
        "site_root": str(site_root),
        "physical_file_count": len(physical),
        "registry_record_count": len(refs),
        "unique_registry_reference_count": len(unique_checked),
        "duplicate_registry_reference_count": len(refs) - len(unique_checked),
        "effective_registry_row_count": len(effective),
        "effective_reference_count": len(unique_effective),
        "referenced_physical_file_count": len(unique_effective),
        "orphaned_physical_file_count": len(orphaned),
        "missing_reference_count": len(missing),
        "hash_mismatch_count": len(mismatched),
        "physical_files": [str(path) for path in physical],
        "orphaned_physical_files": orphaned,
        "missing_references": missing,
        "hash_mismatches": mismatched,
        "references": checked,
        "source_mutation": "NONE",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", type=Path, required=True)
    parser.add_argument("--mesh-database", action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = audit(args.site_root, mesh_databases=args.mesh_database)
        output = args.output.resolve()
        if not output.is_relative_to(TEST_ROOT):
            raise RawAuditError("output must be inside test-data/NetConsole")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except RawAuditError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": result["status"], "physical": result["physical_file_count"], "registry": result["registry_record_count"], "effective": result["effective_reference_count"]}, ensure_ascii=False))
    return 0 if result["status"] != "BLOCKED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
