"""只读审计 NC-FIELD-018/019 的站点身份、引用和杭州10号线原始文件。

该脚本不修改数据库、不写入数据根，也不根据名称推断归并关系。它把稳定
组织身份、旧版站点投影和设计版本内部身份分别列出，供后续人工确认和
受控数据修复使用。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable

from netconsole.core.runtime_environment import (
    ProductionWriteBlockedError,
    data_root_for_path,
    require_non_production_data_root,
)


_IDENTITY_COLUMN_RE = re.compile(
    r"(?:station|node|owner|source|target|section).*(?:id|uid)|(?:station|node)_uuid",
    re.IGNORECASE,
)
_NAME_COLUMN_RE = re.compile(
    r"(?:name|code|station|engineering|formal|alias|original|mileage|position)",
    re.IGNORECASE,
)
_REFERENCE_TABLES = (
    "ap_extension_points",
    "ac_trackside_ap_plan",
    "rail_infra_device_link",
    "rail_infra_relation_state",
    "rail_infra_relation_history",
    "rail_infra_relation_audit",
    "rail_infra_ap_assignment",
    "rail_ap_design_version",
    "rail_ap_design_point",
    "rail_ap_design_point_identity",
    "rail_ap_design_association",
    "rail_ap_design_association_history",
    "ap_identity_entities",
    "ap_identity_mac_aliases",
    "devices",
    "device_interfaces",
    "device_lldp_neighbors",
    "device_optical_modules",
    "ac_fit_ap_resources",
    "ac_fit_ap_optical",
    "ap_entities",
)
_IMPORTANT_TABLES = (
    "rail_infra_node",
    "rail_infra_node_name",
    "rail_infra_node_layout",
    "rail_infra_node_project",
    "rail_infra_project",
    "rail_infra_device_link",
    "rail_infra_relation_state",
    "rail_infra_relation_history",
    "rail_infra_relation_audit",
    "rail_infra_ap_assignment",
    "ap_extension_points",
    "ac_trackside_ap_plan",
    "rail_ap_design_project",
    "rail_ap_design_version",
    "rail_ap_design_point",
    "rail_ap_design_point_identity",
    "rail_ap_design_association",
    "rail_ap_design_association_history",
    "ap_identity_entities",
    "ap_identity_mac_aliases",
    "devices",
    "device_interfaces",
    "device_lldp_neighbors",
    "device_optical_modules",
    "ac_fit_ap_resources",
    "ac_fit_ap_optical",
    "ap_entities",
)


def _args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="只读审计 NC-FIELD-018/019")
    parser.add_argument("--database", required=True, help="开发数据根内的 devices.db")
    parser.add_argument("--site", default="hzl10", help="局点 ID")
    parser.add_argument("--output", required=True, help="JSON 报告路径")
    parser.add_argument("--data-root", default="", help="显式开发数据根")
    parser.add_argument("--archive-database", default="", help="可选：1.5.29 基线 devices.db")
    parser.add_argument("--ground-index", default="", help="可选：ground_unattended/index.sqlite")
    parser.add_argument("--raw-hash", action="store_true", help="计算索引中原始文件的 SHA-256")
    return parser.parse_args(argv)


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _connect(path: Path) -> sqlite3.Connection:
    uri = f"{path.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({_quote(table)})")]


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0])


def _json(value: object) -> Any:
    try:
        parsed = json.loads(str(value or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed


def _json_text(value: object) -> str:
    return json.dumps(_json(value), ensure_ascii=False, sort_keys=True, default=str)


def _file_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False}
    stat = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def _snapshot_state(database: Path) -> dict[str, Any]:
    return {
        "database": _file_state(database),
        "wal": _file_state(database.with_name(database.name + "-wal")),
        "shm": _file_state(database.with_name(database.name + "-shm")),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_database(conn: sqlite3.Connection) -> dict[str, Any]:
    quick = str(conn.execute("PRAGMA quick_check").fetchone()[0])
    integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    foreign_keys = [dict(row) for row in conn.execute("PRAGMA foreign_key_check")]
    return {
        "journal_mode": str(conn.execute("PRAGMA journal_mode").fetchone()[0]),
        "schema_version": int(conn.execute("PRAGMA schema_version").fetchone()[0]),
        "page_count": int(conn.execute("PRAGMA page_count").fetchone()[0]),
        "quick_check": quick,
        "integrity_check": integrity,
        "foreign_key_check": foreign_keys,
    }


def _field_availability(conn: sqlite3.Connection, tables: set[str]) -> dict[str, Any]:
    requested = {
        "site_id": {"tables": [], "columns": []},
        "station_id": {"tables": [], "columns": []},
        "station_uuid": {"tables": [], "columns": []},
        "stable_station_uid": {"tables": [], "columns": []},
        "station_code": {"tables": [], "columns": []},
        "formal_name": {"tables": [], "columns": []},
        "engineering_name": {"tables": [], "columns": []},
        "alias": {"tables": [], "columns": []},
        "project_id": {"tables": [], "columns": []},
        "switch_owner": {"tables": [], "columns": []},
        "ap_plan_owner": {"tables": [], "columns": []},
        "lldp": {"tables": [], "columns": []},
        "optical": {"tables": [], "columns": []},
        "history": {"tables": [], "columns": []},
    }
    aliases = {
        "stable_station_uid": {"node_uid", "station_uid"},
        "formal_name": {"formal_name", "official_name"},
        "engineering_name": {"engineering_name", "station_name"},
        "alias": {"alias", "name", "historical_name"},
        "project_id": {"project_id"},
        "switch_owner": {"node_uid", "station_id", "station"},
        "ap_plan_owner": {"station_id", "station_uid"},
        "lldp": {"lldp", "neighbor"},
        "optical": {"optical", "rx_power"},
        "history": {"history", "created_at", "changed_at"},
    }
    for table in sorted(tables):
        cols = _columns(conn, table)
        lower = {column.casefold(): column for column in cols}
        for column in cols:
            key = column.casefold()
            if key in {"site_id", "station_id", "station_uuid", "station_code"}:
                requested[key]["tables"].append(table)
                requested[key]["columns"].append(f"{table}.{column}")
            for target, candidates in aliases.items():
                if key in candidates or any(token in key for token in candidates if len(token) > 4):
                    requested[target]["tables"].append(table)
                    requested[target]["columns"].append(f"{table}.{column}")
        if "node_uid" in lower:
            requested["stable_station_uid"]["tables"].append(table)
            requested["stable_station_uid"]["columns"].append(f"{table}.{lower['node_uid']}")
    for value in requested.values():
        value["tables"] = sorted(set(value["tables"]))
        value["columns"] = sorted(set(value["columns"]))
    requested["station_uuid"]["present"] = bool(requested["station_uuid"]["columns"])
    requested["stable_station_uid"]["present"] = bool(requested["stable_station_uid"]["columns"])
    return requested


def _nodes(conn: sqlite3.Connection, tables: set[str]) -> dict[str, Any]:
    result: dict[str, Any] = {"stations": [], "duplicate_code_name_groups": [], "aliases": [], "relation_states": []}
    if "rail_infra_node" not in tables:
        return result
    station_columns = set(_columns(conn, "rail_infra_node"))
    select = [column for column in ("node_uid", "node_type", "code", "official_name", "created_at", "updated_at") if column in station_columns]
    rows = conn.execute(
        f"SELECT {', '.join(_quote(column) for column in select)} FROM rail_infra_node "
        "WHERE COALESCE(node_type, '')='station' ORDER BY code, official_name, node_uid"
    ).fetchall()
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in rows:
        item = dict(row)
        item["node_uid"] = str(item.get("node_uid") or "")
        item["code"] = str(item.get("code") or "")
        item["official_name"] = str(item.get("official_name") or "")
        result["stations"].append(item)
        groups[(item["code"], item["official_name"])].append(item["node_uid"])
    result["duplicate_code_name_groups"] = [
        {"code": code, "official_name": name, "node_uids": uids}
        for (code, name), uids in sorted(groups.items())
        if code or name
        if len(uids) > 1
    ]
    if "rail_infra_node_name" in tables:
        result["aliases"] = [dict(row) for row in conn.execute(
            "SELECT * FROM rail_infra_node_name ORDER BY node_uid, valid_from DESC, name_id"
        )]
    if "rail_infra_relation_state" in tables:
        result["relation_states"] = [dict(row) for row in conn.execute(
            "SELECT * FROM rail_infra_relation_state "
            "WHERE source_uid IN (SELECT node_uid FROM rail_infra_node WHERE node_type='station') "
            "OR target_uid IN (SELECT node_uid FROM rail_infra_node WHERE node_type='station') "
            "ORDER BY relation_id"
        )]
    return result


def _base_projections(conn: sqlite3.Connection, tables: set[str], site: str) -> list[dict[str, Any]]:
    if "ap_extension_points" not in tables:
        return []
    columns = set(_columns(conn, "ap_extension_points"))
    selected = [
        column for column in (
            "id", "site_id", "station_id", "station_name", "belong_type",
            "ap_count", "source_file", "source_sheet", "source_row", "raw_payload_json",
        ) if column in columns
    ]
    where = "WHERE belong_type='__base_station__'"
    args: tuple[object, ...] = ()
    if "site_id" in columns:
        # Legacy base rows may use the generic value ``site`` even though the
        # database itself is already scoped to one registered site. Filter
        # only when the requested site is actually present in this column.
        values = {
            str(row[0] or "").strip()
            for row in conn.execute("SELECT DISTINCT site_id FROM ap_extension_points")
        }
        if site in values:
            where += " AND site_id=?"
            args = (site,)
    result = []
    for row in conn.execute(
        f"SELECT {', '.join(_quote(column) for column in selected)} FROM ap_extension_points {where} ORDER BY id",
        args,
    ):
        item = dict(row)
        payload = _json(item.get("raw_payload_json"))
        item["raw_payload_json"] = "<omitted>"
        item["payload_identity"] = {
            key: payload.get(key)
            for key in ("node_uid", "station_id", "station_uuid", "code", "canonical_station_name", "source_station_value", "source", "formal_name", "engineering_name")
            if payload.get(key) not in (None, "")
        }
        result.append(item)
    return result


def _design_station_records(conn: sqlite3.Connection, tables: set[str]) -> list[dict[str, Any]]:
    if "rail_ap_design_version" not in tables:
        return []
    version_columns = set(_columns(conn, "rail_ap_design_version"))
    selected = [column for column in ("id", "project_id", "number", "status", "revision", "created_at", "data_json") if column in version_columns]
    records: list[dict[str, Any]] = []

    def walk(value: Any, path: str) -> Iterable[tuple[dict[str, Any], str]]:
        if isinstance(value, dict):
            keys = {str(key).casefold() for key in value}
            if {"station_uid", "station_id", "formal_name", "engineering_name", "original_name", "station_name"} & keys:
                yield value, path
            for key, child in value.items():
                yield from walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, f"{path}[{index}]")

    for row in conn.execute(
        f"SELECT {', '.join(_quote(column) for column in selected)} FROM rail_ap_design_version ORDER BY project_id, number, id"
    ):
        item = dict(row)
        payload = _json(item.pop("data_json", {}))
        found = []
        for candidate, path in walk(payload, "data"):
            normalized = {
                "path": path,
                "station_uid": str(candidate.get("station_uid") or candidate.get("node_uid") or ""),
                "station_id": str(candidate.get("station_id") or ""),
                "code": str(candidate.get("code") or candidate.get("station_code") or ""),
                "name": str(candidate.get("name") or candidate.get("station_name") or ""),
                "formal_name": str(candidate.get("formal_name") or candidate.get("official_name") or ""),
                "engineering_name": str(candidate.get("engineering_name") or candidate.get("original_name") or ""),
                "historical_names": candidate.get("historical_names") or candidate.get("aliases") or [],
                "left_mileage": candidate.get("left_mileage") or candidate.get("left_center_mileage") or "",
                "right_mileage": candidate.get("right_mileage") or candidate.get("right_center_mileage") or "",
            }
            if any(normalized[key] for key in ("station_uid", "station_id", "code", "name", "formal_name", "engineering_name")):
                found.append(normalized)
        item["station_records"] = found
        records.append(item)
    return records


def _reference_counts(
    conn: sqlite3.Connection,
    tables: set[str],
    identities: list[str],
) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for table in _REFERENCE_TABLES:
        if table not in tables:
            continue
        columns = _columns(conn, table)
        for column in columns:
            if not _IDENTITY_COLUMN_RE.search(column):
                continue
            for identity in identities:
                count = int(conn.execute(
                    f"SELECT COUNT(*) FROM {_quote(table)} WHERE CAST({_quote(column)} AS TEXT)=?",
                    (identity,),
                ).fetchone()[0])
                if count:
                    result[identity].append({"table": table, "column": column, "count": count, "kind": "scalar"})
            if column.casefold().endswith(("json", "payload")) or "json" in column.casefold():
                for identity in identities:
                    count = int(conn.execute(
                        f"SELECT COUNT(*) FROM {_quote(table)} WHERE CAST({_quote(column)} AS TEXT) LIKE ?",
                        (f"%{identity}%",),
                    ).fetchone()[0])
                    if count:
                        result[identity].append({"table": table, "column": column, "count": count, "kind": "json_contains"})
    return {key: sorted(value, key=lambda item: (item["table"], item["column"], item["kind"])) for key, value in result.items()}


def _name_hits(conn: sqlite3.Connection, tables: set[str], needle: str = "仁和") -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for table in sorted(tables):
        columns = [column for column in _columns(conn, table) if _NAME_COLUMN_RE.search(column)]
        for column in columns:
            try:
                rows = conn.execute(
                    f"SELECT rowid, CAST({_quote(column)} AS TEXT) AS value FROM {_quote(table)} "
                    f"WHERE CAST({_quote(column)} AS TEXT) LIKE ? LIMIT 50",
                    (f"%{needle}%",),
                ).fetchall()
            except sqlite3.DatabaseError:
                continue
            if rows:
                hits.append({
                    "table": table,
                    "column": column,
                    "rows": [{"rowid": row[0], "value": str(row[1])[:1000]} for row in rows],
                })
    return hits


def _table_inventory(conn: sqlite3.Connection, tables: set[str]) -> dict[str, Any]:
    return {
        table: {"columns": _columns(conn, table), "count": _count(conn, table)}
        for table in sorted(tables)
    }


def _selected_counts(conn: sqlite3.Connection, tables: set[str]) -> dict[str, int]:
    return {table: _count(conn, table) for table in _IMPORTANT_TABLES if table in tables}


def _base_identity_mapping(nodes: dict[str, Any], base_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: dict[tuple[str, str], list[str]] = defaultdict(list)
    for station in nodes.get("stations", []):
        key = (str(station.get("code") or "").strip(), str(station.get("official_name") or "").strip())
        if key != ("", ""):
            candidates[key].append(str(station.get("node_uid") or ""))
    result = []
    for row in base_rows:
        payload = dict(row.get("payload_identity") or {})
        code = str(payload.get("code") or "").strip()
        name = str(row.get("station_name") or payload.get("canonical_station_name") or "").strip()
        matched = candidates.get((code, name), [])
        current_uid = str(payload.get("node_uid") or "").strip()
        if len(matched) == 1 and matched[0] == current_uid:
            status = "CANONICAL"
        elif len(matched) == 1 and current_uid:
            status = "STALE_UID_EXACT_CODE_NAME"
        elif len(matched) == 1:
            status = "MISSING_UID_EXACT_CODE_NAME"
        elif len(matched) > 1:
            status = "AMBIGUOUS_CODE_NAME"
        else:
            status = "NO_STABLE_NODE_EXACT_CODE_NAME"
        result.append({
            "row_id": row.get("id"),
            "station_id": row.get("station_id", ""),
            "station_name": row.get("station_name", ""),
            "code": code,
            "current_node_uid": current_uid,
            "candidate_node_uids": matched,
            "status": status,
        })
    return result


def _design_identity_mapping(nodes: dict[str, Any], design_versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stable_uids = {
        str(station.get("node_uid") or "")
        for station in nodes.get("stations", [])
        if station.get("node_uid")
    }
    by_name: dict[str, list[str]] = defaultdict(list)
    for station in nodes.get("stations", []):
        name = str(station.get("official_name") or "").strip()
        if name:
            by_name[name].append(str(station.get("node_uid") or ""))
    result: list[dict[str, Any]] = []
    for version in design_versions:
        for record in version.get("station_records", []):
            current_uid = str(record.get("station_uid") or "").strip()
            name = str(record.get("name") or record.get("formal_name") or "").strip()
            matches = by_name.get(name, [])
            if current_uid in stable_uids:
                status = "CANONICAL"
            elif len(matches) == 1 and current_uid:
                status = "STALE_UID_EXACT_OFFICIAL_NAME"
            elif len(matches) == 1:
                status = "MISSING_UID_EXACT_OFFICIAL_NAME"
            elif len(matches) > 1:
                status = "AMBIGUOUS_OFFICIAL_NAME"
            else:
                status = "NO_STABLE_NODE_EXACT_OFFICIAL_NAME"
            result.append({
                "version_id": version.get("id", ""),
                "version_status": version.get("status", ""),
                "version_revision": version.get("revision", 0),
                "path": record.get("path", ""),
                "name": name,
                "current_station_uid": current_uid,
                "candidate_node_uids": matches,
                "status": status,
            })
    return result


def _raw_manifest(index_path: Path, *, calculate_hash: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "index": str(index_path),
        "rows": [],
        "missing_count": 0,
        "hash_mismatch_count": 0,
    }
    if not index_path.is_file():
        result["error"] = "index not found"
        return result
    with closing(_connect(index_path)) as conn:
        tables = _tables(conn)
        if "ground_unattended_raw_files" not in tables:
            result["error"] = "ground_unattended_raw_files table not found"
            return result
        columns = set(_columns(conn, "ground_unattended_raw_files"))
        selected = [column for column in ("file_id", "site_id", "run_id", "relative_path", "gzip_path", "sha256", "size_bytes", "status", "archive_status", "parse_status") if column in columns]
        root = index_path.parent
        for row in conn.execute(f"SELECT {', '.join(_quote(column) for column in selected)} FROM ground_unattended_raw_files ORDER BY file_id"):
            item = dict(row)
            candidates = []
            for field in ("relative_path", "gzip_path"):
                value = str(item.get(field) or "").strip()
                if value:
                    candidates.append((field, (root / value).resolve()))
            raw_candidate = next(((field, path) for field, path in candidates if field == "relative_path" and path.is_file()), None)
            gzip_candidate = next(((field, path) for field, path in candidates if field == "gzip_path" and path.is_file()), None)
            actual = raw_candidate or gzip_candidate
            item["resolved_path"] = str(actual[1]) if actual else ""
            item["resolved_from"] = actual[0] if actual else ""
            item["exists"] = bool(actual)
            if not actual:
                result["missing_count"] += 1
            elif calculate_hash:
                expected = str(item.get("sha256") or "").strip().casefold()
                if raw_candidate:
                    item["raw_sha256"] = _sha256(raw_candidate[1])
                    item["raw_hash_matches"] = not expected or item["raw_sha256"].casefold() == expected
                    item["hash_verification"] = "RAW"
                    if expected and not item["raw_hash_matches"]:
                        result["hash_mismatch_count"] += 1
                else:
                    item["hash_verification"] = "RAW_PURGED_GZIP_PRESENT"
                if gzip_candidate:
                    item["gzip_sha256"] = _sha256(gzip_candidate[1])
                item["stored_sha256"] = expected
            result["rows"].append(item)
    result["row_count"] = len(result["rows"])
    result["existing_count"] = sum(1 for row in result["rows"] if row.get("exists"))
    result["total_size_bytes"] = sum(
        int(Path(str(row["resolved_path"])).stat().st_size)
        for row in result["rows"]
        if row.get("exists")
    )
    return result


def _audit_database(database: Path, site: str, *, include_inventory: bool = True) -> dict[str, Any]:
    before = _snapshot_state(database)
    with closing(_connect(database)) as conn:
        tables = _tables(conn)
        result: dict[str, Any] = {
            "path": str(database),
            "sha256": _sha256(database),
            "file_state_before": before,
            "checks": _check_database(conn),
            "field_availability": _field_availability(conn, tables),
            "selected_counts": _selected_counts(conn, tables),
            "nodes": _nodes(conn, tables),
            "base_projections": _base_projections(conn, tables, site),
            "design_versions": _design_station_records(conn, tables),
            "ren_name_hits": _name_hits(conn, tables),
        }
        result["base_identity_mapping"] = _base_identity_mapping(
            result["nodes"], result["base_projections"]
        )
        result["design_identity_mapping"] = _design_identity_mapping(
            result["nodes"], result["design_versions"]
        )
        stable = [str(row.get("node_uid") or "") for row in result["nodes"]["stations"] if row.get("node_uid")]
        legacy = [str(row.get("station_id") or "") for row in result["base_projections"] if row.get("station_id")]
        result["identity_reference_counts"] = _reference_counts(conn, tables, sorted(set(stable + legacy)))
        if include_inventory:
            result["table_inventory"] = _table_inventory(conn, tables)
    result["file_state_after"] = _snapshot_state(database)
    # SQLite may update -shm lock metadata when a read-only connection opens;
    # the database and WAL are the content-bearing files for this audit.
    before_wal = result["file_state_before"]["wal"]
    after_wal = result["file_state_after"]["wal"]
    wal_before_has_content = bool(before_wal.get("exists") and before_wal.get("size_bytes", 0) > 0)
    wal_after_has_content = bool(after_wal.get("exists") and after_wal.get("size_bytes", 0) > 0)
    result["unchanged_during_audit"] = (
        result["file_state_before"]["database"] == result["file_state_after"]["database"]
        and wal_before_has_content == wal_after_has_content
        and (not wal_before_has_content or before_wal == after_wal)
    )
    return result


def _archive_comparison(current: dict[str, Any], archive: dict[str, Any]) -> dict[str, Any]:
    tables = sorted(set(current.get("selected_counts", {})) | set(archive.get("selected_counts", {})))
    return {
        "database": archive.get("path", ""),
        "selected_count_delta": {
            table: {
                "current": int(current.get("selected_counts", {}).get(table, 0)),
                "archive": int(archive.get("selected_counts", {}).get(table, 0)),
                "delta": int(current.get("selected_counts", {}).get(table, 0)) - int(archive.get("selected_counts", {}).get(table, 0)),
            }
            for table in tables
        },
        "current_station_count": len(current.get("nodes", {}).get("stations", [])),
        "archive_station_count": len(archive.get("nodes", {}).get("stations", [])),
        "current_base_projection_count": len(current.get("base_projections", [])),
        "archive_base_projection_count": len(archive.get("base_projections", [])),
    }


def _markdown(report: dict[str, Any]) -> str:
    current = report["current"]
    nodes = current.get("nodes", {})
    lines = [
        "# NC-FIELD-018/019 杭州10号线站点身份审计",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 数据库：`{current['path']}`",
        f"- 数据库 SHA-256：`{current['sha256']}`",
        f"- 审计期间文件未变化：`{current['unchanged_during_audit']}`",
        "",
        "## 结论摘要",
        "",
        f"- 稳定组织站点：{len(nodes.get('stations', []))}；稳定 ID 字段为 `rail_infra_node.node_uid`。",
        f"- 稳定 ID 重复 code+name：{len(nodes.get('duplicate_code_name_groups', []))} 组。",
        f"- 旧版基础站点投影：{len(current.get('base_projections', []))} 条。",
        f"- 基础投影身份状态：{dict(Counter(item.get('status', '') for item in current.get('base_identity_mapping', [])))}。",
        f"- AP 设计版本身份状态：{dict(Counter(item.get('status', '') for item in current.get('design_identity_mapping', [])))}。",
        f"- 独立 `station_uuid` 字段：`{current.get('field_availability', {}).get('station_uuid', {}).get('present', False)}`。",
        "- 本报告不执行站点合并；仅在稳定 ID、设备/规划/历史引用和工程证据一致时才允许后续受控归并。",
        "",
        "## 稳定站点",
        "",
        "| 编号 | 正式名 | stable node_uid | 关联别名数 |",
        "| --- | --- | --- | --- |",
    ]
    alias_counts = Counter(str(row.get("node_uid") or "") for row in nodes.get("aliases", []))
    for station in nodes.get("stations", []):
        lines.append(f"| {station.get('code','')} | {station.get('official_name','')} | `{station.get('node_uid','')}` | {alias_counts.get(str(station.get('node_uid') or ''), 0)} |")
    lines.extend(["", "## 重复身份候选", ""])
    duplicates = nodes.get("duplicate_code_name_groups", [])
    if duplicates:
        for item in duplicates:
            lines.append(f"- `{item['code']} {item['official_name']}`: {', '.join(item['node_uids'])}")
    else:
        lines.append("- 未发现稳定组织节点层面的重复编号+正式名称。")
    stale = [item for item in current.get("base_identity_mapping", []) if item.get("status") == "STALE_UID_EXACT_CODE_NAME"]
    lines.extend(["", "## 基础投影与稳定身份不一致", ""])
    if stale:
        for item in stale:
            lines.append(
                f"- row {item.get('row_id')} `{item.get('code')} {item.get('station_name')}`："
                f"`{item.get('current_node_uid')}` -> `{item.get('candidate_node_uids', [''])[0]}`。"
            )
    else:
        lines.append("- 未发现可由唯一编号+正式名称安全校正的 stale UID。")
    lines.extend(["", "## 数据库完整性", "", f"- quick_check: `{current['checks']['quick_check']}`", f"- integrity_check: `{current['checks']['integrity_check']}`", f"- foreign_key_check: `{len(current['checks']['foreign_key_check'])} rows`", ""])
    lines.extend(["## 仁和站名称命中", ""])
    hits = [item for item in current.get("ren_name_hits", []) if item.get("rows")]
    if not hits:
        lines.append("- 未发现包含“仁和”的文本字段命中。")
    else:
        for item in hits:
            lines.append(f"- `{item['table']}.{item['column']}`: {len(item['rows'])} 条（最多展示50条）")
    lines.extend(["", "## 原始采集文件", ""])
    raw = report.get("raw_manifest") or {}
    if raw.get("error"):
        lines.append(f"- {raw['error']}")
    else:
        lines.append(f"- 索引记录：{raw.get('row_count', 0)}；可解析文件：{raw.get('existing_count', 0)}；缺失：{raw.get('missing_count', 0)}；摘要不匹配：{raw.get('hash_mismatch_count', 0)}。")
        lines.append(f"- 文件总大小（按索引去重前）：{raw.get('total_size_bytes', 0)} bytes。")
    if report.get("archive_comparison"):
        lines.extend(["", "## 与1.5.29基线数据库比较", "", "```json", json.dumps(report["archive_comparison"], ensure_ascii=False, indent=2), "```"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    database = Path(args.database).expanduser().resolve()
    if database.is_symlink() or not database.is_file():
        raise SystemExit(f"数据库不存在或为符号链接：{database}")
    root = Path(args.data_root).expanduser().resolve() if args.data_root else data_root_for_path(database)
    try:
        require_non_production_data_root(root, "audit_nc_field_018_019")
    except ProductionWriteBlockedError as exc:
        raise SystemExit(str(exc)) from exc
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "format": "nc-field-018-019-audit-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "site_id": str(args.site),
        "data_root": str(root),
        "current": _audit_database(database, str(args.site)),
    }
    if args.archive_database:
        archive = Path(args.archive_database).expanduser().resolve()
        if not archive.is_file() or archive.is_symlink():
            raise SystemExit(f"基线数据库不存在或为符号链接：{archive}")
        archive_report = _audit_database(archive, str(args.site), include_inventory=False)
        report["archive_comparison"] = _archive_comparison(report["current"], archive_report)
        report["archive"] = archive_report
    if args.ground_index:
        report["raw_manifest"] = _raw_manifest(Path(args.ground_index).expanduser().resolve(), calculate_hash=args.raw_hash)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    output.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    print(json.dumps({"output": str(output), "markdown": str(output.with_suffix('.md')), "sha256": report["current"]["sha256"], "stable_station_count": len(report["current"]["nodes"]["stations"]), "duplicate_stable_groups": len(report["current"]["nodes"]["duplicate_code_name_groups"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
