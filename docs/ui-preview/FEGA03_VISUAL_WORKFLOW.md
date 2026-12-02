# FEGA-03 可视化工作流

1. 在专项工作树使用锁定的 Renderer 和 Electron 依赖。从 desktop_electron 运行 pnpm dev:codex --isolated-test-data，指定 Workspace 中 test-data/NetConsole 的任务子目录。通过 NETCONSOLE_DEVTOOLS_PORT 指定本轮 CDP 端口。
2. 可选启动 Feega 0.5.1，关闭 FEEGA_TELEMETRY 与 DO_NOT_TRACK 所控制的追踪。用托管 Vite 获取源码标记。pnpm 中如无法解析 @vue/compiler-sfc，在专项 node_modules 暴露已锁定版本。
3. 浏览器预览使用另一隔离 TEST 根、回环 Backend 和实际 Feega Vite Origin。开发会话令牌由本地进程传递并留在内存。产品 Electron 保持独立正常启动入口。
4. 在 Feega 用鼠标选取业务区域，检查文件与行号。视觉属性由面板写入，复杂布局由 Codex 修改。用 Git Diff 检查 scoped 样式，观察两端计算值，再撤销并核对。
5. 运行下列截图脚本。它通过既有本机开发状态接口确认 Electron 使用 isolated_test，再打开指定路由并保存窗口、内容区与主题信息。证据写入 Workspace 的 reports/tests 目录。
6. 运行 Renderer 定向测试，冻结候选 SHA 后使用专项 PYTHONPATH 运行 Functional Full Gate。等待整个 Gate 返回再记录结论。

```powershell
node scripts/dev/capture_ui_preview.mjs 49422 D:/study/NetConsole-Workspace/reports/tests/feega-task-center-dark-theme /tasks /network/devices
```

本轮 Kiteline CDP 不可用，Feega 选取通过本机 Playwright Edge 执行，桌面截图取自真实 Electron CDP。复用到 AC 和 MESH 时需要遵守各自的数据隔离和控件边界。
