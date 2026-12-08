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
