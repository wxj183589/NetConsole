"""Prepare, activate and roll back one manifest-backed NetConsole site on one volume."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
from contextlib import closing
from pathlib import Path, PurePosixPath

from netconsole.core.database import Database
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import _atomic_bytes, _atomic_json, storage_lock, validate_site_id
from scripts.maintenance.preview_rail_node_alias_recovery import readonly

CHUNK_SIZE = 1024 * 1024
GB = 10**9
REGISTRY = "config/site_registry.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checked_path(path: Path) -> Path:
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError(f"Parent traversal is forbidden: {path}")
    for item in (*reversed(path.parents), path):
        if item.exists() or item.is_symlink():
            if item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Reparse point is forbidden: {item}")
    return path


def load_registry(path: Path) -> dict:
    result = json.loads(checked_path(path).read_bytes())
    if result.get("schema_version") != 2 or not isinstance(result.get("sites"), list):
        raise ValueError(f"Unsupported site registry: {path}")
    return result


def candidate_record(source: Path, site_id: str) -> dict:
    validate_site_id(site_id)
    candidates = [item for item in load_registry(source / REGISTRY)["sites"] if item["site_id"] == site_id]
    if len(candidates) != 1:
        raise ValueError("Site ID must resolve to exactly one input registry record")
    record = candidates[0]
    checked_site_relative(record)
    return record


def checked_site_relative(record: dict) -> PurePosixPath:
    relative = PurePosixPath(record["relative_path"])
    if len(relative.parts) != 2 or relative.parts[0] != "sites" or any(c in relative.parts[1] for c in "\\:"):
        raise ValueError(f"Invalid site path: {relative}")
    if relative.parts[1] in {".", ".."}:
        raise ValueError(f"Invalid site path: {relative}")
    return relative


def manifest_rows(manifest: Path, relative: str) -> dict[str, tuple[int, str]]:
    prefix = relative + "/"
    rows = {}
    with checked_path(manifest).open(encoding="utf-8") as stream:
        for line in stream:
            path, size, digest, _ = json.loads(line)
            if not path.startswith(prefix):
                continue
            name = path.removeprefix(prefix)
            relative_path = PurePosixPath(name)
            if (
                not relative_path.parts
                or relative_path.is_absolute()
                or relative_path.as_posix() != name
                or name in rows
                or ".." in relative_path.parts
                or "\\" in name
                or ":" in name
            ):
                raise ValueError(f"Invalid or duplicate manifest path: {name}")
            rows[name] = size, digest
    if not {"db/devices.db", "db/tasks.db", "site_meta.json"} <= rows.keys():
        raise ValueError("Missing required primary site files")
    return rows


def verify(root: Path, rows: dict[str, tuple[int, str]]) -> None:
    seen = set()
    for directory, folders, files in os.walk(checked_path(root), followlinks=False):
        for folder in folders:
            checked_path(Path(directory) / folder)
        for filename in files:
            path = checked_path(Path(directory) / filename)
            seen.add(path.relative_to(root).as_posix())
    if seen != rows.keys():
        raise ValueError(f"Manifest coverage differs: {len(seen - rows.keys())} extra, {len(rows.keys() - seen)} missing")
    for name, (size, digest) in rows.items():
        path = checked_path(root / name)
        path.relative_to(root)
        if path.stat().st_size != size or sha256(path) != digest:
            raise ValueError(f"File differs from its manifest: {path}")


def sqlite_check(path: Path) -> None:
    with closing(readonly(path)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError(f"SQLite integrity check failed: {path}")
        if connection.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(f"SQLite foreign key check failed: {path}")


def reject_overlap(left: Path, right: Path) -> None:
    if left.is_relative_to(right) or right.is_relative_to(left):
        raise ValueError("Source and destination overlap")


def prepare(source: Path, task: Path, manifest: Path, site_id: str, *, final_payload: bool = False) -> dict:
    record = candidate_record(source, site_id)
    rows = manifest_rows(manifest, record["relative_path"])
    source_site = source / record["relative_path"]
    reject_overlap(source, task)
    space = shutil.disk_usage(task.parent)
    size = sum(item[0] for item in rows.values())
    if final_payload and space.free - size < 10 * GB:
        raise ValueError("Insufficient free space for a single final destination and operational reserve")
    if not final_payload and size > GB and (
        space.free - size < 80 * GB or (space.free - size) * 100 < 15 * space.total
    ):
        raise ValueError("Available disk space is below the project limit for this candidate")
    verify(source_site, rows)
    sqlite_files = [name for name in rows if Path(name).suffix.lower() in {".db", ".sqlite", ".sqlite3"}]
    for name in sqlite_files:
        sqlite_check(source_site / name)
    if task.exists():
        raise FileExistsError(task)
    site = task / "site"
    site.mkdir(parents=True)
    for name in rows:
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_site / name, target)
    verify(site, rows)
    devices = site / "db/devices.db"
    database = Database(devices)
    database.initialize()
    database.initialize(startup_policy="production_safe")
    sqlite_check(devices)
    with closing(readonly(source_site / "db/devices.db")) as old, closing(readonly(devices)) as current:
        query = "SELECT device_uuid FROM devices ORDER BY device_uuid"
        if old.execute(query).fetchall() != current.execute(query).fetchall():
            raise ValueError("Device UUID set shifted during schema upgrade")
    rows["db/devices.db"] = devices.stat().st_size, sha256(devices)
    receipt = {"source": str(source), "site": record, "rows": rows,
               "verified_databases": len(sqlite_files), "logical_bytes": size}
    _atomic_json(task / "prepared.json", receipt)
    return {"files": len(rows), "logical_bytes": size, "verified_databases": len(sqlite_files)}


def transition(task: Path, root: Path, *, rollback: bool) -> None:
    receipt = json.loads(checked_path(task / "prepared.json").read_bytes())
    record = receipt["site"]
    registry = checked_path(root / REGISTRY)
    live = checked_path(root / checked_site_relative(record))
    staged = checked_path(task / "site")
    validate_site_id(record["site_id"])
    reject_overlap(task, live)
    if receipt.get("source"):
        reject_overlap(checked_path(Path(receipt["source"])), root)
    before = task / "registry-before.json"
    after = task / "registry-after.json"
    if staged.drive.casefold() != live.drive.casefold():
        raise ValueError("Staging and target must use the same disk volume")
    paths = PathResolver(data_root=root)
    lock = checked_path(paths.runtime_dir / "locks" / "site-restore-registry.lock")
    with storage_lock(paths, "site-mutation"), interprocess_file_lock(lock):
        raw = registry.read_bytes()
        if before.is_file() and after.is_file():
            old_registry = checked_path(before).read_bytes()
            new_registry = checked_path(after).read_bytes()
            if live.is_dir() and not staged.exists() and raw == old_registry:
                if rollback:
                    live.rename(staged)
                else:
                    verify(live, receipt["rows"])
                    _atomic_bytes(registry, new_registry)
                return
        if rollback:
            current_registry = registry.read_bytes()
            if current_registry != checked_path(after).read_bytes() or staged.exists():
                raise ValueError("Current registration differs from the recorded activation")
            _atomic_bytes(registry, checked_path(before).read_bytes())
            try:
                live.rename(staged)
            except OSError:
                _atomic_bytes(registry, current_registry)
                raise
        else:
            payload = load_registry(registry)
            if live.exists() or any(
                item["site_id"] == record["site_id"] or item["relative_path"].casefold() == record["relative_path"].casefold()
                for item in payload["sites"]
            ):
                raise ValueError("Target site already exists or is registered")
            verify(staged, receipt["rows"])
            raw = registry.read_bytes()
            _atomic_bytes(before, raw)
            payload["sites"].append(record)
            _atomic_json(after, payload)
            staged.rename(live)
            try:
                if registry.read_bytes() != raw:
                    raise ValueError("Registry changed during activation")
                _atomic_bytes(registry, after.read_bytes())
            except (OSError, ValueError):
                live.rename(staged)
                raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "activate", "rollback"))
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--site-id")
    parser.add_argument("--final-payload", action="store_true",
                        help="Prepare the only final destination payload, without creating a rehearsal copy")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--app-stopped", action="store_true", help="Confirm the application and backend are stopped")
    args = parser.parse_args()
    task = checked_path(args.task)
    if args.operation == "prepare":
        if args.source is None or args.manifest is None or not args.site_id:
            parser.error("prepare requires --source, --manifest and --site-id")
        print(json.dumps(prepare(checked_path(args.source), task, args.manifest, args.site_id,
                                 final_payload=args.final_payload)))
    else:
        if args.root is None or not args.app_stopped:
            parser.error("activation and rollback require --root and --app-stopped")
        transition(task, checked_path(args.root), rollback=args.operation == "rollback")


if __name__ == "__main__":
    main()
