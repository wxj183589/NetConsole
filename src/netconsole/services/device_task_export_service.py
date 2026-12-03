from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, Field
from uuid import uuid4

from netconsole.models.task_state import TERMINAL_TASK_STATES
from netconsole.services.device_task_service import DEVICE_TASK_OWNER, DeviceTaskApplicationService
from netconsole.services.export.export_task_builders import markdown_text_spec, table_csv_spec, table_xlsx_spec
from netconsole.services.job_center.query_service import JobCenterQueryService
from netconsole.services.job_center.web_export_event_safety import redact_web_task_text
from netconsole.services.job_center.local_process_adapter import LocalProcessCompletion
from netconsole.services.web_artifacts import WebArtifactError, WebArtifactStore
from netconsole.services.web_export_process_adapter import WebExportProcessAdapter


class TaskLogExportFilters(BaseModel):
    device_id: str = Field(default="", max_length=200)
    level: str = Field(default="", max_length=20)
    keyword: str = Field(default="", max_length=200)
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None


class DeviceTaskExportService:
    def __init__(
        self, devices: DeviceTaskApplicationService, adapter: WebExportProcessAdapter,
        artifacts: WebArtifactStore,
    ) -> None:
        self.devices = devices
        self.adapter = adapter
        self.artifacts = artifacts

    def start(self, site: str, task_id: str, format: str | None = None) -> dict[str, str]:
        result = self.devices.result(site, task_id)
        snapshot = self.devices.task_service.repository(site).get(task_id)
        if snapshot.status not in TERMINAL_TASK_STATES:
            raise ValueError("任务结束后才能导出结果")
        if result.get("kind") == "config_generate":
            if format not in (None, "txt"):
                raise ValueError("生成的配置仅支持另存为 TXT")
            commands = result.get("commands", [])
            if result.get("business_status") != "SUCCESS" or not commands:
                raise ValueError("只有成功生成的配置可以另存")
            return self._export_configuration(site, commands)
        format = format or "xlsx"
        task_types = {"xlsx": "table_xlsx", "csv": "table_csv", "json": "markdown_text"}
        if format not in task_types:
            raise ValueError("设备任务结果仅支持 XLSX、CSV 和 JSON")
        title = "设备任务结果"
        return self._start_artifact(
            site, title, format, task_types[format],
            lambda path: self._result_spec(result, task_id, format, path, title),
        )

    def start_logs(self, site: str, task_id: str, filters: TaskLogExportFilters) -> dict[str, str]:
        if filters.started_at and filters.ended_at and filters.started_at > filters.ended_at:
            raise ValueError("日志开始时间不能晚于结束时间")
        query = JobCenterQueryService(self.devices.paths)
        columns = [("任务 ID", "task_id"), ("设备", "device"), ("时间", "time"),
                   ("级别", "level"), ("来源", "source"), ("消息", "message")]
        def cell(value: object) -> str:
            text = redact_web_task_text(value)
            return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

        rows = []
        cursor = None
        scanned = 0
        while True:
            page = query.get_logs(site, task_id, tail=300, before_sequence=cursor)
            if page is None:
                raise KeyError(task_id)
            scanned += len(page.lines)
            if scanned > 6000:
                raise ValueError("日志超过当前导出处理上限，请使用任务留存策略后重试")
            for line in reversed(page.lines):
                device = str(line.details.get("device_uuid") or line.details.get("device_id") or "")
                if filters.device_id and filters.device_id != device:
                    continue
                if filters.level and filters.level.upper() != line.level:
                    continue
                if filters.keyword and filters.keyword.casefold() not in f"{line.message} {line.source} {line.type}".casefold():
                    continue
                if filters.started_at or filters.ended_at:
                    try:
                        stamp = datetime.fromisoformat(line.time.replace("Z", "+00:00"))
                        if stamp.tzinfo is None:
                            continue
                    except ValueError:
                        continue
                    if (filters.started_at and stamp < filters.started_at) or (filters.ended_at and stamp > filters.ended_at):
                        continue
                rows.append({"task_id": cell(task_id), "device": cell(device), "time": cell(line.time), "level": cell(line.level),
                             "source": cell(line.source), "message": cell(line.message)})
            if len(page.lines) < 300:
                break
            cursor = page.lines[0].sequence
        title = "任务日志"
        def spec(path):
            return table_csv_spec(
                path, columns=columns, rows=list(reversed(rows)), title=title, open_dir_on_success=False,
                allow_inline_rows=True, inline_reason="Bounded sanitized task events selected by site and task ID",
            )
        return self._start_artifact(site, title, "csv", "table_csv", spec)

    def _start_artifact(self, site, title, format, task_type, build_spec):
        name = f"{title}.{format}"
        export_id = f"device-task-export-{uuid4().hex}"
        reservation = self.artifacts.reserve(
            site_id=site, owner=DEVICE_TASK_OWNER, source="device_task_results", artifact_type=format,
            task_id=export_id, task_type=f"web_export_{task_type}",
            output_root=self.devices.paths.site_files_dir(site) / "web_artifacts" / "device_tasks",
            preferred_name=name,
        )
        try:
            job = build_spec(reservation.output_path).to_job(export_id)

            def completed(value: LocalProcessCompletion) -> None:
                if value.exit_code == 0 and not value.cancelled:
                    try:
                        self.artifacts.complete(reservation)
                        return
                    except WebArtifactError:
                        pass
                self.artifacts.fail(reservation, "设备任务结果导出失败")

            self.adapter.start_export(
                replace(job, site_name=site), task_name=f"{title}导出", owner=DEVICE_TASK_OWNER,
                public_result={"artifact_id": reservation.artifact_id, "artifact_name": name,
                               "artifact_source": "device_task_results", "artifact_type": format},
                on_complete=completed,
            )
        except Exception:
            self.artifacts.fail(reservation, "设备任务结果导出启动失败")
            raise
        return {"task_id": export_id}

    @staticmethod
    def _result_spec(result, task_id, format, output_path, title):
        reason = "Frozen persisted results for at most 64 devices"
        if format == "json":
            return markdown_text_spec(
                output_path, text=json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                title=title, open_dir_on_success=False, inline_reason=reason,
            )
        rows = []
        for item in result.get("items", [])[:64]:
            # Keep every bounded output, splitting text across Excel's cell limit.
            detail = json.dumps(item, ensure_ascii=False, default=str)
            chunks = (
                [detail[index:index + 30000] for index in range(0, len(detail), 30000)]
                if format == "xlsx" else [detail]
            )
            for index, chunk in enumerate(chunks, 1):
                rows.append({
                    "task_id": task_id, "kind": result.get("kind", ""),
                    "template_id": result.get("template", {}).get("template_id", ""),
                    "template_version": result.get("template", {}).get("version", ""),
                    "device_uuid": item.get("device_uuid", ""), "device_name": item.get("device_name", ""),
                    "status": item.get("status", ""), "started_at": item.get("started_at", ""),
                    "finished_at": item.get("finished_at", ""), "elapsed_ms": item.get("elapsed_ms", ""),
                    "part": index, "detail": chunk,
                })
        columns = [
            ("任务 ID", "task_id"), ("任务类型", "kind"), ("模板 ID", "template_id"),
            ("模板版本", "template_version"), ("设备 UUID", "device_uuid"),
            ("设备", "device_name"), ("状态", "status"), ("开始时间", "started_at"),
            ("完成时间", "finished_at"), ("耗时 ms", "elapsed_ms"),
        ]
        if format == "csv":
            return table_csv_spec(
                output_path, columns=[*columns, ("完整结果 JSON", "detail")], rows=rows,
                title=title, open_dir_on_success=False, allow_inline_rows=True, inline_reason=reason,
            )
        return table_xlsx_spec(
            output_path, columns=[*columns, ("结果分段", "part"), ("完整结果 JSON 分段", "detail")],
            rows=rows, sheet_name=title, title=title, open_dir_on_success=False,
            allow_inline_rows=True, inline_reason=reason,
        )

    def _export_configuration(self, site: str, commands: list[str]) -> dict[str, str]:
        export_id = f"device-task-export-{uuid4().hex}"
        title = "待审阅配置"
        name = f"{title}.txt"
        reservation = self.artifacts.reserve(
            site_id=site, owner=DEVICE_TASK_OWNER, source="device_task_results", artifact_type="txt",
            task_id=export_id, task_type="web_export_markdown_text",
            output_root=self.devices.paths.site_files_dir(site) / "web_artifacts" / "device_tasks",
            preferred_name=name,
        )
        try:
            job = markdown_text_spec(
                reservation.output_path, text="\n".join(commands) + "\n", title=title,
                open_dir_on_success=False, inline_reason="Bounded rendered template from persisted device task",
            ).to_job(export_id)

            def completed(value: LocalProcessCompletion) -> None:
                if value.exit_code == 0 and not value.cancelled:
                    try:
                        self.artifacts.complete(reservation)
                        return
                    except WebArtifactError:
                        pass
                self.artifacts.fail(reservation, "配置另存失败")

            self.adapter.start_export(
                replace(job, site_name=site), task_name=title, owner=DEVICE_TASK_OWNER,
                public_result={"artifact_id": reservation.artifact_id, "artifact_name": name,
                               "artifact_source": "device_task_results", "artifact_type": "txt"},
                on_complete=completed,
            )
        except Exception:
            self.artifacts.fail(reservation, "配置另存启动失败")
            raise
        return {"task_id": export_id}
