# Phase 5.7 进度与证据索引

状态：**PARTIAL**。本文件记录 Phase 5.7 当前已验证内容和仍未满足的最终 PASS 条件。

## 本轮基线

- 产品仓库：`D:\study\NetConsole-Workspace\NetConsole`
- 产品分支：`codex-A/legacy-ui-ux`
- 开工 HEAD：`6a14b52abb5c53d6d77f5aa22c3d94a0d62cd283`
- 开工时 GitHub 同名分支 SHA：`6a14b52abb5c53d6d77f5aa22c3d94a0d62cd283`
- DevStatus 开工 HEAD：`9af118609984a6f3ecfa3d83f37f513290c14b3f`
- 主机规则 `D:\study\AGENTS.md` SHA-256：`7CA7062CC3D2D848B456644FDD8C0445B54F3F2B56F5EA345E6E9D41E642E9D5`

## 本轮完成

- SSH/Telnet 与设备任务定向 Python 套件：199 项通过。
- COM 专项代理报告 `tests/test_terminal_serial.py` 8 项通过，Ruff、`py_compile`、`git diff --check` 通过。
- SSH/Telnet 专项代理报告 `tests/test_netmiko_connection.py` 与 `tests/test_device_connection.py` 56 项通过，Ruff、`git diff --check` 通过。
- 最终组合 Python 定向套件：281 项通过，17 warnings，85.15 秒。Python 全量：6,004 passed、3 skipped、1 failed、35 warnings；唯一失败是既有 Phase 5.6 shutdown audit 文件名触发布局规则。Renderer 全量：229 文件、1,668 项通过。Electron 全量：42 文件、332 项通过。
- 最终 Electron Main TypeScript typecheck 通过；Architecture Green Gates 8/8 通过；Main Contract Smoke 12/12 通过；定向 Ruff 与 `git diff --check` 通过。
- 当前源码 Electron 使用隔离 test DataRoot `test-data/NetConsole/phase5-7-gui-20261129` 启动。2560x1440 显示器下真实打开工作台、设备管理和任务中心。演示局点设备列表显示 5 台设备，任务中心为空状态正常。页面无 Console/Page error。
- 产品提交 `587a1efb` 后源码 Electron smoke 退出码 0，stdout 顺序为 `SHUTDOWN_STARTED`、`DOWNLOADS_STOPPED`、`BACKEND_STOPPED`、`EXIT_REQUESTED`、`EXIT_RETURNED`。这验证当前正常退出 happy path，不覆盖历史超时故障注入，且本次未采集组件级 shutdown trace。
- GUI 截图位于 Workspace `reports/tests/phase5-7-gui-20261129/`。包含工作台、设备管理、任务中心 2560 显示器截图，以及 1920x1080 Emulation viewport 检查截图。1920x1080 viewport `bodyWidth=1920`、无横向溢出；该结果不是物理显示器验收。
- 共享设备连接 helper 现可在连接建立后命令操作失败时停止地址/协议回退，避免对备用地址重放可能已部分执行的命令。连接失败仍可继续尝试备用目标。
- 连接测试接受取消回调，并在命令阶段之间检查取消；测试覆盖连接后取消、会话释放和不进入备用目标。
- 串口打开阶段失败时关闭已创建的端口对象，Fake Serial 测试覆盖 open/read/write 失败、关闭后拒绝 I/O 和重新打开。
- Phase 5.5 历史退出日志记录旧 Main build identity `c0e4dde5aeea6970237953d56b5cfe7a95281732`，测试在等待 Backend shutdown ACK 后约 30 秒超时并终止 Backend。旧 bundle/安装包原件未找到，原二进制不能复测。`c0e4dde5` 与当时固定提交 `2fa73e2a` 的代码差异没有覆盖 Electron Main 或 Backend shutdown 链路，因此旧 bundle 是确定的验收身份错误，但不是已证实的唯一根因。
- 本机显示器枚举到 `2560x1600` 和 `2560x1440` 显示设备。本轮尚未启动当前源码 Electron 进行页面交互与截图，1920x1080 实际显示器验收也没有环境证据。

## 验收状态

| 范围 | 状态 | 证据或限制 |
| --- | --- | --- |
| SSH/Telnet 认证分类、主备回退及取消 | PARTIAL | 定向 Fake/单测通过，尚未完成全部故障注入矩阵 |
| 设备命令超时与防重放 | PARTIAL | 连接后的操作失败不再使用备用地址重放；未完成完整设备任务故障矩阵 |
| COM 串口软件故障处理 | PARTIAL | Fake Serial 与 loopback 定向测试通过 |
| 真实 USB COM 硬件 | NOT VERIFIED | 本机仅见蓝牙 COM3/COM4，未连接设备 |
| 历史 Phase 5.5 Bundle 原样复测 | NOT REPRODUCIBLE | 历史二进制制品缺失 |
| 当前 Electron 正常退出 smoke | PASS | 产品提交后源码 smoke 退出码 0，Backend stopped 和 Electron exit returned |
| 历史 30 秒故障注入与组件级 trace | NOT RUN | 历史 Bundle 无法复测；本轮未注入卡住组件 |
| Electron 2560x1440 真实窗口页面操作 | PARTIAL | 工作台、设备管理、任务中心通过；其他模块业务流程未验收 |
| Electron 1920x1080 窗口 viewport | PASS | 当前显示器上的 Electron 页面 Emulation viewport 无水平溢出，不代表物理显示器 |
| Python/Renderer/Electron 回归 | PASS | Python 241 项定向全量；Renderer 1,668、Electron 332 全量通过 |
| Python Full Gate | PARTIAL | 6,004 passed、3 skipped、1 failed；既有 Phase 5.6 文档布局失败 |
| Workspace Layout | FAIL | 报告 7 项既有路径违规，本轮未清理或新增这些目录 |

Change Impact：L4，涉及 `ssh-relay-and-host-key`、设备连接/任务和多个产品消费者。已执行 Python Full、Renderer/Electron 全量、Electron typecheck、Architecture 8/8、Main Contract 12/12。分支合并到 main 后必须重跑 change impact 与 Registry consumer matrix。当前无其他活动 worktree 修改同一共享路径。

## 保护与数据影响

- `PRODUCTION_DATA_MODIFIED=0`
- `DEV_REAL_BUSINESS_DATA_MODIFIED=0`
- `HISTORICAL_ARCHIVES_MODIFIED=0`
- `DATABASES_REMOVED=0`
- `REAL_DEVICE_CONFIGURATION_WRITES=0`
- `D:\study\AGENTS.md` 本轮只读检查，SHA-256 与开工时一致。

详细记录见：

- [验收汇总](UI_UX_PHASE5_7_ACCEPTANCE.md)
- [历史 Electron 关停调查](../investigations/UI_UX_PHASE5_7_HISTORICAL_SHUTDOWN.md)
- [设备任务故障矩阵](UI_UX_PHASE5_7_DEVICE_TASK_FAULT_MATRIX.md)
- [COM 串口验收](UI_UX_PHASE5_7_COM_SERIAL_ACCEPTANCE.md)
- [Electron GUI 验收](UI_UX_PHASE5_7_ELECTRON_GUI_ACCEPTANCE.md)
- [性能报告](UI_UX_PHASE5_7_PERFORMANCE_REPORT.md)
- [开源参考](UI_UX_PHASE5_7_OPEN_SOURCE_REFERENCE.md)
