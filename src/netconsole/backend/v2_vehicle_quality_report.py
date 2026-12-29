"""Generate an exact vehicle probe report in caller-owned V2 staging."""

from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import file_digest, sha256
import json
from math import ceil, fsum, isfinite
import os
from pathlib import Path
import re

from openpyxl import Workbook

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.backend.v2_persistent_vehicle_history import (
    _assignment_status,
    _read_assignment,
    _read_fact,
    _read_overlapping_assignments,
)
from netconsole.backend.v2_unattended_history_export import _ENROLLED_MAX_BYTES, _ENROLLED_MAX_FACTS
from netconsole.core.v2_history_index_scope import HistoryIndexSelection, history_epoch_millis, history_utc_millis
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.repositories.v2_persistent_history_index import HistoryIndexItem, _read_page
from netconsole.services.excel_report_utils import apply_standard_sheet_style
from netconsole.services.export.common_exporters import CancelCallback, _check_cancel


_DAY_MS = 86_400_000


@dataclass(frozen=True, slots=True)
class VehicleQualityReport:
    row_count: int
    size_bytes: int
    sha256: str


_REPORT_MAX_ROWS = min(10_000, _ENROLLED_MAX_FACTS)
_REPORT_MAX_BYTES = min(16 * 1024 * 1024, _ENROLLED_MAX_BYTES)


@dataclass(frozen=True, slots=True)
class _ProbeSnapshot:
    scope: HistoryIndexSelection
    assignments: tuple[dict, ...]
    observations: tuple[HistoryIndexItem, ...]
    frozen_at: str


def _freeze_history(site, *, vehicle_id, assignment_id, kind, received_from, received_before, expected_assignment):
    # Freeze the bounded metadata set before any Raw I/O. New inserts cannot
    # appear behind a cursor once evidence verification has started.
    with site.transaction_guard():
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise ValueError("精确车辆地址分配不可用")
        if expected_assignment is not None and any(assignment[key] != value for key, value in expected_assignment.items()):
            raise ValueError("车辆地址分配已变化，请重新选择")
        start = max(received_from, assignment["effective_from"])
        before = min(received_before, assignment["effective_until"] or received_before)
        if start >= before:
            raise ValueError("查询时间与车辆地址分配的有效时段没有交集")
        device_id, address_id, role = (assignment[key] for key in ("device_id", "address_id", "role"))
        scope = HistoryIndexSelection(kind, device_id, address_id, role, start, before)
        _require_enrolled_history_target(site, device_id, address_id, role)
        assignments = _read_overlapping_assignments(
            site, device_id=device_id, address_id=address_id, role=role, received_from=start, received_before=before,
        )
        with closing(site._open("history")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            observations, more = _read_page(db, site.site_id, scope, None, _REPORT_MAX_ROWS)
        if more:
            raise ValueError(f"车辆质量导出超过 {_REPORT_MAX_ROWS} 条观测，请缩小时间范围")
        if not site.active():
            raise PermissionError("Vehicle History approval ended during snapshot read")
        frozen_at = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return _ProbeSnapshot(scope, assignments, observations, frozen_at)


def _history_rows(site, root, snapshot, *, vehicle_id, should_cancel):
    for item in snapshot.observations:
        _check_cancel(should_cancel)
        with ExitStack() as held:
            fact = _read_fact(site, root, held, item, kind=snapshot.scope.kind)
        location = _assignment_status(
            snapshot.assignments, vehicle_id=vehicle_id, device_id=item.device_id,
            address_id=item.address_id, role=item.role, received_at=item.received_utc,
        )
        yield item, location, fact


def _append_literal(sheet, values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def _fill_workbook(book, rows, window, selection):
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
    for item, location, fact in rows:
        status = location["status"]
        origin = fact["origin"]
        if (
            origin not in {"NATIVE_CAPTURE", "MACHINE_RETURN"}
            or fact["kind"] != selection["kind"]
            or fact["outcome"] not in {"REPLY", "NO_REPLY"}
            or decode_id(fact.get("session_id", fact.get("run_id"))) != item.collection_id
            or str(fact["sequence"]) != str(item.sequence)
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
        key = (origin, item.source_id, item.generation_id)
        if status == "MATCHED" and (
            decode_id(location["vehicle_id"]), tuple(map(decode_id, location["assignment_ids"])),
        ) != (selection["vehicle_id"], (selection["assignment_id"],)):
            raise ValueError("Vehicle History report assignment does not match the selected identity")
        if status == "MATCHED":
            groups[key].append((fact["outcome"], rtt))
        _append_literal(detail, [
            item.received_utc, status, str(location["vehicle_id"]) if location["vehicle_id"] is not None else None,
            location["fleet_code"], ", ".join(map(str, location["assignment_ids"])), str(item.device_id),
            str(item.address_id), item.role, fact["kind"], fact["outcome"], rtt,
            origin, str(key[1]), str(key[2]), str(task_id), str(item.collection_id),
            str(item.sequence), item.capture_launch_id, fact["receipt_sha256"],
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
        ("探测类型", selection["kind"]), ("请求接收时间起点（含，UTC）", selection["received_from"]),
        ("请求接收时间终点（不含，UTC）", selection["received_before"]),
        ("实际接收时间起点（含，UTC）", window["received_from"]),
        ("实际接收时间终点（不含，UTC）", window["received_before"]),
        ("历史索引快照时间（UTC）", window["frozen_at"]), ("已核验观测数", sum(statuses.values())),
        ("已确认归属", statuses["MATCHED"]), ("归属不明确", statuses["AMBIGUOUS"]), ("未分配", statuses["UNASSIGNED"]),
        ("汇总范围", "按来源、Source 和 Generation 统计已确认归属的探测。未采集时段及无记录的探测不进入统计。"),
    ]:
        _append_literal(scope, [label, value])
    for sheet in book.worksheets:
        apply_standard_sheet_style(sheet)


def prepare_vehicle_quality_snapshot(
    runtime, snapshot_path: Path, *, vehicle_id: int, assignment_id: int, kind: str,
    received_from: str, received_before: str, expected_assignment: dict | None = None,
    should_cancel: CancelCallback | None = None,
) -> str:
    """Write verified observations in private staging for the separate Export Worker."""
    require_id(vehicle_id)
    require_id(assignment_id)
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (
        kind not in ("QUICK_PING", "HEARTBEAT") or (start, before) != (received_from, received_before)
        or not 0 < history_epoch_millis(before) - history_epoch_millis(start) <= 31 * _DAY_MS
    ):
        raise ValueError("exact probe kind and bounded half-open UTC Vehicle History range required")
    if not snapshot_path.is_absolute():
        raise ValueError("Vehicle History snapshot path must be absolute")

    site_id = require_id(runtime.enrollment.site_id)
    if re.fullmatch(r"[0-9a-f]{32}", runtime.launch_id) is None:
        raise PermissionError("Vehicle History report needs the exact active Catalog launch")
    selection = dict(site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
                     kind=kind, received_from=start, received_before=before)
    with runtime.hold_site() as (site, root, _):
        if site.site_id != site_id:
            raise PermissionError("Vehicle History site does not match report admission")
        _check_cancel(should_cancel)
        snapshot = _freeze_history(site, vehicle_id=vehicle_id, assignment_id=assignment_id, kind=kind,
                                   received_from=start, received_before=before, expected_assignment=expected_assignment)
        window = dict(received_from=snapshot.scope.received_from, received_before=snapshot.scope.received_before,
                      frozen_at=snapshot.frozen_at)
        rows = [(asdict(item), location, fact) for item, location, fact in
                _history_rows(site, root, snapshot, vehicle_id=vehicle_id, should_cancel=should_cancel)]
        payload = json.dumps({"selection": selection, "window": window, "rows": rows},
                             ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > _REPORT_MAX_BYTES:
            raise ValueError("车辆质量证据超过 16 MiB，请缩小时间范围")
        _check_cancel(should_cancel)
        created = False
        try:
            with snapshot_path.open("xb") as output:
                created = True
                output.write(payload)
            _check_cancel(should_cancel)
            if not site.active():
                raise PermissionError("Vehicle History approval ended before staging completed")
        except BaseException:
            if created:
                snapshot_path.unlink(missing_ok=True)
            raise
    return sha256(payload).hexdigest()


def render_vehicle_quality_report(
    snapshot_path: Path, snapshot_sha256: str, staging_path: Path,
    *, should_cancel: CancelCallback | None = None,
) -> VehicleQualityReport:
    """Generate a private workbook without opening the live Catalog or Raw stores."""
    if not (snapshot_path.is_absolute() and staging_path.is_absolute()) or snapshot_path.parent != staging_path.parent:
        raise ValueError("Vehicle History report files must share private staging")
    _check_cancel(should_cancel)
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
            _check_cancel(should_cancel)
            yield HistoryIndexItem(**item), location, fact

    book = Workbook()
    temporary_path = staging_path.with_name(staging_path.name + ".tmp")
    temporary_created = False
    staging_reserved = False
    try:
        _fill_workbook(book, observations(), snapshot["window"], snapshot["selection"])
        _check_cancel(should_cancel)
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
        _check_cancel(should_cancel)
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
