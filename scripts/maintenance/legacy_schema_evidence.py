"""Archive retired or unsupported SQLite tables without restoring runtime APIs.

The source database is opened read-only.  Only explicitly retired tables are
exported, one row at a time, into an isolated evidence directory; the current
application schema never receives those tables.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.services.database_upgrade.sqlite_consistency import (  # noqa: E402
    diagnose_sqlite,
)


DATABASE_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})
ARCHIVE_ONLY_TABLES = frozenset(
    {
        "history_outbox",
        "history_state",
        "cloud_sync_documents",
        "cloud_sync_profiles",
        "cloud_sync_runs",
        "wifi_floor_plans",
        "wifi_observations",
        "wifi_survey_points",
        "wifi_survey_sessions",
    }
)
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


class LegacyEvidenceError(RuntimeError):
    """Raised when a source cannot be archived safely."""


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _safe_name(value: str) -> str:
    return _SAFE_NAME.sub("_", value).strip("._") or "unnamed"


def _json_value(value: Any) -> Any:
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return {"__type__": "bytes", "base64": base64.b64encode(value).decode("ascii")}
    return value


def _canonical_row(columns: list[str], row: sqlite3.Row | tuple[Any, ...]) -> bytes:
    payload = {
        column: _json_value(row[index]) for index, column in enumerate(columns)
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _source_guard(path: Path) -> None:
    parts = {part.casefold() for part in path.resolve().parts}
    if "d:\\netconsoledata-1211" in {str(path.resolve()).casefold()} or any(
        part == "netconsoledata-1211" for part in parts
    ):
        raise LegacyEvidenceError("D1211 is outside the R3 source scope")


def _iter_databases(root: Path) -> Iterable[Path]:
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = [
            name
            for name in directories
            if not (current_path / name).is_symlink()
        ]
        for name in files:
            candidate = current_path / name
            if candidate.is_file() and candidate.suffix.casefold() in DATABASE_SUFFIXES:
                yield candidate


def _database_tables(connection: sqlite3.Connection) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]


def _archive_table(
    connection: sqlite3.Connection,
    table: str,
    archive_root: Path,
    source_key: str,
) -> dict[str, Any]:
    columns = [
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({_quote(table)})")
    ]
    if not columns:
        raise LegacyEvidenceError(f"table has no readable columns: {table}")
    create_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()[0]
    indexes = [
        {"name": str(row[0]), "sql": row[1]}
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name=? ORDER BY name",
            (table,),
        )
    ]
    foreign_keys = [
        tuple(row) for row in connection.execute(f"PRAGMA foreign_key_list({_quote(table)})")
    ]
    archive_path = archive_root / source_key / f"{_safe_name(table)}.jsonl"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    row_count = 0
    temporary = archive_path.with_suffix(archive_path.suffix + ".part")
    try:
        with temporary.open("wb") as output:
            cursor = connection.execute(
                f"SELECT {', '.join(_quote(column) for column in columns)} "
                f"FROM {_quote(table)}"
            )
            while True:
                rows = cursor.fetchmany(500)
                if not rows:
                    break
                for row in rows:
                    canonical = _canonical_row(columns, row)
                    digest.update(canonical)
                    digest.update(b"\n")
                    output.write(
                        json.dumps(
                            {
                                "row_number": row_count,
                                "values": json.loads(canonical.decode("utf-8")),
                                "row_sha256": hashlib.sha256(canonical).hexdigest(),
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode("utf-8")
                        + b"\n"
                    )
                    row_count += 1
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, archive_path)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "table": table,
        "target_policy": "ARCHIVE_ONLY",
        "columns": columns,
        "create_sql": create_sql,
        "indexes": indexes,
        "foreign_keys": foreign_keys,
        "row_count": row_count,
        "rows_sha256": digest.hexdigest(),
        "archive_path": archive_path.as_posix(),
    }


def audit_database(
    source: Path,
    *,
    archive_root: Path,
    site_id: str = "",
    relative_path: str = "",
) -> dict[str, Any]:
    source = source.resolve(strict=True)
    archive_root = archive_root.resolve()
    _source_guard(source)
    diagnostic = diagnose_sqlite(source)
    result: dict[str, Any] = {
        "format": "netconsole-d223-r3-legacy-evidence-v1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": str(source),
        "site_id": site_id,
        "relative_path": relative_path,
        "source_consistency": diagnostic,
        "status": "BLOCKED",
        "tables": [],
    }
    if diagnostic.get("migration_status") != "PASS":
        result["reason"] = diagnostic.get("reason", "source consistency proof failed")
        return result
    source_key = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:16]
    uri = source.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        for table in _database_tables(connection):
            if table not in ARCHIVE_ONLY_TABLES:
                continue
            result["tables"].append(
                _archive_table(connection, table, archive_root, source_key)
            )
    result["status"] = "PASS"
    result["source_key"] = source_key
    return result


def _site_for_database(root: Path, database: Path) -> tuple[str, str]:
    relative = database.relative_to(root).as_posix()
    parts = Path(relative).parts
    if parts and parts[0] == "sites" and len(parts) >= 3:
        site_id = parts[1]
        site_relative = Path(*parts[2:]).as_posix()
        return site_id, site_relative
    return root.name, relative


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--database", action="append", default=[])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.source_root.expanduser().resolve(strict=True)
    _source_guard(root)
    selected = [
        (root / value).resolve(strict=True) for value in args.database
    ] if args.database else list(_iter_databases(root))
    reports = []
    for database in selected:
        site_id, relative_path = _site_for_database(root, database)
        reports.append(
            audit_database(
                database,
                archive_root=args.archive_root,
                site_id=site_id,
                relative_path=relative_path,
            )
        )
    payload = {
        "format": "netconsole-d223-r3-legacy-evidence-manifest-v1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_root": str(root),
        "status": "PASS" if all(item["status"] == "PASS" for item in reports) else "PARTIAL",
        "databases": reports,
    }
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": payload["status"], "database_count": len(reports)}))
    return 0 if payload["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
