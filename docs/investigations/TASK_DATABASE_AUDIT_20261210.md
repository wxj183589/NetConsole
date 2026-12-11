# Task 数据库深度审计与性能优化

日期：2026-12-11（Asia/Shanghai）

状态：`PARTIAL`

## 数据源边界

用户随后提供了可核验的开发数据压缩包。本轮只提取其中的 `tasks.db` 到 Workspace 隔离目录；未提取或分析 `devices.db`、`agents.db`：

```text
DB_SOURCE_BLOCKED=0
```

未使用 `D:\NetConsoleData` 生产数据库替代。压缩包清单及本轮分析对象如下：

```text
D:\NetConsoleData-dev\sites\hzl10\db\db.zip
SHA256=CD1CB4B716CEE42C85F9138EE8250B0C0382E26B399D8879720E10924823832
entries=agents.db, devices.db, tasks.db, sidecars

D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261211\dbzip\tasks.db
SHA256=99499D442448636353B177B8173488C7E995AF48DF5967166CDCD88D30BA608D
size=148697088 bytes / 141.81 MiB
```

LIGHT 和 DEEP profiler 都使用 SQLite `mode=ro`；DEEP 在 Workspace 单文件副本上执行，没有写回 Authority。开发 Authority 未执行同步、写入、checkpoint、VACUUM、WAL/SHM 清理。

## 当前结构证据

DEEP 结果：

```text
tables=10
indexes=18
task_snapshots=1423
task_events=110
task_results=346
task_result_blobs=346
task_retention_tombstones=585
online_mr_task_sessions=0
integrity_check=ok
foreign_key_check=0 rows
```

逻辑数据结论：

- `task_snapshots.result_json` 是主要逻辑负载，1,423 行合计约 29.77 MB；p99 单行约 710 KB，最大约 942 KB。
- `task_result_blobs` 已承担 346 个结果 Blob，`task_results` 346 行；当前开发样本没有发现语义重复终态结果。
- `task_events` 仅 110 行，未发现重复 progress/log 样本或孤儿事件；当前样本不能支持“事件重复写入是当前主要瓶颈”的结论。
- 物理文件有 28,194 个 freelist 页，约 115,482,624 bytes（约 110.1 MiB）可回收空间；WAL 为 0。物理膨胀存在，但本轮不执行 VACUUM、VACUUM INTO 或替换。
- Blob-first 结构、不可变结果约束、事件按任务/sequence 索引、快照状态/类型/可见性索引均存在；未发现需要拆分 SQLite 或迁移 PostgreSQL 的证据。

完整机器输出保存在已有项目报告目录：

```text
D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261211\profile\TASKS_DB_PROFILE.json
```

## 查询计划与基准

在同一份 148 MB 隔离副本上，10 次预热后查询计划/耗时如下。耗时是本机单进程只读 SQLite 观测，不是现场 GUI 端到端延迟；样本只有一个站点，不能外推多局点。

| 场景 | 现状计划 | 平均耗时 |
| --- | --- | ---: |
| Task 列表默认可见 | `idx_task_snapshots_visible_updated`，排序末两项临时 B-tree | 0.024 ms |
| 状态筛选列表 | 仍可用可见索引，但状态条件未充分下推 | 0.059 ms |
| 任务详情 | `task_snapshots` 主键 + `task_results` 主键 | 0.013 ms |
| 日志分页 | `idx_task_events_task_sequence(task_id, sequence)` | 0.010 ms |
| 按类型/状态读取结果 | 原 `idx_task_snapshots_type_updated(task_type)` | 30.32 ms |

在隔离副本中新增候选索引：

```sql
CREATE INDEX idx_task_snapshots_site_type_status_updated
ON task_snapshots(site_name, task_type, status, updated_time DESC, task_id DESC);
```

结果查询计划改为同时命中 `site_name/task_type/status` 等值条件；候选副本加索引后 `integrity_check=ok`、`foreign_key_check=0`，该索引没有写入开发 Authority 或生产数据库。

### 同一数据集前后对比

在同一份 `deep/tasks.db` 内存副本上，先移除审计候选索引作为 before，再只添加 `idx_task_snapshots_site_type_status_updated` 作为 after；每个查询预热 10 次、正式测量 100 次。结果行数保持一致，单次请求均为 1 条主 SQL：

| 指标 | 优化前 | 优化后 | 变化 | SQL/请求 |
| --- | ---: | ---: | ---: | ---: |
| 默认任务列表（可见 10 行） | 0.0112 ms | 0.0112 ms | 持平 | 1 → 1 |
| site/type/status 任务列表（可见 5 行） | 0.0080 ms | 0.0047 ms | -41.3% | 1 → 1 |
| 任务详情 | 0.0020 ms | 0.0020 ms | 持平 | 1 → 1 |
| 日志分页 | 0.0157 ms | 0.0157 ms | 持平 | 1 → 1 |
| 任务结果读取 | 0.0413 ms | 0.0402 ms | -2.7% | 1 → 1 |

任务列表、筛选列表、任务详情、日志分页和结果读取的返回行数分别为 `10/5/1/28/50`，前后相同。`EXPLAIN QUERY PLAN` 显示筛选列表从可见性索引加临时排序，变为新的复合索引直接满足 `site_name/task_type/status`；详情继续使用任务主键，日志继续使用 `(task_id, sequence)` 索引，未引入重复查询。

SQLite Python 驱动没有提供本轮可用的逐查询 page-read/bytes-read 计数器，因此“数据库读取量”不伪造数值：记录为 `NOT MEASURED`；同一副本的页大小为 4096、基准页数为 36,303，候选索引在隔离内存副本中验证，Authority 未写入。写入阻塞也未执行并发写压测，状态为 `NOT VERIFIED`；本轮只读查询没有产生写锁。

## 本轮实施

- 将上述复合索引加入 `TaskRepository` 的幂等 schema 初始化脚本。它是可回滚的 additive index，不改表、不改数据、不改变结果 authority；旧库在下一次正常 TaskRepository 初始化时创建。
- 将 Job Center 的 `status`、`created_from`、`created_through` 条件下推到 SQL，减少筛选场景先拉取全表再由 Python 丢弃的工作量。原有 warning、搜索、设备结果内容等必须依赖 JSON/业务语义的过滤仍保留在 Python 层。
- 保留 SQLite、Blob-first 结果权威、按任务事件分页和现有 retention 边界；没有引入第二个历史库、缓存层、读写分离或破坏性压缩。

索引回滚方式是回滚代码提交并在经过明确维护授权的隔离/目标数据库中执行精确 `DROP INDEX idx_task_snapshots_site_type_status_updated`；本轮不对正式库执行回滚或删除。

## 验证

- Task Center、结果、路由、Task Repository、存储治理、事件保留、结果 rollout/maintenance/production authority、压缩和 profiler：`172 passed, 1 warning`
- Ruff：`PASS`
- `git diff --check`：`PASS`
- 生产数据库：未读取、未修改、未维护
- 开发 Authority：只读审计，`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`

## 未完成与后续

- 当前 `db.zip` 已完成 `tasks.db` 样本核对；压缩包中的 `devices.db` 和 `agents.db` 不属于本专项分析对象，未提取、未修改。
- 当前优化尚未完成真实 Electron Task Center/API 端到端交互测量；自动化查询和服务测试不能代替 GUI 验收，状态为 `NOT VERIFIED`。
- 数据库逐查询 page-read/bytes-read 计数和并发写入阻塞尚未由当前 SQLite 驱动测得，不能把本轮单进程只读耗时当作锁竞争或 IO 压力结论。
- freelist 空间只形成证据，未执行 VACUUM、候选替换或生产压缩。任何物理 compact 都必须另行建立稳定基线、外部恢复副本、完整 parity 和回滚门禁。

```text
DB_SOURCE_BLOCKED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
ELECTRON_READBACK=NOT VERIFIED
```
