# 地面无人值守和车载 MR 恢复核对

2026-12-09，正式根 `D:\NetConsoleData-124`。本轮逐站打开现有 SQLite 只读连接，对两个原始备份分别比对 AC 和地面文件的相对路径、长度及 SHA-256。下表使用活动站点数据，不含同根 staging 中的重复文件。

| 局点 | 地面运行 | Heartbeat 状态 | 原始文件登记 | WMesh 事件 | AC 快照（地面）| 历史会话 / 快照 / 链路（online_mr 库） |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 杭州 9 | 3 | 30 | 77 | 6,818 | 2,394 | 74 / 74 / 2,315 |
| 杭州 10 | 0 | 0 | 0 | 0 | 0 | 4,395 / 4,397 / 1,999,086 |

## 无人值守采集与归档验收（P5）

杭州 9 地面目录的 168 个非 SQLite 文件与两份备份分别逐个匹配。三个 READY ZIP 的文件 SHA-256、内部 manifest SHA-256 与数据库登记一致，所有 ZIP 成员的 CRC 均通过。正式数据已有这三次运行。回归覆盖归档查询、Heartbeat 时间窗、AC 增量及延迟、原文导出。现场设备实时采集待验。

杭州 10 两份备份各有 6 次已完成运行、4,684 项原始文件登记和 297,397 个 WMesh 事件，地面目录各约 23.45 GB，含 6.38 GB 索引库。正式地面库含 21 列车库存、42 个端点。备份 42 个端点、事件涉及的 37 个设备 UUID、原始文件关联的 42 个设备 UUID 全部无法直接关联正式设备。查询 devices 与 device_facts 后，备份 42 个端点中有 39 个含序列号和 MAC，这两个字段均未能与正式设备建立唯一一致匹配。11,146 个备份非数据库文件在正式地面目录缺失。整库回灌会把旧车载设备归属带进现有库存。这批证据保留原站和原有身份，须有可核验的设备身份映射才能纳入当前设备时间线。

## 车载 MR 历史和实时采集（P6）

杭州 9 的 AC 快照目录有 226 个非数据库文件，杭州 10 有 13,179 个。这些正式文件全部与两份备份相同。杭州 10 两备份各另有 12 个 resident 的 control.json 和 status.json，属于旧运行控制状态。现有 AC 资料记录 4,467 个有原始回显的快照采集会话。杭州 10 另外两个历史会话只有结构化观测。独立车载 MR 的任务、车辆、设备和时间段元数据缺少原件，正式新增独立车载会话为 0。原始 AC 回放的逐段解析结果来自已有版本验收。[逐项来源清单](../archive/acceptance/2026-12/MR_SESSION_RESTORE_AUDIT.md) · [历史回放验收](../release/MR_HISTORY_REPLAY_ACCEPTANCE.md)

本轮执行定向测试 `test_ground_unattended_history_archive_query`、`test_ground_unattended_ac_reconciliation`、`test_online_mr_session_state_check`、`test_online_mr_task_session_contract` 和 `test_ground_unattended_heartbeat_state`，共 65 项通过。现场 MR 加入退出、实际 RSSI 连续采集及独立会话中断恢复仍为 NOT VERIFIED。
