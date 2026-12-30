"""Native Job Center jobs for the vehicle MR communication point table."""

from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.job_center.job_context import (
    BackgroundTaskCancelled,
    CancelCallback,
    ProgressCallback,
)
from netconsole.services.rail_transit.car_network_diagnostic import (
    NODE_ORDER,
    CarNetworkGlobalConfigStore,
    CarNetworkNode,
    CarNetworkPointTableStore,
    CarNetworkTrain,
    build_car_network_trains,
    default_point_table,
    generate_point_table_from_devices,
    merge_global_config,
    normalize_train_network_defaults,
    sort_car_network_trains,
)
from netconsole.services.rail_transit.train_communication_point_table_service import (
    TrainCommunicationPointTableService,
)
from netconsole.services.rail_transit.train_identity import (
    canonical_train_id_for,
    normalize_train_identity,
    train_identity_matches,
)
from netconsole.services.vehicle_mr_online import normalize_train_no


def _paths(params: dict[str, Any]) -> PathResolver:
    app_root = str(params.get("app_root") or "").strip() or None
    data_root = str(params.get("data_root") or "").strip() or None
    return PathResolver(
        app_root=Path(app_root) if app_root else None,
        data_root=Path(data_root) if data_root else None,
    )


def _check_cancelled(should_cancel: CancelCallback | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BackgroundTaskCancelled("后台任务已取消")


def _progress(
    progress: ProgressCallback | None,
    stage: str,
    current: int,
    total: int,
    message: str,
) -> None:
    if progress is not None:
        progress(stage, current, total, message)


def run_car_network_point_table_import(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _progress(progress, "car_network_point_table_import", 0, 1, "正在导入车内通信点表")
    _check_cancelled(should_cancel)
    site_name = str(params.get("site_name") or "")
    store = CarNetworkPointTableStore(_paths(params), site_name)
    count = store.import_file(Path(str(params.get("path") or "")))
    nodes = store.load()
    _progress(progress, "car_network_point_table_import", 1, 1, "车内通信点表导入完成")
    return {"count": count, "nodes": [asdict(node) for node in nodes]}


def _fallback_trains(nodes: list[Any]) -> list[CarNetworkTrain]:
    trains: list[CarNetworkTrain] = []
    seen: set[str] = set()
    for node in nodes:
        key = str(getattr(node, "train_id", "") or getattr(node, "train_no", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        train_no = str(
            getattr(node, "train_no", "")
            or normalize_train_no(getattr(node, "train_id", ""))
        )
        trains.append(
            CarNetworkTrain(
                str(getattr(node, "train_id", "") or f"列车{train_no}"),
                train_no,
                f"{train_no}车" if train_no else str(getattr(node, "train_id", "")),
            )
        )
    return sort_car_network_trains(trains)


def run_car_network_refresh_all(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _progress(progress, "car_network_refresh_all", 0, 2, "正在加载车内通信点表")
    _check_cancelled(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _paths(params)
    nodes = CarNetworkPointTableStore(paths, site_name).load()
    trains = build_car_network_trains(
        DeviceRepository(Database(Path(str(params.get("db_path") or "")))),
        site_name,
    )
    if not trains:
        trains = _fallback_trains(nodes)
    trains = sort_car_network_trains(trains)
    nodes = sorted(nodes, key=lambda node: (str(node.train_no or node.train_id), str(node.node_name)))
    _progress(progress, "car_network_refresh_all", 2, 2, "车内通信点表刷新完成")
    return {
        "nodes": [asdict(node) for node in nodes],
        "trains": [asdict(train) for train in trains],
    }


def run_car_network_generate_point_table(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _progress(progress, "car_network_generate_point_table", 0, 1, "正在从设备管理生成点表")
    _check_cancelled(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _paths(params)
    existing_nodes = [
        CarNetworkNode(**dict(row))
        for row in params.get("nodes") or []
        if isinstance(row, dict)
    ]
    global_config = dict(params.get("global_config") or {})
    if not global_config:
        global_config = CarNetworkGlobalConfigStore(paths, site_name).load()
    global_config = merge_global_config(global_config)
    nodes = generate_point_table_from_devices(
        DeviceRepository(Database(Path(str(params.get("db_path") or "")))),
        site_name,
        existing_nodes,
        global_config,
    )
    target_train = dict(params.get("target_train") or {})
    target_identity = normalize_train_identity(
        target_train.get("canonical_train_id"),
        target_train.get("train_id"),
        target_train.get("train_no"),
        target_train.get("display_name"),
    )
    if target_identity.canonical_train_id:
        target_values = (
            target_identity.canonical_train_id,
            target_identity.train_no,
            target_identity.display_name,
        )
        current = [
            node
            for node in nodes
            if train_identity_matches(
                (node.train_id, node.train_no, node.display_name), target_values
            )
        ]
        by_name = {node.normalized_name: node for node in current}
        defaults = default_point_table(
            target_identity.canonical_train_id,
            target_identity.train_no,
            global_config=global_config,
        )
        for default_node in defaults:
            if default_node.normalized_name in by_name:
                continue
            node = default_node
            if node.normalized_name == "TC1-MR":
                node = replace(
                    node,
                    device_id=str(target_train.get("ct_mr_id") or ""),
                    device_name=str(target_train.get("ct_mr_name") or ""),
                )
            elif node.normalized_name == "TC2-MR":
                node = replace(
                    node,
                    device_id=str(target_train.get("tc_mr_id") or ""),
                    device_name=str(target_train.get("tc_mr_name") or ""),
                )
            nodes.append(
                replace(
                    node,
                    display_name=str(
                        target_train.get("display_name") or target_identity.display_name
                    ),
                    remark="在线列车六节点骨架预览",
                )
            )
        nodes = sorted(
            nodes,
            key=lambda node: (
                canonical_train_id_for(node.train_id, node.train_no, node.display_name),
                NODE_ORDER.index(node.normalized_name)
                if node.normalized_name in NODE_ORDER
                else 99,
                node.node_name,
            ),
        )
    if bool(params.get("save_result")):
        CarNetworkGlobalConfigStore(paths, site_name).save(global_config)
        CarNetworkPointTableStore(paths, site_name).save(nodes)
    generated_nodes_count = (
        sum(
            train_identity_matches(
                (node.train_id, node.train_no, node.display_name),
                (
                    target_identity.canonical_train_id,
                    target_identity.train_no,
                    target_identity.display_name,
                ),
            )
            for node in nodes
        )
        if target_identity.canonical_train_id
        else len(nodes)
    )
    _progress(progress, "car_network_generate_point_table", 1, 1, "车内通信点表生成完成")
    return {
        "nodes": [asdict(node) for node in nodes],
        "count": len(nodes),
        "nodes_count": len(nodes),
        "generated_nodes_count": generated_nodes_count,
        "target_train": target_identity.canonical_train_id,
        "target_train_display": str(
            target_train.get("display_name") or target_identity.display_name
        ),
        "preview_status": "PENDING_SAVE",
        "preview_message": "已生成点表预览，等待用户保存",
        "saved": bool(params.get("save_result")),
    }


def run_car_network_save_point_table(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _progress(progress, "car_network_save_point_table", 0, 1, "正在保存车内通信点表")
    _check_cancelled(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _paths(params)
    global_config = dict(params.get("global_config") or {})
    nodes = [
        CarNetworkNode(**dict(row))
        for row in params.get("nodes") or []
        if isinstance(row, dict)
    ]
    nodes = normalize_train_network_defaults(
        nodes,
        global_config,
        overwrite_custom=bool(params.get("overwrite_custom", False)),
    )
    CarNetworkGlobalConfigStore(paths, site_name).save(global_config)
    CarNetworkPointTableStore(paths, site_name).save(nodes)
    persisted_nodes = CarNetworkPointTableStore(paths, site_name).load()
    revision = TrainCommunicationPointTableService(paths).revision(site_name)
    if not persisted_nodes and nodes:
        raise RuntimeError("车内通信点表保存后无法重新读取")
    _progress(progress, "car_network_save_point_table", 1, 1, "车内通信点表保存完成")
    return {
        "nodes": [asdict(node) for node in persisted_nodes],
        "count": len(persisted_nodes),
        "revision": revision,
    }


__all__ = [
    "run_car_network_generate_point_table",
    "run_car_network_point_table_import",
    "run_car_network_refresh_all",
    "run_car_network_save_point_table",
]
