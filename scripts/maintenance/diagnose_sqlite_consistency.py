"""只读诊断旧 SQLite 主库、WAL、SHM、journal 与活动句柄。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.services.database_upgrade.sqlite_consistency import (  # noqa: E402
    diagnose_sqlite,
)


DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}


def _is_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        return bool(path.lstat().st_file_attributes & 0x400)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


def _databases(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = [
            name for name in directories if not _is_reparse(current_path / name)
        ]
        for name in files:
            path = current_path / name
            if not _is_reparse(path) and path.suffix.casefold() in DATABASE_SUFFIXES:
                found.append(path)
    return sorted(found, key=lambda item: str(item).casefold())


def diagnose_paths(paths: list[Path]) -> dict[str, object]:
    databases = [diagnose_sqlite(path) for path in paths]
    statuses = {}
    for item in databases:
        status = str(item.get("migration_status") or "BLOCKED")
        statuses[status] = int(statuses.get(status, 0)) + 1
    return {
        "format": "netconsole-sqlite-consistency-report-v1",
        "database_count": len(databases),
        "status_counts": statuses,
        "databases": databases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--database", action="append", type=Path)
    group.add_argument("--root", type=Path, help="只读扫描该 DataRoot 或局点目录")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    paths = [path.expanduser().resolve() for path in args.database] if args.database else _databases(args.root.expanduser().resolve())
    report = diagnose_paths(paths)
    encoded = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)
    return 0 if not any(key != "PASS" for key in report["status_counts"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
