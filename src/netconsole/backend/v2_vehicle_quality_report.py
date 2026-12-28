"""Generate an exact vehicle probe report in caller-owned V2 staging."""

from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import file_digest
from math import ceil, fsum, isfinite
import os
from pathlib import Path
import re

from openpyxl import Workbook

from netconsole.backend.v2_persistent_vehicle_history import _read_vehicle_history_page
from netconsole.core.v2_history_index_scope import HistoryIndexCursor, history_epoch_millis, history_utc_millis
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.services.excel_report_utils import apply_standard_sheet_style
from netconsole.services.export.common_exporters import CancelCallback, _check_cancel


_PAGE_SIZE = 32
_MAX_ROWS = 10_000
_MAX_BYTES = 16 * 1024 * 1024
_DAY_MS = 86_400_000


@dataclass(frozen=True, slots=True)
class VehicleQualityReport:
    row_count: int
    size_bytes: int
    sha256: str


def _read_snapshot(site, root, *, should_cancel, **selection):
    rows = []
    cursor = None
    clipped_window = None
    expected_identity = (selection["site_id"], selection["launch_id"], selection["vehicle_id"],
                         selection["assignment_id"], selection["kind"])
    # The shared Catalog gate prevents late History inserts and Static updates
    # between pages. Release it before formatting or writing the workbook.
    with site.transaction_guard():
        while True:
            _check_cancel(should_cancel)
            if not site.active():
                raise PermissionError("Vehicle History approval ended during snapshot read")
            # Close Raw handles after each page instead of retaining a handle
            # for every fact until the complete report finishes.
            with ExitStack() as raw_pins:
                page = _read_vehicle_history_page(
                    site, root, raw_pins, cursor=cursor, limit=_PAGE_SIZE, **selection,
                )
            actual_identity = (decode_id(page["site_id"]), page["launch_id"], decode_id(page["vehicle_id"]),
                               decode_id(page["assignment_id"]), page["kind"])
            if actual_identity != expected_identity:
                raise ValueError("Vehicle History page changed the exact report identity")
            page_window = (page["received_from"], page["received_before"])
            if not (selection["received_from"] <= page_window[0] < page_window[1] <= selection["received_before"]):
                raise ValueError("Vehicle History page escaped the selected half-open time window")
            if clipped_window is not None and page_window != clipped_window:
                raise ValueError("Vehicle History assignment window changed between report pages")
            clipped_window = page_window
            items = page["items"]
            if len(rows) + len(items) > _MAX_ROWS:
                raise ValueError("车辆质量导出超过 10000 条观测，请缩小时间范围")
            if any(not page_window[0] <= item["received_utc"] < page_window[1] for item in items):
                raise ValueError("Vehicle History observation escaped the selected receive window")
            rows.extend(items)
            if not page["has_more"]:
                return rows
            if not items or not page["next_cursor"]:
                raise ValueError("Vehicle History continuation is missing")
            continuation = page["next_cursor"]
            sequence = continuation["sequence"]
            next_cursor = HistoryIndexCursor(
                continuation["received_utc"], decode_id(continuation["collection_id"]),
                0 if type(sequence) is int and sequence == 0 else decode_id(sequence),
            )
            if cursor is not None and (
                next_cursor.received_utc, next_cursor.collection_id, next_cursor.sequence,
            ) <= (cursor.received_utc, cursor.collection_id, cursor.sequence):
                raise ValueError("Vehicle History continuation did not advance")
            cursor = next_cursor


def _append_literal(sheet, values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def _fill_workbook(book, rows, selection, should_cancel):
    scope = book.active
    scope.title = "报告范围"
    summary = book.create_sheet("质量汇总")
    detail = book.create_sheet("观测明细")
    summary.append(["来源", "Source ID", "Generation ID", "已确认归属探测数", "未回复数", "未回复率",
                    "有效 RTT 样本数", "平均 RTT (ms)", "P95 RTT (ms)"])
    detail.append(["接收时间 (UTC)", "车辆归属", "车辆 ID", "车辆代码", "归属分配 ID", "设备 ID", "地址 ID", "角色",
                   "探测类型", "结果", "RTT (ms)", "来源", "Source ID", "Generation ID", "Task ID",
                   "会话或运行 ID", "序号", "采集启动 ID", "原始收据 SHA-256"])

    groups = defaultdict(list)
    statuses = Counter()
    for item in rows:
        _check_cancel(should_cancel)
        location, fact, raw = item["vehicle_location"], item["fact"], item["raw_ref"]
        status = location["status"]
        origin = fact["origin"]
        if (
            status not in {"MATCHED", "UNASSIGNED", "AMBIGUOUS"}
            or origin not in {"NATIVE_CAPTURE", "MACHINE_RETURN"}
            or fact["kind"] != selection["kind"] or raw["kind"] != selection["kind"]
            or fact["outcome"] not in {"REPLY", "NO_REPLY"}
            or decode_id(raw["task_id"]) != decode_id(fact["task_id"])
            or decode_id(raw["collection_id"]) != decode_id(fact.get("session_id", fact.get("run_id")))
            or raw["sequence"] != fact["sequence"] or raw["receipt_sha256"] != fact["receipt_sha256"]
        ):
            raise ValueError("Vehicle History report contains an invalid fact, origin or receipt identity")
        rtt = fact["rtt_ms"]
        if fact["outcome"] != "REPLY" or rtt is None:
            rtt = None
        elif type(rtt) not in (int, float) or not isfinite(rtt) or rtt < 0:
            raise ValueError("Vehicle History report contains an invalid RTT measurement")
        statuses[status] += 1
        key = (origin, decode_id(item["source_id"]), decode_id(item["generation_id"]))
        if status == "MATCHED" and (
            decode_id(location["vehicle_id"]), tuple(map(decode_id, location["assignment_ids"])),
        ) != (selection["vehicle_id"], (selection["assignment_id"],)):
            raise ValueError("Vehicle History report assignment does not match the selected identity")
        if status == "MATCHED":
            groups[key].append((fact["outcome"], rtt))
        _append_literal(detail, [
            item["received_utc"], status, str(location["vehicle_id"]) if location["vehicle_id"] is not None else None,
            location["fleet_code"], ", ".join(map(str, location["assignment_ids"])), str(item["device_id"]),
            str(item["address_id"]), item["role"], fact["kind"], fact["outcome"], rtt,
            origin, str(key[1]), str(key[2]), str(raw["task_id"]), str(raw["collection_id"]),
            str(raw["sequence"]), raw.get("capture_launch_id"), raw["receipt_sha256"],
        ])

    for (origin, source, generation), probes in sorted(groups.items()):
        no_replies = sum(outcome == "NO_REPLY" for outcome, _ in probes)
        rtts = sorted(rtt for _, rtt in probes if rtt is not None)
        _append_literal(summary, [origin, str(source), str(generation), len(probes), no_replies,
                                  no_replies / len(probes), len(rtts), fsum(rtts) / len(rtts) if rtts else None,
                                  rtts[ceil(0.95 * len(rtts)) - 1] if rtts else None])
        summary.cell(summary.max_row, 6).number_format = "0.00%"

    for label, value in [
        ("项目", "值"), ("局点 ID", str(selection["site_id"])), ("启动 ID", selection["launch_id"]),
        ("车辆 ID", str(selection["vehicle_id"])), ("地址分配 ID", str(selection["assignment_id"])),
        ("探测类型", selection["kind"]), ("接收时间起点（含）", selection["received_from"]),
        ("接收时间终点（不含）", selection["received_before"]), ("已核验观测数", len(rows)),
        ("已确认归属", statuses["MATCHED"]), ("归属不明确", statuses["AMBIGUOUS"]), ("未分配", statuses["UNASSIGNED"]),
        ("汇总范围", "仅统计已确认归属的已提交探测，按来源、Source 和 Generation 单独汇总。"),
    ]:
        _append_literal(scope, [label, value])
    for sheet in book.worksheets:
        apply_standard_sheet_style(sheet)


def build_vehicle_quality_report(
    runtime, staging_path: Path, *, vehicle_id: int, assignment_id: int, kind: str,
    received_from: str, received_before: str, should_cancel: CancelCallback | None = None,
) -> VehicleQualityReport:
    """Fill a new staging file and return its metadata for the caller to publish.

    The caller owns the private staging directory and must recheck its task
    and authorization before publishing. This function never publishes a
    user file or creates a database task.
    """
    require_id(vehicle_id)
    require_id(assignment_id)
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (
        kind not in ("QUICK_PING", "HEARTBEAT") or (start, before) != (received_from, received_before)
        or not 0 < history_epoch_millis(before) - history_epoch_millis(start) <= 31 * _DAY_MS
    ):
        raise ValueError("exact probe kind and bounded half-open UTC Vehicle History range required")
    if not staging_path.is_absolute():
        raise ValueError("Vehicle History report staging path must be absolute")
    if staging_path.exists():
        raise FileExistsError("Vehicle History report staging file already exists")

    site_id = require_id(runtime.enrollment.site_id)
    if re.fullmatch(r"[0-9a-f]{32}", runtime.launch_id) is None:
        raise PermissionError("Vehicle History report needs the exact active Catalog launch")
    selection = dict(site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
                     kind=kind, received_from=start, received_before=before)
    book = Workbook()
    temporary_path = staging_path.with_name(staging_path.name + ".tmp")
    temporary_created = False
    staging_reserved = False
    try:
        with runtime.hold_site() as (site, root, _):
            if site.site_id != site_id:
                raise PermissionError("Vehicle History site does not match report admission")
            rows = _read_snapshot(site, root, should_cancel=should_cancel, **selection)
            _fill_workbook(book, rows, selection, should_cancel)
            _check_cancel(should_cancel)
            with temporary_path.open("x+b") as output:
                temporary_created = True
                book.save(output)
                size = output.seek(0, os.SEEK_END)
                if not 0 < size <= _MAX_BYTES:
                    raise ValueError("车辆质量导出超过 16 MiB，请缩小时间范围")
                output.flush()
                os.fsync(output.fileno())
                output.seek(0)
                digest = file_digest(output, "sha256").hexdigest()
            if not site.active():
                raise PermissionError("Vehicle History approval ended before staging completed")
        _check_cancel(should_cancel)
        # Reserve the name exclusively so even a concurrent retry cannot
        # replace staging already owned by another attempt.
        with staging_path.open("xb"):
            staging_reserved = True
        os.replace(temporary_path, staging_path)
        _check_cancel(should_cancel)
        return VehicleQualityReport(len(rows), size, digest)
    except BaseException:
        if temporary_created:
            temporary_path.unlink(missing_ok=True)
        if staging_reserved:
            staging_path.unlink(missing_ok=True)
        raise
    finally:
        book.close()
