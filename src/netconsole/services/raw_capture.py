from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping
from uuid import uuid4

from netconsole.core.build_metadata import current_build_metadata
from netconsole.core.paths import PathResolver
from netconsole.core.settings import SettingsStore


RAW_CAPTURE_ENABLED_KEY = "diagnostic/raw_capture_enabled"
RAW_CAPTURE_RETENTION_DAYS_KEY = "diagnostic/raw_capture_retention_days"
RAW_CAPTURE_MAX_GB_KEY = "diagnostic/raw_capture_max_gb"
RAW_CAPTURE_MIN_FREE_GB_KEY = "diagnostic/raw_capture_min_free_gb"
RAW_CAPTURE_COMPRESSION_KEY = "diagnostic/raw_capture_compression"
RAW_CAPTURE_AUTO_CLEANUP_KEY = "diagnostic/raw_capture_auto_cleanup"
RAW_CAPTURE_SCHEMA_VERSION = 1
_CAPTURE_ID = re.compile(r"^[0-9a-f]{32}$")
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_SECRET_LINE = re.compile(
    r"(?im)^(\s*(?:password|passwd|passphrase|secret|private[-_ ]?key|snmp\s+(?:community|auth|priv)|token)\s*[:=]\s*).*$"
)
_URL_CREDENTIAL = re.compile(r"(?i)(://[^:/\s]+:)[^@\s]+(@)")
_GB = 1024 ** 3


class RawCaptureError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _safe_text(value: object) -> str:
    return str(value or "")


def _redact(value: object) -> str:
    text = _safe_text(value)
    text = _SECRET_LINE.sub(r"\1<REDACTED>", text)
    return _URL_CREDENTIAL.sub(r"\1<REDACTED>\2", text)


def _clean_output(value: str) -> str:
    return _ANSI.sub("", value)


def _result_value(result: object, name: str, default: object = None) -> object:
    if isinstance(result, Mapping):
        return result.get(name, default)
    return getattr(result, name, default)


def _command_record(result: object, sequence: int) -> dict[str, object]:
    raw = _redact(_result_value(result, "raw_output") or _result_value(result, "output") or "")
    cleaned = _clean_output(raw)
    return {
        "sequence": sequence,
        "command": _redact(_result_value(result, "command", "")),
        "status": _safe_text(_result_value(result, "status", "")),
        "success": bool(_result_value(result, "success", False)),
        "selector": _safe_text(_result_value(result, "selector", "")),
        "raw_output": raw,
        "cleaned_output": cleaned,
        "prompt": next((line.strip() for line in reversed(cleaned.splitlines()) if line.strip().endswith((">", "#"))), ""),
        "paging": {"page_count": int(_result_value(result, "page_count", 0) or 0)},
        "started_at": _result_value(result, "started_at"),
        "ended_at": _result_value(result, "ended_at"),
        "duration_ms": int(_result_value(result, "duration_ms", 0) or 0),
        "output_size": int(_result_value(result, "output_size", len(raw.encode("utf-8"))) or 0),
        "error_message": _redact(_result_value(result, "error_message", "") or ""),
        "retry": False,
        "capture_layer": "decoded_command_output",
    }


def _positive_int(value: object, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _optional_positive_int(value: object, default: int) -> int | None:
    if value is None:
        return None
    return _positive_int(value, default)


class RawCaptureStore:
    """File-backed diagnostic capture batches; ordinary business data stays untouched."""

    def __init__(self, paths: PathResolver) -> None:
        self.paths = paths

    def root(self, site_name: str) -> Path:
        return self.paths.diagnostic_raw_capture_root(site_name)

    def settings(self) -> dict[str, object]:
        store = SettingsStore(self.paths)
        return {
            "enabled": bool(store.get_value(RAW_CAPTURE_ENABLED_KEY, False)),
            "retention_days": _optional_positive_int(store.get_value(RAW_CAPTURE_RETENTION_DAYS_KEY, 30), 30),
            "max_gb": _optional_positive_int(store.get_value(RAW_CAPTURE_MAX_GB_KEY, 50), 50),
            "min_free_gb": _positive_int(store.get_value(RAW_CAPTURE_MIN_FREE_GB_KEY, 20), 20),
            "compression": bool(store.get_value(RAW_CAPTURE_COMPRESSION_KEY, True)),
            "auto_cleanup": bool(store.get_value(RAW_CAPTURE_AUTO_CLEANUP_KEY, True)),
        }

    def record_batch(
        self,
        *,
        site_name: str,
        task_id: str,
        session_id: str,
        device: object,
        protocol: str,
        task_type: str,
        command_results: list[object],
        parsed_summary: list[Mapping[str, object]] | None = None,
        status: str = "PARTIAL",
        context: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        config = self.settings()
        if not config["enabled"]:
            return {"stored": False, "reason": "disabled"}
        root = self.root(site_name)
        root.mkdir(parents=True, exist_ok=True)
        self.cleanup(site_name=site_name, dry_run=False, config=config)
        usage = self.usage(site_name)
        disk = shutil.disk_usage(root)
        minimum_free = int(config["min_free_gb"] or 20) * _GB
        max_bytes = None if config["max_gb"] is None else int(config["max_gb"] or 1) * _GB
        if disk.free < minimum_free:
            return {"stored": False, "reason": "minimum_free_space", "free_bytes": disk.free}
        if max_bytes is not None and usage["bytes"] >= max_bytes:
            return {"stored": False, "reason": "capacity_limit", "used_bytes": usage["bytes"]}

        capture_id = uuid4().hex
        started_at = _now()
        records = [_command_record(result, index) for index, result in enumerate(command_results, start=1)]
        status_text = _safe_text(status).upper() or "PARTIAL"
        integrity = "COMPLETE" if status_text == "SUCCESS" else "PARTIAL"
        metadata = current_build_metadata(self.paths.app_root)
        device_values = {
            "device_uuid": _safe_text(_result_value(device, "device_uuid", "")),
            "device_name": _safe_text(_result_value(device, "name", "")),
            "model": _safe_text(_result_value(device, "model", "") or _result_value(device, "device_model", "")),
            "system_version": _safe_text(_result_value(device, "system_version", "")),
        }
        content_lines = [json.dumps(record, ensure_ascii=False, separators=(",", ":")) for record in records]
        content = ("\n".join(content_lines) + ("\n" if content_lines else "")).encode("utf-8")
        manifest: dict[str, object] = {
            "schema_version": RAW_CAPTURE_SCHEMA_VERSION,
            "capture_id": capture_id,
            "task_id": _safe_text(task_id) or capture_id,
            "session_id": _safe_text(session_id) or capture_id,
            "site_id": _safe_text(site_name),
            "device": device_values,
            "protocol": _safe_text(protocol),
            "task_type": _safe_text(task_type),
            "command_count": len(records),
            "status": status_text,
            "integrity_status": integrity,
            "capture_layer": "decoded_command_output",
            "redaction_status": "applied",
            "parser": {
                "id": _safe_text((context or {}).get("parser_id", "")),
                "version": _safe_text((context or {}).get("parser_version", "")),
            },
            "started_at": started_at,
            "ended_at": _now(),
            "software_version": metadata.get("app_version", "unknown"),
            "build_commit": metadata.get("git_commit_full", "unknown"),
            "build_dirty": bool(metadata.get("build_dirty", True)),
            "content_sha256": hashlib.sha256(content).hexdigest(),
            "context": dict(context or {}),
            "parsed_result_summary": [dict(item) for item in (parsed_summary or [])],
            "limitations": ["底层命令层当前提供的是解码后的完整回显，不保证原始网卡字节级抓包。"],
        }
        archive_tmp = root / f".{capture_id}.zip.tmp"
        archive_path = root / f"{capture_id}.zip"
        sidecar_path = root / f"{capture_id}.manifest.json"
        try:
            compression = zipfile.ZIP_DEFLATED if config["compression"] else zipfile.ZIP_STORED
            with zipfile.ZipFile(archive_tmp, "w", compression=compression) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                archive.writestr("commands.jsonl", content)
            archive_tmp.replace(archive_path)
            manifest["archive_size_bytes"] = archive_path.stat().st_size
            manifest["archive_sha256"] = hashlib.sha256(archive_path.read_bytes()).hexdigest()
            sidecar_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            archive_tmp.unlink(missing_ok=True)
            raise RawCaptureError(f"原始采集归档写入失败：{exc}") from exc
        return {"stored": True, **manifest, "archive_path": str(archive_path)}

    def list(self, site_name: str) -> list[dict[str, object]]:
        root = self.root(site_name)
        if not root.is_dir():
            return []
        result: list[dict[str, object]] = []
        for path in root.glob("*.manifest.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                capture_id = str(value.get("capture_id") or "")
                archive = root / f"{capture_id}.zip"
                if not _CAPTURE_ID.fullmatch(capture_id) or not archive.is_file() or archive.is_symlink():
                    continue
                value["archive_size_bytes"] = archive.stat().st_size
                result.append(value)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
        return sorted(result, key=lambda item: str(item.get("ended_at") or item.get("started_at") or ""), reverse=True)

    def usage(self, site_name: str) -> dict[str, object]:
        root = self.root(site_name)
        total = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink()) if root.is_dir() else 0
        batches = len(self.list(site_name))
        disk = shutil.disk_usage(root if root.exists() else root.parent)
        return {"site_id": site_name, "batches": batches, "bytes": total, "free_bytes": disk.free}

    def delete(self, site_name: str, capture_id: str) -> bool:
        if not _CAPTURE_ID.fullmatch(str(capture_id or "")):
            raise ValueError("采集批次标识无效")
        root = self.root(site_name)
        manifest = root / f"{capture_id}.manifest.json"
        archive = root / f"{capture_id}.zip"
        deleted = False
        for path in (archive, manifest):
            if path.exists() and path.is_file() and not path.is_symlink():
                path.unlink()
                deleted = True
        return deleted

    def clear(
        self,
        site_name: str,
        *,
        task_id: str = "",
        task_type: str = "",
        before: str = "",
    ) -> dict[str, int]:
        selected = self.list(site_name)
        deleted = 0
        bytes_deleted = 0
        for item in selected:
            if task_id and str(item.get("task_id") or "") != task_id:
                continue
            if task_type and str(item.get("task_type") or "") != task_type:
                continue
            if before and str(item.get("ended_at") or "") >= before:
                continue
            size = int(item.get("archive_size_bytes") or 0)
            if self.delete(site_name, str(item.get("capture_id") or "")):
                deleted += 1
                bytes_deleted += size
        return {"deleted": deleted, "bytes_deleted": bytes_deleted}

    def cleanup(self, *, site_name: str, dry_run: bool, config: Mapping[str, object] | None = None) -> dict[str, int]:
        config = dict(config or self.settings())
        if not config.get("auto_cleanup"):
            return {"deleted": 0, "bytes_deleted": 0}
        batches = self.list(site_name)
        cutoff = None
        retention = config.get("retention_days")
        if retention is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=int(retention))
        selected: list[dict[str, object]] = []
        for item in batches:
            if cutoff is None:
                continue
            try:
                ended = datetime.fromisoformat(str(item.get("ended_at") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if ended < cutoff:
                selected.append(item)
        max_bytes = None if config.get("max_gb") is None else int(config.get("max_gb") or 1) * _GB
        if max_bytes is not None:
            current = self.usage(site_name)["bytes"]
            for item in reversed(batches):
                if current <= max_bytes:
                    break
                if item not in selected:
                    selected.append(item)
                    current -= int(item.get("archive_size_bytes") or 0)
        deleted = 0
        bytes_deleted = 0
        if not dry_run:
            for item in selected:
                size = int(item.get("archive_size_bytes") or 0)
                if self.delete(site_name, str(item.get("capture_id") or "")):
                    deleted += 1
                    bytes_deleted += size
        return {"deleted": deleted, "bytes_deleted": bytes_deleted}


__all__ = [
    "RAW_CAPTURE_AUTO_CLEANUP_KEY",
    "RAW_CAPTURE_COMPRESSION_KEY",
    "RAW_CAPTURE_ENABLED_KEY",
    "RAW_CAPTURE_MAX_GB_KEY",
    "RAW_CAPTURE_MIN_FREE_GB_KEY",
    "RAW_CAPTURE_RETENTION_DAYS_KEY",
    "RawCaptureError",
    "RawCaptureStore",
]
