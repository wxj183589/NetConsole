# 定向数据库性能

在同一台 Windows 主机、相同的隔离 SQLite fixture 上，通过 GroundUnattendedRepository 的事务跟踪计数。一个原始分段、64 个不同 MR、一个批次，每个实体一个最新状态。用同一批次再次运行测量幂等性。

| 操作 | 改造前 SELECT / 影响行 | 改造后 SELECT / 影响行 |
| --- | --- | --- |
| 首次应用 64 个样本 | 65 / 65 | 1 / 65 |
| 重放同批 | 1 / 1 | 1 / 0 |

SQLite 按主键 UPSERT 内的顺序条件防止旧分段覆盖新状态。原始文件游标、状态、异常和恢复事件一起提交。测量覆盖 Repository 写入事务，未包含网络或页面耗时。回归入口为 test_duplicate_projection_batch_skips_writes_and_entity_selects。

现场 AC 访问次数、解析单事件 SQL、缓存命中率、名称/LLDP/设计更新耗时、P50/P95/P99 及驻留内存须记录采样窗口和负载，尚未取得现场数据。

## AP 上下文与 AC 详情

在隔离 SQLite 上对 AP 上下文查询启用 SQLite trace。2 个 MAC 的首次加载执行 11 次 SELECT，连续热查及查询其子集均为 0 次 SELECT。该样本使用空身份索引，包含版本一致性读取。AC 详情同一页连续查询使用 1 次详情查询。生产数据中的命中、多候选和并行写入负载仍需单独测量。

1,001 个 MAC 的独立内存基准中，首次合批耗时 47.04ms，1,000 次热查中位耗时 1.036ms，底层模拟解析共调用一次。

## 2026-12-08 杭州 10 号线候选冷启动与热查询

在 hzl10 单库上取 128 个不同的有效 Radio/BSSID 或 H3C 派生别名，逐键循环查询 8,192 次。原组装候选冷读返回 identity_index_stale，128 个键均未确认身份。对隔离单库调用现有 ensure_index 后用时 216.77 ms，随后冷加载 63.31 ms，执行 20 次 SELECT，128 个键全部确认。热查询 8,192 次全部命中正确身份，SQL 和写入次数均为 0，P50、P95、P99 分别为 5.6、5.8、6.1 微秒。该测量使用单进程 Core 服务对象，未包含 IPC、现场采集或长时间运行开销。

证据见 Workspace 的 test-data/NetConsole/domain-evidence-01a2524b/v124-context-perf.json 和 v124-context-perf-refreshed.json。正式库启动与局点切换仍需核验实际入口的自动恢复。
