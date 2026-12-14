"""Audit and copy Raw files referenced by domain registries.

The registry is the source of truth for Raw lookup.  Files are copied in
chunks into the isolated staging root; missing files remain explicit gaps and
never become synthetic successful records.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.services.database_upgrade.sqlite_consistency import diagnose_sqlite  # noqa: E402


GROUND_DB = Path("files/rail_transit/ground_unattended/index.sqlite")
MESH_ROOT = Path("files/rail_transit/mr_raw_mesh")
MESH_MARKER = PurePosixPath("files/rail_transit/mr_raw_mesh")
CHUNK_SIZE = 8 * 1024 * 1024


class RawRegistryError(RuntimeError):
    """Raised when a registry or destination violates the copy contract."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value: object) -> Path:
    text = str(value or "").replace("\\", "/").strip()
    if not text or text.startswith("/") or ":" in text[:3]:
        raise RawRegistryError(f"unsafe Raw registry path: {value!r}")
    path = Path(*PurePosixPath(text).parts)
    if path.is_absolute() or ".." in path.parts:
        raise RawRegistryError(f"unsafe Raw registry path: {value!r}")
    return path


def _inside(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def _reject_protected_source(path: Path) -> None:
    if any(part.casefold() == "netconsoledata-1211" for part in path.resolve().parts):
        raise RawRegistryError("D1211 is outside the migration scope")


def _row_value(row: sqlite3.Row, name: str) -> object:
    return row[name] if name in row.keys() else None


def _rebased_mesh_path(site_root: Path, value: object) -> Path | None:
    text = str(value or "").strip()
    if not text:
        return None
    candidate = Path(text)
    if candidate.is_absolute() and _inside(candidate, site_root):
        return candidate.resolve()
    normalized = text.replace("\\", "/")
    marker = "/" + MESH_MARKER.as_posix() + "/"
    lowered = normalized.casefold()
    marker_lower = marker.casefold()
    index = lowered.find(marker_lower)
    if index >= 0:
        suffix = normalized[index + len(marker) :]
        return (site_root / MESH_ROOT / _safe_relative(suffix)).resolve()
    return None


def _copy_one(
    source: Path,
    target: Path,
    *,
    expected_sha256: str,
    registry: str,
    registry_id: str,
    relative_path: str,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "registry": registry,
        "registry_id": registry_id,
        "relative_path": relative_path,
        "expected_sha256": expected_sha256 or None,
        "source": str(source),
        "target": str(target),
    }
    if not source.is_file() or source.is_symlink():
        item["status"] = "MISSING_SOURCE"
        return item
    actual = _sha256(source)
    item.update({"actual_sha256": actual, "size_bytes": source.stat().st_size})
    if expected_sha256 and actual.casefold() != expected_sha256.casefold():
        item["status"] = "SOURCE_HASH_MISMATCH"
        return item
    if target.exists():
        target_hash = _sha256(target)
        item["target_sha256"] = target_hash
        item["status"] = "REUSED" if target_hash == actual else "TARGET_CONFLICT"
        return item
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        with source.open("rb") as source_handle, temporary.open("xb") as target_handle:
            shutil.copyfileobj(source_handle, target_handle, length=CHUNK_SIZE)
            target_handle.flush()
            os.fsync(target_handle.fileno())
        if _sha256(temporary) != actual:
            item["status"] = "COPY_HASH_MISMATCH"
            return item
        os.replace(temporary, target)
        item["status"] = "COPIED"
        return item
    finally:
        temporary.unlink(missing_ok=True)


def _append_record(
    records: list[dict[str, Any]],
    seen: set[str],
    *,
    source: Path,
    target: Path,
    registry: str,
    registry_id: object,
    relative_path: str,
    expected_sha256: object,
) -> None:
    key = str(target.resolve()).casefold()
    if key in seen:
        return
    seen.add(key)
    records.append(
        _copy_one(
            source,
            target,
            expected_sha256=str(expected_sha256 or "").strip(),
            registry=registry,
            registry_id=str(registry_id or ""),
            relative_path=relative_path,
        )
    )


def _audit_ground(
    site_root: Path,
    target_site_root: Path,
    db: Path,
    records: list[dict[str, Any]],
    seen: set[str],
) -> dict[str, Any]:
    result = {"registry": "ground_unattended_raw_files", "database": str(db), "rows": 0}
    if not db.is_file():
        result["status"] = "NOT_PRESENT"
        return result
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ground_unattended_raw_files'"
        ).fetchone() is None:
            result["status"] = "NOT_PRESENT"
            return result
        for row in connection.execute("SELECT * FROM ground_unattended_raw_files ORDER BY rowid"):
            result["rows"] += 1
            relative = _safe_relative(_row_value(row, "relative_path"))
            site_relative = (GROUND_DB.parent / relative).as_posix()
            _append_record(
                records,
                seen,
                source=(site_root / site_relative).resolve(),
                target=(target_site_root / site_relative).resolve(),
                registry="ground_unattended_raw_files",
                registry_id=_row_value(row, "file_id"),
                relative_path=site_relative,
                expected_sha256=_row_value(row, "sha256"),
            )
    result["status"] = "PASS"
    return result


def _audit_mesh_database(
    site_root: Path,
    target_site_root: Path,
    db: Path,
    records: list[dict[str, Any]],
    seen: set[str],
) -> dict[str, Any]:
    result = {"registry": "mesh.source_files", "database": str(db), "rows": 0}
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_files'"
        ).fetchone() is None:
            result["status"] = "NOT_PRESENT"
            return result
        for row in connection.execute("SELECT * FROM source_files ORDER BY id"):
            result["rows"] += 1
            path = None
            for name in ("raw_relative_path", "archived_path", "original_path"):
                path = _rebased_mesh_path(site_root, _row_value(row, name))
                if path is not None:
                    break
            if path is None:
                result.setdefault("invalid_rows", 0)
                result["invalid_rows"] += 1
                continue
            if not _inside(path, site_root / MESH_ROOT):
                raise RawRegistryError(f"MESH Raw path escapes registry root: {path}")
            relative = path.relative_to(site_root).as_posix()
            _append_record(
                records,
                seen,
                source=path,
                target=(target_site_root / relative).resolve(),
                registry="mesh.source_files",
                registry_id=_row_value(row, "id"),
                relative_path=relative,
                expected_sha256=_row_value(row, "raw_sha256") or _row_value(row, "sha256"),
            )
    result["status"] = "PASS" if not result.get("invalid_rows") else "PASS_PARTIAL"
    return result


def migrate_registered_raw(
    site_root: Path,
    target_site_root: Path,
    *,
    database_paths: Iterable[str | Path],
) -> dict[str, Any]:
    """Copy registry-referenced Raw files and return an auditable gap report."""

    site_root = site_root.resolve(strict=True)
    _reject_protected_source(site_root)
    target_site_root = target_site_root.resolve()
    if target_site_root == site_root or _inside(target_site_root, site_root):
        raise RawRegistryError("invalid target site root")
    records: list[dict[str, Any]] = []
    registries: list[dict[str, Any]] = []
    seen: set[str] = set()
    selected = {Path(value).as_posix().casefold() for value in database_paths}
    ground_relative = GROUND_DB.as_posix().casefold()
    if ground_relative in selected:
        registries.append(
            _audit_ground(
                site_root,
                target_site_root,
                site_root / GROUND_DB,
                records,
                seen,
            )
        )
    for value in sorted(selected):
        path = Path(value)
        if "mr_raw_mesh" not in path.as_posix().casefold() or path.name.casefold() == "catalog.sqlite":
            continue
        database = site_root / path
        if database.is_file():
            diagnostic = diagnose_sqlite(database)
            if diagnostic.get("migration_status") != "PASS":
                registries.append(
                    {
                        "registry": "mesh.source_files",
                        "database": str(database),
                        "status": "BLOCKED_SOURCE_DATABASE",
                        "reason": diagnostic.get("reason", diagnostic.get("consistency_status")),
                    }
                )
                continue
            registries.append(_audit_mesh_database(site_root, target_site_root, database, records, seen))
    statuses = [str(item.get("status")) for item in records]
    blocked = [value for value in statuses if value in {"SOURCE_HASH_MISMATCH", "TARGET_CONFLICT", "COPY_HASH_MISMATCH"}]
    missing = [value for value in statuses if value == "MISSING_SOURCE"]
    status = "BLOCKED" if blocked else "PASS_PARTIAL" if missing else "PASS"
    return {
        "format": "netconsole-d223-r3-raw-registry-v1",
        "status": status,
        "site_root": str(site_root),
        "target_site_root": str(target_site_root),
        "registries": registries,
        "record_count": len(records),
        "copied_count": sum(value in {"COPIED", "REUSED"} for value in statuses),
        "missing_count": len(missing),
        "blocked_count": len(blocked),
        "records": records,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", type=Path, required=True)
    parser.add_argument("--target-site-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--database", action="append", dest="database_paths", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = migrate_registered_raw(
            args.site_root,
            args.target_site_root,
            database_paths=args.database_paths,
        )
    except RawRegistryError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": result["status"], "record_count": result["record_count"], "missing_count": result["missing_count"]}))
    return 0 if result["status"] != "BLOCKED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
