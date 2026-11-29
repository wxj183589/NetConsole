# Phase 5.5 SQLite 锁竞争审计

在 Phase 5.4 停止并重启后的隔离库中复现查找退化。原查询 `site_id=? AND dedup_key=?` 只按站点遍历时间索引，WMESH 每条投影的去重查找在 `BEGIN IMMEDIATE` 之后执行。补上 `dedup_key <> ''` 后，SQLite 使用现有部分索引，按站点和键定位。涉及批量 WMESH、单条控制事件及时间轴投影。索引、数据库结构和事务原子性均沿用现有实现。

| 路径 | 数据库与访问方式 |
| --- | --- |
| Listener 和 Raw 文件 | Listener 接收并入队。Raw Writer 写文件，Raw 元数据线程以独立连接登记 Ground 索引。 |
| Parser、WMESH 和时间轴 | Parser 批次写 Ground 索引，派生事件与 Raw 检查点同一事务提交。 |
| Heartbeat、Quick Ping | 各自后台服务写 Ground 索引，原始时序数据写独立文件。 |
| 压缩 | 文件 IO 和校验在登记事务外，Ground 索引登记及压缩健康事件沿用短等待上限。 |
| Ground 历史和导出 | 历史查询使用只读仓库。导出进程流式读取索引和归档。 |
| 设备任务 | 操作任务及结果使用设备任务服务和相关存储，与 Ground 压测并发运行。 |
| 数据库维护 | 独立维护入口，本轮混合场景未执行维护。 |

通过 `NETCONSOLE_GROUND_SQLITE_DIAGNOSTICS=1` 采集慢事务与失败事务，记录调用方、连接标识、线程、数据库、等待、持锁和提交耗时。仅记录事务元数据，不记录 SQL 参数、设备凭据或配置。首次显式写锁超时由 Phase 5.4 的 AC 无数据状态更新报告。现有 Phase 5.4 日志只记录失败的等待方，无法追溯当时每次等待的持锁者。当前已复现的在锁内站点扫描是可验证的竞争放大因素。

SQLite 自动 checkpoint 未单独计时，提交耗时包含 SQLite 内部工作及连接释放。
