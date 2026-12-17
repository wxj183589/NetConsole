"""可重复、可回滚地校正杭州10号线 stale 站点投影 UID。

默认只读预览。apply 仅接受受控开发数据根，并要求调用者提供预览阶段的
SQLite serialize revision。脚本只处理“编号+正式名称唯一匹配稳定组织节点”的
投影和 AP 设计版本，保留旧 raw payload 和旧 UID 映射；歧义或无稳定节点的记录不会被修改。
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from netconsole.core.runtime_environment import (
    ProductionWriteBlockedError,
    data_root_for_path,
    require_non_production_data_root,
)


_CONFIRM = "APPLY_NC_FIELD_018_019_STALE_UID"
_MAP_TABLE = "nc_station_identity_repair_map"


def _args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="校正 NC-FIELD-018/019 stale station UID")
    parser.add_argument("--database", required=True, help="开发数据根内的 devices.db")
    parser.add_argument("--data-root", default="", help="显式开发数据根")
    parser.add_argument("--site", default="hzl10")
    parser.add_argument("--output", required=True, help="JSON 审计/变更报告")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只输出候选（默认）")
    mode.add_argument("--apply", action="store_true", help="应用安全校正")
    mode.add_argument("--rollback", action="store_true", help="按映射表恢复原始 payload")
    parser.add_argument("--confirm", default="", help=f"apply/rollback 必须填写 {_CONFIRM}")
    parser.add_argument("--expected-revision", default="", help="必须等于预览阶段 serialize revision")
    return parser.parse_args(argv)


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _connect(path: Path, *, read_only: bool) -> sqlite3.Connection:
    if read_only:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)
    else:
        conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    if read_only:
        conn.execute("PRAGMA query_only=ON")
    return conn


def _revision(conn: sqlite3.Connection) -> str:
    return hashlib.sha256(conn.serialize()).hexdigest()


def _json(value: object) -> dict[str, Any]:
    try:
        parsed = json.loads(str(value or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _base_rows(conn: sqlite3.Connection, site: str) -> list[sqlite3.Row]:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ap_extension_points)")}
    if "ap_extension_points" not in {
        str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        raise RuntimeError("数据库缺少 ap_extension_points")
    selected = [
        column for column in ("id", "site_id", "station_id", "station_name", "belong_type", "raw_payload_json", "updated_at")
        if column in columns
    ]
    where = "WHERE belong_type='__base_station__'"
    args: tuple[object, ...] = ()
    if "site_id" in columns:
        values = {str(row[0] or "").strip() for row in conn.execute("SELECT DISTINCT site_id FROM ap_extension_points")}
        if site in values:
            where += " AND site_id=?"
            args = (site,)
    return list(conn.execute(
        f"SELECT {', '.join(_quote(column) for column in selected)} FROM ap_extension_points {where} ORDER BY id",
        args,
    ))


def _design_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "rail_ap_design_version" not in tables:
        return []
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(rail_ap_design_version)")}
    selected = [
        column for column in ("rowid", "id", "project_id", "status", "revision", "created_at", "data_json")
        if column in columns or column == "rowid"
    ]
    return list(conn.execute(
        f"SELECT {', '.join(_quote(column) if column != 'rowid' else 'rowid' for column in selected)} "
        "FROM rail_ap_design_version ORDER BY rowid"
    ))


def _walk_station_records(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(item: Any, path: str) -> None:
        if isinstance(item, dict):
            uid = str(item.get("station_uid") or item.get("node_uid") or "").strip()
            name = str(
                item.get("formal_name")
                or item.get("official_name")
                or item.get("mapped_station_name")
                or item.get("station_name")
                or item.get("name")
                or ""
            ).strip()
            if uid and name:
                found.append({"path": path, "uid": uid, "name": name})
            for key, child in item.items():
                walk(child, f"{path}.{key}")
        elif isinstance(item, list):
            for index, child in enumerate(item):
                walk(child, f"{path}[{index}]")

    walk(value, "data")
    return found


def _candidates(conn: sqlite3.Connection, site: str) -> list[dict[str, Any]]:
    nodes = [dict(row) for row in conn.execute(
        "SELECT node_uid, code, official_name FROM rail_infra_node "
        "WHERE COALESCE(node_type, '')='station' ORDER BY code, node_uid"
    )]
    by_key: dict[tuple[str, str], list[str]] = defaultdict(list)
    for node in nodes:
        by_key[(str(node.get("code") or "").strip(), str(node.get("official_name") or "").strip())].append(str(node["node_uid"]))
    by_name: dict[str, list[str]] = defaultdict(list)
    for node in nodes:
        by_name[str(node.get("official_name") or "").strip()].append(str(node["node_uid"]))
    result = []
    for row in _base_rows(conn, site):
        payload = _json(row["raw_payload_json"])
        code = str(payload.get("code") or "").strip()
        name = str(row["station_name"] or payload.get("canonical_station_name") or "").strip()
        old_uid = str(payload.get("node_uid") or "").strip()
        matches = by_key.get((code, name), [])
        status = "NO_STABLE_NODE_EXACT_CODE_NAME"
        if len(matches) == 1:
            status = "CANONICAL" if matches[0] == old_uid else "STALE_UID_EXACT_CODE_NAME"
        elif len(matches) > 1:
            status = "AMBIGUOUS_CODE_NAME"
        result.append({
            "site_id": site,
            "table_name": "ap_extension_points",
            "row_id": int(row["id"]),
            "station_id": str(row["station_id"] or ""),
            "station_name": str(row["station_name"] or ""),
            "code": code,
            "old_node_uid": old_uid,
            "canonical_node_uid": matches[0] if len(matches) == 1 else "",
            "candidate_node_uids": matches,
            "status": status,
            "old_raw_payload_json": str(row["raw_payload_json"] or ""),
            "old_updated_at": str(row["updated_at"] or "") if "updated_at" in row.keys() else "",
        })
    for row in _design_rows(conn):
        payload_text = str(row["data_json"] or "")
        payload = _json(payload_text)
        records = _walk_station_records(payload)
        changes: dict[tuple[str, str], list[str]] = defaultdict(list)
        change_names: dict[tuple[str, str], str] = {}
        for record in records:
            matches = by_name.get(record["name"], [])
            if len(matches) == 1 and record["uid"] != matches[0]:
                changes[(record["uid"], matches[0])].append(record["path"])
                change_names[(record["uid"], matches[0])] = record["name"]
        status = "CANONICAL"
        old_uid = ""
        canonical_uid = ""
        paths: list[str] = []
        if len(changes) == 1:
            (old_uid, canonical_uid), paths = next(iter(changes.items()))
            status = "STALE_UID_EXACT_OFFICIAL_NAME"
        elif len(changes) > 1:
            status = "MULTIPLE_STALE_UIDS_REQUIRES_REVIEW"
        result.append({
            "site_id": site,
            "table_name": "rail_ap_design_version",
            "row_id": int(row["rowid"]),
            "station_id": str(row["id"] or ""),
            "station_name": change_names.get((old_uid, canonical_uid), "") if status == "STALE_UID_EXACT_OFFICIAL_NAME" else "",
            "code": "",
            "old_node_uid": old_uid,
            "canonical_node_uid": canonical_uid,
            "candidate_node_uids": [canonical_uid] if canonical_uid else [],
            "status": status,
            "old_raw_payload_json": payload_text,
            "old_updated_at": str(row["created_at"] or ""),
            "design_paths": paths,
            "design_status": str(row["status"] or ""),
            "design_revision": int(row["revision"] or 0),
        })
    return result


def _ensure_map_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {_MAP_TABLE} (
            repair_id INTEGER PRIMARY KEY AUTOINCREMENT,
            repair_key TEXT NOT NULL UNIQUE,
            site_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            row_id INTEGER NOT NULL,
            station_id TEXT NOT NULL,
            station_name TEXT NOT NULL,
            code TEXT NOT NULL,
            old_node_uid TEXT NOT NULL,
            canonical_node_uid TEXT NOT NULL,
            old_raw_payload_json TEXT NOT NULL,
            old_updated_at TEXT NOT NULL,
            repaired_at TEXT NOT NULL,
            action TEXT NOT NULL
        )"""
    )


def _integrity(conn: sqlite3.Connection) -> dict[str, Any]:
    quick = str(conn.execute("PRAGMA quick_check").fetchone()[0])
    integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    foreign = [dict(row) for row in conn.execute("PRAGMA foreign_key_check")]
    return {"quick_check": quick, "integrity_check": integrity, "foreign_key_check": foreign}


def _apply(conn: sqlite3.Connection, candidates: list[dict[str, Any]], *, site: str, rollback: bool) -> list[dict[str, Any]]:
    _ensure_map_table(conn)
    changed: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if rollback:
        rows = list(conn.execute(
            f"SELECT * FROM {_MAP_TABLE} WHERE site_id=? AND action='APPLIED' ORDER BY repair_id DESC",
            (site,),
        ))
        for row in rows:
            if row["table_name"] == "ap_extension_points":
                current = conn.execute(
                    "SELECT raw_payload_json FROM ap_extension_points WHERE id=?",
                    (row["row_id"],),
                ).fetchone()
                if current is None:
                    raise RuntimeError(f"回滚目标不存在：ap_extension_points.id={row['row_id']}")
                updated = conn.execute(
                    "UPDATE ap_extension_points SET raw_payload_json=?, updated_at=? WHERE id=?",
                    (row["old_raw_payload_json"], row["old_updated_at"], row["row_id"]),
                ).rowcount
            elif row["table_name"] == "rail_ap_design_version":
                current = conn.execute(
                    "SELECT data_json FROM rail_ap_design_version WHERE rowid=?",
                    (row["row_id"],),
                ).fetchone()
                if current is None:
                    raise RuntimeError(f"回滚目标不存在：rail_ap_design_version.rowid={row['row_id']}")
                updated = conn.execute(
                    "UPDATE rail_ap_design_version SET data_json=? WHERE rowid=?",
                    (row["old_raw_payload_json"], row["row_id"]),
                ).rowcount
            else:
                raise RuntimeError(f"不支持的回滚表：{row['table_name']}")
            if updated != 1:
                raise RuntimeError(f"回滚目标未更新唯一行：{row['table_name']} rowid={row['row_id']}")
            conn.execute(
                f"UPDATE {_MAP_TABLE} SET action='ROLLED_BACK', repaired_at=? WHERE repair_id=?",
                (now, row["repair_id"]),
            )
            changed.append({"row_id": row["row_id"], "action": "ROLLED_BACK", "old_node_uid": row["old_node_uid"], "canonical_node_uid": row["canonical_node_uid"]})
        return changed
    for item in candidates:
        if item["status"] not in {"STALE_UID_EXACT_CODE_NAME", "STALE_UID_EXACT_OFFICIAL_NAME"}:
            continue
        repair_key = f"{site}:{item['table_name']}:{item['row_id']}:{item['old_node_uid']}:{item['canonical_node_uid']}"
        if item["table_name"] == "ap_extension_points":
            payload = _json(item["old_raw_payload_json"])
            payload["node_uid"] = item["canonical_node_uid"]
            replacement = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            update_sql = "UPDATE ap_extension_points SET raw_payload_json=?, updated_at=? WHERE id=? AND raw_payload_json=?"
            update_args = (replacement, now, item["row_id"], item["old_raw_payload_json"])
        elif item["table_name"] == "rail_ap_design_version":
            replacement = item["old_raw_payload_json"].replace(item["old_node_uid"], item["canonical_node_uid"])
            update_sql = "UPDATE rail_ap_design_version SET data_json=? WHERE rowid=? AND data_json=?"
            update_args = (replacement, item["row_id"], item["old_raw_payload_json"])
        else:
            raise RuntimeError(f"不支持的修复表：{item['table_name']}")
        conn.execute(
            f"INSERT OR IGNORE INTO {_MAP_TABLE} (repair_key,site_id,table_name,row_id,station_id,station_name,code,old_node_uid,canonical_node_uid,old_raw_payload_json,old_updated_at,repaired_at,action) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (repair_key, site, item["table_name"], item["row_id"], item["station_id"], item["station_name"], item["code"], item["old_node_uid"], item["canonical_node_uid"], item["old_raw_payload_json"], item["old_updated_at"], now, "APPLIED"),
        )
        updated = conn.execute(update_sql, update_args).rowcount
        if updated != 1:
            raise RuntimeError(f"stale UID 校正未更新唯一行：id={item['row_id']}")
        changed.append({
            "row_id": item["row_id"],
            "action": "APPLIED",
            "station_id": item["station_id"],
            "station_name": item["station_name"],
            "code": item["code"],
            "old_node_uid": item["old_node_uid"],
            "canonical_node_uid": item["canonical_node_uid"],
            "repair_key": repair_key,
        })
    return changed


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    database = Path(args.database).expanduser().resolve()
    if database.is_symlink() or not database.is_file():
        raise SystemExit(f"数据库不存在或为符号链接：{database}")
    root = Path(args.data_root).expanduser().resolve() if args.data_root else data_root_for_path(database)
    try:
        require_non_production_data_root(root, "repair_nc_field_018_019")
    except ProductionWriteBlockedError as exc:
        raise SystemExit(str(exc)) from exc
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    read_only = not (args.apply or args.rollback)
    with closing(_connect(database, read_only=read_only)) as conn:
        before_revision = _revision(conn)
        if args.expected_revision and args.expected_revision != before_revision:
            raise SystemExit(f"revision 不匹配：expected={args.expected_revision} actual={before_revision}")
        candidates = _candidates(conn, str(args.site))
        report: dict[str, Any] = {
            "format": "nc-field-018-019-repair-v1",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "database": str(database),
            "data_root": str(root),
            "site_id": str(args.site),
            "mode": "rollback" if args.rollback else "apply" if args.apply else "dry-run",
            "before_revision": before_revision,
            "candidate_counts": {},
            "candidates": candidates,
            "changed": [],
        }
        counts: dict[str, int] = defaultdict(int)
        for candidate in candidates:
            counts[candidate["status"]] += 1
        report["candidate_counts"] = dict(sorted(counts.items()))
        if args.apply or args.rollback:
            if args.confirm != _CONFIRM:
                raise SystemExit(f"apply/rollback 需要 --confirm {_CONFIRM}")
            try:
                report["changed"] = _apply(conn, candidates, site=str(args.site), rollback=bool(args.rollback))
                checks = _integrity(conn)
                report["integrity_after"] = checks
                if checks["quick_check"] != "ok" or checks["integrity_check"] != "ok" or checks["foreign_key_check"]:
                    raise RuntimeError(f"数据库完整性校验失败：{checks}")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        report["after_revision"] = _revision(conn)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "mode": report["mode"], "before_revision": before_revision, "after_revision": report["after_revision"], "candidate_counts": report["candidate_counts"], "changed_count": len(report["changed"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
