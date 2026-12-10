# Task 数据库深度审计与性能优化

日期：2026-12-10（Asia/Shanghai）

状态：`PARTIAL`

## 数据源边界

用户计划指定的 `db.zip` 在 Codex 附件、Workspace 和开发数据目录中均不可访问，因此记录：

```text
DB_SOURCE_BLOCKED=1
```

未使用 `D:\NetConsoleData` 生产数据库替代。为完成不依赖该压缩包的当前结构审计，本轮只读检查了现有开发 Authority：

```text
D:\NetConsoleData-dev\sites\hzl10\db\tasks.db
SHA256=D6E8A3D6080CFBD80CEA979F2E589D944CEE64AE7535412B629D77D2C1E4AFD7
size=148697088 bytes / 141.81 MiB
```

LIGHT 和 DEEP profiler 都使用 SQLite `mode=ro`；DEEP 在 Workspace 既有任务报告目录的单文件副本上执行，没有写回 Authority。Authority 审计前后 SHA-256 一致。

## 当前结构证据

DEEP 结果：

```text
tables=10
indexes=18
task_snapshots=1425
task_events=128
task_results=348
task_result_blobs=348
task_retention_tombstones=585
online_mr_task_sessions=0
integrity_check=ok
foreign_key_check=0 rows
```

逻辑数据结论：

- `task_snapshots.result_json` 是主要逻辑负载，1,425 行合计约 29.77 MB；p99 单行约 710 KB，最大约 942 KB。
- `task_result_blobs` 已承担 348 个结果 Blob，`task_results` 348 行；当前开发样本没有发现语义重复终态结果。
- `task_events` 仅 128 行，未发现重复 progress/log 样本或孤儿事件；当前样本不能支持“事件重复写入是当前主要瓶颈”的结论。
- 物理文件有 28,187 个 freelist 页，约 115,453,952 bytes（约 110.1 MiB）可回收空间；WAL 为 0。物理膨胀存在，但本轮不执行 VACUUM、VACUUM INTO 或替换。
- Blob-first 结构、不可变结果约束、事件按任务/sequence 索引、快照状态/类型/可见性索引均存在；未发现需要拆分 SQLite 或迁移 PostgreSQL 的证据。

完整机器输出保存在已有项目报告目录：

```text
D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261210\light\TASKS_DB_PROFILE.json
D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261210\deep\profile\TASKS_DB_PROFILE.json
```

## 查询计划与基准

在同一份 148 MB 隔离副本上，10 次预热后查询计划/耗时如下。耗时是本机单进程只读 SQLite 观测，不是现场 GUI 端到端延迟。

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

结果查询计划改为同时命中 `site_name/task_type/status` 等值条件，平均耗时降为 24.76 ms，约下降 18.3%。候选副本加索引后 `integrity_check=ok`、`foreign_key_check=0`；该索引没有写入开发 Authority 或生产数据库。

### 同一数据集前后对比

在同一份 `deep/tasks.db` 内存副本上，先移除审计候选索引作为 before，再只添加 `idx_task_snapshots_site_type_status_updated` 作为 after；每个查询预热 10 次、正式测量 100 次。结果行数保持一致，单次请求均为 1 条主 SQL：

| 指标 | 优化前 | 优化后 | 变化 | SQL/请求 |
| --- | ---: | ---: | ---: | ---: |
| 默认任务列表 | 0.0184 ms | 0.0176 ms | -4.3% | 1 → 1 |
| site/type/status 任务列表 | 0.1714 ms | 0.1125 ms | -34.3% | 1 → 1 |
| 任务详情 | 0.0067 ms | 0.0067 ms | 持平 | 1 → 1 |
| 日志分页 | 0.0161 ms | 0.0158 ms | -1.9% | 1 → 1 |
| 任务结果读取 | 0.0471 ms | 0.0460 ms | -2.3% | 1 → 1 |

任务列表、任务详情、日志分页和结果读取的返回行数分别为 `12/200/1/23/50`，前后相同。`EXPLAIN QUERY PLAN` 显示筛选列表从原 `idx_task_snapshots_type_updated` 加临时排序，变为新的覆盖索引直接满足 `site_name/task_type/status`；详情继续使用任务主键，日志继续使用 `(task_id, sequence)` 索引，未引入重复查询。

SQLite Python 驱动没有提供本轮可用的逐查询 page-read/bytes-read 计数器，因此“数据库读取量”不伪造数值：记录为 `NOT MEASURED`；同一副本的页大小为 4096、基准页数为 36,303，候选索引在隔离内存副本中验证，Authority 未写入。写入阻塞也未执行并发写压测，状态为 `NOT VERIFIED`；本轮只读查询没有产生写锁。

## 本轮实施

- 将上述复合索引加入 `TaskRepository` 的幂等 schema 初始化脚本。它是可回滚的 additive index，不改表、不改数据、不改变结果 authority；旧库在下一次正常 TaskRepository 初始化时创建。
- 将 Job Center 的 `status`、`created_from`、`created_through` 条件下推到 SQL，减少筛选场景先拉取全表再由 Python 丢弃的工作量。原有 warning、搜索、设备结果内容等必须依赖 JSON/业务语义的过滤仍保留在 Python 层。
- 保留 SQLite、Blob-first 结果权威、按任务事件分页和现有 retention 边界；没有引入第二个历史库、缓存层、读写分离或破坏性压缩。

索引回滚方式是回滚代码提交并在经过明确维护授权的隔离/目标数据库中执行精确 `DROP INDEX idx_task_snapshots_site_type_status_updated`；本轮不对正式库执行回滚或删除。

## 验证

- Task Center/结果/路由定向回归：`99 passed, 1 warning`
- Task Repository、存储治理、事件保留、结果 rollout/maintenance/production authority、压缩和 profiler：`86 passed`
- Ruff：`PASS`
- `git diff --check`：`PASS`
- 生产数据库：未读取、未修改、未维护
- 开发 Authority：只读审计，`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`

## 未完成与后续

- `db.zip` 原始来源仍为 `DB_SOURCE_BLOCKED`；若用户补充该文件，需在相同 profiler 和查询计划框架下重新核对，不能把 HZL10 开发库结论升级为用户样本结论。
- 当前优化尚未完成真实 Electron Task Center/API 端到端交互测量；自动化查询和服务测试不能代替 GUI 验收，状态为 `NOT VERIFIED`。
- 数据库逐查询 page-read/bytes-read 计数和并发写入阻塞尚未由当前 SQLite 驱动测得，不能把本轮单进程只读耗时当作锁竞争或 IO 压力结论。
- freelist 空间只形成证据，未执行 VACUUM、候选替换或生产压缩。任何物理 compact 都必须另行建立稳定基线、外部恢复副本、完整 parity 和回滚门禁。

```text
DB_SOURCE_BLOCKED=1
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
ELECTRON_READBACK=NOT VERIFIED
```
