# D2.1.1｜多局点真实数据资产盘点

更新时间：2026-12-12

状态：`PASS`（资产盘点）；模块深读与 Electron 现场验收另见兼容性、性能矩阵和优化报告。

## 1. 范围与只读边界

本次只处理 NetConsole 旧版。盘点根目录为任务指定的新数据根：

```text
D:\NetConsoleData.pre-1.5.24-20261209\sites
```

历史 D2.1 对照样本仍是独立的：

```text
D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10
```

两者没有混用。盘点使用 `os.walk`/`PathResolver(data_root=...)` 做路径识别，跳过符号链接；SQLite 仅使用 `mode=ro&immutable=1` 并设置 `PRAGMA query_only=ON`。大型 Raw/JSONL/NDJSON 文件只统计文件元数据和路径，不把全文一次性载入内存。本轮没有删除、复制、迁移、Schema 修改、索引迁移或采集配置修改。

文件数量不包含符号链接；“SQLite 文件”排除了 `-wal`、`-shm` 和 `-journal` 伴生文件；目录数量是站点目录以下的子目录数。`sidecar` 包含 WAL/SHM、legacy/schema_archive/upgrading 等伴生或历史状态文件，只作现场证据，不据此推断当前有写进程。

## 2. 全部局点文件资产

共发现 **9 个实际存在且可读的局点数据集**。

| 局点 | 文件数 | 子目录数 | 大小 GiB | SQLite 文件 | JSONL | NDJSON | Sidecar/历史伴生 | 主要文件类型（数量） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `hzdt-09` | 409 | 274 | 0.568 | 6 | 5 | 68 | 8 | JSON 169、GZ 76、LOG 74、NDJSON 68 |
| `hzl10` | 24,352 | 9,675 | 23.447 | 6 | 180 | 4,688 | 8 | JSON 11,057、NDJSON 4,688、LOG 4,393、GZ 4,018 |
| `sxl1` | 72 | 47 | 0.033 | 17 | 0 | 0 | 32 | SQLite 14、JSON 12、XLSX 6 |
| `宁波地铁10号线` | 4,281 | 1,104 | 1.561 | 145 | 49 | 0 | 344 | TXT 2,820、JSON 866、SQLite 138 |
| `宁波地铁12号线` | 13,472 | 4,065 | 14.858 | 146 | 183 | 1,747 | 151 | TXT 5,433、JSON 3,150、NDJSON 1,747、GZ 1,591 |
| `宁波地铁1号线` | 723 | 499 | 1.857 | 132 | 4 | 0 | 244 | JSON 165、TXT 145、SQLite 128 |
| `宁波地铁6号线` | 1,101 | 283 | 1.484 | 168 | 0 | 0 | 722 | JSON 172、SQLite 164、XLSX 17 |
| `杭州地铁4号线-信号-A网` | 206 | 74 | 0.530 | 23 | 9 | 0 | 26 | LOG 111、JSON 21、SQLite 19 |
| `杭州地铁4号线-信号-B网` | 92 | 37 | 0.361 | 13 | 4 | 0 | 21 | LOG 35、SQLite 10、TXT 9 |

规模排序为：`hzl10` > `宁波地铁12号线` > `宁波地铁1号线` > `宁波地铁10号线` > `宁波地铁6号线` > `hzdt-09` > `杭州地铁4号线-信号-A网` > `杭州地铁4号线-信号-B网` > `sxl1`。最大局点是 `hzl10`，最小局点是 `sxl1`；不能据此推断模块完整度。

## 3. 代码定义的目录与模块实际状态

以下目录名来自当前 `PathResolver` 和实际文件系统，不是根据业务名称猜测：

| 局点 | `db/devices.db` | `files/rail_transit/ground_unattended` | `online_mr/parsed/vehicle_mr_online.sqlite` | AC Mesh-Link Raw 快照 | `mr_raw_mesh` Catalog | Heartbeat 路径命中 | Quick Ping 路径命中 | Syslog 路径命中 |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |
| `hzdt-09` | 117 device rows | 有 | 74 Snapshot / 2,315 Link | 74 | 无 | 129 | 36 | 0 |
| `hzl10` | 76 device rows | 有 | 4,393 / 1,999,008 | 4,393 | 无 | 8,160 | 36 | 668 |
| `sxl1` | 0 device rows | 有 | 0 / 0 | 无 | 有，4 表、4 个 SQLite | 0 | 0 | 0 |
| `宁波地铁10号线` | 116 device rows | 有 | 9 / 0 | 无 | 有，7 表、46 个 SQLite | 0 | 0 | 0 |
| `宁波地铁12号线` | 100 device rows | 有 | 5,694 / 160,156 | 755 | 有，7 表、45 个 SQLite | 3,248 | 0 | 59 |
| `宁波地铁1号线` | 122 device rows | 有 | 116 / 19,939 | 无 | 有，7 表、95 个 SQLite | 0 | 0 | 0 |
| `宁波地铁6号线` | 164 device rows | 有 | 2,127 / 72,912 | 无 | 有，7 表、75 个 SQLite | 0 | 0 | 0 |
| `杭州地铁4号线-信号-A网` | 2 device rows | 有 | 0 / 0 | 无 | 有，1 表、3 个 SQLite | 0 | 0 | 0 |
| `杭州地铁4号线-信号-B网` | 1 device row | 有 | 0 / 0 | 无 | 有，1 表、2 个 SQLite | 0 | 0 | 0 |

“路径命中”是文件名/路径元数据计数，不是对 Raw 内容解析后的记录数；0 表示本次盘点没有发现该模块的代码约定路径或文件名。Ground 目录存在不等于所有 Ground 子模块都有数据。`宁波地铁12号线` 的 AC Raw 只有 755 个快照目录，而 Online-MR 有 5,694 个 Snapshot，属于混合/不完整归档，不能把两者直接当作一一对应。

## 4. SQLite Schema、索引和记录概况

所有本次抽查的 canonical SQLite `PRAGMA user_version` 均为 `0`；应用自身的 `ground_unattended_schema` 元数据行数在局点间为 1、4 或 5，不能只用 `user_version` 判断业务 Schema。核心结构如下：

| 局点 | devices.db 表数 / devices 行数 | Ground index 表数 / canonical 表合计行数* | Online-MR 表数 / Snapshot / Link | `mr_raw_mesh/catalog.sqlite` 表数 |
| --- | ---: | ---: | ---: | ---: |
| `hzdt-09` | 87 / 117 | 44 / 117,878 | 6 / 74 / 2,315 | — |
| `hzl10` | 89 / 76 | 45 / 2,219,719 | 6 / 4,393 / 1,999,008 | — |
| `sxl1` | 72 / 0 | 27 / 4 | 6 / 0 / 0 | 4 |
| `宁波地铁10号线` | 93 / 116 | 44 / 94 | 6 / 9 / 0 | 7 |
| `宁波地铁12号线` | 94 / 100 | 44 / 500,957 | 6 / 5,694 / 160,156 | 7 |
| `宁波地铁1号线` | 77 / 122 | 27 / 1,174 | 6 / 116 / 19,939 | 7 |
| `宁波地铁6号线` | 77 / 164 | 27 / 447 | 6 / 2,127 / 72,912 | 7 |
| `杭州地铁4号线-信号-A网` | 76 / 2 | 缺失 | 6 / 0 / 0 | 1 |
| `杭州地铁4号线-信号-B网` | 76 / 1 | 缺失 | 6 / 0 / 0 | 1 |

\* Ground 合计是盘点脚本对当前已知 Ground 表集合的只读计数合计，不代表一个统一业务事实表；表集合在 27、44、45 之间变化，局点缺失整个 Ground index 时标为“缺失”。

代表性字段差异已确认：

- `devices` 在不同局点有 72–94 张表、0–122 行；部分库含 `station_id`、`project_phase`、`work_scope_status`，部分旧库仍使用 `operation_status` 或缺少这些列。
- `device_lldp_neighbors` 与 `device_optical_modules` 在设备库普遍存在，但列顺序和扩展字段不同；例如部分库包含 `raw_log_path`、`updated_at`、`site_id`、`state_fingerprint`，不能直接按固定列序读取。
- Online-MR 都是 6 张核心表，但 Snapshot 扩展字段从基础字段到 `identity_*`、`station_source` 等逐步增加；本次读取必须按列名合同校验。
- `mr_raw_mesh` Catalog 具有 1、4、7 表三种形态；这是旧 MESH 兼容差异，不应由 AC Mesh-Link Adapter 强行统一。
- Online-MR Link 表在真实新数据根中未发现有效的业务索引；三类代表性局点的 `EXPLAIN QUERY PLAN` 均为 `SCAN vehicle_mr_online_links`。正式索引迁移没有执行。

## 5. 时间范围与 WAL/SHM

下表优先记录 Online-MR canonical Snapshot/Link 的实际时间范围；空库标为 `NOT AVAILABLE`，不使用目录修改时间冒充业务时间。

| 局点 | Online-MR 业务时间范围 | Ground/其他可见时间证据 |
| --- | --- | --- |
| `hzdt-09` | 2026-11-25 14:40:29 — 17:44:19 | Ground runs 2026-11-25 — 2026-11-30 |
| `hzl10` | 2026-11-20 17:14:43 — 2026-11-25 15:25:39 | Ground runs 2026-11-20 — 2026-11-25 |
| `sxl1` | `NOT AVAILABLE` | MESH Catalog 元数据约 2026-07-31 — 2026-08-07 |
| `宁波地铁10号线` | 2026-07-13 18:54:10 — 2026-10-14 14:27:17 | MESH Catalog 元数据约 2026-07-03 — 2026-11-05 |
| `宁波地铁12号线` | 2026-07-09 14:49:57 — 2026-10-20 20:54:02 | Ground Ping 2026-11-11 — 2026-11-20；MESH Catalog 至 2026-11-27 |
| `宁波地铁1号线` | 2026-07-24 16:16:43 — 2026-08-14 11:18:37 | MESH Catalog 元数据约 2026-08-11 — 2026-09-02 |
| `宁波地铁6号线` | 2026-07-26 00:05:05 — 02:57:18 | MESH Catalog 元数据约 2026-07-04 — 2026-10-26 |
| `杭州地铁4号线-信号-A网` | `NOT AVAILABLE` | MESH Profile 元数据 2026-07-09 — 2026-07-12 |
| `杭州地铁4号线-信号-B网` | `NOT AVAILABLE` | MESH Profile 元数据约 2026-07-06 |

WAL/SHM 伴生文件在多个局点存在，`sxl1`、宁波系列和 HZL4 A/B 尤其明显；本轮只记录存在性、数量和文件清单，不删除、checkpoint、VACUUM 或归因当前写入者。历史 SHM 来源未知的风险继续沿用 D2 B-009。

## 6. 代表性数据集选择

深入验证选择：

1. `hzl10`：最大数据量（23.447 GiB），包含 Ground、AC Raw、Online-MR，1,999,008 Link，代表大数据和完整 AC 归档。
2. `宁波地铁12号线`：第二大（14.858 GiB），同时具有 Ground、AC Raw、Online-MR 和旧 `mr_raw_mesh`，代表混合来源、Raw 不完整和较大中型数据。
3. `hzdt-09`：较小但 AC Raw/Online-MR 对齐且含 Ground、Heartbeat、Quick Ping，代表小型有效 AC 数据集。
4. `sxl1`：最小且旧 MESH Catalog 结构为 4 表、Online-MR 为空，作为 Schema/缺失模块对照，不进行无意义的 200 万条全量遍历。

补充观察 `宁波地铁1号线`、`宁波地铁6号线` 和 `宁波地铁10号线` 的旧 MESH/Online-MR 结构，用来验证“存在 Online-MR 不等于存在 AC Mesh-Link Raw”。

## 7. 结论

- 有效局点数据集：9 个；可作为 AC Mesh-Link Archive 的局点：3 个（`hzdt-09`、`hzl10`、`宁波地铁12号线`）。
- Ground 目录：7 个存在；H4 A/B 缺失 Ground index。Heartbeat 路径实际出现于 `hzdt-09`、`hzl10`、`宁波地铁12号线`；Quick Ping 路径只在 `hzdt-09`、`hzl10` 出现。
- Syslog 路径文件实际在 `hzl10`（668）和 `宁波地铁12号线`（59）发现；其他局点不能伪造为有 Syslog。
- 旧 MESH 数据在 7 个局点有不同程度的 Catalog/SQLite 现场，但不替代 AC Mesh-Link Raw。
- 不能用目录存在、Online-MR SQLite 存在或表数量相同，推断局点具有相同模块、相同 Schema 或相同时间范围。
