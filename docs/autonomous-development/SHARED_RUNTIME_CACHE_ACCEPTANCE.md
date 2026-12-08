# 共享运行态专项验收

| 验收范围 | 证据和结果 |
| --- | --- |
| 身份入口与核心上下文 API | 8e05d984、6183d42f。后台合批、重复查询复用已有结果的单元用例通过 |
| Syslog 原始回放、元数据背压、压缩校验、心跳停止和异常退出 | test_udp_syslog_reliable_spool.py、test_ground_heartbeat_phase21_recovery.py、test_ground_unattended_heartbeat_resident.py，三文件合计 66 项通过（增加重复批次回归之前） |
| 心跳批次重复执行 | 64 实体批次回放影响零行，见 DATABASE_QUERY_PERFORMANCE.md |
| 光衰成功、变化历史、侧别、失败保值、关闭并重新打开 SQLite | test_optical_retention.py，独立端点读数和两侧采集时间经断言核验 |
| 每个实时消费者的 SQL 次数 | 按下表局部验证。生产持续负载仍待现场测量 |
| 双侧光衰缓存通知和失败新鲜度 | 事务提交成功、回滚、外部写入三种情况需分别验证 |

历史候选 Electron 的结果不能代替以上各项。各项保留自己的验收状态。

## 本轮定向验证

| 范围 | 结果 |
| --- | --- |
| 不同进程共享 Core | 两个独立 Python 进程通过本地 Uvicorn 依次请求，返回相同快照版本及内容 |
| Ground 与 AC Mesh-Link 调用 | Ground Syslog 与地面应用共享 Core Current AP 缓存。AC Mesh-Link 按 Peer 合同读取。Ground、身份与组织组合回归 68 项通过，AC Mesh-Link 12 项通过 |
| AC 详情缓存 | 35 项通过。详情分页基于 AC 和 AP 稳定标识，缓存随数据库或 WAL 变化作废 |
| 刷新与恢复 | 定向模拟加载异常后观测到 STALE，后续请求恢复 READY。SQLite trace 结果见 DATABASE_QUERY_PERFORMANCE.md |
| 现场验收 | 持续设备采集、完整 Electron 候选版、全部 MESH 历史消费者的跨进程切换待验收 |

## 2026-12-08 最新候选复核

光衰定向 7 项通过，包括回滚、失败保留有效值、跨仓储读取、双侧独立和重启恢复。缓存版本在读取时检查，独立主动推送及现场持续运行仍待验收。
