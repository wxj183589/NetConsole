# RC-1.2 阶段验收

状态为 `PARTIAL`。以 `8506b8da` 为基线在 `codex-A/rc-1` 开发，DevStatus 使用 `codex-A/legacy-ui-ux`。

| 专项 | 状态 | 本轮结果 |
| --- | --- | --- |
| MESH 解析 | PASS | 10 万、50 万、100 万行逐记录摘要与基线一致。百万行解析从 50.241 秒降至 34.789 秒，87 项定向测试通过。 |
| MESH 分析 | PARTIAL | 三档质量报告摘要一致。百万行概览、分页、筛选、三种 XLSX、源码 Electron 导入和 RSSI 缩放已取得合成证据。AP 关联准确率与跨图联动仍待验。 |
| 工作台加载 | PASS | 同局点刷新失败保留旧结果，原位重试成功。其他页面的加载根因和统一恢复仍待验证。 |
| 光衰配置 | PARTIAL | 系统统一使用默认 −13.99 dBm，保存在数据根下的 `config/settings.json`。轨旁 AP、FIT-AP/AC 光模块、设备档案、采集及业务视图采用配置与服务端判定。后端 445 项、轨旁前端展示 33 项通过。现场数据和历史采集记录保留原始值。 |
| 软件业务闭环及 UI | PARTIAL | 取得 15 个源码桌面路由内容证据。设备管理、档案、控制台、无线、轨道交通、任务、文件和网络工具还有操作级缺口。 |
| 源码 Electron | PARTIAL | 15 个入口可见，13 个入口取得双视口截图。工作台故障恢复及设置保存、回读、恢复默认通过。 |
| 完整功能门禁 | PARTIAL | 冻结提交 `5c4cbbab` 10 组通过 9 组。Renderer 1,702 项、Electron 343 项、Main Contract 12 项通过，架构、Ruff 和文档通过。Python 6,070 项通过、3 跳过、1 失败。唯一失败由宿主机磁盘超过告警水位触发，提交 `dce601e6` 固定该测试的磁盘读数，定向 2 项通过。两次门禁日志见 Workspace 的 `reports/tests/rc-1.2/functional-gate-frozen.stdout.log` 和 `functional-gate-final-candidate.stdout.log`。 |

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
