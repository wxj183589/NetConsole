# Phase 5.8.5 控制台与网络服务验收

## 批量发送

预览记录已选会话 ID、命令和发送参数。确认直接提交这份记录。改变当前标签、勾选项、文本或发送方式后，已打开的预览仍使用原值。选中会话仅包含用户勾选且已连接的会话。设备勾选用于新建终端标签。预览展示命令数、目标、执行顺序及发送方式。新会话连接失败时，该会话 ID 不进入发送请求。

快捷命令继续由后端读取已启用的按钮。界面随请求提交预览中的按钮文本，后端发现已保存的文本与预览不一致时返回 422，提示刷新后预览。已有的 API 调用仍可省略该字段。唯一产品调用方是控制台命令栏。作业状态、取消、重试、会话归属和存储结构按原契约处理。

## 快捷命令与宏

界面和后端将独立一行的 `\p 1` 解释为一秒暂停，暂停行不会发往会话。裸 `\p` 仍为一秒，`\p250` 仍为 250 毫秒。行内出现带空格数字后跟普通文本时，保留旧解析结果。回归覆盖 ASCII 数字、CRLF、字节顺序及超出 60 秒的输入。

## 验证

| 验证范围 | 结果 | 证据 |
| --- | --- | --- |
| Renderer 批量发送、快捷命令、宏和控制台 | PASS | 43 项通过。ConsoleCommandBar、ConsoleWorkspaceView、consoleButtonBar 和 consoleRunScript 四个定向测试文件 |
| Renderer 类型检查 | PASS | vue-tsc --noEmit |
| 终端控制、终端 API、会话生命周期与网络服务 | PASS | 58 项通过。test_terminal_controls、test_terminal_followup_api、test_terminal_workspace、test_local_network_services 和 test_network_service_resilience |
| 检查器与差异 | PASS | Ruff 和 Git diff check |
| 集成版源码 Electron | 集成验收 | Phase 5.8.4 已有隔离的双窗口同步与宏运行记录，本阶段以集成候选的桌面证据为准 |
| 现场终端与串口 | PARTIAL | 自动化使用隔离数据与回环网络服务。COM 实机验收延期 |

使用项目 `netconsole-change-review-skill` 核查消费者和并行范围，变更影响为 L2。专项只写入控制台 Renderer、终端 API、终端命令服务及其测试和本报告。Production、真实开发业务数据和设备配置写入计数均为 0。
