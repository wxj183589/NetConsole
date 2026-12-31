"""D24 V1 historical asset inventory; read-only against the source root."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path


SENSITIVE = re.compile(
    r"(?:secret|credential|password|passwd|token|api[_-]?key|private|\.env$|\.pem$|\.key$|\.pfx$|\.p12$)",
    re.IGNORECASE,
)
TIME_NAME = re.compile(
    r"(?:time|date|created|updated|timestamp|occur|start|end|received|collected|heartbeat|last_seen)",
    re.IGNORECASE,
)
DATE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")

CATEGORIES = {
    "DEVICE": re.compile(r"device|inventory|asset", re.I),
    "AC": re.compile(r"(?:^|[_-])ac(?:$|[_-])|access.?controller|controller", re.I),
    "FIT_AP": re.compile(r"fit|access.?point|(?:^|[_-])ap(?:$|[_-])", re.I),
    "SYSLOG": re.compile(r"syslog|system.?log", re.I),
    "QUICK_PING": re.compile(r"quick.?ping|ping", re.I),
    "HEARTBEAT": re.compile(r"heartbeat|keepalive|keep.?alive", re.I),
    "MESH_MR": re.compile(r"mesh|(?:^|[_-])mr(?:$|[_-])", re.I),
    "OPTICAL": re.compile(r"optical|attenuation|light.?loss|fiber|fibre", re.I),
    "LLDP": re.compile(r"lldp", re.I),
    "RAW": re.compile(r"raw", re.I),
    "FACTS": re.compile(r"facts?", re.I),
    "HISTORY": re.compile(r"history|historical", re.I),
    "TASKS": re.compile(r"tasks?", re.I),
}
STORAGE_HINTS = {"backup", "backups", "runtime", "staging", "migration", "migrations", "config", "site", "sites", "agent", "agents"}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def is_reparse(stat_result: os.stat_result) -> bool:
    return bool(getattr(stat_result, "st_file_attributes", 0) & 0x400)


def safe_stat(path: Path) -> dict:
    try:
        s = path.stat(follow_symlinks=False)
        return {"size": s.st_size, "mtime_ns": s.st_mtime_ns, "mode": s.st_mode}
    except OSError as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_date(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    match = DATE.search(text)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    if isinstance(value, (int, float)):
        try:
            number = float(value)
            if 946684800 <= number <= 4102444800:
                return dt.datetime.fromtimestamp(number, dt.timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            pass
    return "present"


def classify(relative: str) -> tuple[str, str, str, str]:
    path = Path(relative)
    name = path.name
    hits = [label for label, pattern in CATEGORIES.items() if pattern.search(name)]
    category = hits[0] if len(hits) == 1 else ("MULTI:" + "+".join(hits) if hits else "UNKNOWN")
    storage = next((part.lower() for part in path.parts[:-1] if part.lower() in STORAGE_HINTS), "none")
    lower = relative.lower()
    d24 = "D24_HINT" if re.search(r"(?:^|[^a-z0-9])d24(?:[^a-z0-9]|$)", lower) else "NO_D24_HINT"
    d25 = "D25_HINT" if re.search(r"(?:^|[^a-z0-9])d25(?:[^a-z0-9]|$)", lower) else "NO_D25_HINT"
    return category, storage, d24, d25


def content_class(relative: str, sqlite_candidate: bool) -> str:
    lower = relative.lower()
    suffix = Path(relative).suffix.lower()
    if sqlite_candidate or suffix in {".db", ".sqlite", ".sqlite3"}:
        return "SQLITE"
    if "raw" in lower or suffix in {".raw", ".pcap", ".pcapng", ".bin"}:
        return "RAW"
    if "syslog" in lower or re.search(r"(?:log|trace|event|audit)", Path(relative).name, re.I) or suffix in {".log", ".trace", ".out", ".syslog"}:
        return "ORIGINAL_LOG"
    if suffix in {".json", ".jsonl", ".csv", ".tsv", ".xml", ".yaml", ".yml", ".sql"}:
        return "STRUCTURED"
    return "OTHER"


def iso_date(mtime_ns: int) -> str:
    return dt.datetime.fromtimestamp(mtime_ns / 1_000_000_000, dt.timezone.utc).date().isoformat()


def sensitive_path(relative: str) -> bool:
    return any(SENSITIVE.search(part) for part in Path(relative).parts)


def sqlite_inspect(path: Path, stable: bool, relative: str) -> dict:
    wal = Path(str(path) + "-wal")
    shm = Path(str(path) + "-shm")
    sidecars = [name for name, candidate in (("wal", wal), ("shm", shm)) if candidate.exists()]
    if not stable:
        return {"state": "UNVERIFIED_UNSTABLE", "sidecars": sidecars}
    if sidecars:
        return {"state": "UNVERIFIED_WAL_OR_SHM", "sidecars": sidecars}
    try:
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=1)
        try:
            conn.execute("PRAGMA query_only=1")
            quick = conn.execute("PRAGMA quick_check(1)").fetchone()[0]
            if quick != "ok":
                return {"state": "UNVERIFIED_QUICK_CHECK", "sidecars": sidecars}
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
            application_id = conn.execute("PRAGMA application_id").fetchone()[0]
            table_rows = []
            for table_name, table_type in conn.execute(
                "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') ORDER BY name"
            ):
                if table_type != "table":
                    table_rows.append({"columns": [], "count": None, "time": None})
                    continue
                ident = '"' + table_name.replace('"', '""') + '"'
                columns = [row[1] for row in conn.execute(f"PRAGMA table_info({ident})")]
                count = conn.execute(f"SELECT COUNT(*) FROM {ident}").fetchone()[0]
                time_fields = [column for column in columns if TIME_NAME.search(column)]
                ranges = []
                for column in time_fields[:3]:
                    col_ident = '"' + column.replace('"', '""') + '"'
                    minimum, maximum = conn.execute(
                        f"SELECT MIN({col_ident}), MAX({col_ident}) FROM {ident}"
                    ).fetchone()
                    ranges.append({"field": column, "min": normalize_date(minimum), "max": normalize_date(maximum)})
                table_rows.append({"columns": columns, "count": count, "time": ranges})
            return {
                "state": "VERIFIED_READ_ONLY",
                "quick_check": quick,
                "user_version": user_version,
                "application_id": application_id,
                "tables": table_rows,
            }
        finally:
            conn.close()
    except Exception as exc:  # SQLite files in old exports are not uniform.
        return {"state": "UNVERIFIED_SQLITE_ERROR", "error": type(exc).__name__}


def walk_files(root: Path):
    stack = [root]
    reparse_dirs = 0
    walk_errors = []
    while stack:
        directory = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda item: item.name.lower())
        except OSError as exc:
            walk_errors.append({"relative": str(directory.relative_to(root)), "error": type(exc).__name__})
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                stat_result = entry.stat(follow_symlinks=False)
                if is_reparse(stat_result) or entry.is_symlink():
                    if entry.is_dir(follow_symlinks=False):
                        reparse_dirs += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                elif entry.is_file(follow_symlinks=False):
                    yield path, walk_errors, reparse_dirs
            except OSError as exc:
                walk_errors.append({"relative": str(path.relative_to(root)), "error": type(exc).__name__})
    yield None, walk_errors, reparse_dirs


def write_reports(output: Path, root: Path, records: list[dict], walk_errors: list[dict], reparse_dirs: int, started: str, finished: str, args: argparse.Namespace) -> dict:
    by_category = Counter(record["category"] for record in records)
    by_storage = Counter(record["storage_hint"] for record in records)
    by_content = Counter(record.get("content_class", "UNKNOWN") for record in records)
    by_top_level = Counter(record.get("top_level", "UNKNOWN") for record in records)
    dates = [record["mtime_date"] for record in records if record.get("mtime_date")]
    site_stats = defaultdict(lambda: {"files": 0, "bytes": 0, "oldest": None, "newest": None})
    for record in records:
        site = record.get("site_id", "NO_SITE")
        stats = site_stats[site]
        stats["files"] += 1
        stats["bytes"] += record.get("size", 0)
        date = record.get("mtime_date")
        if date and (stats["oldest"] is None or date < stats["oldest"]):
            stats["oldest"] = date
        if date and (stats["newest"] is None or date > stats["newest"]):
            stats["newest"] = date
    hash_groups = defaultdict(list)
    for record in records:
        if record.get("sha256"):
            hash_groups[record["sha256"]].append(record["asset_id"])
    duplicate_groups = [assets for assets in hash_groups.values() if len(assets) > 1]
    sqlite = [record for record in records if record.get("sqlite")]
    sqlite_verified = [record for record in sqlite if record["sqlite"].get("state") == "VERIFIED_READ_ONLY"]
    unstable = [record for record in records if record.get("unstable")]
    skipped = [record for record in records if record.get("hash_state") != "HASHED"]
    total_bytes = sum(record.get("size", 0) for record in records)
    counts = {
        "files": len(records),
        "bytes": total_bytes,
        "hashed": sum(record.get("hash_state") == "HASHED" for record in records),
        "hash_skipped_or_failed": len(skipped),
        "unstable": len(unstable),
        "sqlite_candidates": len(sqlite),
        "sqlite_verified": len(sqlite_verified),
        "duplicate_hash_groups": len(duplicate_groups),
        "walk_errors": len(walk_errors),
        "reparse_dirs_skipped": reparse_dirs,
        "oldest_mtime_utc": min(dates) if dates else None,
        "newest_mtime_utc": max(dates) if dates else None,
        "site_groups": len([key for key in site_stats if key != "NO_SITE"]),
    }
    status = "PARTIAL" if skipped or unstable or walk_errors or any(record.get("sqlite", {}).get("state", "").startswith("UNVERIFIED") for record in sqlite) else "PASS"
    manifest = {
        "task": "D24-20270101",
        "state": status,
        "started": started,
        "finished": finished,
        "source_root": "<source-root>",
        "source_sha": args.source_sha,
        "requested_model": args.model,
        "requested_effort": args.effort,
        "counts": counts,
        "note": "Private manifest uses source-relative paths; sensitive-named files are not content-read or hashed.",
    }
    (output / "D24_TASK_STATUS.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with (output / "D24_PRIVATE_MANIFEST.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    with (output / "SHA256SUMS.txt").open("w", encoding="utf-8") as handle:
        for record in records:
            if record.get("sha256"):
                handle.write(f"{record['sha256']}  {record['asset_id']}\n")

    def table(counter: Counter) -> str:
        return "\n".join(f"| {key} | {value} |" for key, value in sorted(counter.items())) or "| none | 0 |"

    site_table = "\n".join(
        f"| {site} | {stats['files']:,} | {stats['bytes']:,} | {stats['oldest']} to {stats['newest']} |"
        for site, stats in sorted(site_stats.items())
        if site != "NO_SITE"
    ) or "| none | 0 | - |"

    summary = f"""# D24 V1 历史资产只读盘点摘要

状态：**{status}**（只读盘点完成，但存在明确的未验证边界）。

| 项目 | 结果 |
|---|---:|
| 文件数 | {counts['files']:,} |
| 文件总大小 | {counts['bytes']:,} bytes |
| 已计算 SHA-256 | {counts['hashed']:,} |
| 跳过或哈希失败 | {counts['hash_skipped_or_failed']:,} |
| 元数据不稳定 | {counts['unstable']:,} |
| SQLite 候选 | {counts['sqlite_candidates']:,} |
| SQLite immutable 只读核验 | {counts['sqlite_verified']:,} |
| 重复哈希组 | {counts['duplicate_hash_groups']:,} |
| 遍历错误 | {counts['walk_errors']:,} |
| 跳过的 reparse 目录 | {counts['reparse_dirs_skipped']:,} |
| 文件 mtime 范围（UTC 日期） | {counts['oldest_mtime_utc']} 至 {counts['newest_mtime_utc']} |
| 脱敏局点组数 | {counts['site_groups']:,} |

时间范围仅基于文件元数据；SQLite 内部时间聚合见资产清单。D24/D25 归属只按文件名线索计数，未将 UNKNOWN 强行归类。

起始正式 nc-v2 SHA：`{args.source_sha}`（按任务输入记录，未改写源根）。

执行约束：源根只读；未复制、迁移、修复、checkpoint、VACUUM 或写入 V2；公开报告不含真实设备名、IP、MAC、凭据值、日志正文或源路径。完整相对路径仅在本目录私有 manifest 中保存。

模型字段记录任务要求 `{args.model}` / `{args.effort}`；当前会话不能独立证明运行时模型身份。旧重试执行器曾无产出运行，已停止，不能作为本报告证据。
"""
    (output / "D24_EXECUTIVE_SUMMARY.md").write_text(summary, encoding="utf-8")

    inventory = f"""# D24 V1 Asset Inventory

## 盘点范围与证据边界

- 源根以 `<source-root>` 表示；仅读取目录项、文件元数据、文件头和可安全核验的 SQLite 结构聚合。
- 不跟踪 symlink/reparse point；不读取敏感命名文件的内容，不输出路径、账号、密钥、真实 IP/MAC/设备名或日志正文。
- `D24_HINT` / `D25_HINT` 是文件名线索，不是业务事实；未命中的资产保持 UNKNOWN。
- 资产编号 `asset-000001` 等与私有 manifest 一一对应，公开报告不暴露源文件名。

## 业务类别计数

| category | files |
|---|---:|
{table(by_category)}

## 存储位置线索（非业务分类）

| storage hint | files |
|---|---:|
{table(by_storage)}

这些线索只用于后续区分 backups/runtime/staging 等可能重复或非业务资源；重复判断以 SHA-256 为依据，不能仅凭目录名结论。

## 文件载荷分类与顶层分组

| content class | files |
|---|---:|
{table(by_content)}

| top-level group | files |
|---|---:|
{table(by_top_level)}

`RAW` 和 `ORIGINAL_LOG` 仅由文件名/扩展名线索分类，未读取日志正文；分类结果不是业务语义证明。

## 脱敏局点聚合

| site group | files | bytes | mtime UTC range |
|---|---:|---:|---|
{site_table}

局点名称已替换为稳定的 `site-####` 标识；完整相对路径只在私有 manifest 中保留。全体文件 mtime（UTC 日期）范围：`{counts['oldest_mtime_utc']}` 至 `{counts['newest_mtime_utc']}`。

## SQLite 结果

- 候选：{counts['sqlite_candidates']}；immutable 只读结构核验：{counts['sqlite_verified']}。
- 有 WAL/SHM、元数据变化、打不开或其他不安全条件的候选均为 `UNVERIFIED`；本盘点没有 checkpoint、VACUUM、修复或迁移。
- SQLite 表计数、字段集合和脱敏日期聚合保存在私有 manifest；值正文未读取或输出。

## D24 / D25 映射

- D24 文件名线索数量：{sum(record['d24_hint'] == 'D24_HINT' for record in records)}。
- D25 文件名线索数量：{sum(record['d25_hint'] == 'D25_HINT' for record in records)}。
- 其余资产及冲突线索：UNKNOWN，留给 D25 映射批次按业务证据处理。
"""
    (output / "D24_V1_ASSET_INVENTORY.md").write_text(inventory, encoding="utf-8")

    prep = f"""# D24 转换准备方案（只读）

状态：**仅完成盘点与准备建议，未执行 D25 转换，未写入正式 V2**。

## 先决条件

1. 由 Dot 复核 `D24_TASK_STATUS.json`、`D24_PRIVATE_MANIFEST.jsonl` 与本报告，并确认源快照稳定。
2. 对 `UNVERIFIED` SQLite 资产取得无活动写入、无 WAL/SHM 风险的可审计快照；不要把 immutable 模式当作自动包含 WAL 最新内容。
3. 以 schema/字段/聚合时间窗口复核资产类型；UNKNOWN 和多重命中不得自动映射。
4. 为 D25 建立独立映射表和最小 fixture；禁止把完整真实数据复制进测试或 Git。

## 推荐转换顺序

`Raw/Facts/History` 证据核对 → 设备/AC/FIT-AP 主体映射 → Syslog/LLDP/Heartbeat/Quick Ping → MESH-MR/光衰 → 历史 Tasks → 去重与时间一致性审计 → 仅在明确授权下写入候选库。

## 不应自动化的事项

- 不按 `backups/runtime/staging` 目录名直接当作业务数据。
- 不覆盖生产/V2 数据，不回写源根，不删除旧资产。
- 不把 D25 文件名线索当作 D24 归属，不猜测设备身份或网络地址。
- 不在有活动边车、WAL/SHM 或前后元数据不一致时宣称数据完整。

## 当前风险

- 本批次有 {counts['hash_skipped_or_failed']} 个文件未得到完整 SHA-256 证据，{counts['unstable']} 个文件元数据不稳定，{counts['sqlite_candidates'] - counts['sqlite_verified']} 个 SQLite 候选未完成 immutable 结构核验。
    - 旧 D24 重试进程曾处于无产出运行状态；已确认属于本任务并停止，未让它覆盖本次报告。
"""
    (output / "D24_CONVERSION_PREPARATION.md").write_text(prep, encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=r"D:\NetConsoleData-dev")
    parser.add_argument("--output", required=True, help="new isolated directory under VLAB evidence")
    parser.add_argument("--source-sha", default="09ed2b29bce626da5a249059bfe5f73dd9ff9c53")
    parser.add_argument("--model", default="GPT-5.6 Luna XH (requested; runtime identity not independently verified)")
    parser.add_argument("--effort", default="xhigh")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    output = Path(args.output).resolve()
    if not root.is_dir():
        print(f"source root unavailable: {root}", file=sys.stderr)
        return 2
    evidence = Path(r"D:\NetConsoleData-vlab\evidence").resolve()
    if evidence not in output.parents or root == output or root in output.parents or output in root.parents or output.exists():
        parser.error("output must be a new isolated VLAB evidence directory, disjoint from the source")
    output.mkdir(parents=True, exist_ok=False)
    started = utc_now()
    records = []
    walk_errors = []
    reparse_dirs = 0
    site_map = {}
    for path, errors, reparses in walk_files(root):
        walk_errors = errors
        reparse_dirs = reparses
        if path is None:
            break
        relative = str(path.relative_to(root)).replace("\\", "/")
        before = safe_stat(path)
        if "error" in before:
            record = {"relative_path": relative, "error": before["error"], "hash_state": "STAT_FAILED"}
            records.append(record)
            continue
        category, storage, d24_hint, d25_hint = classify(relative)
        parts = Path(relative).parts
        site_key = parts[1].lower() if len(parts) >= 2 and parts[0].lower() == "sites" else None
        if site_key is not None and site_key not in site_map:
            site_map[site_key] = f"site-{len(site_map) + 1:04d}"
        asset_id = f"asset-{len(records) + 1:06d}"
        record = {
            "asset_id": asset_id,
            "relative_path": relative,
            "size": before["size"],
            "mtime_ns_before": before["mtime_ns"],
            "category": category,
            "storage_hint": storage,
            "d24_hint": d24_hint,
            "d25_hint": d25_hint,
            "top_level": parts[0] if parts else "UNKNOWN",
            "site_id": site_map.get(site_key, "NO_SITE"),
            "hash_state": "NOT_ATTEMPTED",
        }
        if sensitive_path(relative):
            record["hash_state"] = "SKIPPED_SENSITIVE_NAME"
        else:
            try:
                with path.open("rb") as handle:
                    header = handle.read(16)
                if header == b"SQLite format 3\x00":
                    record["sqlite_candidate"] = True
            except OSError as exc:
                record["read_error"] = type(exc).__name__
            try:
                record["sha256"] = sha256(path)
                record["hash_state"] = "HASHED"
            except OSError as exc:
                record["hash_state"] = "HASH_FAILED"
                record["hash_error"] = type(exc).__name__
        after = safe_stat(path)
        record["mtime_ns_after"] = after.get("mtime_ns")
        record["mtime_date"] = iso_date(before["mtime_ns"])
        record["unstable"] = before.get("size") != after.get("size") or before.get("mtime_ns") != after.get("mtime_ns")
        if record.get("sqlite_candidate"):
            record["sqlite"] = sqlite_inspect(path, not record["unstable"], relative)
        record["content_class"] = content_class(relative, bool(record.get("sqlite_candidate")))
        records.append(record)
        if len(records) % 250 == 0:
            print(f"processed={len(records)}", flush=True)
    finished = utc_now()
    manifest = write_reports(output, root, records, walk_errors, reparse_dirs, started, finished, args)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
