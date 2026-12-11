# Task DB 性能验收最终报告

更新时间：2026-12-11
对应 PR：#140
结论：PARTIAL；当前数据集支持保留 SQLite 和现有 Blob-first 设计，不足以证明现场 Electron 端到端和并发写入性能。

## 数据来源与安全

用户提供的 `db.zip` 已在长期开发数据中核验，来源为：

`D:\NetConsoleData-dev\sites\hzl10\db\db.zip`

压缩包 SHA-256：`CD1CB4B716CEE42C85F9138EE8250B0C0382E26B399D8879720E10924823832`

隔离提取的分析对象：

`D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261211\dbzip\tasks.db`

分析对象 SHA-256：`99499D442448636353B177B8173488C7E995AF48DF5967166CDCD88D30BA608D`

该副本的来源是 `D:\NetConsoleData-dev\sites\hzl10`，未替代生产库。原始副本未执行 DELETE、DROP、VACUUM、迁移或 WAL 清理。

```text
DB_SOURCE_BLOCKED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
```

## 数据集概况

| 项目 | 结果 |
| --- | ---: |
| 文件大小 | 148,697,088 bytes / 141.81 MiB |
| page_count / page_size | 36,303 / 4,096 |
| task_snapshots | 1,423 |
| task_events | 110 |
| task_results / task_result_blobs | 346 / 346 |
| task_snapshots 逻辑结果字段 | 最大约 29.76 MB |
| freelist | 28,187 pages，约 110.1 MiB |
| WAL | 未发现 WAL；隔离副本为 delete journal，未修改原始库 |
| 完整性 / 外键 | PASS / PASS |

## 优化前后对比

同一隔离数据集、相同查询参数、100 次测量；时间为单次平均值。SQL 次数由 profiler 统计，读量和锁等待未被当前 SQLite 驱动逐查询暴露。

| 指标 | 优化前 | 优化后 | 变化/结论 |
| --- | ---: | ---: | --- |
| 任务列表（默认） | 0.0184 ms | 0.0176 ms | -4.3% |
| 任务列表（site/type/status） | 0.1714 ms | 0.1125 ms | -34.3% |
| 任务详情 | 0.0067 ms | 0.0067 ms | 持平 |
| 日志分页 | 0.0161 ms | 0.0158 ms | -1.9% |
| 任务结果读取 | 0.0471 ms | 0.0460 ms | -2.3% |
| SQL 执行次数/请求 | 1 | 1 | 持平，无重复查询证据 |
| 数据库读取量 | NOT MEASURED | NOT MEASURED | 需真实 profiler/系统计数器 |
| 写入阻塞/锁等待 | NOT VERIFIED | NOT VERIFIED | 需并发写压测 |

## 实现审查

- 任务列表的状态、任务类型和时间筛选已下推 SQL，复合索引覆盖 `(site_name, task_type, status, updated_time, task_id)` 使用场景。
- 任务详情、事件、结果和日志保持现有完整性边界；大结果仍由 Blob-first 路径读取，不在列表查询加载。
- SQLite WAL、提交频率和锁竞争没有被本轮扩展为新架构；当前证据不足时不引入复杂存储层。
- 数据库保留策略、任务历史、结果和日志没有删除或改写；真实 `db.zip` 已完成隔离样本对账。

## 验收结论

自动化和隔离副本证据：PASS（定向性能、查询完整性、索引/EXPLAIN 检查）。

真实 Electron Task Center 端到端、逐查询读量和并发写锁等待：NOT VERIFIED。后续如补齐设备任务样本，必须使用同一查询集合重跑，不能用另一规模数据替代。

## Phase5 最终稳定性复核（2026-12-11）

本节追加 Phase5 证据，不覆盖前阶段历史记录。对应 PR #140 head 为
`f9fe08f518aa5ddfa35066f2aad6bfdd47684510`，代码提交补充了 Task Center
实际筛选链路使用的可见状态/创建时间复合索引：

```sql
CREATE INDEX idx_task_snapshots_visible_status_created_updated
ON task_snapshots(
    dismissed_at,
    status,
    created_time,
    updated_time DESC,
    task_id DESC
);
```

原有 `(site_name, task_type, status, updated_time, task_id)` 索引仍保留，服务于
显式局点/类型的 Repository 查询；Task Center 每个局点独立数据库，不把该索引误
当作列表页面的唯一优化证据。

### 真实性能基准

基准对象为 Workspace 内隔离副本，来源仍为用户提供的 `db.zip`，包含 1,423 条
snapshot、110 条 event、346 条 result 和 346 条 Blob。before 保持原 schema，after
只在隔离副本加入本 PR 索引；未写入 `D:\NetConsoleData-dev`。

每个请求先预热 3 次，再测 30 次；大型结果读取测 8 次。时间为实际
`JobCenterQueryService` 链路的毫秒级端到端请求，不是单条微秒级 SQL。

| 指标 | 优化前 P95 | 优化后 P95 | 结论 |
| --- | ---: | ---: | --- |
| 首次任务列表 | 1.918 ms | 1.972 ms | 小样本近似持平，未宣称普遍加速 |
| 多条件筛选 | 1.942 ms | 1.933 ms | 近似持平；近期日期+状态计划使用新增索引 |
| 任务详情（约 0.93 MB 结果） | 5.989 ms | 6.220 ms | 近似持平，未增加列表大字段读取 |
| 执行日志分页 | 1.025 ms | 0.931 ms | 小幅改善 |
| 任务结果读取 | 48.982 ms | 48.449 ms | 大结果解码链路近似持平 |

同一轮 trace 计数：列表/筛选每 30 次共 480 条语句（150 SELECT、330 PRAGMA），
详情每 30 次共 510 条（210 SELECT、300 PRAGMA），日志每 30 次 120 条 SELECT，
结果读取 8 次共 64 条（32 SELECT、32 PRAGMA）。没有发现逐任务打开连接的 N+1
结果读取；Blob-first 仍只在详情/结果路径读取正文。

生产规模隔离副本的 `EXPLAIN QUERY PLAN` 已确认近期 `status + created_time`
筛选使用 `idx_task_snapshots_visible_status_created_updated`，并对 mapping/result
关系使用已有唯一索引。两行测试 fixture 允许 SQLite 选择全表扫描，定向测试因此只
要求索引存在、结果正确；生产规模计划另行记录为本节证据。

### Blob 与关系完整性

- `PRAGMA integrity_check`：`ok`。
- `PRAGMA foreign_key_check`：0 行。
- 346/346 Blob 完成 zlib 解压、SHA-256、compressed/uncompressed byte size 校验。
- snapshot 对 result 的引用缺失：0；result 对 Blob 的引用缺失：0；orphan event：0。
- 发现 4 条历史 `task_results` 没有 snapshot、event 或 retention tombstone；它们
  是待授权清理评估的孤立历史结果，不在本轮删除，不据此修改保留策略。

### 并发锁竞争

在两个全新隔离候选上运行 6 个 writer、12 个 reader；writer 40 次、reader 80 次，
每次 writer 在事务内持锁 8 ms，busy timeout 500 ms：

| Journal | writer begin P95/P99 | reader P95/P99 | locked 次数 |
| --- | --- | --- | ---: |
| DELETE | 218.384 / 759.795 ms | 11.590 / 78.171 ms | 23 |
| WAL | 109.657 / 262.632 ms | 0.391 / 2.680 ms | 17 |

该结果说明 WAL 对读侧并发更友好，但它是隔离机制基准；本轮没有修改 Authority 的
journal、WAL/SHM、事务边界或执行参数。是否在正式运行窗口启用 WAL，仍需产品级
写入频率、恢复和运维策略审批。

### 端到端与遗留边界

- `tests/test_task_storage_optimization.py`、`tests/test_task_storage_benchmark.py`、
  `tests/test_profile_tasks_db.py`：`15 passed`。
- Ruff：PASS。
- Electron Task Center 已有真实页面/列表读回证据；当前设备过滤样本没有设备任务，
  因此详情、执行日志、结果分页的真实设备任务链路仍为 `NOT VERIFIED`。
- 当前环境未提供可按 SQLite 文件归属精确分解的 page-read bytes 计数器；报告保留
  SQL 计数、VM/计划和并发代理证据，不把 OS 缓存读写量冒充精确数据库读取量。
- 结论：SQLite + Blob-first 足以作为当前任务存储架构；本 PR 以索引和筛选下推
  收口，未引入 PostgreSQL/MySQL、数据库拆分、盲目迁移或物理压缩。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
PRODUCTION_WAL_SHM_MODIFIED=0
HKLM_MODIFIED=0
UNAUTHORIZED_DEVICE_WRITES=0
```
