from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import os
from hashlib import file_digest, sha256
from itertools import islice
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from netconsole.core.atomic_file import atomic_write_bytes, locked_file
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.models.device_detail import identify_device_platform
from netconsole.models.task_snapshot import TaskSnapshot, utc_now_iso
from netconsole.models.task_state import TERMINAL_TASK_STATES, TaskState
from netconsole.parsers.h3c.version_parser import parse_version
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.rail_infrastructure_repository import RailInfrastructureRepository
from netconsole.services.background_job import BackgroundJob
from netconsole.services.command_template_library import CommandTemplateLibrary, SavedTemplateExecution
from netconsole.services.device_collection_support import resolve_device_collection_support
from netconsole.services.device_command_profile_service import (
    DEVICE_INVENTORY_OPERATION_ID,
    device_cli_output_is_unsupported,
)
from netconsole.services.device_config_deployment import deployment_changes, deployment_enabled, run_lab_deployment
from netconsole.services.device_scope import is_current_debug_device
from netconsole.services.config_collection_web_service import ConfigCollectionApplicationService
from netconsole.services.device_health_check_application_service import DeviceHealthCheckApplicationService
from netconsole.services.device_upgrade_lab import SimulatedDevice, simulate_upgrade
from netconsole.services.h3c_collect_service import CLI_FAILURE_MARKERS
from netconsole.services.h3c_command_template import (
    CommandTemplatePreviewRequest,
    is_read_only_h3c_command,
    preview_command_template,
)
from netconsole.services.job_center.handlers.config_jobs import config_web_snapshot_fetch
from netconsole.services.job_center.job_context import BackgroundTaskCancelled, JobContext
from netconsole.services.job_center.local_process_adapter import LocalProcessAdapter
from netconsole.services.job_center.task_application_service import TaskApplicationService, TaskResourceConflictError
from netconsole.services.job_center.web_export_event_safety import redact_web_task_text
from netconsole.services.netmiko_connection import (
    connection_targets,
    run_netmiko_with_retry,
    safe_send_command_with_paging,
    sanitize_sensitive_text,
)
from netconsole.services.site_manager import SiteManager
from netconsole.services.switch_lldp_v2 import LLDP_CAPTURE_BYTES, SwitchLldpV2Port


DEVICE_TASK_TYPE = "device_maintenance_collection"
DEVICE_TASK_OWNER = "web_device_task_center"
_CONFIG_RECOVERY = "config_deploy_recovery"
_RECOVERY_PHASES = {"WRITE_PENDING", "ROLLBACK_PENDING", "VERIFIED"}
DeviceTaskKind = Literal["configuration", "backup", "diagnostic", "optical", "lldp", "version", "custom", "wireless", "mesh", "config_diff", "config_preview", "config_generate", "health", "upgrade_lab", "config_deploy_preview", "config_deploy"]
DEVICE_TASK_LABELS = {
    "configuration": "配置收集",
    "backup": "配置备份",
    "diagnostic": "诊断收集",
    "optical": "光衰收集",
    "lldp": "LLDP 收集",
    "version": "版本检查",
    "custom": "自定义命令采集",
    "wireless": "无线信息收集",
    "mesh": "MESH 收集",
    "config_diff": "配置快照差异",
    "config_preview": "已保存配置快照",
    "config_generate": "生成待审阅配置",
    "config_deploy_preview": "实验配置预览",
    "config_deploy": "实验配置下发",
    _CONFIG_RECOVERY: "实验配置中断恢复",
    "health": "设备健康检查",
    "upgrade_lab": "模拟版本升级",
}
_LAB_IMAGE = b"NetConsole simulated firmware 2.0"


def upgrade_lab_enabled() -> bool:
    return os.environ.get("NETCONSOLE_RUNTIME_MODE") == "test" and os.environ.get("NETCONSOLE_DEVICE_UPGRADE_LAB") == "1"


def _require_upgrade_lab() -> None:
    if not upgrade_lab_enabled():
        raise ValueError("模拟升级需要显式启用隔离测试环境")
_COMMANDS = {
    "diagnostic": ("display version", "display cpu-usage", "display memory", "display interface brief"),
    "lldp": ("display lldp neighbor-information list", "display lldp neighbor-information verbose"),
    "version": ("display version",),
}
FIT_AP_TASK_COMMANDS = {
    "version": ("display version",),
    "diagnostic": ("display version", "display interface brief"),
    "configuration": (),
    "backup": (),
}
_MAX_TARGETS = 64


class DeviceTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DeviceTaskKind
    device_uuids: list[str] = Field(default_factory=list, max_length=_MAX_TARGETS)
    group_id: int | Literal["all", "ungrouped"] | None = None
    organization_uid: str | None = Field(default=None, min_length=1, max_length=160)
    concurrency: int = Field(default=4, ge=1, le=8)
    command_timeout: int = Field(default=40, ge=5, le=120)
    template: CommandTemplatePreviewRequest | None = None
    saved_template: SavedTemplateExecution | None = None
    scheduled_at: AwareDatetime | None = None
    deployment_confirmed: bool = False
    deployment_preview_id: str | None = Field(default=None, max_length=120)
    target_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DeviceTaskTargetChanged(ValueError):
    pass


class DeviceTaskReference(BaseModel):
    task_id: str
    run_id: str
    target_count: int
    scheduled_at: AwareDatetime | None = None
    lifecycle: Literal["CREATED", "QUEUED", "RETRYING"] = "QUEUED"


class DeviceTaskSchedule(BaseModel):
    task_id: str = Field(pattern=r"^device-scheduled-[0-9a-f]{32}$")
    scheduled_at: AwareDatetime
    request: DeviceTaskRequest
    commands: list[str] = Field(max_length=8)
    template_info: dict[str, object]
    status: Literal["WAITING", "SUBMITTED", "FAILED", "CANCELLED"] = "WAITING"
    error: str = ""


class DeviceTaskScheduleView(DeviceTaskSchedule):
    """Backend-authoritative execution projection for the task-center view.

    The persisted schedule remains the small one-shot admission record above.
    These fields are derived from the durable Task snapshot when the schedule
    list is read; the Renderer must not infer execution times or outcomes.
    """

    next_execution_at: AwareDatetime | None = None
    last_execution_at: AwareDatetime | None = None
    execution_round: int = Field(default=0, ge=0)
    execution_task_id: str | None = None
    execution_run_id: str | None = None
    execution_status: str | None = None
    execution_result: str = ""
    execution_error: str = ""


def _device_task_lifecycle(snapshot: TaskSnapshot) -> str | None:
    if snapshot.status in {"PENDING", "STARTING"}:
        return "RETRYING" if snapshot.retry_of_task_id else "QUEUED"
    if snapshot.status in {"RUNNING", "STOPPING"}:
        return "RETRYING" if snapshot.retry_of_task_id else "RUNNING"
    if snapshot.status in {"FAILED", "CANCELLED"}:
        return snapshot.status.value
    outcome = (snapshot.result or {}).get("business_status")
    return {"SUCCESS": "SUCCEEDED", "PARTIAL_SUCCESS": "PARTIAL_SUCCESS", "FAILED": "FAILED"}.get(outcome)


class DeviceTaskApplicationService:
    def __init__(self, task_service: TaskApplicationService, process_adapter: LocalProcessAdapter) -> None:
        self.task_service = task_service
        self.paths = task_service.paths
        self.process_adapter = process_adapter

    def template_library(self, site: str) -> CommandTemplateLibrary:
        return CommandTemplateLibrary(self.paths, site)

    def start(
        self, site: str, request: DeviceTaskRequest, *, retry_of_task_id: str = "",
    ) -> DeviceTaskReference:
        if request.kind == "upgrade_lab":
            _require_upgrade_lab()
            if request.scheduled_at:
                raise ValueError("模拟升级仅支持立即执行")
        site = SiteManager(self.paths).validate_site_name(site)
        repository = DeviceRepository(Database(self.paths.site_db_path(site)))
        devices = self._resolve_targets(site, request, repository)
        ids = [str(device.device_uuid) for device in devices]
        if request.target_digest:
            preflight = self._preflight(site, request, repository.database, devices)
            if preflight["digest"] != request.target_digest:
                raise DeviceTaskTargetChanged("目标范围或设备资格已变化，请重新预检")
            if not any(row["eligible"] for row in preflight["targets"]):
                raise ValueError("没有符合条件的设备")
        if request.kind in {"config_deploy_preview", "config_deploy"}:
            return self._start_deployment(site, request, devices)
        if request.kind in {"config_diff", "config_preview", "health"}:
            return self._start_existing_read_only_task(site, request, ids, repository.database)
        if request.template is not None and request.saved_template is not None:
            raise ValueError("请选择临时模板或已保存的模板")
        if request.kind == "config_generate" and (not request.saved_template or request.scheduled_at):
            raise ValueError("生成配置需要预览已保存的模板，且仅支持立即执行")
        if (request.kind in {"custom", "config_generate"}) != (request.template is not None or request.saved_template is not None):
            raise ValueError("只有自定义命令任务接受模板")
        template_info = {}
        commands = tuple(preview_command_template(request.template).commands) if request.template else ()
        if request.saved_template:
            record, preview = self.template_library(site).preview(request.saved_template)
            if preview.preview_digest != request.saved_template.preview_digest:
                raise ValueError("模板参数已更改，请重新预览")
            if request.kind == "custom" and preview.risk != "read_only":
                raise ValueError("当前设备任务仅执行只读模板")
            if request.kind == "config_generate" and preview.risk != "configuration_change":
                raise ValueError("生成配置需要配置模板")
            commands = tuple(preview.commands)
            template_info = {
                "template_id": record.template_id, "version": record.version,
                "device_roles": record.device_roles,
            }
        if request.scheduled_at is not None:
            if request.scheduled_at <= datetime.now(UTC):
                raise ValueError("请选择未来的执行时间")
            if request.kind == "custom" and not request.saved_template:
                raise ValueError("定时自定义任务仅支持已保存的只读模板")
            return self._save_schedule(site, request, ids, commands, template_info)
        return self._submit_resolved(site, request, ids, commands, template_info, retry_of_task_id)

    def _start_deployment(self, site: str, request: DeviceTaskRequest, targets: list[Device]) -> DeviceTaskReference:
        if request.scheduled_at or request.template or not request.saved_template:
            raise ValueError("实验配置执行需要已保存模板且仅支持立即执行")
        template, rendered = self.template_library(site).preview(request.saved_template)
        if rendered.preview_digest != request.saved_template.preview_digest or rendered.risk != "configuration_change":
            raise ValueError("请重新预览已保存的配置模板")
        if template.device_roles and "switch" not in template.device_roles:
            raise ValueError("模板不适用于实验交换机")
        commands = tuple(rendered.commands)
        ids = [str(target.device_uuid) for target in targets]
        for target in targets:
            deployment_changes(target, commands, self.paths.data_root)
        metadata: dict[str, object] = {
            "template_id": template.template_id, "version": template.version,
            "digest": rendered.preview_digest, "device_roles": template.device_roles,
        }
        if request.kind == "config_deploy_preview":
            if request.deployment_preview_id:
                raise ValueError("配置预览不得引用其他预览任务")
            return self._submit_resolved(site, request, ids, commands, metadata, "")
        if not request.deployment_confirmed:
            raise ValueError("必须明确确认预览中的运行配置变更")
        preview_id = request.deployment_preview_id or ""
        repo = self.task_service.repository(site)
        snapshot = repo.get(preview_id) if preview_id else None
        if not snapshot or snapshot.owner != DEVICE_TASK_OWNER or snapshot.site_name != site:
            raise ValueError("找不到当前局点的配置预览")
        result = snapshot.result or {}
        if (result.get("kind") != "config_deploy_preview" or result.get("business_status") != "SUCCESS"
                or not snapshot.finished_time or result.get("template") != metadata):
            raise ValueError("配置预览与当前模板不匹配")
        age = (datetime.now(UTC) - datetime.fromisoformat(snapshot.finished_time.replace("Z", "+00:00"))).total_seconds()
        items = result.get("items", [])
        plans = {item["device_uuid"]: item["deployment"] for item in items
                 if item.get("status") == "success" and item.get("deployment")}
        if not 0 <= age <= 600 or set(plans) != set(ids):
            raise ValueError("配置预览已过期或目标设备不匹配")
        metadata["deployment_plans"] = plans
        metadata["deployment_parent_preview_id"] = preview_id
        metadata["deployment_expires_at"] = (
            datetime.fromisoformat(snapshot.finished_time.replace("Z", "+00:00")) + timedelta(minutes=10)
        ).isoformat()
        execution_id = "device-deploy-" + sha256(preview_id.encode()).hexdigest()[:32]
        lock = self._schedule_path(site).with_name("config-deployment-submit.json")
        with locked_file(lock):
            if repo.get(execution_id):
                raise DeviceTaskTargetChanged("该配置预览已经提交")
            return self._submit_resolved(site, request, ids, commands, metadata, "",
                                         execution_id=execution_id)

    @staticmethod
    def _resolve_targets(site: str, request: DeviceTaskRequest, repository: DeviceRepository) -> list[Device]:
        ids = list(dict.fromkeys(request.device_uuids))
        if sum((bool(ids), request.group_id is not None, request.organization_uid is not None)) != 1:
            raise ValueError("请选择设备、分组或组织其中一项目标范围")
        if request.organization_uid is not None:
            organization = RailInfrastructureRepository(repository.database)
            facts = organization.read()
            if not facts.organization_initialized:
                raise ValueError("请先初始化组织结构")
            nodes = {node["uid"]: node for node in facts.nodes}
            if request.organization_uid not in nodes:
                raise ValueError("组织节点不存在")
            included = {request.organization_uid}
            for _ in range(len(nodes)):
                descendants = {uid for uid, node in nodes.items() if node.get("parent_uid") in included}
                expanded = included | descendants
                if expanded == included:
                    break
                included = expanded
            catalog = organization.organization_catalog(site)
            ids = [asset.device_uuid for asset in catalog.devices if included.intersection(asset.node_uids)]
        if request.group_id is not None:
            group = request.group_id
            if isinstance(group, int) and group < 1:
                raise ValueError("设备分组无效")
            group_filter = "__ungrouped__" if group == "ungrouped" else None if group == "all" else group
            ids = [str(device.device_uuid) for device in repository.list(group_filter=group_filter)]
        if not ids or len(ids) > _MAX_TARGETS:
            raise ValueError(f"每次任务请选择 1 至 {_MAX_TARGETS} 台设备")
        resolved = repository.get_by_uuids(ids)
        if set(ids) != resolved.keys():
            raise ValueError("目标设备已不存在或不属于当前局点")
        return [resolved[device_id] for device_id in ids]

    def preflight(self, site: str, request: DeviceTaskRequest) -> dict[str, object]:
        site = SiteManager(self.paths).validate_site_name(site)
        database = Database(self.paths.site_db_path(site))
        devices = self._resolve_targets(site, request, DeviceRepository(database))
        return self._preflight(site, request, database, devices)

    def _preflight(
        self, site: str, request: DeviceTaskRequest, database: Database, devices: list[Device],
    ) -> dict[str, object]:
        facts = DeviceFactRepository(database)
        allowed_roles = []
        if request.saved_template:
            record, preview = self.template_library(site).preview(request.saved_template)
            if preview.preview_digest != request.saved_template.preview_digest:
                raise ValueError("模板参数已更改，请重新预览")
            allowed_roles = record.device_roles
        targets = []
        for device in devices:
            reason = device_task_exclusion(device, request.kind, facts, self.paths, allowed_roles)
            if not reason and request.kind not in {"config_generate", "config_diff", "config_preview", "upgrade_lab"}:
                eligible_targets = connection_targets(
                    replace(device, ssh_enabled=0) if device.device_type == "FIT-AP" else device,
                )
                if not eligible_targets:
                    reason = "未配置可用连接"
                elif not any(target.password and (target.username or target.protocol == "Telnet") for target in eligible_targets):
                    reason = "缺少设备登录凭据"
            targets.append({
                "device_uuid": str(device.device_uuid), "name": device.name,
                "address": device.primary_address, "device_type": device.device_type,
                "eligible": not reason, "reason": reason,
            })
        frozen = json.dumps([site, request.kind, sorted(targets, key=lambda row: row["device_uuid"])],
                            ensure_ascii=False, sort_keys=True)
        return {"digest": sha256(frozen.encode("utf-8")).hexdigest(), "targets": targets}

    def _start_existing_read_only_task(
        self, site: str, request: DeviceTaskRequest, ids: list[str], database: Database,
    ) -> DeviceTaskReference:
        if request.scheduled_at or request.template or request.saved_template:
            raise ValueError("该任务仅支持立即执行，且不接受命令模板")
        if request.kind == "health":
            health = DeviceHealthCheckApplicationService(self.paths, self.task_service, process_adapter=self.process_adapter)
            task = health.start(ids, concurrency_limit=request.concurrency, site_name=site)
            return DeviceTaskReference(task_id=task.task_id, run_id=task.task_id, target_count=len(ids))
        if len(ids) != 1:
            raise ValueError("请选择一台设备查看配置快照")
        snapshots = ConfigSnapshotRepository(database, ensure_schema=False)
        config = ConfigCollectionApplicationService(self.paths, self.task_service, self.process_adapter)
        if request.kind == "config_diff":
            left = snapshots.list_for_device_page(ids[0], "saved", limit=1)
            right = snapshots.list_for_device_page(ids[0], "running", limit=1)
            if not left or not right:
                raise ValueError("该设备需要同时具有已保存和运行配置快照")
            task = config.submit_diff_export(site, left[0].id, right[0].id)
        else:
            saved = snapshots.list_for_device_page(ids[0], "saved", limit=1)
            if not saved:
                raise ValueError("该设备没有已保存配置快照")
            task = config.submit_snapshots_export(site, [saved[0].id])
        return DeviceTaskReference(task_id=task.id, run_id=task.id, target_count=1)

    def _submit_resolved(
        self, site: str, request: DeviceTaskRequest, ids: list[str],
        commands: tuple[str, ...], template_info: dict[str, object], retry_of_task_id: str,
        *, scheduled_id: str = "", execution_id: str = "",
    ) -> DeviceTaskReference:
        if request.kind == "upgrade_lab":
            _require_upgrade_lab()
        if request.kind == "custom" and (
            not 1 <= len(commands) <= 8 or any(not is_read_only_h3c_command(command) for command in commands)
        ):
            raise ValueError("自定义采集只允许 1 至 8 条已登记的只读查询命令")
        task_id = scheduled_id or execution_id or f"device-task-{uuid4().hex}"
        self.process_adapter.start_job(BackgroundJob(
            job_id=task_id,
            task_type=DEVICE_TASK_TYPE,
            params={
                "site_name": site,
                "app_root": str(self.paths.app_root),
                "data_root": str(self.paths.data_root),
                "owner": DEVICE_TASK_OWNER,
                "device": ids[0],
                "task_source": "local",
                "task_name": DEVICE_TASK_LABELS[request.kind],
                "device_uuids": ids,
                "kind": request.kind,
                "commands": list(commands),
                "template": template_info,
                "concurrency": request.concurrency,
                "command_timeout": request.command_timeout,
                "target_scope": {
                    "group_id": request.group_id, "organization_uid": request.organization_uid,
                },
            },
            trigger_source="scheduler" if scheduled_id else "retry" if retry_of_task_id else "ui",
            retry_of_task_id=retry_of_task_id,
        ))
        return DeviceTaskReference(task_id=task_id, run_id=task_id, target_count=len(ids),
                                   lifecycle="RETRYING" if retry_of_task_id else "QUEUED")

    def _schedule_path(self, site: str) -> Path:
        library_path = self.template_library(site).repository.path
        path = library_path.with_name("device-task-schedules.json")
        root = library_path.parent.resolve()
        if not all(candidate.resolve().is_relative_to(root) for candidate in (
            path, path.with_name(f".{path.name}.lock"),
        )):
            raise ValueError("任务计划存储路径越出局点边界")
        return path

    @staticmethod
    def _read_schedules(path: Path) -> list[DeviceTaskSchedule]:
        try:
            with path.open("rb") as stream:
                payload = stream.read(1_000_001)
        except FileNotFoundError:
            return []
        if len(payload) > 1_000_000:
            raise ValueError("任务计划文件过大")
        data = json.loads(payload)
        if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("schedules"), list):
            raise ValueError("任务计划文件版本无效")
        return [DeviceTaskSchedule.model_validate(item) for item in data["schedules"]]

    @staticmethod
    def _write_schedules(path: Path, schedules: list[DeviceTaskSchedule]) -> None:
        payload = json.dumps({
            "schema": 1, "schedules": [schedule.model_dump(mode="json") for schedule in schedules],
        }, ensure_ascii=False).encode("utf-8")
        if len(payload) > 1_000_000:
            raise ValueError("任务计划文件过大")
        atomic_write_bytes(path, payload)

    def _save_schedule(
        self, site: str, request: DeviceTaskRequest, ids: list[str],
        commands: tuple[str, ...], template_info: dict[str, object],
    ) -> DeviceTaskReference:
        task_id = f"device-scheduled-{uuid4().hex}"
        assert request.scheduled_at is not None
        schedule = DeviceTaskSchedule(
            task_id=task_id, scheduled_at=request.scheduled_at,
            request=DeviceTaskRequest(
                kind=request.kind, device_uuids=ids, concurrency=request.concurrency,
                command_timeout=request.command_timeout,
            ),
            commands=list(commands), template_info=template_info,
        )
        path = self._schedule_path(site)
        with locked_file(path):
            records = self._read_schedules(path)
            if len(records) >= 100:
                raise ValueError("局点最多支持 100 项计划，请先移除已结束的计划")
            self._write_schedules(path, [*records, schedule])
        return DeviceTaskReference(
            task_id=task_id, run_id=task_id, target_count=len(ids), scheduled_at=schedule.scheduled_at, lifecycle="CREATED",
        )

    def list_schedules(self, site: str) -> list[DeviceTaskScheduleView]:
        records = list(reversed(self._read_schedules(self._schedule_path(site))))
        repository = self.task_service.repository(site)
        views: list[DeviceTaskScheduleView] = []
        for record in records:
            snapshot = repository.get(record.task_id)
            execution = {
                "next_execution_at": record.scheduled_at if record.status == "WAITING" else None,
                "execution_round": 0 if snapshot is None and record.status == "WAITING" else 1,
                "execution_task_id": None,
                "execution_run_id": None,
                "execution_status": None,
                "execution_result": "",
                "execution_error": record.error,
            }
            if snapshot is not None:
                result = snapshot.result if isinstance(snapshot.result, dict) else {}
                execution.update({
                    "last_execution_at": snapshot.finished_time or snapshot.started_time or snapshot.created_time,
                    "execution_task_id": snapshot.task_id,
                    "execution_run_id": snapshot.task_id,
                    "execution_status": snapshot.status.value,
                    "execution_result": str(result.get("business_status") or _device_task_lifecycle(snapshot) or ""),
                    "execution_error": snapshot.error_message or str(result.get("error_message") or record.error),
                })
            else:
                execution["last_execution_at"] = None
            views.append(DeviceTaskScheduleView.model_validate({**record.model_dump(), **execution}))
        return views

    def cancel_schedule(self, site: str, task_id: str) -> None:
        path = self._schedule_path(site)
        with locked_file(path):
            records = self._read_schedules(path)
            record = next((item for item in records if item.task_id == task_id), None)
            if record is None:
                raise KeyError(task_id)
            snapshot = self.task_service.repository(site).get(task_id)
            if snapshot is not None and snapshot.status not in TERMINAL_TASK_STATES:
                raise ValueError("任务正在运行，请先停止并排空后再删除计划")
            if record.status == "WAITING":
                record.status = "CANCELLED"
            else:
                records.remove(record)
            self._write_schedules(path, records)

    def dispatch_schedules(self, site: str, *, now: datetime | None = None) -> None:
        if deployment_enabled():
            self._dispatch_interrupted_deployments(site)
        path = self._schedule_path(site)
        if not path.is_file():
            return
        now = now or datetime.now(UTC)
        with locked_file(path):
            records = self._read_schedules(path)
            changed = False
            for record in records:
                if record.status != "WAITING" or record.scheduled_at > now:
                    continue
                try:
                    self._launch_schedule(site, record)
                except TaskResourceConflictError:
                    continue
                except (ValueError, KeyError) as exc:
                    record.status = "FAILED"
                    record.error = redact_web_task_text(str(exc))
                else:
                    record.status = "SUBMITTED"
                changed = True
            if changed:
                self._write_schedules(path, records)

    def _dispatch_interrupted_deployments(self, site: str) -> None:
        journal_root = self.paths.config_center_root(site) / "deployment"
        if not journal_root.is_dir():
            return
        repository = self.task_service.repository(site)
        for journal in journal_root.glob("*.json"):
            try:
                checkpoint = json.loads(journal.read_text(encoding="utf-8"))
                if checkpoint["phase"] not in _RECOVERY_PHASES:
                    continue
                original = repository.get(checkpoint["task_id"])
                if not original or original.owner != DEVICE_TASK_OWNER or original.task_type != DEVICE_TASK_TYPE:
                    continue
                if original.status not in TERMINAL_TASK_STATES or original.status == "COMPLETED":
                    continue
                device_id = checkpoint["device_uuid"]
                recovery_key = sha256(f"{original.task_id}:{device_id}".encode()).hexdigest()[:32]
                recovery_id = f"device-recover-{recovery_key}"
                recovery = repository.get(recovery_id)
                if recovery and recovery.status == "FAILED" and not (recovery.result or {}).get("items"):
                    recovery_id += "-retry"
                if repository.get(recovery_id) is not None:
                    continue
                self.process_adapter.start_job(BackgroundJob(
                    job_id=recovery_id, task_type=DEVICE_TASK_TYPE,
                    params={
                        "site_name": site, "app_root": str(self.paths.app_root),
                        "data_root": str(self.paths.data_root), "owner": DEVICE_TASK_OWNER,
                        "task_source": "local", "task_name": DEVICE_TASK_LABELS[_CONFIG_RECOVERY],
                        "kind": _CONFIG_RECOVERY, "device_uuids": [device_id],
                        "interrupted_task_id": original.task_id, "concurrency": 1,
                    },
                    trigger_source="recovery", parent_task_id=original.task_id,
                ))
            except (OSError, ValueError, KeyError, TaskResourceConflictError):
                continue

    def _launch_schedule(self, site: str, record: DeviceTaskSchedule) -> None:
        if self.task_service.repository(site).get(record.task_id) is not None:
            return
        ids = record.request.device_uuids
        repository = DeviceRepository(Database(self.paths.site_db_path(site)))
        if not ids or set(ids) != repository.get_by_uuids(ids).keys():
            raise ValueError("目标设备已不存在或不属于当前局点")
        if template_id := record.template_info.get("template_id"):
            versions = self.template_library(site).versions(str(template_id))
            if not versions or not versions[0].enabled:
                raise ValueError("模板已停用，不能启动计划")
        self._submit_resolved(
            site, record.request, ids, tuple(record.commands), record.template_info, "",
            scheduled_id=record.task_id,
        )

    def result(self, site: str, task_id: str, *, include_inventory: bool = False) -> dict[str, object]:
        snapshot = self.task_service.repository(site).get(task_id)
        if (
            snapshot is None or snapshot.site_name != site
            or snapshot.task_type != DEVICE_TASK_TYPE or snapshot.owner != DEVICE_TASK_OWNER
        ):
            raise KeyError(task_id)
        result = dict(snapshot.result or {})
        result["lifecycle"] = _device_task_lifecycle(snapshot)
        items = result.get("items")
        if not include_inventory or not isinstance(items, list):
            return result
        legacy_ids = {
            str(item["device_uuid"])
            for item in items
            if item.get("device_uuid") and "management_address" not in item and "device_type" not in item
        }
        database = Database(self.paths.site_db_path(site))
        inventory = DeviceRepository(database).get_by_uuids(legacy_ids) if database.path.is_file() else {}
        groups = DeviceGroupRepository(database, site).current_groups_by_device_uuid(
            {str(item["device_uuid"]) for item in items if item.get("device_uuid")}
        )
        enriched = []
        for item in items:
            key = str(item.get("device_uuid") or "")
            group = groups.get(key)
            row = {
                **item,
                "current_device_group": {"id": group[0], "name": group[1]} if group is not None else None,
            }
            if device := inventory.get(key):
                row.update(
                    management_address=device.primary_address,
                    device_type=device.device_type,
                    identity_from_current_inventory=True,
                )
            enriched.append(row)
        result["items"] = enriched
        return result

    def organizations(self, site: str) -> list[dict[str, str]]:
        facts = RailInfrastructureRepository(Database(self.paths.site_db_path(site))).read()
        if not facts.organization_initialized:
            return []
        return [
            {"uid": str(node["uid"]), "name": str(node["name"]), "parent_uid": str(node.get("parent_uid") or "")}
            for node in facts.nodes if node["kind"] != "section"
        ]

    def retry(self, site: str, task_id: str, *, device_uuid: str | None = None) -> DeviceTaskReference:
        site = SiteManager(self.paths).validate_site_name(site)
        snapshot = self.task_service.repository(site).get(task_id)
        if snapshot is None or snapshot.task_type != DEVICE_TASK_TYPE or snapshot.owner != DEVICE_TASK_OWNER:
            raise KeyError(task_id)
        if snapshot.status == TaskState.CANCELLED:
            raise ValueError("已取消任务不能重试，请新建任务")
        if snapshot.status not in {TaskState.COMPLETED, TaskState.FAILED}:
            raise ValueError("任务结束后才能重试失败设备")
        result = snapshot.result or {}
        kind = result.get("kind")
        if kind in {"config_generate", "config_deploy_preview", "config_deploy", _CONFIG_RECOVERY}:
            raise ValueError("请重新预览配置模板后生成")
        ids = list(dict.fromkeys(
            str(item["device_uuid"]) for item in result.get("items", [])
            if item.get("device_uuid") and item.get("status") == "failed"
        ))
        if device_uuid is not None:
            if device_uuid not in ids:
                raise ValueError("只能重试原任务中执行失败的设备")
            ids = [device_uuid]
        if kind not in DEVICE_TASK_LABELS or not ids:
            raise ValueError("没有可重试的设备结果")
        repository = DeviceRepository(Database(self.paths.site_db_path(site)))
        if set(ids) != repository.get_by_uuids(ids).keys():
            raise ValueError("目标设备已不存在或不属于当前局点")
        request = DeviceTaskRequest(
            kind=kind, device_uuids=ids,
            concurrency=int(result.get("concurrency") or 4),
            command_timeout=int(result.get("command_timeout") or 40),
        )
        template_info = dict(result.get("template") or {})
        if template_id := template_info.get("template_id"):
            versions = self.template_library(site).versions(str(template_id))
            if not versions or not versions[0].enabled:
                raise ValueError("模板已停用，不能重放历史实例")
        return self._submit_resolved(
            site, request, ids, tuple(result.get("commands", [])) if kind == "custom" else (),
            template_info, task_id,
        )


def device_task_exclusion(
    device: Device, kind: str, facts: DeviceFactRepository, paths: PathResolver, allowed_roles: list[str],
) -> str:
    if kind in {"upgrade_lab", "config_diff", "config_preview", "health"}:
        return ""
    if kind != "config_generate" and not is_current_debug_device(device):
        return "当前设备不参与收集"
    stored = facts.get_device_fact(str(device.device_uuid)) or {}
    platform = identify_device_platform(
        vendor=device.vendor_key, device_type=device.device_type, software_version=stored.get("software_version"),
    )
    if kind == "config_generate":
        if device.device_type == "FIT-AP":
            return "配置生成不适用于 FIT-AP"
        if device.vendor_key != "h3c" or platform.platform != "comware":
            return "配置模板仅适用于 H3C Comware 设备"
    elif device.device_type == "FIT-AP":
        if device.vendor_key != "h3c" or kind not in FIT_AP_TASK_COMMANDS:
            return "当前任务不适用于 FIT-AP"
        if not device.telnet_enabled and str(device.protocol or "").casefold() != "telnet":
            return "FIT-AP 未配置 Telnet"
    else:
        support = resolve_device_collection_support(
            device, DEVICE_INVENTORY_OPERATION_ID, platform_facts=platform, paths=paths,
        )
        if not support.supported or device.vendor_key != "h3c":
            return support.reason_message or "当前任务仅支持 H3C 设备"
    if kind in {"optical", "lldp"} and platform.role != "switch":
        return "该采集面向交换机"
    if kind in {"wireless", "mesh"} and platform.role != "wireless_controller":
        return "无线与 MESH 采集需要 H3C 无线控制器，FIT-AP 独立采集尚未适配"
    if allowed_roles and platform.role not in allowed_roles:
        return "设备类型不在模板适用范围内"
    return ""


def run_device_maintenance_collection(
    context: JobContext, *, lldp_v2_port: SwitchLldpV2Port | None = None,
) -> dict[str, object]:
    site = SiteManager(context.paths).validate_site_name(str(context.params["site_name"]))
    kind = str(context.params["kind"])
    if kind not in DEVICE_TASK_LABELS:
        raise ValueError("设备任务类型无效")
    if kind == "upgrade_lab":
        _require_upgrade_lab()
    commands = tuple(str(command) for command in context.params.get("commands", []))
    if kind == "custom":
        if not 1 <= len(commands) <= 8 or any(not is_read_only_h3c_command(command) for command in commands):
            raise ValueError("自定义采集命令未通过只读校验")
    elif kind not in {"config_generate", "config_deploy_preview", "config_deploy"}:
        commands = _COMMANDS.get(kind, ())
    ids = list(dict.fromkeys(context.params["device_uuids"]))
    if lldp_v2_port is not None:
        if kind != "lldp":
            raise PermissionError("isolated V2 LLDP port cannot run another task")
        lldp_v2_port.guard(context.paths, site, ids)
    database = Database(context.paths.site_db_path(site))
    devices = DeviceRepository(database)
    facts = DeviceFactRepository(database)
    concurrency = max(1, min(8, int(context.params.get("concurrency") or 4)))

    def collect(device_uuid: str) -> dict[str, object]:
        context.check_cancelled()
        device = devices.get_by_uuid(device_uuid)
        item = {"device_uuid": device_uuid, "started_at": utc_now_iso()}
        if device is None:
            return {**item, "status": "failed", "message": "设备不存在"}
        item["device_name"] = device.name
        item["management_address"] = device.primary_address
        item["device_type"] = device.device_type
        device_fact = facts.get_device_fact(device_uuid) or {}
        item["serial_number"] = device_fact.get("serial_number") or ""
        item["mac_address"] = device_fact.get("mac_address") or device.mac_address or ""
        if kind == "upgrade_lab":
            context.structured_progress(kind, 0, len(ids), "校验模拟镜像", device_uuid=device_uuid)
            context.check_cancelled()
            digest = sha256(_LAB_IMAGE).hexdigest()
            try:
                result = simulate_upgrade(
                    SimulatedDevice(device_uuid, "1.0", fail_boot=os.environ.get("NETCONSOLE_DEVICE_UPGRADE_LAB_ROLLBACK") == "1"),
                    target_version="2.0", image=_LAB_IMAGE,
                    expected_sha256=os.environ.get("NETCONSOLE_DEVICE_UPGRADE_LAB_SHA256", digest),
                )
            except ValueError as exc:
                return {**item, "status": "failed", "message": str(exc)}
            return {
                **item, "status": "success" if result.status == "verified" else "failed",
                "upgrade_status": result.status, "previous_version": result.previous_version,
                "software_version": result.current_version, "image_sha256": digest,
            }
        if device.device_type == "FIT-AP":
            item["device_role"] = "fit_ap"
        allowed_roles = context.params.get("template", {}).get("device_roles", [])
        reason = device_task_exclusion(device, kind, facts, context.paths, allowed_roles)
        if reason:
            return {**item, "status": "skipped", "message": reason}
        if kind == "config_generate":
            return {**item, "status": "success"}
        task_commands = commands
        if device.device_type == "FIT-AP":
            device = replace(device, ssh_enabled=0)
            task_commands = FIT_AP_TASK_COMMANDS[kind]
        started = monotonic()
        try:
            result = _collect_device(
                context, site, kind, device, facts, task_commands,
                **({"lldp_v2_port": lldp_v2_port} if lldp_v2_port is not None else {}),
            )
            return {**item, **result, "elapsed_ms": round((monotonic() - started) * 1000)}
        except BackgroundTaskCancelled:
            raise
        except Exception as exc:
            context.check_cancelled()
            return {**item, "status": "failed", "message": redact_web_task_text(sanitize_sensitive_text(str(exc), device)),
                    "elapsed_ms": round((monotonic() - started) * 1000)}

    results: dict[str, dict[str, object]] = {}
    counts = dict.fromkeys(("success", "failed", "partial", "skipped"), 0)
    context.check_cancelled()
    context.progress(kind, 0, len(ids), DEVICE_TASK_LABELS[kind])
    remaining_ids = iter(ids)
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        pending = {
            executor.submit(collect, device_uuid): device_uuid
            for device_uuid in islice(remaining_ids, concurrency)
        }
        while pending:
            context.check_cancelled()
            done, _remaining = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
            for future in done:
                device_uuid = pending.pop(future)
                result = {**future.result(), "finished_at": utc_now_iso()}
                results[device_uuid] = result
                counts[str(result["status"])] += 1
                context.structured_progress(
                    kind, len(results), len(ids), f"{DEVICE_TASK_LABELS[kind]} {len(results)}/{len(ids)}",
                    device_uuid=device_uuid, status=result["status"],
                    success_count=counts["success"], failed_count=counts["failed"],
                    partial_count=counts["partial"], skipped_count=counts["skipped"],
                )
            for device_uuid in islice(remaining_ids, concurrency - len(pending)):
                context.check_cancelled()
                pending[executor.submit(collect, device_uuid)] = device_uuid
    if counts["success"] == len(ids):
        business_status = "SUCCESS"
    elif counts["success"] or counts["partial"]:
        business_status = "PARTIAL_SUCCESS"
    elif counts["failed"]:
        business_status = "FAILED"
    else:
        business_status = "NO_EFFECTIVE_TARGET"
    return {
        "task_id": context.job_id, "run_id": context.job_id, "kind": kind,
        "commands": list(commands) if kind in {"custom", "config_generate", "config_deploy_preview", "config_deploy"} else [],
        "template": context.params.get("template", {}),
        "concurrency": concurrency,
        "command_timeout": int(context.params.get("command_timeout") or 40),
        "target_scope": context.params.get("target_scope", {}),
        "items": [results[device_uuid] for device_uuid in ids],
        "total": len(ids),
        "success": counts["success"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "partial": counts["partial"],
        "business_status": business_status,
        "warning_count": counts["partial"],
        "primary_failure_reason": next(
            (str(results[device_uuid]["message"]) for device_uuid in ids
             if results[device_uuid]["status"] == "failed" and results[device_uuid].get("message")),
            "",
        ),
    }


def _deployment_journal(context: JobContext, site: str, device: Device) -> Path:
    identity = sha256(str(device.device_uuid).encode()).hexdigest()
    return context.paths.config_center_root(site) / "deployment" / f"{identity}.json"


def _recover_deployment(context: JobContext, site: str, device: Device, journal: Path, previous: dict) -> dict:
    original = previous["audit"]
    snapshot = ConfigSnapshotRepository(Database(context.paths.site_db_path(site))).get(
        previous["snapshot"]["id"],
    )
    if (snapshot.type != "running" or snapshot.device_uuid != device.device_uuid
            or snapshot.hash != original["baseline"]["sha256"]
            or original["address"] != device.primary_address):
        raise ValueError("中断任务的运行态备份无法确认，停止写入")
    snapshot_path = (context.paths.site_dir(site) / snapshot.file_path).resolve()
    if not snapshot_path.is_relative_to(context.paths.config_center_root(site).resolve()):
        raise ValueError("中断任务的运行态备份路径无效，停止写入")
    with snapshot_path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != previous["snapshot"]["file_sha256"]:
            raise ValueError("中断任务的运行态备份内容已变化，停止写入")
    commands = tuple(previous["commands"])
    if previous["phase"] == "VERIFIED":
        current = run_lab_deployment(context, site, device, commands)["deployment"]["baseline"]
        matched = current == original.get("observed")
        recovery = {
            "status": "success" if matched else "failed",
            "deployment": {**original, "verified": matched, "observed": current,
                           "rollback_status": "NOT_REQUIRED" if matched else "MANUAL_INTERVENTION_REQUIRED"},
        }
    else:
        recovery = run_lab_deployment(
            context, site, device, commands, preview=original, interrupted=set(previous["attempted"]),
        )
    if recovery["status"] == "success" or recovery["deployment"]["rollback_status"] == "ROLLBACK_SUCCEEDED":
        previous.update(phase="RECOVERED", recovery=recovery, recovery_task_id=context.job_id)
        atomic_write_bytes(journal, json.dumps(previous, ensure_ascii=False).encode())
    return {**recovery, "interrupted_task_id": previous["task_id"],
            "running_snapshot": previous["snapshot"]}


def _collect_device(
    context: JobContext, site: str, kind: str, device: Device,
    facts: DeviceFactRepository, commands: tuple[str, ...],
    *, lldp_v2_port: SwitchLldpV2Port | None = None,
) -> dict[str, object]:
    if kind == _CONFIG_RECOVERY:
        journal = _deployment_journal(context, site, device)
        with locked_file(journal):
            previous = json.loads(journal.read_text(encoding="utf-8"))
            if previous["task_id"] != context.params["interrupted_task_id"] or previous["phase"] not in _RECOVERY_PHASES:
                return {"status": "skipped", "message": "设备配置检查点已收口"}
            result = _recover_deployment(context, site, device, journal, previous)
            if result["deployment"]["rollback_status"] == "ROLLBACK_SUCCEEDED":
                return {**result, "status": "success", "message": "已验证原运行配置恢复"}
            return result
    if kind in {"config_deploy_preview", "config_deploy"}:
        preview = context.params.get("template", {}).get("deployment_plans", {}).get(str(device.device_uuid))
        if kind == "config_deploy_preview":
            return run_lab_deployment(context, site, device, commands)
        expires = context.params.get("template", {}).get("deployment_expires_at")
        if not isinstance(preview, dict) or not expires:
            raise ValueError("配置任务缺少已确认的运行基线")
        if datetime.now(UTC) >= datetime.fromisoformat(expires):
            raise ValueError("配置预览在执行前已过期")
        deployment_changes(device, commands, context.paths.data_root)
        journal = _deployment_journal(context, site, device)
        with locked_file(journal):
            if journal.is_file():
                previous = json.loads(journal.read_text(encoding="utf-8"))
                if previous["phase"] in {"WRITE_PENDING", "ROLLBACK_PENDING"}:
                    return _recover_deployment(context, site, device, journal, previous)

            backup = config_web_snapshot_fetch(replace(
                context, params={**context.params, "device_uuid": device.device_uuid}, progress_callback=None,
            ))
            baseline_sha = preview.get("baseline", {}).get("sha256")
            running_backup = next((
                record for record in backup.get("snapshot_versions", [])
                if record["type"] == "running" and record["content_sha256"] == baseline_sha
                and record["file_sha256"] and record["id"] in backup.get("snapshot_ids", [])
            ), None)
            if not baseline_sha or backup.get("device_uuid") != device.device_uuid or running_backup is None:
                raise ValueError("缺少与已确认配置基线一致的运行态备份，停止下发")

            def checkpoint(phase, audit, attempted):
                state = {"task_id": context.job_id, "device_uuid": device.device_uuid, "phase": phase, "audit": audit,
                         "commands": commands, "attempted": sorted(attempted), "snapshot": running_backup}
                atomic_write_bytes(journal, json.dumps(state, ensure_ascii=False).encode())

            outcome = run_lab_deployment(context, site, device, commands, preview=preview, checkpoint=checkpoint)
            if outcome.get("deployment", {}).get("rollback_status") == "ROLLBACK_SUCCEEDED":
                checkpoint("RECOVERED", outcome["deployment"], set())
            return {**outcome, "snapshot_ids": backup["snapshot_ids"], "running_snapshot": running_backup}
    if kind in {"wireless", "mesh"}:
        from netconsole.services.device_task_ac_collection import collect_ac_task

        return collect_ac_task(context, site, kind, device)
    if kind in {"configuration", "backup"}:
        child_context = replace(
            context,
            params={**context.params, "device_uuid": device.device_uuid},
            progress_callback=None,
        )
        output = config_web_snapshot_fetch(child_context)
        return {"status": "partial" if output.get("warning_message") else "success", **output}
    if kind == "optical":
        from netconsole.services.h3c_optical_refresh_service import refresh_h3c_device_optical

        output = refresh_h3c_device_optical(
            device, site, repository=facts, paths=context.paths, check_cancelled=context.check_cancelled,
        )
        context.check_cancelled()
        records = [
            {key: row[key] for key in ("interface_name", "module_type", "rx_power_dbm", "tx_power_dbm", "collected_at") if key in row}
            for row in facts.list_optical_modules(str(device.device_uuid))
            if row.get("collect_run_uuid") == output.collect_run_uuid
        ] if output.success else []
        return {
            "status": "success" if output.success else "failed",
            "collect_run_uuid": output.collect_run_uuid,
            "records": records[:128],
            "record_count": len(records),
            "message": redact_web_task_text(sanitize_sensitive_text(output.error_message or "", device)),
        }

    persist_lldp = None
    if lldp_v2_port is not None:
        lldp_v2_port.guard(context.paths, site, (str(device.device_uuid or ""),))
        if kind != "lldp" or commands != _COMMANDS["lldp"]:
            raise PermissionError("isolated LLDP requires the fixed product commands")
        try:
            persist_lldp = lldp_v2_port.bind(job_id=context.job_id, commands=commands)
        except Exception:
            raise RuntimeError("LLDP_V2_RECEIPT_FAILED: 原始响应存储未就绪") from None

    def execute(connection, encoding):
        responses: list[tuple[str, str, int]] = []
        command_timeout = max(5, min(120, int(context.params.get("command_timeout") or 40)))
        for index, command in enumerate(commands):
            context.check_cancelled()
            started = monotonic()
            try:
                outcome = safe_send_command_with_paging(
                    connection, command, encoding=encoding,
                    command_timeout=command_timeout, idle_timeout=min(10, command_timeout / 2),
                    max_pages=32, max_output_bytes=LLDP_CAPTURE_BYTES, cancel_check=context.should_cancel,
                    **({"retain_completed_on_cancel": True} if persist_lldp is not None else {}),
                )
                response = outcome.output
            except BackgroundTaskCancelled:
                raise
            except Exception as exc:
                context.check_cancelled()
                if not responses:
                    raise
                return responses, index, redact_web_task_text(sanitize_sensitive_text(str(exc), device))[:512]
            if persist_lldp is not None:
                try:
                    persist_lldp(command, outcome.raw_output)
                except Exception:
                    raise RuntimeError("LLDP_V2_RECEIPT_FAILED: 原始响应未确认落盘，不进入解析") from None
                context.check_cancelled()
            responses.append((command, response.strip(), round((monotonic() - started) * 1000)))
        return responses, None, ""

    if lldp_v2_port is None:
        responses, interrupted_at, interruption = run_netmiko_with_retry(
            device, lambda connection, target: execute(connection, target.encoding),
            paths=context.paths, site_id=site, check_cancelled=context.check_cancelled,
        )
    else:
        # The injected path never falls back to live Netmiko, SSH relays, or device credentials.
        context.check_cancelled()
        connection = lldp_v2_port.simulated_connection()
        try:
            if not callable(getattr(connection, "send_command_timing", None)):
                raise TypeError("isolated LLDP requires a simulated paging channel")
            responses, interrupted_at, interruption = execute(connection, lldp_v2_port.encoding)
        finally:
            try:
                connection.disconnect()
            except Exception:
                pass
    context.check_cancelled()
    command_results = []
    usable = {}
    failures = []
    for command, response, elapsed_ms in responses:
        output = redact_web_task_text(sanitize_sensitive_text(response, device))[:4096]
        rejected = (device.device_type != "FIT-AP" and device_cli_output_is_unsupported(device, response)) or any(
            line.strip().casefold().startswith(CLI_FAILURE_MARKERS) for line in response.splitlines()
        )
        if rejected:
            command_status = "failed"
            failures.append(f"{command}：设备拒绝查询")
        elif not response:
            command_status = "unavailable"
            failures.append(f"{command}：未取得回显")
        else:
            command_status = "success"
            usable[command] = response
        command_results.append({"command": command, "status": command_status, "output": output, "elapsed_ms": elapsed_ms})
    if interrupted_at is not None:
        interrupted_command = commands[interrupted_at]
        failures.append(f"{interrupted_command}：{interruption or '设备命令执行中断'}")
        command_results.append({"command": interrupted_command, "status": "failed", "output": ""})
        for command in commands[interrupted_at + 1:]:
            command_results.append({"command": command, "status": "unavailable", "output": ""})

    details = {"command_results": command_results}
    if kind == "lldp":
        from netconsole.parsers.h3c.lldp_parser import parse_lldp_neighbors

        records = parse_lldp_neighbors(usable.get(commands[0], ""), usable.get(commands[1], ""))
        details.update(records=records[:128], record_count=len(records), records_truncated=len(records) > 128)
    elif kind in {"version", "diagnostic"}:
        version = parse_version(usable.get("display version", ""))
        details.update(software_version=version.get("software_version"), device_model=version.get("model"))
    status = "success" if not failures else "partial" if usable else "failed"
    return {"status": status, "collected_at": utc_now_iso(), "message": "；".join(failures), **details}
