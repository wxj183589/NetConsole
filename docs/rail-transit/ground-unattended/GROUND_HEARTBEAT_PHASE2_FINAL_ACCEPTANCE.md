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
