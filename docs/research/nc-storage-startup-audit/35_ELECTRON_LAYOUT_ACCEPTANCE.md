# Phase D0.1.2｜35 Electron 布局验收

## 环境

- 运行方式：项目自带 `apps/desktop_electron/scripts/dev.mjs --codex`。
- Renderer：Vite 源码 Renderer，CDP 连接到真实 Electron 窗口。
- 数据模式：`isolated_test`，合成数据；未访问 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev`。
- 视口：CDP Electron viewport emulation，1309×780、1600×900、1920×1080。

## 验收矩阵

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 顶部标题收敛 | PASS | 三种全页面截图 |
| 第一条 Track Y=230–270px | PASS，实测 235px | `layout-metrics.json` |
| 普通 Track 高度未被压缩 | PASS，图表 210px | 三种全页面截图 |
| 自定义时间 Popover | PASS | [custom-time](../../../../diagnostic/phase-d0.1.2/1600x900-custom-time.png) |
| Live 模式 | PASS | [live](../../../../diagnostic/phase-d0.1.2/1600x900-live.png) |
| Track 放大/还原 | PASS，图表 520px | [expanded](../../../../diagnostic/phase-d0.1.2/1600x900-track-expanded.png) |
| 页面横向溢出 | PASS，工作区无可见横向滚动条 | 三种全页面截图 |

## 说明

“全页面截图”指 Electron 窗口当前 viewport；长 Track 内容仍通过页面纵向滚动查看。浏览器开发环境截图未作为本次验收证据。

Electron 控制台同时记录了既有的 Workspace persistence `workspace route is not allowed`、隐藏 Tab 挂载期间的 ECharts zero-size warning，以及 CDP 调整视口时的 `ResizeObserver` warning；这些没有阻止页面渲染、交互或截图，未发现本轮紧凑布局引入的业务错误。

