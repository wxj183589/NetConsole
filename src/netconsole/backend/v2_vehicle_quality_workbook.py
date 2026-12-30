"""Render a bounded, previously verified vehicle snapshot to an XLSX."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from math import ceil, fsum, isfinite
import os
from pathlib import Path
import re

from openpyxl import Workbook

from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import decode_id
from netconsole.services.excel_report_utils import apply_standard_sheet_style
from netconsole.services.export.export_job import CancelCallback, check_export_cancelled


_REPORT_MAX_ROWS = 10_000
_REPORT_MAX_BYTES = 16 * 1024 * 1024
_MINUTE_MS = 60_000


@dataclass(frozen=True, slots=True)
class VehicleQualityReport:
    row_count: int
    size_bytes: int
    sha256: str


def _append_literal(sheet, values):
    values = list(values)
    sheet.append(values)
    if not any(isinstance(value, str) and value.startswith(("=", "+", "-", "@")) for value in values):
        return
    for cell, value in zip(sheet[sheet.max_row], values):
        if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
            cell.data_type = "s"


def _fill_workbook(book, rows, window, selection):
    scope = book.active
    scope.title = "报告范围"
    summary = book.create_sheet("质量汇总")
    detail = book.create_sheet("观测明细")
    summary.append(["来源", "Source ID", "Generation ID", "已确认归属探测数", "未回复数", "未回复率",
                    "有效 RTT 样本数", "平均 RTT (ms)", "P95 RTT (ms)", "有探测的 UTC 分钟",
                    "首条探测 UTC", "末条探测 UTC"])
    detail.append(["接收时间 (UTC)", "车辆归属", "车辆 ID", "车辆代码", "归属分配 ID", "设备 ID", "地址 ID", "角色",
                   "探测类型", "结果", "RTT (ms)", "来源", "Source ID", "Generation ID", "Task ID",
                   "会话或运行 ID", "序号", "采集启动 ID", "原始收据 SHA-256"])

    groups = defaultdict(list)
    statuses = Counter()
    covered_minutes = set()
    start = history_epoch_millis(window["received_from"])
    before = history_epoch_millis(window["received_before"])
    if start >= before:
        raise ValueError("Vehicle History report has an empty effective window")
    window_minutes = (before - 1) // _MINUTE_MS - start // _MINUTE_MS + 1
    for item, location, fact in rows:
        status = location["status"]
        origin = fact["origin"]
        if (
            origin not in {"NATIVE_CAPTURE", "MACHINE_RETURN"}
            or fact["kind"] != selection["kind"]
            or fact["outcome"] not in {"REPLY", "NO_REPLY"}
            or decode_id(fact.get("session_id", fact.get("run_id"))) != item["collection_id"]
            or str(fact["sequence"]) != str(item["sequence"])
            or not re.fullmatch(r"[0-9a-f]{64}", fact["receipt_sha256"])
        ):
            raise ValueError("Vehicle History report has a mismatched fact identity")
        task_id = decode_id(fact["task_id"])
        rtt = fact["rtt_ms"]
        if fact["outcome"] != "REPLY" or rtt is None:
            rtt = None
        elif type(rtt) not in (int, float) or not isfinite(rtt) or rtt < 0:
            raise ValueError("Vehicle History report contains an invalid RTT measurement")
        statuses[status] += 1
        key = (origin, item["source_id"], item["generation_id"])
        if status == "MATCHED" and (
            decode_id(location["vehicle_id"]), tuple(map(decode_id, location["assignment_ids"])),
        ) != (selection["vehicle_id"], (selection["assignment_id"],)):
            raise ValueError("Vehicle History report assignment does not match the selected identity")
        if status == "MATCHED":
            received = item["received_utc"]
            received_ms = history_epoch_millis(received)
            if not start <= received_ms < before:
                raise ValueError("Vehicle History report observation is outside the effective window")
            minute = received_ms // _MINUTE_MS
            covered_minutes.add(minute)
            groups[key].append((fact["outcome"], rtt, received, minute))
        _append_literal(detail, [
            item["received_utc"], status, str(location["vehicle_id"]) if location["vehicle_id"] is not None else None,
            location["fleet_code"], ", ".join(map(str, location["assignment_ids"])), str(item["device_id"]),
            str(item["address_id"]), item["role"], fact["kind"], fact["outcome"], rtt,
            origin, str(key[1]), str(key[2]), str(task_id), str(item["collection_id"]),
            str(item["sequence"]), item["capture_launch_id"], fact["receipt_sha256"],
        ])

    for (origin, source, generation), probes in sorted(groups.items()):
        no_replies = sum(outcome == "NO_REPLY" for outcome, _, _, _ in probes)
        rtts = sorted(rtt for _, rtt, _, _ in probes if rtt is not None)
        timestamps = [received for _, _, received, _ in probes]
        _append_literal(summary, [origin, str(source), str(generation), len(probes), no_replies,
                                  no_replies / len(probes), len(rtts), fsum(rtts) / len(rtts) if rtts else None,
                                  rtts[ceil(0.95 * len(rtts)) - 1] if rtts else None,
                                  len({minute for _, _, _, minute in probes}), min(timestamps), max(timestamps)])
        summary.cell(summary.max_row, 6).number_format = "0.00%"

    for label, value in [
        ("项目", "值"), ("局点 ID", str(selection["site_id"])), ("启动 ID", selection["launch_id"]),
        ("车辆 ID", str(selection["vehicle_id"])), ("地址分配 ID", str(selection["assignment_id"])),
        ("探测类型", selection["kind"]), ("请求接收时间起点（含，UTC）", selection["received_from"]),
        ("请求接收时间终点（不含，UTC）", selection["received_before"]),
        ("实际接收时间起点（含，UTC）", window["received_from"]),
        ("实际接收时间终点（不含，UTC）", window["received_before"]),
        ("历史索引快照时间（UTC）", window["frozen_at"]), ("已核验观测数", sum(statuses.values())),
        ("已确认归属", statuses["MATCHED"]), ("归属不明确", statuses["AMBIGUOUS"]), ("未分配", statuses["UNASSIGNED"]),
        ("实际窗口相交的 UTC 分钟", window_minutes), ("有明确归属探测的 UTC 分钟", len(covered_minutes)),
        ("分钟统计口径", "按 UTC 整分钟分桶。同一分钟内多次探测计为 1 分钟，首末不足一分钟按相交的分钟计。"),
        ("汇总范围", "按来源、Source 和 Generation 统计已确认归属的探测。未采集时段及无记录的探测不进入统计。"),
    ]:
        _append_literal(scope, [label, value])
    # Large detail sheets keep the contract-critical header/filter/width
    # metadata but skip per-cell decorative styles, which otherwise dominates
    # XLSX generation time and memory at the report row limit.
    for sheet in book.worksheets:
        apply_standard_sheet_style(sheet, format_body=sheet.max_row <= 2000)


def _fill_cross_source_workbook(book, snapshot):
    """Render the server-frozen multi-source report without re-reading live data."""
    selection = snapshot["selection"]
    window = snapshot["window"]
    scope = book.active
    scope.title = "报告范围"
    summary = book.create_sheet("质量汇总")
    detail = book.create_sheet("跨来源时间轴")
    source_status = snapshot.get("source_status", {})
    stats = snapshot.get("stats", {})
    _append_literal(scope, ["项目", "值"])
    for label, value in (
        ("局点 ID", str(selection["site_id"])), ("启动 ID", selection["launch_id"]),
        ("车辆 ID", str(selection["vehicle_id"])), ("地址分配 ID", str(selection["assignment_id"])),
        ("请求接收时间起点（含，UTC）", window["received_from"]),
        ("请求接收时间终点（不含，UTC）", window["received_before"]),
        ("历史快照时间（UTC）", window["frozen_at"]),
        ("统计口径", "各来源独立统计；UNKNOWN、不可用和未执行不进入有效观测分母；不生成综合评分。"),
    ):
        _append_literal(scope, [label, value])
    summary.append(["来源", "状态", "事件数", "有效观测", "回复", "未回复", "未知", "错误",
                    "RTT 样本", "平均 RTT (ms)", "P95 RTT (ms)", "覆盖 UTC 分钟", "来源指标",
                    "首条时间", "末条时间", "实际位置已核证", "位置证据冲突", "位置未知"])
    for source in sorted(stats):
        row = stats[source]
        status = source_status.get(source, {}).get("state", row.get("status", "UNAVAILABLE"))
        summary.append([source, status, row.get("count", 0), row.get("valid_observations", 0),
                        row.get("replies", 0), row.get("no_replies", 0), row.get("unknown", 0),
                        row.get("error", 0), row.get("rtt_count", 0), row.get("rtt_avg_ms"),
                        row.get("rtt_p95_ms"), row.get("coverage_minutes", 0),
                        json.dumps(row.get("metrics", {}), ensure_ascii=False, sort_keys=True),
                        row.get("first_timestamp"), row.get("last_timestamp"),
                        (row.get("position_evidence") or {}).get("matched", 0),
                        (row.get("position_evidence") or {}).get("ambiguous", 0),
                        (row.get("position_evidence") or {}).get("unknown", 0)])
    detail.append(["事件时间 UTC", "时间语义", "来源", "事件类型", "状态", "结果", "RTT (ms)",
                   "实际位置状态", "位置证据说明", "事件 ID", "设备 ID", "地址 ID", "任务/Raw 证据",
                   "位置 AP ID", "位置区间 ID", "区间起端站点 ID", "区间终端站点 ID", "报告事件时间（原偏移）",
                   "报告事件时间（Unix 纳秒）", "位置 MAC 有效期证据"])
    rows = snapshot.get("rows", [])
    for item in rows:
        details = item.get("details") or {}
        supplied_position = details.get("position_evidence")
        position = supplied_position if isinstance(supplied_position, dict) else {}
        matched = position if position.get("status") == "MATCHED" else {}
        mac_evidence = matched.get("mac_evidence")
        ref = item.get("raw_reference") or {}
        _append_literal(detail, [item.get("timestamp"), item.get("time_semantic"), item.get("source"),
                                 item.get("event_type"), item.get("state"), item.get("outcome"),
                                 item.get("rtt_ms"), position.get("status", "UNKNOWN"),
                                 position.get("reason", ""), item.get("event_id"),
                                 details.get("device_id"), details.get("address_id"),
                                 json.dumps(ref, ensure_ascii=False, sort_keys=True),
                                 *(str(value) if value is not None else None for value in (
                                     matched.get("ap_device_id"), matched.get("segment_id"),
                                     matched.get("from_station_id"), matched.get("to_station_id"),
                                 )),
                                 matched.get("device_time_with_offset"), matched.get("event_time_ns"),
                                 json.dumps(mac_evidence, ensure_ascii=False, sort_keys=True) if mac_evidence else None])
    # Large detail sheets keep the contract-critical header/filter/width
    # metadata but skip per-cell decorative styles, which otherwise dominates
    # XLSX generation time and memory at the report row limit.
    for sheet in book.worksheets:
        apply_standard_sheet_style(sheet, format_body=sheet.max_row <= 2000)


def render_vehicle_quality_report(
    snapshot_path: Path, snapshot_sha256: str, staging_path: Path,
    *, should_cancel: CancelCallback | None = None,
) -> VehicleQualityReport:
    """Generate a private workbook without opening the live Catalog or Raw stores."""
    if not (snapshot_path.is_absolute() and staging_path.is_absolute()) or snapshot_path.parent != staging_path.parent:
        raise ValueError("Vehicle History report files must share private staging")
    check_export_cancelled(should_cancel)
    with snapshot_path.open("rb") as source:
        payload = source.read(_REPORT_MAX_BYTES + 1)
    if not payload or len(payload) > _REPORT_MAX_BYTES or sha256(payload).hexdigest() != snapshot_sha256:
        raise ValueError("Vehicle History report snapshot digest or size differs")
    snapshot = json.loads(payload)
    rows = snapshot["rows"]
    if len(rows) > _REPORT_MAX_ROWS:
        raise ValueError("Vehicle History report has too many observations")

    def observations():
        for item, location, fact in rows:
            check_export_cancelled(should_cancel)
            yield item, location, fact

    book = Workbook()
    temporary_path = staging_path.with_name(staging_path.name + ".tmp")
    temporary_created = False
    staging_reserved = False
    try:
        if snapshot.get("selection", {}).get("kind") == "CROSS_SOURCE":
            _fill_cross_source_workbook(book, snapshot)
        else:
            _fill_workbook(book, observations(), snapshot["window"], snapshot["selection"])
        check_export_cancelled(should_cancel)
        with temporary_path.open("x+b") as output:
            temporary_created = True
            book.save(output)
            size = output.seek(0, os.SEEK_END)
            if not 0 < size <= _REPORT_MAX_BYTES:
                raise ValueError("车辆质量导出超过 16 MiB，请缩小时间范围")
            output.flush()
            os.fsync(output.fileno())
            output.seek(0)
            digest = file_digest(output, "sha256").hexdigest()
        check_export_cancelled(should_cancel)
        with staging_path.open("xb"):
            staging_reserved = True
        os.replace(temporary_path, staging_path)
        check_export_cancelled(should_cancel)
        return VehicleQualityReport(len(rows), size, digest)
    except BaseException:
        if temporary_created:
            temporary_path.unlink(missing_ok=True)
        if staging_reserved:
            staging_path.unlink(missing_ok=True)
        raise
    finally:
        book.close()
