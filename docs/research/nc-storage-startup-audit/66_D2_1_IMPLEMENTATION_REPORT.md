# Phase D2.1 实施与验收记录

更新时间：2026-12-12

状态：`PARTIAL`

## 范围

本轮只针对旧版 NetConsole 的真实 HZL10 AC Mesh-Link 归档读取、隔离候选库索引验证和 V2 接入。未访问或修改 NetConsole-Next，未修改 `D:\NetConsoleData`、`D:\NetConsoleData-dev`、正式备份库或设备。

## 数据证据

来源：`D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10`

| 项目 | 结果 |
| --- | --- |
| Online-MR 数据库 | `files/rail_transit/online_mr/parsed/vehicle_mr_online.sqlite` |
| 数据库 SHA-256 | `E9ABB88E693F059AE30873D055B215F4ABEEA55B739EEC5A28125273BAF419F4` |
| Snapshot 数量 | 4,393 |
| Link 数量 | 1,999,008 |
| Snapshot 时间范围 | `2026-11-20 17:14:43` 至 `2026-11-25 15:25:39` |
| SQLite integrity check | `ok` |
| `mr_raw_mesh` / Catalog | 未发现，旧 MESH Session 回放仍不可用 |
| Ground `index.sqlite` SHA-256 | `8CD17849EE34220180235A27AE54C5CE242C02A0AB4DF8F8A0A24B50EAE832F6D2` |

源数据库通过 `mode=ro&immutable=1` 读取。已将 Online-MR 和 Ground 数据库复制到仓库既有 `diagnostic/d2.1/backup-copy` 作为候选库；源文件与复制前 SHA/长度一致，候选库上的索引写入未回写源文件。

## 实施内容

- 新增 `AcMeshLinkArchiveReader`：独立于 `MR_RAW_MESH`，提供 Source、Snapshot、Link 分页、过滤、详情、Raw reference 和取消检查；所有连接 immutable/read-only。
- 新增 AC Mesh-Link Archive API：`source`、`snapshots`、`links`、`links/{id}`。
- 在 History V2 的 MESH 工作区接入 `AC_MESH_LINK_ARCHIVE` 只读源，保留 Ground 源；不把 AC Mesh-Link 冒充旧 `mr_raw_mesh`。
- 在 `VehicleMrOnlineStore.initialize()` 中加入经过候选库验证的复合索引定义。未对正式数据库执行初始化或写入。

## 候选索引结果

候选库新增五个索引：Snapshot、AC 时间、Peer+时间、AP+时间，以及 Snapshot 时间。候选库 `integrity_check=ok`、`foreign_key_check=[]`，大小由 510,681,088 bytes 增至 781,549,568 bytes。

| 查询 | 无索引 P50/P95 ms | 候选索引 P50/P95 ms | 查询计划 |
| --- | ---: | ---: | --- |
| Snapshot | 137.151 / 148.623 | 0.285 / 0.314 | `SEARCH idx_d21_links_snapshot_id` |
| 时间范围 | 303.221 / 314.070 | 0.021 / 0.027 | `SEARCH idx_d21_links_ac_time_id`，无临时排序 |
| Peer | 299.661 / 314.913 | 0.294 / 0.322 | `SEARCH idx_d21_links_peer_time_id` |
| AP | 306.810 / 337.314 | 0.279 / 0.328 | `SEARCH idx_d21_links_ap_time_id` |

以上是隔离候选库的 30 次查询测量，不代表正式库已经完成迁移，也不代表真实 Electron 性能验收完成。

## 定向验证

- `tests/test_ac_mesh_link_archive_reader.py`、相关 Train Communication 测试：`16 passed`。
- Renderer History V2 定向测试：`2 files passed, 6 tests passed`。
- `vue-tsc --noEmit`：`PASS`。
- 目标 Python 文件编译和 `git diff --check`：`PASS`。
- 直接使用真实备份的 Archive Reader：`4,393` snapshots、`1,999,008` links、分页和 Raw reference 均可读。

## 未完成与阻塞

- B-009：备份 `ground_unattended/index.sqlite-shm` 的历史修改时间来源无法归因；只能报告 `UNKNOWN`，不能宣称备份全程零修改。
- B-010：真实 Electron 默认使用 `D:\NetConsoleData-dev`，本轮未把备份根注册为默认 Authority，未执行真实三分辨率 UI 验收。
- B-011：Renderer/Backend CPU、RSS、首屏、FPS、图表更新和取消响应尚未采集。
- B-012：正式 Online-MR 库没有写入索引；是否执行正式迁移仍需单独维护授权、备份和回滚门禁。
- 旧 `mr_raw_mesh` Catalog/Session 仍缺失，旧 MESH 分析路径不因本轮 AC 归档接入而变为可用。

## 数据影响

`PRODUCTION_DATA_MODIFIED=0`

`DEV_REAL_DATA_MODIFIED=0`

`FORMAL_BACKUP_MODIFIED=0`

`DATABASES_REMOVED=0`

本轮只新增代码、测试和项目内诊断候选副本/报告；未提交、未推送，未更新 DevStatus 仓库。
