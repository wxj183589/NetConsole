from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Callable
from uuid import uuid4

from netconsole.core import app_logger
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.config_snapshot_repository import ConfigSnapshot, ConfigSnapshotRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import command_guard, netmiko_connection
from netconsole.services.config_text import (
    ConfigDiffResult,
    SideBySideDiffRow,
    build_side_by_side_rows,
    clean_config_for_diff,
    clean_h3c_device_text,
    compare_config_text,
    compare_named_config_text,
    extract_config_center_body,
    extract_h3c_configuration_body,
    has_complete_config_body,
    has_confirmed_h3c_config_response,
    structure_diff,
)
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.netmiko_connection import safe_send_command, sanitize_sensitive_text


__all__ = [
    "ConfigDiffResult",
    "ConfigLifecycleService",
    "SideBySideDiffRow",
    "build_side_by_side_rows",
    "clean_config_for_diff",
    "compare_config_text",
    "compare_named_config_text",
    "extract_config_center_body",
    "extract_h3c_configuration_body",
    "structure_diff",
]


CONFIG_CONTEXT = "config_lifecycle"
RUNNING_COMMAND = "display current-configuration"
SAVED_COMMAND = "display saved-configuration"
SAVE_FORCE_COMMAND = "save force"
SCREEN_LENGTH_COMMAND = "screen-length disable"


@dataclass(frozen=True)
class ConfigOperationResult:
    success: bool
    device_uuid: str
    timestamp: str
    snapshots: list[ConfigSnapshot]
    diff: ConfigDiffResult | None = None
    raw_log_path: str | None = None
    error_message: str | None = None
    warning_message: str | None = None
    command_audit_id: str | None = None


@dataclass(frozen=True)
class BatchConfigItemResult:
    device_name: str
    device_uuid: str
    success: bool
    result_text: str
    timestamp: str
    snapshot_count: int
    elapsed_ms: int
    snapshots: list[ConfigSnapshot]
    raw_log_path: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class MultiDeviceCompareResult:
    device_a: str
    device_b: str
    diff: ConfigDiffResult
    structure_diff: dict[str, list[str]]


class ConfigLifecycleService:
    def __init__(
        self,
        site_name: str,
        database: Database,
        paths: PathResolver | None = None,
        repository: ConfigSnapshotRepository | None = None,
    ) -> None:
        self.site_name = site_name
        self.paths = paths or PathResolver()
        self.repository = repository or ConfigSnapshotRepository(database)

    def save_force(self, device: Device) -> ConfigOperationResult:
        device.ensure_device_uuid()
        timestamp = snapshot_timestamp()
        collect_uuid = str(uuid4())
        raw_log_file = self._raw_log_file(device, timestamp, collect_uuid)
        command_results: list[dict[str, object]] = []
        protocol = ""
        try:
            command_guard.validate_command_list([SAVE_FORCE_COMMAND], CONFIG_CONTEXT)
            def operation(connection, target):
                nonlocal protocol
                protocol = target.protocol
                return self._run_command(connection, SAVE_FORCE_COMMAND, device, read_timeout=180)

            with netmiko_connection.ssh_connection_context(
                "config_lifecycle",
                "collect",
                device_uuid=str(device.device_uuid or ""),
                paths=self.paths,
                site_id=self.site_name,
            ):
                save_result = netmiko_connection.run_netmiko_with_retry(device, operation)
            command_results.append(save_result)
            self._write_raw_log(raw_log_file, device, timestamp, protocol, command_results)
            if not bool(save_result["success"]):
                message = str(save_result.get("error_message") or "save force failed")
                app_logger.log_error("CONFIG_SAVE_FAILED", self._detail(device, error=message, raw_log_path=raw_log_file))
                return ConfigOperationResult(False, str(device.device_uuid), timestamp, [], raw_log_path=str(raw_log_file), error_message=message)
            app_logger.log_info("CONFIG_SAVE_SUCCESS", self._detail(device, raw_log_path=raw_log_file))
            return ConfigOperationResult(True, str(device.device_uuid), timestamp, [], raw_log_path=str(raw_log_file))
        except Exception as exc:
            message = sanitize_sensitive_text(str(exc), device)
            self._write_raw_log(raw_log_file, device, timestamp, protocol, command_results, message)
            app_logger.log_error("CONFIG_SAVE_FAILED", self._detail(device, error=message, raw_log_path=raw_log_file))
            return ConfigOperationResult(False, str(device.device_uuid), timestamp, [], raw_log_path=str(raw_log_file), error_message=message)

    def fetch_configs(
        self,
        device: Device,
        *,
        check_cancelled: Callable[[], None] | None = None,
        command_timeout: int | None = None,
    ) -> ConfigOperationResult:
        device.ensure_device_uuid()
        timestamp = snapshot_timestamp()
        collect_uuid = str(uuid4())
        raw_log_file = self._raw_log_file(device, timestamp, collect_uuid)
        command_results: list[dict[str, object]] = []
        protocol = ""
        try:
            running_only = device.device_type == "FIT-AP" and device.vendor_key == "h3c"
            if running_only:
                if not device.telnet_enabled and str(device.protocol or "").casefold() != "telnet":
                    raise ValueError("FIT-AP 未配置 Telnet")
                device = replace(device, ssh_enabled=0)
            commands = (SCREEN_LENGTH_COMMAND, RUNNING_COMMAND)
            if not running_only:
                commands += (SAVED_COMMAND,)
            command_guard.validate_command_list(commands, CONFIG_CONTEXT)

            def operation(connection, target):
                nonlocal protocol
                protocol = target.protocol
                for command in commands:
                    if check_cancelled is not None:
                        check_cancelled()
                    default_timeout = 60 if command == SCREEN_LENGTH_COMMAND else 180
                    result = self._run_command(
                        connection, command, device, read_timeout=command_timeout or default_timeout,
                    )
                    # Keep the existing decoded-text audit archive. Append and sync each
                    # returned command before cancellation, the next command or projection.
                    self._write_raw_log(raw_log_file, device, timestamp, protocol, [result], append=True)
                    command_results.append(result)
                    if not result["success"]:
                        break

            with netmiko_connection.ssh_connection_context(
                "config_lifecycle",
                "collect",
                device_uuid=str(device.device_uuid or ""),
                paths=self.paths,
                site_id=self.site_name,
            ):
                netmiko_connection.run_netmiko_with_retry(device, operation, check_cancelled=check_cancelled)
            if check_cancelled is not None:
                check_cancelled()
            if not command_results[-1]["success"]:
                failed = command_results[-1]
                raise RuntimeError(str(failed.get("error_message") or failed["command"]))
            relative_raw_log_path = self._relative_to_site(raw_log_file)
            if running_only:
                running_output = str(command_results[1]["output"])
                clean_running = self._snapshot_body_text(device, "running", running_output)
                if not clean_running.strip():
                    raise ValueError("配置采集返回空内容")
                if check_cancelled is not None:
                    check_cancelled()
                snapshot = self._record_collected_snapshot(device, "running", timestamp, clean_running, relative_raw_log_path)
                warning = None if has_complete_config_body(running_output) else "配置正文裁剪失败，已保留原始输出用于排查"
                return ConfigOperationResult(
                    True, str(device.device_uuid), timestamp, [snapshot],
                    raw_log_path=str(raw_log_file), warning_message=warning, command_audit_id=collect_uuid,
                )
            _, running_result, saved_result = command_results
            running_output = str(running_result["output"])
            saved_output = str(saved_result["output"])
            clean_running = self._snapshot_body_text(device, "running", running_output)
            clean_saved = self._snapshot_body_text(device, "saved", saved_output)
            if not clean_running.strip() or not clean_saved.strip():
                raise ValueError("配置采集返回空内容")
            diff = compare_config_text(clean_running, clean_saved)
            if check_cancelled is not None:
                check_cancelled()
            snapshots = self._record_collected_snapshots(
                device, timestamp, relative_raw_log_path,
                [("running", clean_running), ("saved", clean_saved), ("diff", diff.raw_diff)],
            )
            warning_message = "配置正文裁剪失败，已保留原始输出用于排查" if not (has_complete_config_body(running_output) and has_complete_config_body(saved_output)) else None
            app_logger.log_info("CONFIG_FETCH_SUCCESS", self._detail(device, raw_log_path=raw_log_file))
            return ConfigOperationResult(True, str(device.device_uuid), timestamp, snapshots, diff, str(raw_log_file), warning_message=warning_message, command_audit_id=collect_uuid)
        except BackgroundTaskCancelled:
            raise
        except Exception as exc:
            message = sanitize_sensitive_text(str(exc), device)
            self._write_raw_log(raw_log_file, device, timestamp, protocol, [], message, append=True)
            app_logger.log_error("CONFIG_FETCH_FAILED", self._detail(device, error=message, raw_log_path=raw_log_file))
            return ConfigOperationResult(False, str(device.device_uuid), timestamp, [], raw_log_path=str(raw_log_file), error_message=message)

    def compare_snapshots(self, left_snapshot: ConfigSnapshot, right_snapshot: ConfigSnapshot) -> ConfigDiffResult:
        return compare_named_config_text(
            self.snapshot_text(left_snapshot),
            self.snapshot_text(right_snapshot),
            self.snapshot_label(left_snapshot),
            self.snapshot_label(right_snapshot),
        )

    def snapshot_label(self, snapshot: ConfigSnapshot) -> str:
        device = DeviceRepository(self.repository.database).get_by_uuid(snapshot.device_uuid)
        device_name = str(
            (device.name or device.system_name or device.device_uuid)
            if device is not None
            else snapshot.device_uuid
        )
        type_label = {
            "running": "运行配置",
            "saved": "保存配置",
            "diff": "差异",
        }.get(str(snapshot.type or ""), str(snapshot.type or "配置"))
        return f"{device_name} · {type_label} · {snapshot.timestamp}"

    def compare_latest_running_between_devices(self, device_a: Device, device_b: Device) -> MultiDeviceCompareResult:
        running_a = self.list_device_snapshots(device_a, "running")
        running_b = self.list_device_snapshots(device_b, "running")
        if not running_a or not running_b:
            raise ValueError("Both devices must have running snapshots before comparison.")
        text_a = self.snapshot_text(running_a[0])
        text_b = self.snapshot_text(running_b[0])
        diff = compare_named_config_text(
            text_a,
            text_b,
            self.snapshot_label(running_a[0]),
            self.snapshot_label(running_b[0]),
        )
        return MultiDeviceCompareResult(
            device_a=str(device_a.name or ""),
            device_b=str(device_b.name or ""),
            diff=diff,
            structure_diff=structure_diff(text_a, text_b),
        )

    def list_device_snapshots(self, device: Device, snapshot_type: str | None = None) -> list[ConfigSnapshot]:
        device.ensure_device_uuid()
        snapshots = self.repository.list_for_device(str(device.device_uuid), snapshot_type)
        return [snapshot for snapshot in snapshots if self._absolute_snapshot_path(snapshot).exists()]

    def snapshot_text(self, snapshot: ConfigSnapshot) -> str:
        path = self._absolute_snapshot_path(snapshot)
        text = path.read_text(encoding="utf-8")
        if snapshot.type in {"running", "saved"}:
            return extract_h3c_configuration_body(text)
        return text

    def copy_snapshot(self, snapshot: ConfigSnapshot, target_path: Path) -> None:
        source = self._absolute_snapshot_path(snapshot)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if snapshot.type in {"running", "saved"}:
            target_path.write_text(self.snapshot_text(snapshot), encoding="utf-8")
        else:
            shutil.copyfile(source, target_path)

    def export_batch_zip(self, batch_results: list[BatchConfigItemResult], target_zip_path: Path) -> None:
        target_zip_path.parent.mkdir(parents=True, exist_ok=True)
        failures: list[str] = []
        used_folders: dict[str, int] = {}
        with zipfile.ZipFile(target_zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in batch_results:
                if not item.success:
                    message = item.error_message or item.result_text or "failed"
                    failures.append(f"{item.device_name or item.device_uuid}\t{message}")
                    continue
                folder = unique_export_folder_name(item.device_name, item.device_uuid, used_folders)
                for snapshot in item.snapshots:
                    source = self._absolute_snapshot_path(snapshot)
                    if not source.exists():
                        continue
                    suffix = "diff" if snapshot.type == "diff" else "txt"
                    archive_name = f"{folder}/{snapshot.type}_{snapshot.timestamp}.{suffix}"
                    if snapshot.type in {"running", "saved"}:
                        archive.writestr(archive_name, self.snapshot_text(snapshot))
                    else:
                        archive.write(source, archive_name)
                for log_path in self._batch_log_paths(item):
                    archive.write(log_path, f"{folder}/logs/{log_path.name}")
            if failures:
                archive.writestr("failed_devices.txt", "\n".join(failures) + "\n")

    def delete_snapshot(self, snapshot: ConfigSnapshot) -> None:
        snapshot_path = self._safe_managed_file(
            snapshot.file_path,
            self.paths.config_center_snapshots_root(self.site_name),
        )
        if snapshot_path is None:
            raise ValueError("配置快照路径不在受控目录内")

        paths = [snapshot_path]
        if (
            snapshot.raw_log_path
            and self.repository.raw_log_reference_count(snapshot.raw_log_path) <= 1
        ):
            raw_path = self._safe_managed_file(
                snapshot.raw_log_path,
                self.paths.config_center_raw_logs_root(self.site_name),
            )
            if raw_path is not None:
                paths.extend((raw_path, raw_path.with_suffix(".jsonl")))

        staged: list[tuple[Path, Path]] = []
        try:
            for path in dict.fromkeys(paths):
                try:
                    mode = path.stat().st_mode
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(mode):
                    raise ValueError(f"拒绝删除非普通配置文件：{path}")
                pending = path.with_name(
                    f".{path.name}.netconsole-delete-{uuid4().hex}.pending"
                )
                os.replace(path, pending)
                staged.append((path, pending))
        except (OSError, ValueError):
            self._restore_staged_files(staged)
            raise

        try:
            if snapshot.id is not None:
                self.repository.delete(int(snapshot.id))
        except Exception:
            self._restore_staged_files(staged)
            raise

        for original, pending in staged:
            try:
                pending.unlink()
            except OSError as exc:
                app_logger.log_warning(
                    "CONFIG_SNAPSHOT_PENDING_DELETE_FAILED",
                    f"original={original} pending={pending} error={exc}",
                )

    def device_config_dir(self, device: Device) -> Path:
        return self._device_config_dir(device)

    def _record_collected_snapshot(
        self, device: Device, snapshot_type: str, timestamp: str, text: str, raw_log_path: str,
    ) -> ConfigSnapshot:
        return self._record_collected_snapshots(
            device, timestamp, raw_log_path, [(snapshot_type, text)],
        )[0]

    def _record_collected_snapshots(
        self, device: Device, timestamp: str, raw_log_path: str,
        parts: list[tuple[str, str]],
    ) -> list[ConfigSnapshot]:
        selected: list[ConfigSnapshot | None] = []
        pending: list[ConfigSnapshot] = []
        for snapshot_type, text in parts:
            latest = self.repository.list_for_device_page(str(device.device_uuid), snapshot_type, limit=1)
            normalized = clean_h3c_device_text(text)
            if latest and latest[0].hash == sha256_text(normalized):
                path = self._safe_managed_file(latest[0].file_path, self._device_config_dir(device))
                if path is not None:
                    try:
                        if path.read_text(encoding="utf-8") == normalized:
                            selected.append(latest[0])
                            continue
                    except (OSError, UnicodeError):
                        pass
            selected.append(None)
            pending.append(self._stage_snapshot(
                device, snapshot_type, timestamp, normalized, raw_log_path,
            ))
        # Metadata for this collection becomes visible in one transaction or not at all.
        # Keep Raw and any unreferenced staged files on failure for diagnosis; never
        # try to undo publication by deleting a snapshot from another request.
        created = iter(self.repository.create_many(pending))
        return [snapshot if snapshot is not None else next(created) for snapshot in selected]

    def snapshot_version_metadata(self, snapshot: ConfigSnapshot) -> dict[str, object]:
        path = self._safe_managed_file(snapshot.file_path, self.paths.config_center_root(self.site_name))
        byte_hash = None
        if path is not None:
            try:
                with path.open("rb") as stream:
                    byte_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                pass
        return {
            "id": snapshot.id, "type": snapshot.type, "timestamp": snapshot.timestamp,
            "content_sha256": snapshot.hash, "file_sha256": byte_hash,
        }

    def _write_snapshot(self, device: Device, snapshot_type: str, timestamp: str, text: str, raw_log_path: str | None = None) -> ConfigSnapshot:
        return self.repository.create(self._stage_snapshot(device, snapshot_type, timestamp, text, raw_log_path))

    def _stage_snapshot(
        self, device: Device, snapshot_type: str, timestamp: str, text: str,
        raw_log_path: str | None,
    ) -> ConfigSnapshot:
        directory = self._device_config_dir(device) / snapshot_type
        directory.mkdir(parents=True, exist_ok=True)
        suffix = "diff" if snapshot_type == "diff" else "txt"
        base = directory / f"{timestamp}.{suffix}"
        normalized_text = clean_h3c_device_text(text)
        for _ in range(1000):
            path = unique_snapshot_path(base)
            try:
                file = path.open("x", encoding="utf-8")
            except FileExistsError:
                continue
            with file:
                file.write(normalized_text)
                file.flush()
                os.fsync(file.fileno())
            break
        else:
            raise RuntimeError(f"Cannot allocate unique snapshot path: {base}")
        return ConfigSnapshot(
            id=None,
            device_id=device.id,
            device_uuid=str(device.device_uuid),
            timestamp=timestamp,
            type=snapshot_type,
            file_path=self._relative_to_site(path),
            hash=sha256_text(normalized_text),
            raw_log_path=raw_log_path,
        )

    def _snapshot_body_text(self, device: Device, snapshot_type: str, text: str) -> str:
        body = extract_h3c_configuration_body(text)
        if (
            device.vendor_key == "h3c"
            and snapshot_type in {"running", "saved"}
            and not has_confirmed_h3c_config_response(text, body)
        ):
            raise ValueError(f"{snapshot_type} 配置响应不完整或未确认，未创建本次快照")
        if snapshot_type in {"running", "saved"} and not has_complete_config_body(text):
            app_logger.log_warning("CONFIG_BODY_EXTRACT_FALLBACK", self._detail(device, error="配置正文裁剪失败，已保留原始输出用于排查"))
        return body

    def _run_command(self, connection, command: str, device: Device, read_timeout: int = 60) -> dict[str, object]:
        started_at = datetime.now().isoformat(timespec="seconds")
        try:
            output = safe_send_command(
                connection,
                command,
                read_timeout=read_timeout,
                strip_prompt=False,
                strip_command=False,
                use_timing=True,
            )
        except Exception as exc:
            message = sanitize_sensitive_text(str(exc), device)
            return {"command": command, "success": False, "output": "", "error_message": message, "started_at": started_at, "ended_at": datetime.now().isoformat(timespec="seconds")}
        return {"command": command, "success": True, "output": clean_h3c_device_text(output), "error_message": None, "started_at": started_at, "ended_at": datetime.now().isoformat(timespec="seconds")}

    def _write_raw_log(
        self,
        raw_log_file: Path,
        device: Device,
        timestamp: str,
        protocol: str,
        command_results: list[dict[str, object]],
        fatal_error: str | None = None,
        *,
        append: bool = False,
    ) -> None:
        raw_log_file.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"Config Snapshot Time: {timestamp}",
            f"Device Name: {device.name}",
            f"Primary Address: {device.primary_address}",
            f"Protocol: {protocol}",
            "",
        ]
        if append and raw_log_file.exists():
            lines = []
        for result in command_results:
            lines.extend(
                [
                    f"===== COMMAND: {result.get('command', '')} =====",
                    f"Success: {result.get('success', False)}",
                    f"Started At: {result.get('started_at', '')}",
                    f"Ended At: {result.get('ended_at', '')}",
                    f"Error: {result.get('error_message') or ''}",
                    str(result.get("output") or ""),
                    "",
                ]
            )
        if fatal_error:
            lines.extend(["===== FATAL ERROR =====", fatal_error, ""])
        mode = "a" if append else "w"
        with raw_log_file.open(mode, encoding="utf-8") as file:
            file.write("\n".join(lines))
            if append:
                file.flush()
                os.fsync(file.fileno())
        commands_file = raw_log_file.with_suffix(".jsonl")
        with commands_file.open(mode, encoding="utf-8") as file:
            for result in command_results:
                metadata = {key: result.get(key) for key in ("command", "success", "error_message", "started_at", "ended_at")}
                if append:
                    metadata["success_scope"] = "command_transport"
                    metadata["representation"] = "normalized_decoded_text"
                file.write(json.dumps(metadata, ensure_ascii=False) + "\n")
            if append and command_results:
                file.flush()
                os.fsync(file.fileno())

    def _raw_log_file(self, device: Device, timestamp: str, collect_uuid: str) -> Path:
        date_name = timestamp.split("_", 1)[0] if "_" in timestamp else timestamp[:8]
        return self.paths.config_center_raw_logs_dir(self.site_name, date_name, device_config_dir_name(device)) / f"{timestamp}_{collect_uuid}.log"

    def _device_config_dir(self, device: Device) -> Path:
        return self.paths.config_center_device_snapshots_dir(self.site_name, device_config_dir_name(device))

    def _absolute_snapshot_path(self, snapshot: ConfigSnapshot) -> Path:
        return self.paths.site_dir(self.site_name) / snapshot.file_path

    def _safe_managed_file(self, value: str, root: Path) -> Path | None:
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = self.paths.site_dir(self.site_name) / candidate
        resolved_root = root.resolve()
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve()
        return resolved if resolved_root in resolved.parents and not resolved.is_symlink() else None

    @staticmethod
    def _restore_staged_files(staged: list[tuple[Path, Path]]) -> None:
        failures: list[str] = []
        for original, pending in reversed(staged):
            if not pending.exists():
                continue
            try:
                os.replace(pending, original)
            except OSError as exc:
                failures.append(f"{pending} -> {original}: {exc}")
        if failures:
            detail = "; ".join(failures)
            app_logger.log_error("CONFIG_SNAPSHOT_DELETE_ROLLBACK_FAILED", detail)
            raise RuntimeError(f"配置快照删除回滚失败：{detail}")

    def _batch_log_paths(self, item: BatchConfigItemResult) -> list[Path]:
        paths: list[Path] = []
        candidates = [item.raw_log_path]
        candidates.extend(snapshot.raw_log_path for snapshot in item.snapshots)
        for raw in candidates:
            if not raw:
                continue
            path = Path(raw)
            if not path.is_absolute():
                path = self.paths.site_dir(self.site_name) / path
            for candidate in (path, path.with_suffix(".jsonl")):
                if candidate.exists() and candidate not in paths:
                    paths.append(candidate)
        return paths

    def _relative_to_site(self, path: Path) -> str:
        return path.resolve().relative_to(self.paths.site_dir(self.site_name).resolve()).as_posix()

    @staticmethod
    def _detail(device: Device, error: str = "", raw_log_path: Path | str | None = None) -> str:
        parts = [f"device={device.name}", f"primary_address={device.primary_address}"]
        if error:
            parts.append(f"error={error}")
        if raw_log_path:
            parts.append(f"raw_log_path={raw_log_path}")
        return ", ".join(parts)


def snapshot_timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def unique_snapshot_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(1, 1000):
        candidate = path.with_name(f"{stem}_{index:03d}{suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Cannot allocate unique snapshot path: {path}")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def device_config_dir_name(device: Device) -> str:
    device.ensure_device_uuid()
    name = safe_device_name(device.name or device.system_name or "device")
    unique_id = safe_device_id(str(device.device_uuid or device.id or "unknown"))
    return f"{name}__{unique_id}"


def safe_device_name(name: str) -> str:
    value = str(name or "device").strip()
    value = re.sub(
        r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+',
        "_",
        value,
    )
    value = re.sub(r"\s+", "_", value)
    value = value.strip("._ ")
    return value or "device"


def safe_artifact_display_name(name: object, expected_suffix: str, fallback_stem: str = "") -> str:
    suffix = f".{str(expected_suffix or '').strip().lstrip('.').casefold()}"
    candidate = str(name or "").strip()
    if (
        not suffix.removeprefix(".")
        or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', suffix)
        or "/" in candidate
        or "\\" in candidate
    ):
        return ""
    if candidate and not candidate.casefold().endswith(suffix):
        return ""
    stem = candidate[: -len(suffix)] if candidate else fallback_stem
    stem = safe_device_name(stem)
    if stem.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        stem = f"_{stem}"
    return f"{stem}{suffix}"


def safe_device_id(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value or "unknown")).strip("._ ") or "unknown"


def unique_export_folder_name(device_name: str, device_uuid: str, used: dict[str, int]) -> str:
    base = safe_device_name(device_name or device_uuid or "device")
    count = used.get(base, 0)
    used[base] = count + 1
    if count == 0:
        return base
    suffix = safe_device_id(device_uuid)[:8] or f"{count + 1:02d}"
    candidate = f"{base}_{suffix}"
    if candidate not in used:
        used[candidate] = 1
        return candidate
    return f"{base}_{count + 1:02d}"


def run_batch_config_download(
    devices: list[Device],
    service_factory: Callable[[], ConfigLifecycleService],
    max_workers: int = 50,
) -> list[BatchConfigItemResult]:
    results: list[BatchConfigItemResult] = []
    worker_count = max(1, min(int(max_workers or 1), 50, len(devices) or 1))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = {executor.submit(service_factory().fetch_configs, device): device for device in devices}
        started_at = {future: monotonic() for future in futures}
        for future in as_completed(futures):
            device = futures[future]
            elapsed_ms = int((monotonic() - started_at[future]) * 1000)
            try:
                result = future.result()
                item = BatchConfigItemResult(
                    device_name=str(device.name or ""),
                    device_uuid=str(device.device_uuid or ""),
                    success=result.success,
                    result_text=result.error_message or result.warning_message or ("成功" if result.success else "失败"),
                    timestamp=result.timestamp,
                    snapshot_count=len(result.snapshots),
                    elapsed_ms=elapsed_ms,
                    snapshots=result.snapshots,
                    raw_log_path=result.raw_log_path,
                    error_message=result.error_message,
                )
            except Exception as exc:
                message = sanitize_sensitive_text(str(exc), device)
                item = BatchConfigItemResult(
                    device_name=str(device.name or ""),
                    device_uuid=str(device.device_uuid or ""),
                    success=False,
                    result_text=message,
                    timestamp="",
                    snapshot_count=0,
                    elapsed_ms=elapsed_ms,
                    snapshots=[],
                    error_message=message,
                )
            results.append(item)
    return results
