# R3 任务调度报告

新增 `GroundTaskScheduler`，按 HEARTBEAT、QUICK_PING、AC_POLLING、ARP_REFRESH、SYSLOG_PARSE、CONFIG_BACKUP、CONFIG_RESTORE、REPORT_EXPORT、HISTORY_ARCHIVE、DEEP_ANALYSIS、GROUND_ORCHESTRATION 分域保存有界优先队列。每项任务具备 task id、类型、优先级、创建时间、状态、重试计数、错误码、错误信息和 owner。

已实现：容量拒绝、同域去重、取消、单次执行、失败计数和快照。取消项立即释放队列容量；运行中取消不会在回调结束后被误标为完成。去重键独立保存，不占用错误字段。

Ground 无人值守正式入口的 start、pause、resume、stop 与 stop-and-archive 请求现在先进入有界 `GROUND_ORCHESTRATION` 队列，再由现有 Supervisor 线程调用 `run_once()` 并处理 Parent 命令。Supervisor 仍负责既有 Child 停止、Drain、Finalization、READY Archive 和恢复流程。Scheduler 队列及 task id 只用于进程内 admission/dispatch，不替代持久 run/operation；Backend 重启仍从 Repository 恢复。

ARP 手动、启动和自动刷新请求先进入有界 `ARP_REFRESH` 队列，由既有单线程 ARP executor 执行实际采集。Scheduler 只负责准入和同源去重，不改变 Raw、身份索引及失败快照语义。

定向回归覆盖优先级顺序、容量释放、取消、失败统计和正式 Ground start/stop 的真实 HTTP 入口。`worker_count=0` 表示 Scheduler 不创建专属常驻 Worker；实际编排回调由受管 Supervisor 线程执行，不能用该计数代替是否完成生产接线的判断。
