# 02 数据库 Schema 与索引审计

## 审计状态

静态 Schema/registry 审计：`PARTIAL`。

当前真实数据库的 `PRAGMA page_count`、`freelist_count`、WAL/SHM 尺寸、`dbstat`、`EXPLAIN QUERY PLAN` 和索引命中率：`NOT RUN`。没有授权把正式/长期真实开发数据根复制为本轮测量样本，也没有在产品路径上执行 DDL 或维护。

## 主要 SQLite 数据库

| 库 | 主要表/内容 | 设计判断 |
| --- | --- | --- |
| `sites/<site>/db/devices.db` | 设备、接口、光衰、LLDP、AC/FIT-AP、轨道 AP 设计/关联、Current + Recent10 | 业务当前态和有界历史；初始化检查较重，需从启动关键路径拆出可观测阶段 |
| `sites/<site>/db/tasks.db` | task schema、snapshot、events、results、result blobs | 当前任务与终态结果 authority；不应被误当长期业务原始历史 |
| `ground_unattended/index.sqlite` | 当前配置/运行、raw files、事件、heartbeat、Quick Ping、summary、correlation | 混合 current/raw fact/trend/unknown，必须依靠精确 table rules |
| `mr_raw_mesh/catalog.sqlite` | source fingerprint、session/catalog 索引 | 加速层/索引；首次 backfill 需要控制 I/O 优先级 |
| `mr_raw_mesh/<profile>/mesh.sqlite` | aggregate 的 historical fact + derived projection | registry 已区分可重建和不可重建表组，不能按整个库一刀切 |
| Online MR `parsed/*.sqlite` | measurement/event、trend、live current、parser metadata | 同库多数据类，表级 authority 规则很关键 |
| `probe_facts_v2.sqlite` | `store_identity`、`ingested_segment`、`minute_fact` | 新事实库实现已存在，但当前 registry checker 未识别其声明 |

## 启动期间的数据库行为

`Database.initialize()` 在 `src/netconsole/core/database.py:2643-2835` 中执行现有 schema 检查、兼容性判断、WAL 初始化、事务、增量 DDL/backfill、验证和可能的 `integrity_check`；在维护路径末尾还可能执行 `PRAGMA wal_checkpoint(TRUNCATE)`（约 `:3098`）。`connect_readonly()` 使用 SQLite URI read-only 与 `query_only`，但启动的活动库初始化不是纯只读路径。

这意味着“应用构造成功”并不只代表 import 成功：Schema 版本、旧字段迁移、AP identity/LLDP/光衰/轨道基础资料兼容检查都可能贡献启动 I/O。应在未来基线中把这些 stage 分开记录，而不是只看 Electron 总耗时。

## Registry 与源码对照

对 `ground_unattended_repository.py`、`ground_probe_facts.py`、`lldp_incidents.py`、`online_mr_session_store.py` 的 `CREATE TABLE` 声明做静态对照，发现下列声明没有出现在 registry 的 table rule 集合中：

| 源码 | 未匹配表 | 备注 |
| --- | --- | --- |
| `src/netconsole/repositories/ground_unattended_repository.py` | `ground_unattended_ac_basic_controls`、`ground_unattended_ac_deltas`、`ground_unattended_heartbeat_config`、`ground_unattended_heartbeat_inventory_state`、`ground_unattended_position_reconciliations`、`ground_unattended_run_sessions`、`ground_unattended_syslog_position_states`、`ground_unattended_runs_v17` | 部分可能是迁移/兼容表，仍应明确标注 owner 与生命周期 |
| `src/netconsole/repositories/ground_probe_facts.py` | `store_identity`、`ingested_segment`、`minute_fact` | 独立事实库的真实运行存储，优先级高 |
| `src/netconsole/core/storage/lldp_incidents.py` | `device_lldp_incidents`、`device_lldp_incident_actions` | 设备库运行表，优先级高 |

现有 registry 已将 `ground_unattended_ping_loss_intervals` 显式标为 `UNKNOWN`/`UNKNOWN_PROTECT`；这是正确的保守行为，但“已保护”不等于 owner 已闭合。

## 索引与查询计划判断

- Ground Repository 已对 Quick Ping、raw files、heartbeat、ping summaries 等路径建立索引和批量查询；既有 synthetic SQL profile 显示 Quick Ping 20 行列表 SQL 调用从 44/45 降为 6/7，说明当前批量读取优化有效。
- MESH aggregate 的 `active_points`、`rssi_stats` 等是可重建投影；首次 catalog backfill 仍会跨 profile/源库读取，索引存在不能等同于首次目录扫描成本为零。
- Online MR session list 不是 SQLite 查询分页，而是目录枚举、读取 metadata、Python 排序后切片，属于 storage-level pagination 缺口。
- 本轮没有在真实或隔离复本上执行 `EXPLAIN QUERY PLAN`，因此不对具体索引是否命中、page split、WAL checkpoint 等作 PASS 声明。

## 优先修复方向（不在本轮实施）

1. 先把所有运行表登记到准确 store，并区分 schema migration 表、runtime authority 和 disposable projection。
2. 为 `devices.db` 初始化、AP identity index、Ground index 初始化和 Quick Ping restore 增加独立耗时/SQL/文件扫描计数。
3. 为 Online MR 建立受控 session catalog 或等价的存储层 cursor；为 MESH catalog 使用增量 revision/fingerprint。
4. 只有取得隔离数据库后，才进行 query plan、page size、WAL/SHM 和索引冗余的量化比较。

