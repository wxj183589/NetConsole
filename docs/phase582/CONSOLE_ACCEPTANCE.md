# 控制台验收

**PARTIAL · 2026-11-30**。本轮在源码层回归宏、会话、窗口 IPC 和串口取消。上一阶段的原生窗口启动和退出样本继续保留。

| 场景 | 入口与证据 | 验收 |
| --- | --- | --- |
| 宏的顺序、参数、目标确认、超时和取消 | UNIT_TEST。`ConsoleCommandBar.test.ts`、`consoleRunScript.test.ts`。脚本在确认的会话内按序发送、显示返回的输出，丢失状态时停止后续步骤；验证变量、协议条件及有界等待 | PASS（组件） |
| 多窗口同步与隔离 | UNIT_TEST。`ConsoleWorkspaceView.test.ts` 及 Electron `terminal-sync.test.ts`、`terminal-window-manager.test.ts` 验证 IPC、会话选择与窗口生命周期。两扇真实窗口并行操作、网络断开后的同步仍待观察 | PARTIAL |
| 录制、回放、恢复 | INTEGRATION_TEST。`test_terminal_workspace.py` 覆盖重连时的输出缓冲和记录恢复。真实双窗口按命令查找 ANSI 输出，以及长时间设备会话回放，缺少本轮端到端证据 | PARTIAL |
| 退出与串口释放 | SIMULATION。pyserial loop:// 在等待输入期间取消。首轮发现 CLOSED 已发布但端口仍登记为占用。现先结束 transport 并释放端口，再发布 CLOSED。修复后含本用例的五文件定向回归 156 项通过 | PASS（自动化） |

脚本执行结果区分发送状态和设备输出。同一会话的发送回执不能单独证明设备接受了配置命令。控制台的测试没有额外启动 Electron，也没有进行启动或退出压力测试。

定向命令使用项目 Python 环境运行 `tests/test_terminal_workspace.py`。Renderer 运行 `src/views/console/ConsoleCommandBar.test.ts`、`ConsoleWorkspaceView.test.ts`、`consoleRunScript.test.ts`，Electron 运行上述两个窗口相关测试。真实窗口本轮的整体记录另见 [UI 验收](UI_ACCEPTANCE.md)。
