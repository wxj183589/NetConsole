# D2.1.1：局点归档盘点与 Ground SQL 基线

状态：**部分完成**。任务工作树基线 `ef2802a80dfb2201969a8f031e175e5ec05b9b63`。本轮只新增诊断脚本和本报告，没有更改产品行为。

## 已有交付与运行阻塞

- 只读核对主检出中 `docs/research/nc-storage-startup-audit/` 的 49、57、58、61、66 号交付。保留 D1.1/D1.2 的 History 交互和业务入口拆分，不重做；D2.1 的 AC Mesh-Link 候选索引成绩不是 Electron 基线。
- 主检出与任务工作树 HEAD 相同，但 `RailHistoryV2View.vue`、`history_v2_archive.py` 等已交付内容仍在主检出的未提交改动中，未进入任务工作树；任务工作树也没有安装 Electron。未启动源检出，也未导入整套未提交变更。主检出的 `ground_unattended_router.py` 两个 History V2 归档入口固定使用 `ARCHIVE_SITE_ID=hzl10`，不能只换目录就把其他站当成同一接口的有效样本。

## 归档盘点

主源 `D:/NetConsoleData.pre-1.5.24-20261209/sites`；独立对照 `D:/NetConsoleData-Backup-1.5.23-20261208-2220/sites/hzl10`。文件合计按逻辑字节；SQLite 数按可识别文件名和文件头统计，包括历史备份及 staging；旁文件数含 WAL、SHM 或 rollback journal，不以旁文件存在推断有未合并内容。

| 来源 / 局点 | 文件 | 字节 | SQLite | 旁文件 |
|---|---:|---:|---:|---:|
| 主 / hzl10 | 24,352 | 25,175,588,722 | 6 | 8 |
| 主 / 宁波地铁12号线 | 13,472 | 15,953,248,037 | 147 | 150 |
| 主 / 宁波地铁1号线 | 723 | 1,993,760,014 | 132 | 244 |
| 主 / 宁波地铁10号线 | 4,281 | 1,675,863,551 | 189 | 300 |
| 主 / 宁波地铁6号线 | 1,101 | 1,593,230,359 | 302 | 588 |
| 主 / hzdt-09 | 409 | 609,467,183 | 6 | 8 |
| 主 / 杭州地铁4号线-信号-A网 | 206 | 569,520,787 | 23 | 26 |
| 主 / 杭州地铁4号线-信号-B网 | 92 | 387,915,391 | 14 | 20 |
| 主 / sxl1 | 72 | 35,931,131 | 18 | 32 |
| 对照 / hzl10 | 24,353 | 26,544,876,200 | 6 | 8 |

`inventory.json` 提供每站按扩展名的数量和字节、数据库及旁文件相对路径与元数据。未解包 ZIP/GZip 或按内容识别无标准后缀的数据库。

## 副本与 Schema

- 选择 45 个关键库（`devices.db`、`tasks.db`、Ground `index.sqlite`、MESH `catalog.sqlite`、聚合 `vehicle_mr_online.sqlite`），复制前后核对源 DB 及已存在 WAL/SHM/journal 的 SHA-256、大小和修改时间，并核对副本 SHA-256；只在副本打开 SQLite。45/45 `PRAGMA quick_check=ok`。已验证目标无非空 WAL 或 rollback journal；不据此推断其余历史库或在其他日期也无待处理 WAL。没有对全部历史分片执行 `integrity_check`。
- 45 库 `user_version=0`，并不代表同一 Schema。按 `sqlite_master` 定义哈希数，设备库 8 种、任务库 6 种、Ground 7 种、旧 MESH Catalog 4 种、聚合 Online MR 3 种。设备库明示 `2026.08.29.history_store_full_retirement_v1` 与 `2026.09.01.rail_station_display_order_v1` 并存；后者中 `rail_infrastructure_schema_version=2` 也并非处处有记录。宁波 6、10 号线含大量 `.legacy_*` MESH 文件，宁波 12 号线可见 Ground pre-v3 备份和 MR previous 派生库；它们不是当前规范入口，未逐库解析。
- 两份 hzl10 的 `devices.db`、`tasks.db`、Ground 索引及聚合 Online MR 主文件各自 SHA-256 一致，但归档目录总量不同，仍分别标识；不能以此证明整树相同或缓存隔离已验收。
- `sxl1` 的 Ground Ping 和聚合链接为零，但有旧 MESH Profile；杭州 4 号线 A/B 网无规范 Ground 索引，不等于局点无数据。旧 MESH 与 AC Mesh-Link 不互相替代。

## 代表局点与 SQL 基线

按有实际 Ground Ping 记录的局点选大、中、小。宁波 12 号线是这组三个有效样本的中档，而不是全部九站按字节的中位数。近一小时以各站最后一条 `1m` bucket 为锚点，固定相同 SQL 和聚合规则。计时含打开/关闭新 SQLite 连接、执行及读回行，先预热 1 次，再度量 20 次（P95 为 nearest-rank），不清 OS 缓存。时间范围为库中 `bucket_start` 原文的 SQLite 文本 MIN/MAX，不将混合时间格式解读为已校准的绝对覆盖范围。

| 主源样本 | Ping 记录 | 起止日期 | 范围查询 P50/P95 ms | 近一小时聚合 P50/P95 ms | 返回行 |
|---|---:|---|---:|---:|---:|
| 大：hzl10 | 563,701 | 11-20 至 11-28 | 171.040 / 185.568 | 301.351 / 342.251 | 3 |
| 中：宁波地铁12号线 | 471,312 | 11-11 至 11-20 | 167.829 / 176.761 | 169.499 / 174.516 | 20 |
| 小：hzdt-09 | 15,485 | 11-25 | 5.737 / 6.409 | 8.059 / 9.062 | 62 |

三站聚合计划都用 `idx_ground_history_ping_summaries_time_desc`，同时为 `GROUP BY` 使用临时 B-tree。少量返回行但查询耗时随样本规模明显上升，是值得用完整应用链路验证的 Ground 查询候选，不证明 UI 或某个模块优先，也不是从产品接口捕获的完整 SQL 计时。未提交生产优化，无可报告的优化后指标。

## 复现与证据

- `scripts/dev/d211_archive_inventory.py`：只读文件统计和 SQLite 文件头抽样。
- `scripts/dev/d211_archive_copy_check.py canonical-v1`：隔离副本、哈希、Schema 及业务记录计数。使用 `canonical-v2` 可做一次新副本，仍应先核对保留空间，禁止覆盖既有运行。
- `scripts/dev/d211_archive_sql_baseline.py`：复用 `canonical-v1`，仅打开哈希匹配且无非空 WAL/journal 的三份 Ground 副本。
- 证据根 `D:/study/NetConsole-Workspace/test-data/NetConsole/_runs/d211-93ba2e00/`：`inventory-v1/inventory.json`、`canonical-v1/schema.jsonl`、`inventory-v1/ground-sql.jsonl`。仅保留本任务候选和收据用于续测；初始复制总计 17,431,375,872 字节（含旁文件），未复制 Raw，未删除任何工作树或归档数据。

## 未验证

未建立多站 API 返回、Electron 首图/首行和渲染基线。本轮未在 Electron 复测 Argus 对照的共享时间轴、共享光标、同步缩放或图表与事件列表联动；旧验收记录不作为本轮通过依据。未接入真实流，未验证增量更新时历史位置不变，也未将归档标为 LIVE。后续应先由房间协调提供包含既有 V2 实现的可运行任务基线，再明确跨站归档数据关联并用相同窗口、操作与隔离环境记录查询、API 响应、首个有效呈现三段数据；不以 SQL 探针代替这些验收。
