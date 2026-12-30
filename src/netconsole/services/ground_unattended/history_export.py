"""Streaming history report executed exclusively by the existing Export Process."""

from __future__ import annotations

import csv
import base64
import gzip
import hashlib
import json
from contextlib import closing
from itertools import islice
from zipfile import ZipFile
from pathlib import Path
from typing import Any, Callable, Mapping

from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.ground_unattended.history_query import GroundHistoryQueryService
from netconsole.services.ground_unattended.raw_query import GroundRawStreamQueryService, _active_lines, _parse_time
from netconsole.services.ground_unattended.quick_ping import open_quick_ping_segment
from netconsole.services.ground_unattended.archive_reader import GroundArchiveReader, GroundArchiveReadError
from netconsole.services.ground_unattended.heartbeat_supervisor import HEARTBEAT_STREAM_ID
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.repositories.ground_probe_facts import GroundProbeFactsRepository, VEHICLE_QUALITY_GROUP_BY


def _export_rows(payload, should_cancel):
    filters = dict(payload.get("filters") or {})
    query = GroundHistoryQueryService(Path(str(payload["db_path"])), site_id=str(payload["site_id"]))
    if not payload.get("raw_records"):
        yield from query.iter_export_rows(**filters)
        return
    repository = GroundUnattendedRepository(query.db_path, site_id=str(payload["site_id"]), read_only=True)
    run_id = filters["run_id"]
    kind = filters["data_type"]
    stream = GroundRawStreamQueryService(repository)
    start = _parse_time(filters.get("start_at") or "")
    end = _parse_time(filters.get("end_at") or "")
    archive_inspections = {}

    def matches(record, stamp_key):
        if start is None and end is None:
            return True
        stamp = _parse_time(str(record.get(stamp_key) or ""))
        return (
            stamp is not None and (start is None or stamp >= start) and (end is None or stamp <= end)
        )

    def read_archive(relative, registered):
        source_run_id = str(registered["run_id"])
        if source_run_id not in archive_inspections:
            archive_inspections[source_run_id] = stream.archive_reader.inspect_run(source_run_id)
        inspection = archive_inspections[source_run_id]
        if inspection is None:
            if kind == "heartbeat":
                raise ValueError(f"登记的心跳原始文件不可读取：{relative}")
            return
        yield from stream.archive_reader.iter_registered_lines(inspection, registered)

    def read_lines(relative, registered):
        if registered.get("archive_status") == "ARCHIVED":
            yield from read_archive(relative, registered)
            return
        path = stream._registered_path(relative)
        if kind == "quick_ping" and (not path.is_relative_to(stream.root / "quick_ping") or path.suffix != ".ndjson"):
            raise ValueError("Quick Ping 原始文件登记路径不合法")
        if kind == "quick_ping" and (path.is_file() or path.with_suffix(".ndjson.gz").is_file()):
            def validate(candidate):
                stream._registered_path(candidate.relative_to(stream.root).as_posix())

            with open_quick_ping_segment(repository.site_id, run_id, path, validate) as (source, size):
                remaining = size
                while remaining:
                    line = source.readline(min(65537, remaining))
                    if len(line) >= 65537 or not line.endswith(b"\n"):
                        raise ValueError("Quick Ping 原始记录不完整或超过大小限制")
                    remaining -= len(line)
                    yield line, relative
                if source.read(1):
                    raise ValueError("Quick Ping 原始分段大小不一致")
            return
        gzip_relative = str(registered.get("gzip_path") or "")
        if gzip_relative:
            gzip_path = stream._registered_path(gzip_relative)
            if gzip_path.is_file():
                with gzip.open(gzip_path, "rb") as source:
                    for line in source:
                        yield line, relative
                return
        if kind == "heartbeat":
            try:
                for line, _ in _active_lines(path, allow_incomplete_tail=registered.get("status") == "OPEN"):
                    yield line, relative
            except FileNotFoundError:
                # The active file may have moved to a READY archive after listing.
                yield from read_archive(relative, registered)
        elif path.is_file():
            with path.open("rb") as source:
                for line in source:
                    yield line, relative

    if kind == "syslog_parsed":
        rows = (row for row in query.iter_export_rows(**filters) if row["event_type"].startswith("MESH_"))
        while batch := list(islice(rows, 256)):
            requested = {}
            for row in batch:
                details = row["details"]
                file_id, number = details.get("raw_file_id"), details.get("raw_line_number")
                if file_id and isinstance(number, int) and number > 0:
                    requested.setdefault(file_id, set()).add(number)
                row["details"] = {"parsed": details, "raw_payload_base64": None, "raw_status": "NOT AVAILABLE"}
            evidence = {}
            registered_files = repository.get_raw_files_by_ids(requested)
            for file_id, numbers in requested.items():
                registered = registered_files.get(file_id)
                if not registered or registered["run_id"] != run_id or registered["data_type"] != "syslog":
                    continue
                lines = read_lines(registered["relative_path"], registered)
                last_line = max(numbers)
                try:
                    for index, (line, _) in enumerate(lines, 1):
                        if should_cancel and should_cancel():
                            raise ExportCancelled("导出已取消")
                        if index in numbers:
                            record = json.loads(line)
                            raw = record.get("raw_bytes_base64") if isinstance(record, dict) else None
                            if isinstance(raw, str) and raw:
                                try:
                                    decoded = base64.b64decode(raw, validate=True)
                                except ValueError:
                                    decoded = b""
                                if decoded:
                                    evidence[(file_id, index)] = raw
                        if index >= last_line:
                            break
                finally:
                    lines.close()
            for row in batch:
                if should_cancel and should_cancel():
                    raise ExportCancelled("导出已取消")
                details = row["details"]
                parsed = details["parsed"]
                raw = evidence.get((parsed.get("raw_file_id"), parsed.get("raw_line_number")))
                if raw is not None:
                    details.update(raw_payload_base64=raw, raw_status="AVAILABLE")
                yield row
        return

    if kind == "quick_ping":
        run = repository.get_quick_ping_run(run_id) or {}
        if run.get("state") in {"RUNNING", "STOPPING"}:
            raise ValueError("Quick Ping 运行结束后可导出原始记录")
        sources = ((relative, {}) for relative in dict.fromkeys(run.get("segment_paths") or []))
        time_key = "received_at"
    else:
        ping_files = [
            row for row in repository.list_raw_files_for_run(run_id)
            if row["data_type"] == "ping"
            and (not filters.get("mr_id") or row["device_uuid"] == filters["mr_id"])
            and (not filters.get("train_id") or row["train_id"] == filters["train_id"])
        ]
        if not ping_files and kind == "heartbeat" and run_id != HEARTBEAT_STREAM_ID and start and end:
            run = repository.get_run(run_id) or {}
            run_start = _parse_time(run.get("actual_started_at") or run.get("scheduled_start_at") or "")
            run_end = _parse_time(run.get("actual_ended_at") or run.get("scheduled_end_at") or "")
            if run_start and run_end and run_start <= start <= end <= run_end:
                ping_files = repository.list_raw_files_for_run(HEARTBEAT_STREAM_ID)
        sources = ((str(row["relative_path"]), row) for row in ping_files if row["data_type"] == "ping")
        time_key = "ts"

    for relative, registered in sources:
        file_start = _parse_time(str(registered.get("start_time") or ""))
        file_end = _parse_time(str(registered.get("end_time") or ""))
        if (start and file_end and file_end < start) or (end and file_start and file_start > end):
            continue
        if ((filters.get("mr_id") and registered.get("device_uuid") and registered["device_uuid"] != filters["mr_id"])
            or (filters.get("train_id") and registered.get("train_id") and registered["train_id"] != filters["train_id"])):
            continue
        for number, (line, entry) in enumerate(read_lines(relative, registered), 1):
            if should_cancel and should_cancel():
                raise ExportCancelled("导出已取消")
            record = json.loads(line)
            if kind == "quick_ping" and (
                record.get("quick_ping_run_id") != run_id or record.get("site_id") != payload["site_id"]
            ):
                raise ValueError("Quick Ping 原始记录身份校验失败")
            mr_id = str(record.get("mr_id") or registered.get("device_uuid") or "")
            train_id = str(record.get("train_id") or registered.get("train_id") or "")
            if (filters.get("mr_id") and filters["mr_id"] != mr_id) or (
                filters.get("train_id") and filters["train_id"] != train_id
            ) or (payload.get("target_ip") and payload["target_ip"] != record.get("target_ip")):
                continue
            if matches(record, time_key):
                yield {
                    "record_id": f"{registered.get('file_id') or entry}:{number}", "data_type": kind,
                    "ts": record.get(time_key), "run_id": run_id, "train_id": train_id, "mr_id": mr_id,
                    "details": {"record": record, "source_path": entry, "source_line_number": number,
                                "source_run_id": registered.get("run_id") or run_id,
                                "raw_record_base64": base64.b64encode(line).decode("ascii")},
                }


def export_ground_history_csv(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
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
        for row in _export_rows(payload, should_cancel):
            values = {**row, "details": json.dumps(row["details"], ensure_ascii=False, separators=(",", ":"))}
            # Treat device-origin text as text when opened in Excel/WPS.
            writer.writerow([_csv_text(values.get(field, "")) for field in fields])
            count += 1
            if count % 500 == 0:
                checkpoint(count)
    if payload.get("raw_records") and not count:
        raise ValueError("NOT AVAILABLE：所选范围内无可读取的原始记录")
    checkpoint(count)
    return count


def _csv_text(value: object) -> str:
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_vehicle_quality_history_csv(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    """Export every row from the site-scoped vehicle-quality facts report."""
    query = dict(payload["query"])
    repository = GroundProbeFactsRepository.alongside(
        Path(str(payload["db_path"])), str(payload["site_id"]),
    )
    report = repository.report(**query, group_by=VEHICLE_QUALITY_GROUP_BY)
    fields = (
        "bucket", *VEHICLE_QUALITY_GROUP_BY, "success", "loss", "timeout",
        "collector_error", "warmup", "not_run", "unknown", "probe_total", "loss_rate",
        "rtt_count", "rtt_avg_ms", "rtt_p95_ms", "rtt_min_ms", "rtt_max_ms",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        for row in report["rows"]:
            if should_cancel and should_cancel():
                raise ExportCancelled("车辆质量 History 导出已取消")
            writer.writerow([_csv_text(row.get(field, "")) for field in fields])
            count += 1
            if count % 500 == 0 and progress:
                progress("write_history", count, len(report["rows"]), f"已导出 {count} 条车辆质量事实")
    if progress:
        progress("write_history", count, count, f"已导出 {count} 条车辆质量事实")
    return count


def export_ground_history_json(
    path: Path,
    payload: Mapping[str, Any],
    progress: Callable[[str, int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> int:
    site_id = str(payload["site_id"])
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
        for row in _export_rows(payload, should_cancel):
            if count:
                handle.write(",")
            json.dump(row, handle, ensure_ascii=False, separators=(",", ":"))
            count += 1
            if count % 500 == 0:
                checkpoint(count)
        handle.write("]}\n")
    if payload.get("raw_records") and not count:
        raise ValueError("NOT AVAILABLE：所选范围内无可读取的原始记录")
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
    run = repository.get_run(run_id) or {}
    if inspection is None and run.get("state") != "COMPLETED":
        raise GroundArchiveReadError("仅支持已结束的运行或就绪归档")
    stream = GroundRawStreamQueryService(repository)
    files = {}
    for row in repository.list_raw_files_for_run(run_id):
        if row.get("data_type") != "syslog":
            continue
        entry = reader.entry_for_registered_file(row)
        if not entry.startswith(("realtime/syslog/", "syslog/")):
            raise GroundArchiveReadError("登记文件不属于原始 Syslog 目录")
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
            archived = registered.get("archive_status") == "ARCHIVED"
            if archived:
                if inspection is None:
                    raise GroundArchiveReadError("登记的原始文件缺少就绪归档")
                lines = (line for line, _ in reader.iter_registered_lines(inspection, registered))
            else:
                if run.get("state") != "COMPLETED" or registered.get("status") not in {
                    "CLOSED", "RAW_DELETE_PENDING", "RAW_PURGED"
                }:
                    raise GroundArchiveReadError("原始 Syslog 尚未关闭")
                relative = Path(registered["relative_path"])
                if relative.parts[:2] != ("active", run.get("run_date")):
                    raise GroundArchiveReadError("原始 Syslog 登记路径不属于所选运行日期")
                raw_path = stream._registered_path(str(relative))
                if raw_path.is_file():
                    lines = raw_path.open("rb")
                else:
                    gzip_relative = str(registered.get("gzip_path") or "")
                    gzip_path = stream._registered_path(gzip_relative) if gzip_relative else None
                    if gzip_path is None or not gzip_path.is_file():
                        raise GroundArchiveReadError("原始 Syslog 与 GZIP 文件均不可读取")
                    lines = gzip.open(gzip_path, "rb")
            source_digest = hashlib.sha256()
            with closing(lines), output.open(entry, "w", force_zip64=True) as member:
                for scanned, line in enumerate(lines, 1):
                    source_digest.update(line)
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
            if not archived and (scanned != registered["record_count"] or (
                registered.get("sha256") and source_digest.hexdigest() != registered["sha256"]
            )):
                raise GroundArchiveReadError("原始 Syslog 与登记记录数或摘要不一致")
            members.append({
                **({} if archived else {"source": "CLOSED_FILE"}),
                "path": entry, "file_id": registered.get("file_id"),
                "source_line_count": scanned, "exported_line_count": selected,
                "missing_time_count": missing_time, "sha256": digest.hexdigest(),
            })
            if progress:
                progress("write_history", count, 0, f"已导出 {count} 条原始 Syslog")
        output.writestr("export-manifest.json", json.dumps({
            "site_id": payload["site_id"], "run_id": run_id,
            "source_archive_sha256": inspection.archive_sha256 if inspection else None,
            "start_at": filters.get("start_at"), "end_at": filters.get("end_at"),
            "exported_line_count": count, "members": members,
        }, ensure_ascii=False, indent=2))
    return count
