# 正式数据根完整性与回放查询优化

2026-12-09 从安装器 HKLM DataRoot 读到 `D:\NetConsoleData-124`。本轮初检在正式恢复前，枚举该树的普通文件并跳过重解析点，筛取 .db、.sqlite、.sqlite3。每库检查非空 WAL 和回滚日志后，用只读 immutable 连接运行 SQLite integrity_check 和 foreign_key_check。173 个文件合计 3,193,651,200 字节，完整性均为 ok，外键违规均为 0。此计数包含根内的 staging 和保留资料。业务表核对仅使用 sites 下的活动库。正式增量事务后的核对见各自收据。

杭州 10 的 vehicle_mr_online_links 有 1,999,086 行，按 snapshot_id 回放一个快照会扫描全表。源码在现有建库入口加入单列 snapshot_id 索引，SQLite 隐含 rowid 可同时满足详情页按 id 排序。使用杭州 9 只读源的 SQLite Backup API 内存副本验证，51 次查询计时的中位数由 0.174 ms 变为 0.137 ms。相同快照的 51 行内容与顺序一致，执行计划由 SCAN 变为索引 SEARCH，完整性 ok、外键违规 0。18 项 AC MESH 详情与 MR 视图回归通过。

本轮没有在正式杭州 10 的百万行库上执行 CREATE INDEX。版本化发布前仍需用受预算约束的维护窗口核实首次创建耗时、索引占用和写入竞争。现场采集锁等待没有本轮测量值。
