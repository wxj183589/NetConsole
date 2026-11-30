# Ground Heartbeat Phase 2 负载与资源

使用 Windows 本机回环 ICMP、隔离 SQLite 和真实 Raw 写入。负载按 100、400、800 个 IP 分别运行，持续时间以单调时钟记录。每档包含一个无响应的本机定向广播地址，其余地址为回环单播。Native 探测与 Electron 使用独立进程和测试根。

| 首轮负载 | 实测时长 | 完成结果 | 分片 | Python 峰值工作集 | 汇总刷新 P95 | 清退 |
| --- | --- | --- | --- | --- | --- | --- |
| 100 IP | 600 s | 59,978 | 2 | 79.4 MiB | 25.95 ms | PASS |
| 400 IP | 600 s | 239,199 | 7 | 91.7 MiB | 112.04 ms | PASS |
| 800 IP | 146.773 s | 114,399 | 13 | 103.3 MiB | 453.55 ms | 未记录 |

首轮 800 IP 记录在会话中断时停止，三档最终候选复跑证据保存在 Workspace 的 `reports/tests/ground-heartbeat-phase2`。汇总刷新计时包含采集锁等待和仓库写入。完成结果计数来自产品 Fleet，实际发送和接收的独立抓包计数见[探测时序报告](GROUND_HEARTBEAT_PHASE2_TIMING_REPORT.md)。

独立 Electron 长稳以产品 Backend 持续采样，并使用 CDP 和 Windows 进程接口记录资源。物理设备、现场链路和日志吞吐超出本机回环实测范围。
