# Ground Heartbeat Phase 2.1 源码 Electron 验收

隔离源码 Electron 在 1920×1080 和 2560×1440 视口验证回环实采、主备 MR 切换、离线、历史回放和缩放。两轮停采后，运行时探测进程、待处理监测请求和 WebSocket 计数均为零。两个验收实例已退出，专用端口已释放。完整最终源码的一致双轮长稳仍需复验，第一轮启动早于恢复后端定稿。

Windows 原生 CSV 和 JSON 分别通过保存、取消和覆盖。隔离回放的 A→B→A、刷新和重新进入通过，真实双局点历史的缺口见[回放验收](GROUND_HEARTBEAT_PHASE2_1_HISTORY_ACCEPTANCE.md)。内存趋势和证据见[内存报告](GROUND_HEARTBEAT_PHASE2_1_RENDERER_MEMORY_REPORT.md)。
