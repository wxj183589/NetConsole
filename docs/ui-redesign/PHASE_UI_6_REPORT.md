# Phase UI-6 地面无人值守与车载 MR

状态 **PARTIAL**。地面无人值守实时工作台增加到既有归档回放与车载 MR 的导航，遵循原有功能权限。

- Electron 在隔离回放环境打开实时工作台、归档回放与车载 MR 路由。读取一条存量归档和运行记录，打开归档汇总并核对 Syslog 字段。双分辨率截图位于 Workspace 的 `reports/tests/ui-6`。
- Renderer 64 项、Python 46 项及 Vue TypeScript 通过。
- Electron 切换 Heartbeat、快 Ping、Syslog 和时间轴标签。正式 API 返回 10 条 Heartbeat 目标和 33,230 条历史记录。快 Ping、当前 Syslog 和车载 MR 最近会话在本局点返回 0 条。接入变化、丢包和长期趋势的连续现场验收待执行。
