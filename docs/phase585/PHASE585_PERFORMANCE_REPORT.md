# Phase 5.8.5 Ground 性能验收

基线为 `4cb1a8ca`。同机使用同一既有隔离目录和 Run，分别调用变更前后的 Ground 原始 MESH 导出迭代器，读取样本并对排序键的紧凑 UTF-8 JSON 行计算 SHA-256。开始前核验 WAL 大小为零，计量程序使用 SQLite `mode=ro&immutable=1`，前后核对数据库、WAL 和 SHM 的大小及最后修改时间。初次使用普通只读连接时 HZL9 的 SHM 时间变化，随后统一使用不可变连接完成对照。数据库及 WAL 大小和时间在两个过程中均一致。

| 样本与 Run | 输出及可用原文 | 全 Run 原文登记读取 | 避免读取的登记行 | 基线秒数 | 本轮秒数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| HZL9 `ground_20261125_e7c1aa3cdaaa` | 6,793 / 6,793 | 2 → 1 | 15 | 0.898 | 0.861 |
| HZL10 `ground_20261122_0f7e9d778582` | 172,644 / 172,644 | 1 → 0 | 448 | 43.845 | 39.948 |

两个样本的 `EXPLAIN QUERY PLAN` 均显示被省去的查询以 `idx_ground_raw_files_run_query (site_id=? AND run_id=?)` 定位 Run，并使用临时 B-tree 按 `start_time, created_at` 排序。候选实现跳过整个额外查询，继续使用按选定事件文件 ID 的批量登记查询。HZL9 剩余一次全 Run 查询来自 ZIP 完整性核对。耗时是一次候选、一次基线的迭代与哈希对比，采样受文件缓存与同机并行负载影响。无需据此推断生产延迟。

- HZL9 样本为 `test-data/NetConsole/real-data-20261125-hz9/NetConsoleData/sites/hzdt-09`。两次输出哈希均为 `ed88f2e3a7074b8bb49ab6fc25123c5d6a7d6d8a596b1a70727649f284ccc5fa`。
- HZL10 样本为 `test-data/NetConsole/real-data-20261125-hzl10/sites/hzl10`。两次输出哈希均为 `6eb0991f720b7b06a78535e68c577549a02389567a4da16ff45aa529a468f3a2`。
- Quick Ping 只按当前目标、时间范围及游标继续读取，单次展示上限为原有 1,000 条。HZL9 样本索引中有 2 个 Quick Ping Run，HZL10 为 0。长数据窗口的自动续扫以隔离回归覆盖。
- 采集长稳、进程 RSS、Renderer 内存和启动性能由集成验收另行记录。
