from __future__ import annotations

import logging
import math

from netconsole.core.optical_rx_threshold import OPTICAL_BUSINESS_RX_MIN_DBM, OPTICAL_RX_THRESHOLD_KEY

import hashlib
import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from netconsole.core.atomic_file import atomic_write_bytes, locked_file
from netconsole.core.paths import PathResolver


TASK_EVENT_RETENTION_DAYS_OPTIONS = (3, 7, 14, 30)
DEFAULT_TASK_EVENT_RETENTION_DAYS = 7
TRACKSIDE_AP_CONCURRENCY_OPTIONS = (10, 20, 50, 100, 200, 500)
DEFAULT_TRACKSIDE_AP_CONCURRENCY = 20


def normalize_trackside_ap_concurrency(value: object) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TRACKSIDE_AP_CONCURRENCY
    return normalized if normalized in TRACKSIDE_AP_CONCURRENCY_OPTIONS else DEFAULT_TRACKSIDE_AP_CONCURRENCY


def normalize_task_event_retention_days(value: object) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TASK_EVENT_RETENTION_DAYS
    return normalized if normalized in TASK_EVENT_RETENTION_DAYS_OPTIONS else DEFAULT_TASK_EVENT_RETENTION_DAYS


DEFAULT_SETTINGS = {
    "theme": "dark",
    "language": "zh_CN",
    "theme_color": "#0078D4",
    "mica_enabled": False,
    "compact_table": False,
    "default_concurrency": 10,
    "command_timeout": 30,
    "log_retention_days": 30,
    OPTICAL_RX_THRESHOLD_KEY: OPTICAL_BUSINESS_RX_MIN_DBM,
    "task_event_retention_days": DEFAULT_TASK_EVENT_RETENTION_DAYS,
    "last_task_event_cleanup_at": "",
    "raw_echo_log": True,
    "diagnostic/raw_capture_enabled": True,
    "diagnostic/raw_capture_retention_days": 30,
    "diagnostic/raw_capture_max_gb": 50,
    "diagnostic/raw_capture_min_free_gb": 20,
    "diagnostic/raw_capture_compression": True,
    "diagnostic/raw_capture_auto_cleanup": True,
    "download_dir": "",
    "backup_dir": "",
    "report_dir": "",
    "network_tools/iperf_path": "",
    "online_mr.fping_path": "",
    "network_components/iperf3_mode": "",
    "network_components/fping_mode": "",
    "external_tools/ipop_path": "",
    "last_export_path": "",
    "file_transfer_max_concurrency": 1,
    "trackside_ap/max_device_concurrency": DEFAULT_TRACKSIDE_AP_CONCURRENCY,
    "trackside_ap/max_switch_concurrency": DEFAULT_TRACKSIDE_AP_CONCURRENCY,
    "trackside_ap/max_fit_ap_concurrency": DEFAULT_TRACKSIDE_AP_CONCURRENCY,
    "trackside_ap/connection_timeout_seconds": 10,
    "trackside_ap/command_timeout_seconds": 20,
    "trackside_ap/adaptive_concurrency_enabled": True,
    "trackside_ap/adaptive_retry_enabled": True,
    "trackside_ap/retry_count": 2,
    "trackside_ap/retry_concurrency_floor": 16,
    "trackside_ap/retry_concurrency_ratio": 0.5,
    "external_terminal/type": "securecrt",
    "external_terminal/securecrt_path": "",
    "external_terminal/xshell_path": "",
    "external_terminal/putty_path": "",
    "external_terminal/openssh_path": "",
    "external_terminal/winscp_path": "",
    "external_terminal/pass_password": False,
    "external_terminal/securecrt_sessions_root": "",
    "external_terminal/securecrt_template_ini": "",
    "external_terminal/default_ssh_port": 22,
    "external_terminal/default_telnet_port": 23,
    "external_terminal/crt_encoding": "UTF-8",
    "app/close_behavior": "ask",
    "app/tray_notice_shown": False,
    "app/startup_mode": "fast_start",
}
VALID_THEMES = {"light", "dark", "auto"}
VALID_LANGUAGES = {"zh_CN", "en_US"}
VALID_CLOSE_BEHAVIORS = {"ask", "minimize_to_tray", "exit"}
VALID_STARTUP_MODES = {"preload_all", "fast_start"}
VALID_EXTERNAL_TERMINAL_TYPES = {"putty", "securecrt", "xshell", "openssh"}
_MISSING_VERSION = "missing"


class SettingsError(RuntimeError):
    pass


class SettingsFileInvalidError(SettingsError):
    pass


class SettingsConflictError(SettingsError):
    pass


def _version(raw: bytes | None) -> str:
    return _MISSING_VERSION if raw is None else hashlib.sha256(raw).hexdigest()


def _read_settings_file(path: Path) -> tuple[dict[str, object], bytes | None, str]:
    if not path.exists():
        return {}, None, _MISSING_VERSION
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SettingsFileInvalidError(f"设置文件不可读：{exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SettingsFileInvalidError("设置文件已损坏，已保留原文件并拒绝覆盖") from exc
    if not isinstance(data, dict):
        raise SettingsFileInvalidError("设置文件根节点必须是 JSON object，已保留原文件并拒绝覆盖")
    return data, raw, _version(raw)


def normalize_optical_rx_threshold(value: object) -> float:
    if type(value) in (int, float):
        try:
            result = float(value)
            if math.isfinite(result):
                return result
        except OverflowError:
            pass
    logging.getLogger(__name__).warning("Invalid optical Rx alarm threshold; using default")
    return OPTICAL_BUSINESS_RX_MIN_DBM


def read_optical_rx_threshold(paths: PathResolver) -> float:
    return _read_optical_rx_threshold(paths.settings_path)


def read_optical_rx_threshold_snapshot(
    paths: PathResolver, *, strict: bool = False,
) -> tuple[float | None, str | None]:
    """Read one strict threshold/version pair without changing Settings.

    The ordinary SettingsStore intentionally supplies defaults for normal UI
    settings. A business classification snapshot needs stronger provenance,
    so a missing file, missing threshold, unreadable file, or invalid value
    returns no threshold and cannot support an abnormal conclusion.
    The settings editor uses strict mode to report an unreadable file.
    """
    try:
        values, raw, version = _read_settings_file(_checked_optical_settings_path(paths))
    except (SettingsFileInvalidError, OSError):
        if strict:
            raise
        return None, None
    return _finite_optical_threshold(values.get(OPTICAL_RX_THRESHOLD_KEY)), version if raw is not None else None


def _finite_optical_threshold(value: object) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        threshold = float(value)
    except OverflowError:
        return None
    return threshold if math.isfinite(threshold) else None


def _checked_optical_settings_path(paths: PathResolver, *, write: bool = False) -> Path:
    path = paths.settings_path
    targets = [(path.parent, True), (path, False)]
    if write:
        targets.append((path.with_name(f".{path.name}.lock"), False))
    for target, directory in targets:
        try:
            info = target.lstat()
        except FileNotFoundError:
            continue
        plain = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        if not plain or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise SettingsFileInvalidError("光衰设置路径必须为普通目录和文件")
    return path


def save_optical_rx_threshold(
    paths: PathResolver, value: object, expected_version: str | None,
) -> tuple[float, str]:
    threshold = _finite_optical_threshold(value)
    if threshold is None:
        raise ValueError("光衰告警阈值必须为有限数值")
    path = _checked_optical_settings_path(paths, write=True)
    with locked_file(path):
        values, raw, current_version = _read_settings_file(_checked_optical_settings_path(paths, write=True))
        if expected_version != (current_version if raw is not None else None):
            raise SettingsConflictError("光衰设置已变更，请重新加载后保存")
        if _finite_optical_threshold(values.get(OPTICAL_RX_THRESHOLD_KEY)) == threshold:
            return threshold, current_version
        values[OPTICAL_RX_THRESHOLD_KEY] = threshold
        return threshold, _version(_atomic_write_json(path, values))


def site_database_optical_rx_threshold(path: Path) -> float:
    # Standalone databases have no system settings authority.
    db_dir = path.parent
    sites_dir = db_dir.parent.parent
    if db_dir.name != "db" or sites_dir.name != "sites":
        return OPTICAL_BUSINESS_RX_MIN_DBM
    paths = PathResolver(data_root=sites_dir.parent)
    if path.resolve() != paths.site_db_path(db_dir.parent.name):
        return OPTICAL_BUSINESS_RX_MIN_DBM
    return read_optical_rx_threshold(paths)


def _read_optical_rx_threshold(path: Path) -> float:
    try:
        values, _, _ = _read_settings_file(path)
    except (SettingsFileInvalidError, OSError):
        logging.getLogger(__name__).exception("Cannot read optical Rx alarm threshold; using default")
        return OPTICAL_BUSINESS_RX_MIN_DBM
    return normalize_optical_rx_threshold(values.get(OPTICAL_RX_THRESHOLD_KEY, OPTICAL_BUSINESS_RX_MIN_DBM))


def _atomic_write_json(path: Path, values: Mapping[str, object]) -> bytes:
    payload = json.dumps(values, ensure_ascii=False, indent=2).encode("utf-8")
    atomic_write_bytes(path, payload, replace=os.replace)
    return payload


def normalize_external_terminal_type(value: object) -> str:
    normalized = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    mapping = {
        "putty": "putty",
        "securecrt": "securecrt",
        "secure_crt": "securecrt",
        "xshell": "xshell",
        "openssh": "openssh",
        "windows_terminal": "securecrt",
        "windowsterminal": "securecrt",
        "custom": "securecrt",
        "自定义": "securecrt",
    }
    return mapping.get(normalized, "securecrt")


@dataclass
class SettingsStore:
    paths: PathResolver
    values: dict[str, object] = field(default_factory=dict)
    _baseline: dict[str, object] = field(init=False, default_factory=dict, repr=False)
    _dirty_keys: set[str] = field(init=False, default_factory=set, repr=False)
    _version: str = field(init=False, default=_MISSING_VERSION, repr=False)

    def __post_init__(self) -> None:
        persisted, _raw, self._version = _read_settings_file(self.path)
        self.values = {**DEFAULT_SETTINGS, **persisted}
        self._baseline = dict(self.values)
        changed = False
        if self.theme not in VALID_THEMES:
            self.values["theme"] = DEFAULT_SETTINGS["theme"]
            changed = True
        normalized_language = self.language
        if self.values.get("language") != normalized_language:
            self.values["language"] = normalized_language
            changed = True
        if self.values.get("app/startup_mode") == "preload_all":
            self.values["app/startup_mode"] = DEFAULT_SETTINGS["app/startup_mode"]
            changed = True
        terminal_type = normalize_external_terminal_type(self.values.get("external_terminal/type"))
        if self.values.get("external_terminal/type") != terminal_type:
            self.values["external_terminal/type"] = terminal_type
            changed = True
        for key in (
            "trackside_ap/max_device_concurrency",
            "trackside_ap/max_switch_concurrency",
            "trackside_ap/max_fit_ap_concurrency",
        ):
            normalized_concurrency = normalize_trackside_ap_concurrency(self.values.get(key))
            if self.values.get(key) != normalized_concurrency:
                self.values[key] = normalized_concurrency
                changed = True
        if changed and self.path.exists():
            self._dirty_keys.update(
                key for key, value in self.values.items() if self._baseline.get(key) != value
            )
            self.save()

    @property
    def path(self) -> Path:
        return self.paths.settings_path

    @property
    def version(self) -> str:
        return self._version

    @property
    def dirty_keys(self) -> frozenset[str]:
        return frozenset(self._dirty_keys)

    @property
    def theme(self) -> str:
        return str(self.values.get("theme") or DEFAULT_SETTINGS["theme"])

    def set_theme(self, theme: str) -> None:
        if theme not in VALID_THEMES:
            raise ValueError(f"unsupported theme: {theme}")
        self._set_and_save("theme", theme)

    @property
    def language(self) -> str:
        language = str(self.values.get("language") or DEFAULT_SETTINGS["language"])
        if language == "zh":
            return "zh_CN"
        if language == "en":
            return "en_US"
        return language if language in VALID_LANGUAGES else str(DEFAULT_SETTINGS["language"])

    def set_language(self, language: str) -> None:
        if language == "zh":
            language = "zh_CN"
        elif language == "en":
            language = "en_US"
        if language not in VALID_LANGUAGES:
            raise ValueError(f"unsupported language: {language}")
        self._set_and_save("language", language)

    @property
    def theme_color(self) -> str:
        value = str(self.values.get("theme_color") or DEFAULT_SETTINGS["theme_color"])
        return value if value.startswith("#") and len(value) == 7 else str(DEFAULT_SETTINGS["theme_color"])

    def set_theme_color(self, color: str) -> None:
        value = color if str(color).startswith("#") else DEFAULT_SETTINGS["theme_color"]
        self._set_and_save("theme_color", value)

    @property
    def mica_enabled(self) -> bool:
        return bool(self.values.get("mica_enabled"))

    def set_mica_enabled(self, enabled: bool) -> None:
        self._set_and_save("mica_enabled", bool(enabled))

    @property
    def compact_table(self) -> bool:
        return bool(self.values.get("compact_table"))

    def set_compact_table(self, enabled: bool) -> None:
        self._set_and_save("compact_table", bool(enabled))

    def int_value(self, key: str, default: int, minimum: int = 1, maximum: int = 99999) -> int:
        try:
            return max(minimum, min(maximum, int(self.values.get(key, default))))
        except (TypeError, ValueError):
            return default

    def set_int_value(self, key: str, value: int, minimum: int = 1, maximum: int = 99999) -> None:
        self._set_and_save(key, max(minimum, min(maximum, int(value))))

    @property
    def task_event_retention_days(self) -> int:
        return normalize_task_event_retention_days(self.values.get("task_event_retention_days"))

    def set_task_event_retention_days(self, value: int) -> None:
        normalized = normalize_task_event_retention_days(value)
        if normalized != int(value):
            raise ValueError(f"unsupported task event retention days: {value}")
        self._set_and_save("task_event_retention_days", normalized)

    @property
    def last_export_path(self) -> str:
        return str(self.values.get("last_export_path") or "")

    @property
    def file_transfer_max_concurrency(self) -> int:
        try:
            return max(1, int(self.values.get("file_transfer_max_concurrency") or 1))
        except (TypeError, ValueError):
            return 1

    @property
    def close_behavior(self) -> str:
        behavior = str(self.values.get("app/close_behavior") or DEFAULT_SETTINGS["app/close_behavior"])
        return behavior if behavior in VALID_CLOSE_BEHAVIORS else "ask"

    def set_close_behavior(self, behavior: str) -> None:
        if behavior not in VALID_CLOSE_BEHAVIORS:
            raise ValueError(f"unsupported close behavior: {behavior}")
        self._set_and_save("app/close_behavior", behavior)

    @property
    def tray_notice_shown(self) -> bool:
        return bool(self.values.get("app/tray_notice_shown"))

    def set_tray_notice_shown(self, shown: bool) -> None:
        self._set_and_save("app/tray_notice_shown", bool(shown))

    @property
    def startup_mode(self) -> str:
        mode = str(self.values.get("app/startup_mode") or DEFAULT_SETTINGS["app/startup_mode"])
        return mode if mode in VALID_STARTUP_MODES else "fast_start"

    def set_startup_mode(self, mode: str) -> None:
        if mode not in VALID_STARTUP_MODES:
            raise ValueError(f"unsupported startup mode: {mode}")
        self._set_and_save("app/startup_mode", mode)

    def set_last_export_path(self, path: str | Path) -> None:
        self._set_and_save("last_export_path", str(path))

    def get_value(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)

    def set_value(self, key: str, value: object) -> None:
        if key == "external_terminal/type":
            value = normalize_external_terminal_type(value)
        self._set_and_save(key, value)

    def update_explicit(
        self,
        values: Mapping[str, object],
        *,
        expected_version: str | None = None,
    ) -> None:
        previous_values = dict(self.values)
        previous_dirty = set(self._dirty_keys)
        try:
            for key, value in values.items():
                if key == "external_terminal/type":
                    value = normalize_external_terminal_type(value)
                self.values[key] = value
                self._dirty_keys.add(key)
            self.save(expected_version=expected_version)
        except Exception:
            self.values = previous_values
            self._dirty_keys = previous_dirty
            raise

    def save(self, *, expected_version: str | None = None) -> None:
        dirty = set(self._dirty_keys)
        dirty.update(
            key
            for key, value in self.values.items()
            if self._baseline.get(key, object()) != value
        )
        if not dirty:
            return
        try:
            with locked_file(self.path):
                persisted, _raw, current_version = _read_settings_file(self.path)
                if expected_version is not None and expected_version != current_version:
                    raise SettingsConflictError("设置版本已过期，请重载后重试")
                if current_version != self._version:
                    conflicts = {
                        key
                        for key in dirty
                        if persisted.get(key, DEFAULT_SETTINGS.get(key))
                        != self._baseline.get(key, DEFAULT_SETTINGS.get(key))
                    }
                    if conflicts:
                        names = ", ".join(sorted(conflicts))
                        raise SettingsConflictError(f"设置已被其他实例修改：{names}")
                merged = {**DEFAULT_SETTINGS, **persisted}
                merged.update({key: self.values[key] for key in dirty})
                raw = _atomic_write_json(self.path, merged)
        except Exception:
            self.values = dict(self._baseline)
            self._dirty_keys.clear()
            raise
        self.values = merged
        self._baseline = dict(merged)
        self._dirty_keys.clear()
        self._version = _version(raw)

    def reload(self) -> None:
        persisted, _raw, version = _read_settings_file(self.path)
        self.values = {**DEFAULT_SETTINGS, **persisted}
        self._baseline = dict(self.values)
        self._dirty_keys.clear()
        self._version = version

    def _read(self) -> dict[str, object]:
        data, _raw, _file_version = _read_settings_file(self.path)
        return data

    def _set_and_save(self, key: str, value: object) -> None:
        previous_values = dict(self.values)
        previous_dirty = set(self._dirty_keys)
        self.values[key] = value
        self._dirty_keys.add(key)
        try:
            self.save()
        except Exception:
            self.values = previous_values
            self._dirty_keys = previous_dirty
            raise
