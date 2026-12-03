# Stage 4.1 最终验收

**PARTIAL，等待最终验收。** 五类只读任务实机执行、受限的实验配置下发和恢复、工作台主流程及完整门禁通过。

| 验收项 | 结果 |
| --- | --- |
| 连接 | AC、SW 实际 SSH 登录通过。FIT-AP 初次 Telnet 认证失败，经虚拟 AC 启用远程控制台后登录通过。 |
| 真实只读采集 | AC、SW、FIT-AP 配置备份与诊断成功。SW 光衰 55 条、LLDP 邻居 2 条，AC 独立光衰流程写入 1 条 FIT-AP 记录。AC、SW 自定义只读采集成功。 |
| 受限配置下发 | 仅限隔离实验 H3C SSH 交换机的可逆运行态 sysname。真实 Worker 完成预览、备份、下发、读回校验、重复提交拒绝，以及独立恢复任务。原名 sw1 已读回。 |
| 资格预检与历史 | 查询同一局点存量设备及设备级结果，支持精确身份、筛选与跨页排序。提交重验范围与当前资格。可达性在 Worker 连接阶段检查。历史序列号、MAC 仅匹配任务当时保存的字段。 |
| 日志导出 | 实际诊断任务经 Export Worker 生成设备过滤 CSV，从 Artifact 下载并校验内容。 |
| Electron | 真实源码 Electron 在 1920×1080 与 2560×1440 渲染视口验证任务结果、日志及导出入口、预检、实际配置差异和独立窗口刷新。 |
| Functional Full Gate | PASS，十套通过。Python 6103 通过、3 跳过，Renderer 1717、Electron 345、Architecture 12、Main Contract 12。覆盖 TypeScript、构建、Ruff、Workspace、文档和 Git Diff。包验证不适用。 |

门禁代码提交为 `f0f5e9ef5f6949afae251bfb9d9ce630a45f5a9f`，收尾提交只更新 Markdown。产品和 DevStatus 从 Stage 4 基线延伸，专项分支为 `codex-A/ui-stage41-task-execution`，版本 1.5.21。

证据位于 Workspace 的 `reports/tests/ui-stage41-task-execution`。主要文件为 `live-device.json`、`fit-ap-access.json`、`ac-and-log-export.json`、`config-deployment-live.json`、`electron-results.json`、`workbench-1920.png`、`workbench-2560.png` 和 `full-gate-f0f5e9ef.log`。

普通产品通用配置下发未实现。多设备配置下发、配置动作的取消与失败重试、故障后自动回滚实机演练、真实桌面 A→B→A 多窗口切换、原生 Save As 最终落盘和本轮长时资源释放未完整验收。命令超时和取消的专项覆盖以自动化为准，现场生产设备为 NOT VERIFIED。FIT-AP 实验远程控制台保留开启用于接入。

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`，长期真实开发数据写入为 0。保留专项 Worktree、实验数据与验收记录。
