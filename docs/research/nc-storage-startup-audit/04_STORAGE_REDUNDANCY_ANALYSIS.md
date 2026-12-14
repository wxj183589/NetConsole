# 04 存储冗余与空间放大分析

## 判定口径

“内容相似”不自动等于可删除。Raw、结构化事实、当前态、趋势、索引、manifest、备份和导出可能拥有不同 consumer、恢复要求和生命周期。以下结论是静态架构判断；没有用当前真实数据计算重复字节或 SHA-256 重复率。

## 分层比较

| 领域 | 同源层 | 设计意图 | 当前审计判断 |
| --- | --- | --- | --- |
| Ground Heartbeat | NDJSON active / GZIP / READY ZIP / `index.sqlite` / summary | 原始回放、重启恢复、快速查询、历史导出 | 有意分层；GZIP 与原件同时保留造成显著容量放大，回收必须等待双读和 READY 契约 |
| Ground Quick Ping | segment NDJSON / manifest JSON / SQLite runs-stats-events | 原始历史、运行恢复、列表与统计 | 语义重叠较多；manifest 全量扫描说明 metadata index 尚未完全取代文件枚举 |
| MESH | raw / source-detail SQLite / aggregate SQLite / catalog SQLite | 原文保真、解析事实、聚合查询、首屏索引 | aggregate/catalog 主要是派生层，但 registry 只允许在 source identity 与 rebuild parity 证实后回收 |
| Online MR | raw / parsed SQLite / session_meta / view/current tables | 重新解析、历史图表、会话生命周期、运行态 | raw 与 parsed 不是简单副本；session metadata 需要独立保留，列表查询未用 catalog |
| devices | current / bounded Recent10 / domain history | 当前业务 + 有界有效变化 | 业务去重已明确，不能重新引入外部 HistoryStore 作为第二 authority |
| tasks | snapshot / event / result / blob | 当前任务、事件尾部、不可变结果 | `task_result_blobs` 是结果 body authority；snapshot 不能替代生产事件 |

## 重点空间放大

### Ground Raw + 压缩副本

既有 HZL10 样本中 Fleet Ping NDJSON `17,121,201,451 B`、GZIP `401,986,257 B`，压缩文件约为原件的 2.35%，但原件仍保留。这样做提高恢复安全，却使封口后的物理占用接近“原件 + 压缩件”；应把容量统计拆成 `active_raw`、`ready_compressed`、`retained_original` 和 `index`，而非只看压缩后大小。

### Quick Ping manifest + SQLite

同一个 run 的状态/时间/目标信息可能同时存在 manifest、`quick_ping_runs`、`quick_ping_stats`、`quick_ping_target_runtime` 和 events 中。其合理性在于 SQLite 支持事务查询、manifest 支持文件恢复；风险在于恢复代码需要扫描所有 manifest，且不同来源可能出现状态差异。下一阶段应先定义字段 authority 和一致性检查，再讨论 compact。

### MESH 多级解析库

raw 是重新解析的保底；source-detail 解决单源查询；aggregate 和 catalog 解决跨源列表/统计。若 aggregate 仅保存可重建投影，可按 source fingerprint 做版本化替换；但 registry 中的 historical fact 表仍受保护，不能因 aggregate “看起来重复”而删除。

### Online MR raw + parsed

parsed SQLite 可能包含从 raw 解析后的完整 measurement/event；raw 仍支持重新解析和审计。必须以 `source_id + content_sha256 + parser version` 做去重/可重建依据；当前静态审计没有证据证明所有 session 的 parsed 库都已与 raw 完整对账，因此不提出回收。

## 优先量化矩阵

下一次受控 benchmark 应按以下字段出表：

| 字段 | 目的 |
| --- | --- |
| source identity / hash | 区分真正重复与不同版本来源 |
| raw bytes / compressed bytes / SQLite bytes | 计算各层比例 |
| row count / fact count / event count | 识别 payload 与 projection 的放大 |
| WAL/SHM bytes / page count / freelist | 识别 SQLite 物理膨胀 |
| active/archive coexistence days | 识别保留窗口造成的临时放大 |
| rebuild time / consumer parity | 判断派生层是否具备回收条件 |

## 结论

当前最小风险方案是“保留 authority，压缩和索引治理优先，派生层版本化和可重建性证据先行”。不建议在没有真实 workload/容量基线前更换存储引擎或批量删除任何层。

