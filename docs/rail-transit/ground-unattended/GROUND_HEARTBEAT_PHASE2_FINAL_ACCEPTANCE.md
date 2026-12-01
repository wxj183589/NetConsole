# Ground Heartbeat Phase 2 验收

| 主题 | 证据 |
| --- | --- |
| 现状盘点 | [缺口审计](../../investigations/ground-heartbeat-phase2/GROUND_HEARTBEAT_PHASE2_GAP_AUDIT.md) |
| 实际发送和毫秒超时 | [原生时序与抓包](GROUND_HEARTBEAT_PHASE2_TIMING_REPORT.md) |
| 事件乱序和有效状态时间 | [状态机](GROUND_HEARTBEAT_PHASE2_STATE_MACHINE_REPORT.md) |
| 历史游标和 CSV／JSON 对账 | [历史完整性](GROUND_HEARTBEAT_PHASE2_HISTORY_INTEGRITY.md) |
| WAL、并发与崩溃间隙 | [SQLite 审计](../../investigations/ground-heartbeat-phase2/GROUND_HEARTBEAT_PHASE2_SQLITE_AUDIT.md) |
| 实时负载与长时间资源 | [性能](GROUND_HEARTBEAT_PHASE2_PERFORMANCE.md) |
| 源码 Electron 双视口 | [桌面验收](GROUND_HEARTBEAT_PHASE2_ELECTRON_ACCEPTANCE.md) |

真实历史抽查使用隔离只读副本。现场设备配置未改动。`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。

阶段结果为 PARTIAL。原生发包和 1000 ms 超时通过本机回环实测，系统墙钟跳变与内核缓冲边界仍待验证。乱序及主备状态机的定向回归通过。48 分段、两条 Run、CSV／JSON 对账、SQLite WAL 并发与 Raw 崩溃重建均有隔离证据。异常退出后待投影 Heartbeat 状态与事件尚未自动对账。

源码 Electron 双视口、实际 60 分钟运行、停止和重启已取得证据。Renderer 内存稳定性失败，原生导出尚未验收。800 IP 回环运行达 10 分钟，首次停止未排空压缩队列，重试成功。GitHub main 保留原基线，等待关键验收缺口解决。

Full Gate 11 个套件通过。代码候选为 `1f5e71b4`，目录包冒烟核对仅补充验收文档后的 `4aec5264`。Python 6070 项通过、3 项跳过，Renderer 1700 项、Electron 343 项、架构 12 项和 Main Contract 12 项通过。冒烟产物位于仓库构建目录。
