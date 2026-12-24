from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping
from uuid import uuid4

from netconsole.core.build_metadata import current_build_metadata
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.paths import PathResolver
from netconsole.core.settings import SettingsStore
from netconsole.core.site_identity import validate_site_name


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
_MAX_VALIDATION_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
_UNKNOWN_LEASE_GRACE_SECONDS = 24 * 60 * 60
_AUTO_CLEANUP_INTERVAL_SECONDS = 3600
_MANIFEST_HEAD_BYTES = 64 * 1024
_MANIFEST_HEAD_FIELDS = re.compile(r'^  "(capture_id|started_at|ended_at)":\s*"([^"]*)"', re.MULTILINE)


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


def _redact_value(value: object) -> object:
    """Redact secrets in nested metadata before it becomes a durable artifact."""
    if isinstance(value, Mapping):
        return {
            str(key): "<REDACTED>" if re.search(r"password|passwd|passphrase|secret|private[-_ ]?key|token", str(key), re.I)
            else _redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        return _redact(value)
    return value


def _clean_output(value: str) -> str:
    return _ANSI.sub("", value)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _windows_process_identity(pid: int) -> tuple[str, int | None]:
    """Read a Windows process creation time without sending it a signal."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    get_exit_code = kernel32.GetExitCodeProcess
    get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_exit_code.restype = wintypes.BOOL
    get_times = kernel32.GetProcessTimes
    get_times.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    get_times.restype = wintypes.BOOL

    handle = open_process(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER: PID does not exist.
            return "missing", None
        return "unknown", None
    try:
        exit_code = wintypes.DWORD()
        if not get_exit_code(handle, ctypes.byref(exit_code)):
            return "unknown", None
        if exit_code.value != 259:  # STILL_ACTIVE
            return "exited", None
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not get_times(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return "unknown", None
        start_time = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
        return "running", start_time
    finally:
        close_handle(handle)


def _posix_process_identity(pid: int) -> tuple[str, int | None]:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "missing", None
    except PermissionError:
        return "unknown", None
    except OSError:
        return "unknown", None
    stat_path = Path(f"/proc/{int(pid)}/stat")
    try:
        raw = stat_path.read_text(encoding="utf-8")
        fields = raw[raw.rfind(")") + 2 :].split()
        return "running", int(fields[19])
    except (OSError, ValueError, IndexError):
        return "running", None


def _process_identity(pid: int) -> tuple[str, int | None]:
    if int(pid or 0) <= 0:
        return "missing", None
    if os.name == "nt":
        return _windows_process_identity(int(pid))
    return _posix_process_identity(int(pid))


def _lease_age_seconds(path: Path, created_at: object) -> float:
    try:
        if isinstance(created_at, str):
            created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())
    except ValueError:
        pass
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return _UNKNOWN_LEASE_GRACE_SECONDS + 1


def _result_value(result: object, name: str, default: object = None) -> object:
    if isinstance(result, Mapping):
        return result.get(name, default)
    return getattr(result, name, default)


def _command_record(result: object, sequence: int) -> dict[str, object]:
    metadata = result if isinstance(result, Mapping) else {}
    source = metadata.get("result", result) if isinstance(metadata, Mapping) else result
    raw = _redact(_result_value(source, "raw_output") or _result_value(source, "output") or "")
    cleaned = _clean_output(raw)
    record: dict[str, object] = {
        "sequence": sequence,
        "command": _redact(_result_value(source, "command", "")),
        "status": _safe_text(_result_value(source, "status", "")),
        "success": bool(_result_value(source, "success", False)),
        "selector": _safe_text(_result_value(source, "selector", "")),
        "raw_output": raw,
        "cleaned_output": cleaned,
        "prompt": next((line.strip() for line in reversed(cleaned.splitlines()) if line.strip().endswith((">", "#"))), ""),
        "paging": {"page_count": int(_result_value(source, "page_count", 0) or 0)},
        "started_at": _result_value(source, "started_at"),
        "ended_at": _result_value(source, "ended_at"),
        "duration_ms": int(_result_value(source, "duration_ms", 0) or 0),
        "output_size": int(_result_value(source, "output_size", len(raw.encode("utf-8"))) or 0),
        "error_message": _redact(_result_value(source, "error_message", "") or ""),
        "retry": bool(metadata.get("retry", False)) if isinstance(metadata, Mapping) else False,
        "capture_layer": "decoded_command_output",
    }
    if isinstance(metadata, Mapping):
        for key in ("site_id", "session_id", "execution_id", "execution_index", "attempt", "scope", "collector_device_uuid"):
            if key in metadata:
                record[key] = metadata[key]
        identity = metadata.get("ap_identity")
        if isinstance(identity, Mapping):
            record["ap_identity"] = {
                key: _safe_text(identity.get(key))
                for key in ("ap_uuid", "ap_name", "ap_mac", "ap_ip")
                if identity.get(key)
            }
    return record


def _command_integrity_index(
    records: list[dict[str, object]],
) -> dict[str, tuple[set[str], set[str], int]]:
    index: dict[str, tuple[set[str], set[str], int]] = {}
    for record in records:
        execution_id = _safe_text(record.get("execution_id"))
        if not execution_id:
            continue
        command = str(record.get("command") or "")
        if execution_id in index:
            captured, successful, count = index[execution_id]
        else:
            captured, successful, count = set(), set(), 0
        captured.add(command)
        if bool(record.get("success")) and str(record.get("cleaned_output") or ""):
            successful.add(command)
        index[execution_id] = captured, successful, count + 1
    return index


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

    def _lock_path(self) -> Path:
        return self.paths.runtime_root / "locks" / "raw-capture-global.lock"

    @contextmanager
    def _global_lock(self):
        with interprocess_file_lock(self._lock_path()):
            yield

    def _site_names(self, site_name: str = "") -> list[str]:
        names = {validate_site_name(site_name)} if site_name else set()
        sites_dir = self.paths.sites_dir
        if sites_dir.is_dir():
            for path in sites_dir.iterdir():
                if not path.is_dir() or path.is_symlink():
                    continue
                try:
                    names.add(validate_site_name(path.name))
                except ValueError:
                    continue
        return sorted(names)

    def _download_lease(self, site_name: str, capture_id: str, lease_id: str = "") -> Path:
        suffix = f".{lease_id}" if lease_id else ""
        return self.root(site_name) / f".{capture_id}.download{suffix}"

    def _download_leases(self, site_name: str, capture_id: str) -> list[Path]:
        root = self.root(site_name)
        return [
            path for path in root.glob(f".{capture_id}.download*")
            if path.is_file() and not path.is_symlink()
        ]

    def _usage_index_path(self) -> Path:
        return self.paths.runtime_cache_dir / "diagnostic" / "raw_capture_usage.json"

    def _cleanup_marker_path(self) -> Path:
        return self.paths.runtime_cache_dir / "diagnostic" / "raw_capture_last_cleanup"

    def _cleanup_due(self, *, used_bytes: int, estimated_bytes: int, max_bytes: int | None) -> bool:
        """Automatic cleanup runs at most hourly, or immediately under
        capacity pressure (where running it can change the write decision).
        Callers hold the global lock, so the marker check is race-free."""

        if max_bytes is not None and used_bytes + estimated_bytes > max_bytes:
            return True
        try:
            age = time.time() - self._cleanup_marker_path().stat().st_mtime
        except OSError:
            return True
        return age >= _AUTO_CLEANUP_INTERVAL_SECONDS

    def _mark_cleanup_done(self) -> None:
        try:
            path = self._cleanup_marker_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_now(), encoding="utf-8")
        except OSError:
            pass

    def _usage_signature(self) -> dict[str, str]:
        signature: dict[str, str] = {}
        for name in self._site_names():
            root = self.root(name)
            entries: list[str] = []
            if root.is_dir():
                for path in sorted(root.rglob("*")):
                    try:
                        if path.is_file() and not path.is_symlink():
                            stat = path.stat()
                            entries.append(f"{path.relative_to(root)}:{stat.st_size}:{stat.st_mtime_ns}")
                    except OSError:
                        entries.append(f"{path.relative_to(root)}:unavailable")
            signature[name] = hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()
        return signature

    def _write_usage_index(self, total: int) -> None:
        path = self._usage_index_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps({"version": 2, "bytes": max(0, int(total)), "sites": self._usage_signature()}),
            encoding="utf-8",
        )
        os.replace(temporary, path)

    def _rebuild_usage_index(self) -> int:
        total = 0
        for name in self._site_names():
            root = self.root(name)
            if root.is_dir():
                total += sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())
        self._write_usage_index(total)
        return total

    def _global_bytes(self) -> int:
        path = self._usage_index_path()
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if int(value.get("version")) == 2 and value.get("sites") == self._usage_signature():
                return max(0, int(value.get("bytes") or 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
        return self._rebuild_usage_index()

    def _has_active_download(self, site_name: str, capture_id: str) -> bool:
        active = False
        for lease in self._download_leases(site_name, capture_id):
            try:
                value = json.loads(lease.read_text(encoding="utf-8"))
                pid = int(value.get("pid") or 0)
                expected_start = value.get("process_start_time")
                expected_start = int(expected_start) if expected_start is not None else None
                state, actual_start = _process_identity(pid)
                if state in {"missing", "exited"}:
                    lease.unlink(missing_ok=True)
                    continue
                if expected_start is not None and actual_start is not None and expected_start != actual_start:
                    # The PID was reused by another process; never protect the archive for it.
                    lease.unlink(missing_ok=True)
                    continue
                if state == "unknown" and _lease_age_seconds(lease, value.get("created_at")) > _UNKNOWN_LEASE_GRACE_SECONDS:
                    # Permission/API failures are protected briefly, then recoverable by cleanup.
                    lease.unlink(missing_ok=True)
                    continue
                active = True
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                # Keep a damaged lease temporarily; its mtime gives cleanup a recovery point.
                if _lease_age_seconds(lease, None) <= _UNKNOWN_LEASE_GRACE_SECONDS:
                    active = True
                else:
                    lease.unlink(missing_ok=True)
        return active

    def settings(self) -> dict[str, object]:
        store = SettingsStore(self.paths)
        return {
            "enabled": bool(store.get_value(RAW_CAPTURE_ENABLED_KEY, True)),
            "retention_days": _optional_positive_int(store.get_value(RAW_CAPTURE_RETENTION_DAYS_KEY, 30), 30),
            "max_gb": _optional_positive_int(store.get_value(RAW_CAPTURE_MAX_GB_KEY, 50), 50),
            "min_free_gb": _positive_int(store.get_value(RAW_CAPTURE_MIN_FREE_GB_KEY, 20), 20),
            "compression": bool(store.get_value(RAW_CAPTURE_COMPRESSION_KEY, True)),
            "auto_cleanup": bool(store.get_value(RAW_CAPTURE_AUTO_CLEANUP_KEY, True)),
        }

    def _disk_usage(self, path: Path):
        return shutil.disk_usage(path)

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
        capture_id = uuid4().hex
        started_at = _now()
        records = [_command_record(result, index) for index, result in enumerate(command_results, start=1)]
        status_text = _safe_text(status).upper() or "PARTIAL"
        raw_context = dict(context or {})
        expected_commands = [str(item) for item in raw_context.get("expected_commands", []) if str(item)]
        actual_commands = {str(item.get("command") or "") for item in records}
        per_ap_integrity: list[dict[str, object]] = []
        integrity_index = None
        for expected in raw_context.get("expected_ap_commands", []) or []:
            if not isinstance(expected, Mapping):
                continue
            execution_id = _safe_text(expected.get("execution_id"))
            expected_ap_commands = [str(item) for item in expected.get("expected_commands", []) if str(item)]
            if execution_id and integrity_index is None:
                integrity_index = _command_integrity_index(records)
            scoped = integrity_index.get(execution_id) if integrity_index is not None else None
            scoped_commands, successful_commands, record_count = scoped if scoped is not None else (set(), set(), 0)
            missing_commands = [item for item in expected_ap_commands if item not in scoped_commands]
            failed_commands = [item for item in expected_ap_commands if item in scoped_commands and item not in successful_commands]
            identity = expected.get("ap_identity")
            identity_values = _redact_value(identity) if isinstance(identity, Mapping) else {}
            per_ap_integrity.append({
                "execution_id": execution_id,
                "ap_identity": identity_values,
                "expected_commands": expected_ap_commands,
                "captured_commands": sorted(scoped_commands),
                "missing_commands": missing_commands,
                "failed_commands": failed_commands,
                "record_count": record_count,
                "integrity_status": "COMPLETE" if not missing_commands and not failed_commands else "PARTIAL",
            })
        integrity_reason = ""
        if status_text != "SUCCESS":
            integrity = "PARTIAL"
            integrity_reason = "business_status_not_success"
        elif expected_commands and any(command not in actual_commands for command in expected_commands):
            integrity = "PARTIAL"
            integrity_reason = "expected_commands_missing"
        elif not records:
            integrity = "PARTIAL"
            integrity_reason = "command_records_missing"
        elif any(bool(item.get("success")) and not str(item.get("cleaned_output") or "") for item in records):
            integrity = "PARTIAL"
            integrity_reason = "command_output_missing"
        else:
            integrity = "COMPLETE"
        if any(item["integrity_status"] != "COMPLETE" for item in per_ap_integrity):
            integrity = "PARTIAL"
            integrity_reason = "ap_command_capture_incomplete"
        if raw_context.get("expected_device_uuid") and _safe_text(_result_value(device, "device_uuid", "")) != _safe_text(raw_context["expected_device_uuid"]):
            integrity = "PARTIAL"
            integrity_reason = "device_identity_mismatch"
        metadata = current_build_metadata(self.paths.app_root)
        device_values = {
            "device_uuid": _safe_text(_result_value(device, "device_uuid", "")),
            "device_name": _safe_text(_result_value(device, "name", "")),
            "model": _safe_text(_result_value(device, "model", "") or _result_value(device, "device_model", "")),
            "system_version": _safe_text(_result_value(device, "system_version", "")),
        }
        with io.BytesIO() as encoded:
            for record in records:
                encoded.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                encoded.write(b"\n")
            content = encoded.getvalue()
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
            "integrity_reason": integrity_reason,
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
            "limitations": ["底层命令层当前提供的是解码后的完整回显，不保证原始网卡字节级抓包。"],
            # Bulky projections stay after the light identity fields so
            # cleanup decisions can read the manifest head only (N08).
            "per_ap_integrity": per_ap_integrity,
            "context": _redact_value(raw_context),
            "parsed_result_summary": _redact_value([dict(item) for item in (parsed_summary or [])]),
        }
        root = self.root(site_name)
        archive_tmp = root / f".{capture_id}.zip.tmp"
        archive_path = root / f"{capture_id}.zip"
        sidecar_path = root / f"{capture_id}.manifest.json"
        estimated_bytes = len(content) + len(json.dumps(manifest, ensure_ascii=False).encode("utf-8")) + 8192
        try:
            with self._global_lock():
                minimum_free = int(config["min_free_gb"] or 20) * _GB
                max_bytes = None if config["max_gb"] is None else int(config["max_gb"] or 1) * _GB
                used_bytes = self._global_bytes()
                if config.get("auto_cleanup"):
                    # Full cleanup (retention + quota) is deferred: it parses
                    # every historical manifest, so per-batch runs made save
                    # latency grow with archive count. It still runs at most
                    # hourly, and immediately when capacity pressure could
                    # change the outcome; tmp crash leftovers are swept now.
                    if self._cleanup_due(
                        used_bytes=used_bytes,
                        estimated_bytes=estimated_bytes,
                        max_bytes=max_bytes,
                    ):
                        cleaned = self.cleanup(
                            site_name=site_name,
                            dry_run=False,
                            config=config,
                            _known_global_bytes=used_bytes,
                        )
                        if int(cleaned.get("bytes_deleted") or 0):
                            used_bytes = self._global_bytes()
                    elif self._sweep_tmp_orphans(site_name):
                        used_bytes = self._rebuild_usage_index()
                disk = self._disk_usage(self.paths.data_root)
                if disk.free < minimum_free:
                    return {"stored": False, "reason": "minimum_free_space", "free_bytes": disk.free}
                if disk.free < minimum_free + estimated_bytes:
                    return {"stored": False, "reason": "minimum_free_space_after_write", "free_bytes": disk.free, "estimated_bytes": estimated_bytes}
                if max_bytes is not None and used_bytes + estimated_bytes > max_bytes:
                    return {"stored": False, "reason": "capacity_limit", "used_bytes": used_bytes, "estimated_bytes": estimated_bytes, "max_bytes": max_bytes}
                root.mkdir(parents=True, exist_ok=True)
                compression = zipfile.ZIP_DEFLATED if config["compression"] else zipfile.ZIP_STORED
                with zipfile.ZipFile(archive_tmp, "w", compression=compression) as archive:
                    archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                    archive.writestr("commands.jsonl", content)
                archive_tmp.replace(archive_path)
                manifest["archive_size_bytes"] = archive_path.stat().st_size
                manifest["archive_sha256"] = _sha256_file(archive_path)
                if self._disk_usage(self.paths.data_root).free < minimum_free:
                    archive_path.unlink(missing_ok=True)
                    return {"stored": False, "reason": "minimum_free_space_after_write"}
                sidecar_tmp = sidecar_path.with_suffix(".manifest.json.tmp")
                sidecar_tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(sidecar_tmp, sidecar_path)
                actual_used = used_bytes + archive_path.stat().st_size + sidecar_path.stat().st_size
                self._write_usage_index(actual_used)
                if self._disk_usage(self.paths.data_root).free < minimum_free:
                    archive_path.unlink(missing_ok=True)
                    sidecar_path.unlink(missing_ok=True)
                    self._write_usage_index(used_bytes)
                    return {"stored": False, "reason": "minimum_free_space_after_write"}
                if max_bytes is not None and actual_used > max_bytes:
                    archive_path.unlink(missing_ok=True)
                    sidecar_path.unlink(missing_ok=True)
                    self._write_usage_index(used_bytes)
                    return {"stored": False, "reason": "capacity_limit_post_write", "used_bytes": actual_used, "max_bytes": max_bytes}
        except OSError as exc:
            try:
                # Reconcile only after reacquiring the same global lock.  A
                # concurrent writer may have published a valid archive while
                # this failed write was unwinding.
                with self._global_lock():
                    archive_tmp.unlink(missing_ok=True)
                    archive_path.unlink(missing_ok=True)
                    sidecar_path.unlink(missing_ok=True)
                    sidecar_path.with_suffix(".manifest.json.tmp").unlink(missing_ok=True)
                    self._rebuild_usage_index()
            except OSError:
                pass
            raise RawCaptureError(f"原始采集归档写入失败：{exc}") from exc
        return {"stored": True, **manifest, "archive_path": str(archive_path)}

    def _validated_list(self, site_name: str, capture_id_filter: str = "") -> list[dict[str, object]]:
        root = self.root(site_name)
        if not root.is_dir():
            return []
        result: list[dict[str, object]] = []
        for path in root.glob("*.manifest.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                capture_id = str(value.get("capture_id") or "")
                archive = root / f"{capture_id}.zip"
                if capture_id_filter and capture_id != capture_id_filter:
                    continue
                if not _CAPTURE_ID.fullmatch(capture_id) or not archive.is_file() or archive.is_symlink():
                    continue
                schema_version = int(value.get("schema_version") or 0)
                if schema_version not in (0, RAW_CAPTURE_SCHEMA_VERSION):
                    continue
                with zipfile.ZipFile(archive) as package:
                    infos = package.infolist()
                    names = [info.filename for info in infos]
                    if (
                        len(names) != len(set(names))
                        or set(names) != {"manifest.json", "commands.jsonl"}
                        or sum(info.file_size for info in infos) > _MAX_VALIDATION_UNCOMPRESSED_BYTES
                        or package.testzip() is not None
                    ):
                        continue
                    embedded = json.loads(package.read("manifest.json"))
                    content_digest = hashlib.sha256()
                    command_records: list[dict[str, object]] = []
                    with package.open("commands.jsonl", "r") as command_stream:
                        for line in command_stream:
                            content_digest.update(line)
                            if line.strip():
                                record = json.loads(line.decode("utf-8"))
                                if not isinstance(record, dict):
                                    raise ValueError("命令记录格式无效")
                                command_records.append(record)
                if not isinstance(embedded, dict) or embedded.get("capture_id") != capture_id:
                    continue
                command_count = value.get("command_count")
                if schema_version == RAW_CAPTURE_SCHEMA_VERSION:
                    if command_count is None or int(command_count) != len(command_records):
                        continue
                    if [item.get("sequence") for item in command_records] != list(range(1, len(command_records) + 1)):
                        continue
                    site_id = str(value.get("site_id") or "")
                    session_id = str(value.get("session_id") or "")
                    if (
                        embedded.get("site_id") != value.get("site_id")
                        or embedded.get("session_id") != value.get("session_id")
                        or embedded.get("command_count") != value.get("command_count")
                        or embedded.get("content_sha256") != value.get("content_sha256")
                    ):
                        continue
                    if any(
                        (item.get("site_id") and str(item.get("site_id")) != site_id)
                        or (item.get("session_id") and str(item.get("session_id")) != session_id)
                        for item in command_records
                    ):
                        continue
                if schema_version == RAW_CAPTURE_SCHEMA_VERSION and str(value.get("content_sha256") or "") != content_digest.hexdigest():
                    continue
                expected_archive_hash = str(value.get("archive_sha256") or "")
                if expected_archive_hash and expected_archive_hash != _sha256_file(archive):
                    continue
                value["archive_size_bytes"] = archive.stat().st_size
                value["integrity_verified"] = True
                value["validation_status"] = "VALIDATED"
                result.append(value)
            except (OSError, ValueError, TypeError, json.JSONDecodeError, zipfile.BadZipFile, KeyError):
                continue
        return sorted(result, key=lambda item: str(item.get("ended_at") or item.get("started_at") or ""), reverse=True)

    def list(self, site_name: str, *, validate: bool = False) -> list[dict[str, object]]:
        if validate:
            return self._validated_list(site_name)
        root = self.root(site_name)
        if not root.is_dir():
            return []
        result: list[dict[str, object]] = []
        for path in root.glob("*.manifest.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                capture_id = str(value.get("capture_id") or "")
                archive = root / f"{capture_id}.zip"
                schema_version = int(value.get("schema_version") or 0)
                if not _CAPTURE_ID.fullmatch(capture_id) or schema_version not in (0, RAW_CAPTURE_SCHEMA_VERSION):
                    continue
                if not archive.is_file() or archive.is_symlink():
                    continue
                value["archive_size_bytes"] = archive.stat().st_size
                value["integrity_verified"] = False
                value["validation_status"] = "NOT_VALIDATED"
                result.append(value)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
        return sorted(result, key=lambda item: str(item.get("ended_at") or item.get("started_at") or ""), reverse=True)

    def validate_capture(self, site_name: str, capture_id: str) -> dict[str, object]:
        return next(
            (item for item in self._validated_list(site_name, capture_id) if str(item.get("capture_id") or "") == capture_id),
            {},
        )

    def _manifest_head_item(self, path: Path, archive: Path) -> dict[str, object] | None:
        """Light cleanup item from the manifest head (identity fields only).

        New-layout manifests keep capture_id/started_at/ended_at within the
        first bytes; anything else (legacy layout, renamed files, unreadable
        heads) returns None and the caller falls back to a full parse, which
        preserves the previous selection semantics exactly.
        """

        capture_id = path.name.removesuffix(".manifest.json")
        if not _CAPTURE_ID.fullmatch(capture_id) or not archive.is_file() or archive.is_symlink():
            return None
        try:
            with path.open("rb") as stream:
                head = stream.read(_MANIFEST_HEAD_BYTES).decode("utf-8")
            archive_size = archive.stat().st_size
        except (OSError, UnicodeDecodeError):
            return None
        fields = {name: value for name, value in _MANIFEST_HEAD_FIELDS.findall(head)}
        ended_at = fields.get("ended_at") or ""
        if fields.get("capture_id") != capture_id or not ended_at:
            return None
        return {
            "capture_id": capture_id,
            "started_at": fields.get("started_at", ""),
            "ended_at": ended_at,
            "archive_size_bytes": archive_size,
        }

    def _cleanup_items(self, site_name: str) -> list[dict[str, object]]:
        root = self.root(site_name)
        if not root.is_dir():
            return []
        result: list[dict[str, object]] = []
        for path in root.glob("*.manifest.json"):
            light = self._manifest_head_item(path, root / f"{path.name.removesuffix('.manifest.json')}.zip")
            if light is not None:
                result.append(light)
                continue
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                capture_id = str(value.get("capture_id") or "")
                archive = root / f"{capture_id}.zip"
                if _CAPTURE_ID.fullmatch(capture_id) and archive.is_file() and not archive.is_symlink():
                    value["archive_size_bytes"] = archive.stat().st_size
                    result.append(value)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
        return sorted(result, key=lambda item: str(item.get("ended_at") or item.get("started_at") or ""), reverse=True)

    def usage(self, site_name: str) -> dict[str, object]:
        root = self.root(site_name)
        total = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink()) if root.is_dir() else 0
        batches = len(self._cleanup_items(site_name))
        disk = self._disk_usage(root if root.exists() else self.paths.data_root)
        return {"site_id": site_name, "batches": batches, "bytes": total, "global_bytes": self._global_bytes(), "free_bytes": disk.free}

    def begin_download(self, site_name: str, capture_id: str) -> tuple[Path, str]:
        if not _CAPTURE_ID.fullmatch(str(capture_id or "")):
            raise ValueError("采集批次标识无效")
        with self._global_lock():
            if not self.validate_capture(site_name, capture_id):
                raise FileNotFoundError(capture_id)
            root = self.root(site_name)
            lease_id = uuid4().hex
            lease = self._download_lease(site_name, capture_id, lease_id)
            process_status, process_start_time = _process_identity(os.getpid())
            lease.write_text(
                json.dumps({
                    "pid": os.getpid(),
                    "process_start_time": process_start_time,
                    "process_status": process_status,
                    "created_at": _now(),
                }),
                encoding="utf-8",
            )
            return root / f"{capture_id}.zip", lease_id

    def end_download(self, site_name: str, capture_id: str, lease_id: str | None = None) -> None:
        try:
            if lease_id:
                self._download_lease(site_name, capture_id, lease_id).unlink(missing_ok=True)
            else:
                for lease in self._download_leases(site_name, capture_id):
                    lease.unlink(missing_ok=True)
        except OSError:
            pass

    def _delete_locked(self, site_name: str, capture_id: str) -> tuple[bool, int]:
        """Delete one batch's files. Caller holds the global lock and owns
        usage-index updates, so batch callers (cleanup) avoid rescanning the
        whole store per deleted item."""

        if not _CAPTURE_ID.fullmatch(str(capture_id or "")):
            raise ValueError("采集批次标识无效")
        if self._has_active_download(site_name, capture_id):
            raise RawCaptureError("原始采集归档正在下载，暂不能删除")
        root = self.root(site_name)
        deleted = False
        removed_bytes = 0
        for path in (root / f"{capture_id}.zip", root / f"{capture_id}.manifest.json"):
            if path.exists() and path.is_file() and not path.is_symlink():
                removed_bytes += path.stat().st_size
                path.unlink()
                deleted = True
        return deleted, removed_bytes

    def delete(self, site_name: str, capture_id: str) -> bool:
        if not _CAPTURE_ID.fullmatch(str(capture_id or "")):
            raise ValueError("采集批次标识无效")
        with self._global_lock():
            before_bytes = self._global_bytes()
            deleted, removed_bytes = self._delete_locked(site_name, capture_id)
            if removed_bytes:
                self._write_usage_index(before_bytes - removed_bytes)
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

    def _sweep_tmp_orphans(self, site_name: str) -> int:
        """Remove crash-leftover temp writes for one site; returns bytes freed."""

        root = self.root(site_name)
        if not root.is_dir():
            return 0
        orphan_bytes = 0
        for pattern in (".*.zip.tmp", "*.manifest.json.tmp"):
            for orphan in root.glob(pattern):
                try:
                    if orphan.is_file() and not orphan.is_symlink():
                        orphan_bytes += orphan.stat().st_size
                        orphan.unlink()
                except OSError:
                    continue
        return orphan_bytes

    def cleanup(
        self,
        *,
        site_name: str,
        dry_run: bool,
        config: Mapping[str, object] | None = None,
        _known_global_bytes: int | None = None,
    ) -> dict[str, int]:
        config = dict(config or self.settings())
        if not config.get("auto_cleanup"):
            return {"deleted": 0, "bytes_deleted": 0}
        orphan_bytes = 0
        if not dry_run:
            for name in self._site_names(site_name):
                root = self.root(name)
                orphan_bytes += self._sweep_tmp_orphans(name)
                archives = {path.stem: path for path in root.glob("*.zip") if path.is_file() and not path.is_symlink()}
                manifests = {
                    path.name.removesuffix(".manifest.json"): path
                    for path in root.glob("*.manifest.json")
                    if path.is_file() and not path.is_symlink()
                }
                for capture_id, orphan in [
                    *[(capture_id, path) for capture_id, path in archives.items() if capture_id not in manifests],
                    *[(capture_id, path) for capture_id, path in manifests.items() if capture_id not in archives],
                ]:
                    if not _CAPTURE_ID.fullmatch(capture_id):
                        continue
                    try:
                        orphan_bytes += orphan.stat().st_size
                        orphan.unlink()
                    except OSError:
                        continue
            if orphan_bytes:
                self._rebuild_usage_index()
        batches: list[tuple[str, dict[str, object]]] = [
            (name, item)
            for name in self._site_names(site_name)
            for item in self._cleanup_items(name)
        ]
        cutoff = None
        retention = config.get("retention_days")
        if retention is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=int(retention))
        selected: list[tuple[str, dict[str, object]]] = []
        for owner, item in batches:
            if cutoff is None:
                continue
            try:
                ended = datetime.fromisoformat(str(item.get("ended_at") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if ended < cutoff and not self._has_active_download(owner, str(item.get("capture_id") or "")):
                selected.append((owner, item))
        max_bytes = None if config.get("max_gb") is None else int(config.get("max_gb") or 1) * _GB
        if max_bytes is not None:
            # A caller that already measured usage under the same lock hands
            # it over; orphan_bytes were swept after that measurement.
            current = max(0, _known_global_bytes - orphan_bytes) if _known_global_bytes is not None else self._global_bytes()
            for owner, item in reversed(batches):
                if current <= max_bytes:
                    break
                if not self._has_active_download(owner, str(item.get("capture_id") or "")) and (owner, item) not in selected:
                    selected.append((owner, item))
                    current -= int(item.get("archive_size_bytes") or 0)
        deleted = 0
        bytes_deleted = orphan_bytes
        if not dry_run:
            if selected:
                with self._global_lock():
                    for owner, item in selected:
                        size = int(item.get("archive_size_bytes") or 0)
                        was_deleted, _removed = self._delete_locked(owner, str(item.get("capture_id") or ""))
                        if was_deleted:
                            deleted += 1
                            bytes_deleted += size
                # One rebuild replaces the per-item index rescans delete() did.
                self._rebuild_usage_index()
            self._mark_cleanup_done()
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
