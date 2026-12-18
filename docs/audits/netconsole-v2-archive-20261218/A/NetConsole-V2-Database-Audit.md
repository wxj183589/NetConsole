# NetConsole V2-A｜数据库、索引及恢复审计

**源码基线：** `wxj183589/NetConsole` / `main` / `997037d270301037cef49354e115b9f97dfe5dd4`。本文为云端只读产品源码 + 新建隔离合成数据库审计，不是对 Windows、现场或正式库的测量。产品代码未更改。

## 方法和覆盖范围

清点配置 `config/storage_registry.yaml` 的 136 项存储表面，其中 22 项路径表达式以 .db/.sqlite/.sqlite3 结尾；其余包含原始文件、目录、备份、暂存、侧车和通配规则，136 不等于数据库文件数。全局 host_keys.sqlite 归入受保护配置子树，并不属于上述 22 个文件表达式。按 15 个角色调用产品类的初始化路径（仅合成路径、无设备访问，无真实凭据），用 SQLite PRAGMA 获取 **225 个角色×表、262 个显式命名索引、52 个声明的外键约束**；同一 schema 部署到两个不同角色时分别计数。指标是新建模板的逻辑形态，包含产品自动种子行，不代表升级后所有历史库。所有 15 份样本均为 quick_check=ok，foreign_key_check 无违规；未声明外键时该检查不能证明引用完整。

**可重现附件：** `audit_sqlite.py`、`registry-surfaces.csv`、`synthetic-schema-inventory.csv`（逐表列型/主键/外键/命名索引及列序）、`fixture-metrics.json`（页、空闲页、模式与查询计划）、`bench_ground_query.py`、`query-benchmark.json`。所有执行均在独立临时目录；未调用任何真实凭据读写或密钥处理。

## 逐库核对

| 角色 | 表 | 显式索引 | 外键 | 持久日志模式 | 页数×页大小 |
|---|---:|---:|---:|---|---|
| site.devices.current | 97 | 98 | 28 | wal | 321 × 4096 |
| security.host_keys (global protected subtree) | 4 | 2 | 2 | wal | 11 × 4096 |
| site.ssh_relay.credentials | 1 | 0 | 0 | delete | 3 × 4096 |
| site.tasks.current | 8 | 8 | 1 | wal | 27 × 4096 |
| site.ground.index | 41 | 49 | 0 | wal | 144 × 4096 |
| site.ground.probe_facts | 3 | 0 | 0 | wal | 4 × 4096 |
| site.mesh.catalog | 7 | 6 | 2 | wal | 25 × 4096 |
| site.mesh.aggregate | 14 | 30 | 6 | wal | 61 × 4096 |
| site.mesh.source_detail | 14 | 30 | 6 | wal | 61 × 4096 |
| site.online_mr.session_parsed | 18 | 14 | 0 | delete | 42 × 4096 |
| site.vehicle_mr.online | 6 | 10 | 0 | delete | 23 × 4096 |
| site.traffic.runs | 4 | 9 | 3 | wal | 21 × 4096 |
| site.traffic.iperf_results | 2 | 3 | 0 | wal | 8 × 4096 |
| site.wireless_scan.results | 2 | 2 | 1 | wal | 9 × 4096 |
| site.wps.sync | 4 | 1 | 3 | wal | 13 × 4096 |

下列登记角色未创建新的运行样本；不为完成覆盖而伪造旧格式。

| 角色 | 登记路径 / 依据 | 保护与下一步 |
|---|---|---|
| site.history.catalog | `sites/{site_id}/db/history/catalog.db` | no active migration or retirement command |
| site.history.shard | `sites/{site_id}/db/history/devices-YYYY-MM[-NNNN].db` | no active migration or retirement command |
| site.agents | `sites/{site_id}/db/agents.db` | Repository schema migration |
| site.mesh.legacy_v1 | `sites/{site_id}/rail_transit/mesh/**/mesh.sqlite` | read-only replay; fail closed on migration until source identity, recovery and query parity are verified |
| site.mesh.legacy_analysis | `sites/{site_id}/analysis/mesh/{analysis_id}/analysis.sqlite` | fail closed until source identity, raw authority, consumer and recovery lifecycle are proven |
| site.online_mr.session_parsed_rollback | `sites/{site_id}/files/rail_transit/online_mr/{profile_id}/sessions/{session_id}/parsed/retired/online_diagnosis.previous.sqlite` | verified pending copy then atomic single-slot replacement |
| site.trackside.optical_results | `sites/{site_id}/files/rail_transit/trackside_ap/parsed/update_sessions/{session_id}/*.sqlite` | state change optimization only after before/after parity |
| site.legacy.snmp | `sites/{site_id}/db/snmp.db` | do not read, create, update or automatically delete; explicit isolated migration only |

## 四域映射：保留权威事实，拒绝整库覆盖

| 当前边界 | V2 建议与验证要求 |
|---|---|
| devices.db 混放基础资料、接口、LLDP、光功率、AC/FIT-AP 与有限历史 | 拆 Static（设备身份、组织、线路和安装关系）、Dynamic（最新观测、当前状态）、History（有来源的时序观测）；写影子键映射，不重新赋号后直接覆盖。检查同一 IP 不同时刻设备、AP 更换、跨机本地 ID 冲突与主备目标。 |
| tasks.db（snapshot/result/result blob/event/GC）及 Ground 运行恢复表 | Tasks 保存任务进度、检查点和引用。保留任务身份与事件次序，任务清理不能删除 MR 原始文件或唯一事实。Tasks 和业务事实的跨库更新以 durable batch ID 和恢复日志协调，不依靠 SQLite 单库事务来担保跨文件原子性。 |
| Ground index.sqlite（41 表无声明 FK）及 probe_facts_v2.sqlite | 将采集恢复、当前状态、原始段定位、派生聚合拆到各自权威域。禁止把 minute_fact 的聚合重放为原始逐包；ingested_segment 的复合 PK 验证回放幂等，使用源/站/时间/主备/计数/摘要独立反查。 |
| MESH catalog、aggregate、各源 detail 与历史旧库 | 按表、按来源分别分配 Catalog/History 与可重建投影；只有来源齐备、摘要相同且重建对照通过才允许淘汰派生。Legacy UNKNOWN/无 owner 继续保护；不得按整个 mesh.sqlite 的类别一次删除。 |
| Online MR session parsed、Vehicle MR online 和 raw/目录 | History 保存原文件与采集身份；可重建索引、结果和窗口投影由解析版本标识。区分设备时间/到达时间，保留独立的车、主备、AP 身份和未匹配记录。 |
| iperf、traffic、无线扫描、WPS 同步、identity 缓存/凭据 | 执行、导入和交换状态进 Tasks；事实到 History；禁止把 Windows 凭据、Host Key 材料直接复用为站点基础资料或加入数据包。与旧 SSH 策略冲突仅登记；不在审计中删除旧库。 |

## 观测到的风险与正面证据

1. **真实实现先全量后分页。** `src/netconsole/services/rail_transit/trackside_optical_history.py:15–39` 中 query_interface_history 调用 query_interface_history_all，后者列举设备建立 UUID 字典、读取全部匹配记录再规范化，最后才 Python 切片。不能据此推断现场卡顿唯一根因。建议 SQL 下推设备单查、时间窗与稳定分页，并以旧结果序列对照，保留光功率实际时间。
2. **聚合内存随输入基数增长。** `src/netconsole/repositories/ground_probe_facts.py:165–198` 逐行读取但在整段校验前累积 group 与 RTT 直方图，空间与维度组合和多样 RTT 值相关；不等同于任意输入固定内存。给段定义上界并实测长尾样本；不应为了省内存丢失异常或截断历史。
3. **WAL 不是全产品统一保证。** `src/netconsole/core/sqlite_utils.py:19–93` 包装默认未开 FK，按调用者开启；初始化 WAL 遇 OperationalError 有降级路径。VehicleMrOnlineStore.connect 使用常规 sqlite3.connect，而 TrafficRunRepository.initialize 实际验证 WAL。15 个模板中观察到 delete 和 wal 两种持久模式；本实验不佐证 Windows 锁等待消除。长读事务与 WAL 体积/检查点应在指定隔离长期副本记录。
4. **主键与重复字段。** task_snapshots 的 task_id 是 TEXT PK，记录内部同时有 context、status、owner/site 与多个 JSON payload；不能仅靠列名判定冗余。先用字段依赖、序列化与真实占用验证是否可提取维表/外置结果。Ground 高频事实的组合 PK 与 WITHOUT ROWID、devices/AC 映射等存在不同取舍。切换到整型代理键须双向对照原标识，主备和独立观测不可合并。
5. **历史报告需核实。** 当前 registry 已有 site.ground.probe_facts（含表级规则），不可沿用旧报告中“未登记”结论。`src/netconsole/services/vehicle_mr_online.py:1234+` 的 cleanup_history 按表时间列与保留参数删除，不能把其默认 30 日泛化为所有原始证据或所有数据类别。涉及数据治理，应以 owner/保留计划/历史引用决定，保护未归类对象。
6. **备份和隔离恢复。** 代码已有 `src/netconsole/services/database_upgrade/{coordinator,backup_store,sqlite_consistency}.py`、`scripts/maintenance/build_release_site_schema.py`、MESH source 重建、Online MR shadow-upgrade。各工具授权和适用范围不同，尤其旧 9 站模板不能被当作任意现场迁移入口。建议切换前生成源/目标清单，SQLite 一致快照、逐表和业务字段摘要、FK、读取回放、历史原始片段能定位、原始文件未改、每个失败断点可回到上个已验证目录。不对生产执行 VACUUM、DELETE、DDL 或 CHECKPOINT。

## 可复查的查询证据

4 组真实 schema 上的 EXPLAIN（不带现场数据）：task 拟合 status+updated_time 索引查找；Ground Quick Ping 匹配站+run 后用 ts,id 有序覆盖索引；probe segment PK 精确命中；MESH 依次扫描 analysis_time 覆盖索引即可提供有序首页。计划是所列查询的实际计划，不是对所有业务请求的保证。

独立合成 SQL 微基准：100,000 Quick Ping 事件，重复时间戳，100 次热查询、各 10 次预热，交替执行；第 80,001–80,050 行，(ts,id) 反向排序得到同一 50 行。生成完整 Ground schema 的库文件 14,802,944 B；进程峰值 RSS 45,856 KiB（包含建数，不是单次查询的 RSS）。

| 策略 | Wall P50/P95/P99 (ms) | CPU P50/P95/P99 (ms) | 返回行/s |
|---|---|---|
| offset | 7.1128 / 8.7956 / 9.3261 | 7.1162 / 8.8 / 9.3324 | 6,801 |
| keyset | 0.0397 / 0.0957 / 0.2455 | 0.0398 / 0.096 / 0.2467 | 958,214 |

Keyset 需前一页的稳定游标，本实验已预给，不含寻找游标的成本；不等价于可随机跳页。固定快照返回 SHA-256：`49cbe3407bba68f6a4475d2cc2d67533214c1e19376f81c5618df42248914c7b`。两者均使用现有索引，因此优化方向是先验证深页访问模式而非直接迁 Rust。它不是实际 UI/API 路径，不是现有产品对外请求性能，更不代表整机 100 倍。

## V2-B 前缺口

未打开正式数据库或用户工作站，不报告生产各库行数、文件/WAL 容量、页密度、checkpoint 实耗、长事务冲突和物理冷盘。按来源记录先前 8.6 已验证真实 Ground/Syslog 的结果，不能直接代替此 main 的全库测量。建议先锁定目标产品分支与副本来源，按库执行快照 SHA、schema fingerprint、dbstat、索引选择性、热/冷窗口 P50/P95/P99、WAL 增长与回收、失败后的只读回滚；分别验收压缩前后原始字节保真、索引可重建、包跨机身份重放和用户 Windows GUI。Windows/现场 gate 留待本地；不得据此阶段启动正式迁移。

## 索引冗余复核

额外逐索引核对 key 列、方向、COLLATE、唯一性、是否部分索引及原 DDL，见 `synthetic-index-inventory.csv`。在同一库、同一表、具名非部分且非表达式索引范围内，未发现键列、方向、排序规则与唯一性完全相同的重复组（`same-shape-named-indexes.json`）。这不排除前缀重合、表达式/部分索引、自动约束索引、不同表复写或运行负载中从未命中的索引；不能据此移除任何生产索引。
