from __future__ import annotations

import argparse
import io
from itertools import chain
import json
import os
import sqlite3
from contextlib import closing
import sys
import traceback
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any

from netconsole.core import app_logger
from netconsole.core.runtime_profile import (
    RuntimeCapabilityPolicy,
    read_host_environment_profile,
    read_runtime_performance_mode,
)
from netconsole.repositories.mesh_mr_repository import MeshMrRepository
from netconsole.repositories.mesh_catalog_repository import MeshCatalogRepository
from netconsole.core.paths import PathResolver
from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.export import error_event, finished_event, progress_event
from netconsole.services.export.export_handlers import GENERIC_EXPORT_TASK_TYPES, run_generic_export_handler
from netconsole.services.export.export_job import ExportJob
from netconsole.services.mesh_link_detail_export import (
    MeshLinkDetailExportCancelled,
    export_mesh_link_details_xlsx,
    export_mesh_raw_links_xlsx,
)
from netconsole.services.mesh_ap_coverage_export import (
    MeshApCoverageExportCancelled,
    export_mesh_ap_coverage_audit_xlsx,
)
from netconsole.services.job_center.job_events import (
    cancelled_event as task_cancelled_event,
    error_event as task_error_event,
    finished_event as task_finished_event,
    log_event,
)
from netconsole.services.job_center.web_export_event_safety import (
    redact_web_export_text,
    sanitize_web_export_value,
)
from netconsole.services.job_center.worker_protocol import (
    bind_worker_protocol_stream,
    configure_standard_streams,
    write_event,
)
from netconsole.services.mesh_analysis_report import MeshReportOptions
from netconsole.services.rail_transit.mesh_ap_location_service import (
    MeshApLocationSnapshot,
    enrich_mesh_ap_location_row,
)
from netconsole.services.mesh_report_process import MeshReportProcessRequest, run_mesh_report_process
from netconsole.services.rail_transit.mesh_analysis_query_service import MeshAnalysisQueryService
from netconsole.services.trackside_ap_business import TracksideApExportCancelled
from netconsole.services.trackside_ap_export_service import (
    export_trackside_ap_business_from_snapshot,
    export_trackside_ap_business_prepare_and_render,
)
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    TracksideApBusinessSnapshotError,
)


def _emit(event: dict[str, Any]) -> None:
    write_event(event)


def _emit_progress(job: ExportJob, current: int, total: int, stage: str, message: str | None = None) -> None:
    _emit(progress_event(job.job_id, stage, current=current, total=total, message=message or stage))


def _should_cancel(job: ExportJob) -> bool:
    return bool(job.cancel_path and Path(job.cancel_path).exists())


def _web_public_result(
    job: ExportJob,
    *,
    row_count: int,
    details: dict[str, object] | None = None,
) -> dict[str, object] | None:
    value = job.params.get("_web_public_result")
    if not isinstance(value, dict):
        return None
    sanitized = sanitize_web_export_value(value)
    if not isinstance(sanitized, dict):
        raise ValueError("Web 导出公开结果无效")
    result = dict(sanitized)
    result["row_count"] = int(row_count or 0)
    for key in (
        "ap_count",
        "radio_count",
        "warning_count",
        "snapshot_id",
        "business_revision",
        "export_revision",
        "content_sha256",
        "export_content_sha256",
        "export_kind",
        "identity_revision",
        "abnormal_count",
        "unresolved_count",
        "ambiguous_count",
        "identity_distinct_count",
        "snapshot_created_at",
        "snapshot_build_ms",
        "snapshot_retry_count",
        "export_render_ms",
    ):
        value = (details or {}).get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            result[key] = value
    source_revisions = (details or {}).get("source_revisions")
    if isinstance(source_revisions, dict) and all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in source_revisions.items()
    ):
        result["source_revisions"] = dict(source_revisions)
    result["artifact_pending"] = True
    return result


def _finished(
    job: ExportJob,
    output_path: str,
    *,
    message: str = "导出完成",
    row_count: int = 0,
    details: dict[str, object] | None = None,
) -> dict[str, Any]:
    if job.job_type == "v2_vehicle_quality_xlsx" and details is not None:
        return task_finished_event(job.job_id, {key: details[key] for key in ("row_count", "size_bytes", "sha256")}, message)
    public_result = _web_public_result(job, row_count=row_count, details=details)
    if public_result is not None:
        return task_finished_event(job.job_id, public_result, message)
    return finished_event(job.job_id, output_path, message=message, row_count=row_count)


def _error(
    job: ExportJob,
    message: str,
    *,
    traceback_text: str = "",
    cancelled: bool = False,
    error_code: str = "",
) -> dict[str, Any]:
    if _web_public_result(job, row_count=0) is not None:
        safe_message = redact_web_export_text(message)
        event = (
            task_cancelled_event(job.job_id, safe_message)
            if cancelled
            else task_error_event(job.job_id, safe_message)
        )
        if error_code:
            event["error_code"] = error_code
            event["result"] = {
                "error_code": error_code,
                "error_message": safe_message,
            }
        return event
    return error_event(
        job.job_id,
        message,
        traceback_text=traceback_text,
        output_path=job.output_path,
        cancelled=cancelled,
    )


def _run_trackside_ap_business(job: ExportJob) -> None:
    job.validate()
    snapshot_path = str(job.params.get("snapshot_path") or "")
    snapshot_sha256 = str(job.params.get("snapshot_sha256") or "")
    language = str(job.params.get("language") or "zh_CN")
    app_logger.log_info(
        "TRACKSIDE_EXPORT_WORKER_STARTED",
        f"site={job.site_name} task_id={job.job_id}",
    )
    def progress(stage: str, current: int, total: int, message: str) -> None:
        _emit_progress(job, current, total, stage, message)

    if snapshot_path and snapshot_sha256:
        result = export_trackside_ap_business_from_snapshot(
            snapshot_path=snapshot_path,
            snapshot_sha256=snapshot_sha256,
            output_path=job.output_path,
            tmp_path=job.tmp_path,
            language=language,
            progress_callback=progress,
            should_cancel=lambda: _should_cancel(job),
        )
    else:
        snapshot_staging_root = str(job.params.get("snapshot_staging_root") or "")
        if not job.db_path or not snapshot_staging_root:
            raise ValueError("轨旁AP业务导出缺少快照准备参数")
        result = export_trackside_ap_business_prepare_and_render(
            database_path=job.db_path,
            site_name=job.site_name,
            task_id=job.job_id,
            snapshot_staging_root=snapshot_staging_root,
            output_path=job.output_path,
            tmp_path=job.tmp_path,
            language=language,
            expected_revision=str(job.params.get("expected_revision") or ""),
            scope_context=(
                dict(job.params.get("scope_context") or {})
                if isinstance(job.params.get("scope_context"), dict)
                else None
            ),
            station=str(job.params.get("station") or ""),
            stations=[str(value) for value in job.params.get("stations") or () if str(value)],
            query=str(job.params.get("query") or ""),
            selected_row_ids=[
                str(value)
                for value in job.params.get("selected_row_ids") or ()
                if str(value)
            ],
            progress_callback=progress,
            should_cancel=lambda: _should_cancel(job),
        )
    _emit(
        _finished(
            job,
            str(result.get("path") or job.output_path),
            message="导出完成",
            row_count=int(result.get("row_count") or 0),
            details=result,
        )
    )


def _mark_mesh_session_index_dirty(job: ExportJob) -> None:
    session_id = str(job.context.get("session_id") or "")
    if not session_id or not job.site_name:
        return
    try:
        paths = PathResolver()
        MeshCatalogRepository(
            paths.mesh_catalog_path(job.site_name)
        ).mark_session_index_dirty(session_id)
    except Exception as exc:
        _emit(
            log_event(
                job.job_id,
                f"MESH 目录索引待刷新标记失败：{type(exc).__name__}",
                level="warning",
            )
        )


def _run_mesh_link_detail_export(job: ExportJob) -> None:
    job.validate()
    db_path = Path(job.db_path)
    output_path = Path(job.output_path)
    tmp_path = Path(job.tmp_path)
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    repo = MeshMrRepository(db_path, read_only=True)
    filters = dict(job.filters or {})
    params = dict(job.params or {})
    context = dict(job.context or {})
    source_file_id = context.get("source_file_id")
    if source_file_id in (None, ""):
        source_file_id = filters.get("source_file_id")
    if job.job_type == "mesh_link_detail_export" and source_file_id in (None, ""):
        raise ValueError("链路明细导出必须绑定具体来源文件")
    if source_file_id not in (None, ""):
        filters["source_file_id"] = int(source_file_id)
    radio = context.get("radio")
    analysis_params = params.get("analysis_params") if isinstance(params.get("analysis_params"), dict) else None
    fallback_analysis_params = params.get("fallback_analysis_params") if isinstance(params.get("fallback_analysis_params"), dict) else None
    raw_location_snapshot = params.get("ap_location_snapshot")
    location_snapshot = MeshApLocationSnapshot.from_serializable(
        row for row in raw_location_snapshot if isinstance(row, dict)
    ) if isinstance(raw_location_snapshot, list) else MeshApLocationSnapshot()

    _emit_progress(job, 0, 0, "mesh_analysis.export_progress_query_links", "正在统计链路明细")
    total = repo.count_link_details(filters)
    _emit_progress(job, 0, total, "mesh_analysis.export_progress_query_links", f"正在导出链路明细：0 / {total}")
    if total <= 0:
        raise RuntimeError("暂无可导出的链路明细数据")
    if _should_cancel(job):
        raise MeshLinkDetailExportCancelled("导出已取消")

    _emit_progress(job, 0, total, "mesh_analysis.export_progress_query_build_order", "正在生成主链路建链顺序")
    active_build_order_rows = [
        enrich_mesh_ap_location_row(row, location_snapshot)
        for row in repo.query_active_link_build_order(
            source_file_id,
            radio,
            analysis_params,
            fallback_analysis_params,
        )
    ]
    if _should_cancel(job):
        raise MeshLinkDetailExportCancelled("导出已取消")

    _emit_progress(job, 0, total, "mesh_analysis.export_progress_write_links", f"正在导出链路明细：0 / {total}")
    rows = (
        enrich_mesh_ap_location_row(row, location_snapshot)
        for row in repo.iter_link_details(filters, batch_size=2000)
    )
    merged_params = {
        **(fallback_analysis_params or {}),
        **(analysis_params or {}),
    }
    from netconsole.models.mesh_analysis_params import normalize_mesh_analysis_params
    from netconsole.services.mesh_business_statistics import (
        build_mesh_business_statistics,
        effective_business_rules,
        iter_business_links,
    )
    from netconsole.services.mesh_quality_analysis import load_default_rules

    effective_params = normalize_mesh_analysis_params(merged_params)
    with closing(
        sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        business_statistics = build_mesh_business_statistics(
            iter_business_links(
                conn, int(source_file_id) if source_file_id is not None else None
            ),
            effective_business_rules(effective_params, load_default_rules()),
            location_snapshot,
            minimum_samples=effective_params.ap_minimum_samples,
            exclude_depot=bool(params.get("exclude_depot", True)),
            exclude_parking=bool(params.get("exclude_parking", True)),
            should_cancel=lambda: _should_cancel(job),
        )
    export_context = {
        "site_name": context.get("site_name") or "",
        "mr_name": context.get("mr_name") or "",
        "source_label": context.get("source_label") or ("全部源文件" if source_file_id in (None, "") else str(source_file_id)),
        "exported_at": context.get("exported_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    export_result = export_mesh_link_details_xlsx(
        tmp_path,
        rows,
        active_build_order_rows,
        total_rows=total,
        analysis_params=merged_params,
        export_context=export_context,
        export_mode=str(params.get("export_mode") or "business"),
        business_statistics=business_statistics,
        progress_callback=lambda done, row_total, key: _emit_progress(job, done, row_total, key, f"正在导出链路明细：{done} / {row_total}"),
        should_cancel=lambda: _should_cancel(job),
    )
    if _should_cancel(job):
        raise MeshLinkDetailExportCancelled("导出已取消")
    _emit_progress(job, total, total, "mesh_analysis.export_progress_save", "正在保存链路明细 Excel")
    os.replace(tmp_path, output_path)
    event = _finished(job, str(output_path), row_count=total)
    result = event.get("result")
    if isinstance(result, dict):
        result.update(export_result)
        result["analysis_parameter"] = merged_params
    _mark_mesh_session_index_dirty(job)
    _emit(event)


def _run_mesh_raw_link_export(job: ExportJob) -> None:
    job.validate()
    db_path = Path(job.db_path)
    output_path = Path(job.output_path)
    tmp_path = Path(job.tmp_path)
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    repo = MeshMrRepository(db_path, read_only=True)
    context = dict(job.context or {})
    source_file_id = context.get("source_file_id")
    if source_file_id in (None, ""):
        raise ValueError("原始链路导出必须绑定具体来源文件")
    source_file_id = int(source_file_id)
    _emit_progress(job, 0, 0, "mesh_analysis.export_progress_query_raw_links", "正在统计原始链路记录")
    total = repo.count_raw_link_records(source_file_id)
    if total <= 0:
        raise RuntimeError("暂无可导出的原始链路数据")
    if _should_cancel(job):
        raise MeshLinkDetailExportCancelled("导出已取消")
    rows = iter(repo.iter_raw_link_records(source_file_id, batch_size=2000))
    first = next(rows, None)
    if first is None:
        raise RuntimeError("原始链路记录在导出前已不可用")
    _emit_progress(job, 0, total, "mesh_analysis.export_progress_write_raw_links", f"正在导出原始链路：0 / {total}")
    export_result = export_mesh_raw_links_xlsx(
        tmp_path,
        chain((first,), rows),
        total_rows=total,
        export_context={
            "source_file_id": source_file_id,
            "description": "来自当前选中的 MESH Source 的 parser 持久化 mesh_links 记录。",
        },
        should_cancel=lambda: _should_cancel(job),
    )
    exported_rows = int(export_result.get("total_rows") or 0)
    if exported_rows != total:
        raise RuntimeError(f"原始链路导出行数不一致：数据库 {total}，Excel {exported_rows}")
    if _should_cancel(job):
        raise MeshLinkDetailExportCancelled("导出已取消")
    _emit_progress(job, total, total, "mesh_analysis.export_progress_save", "正在保存原始链路 Excel")
    os.replace(tmp_path, output_path)
    event = _finished(job, str(output_path), row_count=exported_rows)
    result = event.get("result")
    if isinstance(result, dict):
        result.update(export_result)
    _mark_mesh_session_index_dirty(job)
    _emit(event)


def _run_mesh_ap_coverage_export(job: ExportJob) -> None:
    job.validate()
    session_ids = [str(value) for value in job.params.get("session_ids", []) if str(value)]
    if len(session_ids) != 2:
        raise ValueError("AP 覆盖核查导出必须绑定两个 MESH 来源")
    _emit_progress(job, 0, 3, "mesh_ap_coverage.query", "正在聚合两个 MESH 来源的 AP 覆盖")
    audit = MeshAnalysisQueryService(PathResolver()).audit_ap_coverage(job.site_name, session_ids)
    if _should_cancel(job):
        raise MeshApCoverageExportCancelled("导出已取消")
    _emit_progress(job, 1, 3, "mesh_ap_coverage.generate", "正在生成 AP 覆盖核查 Excel")
    tmp_path = Path(job.tmp_path)
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    row_count = export_mesh_ap_coverage_audit_xlsx(
        tmp_path,
        audit,
        should_cancel=lambda: _should_cancel(job),
    )
    if _should_cancel(job):
        raise MeshApCoverageExportCancelled("导出已取消")
    _emit_progress(job, 3, 3, "mesh_ap_coverage.save", "正在保存 AP 覆盖核查 Excel")
    output_path = Path(job.output_path)
    os.replace(tmp_path, output_path)
    _emit(_finished(job, str(output_path), row_count=row_count))


def _run_mesh_link_detail(job: ExportJob) -> None:
    """兼容历史直接 Worker 调用；Web 正式入口使用 mesh_link_detail_export。"""

    _run_mesh_link_detail_export(job)


class _MeshProgressQueue:
    def __init__(self, job: ExportJob) -> None:
        self.job = job
        self.terminal: dict[str, Any] = {}
        self.generated_files: list[str] = []

    def put(self, payload: dict[str, Any]) -> None:
        kind = str(payload.get("kind") or "")
        self.generated_files = [str(value) for value in payload.get("generated_files") or self.generated_files]
        if kind == "progress":
            value = int(payload.get("value") or 0)
            _emit_progress(self.job, value, 100, str(payload.get("stage") or "mesh_report"))
        elif kind in {"completed", "failed", "cancelled"}:
            self.terminal = dict(payload)


class _MeshCancelEvent:
    def __init__(self, job: ExportJob) -> None:
        self.job = job

    def is_set(self) -> bool:
        return _should_cancel(self.job)


def _run_mesh_analysis_report(job: ExportJob) -> None:
    job.validate()
    output_root = Path(job.output_path).resolve().parent
    payload = dict(job.params.get("payload") or job.params or {})
    option_values = dict(payload.get("options") or {})
    option_values.update(use_multi_core=False, open_output_dir_after_done=False, separate_reports_by_source_file=True)
    options = MeshReportOptions(**option_values)
    source_ids = tuple(int(value) for value in payload.get("source_file_ids") or ())
    if len(source_ids) != 1:
        raise ValueError("Web MESH 报告必须绑定一个来源文件")
    queue = _MeshProgressQueue(job)
    paths = PathResolver()
    capability_policy = RuntimeCapabilityPolicy.from_profile(
        read_host_environment_profile(paths.host_environment_profile_path),
        mode=read_runtime_performance_mode(paths.settings_path),
    )
    request = MeshReportProcessRequest(
        db_path=job.db_path,
        mr_name=str(payload.get("mr_name") or ""),
        output_path=job.output_path,
        temp_path=job.tmp_path,
        options=options,
        source_file_ids=source_ids,
        worker_limit=capability_policy.cpu_worker_limit,
    )
    try:
        run_mesh_report_process(request, queue, _MeshCancelEvent(job))
        kind = str(queue.terminal.get("kind") or "")
        if kind == "cancelled" or _should_cancel(job):
            raise ExportCancelled("导出已取消")
        if kind != "completed":
            raise RuntimeError(str(queue.terminal.get("error") or "MESH 报告生成失败"))
        if len(queue.generated_files) != 1:
            raise RuntimeError("MESH 报告输出数量异常")
        generated = Path(queue.generated_files[0]).resolve()
        if generated.is_symlink() or output_root not in generated.parents:
            raise RuntimeError("MESH 报告输出路径无效")
        tmp_path = Path(job.tmp_path)
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(generated, tmp_path)
        os.replace(tmp_path, job.output_path)
        _mark_mesh_session_index_dirty(job)
        _emit(_finished(job, job.output_path, row_count=1))
    except Exception:
        for value in queue.generated_files:
            path = Path(value).resolve()
            try:
                if output_root in path.parents and path.is_file() and not path.is_symlink():
                    path.unlink()
            except OSError:
                pass
        raise


def run_job(job: ExportJob) -> int:
    diagnostics = sys.stderr or getattr(sys, "__stderr__", None) or io.StringIO()
    with bind_worker_protocol_stream(), redirect_stdout(diagnostics):
        return _run_job(job)


def _run_job(job: ExportJob) -> int:
    try:
        if job.job_type in GENERIC_EXPORT_TASK_TYPES:
            result = run_generic_export_handler(
                job,
                progress_callback=lambda stage, current, total, message: _emit_progress(job, current, total, stage, message),
                should_cancel=lambda: _should_cancel(job),
            )
            completed_message = {
                "device_csv": "设备表格导出完成",
                "device_template_csv": "设备导入模板生成完成",
            }.get(job.job_type, "导出完成")
            _emit(
                _finished(
                    job,
                    str(result.get("path") or job.output_path),
                    message=completed_message,
                    row_count=int(result.get("row_count") or 0),
                    details=result,
                )
            )
            return 0
        if job.job_type == "trackside_ap_business":
            _run_trackside_ap_business(job)
            return 0
        if job.job_type in {"mesh_link_detail", "mesh_link_detail_export"}:
            _run_mesh_link_detail_export(job)
            return 0
        if job.job_type == "mesh_raw_link_export":
            _run_mesh_raw_link_export(job)
            return 0
        if job.job_type == "mesh_ap_coverage_export":
            _run_mesh_ap_coverage_export(job)
            return 0
        if job.job_type == "mesh_analysis_report":
            _run_mesh_analysis_report(job)
            return 0
        raise ValueError(f"不支持的导出任务类型：{job.job_type}")
    except (MeshLinkDetailExportCancelled, MeshApCoverageExportCancelled, TracksideApExportCancelled, ExportCancelled) as exc:
        _cleanup_tmp(job)
        _emit(_error(job, str(exc), cancelled=True))
        return 2
    except TracksideApBusinessSnapshotError as exc:
        _cleanup_tmp(job)
        _emit(
            _error(
                job,
                str(exc),
                cancelled=False,
                error_code=exc.code,
            )
        )
        return 1
    except Exception as exc:
        _cleanup_tmp(job)
        stack = traceback.format_exc()
        message = _friendly_error_message(exc)
        _emit(
            log_event(
                job.job_id,
                "Web 报告导出失败" if _web_public_result(job, row_count=0) is not None else stack,
                level="error",
            )
        )
        _emit(_error(job, message, traceback_text=stack, cancelled=False))
        return 1


def _friendly_error_message(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    if isinstance(exc, PermissionError) or any(token in lowered for token in ("permission", "access is denied", "另一个程序", "占用")):
        return "导出失败：目标文件可能已被 WPS/Excel 打开，请关闭后重试。"
    return text if text.startswith("导出失败") else f"导出失败：{text}"


def _cleanup_tmp(job: ExportJob) -> None:
    try:
        tmp_path = Path(job.tmp_path)
        if tmp_path.exists():
            tmp_path.unlink()
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    configure_standard_streams()
    parser = argparse.ArgumentParser(description="NetConsole export worker")
    parser.add_argument("--job", required=True, help="导出任务 JSON 文件")
    args = parser.parse_args(argv)
    job_path = Path(args.job)
    with job_path.open("r", encoding="utf-8") as handle:
        job = ExportJob.from_dict(json.load(handle))
    return run_job(job)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
