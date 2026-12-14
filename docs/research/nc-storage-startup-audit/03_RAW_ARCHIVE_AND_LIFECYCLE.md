# 03 Raw、Archive 与生命周期审计

## 生命周期总览

```mermaid
flowchart LR
  A[采集 / 导入] --> R[Raw active]
  R --> I[SQLite index / structured facts]
  R --> C[封口 / hash / size / manifest]
  C --> Z[READY archive]
  I --> Q[当前查询 / 历史索引]
  R --> P[parsed / aggregate projection]
  P -.可重建但需证据.-> Q
  Z --> H[流式历史读取 / 导出 / 恢复]
```

架构文档把 Raw/READY archive 作为证据层，把 SQLite 作为索引、当前态或结构化事实层；归档只有在 manifest、成员、大小、hash 和 READY 状态验证后才获得历史 authority。active 与 archive 共存时必须去重，不能把压缩文件存在误认为原始文件已可删除。

## Ground / Heartbeat

- `ground_unattended/active/<date>/**` 保存 Fleet Ping、Syslog、AC snapshot、timeline 和运行事件的活动原始流。
- `index.sqlite` 保存 raw file 登记、运行/恢复状态、结构化事件、heartbeat projection、summary、correlation 和 Quick Ping 状态。
- `archives/<run_date>_ground_unattended.zip` 仅在封账、校验和 manifest READY 后作为历史证据来源。
- Heartbeat 恢复使用每个 Raw segment 的行/字节 checkpoint，只回放未提交后缀；这是有界恢复设计，但首次 tick 仍需要逐 segment 检查。

既有 HZL10 样本报告显示 Fleet Ping NDJSON 约 17.12 GB，而对应 GZIP 约 0.402 GB，且原件仍保留；这体现恢复安全与磁盘占用之间的明确权衡。该样本不能作为当前保留策略的全局容量结论。

## Quick Ping

`QuickPingService.__init__` 在 `quick_ping.py:330-400` 同步执行 `_cleanup_stale_parts()` 和 `_restore_runs()`。前者递归搜索 `quick_ping/**/*.part`；后者先从 SQLite 取最多 `MAX_RETAINED_QUICK_PING_RUNS=500`，随后仍遍历 `*/runs/*.json` 全部 manifest，解析、排序、修复中断状态并可能回写 manifest、run 和 event。

正确的 authority 解释是：NDJSON segment 是原始采样证据；manifest 负责运行恢复和文件元数据；SQLite 保存运行状态、stats、target runtime、events 等结构化可查询信息。三者并存有合理性，但恢复路径不应每次把所有历史 manifest 重新变成启动工作集。

## MESH

MESH 目录至少包含 `raw/`、`parsed/*.mesh.sqlite`、aggregate `mesh.sqlite` 和 `catalog.sqlite`。registry 已把 source detail/aggregate 中的 historical fact 与 derived projection 分开，但服务仍需要用 source identity、fingerprint、解析版本和 rebuild contract 证明可重建。

`MeshCatalogIndexService` 的 rebuild 先枚举 profile 和 aggregate `source_files`，随后读取 source detail 计算 stats；`MeshAnalysisQueryService` 的首次 summary/session 查询会调度 backfill，TEST 模式可直接 `rebuild_now`。这会把目录型历史扫描放到首次访问的邻近时间点，应改成可观测、可取消、低优先级的增量任务，而不是在本轮直接删除任何 parsed/aggregate。

## Online MR

每个 session 具有 `raw/`、`parsed/`、`session_meta.json` 以及运行时输出/日志。raw 是来源证据候选，parsed 保存查询所需的 measurement/event 和 projection，metadata 是会话生命周期 authority。当前 `OnlineMrQueryService.list_sessions()` 遍历所有 session 目录、读取 metadata、排序后按 limit/offset 切片；这不是物理文件损坏问题，而是历史目录增长下的分页问题。

## 生命周期风险

| 风险 | 现象 | 处理原则 |
| --- | --- | --- |
| active + gzip/ZIP 共存 | 原件与压缩副本同时占用 | 先登记、校验、双读对账，再按 owner 策略回收 |
| Raw 与 parsed/aggregate 重复表达 | 事实与派生层语义混杂 | 由 source_id/hash/解析版本定义 authority，派生层 fail-closed |
| manifest 与 SQLite 运行态分叉 | 重启需要兼容两个来源 | 以活动 run 保护与幂等恢复为优先，记录冲突而非静默覆盖 |
| 未知备份/历史目录 | 可能含回滚或唯一事实 | `UNKNOWN_PROTECT`，不按文件年龄自动清理 |

本轮没有执行 retention、压缩、删除、迁移、WAL checkpoint 或归档写入。

