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
