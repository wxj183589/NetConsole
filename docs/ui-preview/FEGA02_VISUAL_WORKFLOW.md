# FEGA-02 Feega 可视化工作流

1. 在隔离工作树安装锁定依赖。使用 Feega 0.5.1 托管 Vite，并在该工作树的 node_modules 中暴露现有 Vue 编译器版本。设置 `FEEGA_TELEMETRY=0` 和 `DO_NOT_TRACK=1`。
2. Electron 通过现有 `pnpm dev:codex --isolated-test-data <run-root>` 启动。Feega 托管 Vite 对接同一源码和另一份独立标准隔离数据根的真实 Backend。Backend 的开发态允许来源设为 Feega Vite 实际回环 Origin。令牌仅供本轮本机开发进程使用，证据只记路径、状态和尺寸。
3. 在 Feega 选择 Design，用鼠标选取元素。读取组件、源位置和选择器。对 Element Plus 内部节点先确认选中的实际组件，必要时回到设备管理的宿主节点。
4. 从属性面板提交修改，检查源码 Diff 和 scoped 块，记录浏览器与 Electron 的计算值，撤销并确认两端恢复。布局状态与设计变量改由 Codex 编辑，并重复双端验证。

本轮 Kiteline CDP 不可达，使用任务授权的本机 Playwright Edge。实测选取分组、表格区域、工具栏和详情。九项完成鼠标选取、面板写回、双端观测、Git Diff、撤销和双端恢复，分别为 Gap、Width、Height、Padding、Margin、Border、Border Radius、Background 和 Font Size。Font Weight、Color、Display 和 Flex 的面板验收仍需补证。

工具栏 Gap 由 Feega 写回后两端 8→12→8px。分组宽度变量及标准行高由 Codex 修改和恢复，两端分别 232→260→232px 与 40→46→40px。路由和页面实例保持。工具栏和分组标题的临时写回已恢复。交付保持原有依赖和 Electron 启动机制。

证据目录为 Workspace 的 `reports/tests/feega-device-management-pilot-02`。主要证据为 `feega-mouse-*.png`、`feega-ui-*.json`、`feega-ui-*.diff`、`codex-dual-hmr.json` 和 `browser-device-management.png`。
