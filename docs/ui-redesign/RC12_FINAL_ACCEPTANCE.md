# RC-1.2 阶段验收

状态为 `PARTIAL`。以 `8506b8da` 为基线在 `codex-A/rc-1` 开发，DevStatus 使用 `codex-A/legacy-ui-ux`。

| 专项 | 状态 | 本轮结果 |
| --- | --- | --- |
| MESH 解析 | PASS | 10 万、50 万、100 万行逐记录摘要与基线一致。百万行解析从 50.241 秒降至 34.789 秒，87 项定向测试通过。 |
| MESH 分析 | PARTIAL | 三档质量报告摘要一致。百万行概览、分页、筛选、三种 XLSX、源码 Electron 导入和 RSSI 缩放已取得合成证据。AP 关联准确率与跨图联动仍待验。 |
| 工作台加载 | PASS | 同局点刷新失败保留旧结果，原位重试成功。其他页面的加载根因和统一恢复仍待验证。 |
| 光衰配置 | PASS | 系统默认 −13.99 dBm，保存在数据根下的 `config/settings.json`。轨旁 AP、FIT-AP/AC 光模块、设备档案、采集及业务视图采用配置与服务端判定。源码 Electron 验证保存、重新打开、手动重新启动后回读、恢复默认及轨旁动态生效。后端 445 项、轨旁前端展示 33 项通过。 |
| 软件业务闭环及 UI | PARTIAL | 取得 15 个源码桌面路由内容证据。设备管理、档案、控制台、无线、轨道交通、任务、文件和网络工具还有操作级缺口。 |
| 源码 Electron | PARTIAL | 最终候选的 15 个入口通过双视口取证。应用内「立即重启」有一次卡在安全退出，业务操作级验收仍有缺口。 |
| 完整功能门禁 | PASS | 冻结候选 `f3457856777ea0e73206f2a64aa0cf4263407d3d` 的 10 组全部通过。Python 6,071 项通过、3 项跳过，Renderer 1,702 项、Electron 343 项、Main Contract 12 项通过。类型检查、构建、架构、Ruff、布局、文档及 diff 检查通过。完整日志为 Workspace 的 `reports/tests/rc-1.2/functional-gate-final-candidate.stdout.log`。此后的证据提交只改 Markdown。 |

功能及回归提交包括 `d49cb673`、`86610ff9`、`0fec705d`、`6d9210c7`、`c9a0167b` 和 `70b2f37e`。光衰功能从专项提交 `384d3dac` 单独移植，原专项分支继续保留。

- `PRODUCTION_DATA_MODIFIED=0`
- `DEV_REAL_DATA_MODIFIED=0`
- `DATABASES_REMOVED=0`（业务与历史数据库）
- `REAL_DEVICE_CONFIG_WRITES=0`

本轮任务使用隔离工作区和最小合成数据，保留原始 MESH 日志、历史归档和受保护的历史根。人员账号和本轮发布制品均在任务范围之外。Ground Heartbeat Phase 2.1 的 Renderer 内存问题仍为 `PARTIAL`。

- [功能缺口矩阵](RC12_FUNCTIONAL_GAP_MATRIX.md)
- [MESH 性能报告](RC12_MESH_PERFORMANCE_REPORT.md)
- [页面加载报告](RC12_UI_LOADING_REPORT.md)
- [UI 与交互验收](RC12_UI_UX_ACCEPTANCE.md)
- [源码 Electron 验收](RC12_ELECTRON_ACCEPTANCE.md)
- [开源项目对标](RC12_OPEN_SOURCE_REFERENCE_REPORT.md)
