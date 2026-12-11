# Task DB 性能验收最终报告

更新时间：2026-12-11
对应 PR：#140
结论：`PARTIAL`

## 数据源与安全

本轮使用用户提供的开发数据包：

```text
源文件：D:\NetConsoleData-dev\sites\hzl10\db\db.zip
SHA256：CD1CB4B716CEE42C85F9138EE8250B0C0382E26B399D8879720E10924823832
分析对象：tasks.db
隔离副本：D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261211\dbzip\tasks.db
副本 SHA256：99499D442448636353B177B8173488C7E995AF48DF5967166CDCD88D30BA608D
大小：148,697,088 bytes / 141.81 MiB
```

压缩包中的 `devices.db`、`agents.db` 和 sidecar 未提取、未分析。Profiler 通过 SQLite `mode=ro` 运行；没有写入开发 Authority，没有访问生产数据库，没有执行同步、checkpoint、VACUUM、WAL/SHM 清理。

```text
DB_SOURCE_BLOCKED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
```

## 样本审计

| 指标 | 结果 |
| --- | ---: |
| 表 / 索引 | 10 / 18 |
| task_snapshots | 1,423 |
| task_events | 110 |
| task_results / task_result_blobs | 346 / 346 |
| tombstones | 585 |
| integrity_check / foreign_key_check | `ok` / `0` |
| 状态分布 | COMPLETED 1,341；FAILED 69；CANCELLED 13 |
| 最大快照结果字段 | 942,204 bytes |
| p99 快照结果字段 | 710,379 bytes |
| WAL / SHM | 0 / 32,768 bytes |

样本只有 `hzl10` 一个站点，因此多局点隔离仍为 `NOT VERIFIED`。freelist 约 110.1 MiB，仅记录为物理膨胀证据，本轮不压缩或替换数据库。

## 查询基准

在同一隔离副本的内存 SQLite 连接中，先执行原查询，再添加候选复合索引 `idx_task_snapshots_site_type_status_updated`；每项预热 10 次，正式测量 200 次。以下是查询级数据，不是 Electron 端到端延迟：

| 指标 | 优化前 | 优化后 | SQL 次数 |
| --- | ---: | ---: | ---: |
| 首次任务列表（可见 10 行） | 0.0112 ms | 0.0112 ms | 1 → 1 |
| 多条件筛选（可见 5 行） | 0.0080 ms | 0.0047 ms | 1 → 1 |
| 任务详情 | 0.0020 ms | 0.0020 ms | 1 → 1 |
| 执行日志分页 | 0.0157 ms | 0.0157 ms | 1 → 1 |
| 任务结果读取 | 0.0413 ms | 0.0402 ms | 1 → 1 |

查询计划显示多条件筛选由可见性索引加临时排序改为命中 `site_name/task_type/status/updated_time/task_id` 复合索引。SQLite 驱动未提供逐查询 page-read/bytes-read 计数，本轮不填充数据库读取量；并发锁等待未做压力测试。

## 实施与保留边界

- Job Center 已将 `status`、创建时间范围等可下推条件交给 SQL；依赖 JSON/业务语义的过滤仍保留在 Python 层。
- TaskRepository 以幂等初始化方式增加复合索引；不改表、不删除历史、不改变结果权威。
- 保留 SQLite、Blob-first 结果、事件分页和既有保留策略：Netconfig 单次任务原始数据默认一个月，设备管理历史保留两次有效变动，轨旁 AP 问题记录长期保留。
- 未迁移 PostgreSQL/MySQL，未引入缓存或读写分离，未因文件体积执行 VACUUM。

## 验证结论

- 定向 Task DB / Task Center / Repository / retention / result / profiler 测试：`172 passed, 1 warning`。
- Ruff：`PASS`；`git diff --check`：`PASS`。
- 真实 Electron Task Center 首次加载、筛选、详情、日志、结果、重复开关和后端查询计数：`NOT VERIFIED`。
- 数据库读取量、并发锁等待和多局点样本：`NOT VERIFIED`。
- PR 旧 CI 失败来自旧基线的共享门禁问题；本报告不将旧失败伪装为通过，也不擅自合并或强推。

详见 [任务数据库审计记录](../investigations/TASK_DATABASE_AUDIT_20261210.md) 及 Workspace profiler JSON。
