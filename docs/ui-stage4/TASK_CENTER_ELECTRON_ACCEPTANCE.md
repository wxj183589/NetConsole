# UI Stage 4 源码 Electron 验收

- 可执行体为 Electron 43.1.1，由仓库 `pnpm dev:codex --isolated-test-data` 启动。通过原生 bridge 验证 TEST 隔离存储。预览、计划、事件和历史使用本地隔离数据。
- 用真实 Electron 的 CDP 将 Renderer 视口设置为 1920×1080、2560×1440。两种视口均验证暗色主题和页面宽度不溢出。截图分辨率是 Renderer 视口尺寸，操作系统显示设定保持原状。
- 在独立工作区窗口直接打开 `/tasks?task_id=stage4-active`，待局点加载后恢复正确任务和日志，并保持暗色主题。
- 八项 Playwright/CDP 交互通过。覆盖双视口、真实 WebSocket 帧、任务隔离、历史翻页与刷新、创建向导、多设备计划提交及取消、分类查询、长日志和独立窗口。
- Feega 0.5.1 完成 8px → 12px → 8px。浏览器与源码 Electron HMR 的计算值同时变化。Kiteline CDP 9339 不可用，Feega 使用本机 Edge。Feega 和 Electron 均在隔离 Test DataRoot。

证据目录为 `reports/tests/ui-stage4-task-center`。

| 内容 | 文件 |
| --- | --- |
| 改造前 | `baseline/01-tasks.png` |
| 改造后 | `workbench-1920.png`、`workbench-2560.png` |
| 详情 | `detail-1920.png`、`detail-2560.png`、`independent-task-window.png` |
| Feega | `feega-selected.png`、`feega-changed.png`、`feega-electron-hmr.png`、`feega-live.diff`、`feega-results.json` |
| 操作清单 | `electron-results.json` |
