# Ground Heartbeat Phase 2 SQLite 并发审计

日期 2026-12-01。定向隔离并发和 Raw 登记恢复通过。长时生产等量争用和真正强退的业务投影恢复为 PARTIAL。

- Ground 写事务经 Repository 的 `BEGIN IMMEDIATE` 入口，异常回滚，连接在退出时关闭。常规 writer busy timeout 为 10 秒，部分高频非关键写入有较短预算。连接使用 WAL，Ground 写连接应用 `synchronous=NORMAL`。交互历史查询使用只读连接及 1 秒忙等待预算。导出流程读取已登记分段，文件内容读取在 SQLite 查询结束后进行。
- Raw 与派生投影分别提交。RawStreamWriter 在关闭分段时刷新、同步并登记关闭状态。恢复入口可封闭中断的 OPEN 文件。心跳业务快照跨进程恢复与待提交丢包事件是否逐条补齐尚需单独验证。

| 场景 | 隔离实测 |
| --- | --- |
| 读事务固定在初始快照，同时写入及轮转 | 写线程完成另外 24 个分段，读事务在提交前持续看到原来 1 个分段，退出后数据库登记 25 个分段、25 条样本。事务失败数 0 |
| 读事务持有期间和释放后的 checkpoint | 持有期间 PASSIVE checkpoint 有待处理 WAL 帧，释放后全部可 checkpoint |
| 写入、分页和导出重叠 | 查询正常返回一致的阶段计数，进行中导出只消费其分段打开时的完整记录 |
| OPEN 登记中断恢复 | 模拟关闭原文件句柄时恢复 4 条。独立子进程 flush 后以 `os._exit(23)` 退出时恢复 5 条。两个场景第二次恢复均返回 0 |
| SQLite 完整性 | WAL 模式确认，`integrity_check=ok`，PASSIVE checkpoint 无 busy |

证据位于 Workspace 的 `reports/tests/ground-heartbeat-phase2-history-final.xml`。Checkpoint 仅在隔离 fixture 执行。真实历史副本只读审计，生产数据修改和数据库删除数均为 0。
