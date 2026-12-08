"""Prepare, activate and roll back one manifest-backed NetConsole site on one volume."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
from collections import Counter
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath

from netconsole.core.database import Database
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import _atomic_bytes, _atomic_json, storage_lock, validate_site_id
from scripts.maintenance.preview_rail_node_alias_recovery import readonly

CHUNK_SIZE = 1024 * 1024
GB = 10**9
REGISTRY = "config/site_registry.json"
PATH_COLUMNS = {
    "source_files": ("archived_path", "parsed_db_path"),
    "task_snapshots": ("result_path",),
    "iperf_runs": ("log_file", "raw_file"),
    "wireless_scan_runs": ("raw_file",),
    "optical_results": ("raw_log_path",),
    **{table: ("raw_log_path",) for table in (
        "device_facts", "device_interfaces", "device_interfaces_history", "device_lldp_neighbors",
        "device_lldp_neighbors_history", "device_optical_modules", "device_optical_modules_history",
    )},
}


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


def rebase_paths(database: Path, expected_files: set[str], destination: Path,
                 aliases: tuple[PureWindowsPath, ...], *, apply: bool = True) -> Counter:
    counts = Counter()
    raw_session_prefix = "files/rail_transit/trackside_ap/raw/update_sessions"
    raw_sessions = {
        "/".join(parts[:7])
        for path in expected_files
        if path.startswith(raw_session_prefix + "/")
        and len(parts := path.split("/")) > 7
    }
    def quote(identifier: str) -> str:
        return '"' + identifier.replace('"', '""') + '"'
    open_db = Database(database).connect if apply else lambda: readonly(database)
    with closing(open_db()) as connection, connection:
        for table, columns in PATH_COLUMNS.items():
            existing = {row[1] for row in connection.execute(f"PRAGMA table_info({quote(table)})")}
            for column in set(columns) & existing:
                field = quote(column)
                values = connection.execute(
                    f"SELECT {field}, COUNT(*) FROM {quote(table)} "
                    f"WHERE typeof({field})='text' AND {field}<>'' GROUP BY {field}"
                ).fetchall()
                for value, count in values:
                    path = PureWindowsPath(value)
                    if not path.is_absolute():
                        continue
                    for alias in aliases:
                        if path.is_relative_to(alias):
                            relative = path.relative_to(alias)
                            local = relative.as_posix().casefold()
                            supported = local in expected_files or (column == "raw_log_path" and local in raw_sessions)
                            if ".." not in relative.parts and supported:
                                if apply:
                                    connection.execute(
                                        f"UPDATE {quote(table)} SET {field}=? WHERE {field}=?",
                                        (str(destination / relative.as_posix()), value),
                                    )
                                counts["rewritten" if apply else "eligible"] += count
                            else:
                                counts["unresolved"] += count
                            break
                    else:
                        counts["external"] += count
    return counts


def prepare(source: Path, task: Path, manifest: Path, site_id: str, *,
            final_payload: bool = False, destination_root: Path | None = None,
            legacy_roots: tuple[Path, ...] = ()) -> dict:
    record = candidate_record(source, site_id)
    rows = manifest_rows(manifest, record["relative_path"])
    source_site = source / record["relative_path"]
    reject_overlap(source, task)
    if destination_root is not None:
        reject_overlap(source, destination_root)
        reject_overlap(task, destination_root / record["relative_path"])
    space = shutil.disk_usage(task.parent)
    size = sum(item[0] for item in rows.values())
    if final_payload and size > 10 * GB:
        if destination_root is None or task.parent != destination_root / "staging" or not task.parent.is_dir():
            raise ValueError("Payloads above the temporary budget require the destination root's existing staging directory")
        with interprocess_file_lock(checked_path(task.parent / f".{task.name}.prepare.lock")):
            return prepare_resumable(source, task, destination_root, record, rows, legacy_roots)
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
    relocation = Counter()
    if destination_root is not None:
        relative = record["relative_path"]
        aliases = tuple(PureWindowsPath(root / relative) for root in (source, *legacy_roots))
        expected = {name.casefold() for name in rows}
        for name in sqlite_files:
            path = site / name
            outcome = rebase_paths(path, expected, destination_root / relative, aliases, apply=False)
            if outcome["eligible"]:
                outcome = rebase_paths(path, expected, destination_root / relative, aliases)
            relocation.update(outcome)
            if outcome["rewritten"]:
                sqlite_check(path)
                rows[name] = path.stat().st_size, sha256(path)
    receipt = {"source": str(source), "site": record, "rows": rows,
               "verified_databases": len(sqlite_files), "logical_bytes": size,
               "destination_root": str(destination_root) if destination_root else None,
               "path_relocation": dict(relocation)}
    _atomic_json(task / "prepared.json", receipt)
    return {"files": len(rows), "logical_bytes": size, "verified_databases": len(sqlite_files),
            "path_relocation": dict(relocation)}


def prepare_resumable(source: Path, task: Path, root: Path, record: dict,
                      rows: dict[str, tuple[int, str]], legacy_roots: tuple[Path, ...]) -> dict:
    relative = checked_site_relative(record)
    destination = checked_path(root / relative)
    if destination.exists() or any(
        item["site_id"] == record["site_id"] or item["relative_path"].casefold() == relative.as_posix().casefold()
        for item in load_registry(root / REGISTRY)["sites"]
    ):
        raise FileExistsError(destination)
    source_site = source / relative
    verify(source_site, rows)
    site = checked_path(task / "site")
    journal = checked_path(task / "prepare-progress.json")
    receipt_path = checked_path(task / "prepared.json")
    intent = {
        "source": str(source), "destination_root": str(root), "site": record,
        "rows": {name: list(value) for name, value in rows.items()},
        "legacy_roots": list(map(str, legacy_roots)),
    }
    if journal.exists():
        progress = json.loads(journal.read_bytes())
        if progress["intent"] != intent:
            raise ValueError("Existing preparation is bound to a different source, manifest or destination")
    else:
        task.mkdir()
        progress = {"intent": intent, "transformed": {}}
        _atomic_json(journal, progress)
    site.mkdir(exist_ok=True)
    aliases = tuple(PureWindowsPath(prefix / relative) for prefix in (source, *legacy_roots))
    expected = {name.casefold() for name in rows}
    sqlite_files = {name for name in rows if Path(name).suffix.lower() in {".db", ".sqlite", ".sqlite3"}}
    outcomes = Counter()
    final_rows = dict(rows)
    partial = checked_path(task / "in-progress-file")
    # The partial file belongs to this journal. Its SQLite sidecars may survive
    # an interrupted transformation and must never be reused with a new copy.
    for scratch in (partial, *(partial.with_name(partial.name + suffix) for suffix in ("-wal", "-shm", "-journal"))):
        checked_path(scratch).unlink(missing_ok=True)
    for name, original in rows.items():
        target = checked_path(site / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        completed = progress["transformed"].get(name)
        current = (target.stat().st_size, sha256(target)) if target.is_file() else None
        if completed and current == tuple(completed["file"]):
            outcomes.update(completed["paths"])
            final_rows[name] = current
            continue
        if current is not None and current != original:
            raise ValueError(f"Previously staged file failed verification: {target}")
        original_file = checked_path(source_site / name)
        if name in sqlite_files:
            sqlite_check(original_file)
        if current is None:
            if shutil.disk_usage(task).free - original[0] < 10 * GB:
                raise ValueError(f"Insufficient free space before copying {name}")
            shutil.copy2(original_file, partial)
            if (partial.stat().st_size, sha256(partial)) != original:
                raise ValueError(f"Copied file failed verification: {name}")
            partial.rename(target)
        if name not in sqlite_files:
            continue
        paths = rebase_paths(target, expected, destination, aliases, apply=False)
        if name == "db/devices.db" or paths["eligible"]:
            if shutil.disk_usage(task).free - 2 * original[0] < 10 * GB:
                raise ValueError(f"Insufficient free space before transforming {name}")
            shutil.copy2(target, partial)
            if name == "db/devices.db":
                database = Database(partial)
                database.initialize()
                database.initialize(startup_policy="production_safe")
                with closing(readonly(original_file)) as old, closing(readonly(partial)) as new:
                    query = "SELECT device_uuid FROM devices ORDER BY device_uuid"
                    if old.execute(query).fetchall() != new.execute(query).fetchall():
                        raise ValueError("Device UUID set shifted during schema upgrade")
            paths = rebase_paths(partial, expected, destination, aliases)
            sqlite_check(partial)
            final_rows[name] = (partial.stat().st_size, sha256(partial))
            progress["transformed"][name] = {"file": final_rows[name], "paths": dict(paths)}
            _atomic_json(journal, progress)
            partial.replace(target)
        outcomes.update(paths)
    verify(site, final_rows)
    size = sum(item[0] for item in rows.values())
    _atomic_json(receipt_path, {
        "source": str(source), "destination_root": str(root), "site": record, "rows": final_rows,
        "verified_databases": len(sqlite_files), "logical_bytes": size, "path_relocation": dict(outcomes),
    })
    return {"files": len(rows), "logical_bytes": size, "verified_databases": len(sqlite_files),
            "path_relocation": dict(outcomes)}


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
    if receipt.get("destination_root") and Path(receipt["destination_root"]) != root:
        raise ValueError("Prepared absolute paths are bound to a different destination")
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


def audit_relocation(source: Path, manifest: Path, site_id: str,
                     legacy_roots: tuple[Path, ...]) -> dict:
    relative = candidate_record(source, site_id)["relative_path"]
    rows = manifest_rows(manifest, relative)
    expected = {name.casefold() for name in rows}
    aliases = tuple(PureWindowsPath(root / relative) for root in (source, *legacy_roots))
    totals = Counter()
    for name in rows:
        if Path(name).suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            database = checked_path(source / relative / name)
            totals.update(rebase_paths(database, expected, database.parent, aliases, apply=False))
    return dict(totals)


def bind_paths(task: Path, root: Path, legacy_roots: tuple[Path, ...]) -> dict:
    prepared = checked_path(task / "prepared.json")
    staged = checked_path(task / "site")
    with interprocess_file_lock(checked_path(task / "bind-paths.lock")):
        receipt = json.loads(prepared.read_bytes())
        source = checked_path(Path(receipt["source"]))
        relative = checked_site_relative(receipt["site"])
        reject_overlap(source, root)
        reject_overlap(task, root / relative)
        if receipt.get("destination_root"):
            if Path(receipt["destination_root"]) != root:
                raise ValueError("Prepared paths are already bound to a different root")
            verify(staged, receipt["rows"])
            return receipt["path_relocation"]
        rows = receipt["rows"]
        verify(staged, rows)
        aliases = tuple(PureWindowsPath(prefix / relative) for prefix in (source, *legacy_roots))
        expected = {name.casefold() for name in rows}
        destination = root / relative
        backup_dir = task / "path-rebase-backup"
        backup_dir.mkdir()
        backups = {}
        totals = Counter()
        try:
            for name in rows:
                if Path(name).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
                    continue
                database = staged / name
                outcome = rebase_paths(database, expected, destination, aliases, apply=False)
                if outcome["eligible"]:
                    backup = backup_dir / name
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    with closing(readonly(database)) as old, closing(sqlite3.connect(backup)) as new:
                        old.backup(new)
                    sqlite_check(backup)
                    backups[database] = backup
                    outcome = rebase_paths(database, expected, destination, aliases)
                    sqlite_check(database)
                    rows[name] = database.stat().st_size, sha256(database)
                totals.update(outcome)
            verify(staged, rows)
            receipt.update(destination_root=str(root), path_relocation=dict(totals))
            _atomic_json(prepared, receipt)
        except Exception:
            for database, backup in backups.items():
                with closing(readonly(backup)) as old, closing(Database(database).connect()) as new:
                    old.backup(new)
            raise
        return dict(totals)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("audit-paths", "bind-paths", "prepare", "activate", "rollback"))
    parser.add_argument("--task", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--site-id")
    parser.add_argument("--final-payload", action="store_true",
                        help="Prepare the only final destination payload, without creating a rehearsal copy")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--legacy-root", type=Path, action="append", default=[])
    parser.add_argument("--app-stopped", action="store_true", help="Confirm the application and backend are stopped")
    args = parser.parse_args()
    if args.operation == "audit-paths":
        if args.source is None or args.manifest is None or not args.site_id:
            parser.error("audit-paths requires --source, --manifest and --site-id")
        print(json.dumps(audit_relocation(
            checked_path(args.source), args.manifest, args.site_id, tuple(map(checked_path, args.legacy_root)),
        )))
        return
    if args.task is None:
        parser.error("operation requires --task")
    task = checked_path(args.task)
    if args.operation == "bind-paths":
        if args.root is None:
            parser.error("bind-paths requires --root")
        print(json.dumps(bind_paths(checked_path(args.task), checked_path(args.root),
                                   tuple(map(checked_path, args.legacy_root)))))
        return
    if args.operation == "prepare":
        if args.source is None or args.manifest is None or not args.site_id:
            parser.error("prepare requires --source, --manifest and --site-id")
        print(json.dumps(prepare(checked_path(args.source), task, args.manifest, args.site_id,
                                 final_payload=args.final_payload,
                                 destination_root=checked_path(args.root) if args.root else None,
                                 legacy_roots=tuple(map(checked_path, args.legacy_root)))))
    else:
        if args.root is None or not args.app_stopped:
            parser.error("activation and rollback require --root and --app-stopped")
        transition(task, checked_path(args.root), rollback=args.operation == "rollback")


if __name__ == "__main__":
    main()
