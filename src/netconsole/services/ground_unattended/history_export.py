"""Streaming history report executed exclusively by the existing Export Process."""

from __future__ import annotations

import csv
import hashlib
import json
from zipfile import ZipFile
from pathlib import Path
from typing import Any, Callable, Mapping

from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.ground_unattended.history_query import GroundHistoryQueryService
from netconsole.services.ground_unattended.raw_query import _parse_time
from netconsole.services.ground_unattended.archive_reader import GroundArchiveReader, GroundArchiveReadError
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository


def export_ground_history_csv(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    query = GroundHistoryQueryService(Path(str(payload["db_path"])), site_id=str(payload["site_id"]))
    filters = dict(payload.get("filters") or {})
    fields = ("record_id", "data_type", "ts", "run_id", "train_id", "mr_id", "mr_role", "event_type", "status", "summary", "details")

    def checkpoint(count: int) -> None:
        if should_cancel and should_cancel():
            raise ExportCancelled("导出已取消")
        if progress:
            progress("write_history", count, 0, f"已导出 {count} 条历史索引")

    checkpoint(0)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("记录标识", "数据类型", "记录时间", "运行标识", "列车", "MR UUID", "CT/CW", "事件类型", "状态", "摘要", "原始索引详情"))
        for row in query.iter_export_rows(**filters):
            values = {**row, "details": json.dumps(row["details"], ensure_ascii=False, separators=(",", ":"))}
            # Treat device-origin text as text when opened in Excel/WPS.
            writer.writerow([_csv_text(values.get(field, "")) for field in fields])
            count += 1
            if count % 500 == 0:
                checkpoint(count)
    checkpoint(count)
    return count


def _csv_text(value: object) -> str:
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_ground_history_json(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    site_id = str(payload["site_id"])
    query = GroundHistoryQueryService(Path(str(payload["db_path"])), site_id=site_id)
    filters = dict(payload.get("filters") or {})

    def checkpoint(count: int) -> None:
        if should_cancel and should_cancel():
            raise ExportCancelled("导出已取消")
        if progress:
            progress("write_history", count, 0, f"已导出 {count} 条历史索引")

    checkpoint(0)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        handle.write('{"site_id":')
        json.dump(site_id, handle, ensure_ascii=False)
        handle.write(',"filters":')
        json.dump(filters, handle, ensure_ascii=False)
        handle.write(',"items":[')
        for row in query.iter_export_rows(**filters):
            if count:
                handle.write(",")
            json.dump(row, handle, ensure_ascii=False, separators=(",", ":"))
            count += 1
            if count % 500 == 0:
                checkpoint(count)
        handle.write("]}\n")
    checkpoint(count)
    return count


def export_ground_archive_syslog(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    repository = GroundUnattendedRepository(Path(str(payload["db_path"])), site_id=str(payload["site_id"]), read_only=True)
    reader = GroundArchiveReader(repository)
    filters = payload["filters"]
    run_id = str(filters["run_id"])
    start = _parse_time(str(filters.get("start_at") or ""))
    end = _parse_time(str(filters.get("end_at") or ""))
    inspection = reader.inspect_run(run_id)
    if inspection is None:
        raise GroundArchiveReadError("所选运行没有就绪归档")
    files = {}
    for row in repository.list_raw_files_for_run(run_id):
        if row.get("data_type") != "syslog" or row.get("archive_status") != "ARCHIVED":
            continue
        entry = reader.entry_for_registered_file(row)
        if entry in files:
            raise GroundArchiveReadError(f"归档成员存在重复登记：{entry}")
        files[entry] = row
    if not files:
        raise GroundArchiveReadError("所选归档没有登记的原始 Syslog")
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    members = []
    with ZipFile(path, "w") as output:
        for entry, registered in sorted(files.items()):
            if should_cancel and should_cancel():
                raise ExportCancelled("导出已取消")
            digest = hashlib.sha256()
            selected = 0
            scanned = 0
            missing_time = 0
            with output.open(entry, "w", force_zip64=True) as member:
                for scanned, (line, _entry) in enumerate(reader.iter_registered_lines(inspection, registered), 1):
                    if scanned % 500 == 0 and should_cancel and should_cancel():
                        raise ExportCancelled("导出已取消")
                    if start or end:
                        try:
                            record = json.loads(line)
                        except (ValueError, UnicodeError):
                            record = {}
                        timestamp = _parse_time(str(record.get("receive_time") or "")) if isinstance(record, dict) else None
                        if timestamp is None:
                            missing_time += 1
                            continue
                        if (start and timestamp < start) or (end and timestamp > end):
                            continue
                    member.write(line)
                    digest.update(line)
                    selected += 1
                    count += 1
            members.append({
                "path": entry, "file_id": registered.get("file_id"),
                "source_line_count": scanned, "exported_line_count": selected,
                "missing_time_count": missing_time, "sha256": digest.hexdigest(),
            })
            if progress:
                progress("write_history", count, 0, f"已导出 {count} 条原始 Syslog")
        output.writestr("export-manifest.json", json.dumps({
            "site_id": payload["site_id"], "run_id": run_id,
            "source_archive_sha256": inspection.archive_sha256,
            "start_at": filters.get("start_at"), "end_at": filters.get("end_at"),
            "exported_line_count": count, "members": members,
        }, ensure_ascii=False, indent=2))
    return count
