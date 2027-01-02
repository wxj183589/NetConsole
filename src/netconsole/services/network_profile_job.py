"""Native Job Center entry point for local adapter and route profiles."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from netconsole.services.job_center.job_context import (
    BackgroundTaskCancelled,
    CancelCallback,
    ProgressCallback,
)
from netconsole.services.network_profile_store import (
    AdapterMatch,
    AdapterProfile,
    NetworkProfileStore,
    SecondaryIp,
)
from netconsole.services.route_profile_store import RouteProfile, RouteProfileEntry, RouteProfileStore


def _check_cancelled(should_cancel: CancelCallback | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BackgroundTaskCancelled("后台任务已取消")


def _progress(
    progress: ProgressCallback | None,
    current: int,
    total: int,
    message: str,
) -> None:
    if progress is not None:
        progress("network_profile_store", current, total, message)


def _path(params: dict[str, Any], name: str) -> Path:
    value = str(params.get(name) or "").strip()
    if not value:
        raise ValueError(f"网络 Profile 任务缺少 {name}")
    return Path(value)


def _load_result(
    action: str,
    adapter_store: NetworkProfileStore,
    route_store: RouteProfileStore,
) -> dict[str, Any]:
    return {
        "action": action,
        "adapter_profiles": [asdict(profile) for profile in adapter_store.load()],
        "route_profiles": [asdict(profile) for profile in route_store.load()],
    }


def run_network_profile_store(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Load or atomically replace one local adapter/route profile set."""

    action = str(params.get("action") or "load").strip().casefold()
    if action not in {"load", "save_adapter", "save_route"}:
        raise ValueError("不支持的网络 Profile 操作")
    _check_cancelled(should_cancel)
    adapter_store = NetworkProfileStore(_path(params, "adapter_path"))
    route_store = RouteProfileStore(_path(params, "route_path"))

    _progress(progress, 0, 1, "正在读取网络 Profile")
    if action == "save_adapter":
        row = dict(params.get("profile") or {})
        row["adapter_match"] = AdapterMatch(**dict(row.get("adapter_match") or {}))
        row["secondary_ips"] = [
            SecondaryIp(**dict(item))
            for item in row.get("secondary_ips") or []
            if isinstance(item, dict)
        ]
        _check_cancelled(should_cancel)
        adapter_store.upsert(AdapterProfile(**row))
    elif action == "save_route":
        row = dict(params.get("profile") or {})
        row["routes"] = [
            RouteProfileEntry(**dict(item))
            for item in row.get("routes") or []
            if isinstance(item, dict)
        ]
        _check_cancelled(should_cancel)
        route_store.upsert(RouteProfile(**row))

    result = _load_result(action, adapter_store, route_store)
    _progress(progress, 1, 1, "网络 Profile 处理完成")
    return result


__all__ = ["run_network_profile_store"]
