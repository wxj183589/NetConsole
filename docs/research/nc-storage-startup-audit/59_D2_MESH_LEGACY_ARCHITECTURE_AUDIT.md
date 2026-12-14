# 59｜D2 旧版 MESH 架构审计

状态：`PARTIAL`

## 实际数据链路

```text
AC resident poll / refresh
  -> AcMeshLinkSnapshotCollector
  -> ac_mesh_link/snapshots/<session>/raw/mesh_link_raw.log + snapshot_meta.json
  -> H3CComwareV9VehicleMrMeshLinkParser
  -> vehicle_mr_online.sqlite（sessions / snapshots / links）
  -> AcMeshLinkQueryService / VehicleMrOnlineQueryService
  -> 轨道交通页面和 V2 适配层
```

对应代码位置：

- 采集与 Snapshot 落盘：`src/netconsole/services/ac/mesh_link_refresh_service.py`、`mesh_link_resident_polling_service.py`；代码保留 Raw 和 `raw_reference`，并使用原子写入。
- H3C 表格解析：`src/netconsole/services/vehicle_mr_online.py:244`；当前真实备份的 4,393 个 Raw 文件全部由 `H3CComwareV9VehicleMrMeshLinkParser` 成功解析。
- 聚合 SQLite Store：`src/netconsole/services/vehicle_mr_online.py:1013`；`VehicleMrOnlineStore.__init__` 会立即调用 `initialize()`，而 `initialize()` 包含建表和建索引 SQL，因此不能用于只读备份。
- 轨道交通查询编排：`src/netconsole/services/online_mr/query_service.py`、`src/netconsole/services/ac/mesh_link_query_service.py`。
- 旧版 MESH 分析查询：`src/netconsole/services/rail_transit/mesh_analysis_query_service.py:210`，只读取 `rail_transit/mr_raw_mesh/catalog.sqlite`。
- 旧版 MESH Catalog：`src/netconsole/repositories/mesh_catalog_repository.py:24`；构造器会创建父目录、启用 WAL 并执行 Schema migration，不可直接指向备份。
- 路径定义：`src/netconsole/core/paths.py`；`site_mesh_root`、`ac_mesh_link_root` 和 `online_mr_root` 是三个不同目录。

## 为什么 D1.2 MESH 页面为空

`MeshAnalysisQueryService.list_profiles()` 在 `catalog.sqlite` 不存在时直接返回空列表；`get_summary()` 和 `list_analysis_sessions()` 同样以 `mr_raw_mesh/catalog.sqlite` 为入口。HZL10 备份不存在 `files/rail_transit/mr_raw_mesh`，但存在 `ac_mesh_link` 和 `online_mr/parsed/vehicle_mr_online.sqlite`。因此 D1.2 页面空白是数据 Authority 不匹配，不是把真实 AC Mesh-Link 解析失败，也不是应通过 Catalog backfill 修复的缺失索引。

此外，`get_summary()`/`list_analysis_sessions()` 默认可能调用 `_schedule_catalog_backfill()`；对备份使用默认服务会产生写入风险。安全读路径必须显式关闭 Catalog backfill，或使用不含写入初始化器的 archive adapter。

## 语义和存储边界

| 语义 | 权威来源 | 时间字段 | 备注 |
| --- | --- | --- | --- |
| AC 命令回显 | `ac_mesh_link/.../raw/mesh_link_raw.log` | AC `display clock` / Parser `ac_time` | Raw 证据，保留命令上下文 |
| Snapshot 元数据 | `snapshot_meta.json` | `collected_at` | 采集任务时间，不等同设备时间 |
| Link 明细 | `vehicle_mr_online_links` | `ac_time` | 1,999,008 行，状态/RSSI/包计数可追溯到 Snapshot |
| Ground 关联投影 | `ground_unattended_ac_snapshots` | `device_time`、`received_at` | 含列车/MR/AP/区间/里程映射 |
| 旧 MESH 分析 | `mr_raw_mesh/catalog.sqlite` 和 MR 目录 | Catalog/Session 字段 | HZL10 备份不存在，不能代替 AC 来源 |

## 复用和禁止复用

应复用：现有 H3C V5/V9 Parser、Raw reference、Snapshot 元数据、已有只读 Query DTO、取消信号和分页契约。

禁止复用：面向可写正式数据的 Store 初始化器、Catalog migration/backfill、Raw rebuild、Parsed rebuild、任何以位置参数把备份路径传给 `PathResolver` 的调用。此前验证到位置参数会把备份路径当 `app_root`，解析到 `D:\NetConsoleData-1211`；该风险已记录为 D2 blocker，后续必须使用命名参数。
