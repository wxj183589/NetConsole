# Phase 5.7 设备任务故障矩阵

状态：**PARTIAL**。本表只把本轮实际执行的自动化测试记为 PASS；没有测试证据的场景不推断通过。

| 场景 | 状态 | 证据/缺口 |
| --- | --- | --- |
| SSH/Telnet 设备域定向测试 | PASS | 与设备管理、任务中心和终端测试合计 199 项通过 |
| 认证失败结果分类 | PASS | 专项 Fake 连接测试覆盖认证失败保留为 `auth_failed` |
| SSH/Telnet 主备地址与协议回退次序 | PASS | 专项测试核对 primary/backup 与 SSH/Telnet 目标顺序 |
| 连接后取消并阻止后续回退 | PASS | 专项测试确认关闭会话且不尝试备用目标 |
| 已连接后的命令异常停止地址回退 | PASS | 共享连接 helper 默认不重试已建立会话的操作失败，测试确认不重放命令 |
| 只重试失败设备，保留原任务 ID | PASS | 现有任务中心定向回归通过，成功设备不重复执行 |
| SSH 连接拒绝/超时/KEX/Host Key 完整矩阵 | NOT RUN | 本轮未完成全部隔离故障注入 |
| 设备主动断开与多设备部分成功 | PARTIAL | 有既有定向覆盖，完整协议矩阵仍未完成 |
| FIT-AP Telnet 登录和 Console | NOT VERIFIED | 未连接设备 |
| 真实设备只读连接 | NOT RUN | 本轮未连接真实设备 |
| COM USB 端口占用/拔出/物理波特率 | NOT VERIFIED | Fake Serial/loopback 不能替代硬件 |
| 无孤儿 Worker、Socket、子进程完整盘点 | NOT RUN | 本轮未执行并发/取消压力后资源快照 |

本轮验证命令：

```powershell
.venv\Scripts\python.exe -m pytest tests/test_device_connection.py tests/test_device_task_center.py tests/test_device_management_web_api.py tests/test_terminal_serial.py tests/test_terminal_transports.py tests/test_terminal_workspace.py
```

最终设备及连接共享消费者命令结果：281 passed，17 warnings，85.15 秒。Python Full Gate 为 6,004 passed、3 skipped、1 failed、35 warnings；唯一失败是既有 Phase 5.6 文档布局文件名，见 [验收汇总](UI_UX_PHASE5_7_ACCEPTANCE.md)。Renderer/Electron/TypeScript/Architecture/Main Contract 共享消费者验证亦见该报告。
