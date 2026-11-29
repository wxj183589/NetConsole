# Phase 5.7 验收

**PARTIAL**。设备任务和串口实现获得新增定向覆盖并修复两类可靠性问题，但完整设备矩阵、当前 Electron GUI、全量软件 Gate 和真实硬件均未完成。

历史 Electron shutdown 调查见 [`UI_UX_PHASE5_7_HISTORICAL_SHUTDOWN.md`](../investigations/UI_UX_PHASE5_7_HISTORICAL_SHUTDOWN.md)。

## 通过项

- Phase 5.6 基线重新核对：产品与 `github/codex-A/legacy-ui-ux` 均为 `6a14b52abb5c53d6d77f5aa22c3d94a0d62cd283`；DevStatus 为 `9af118609984a6f3ecfa3d83f37f513290c14b3f`。
- 设备连接、任务中心、设备管理 API、串口、Netmiko、Telnet/SSH 交互、配置生命周期、诊断下载、SFTP 和终端工作区最终组合定向测试 281 项通过，17 warnings。
- Python 全量 `6,004 passed / 3 skipped / 1 failed / 35 warnings`。唯一失败为既有 `docs/autonomous-development/UI_UX_PHASE5_6_SHUTDOWN_AUDIT.md` 触发 `test_project_docs_layout.py::test_active_docs_reject_transient_governance_filenames`。本轮 Phase 5.7 shutdown 调查已归入 `docs/investigations/`，定向复验后仍仅列出该 Phase 5.6 文件。
- Renderer 全量 229 个测试文件、1,668 项通过；Electron 全量 42 个测试文件、332 项通过。
- Architecture Green Gates 8/8、Main Contract 12/12、Electron TypeScript typecheck、定向 Ruff 和 `git diff --check` 通过。
- COM 专项 8 项通过，Ruff、`py_compile` 与 `git diff --check` 通过。
- SSH/Telnet 专项 56 项通过，Ruff 与 `git diff --check` 通过。
- 连接后设备操作失败不再回退到备用地址重复命令；共享连接 helper 所有调用方都默认采用该策略。取消时关闭已创建会话并阻止后续目标尝试。
- 串口 open 失败后关闭部分创建的串口对象。
- 当前源码 Electron 在隔离 DataRoot 启动。2560x1440 显示器下完成工作台、设备管理和任务中心导航与空态检查，无 Page/Console error。截图保存在 Workspace `reports/tests/phase5-7-gui-20261129/`。
- 产品提交后 `pnpm run smoke:dev` 退出码 0，输出包含 `SHUTDOWN_STARTED`、`DOWNLOADS_STOPPED`、`BACKEND_STOPPED` 和 `EXIT_RETURNED`，当前源码正常退出 smoke 通过。
- 1920x1080 Electron 内容 viewport 检查没有横向溢出，但这是窗口尺寸 Emulation，不是物理 1920x1080 显示器验收。

## 未通过或未验证

- Phase 5.5 历史 Electron bundle 身份为 `c0e4dde5...`，日志在 Backend ACK 后约 30 秒超时。历史原始二进制缺失，不能开展同制品对比。bundle 与当时固定提交的差异不包含 shutdown 链路代码，不能断言旧 bundle 是唯一根因。
- 当前源码正常退出 smoke 已通过，但本轮未注入 Backend/Uvicorn/ASGI/Worker 挂起故障，也未捕获组件 trace。
- 1920x1080 物理显示器环境未确认；本机显示器枚举为 2560x1440 和 2560x1600。2560x1440 真实 Electron 页面操作只覆盖三个模块，设备 CRUD、连接、终端、Ground、文件操作和服务协议闭环尚未验收。
- SSH/Telnet 完整握手、网络拒绝/超时、host key、设备主动断开、多设备部分成功、完整取消及重试矩阵未完成。真实设备未连接。
- COM 使用 Fake Serial 和 pySerial loopback，不是 USB 串口硬件验收。真实 USB COM `NOT VERIFIED`。
- Telnet FIT-AP 实际设备 Console 交互未验证。
- Python Full、Renderer 和 Electron 全量、TypeScript、Architecture 与 Main Contract 回归均在本轮工作树上执行。Python Full 的唯一失败为既有 Phase 5.6 文档路径命名。当前 Main shutdown 故障注入和完整 Full Gate 包装入口未执行。
- Workspace Layout Gate 仍失败，报告仓库 `build`、`node_modules`、2 个未注册 worktree 目录和 3 个非标准 temp 子目录，共 7 项。本轮未移动或删除任何历史目录。
- Change Impact Guard 判定 L4，触及 SSH relay/Host Key 登记契约及 devices、AC/FIT-AP、Electron、file management、Ground、MESH、network tools、Online MR、settings、Trackside AP 消费者。合并 main 后必须重跑 Registry consumer matrix。

数据影响：`PRODUCTION_DATA_MODIFIED=0`、`DEV_REAL_BUSINESS_DATA_MODIFIED=0`、`HISTORICAL_ARCHIVES_MODIFIED=0`、`DATABASES_REMOVED=0`、`REAL_DEVICE_CONFIGURATION_WRITES=0`。主机规则 SHA-256 开工及本轮末尾均为 `7CA7062CC3D2D848B456644FDD8C0445B54F3F2B56F5EA345E6E9D41E642E9D5`。
