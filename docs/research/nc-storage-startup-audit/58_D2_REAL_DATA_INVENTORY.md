# 58｜D2 HZL10 真实数据盘点

状态：`PARTIAL`（HZL10 文件、Ground、AC Mesh-Link 和聚合 Online-MR 已完成只读盘点；旧版 `mr_raw_mesh` 目录、真实车载归档 Session 在备份中不可用）

日期：2026-12-12

## 范围与安全

审计对象为：

`D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10`

使用 `scripts/dev/d2_real_data_readonly_audit.py`，路径解析显式调用 `PathResolver(data_root=...)`。SQLite 使用 `mode=ro&immutable=1`，并设置 `PRAGMA query_only=ON`。Harness 不调用任何 Repository/Store 初始化器，不在备份目录写入缓存、WAL、索引或诊断文件。

可复现输出：[d2-real-data-audit.json](../../../diagnostic/d2-real-data-audit.json)。

## 站点总体规模

| 项目 | 实测结果 |
| --- | ---: |
| `sites` 下站点目录 | 9 |
| HZL10 文件数 | 24,352 |
| HZL10 总字节数 | 25,175,588,722（约 25.18 GB） |
| HZL10 主机文件时间范围 | 初始基线 2026-11-20 17:08:02 ～ 2026-12-08 14:07:57；复核时 `ground_unattended/index.sqlite-shm` 为 2026-12-12 04:35:03 |
| HZL10 主要根目录 | `db`、`files`、`site_meta.json` |

当前 Harness 只以 immutable 方式读取，未写入备份；但复核时发现 `ground_unattended/index.sqlite-shm` 的修改时间相对前期基线发生变化，归因未知，不能把备份声明为“零修改”。该文件未被删除、回滚或覆盖，现场保留并记录为安全阻塞，详见 `D2_BLOCKERS.md` B-009。

## 业务数据树

| 数据源 | 文件数 | 字节数 | 真实时间范围 / 记录量 | 结论 |
| --- | ---: | ---: | --- | --- |
| `files/rail_transit/ground_unattended` | 11,149 | 23,454,267,414 | Ground SQLite 中含 ping 563,701、事件 616,533、W-MESH 297,397、AC 快照 358,870 | 可用，已在 D1.0 证实 |
| `files/rail_transit/ac_mesh_link` | 13,191 | 313,697,700 | 4,393 个 Snapshot；AC 时间 2026-11-20 17:14:43 ～ 2026-11-25 15:25:39 | 可用，真实 AC Mesh-Link 来源 |
| `files/rail_transit/online_mr/parsed/vehicle_mr_online.sqlite` | 1 | 510,681,088 | 4,393 Snapshot、1,999,008 Link | 可用，聚合解析结果 |
| `files/rail_transit/mr_raw_mesh` | 0 | 0 | 目录不存在，`catalog.sqlite` 不存在 | `SOURCE DATA UNAVAILABLE` |
| `online_mr/<MR>/sessions` | 未发现 | — | 备份仅有聚合 SQLite，不足以证明可回放原始 Session | `SOURCE DATA UNAVAILABLE` |

Ground 下还存在 `active`、`archives`、`heartbeat`、`index.sqlite`、WAL/SHM 和 `index.zip`；文件格式包括 NDJSON/JSONL、JSON、GZip、SQLite、ZIP。不能把 `ac_mesh_link` 冒充成旧版 `mr_raw_mesh`，两者在路径、任务来源和查询服务上是不同 Authority。

## AC Mesh-Link 结构抽样

`snapshot_meta.json` 实测包含 `snapshot_id`、`session_id`、`task_id`、`site_id`、`controller_id`、`controller_name`、`collected_at`、`source_type=ac_resident_poll`、`parser_version` 和 `raw_reference`。Raw 为 H3C AC `display wlan mesh-link ap` 回显，位于对应 Snapshot 的 `raw/mesh_link_raw.log`。

Ground `ac_snapshots/*.jsonl` 另含 `source_snapshot_id`、`device_time`、`received_at`、`train_id`、`mr_id`、`peer_ap_name`、`peer_ap_mac`、`station`、`section`、`mileage`、`rssi`、`freshness_status` 和 `raw_source_reference`。这说明设备时间、接收时间和 Raw 证据引用都被保留，不能在 V2 适配器中混成单一时间字段。

## 数据可用性判定

- 已真实验证：AC Mesh-Link Raw、AC Mesh-Link Snapshot 元数据、`vehicle_mr_online.sqlite`、Ground SQLite、Ground NDJSON/JSONL 和 Syslog 原始记录。
- 仅已有合成/应用验证：D1.2 MESH 工作区的 `mr_raw_mesh` Catalog 查询路径、D1.2 统一 UI 的完整真实数据渲染。
- 未覆盖：真实 MR 原始归档 Session 的播放、真实持续 LIVE 采集、旧 MESH Catalog 回填。
- 不能推出：备份存在 `mr_raw_mesh`；不能将 AC resident poll 标记为车载 MR LIVE。
