# Phase 5.5 Electron 故障矩阵

75 秒预检覆盖源码 Electron、真实本地后端、模拟设备任务、历史请求和正常停止。后端独立进程强退与 Raw 回放见[恢复报告](UI_UX_PHASE5_5_CRASH_RECOVERY.md)。

Workspace `reports/tests/legacy-ui-ux-phase5-5` 保存 Ground 实时页 `ground-1920.png`、`ground-2560.png`，以及日志页两档视口截图和门禁日志。Heartbeat、MESH 和 Quick Ping 通过原生 Windows 另存，原生取消通过。Heartbeat 的同名覆盖确认和取消通过。

在隔离实例从 UI 确认正常停止，后端返回 HTTP 202。停止完成后按钮禁用，界面未发起重复请求。历史时间轴第 1 页、第 2 页和返回第 1 页均返回 HTTP 200，同一 Run 每页 25 条。第 2 页使用服务端游标，两页无重叠，返回后首屏记录一致。证据位于 Workspace `test-data/NetConsole/phase55-ground-electron-ui-matrix-r2/summary.json`。

UI 暂停与恢复在 `2fa73e2a` 上分别收到 HTTP 202。同一 Run 经历 `RUNNING → PAUSED → RUNNING`，UDP 监听保持在线。隔离实例退出后核对所属进程和端口均已释放。证据位于 Workspace `test-data/NetConsole/phase55-ground-electron-pause-resume/summary.json`。

设备版本检查的 UI 提交返回 HTTP 202。本机夹具中一台设备成功，一台认证失败，任务为 `PARTIAL_SUCCESS`。结果详情的 GET 返回 HTTP 200。点击重试失败设备后，HTTP 202 创建了仅包含失败设备的任务，结果仍为认证失败。证据位于 Workspace `test-data/NetConsole/phase55-device-electron-matrix-r2/summary.json`。完整 Ground 生命周期、后端重复提交、设备握手和超时及取消仍待验收。
