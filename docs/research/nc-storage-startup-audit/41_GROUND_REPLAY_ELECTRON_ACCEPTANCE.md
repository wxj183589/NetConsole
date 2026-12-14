# HZL10 Ground Electron 真实回放验收

## 运行环境

- Electron 启动方式：`apps/desktop_electron/scripts/dev.mjs --codex`。
- Renderer：Vite 源码通过真实 Electron 窗口加载，CDP 仅用于操作和截图。
- Electron 运行数据根：隔离 `test-data/NetConsole/_runs/electron-dev/...`；没有把 HZL10 备份设为正式 DataRoot。
- HZL10 仅通过 `NETCONSOLE_GROUND_ARCHIVE_ROOT` 注入归档只读服务。
- 备份源：`D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10\files\rail_transit\ground_unattended`。

## 视口和布局证据

| 视口 | 第一条 Track Y | Track 数 | 横向溢出 | 结果 |
| --- | ---: | ---: | ---: | --- |
| 1309×780 | 235px | 5 | 0px | PASS |
| 1600×900 | 235px | 5 | 0px | PASS |
| 1920×1080 | 235px | 5 | 0px | PASS |

7 天归档页面实际状态为 `ARCHIVE / READ ONLY`，质量栏显示 `4,424 points / 1 gap`；Track 为 Ping RTT、Ping 丢包率、MR 在线、MESH 状态和事件时间线。

截图：

- [1309×780 归档](../../../diagnostic/phase-d1.0/1309x780-archive.png)
- [1600×900 归档](../../../diagnostic/phase-d1.0/1600x900-archive.png)
- [1920×1080 归档](../../../diagnostic/phase-d1.0/1920x1080-archive.png)
- [自定义时间范围 Popover](../../../diagnostic/phase-d1.0/1600x900-custom-time-popover.png)
- [回放播放中](../../../diagnostic/phase-d1.0/1600x900-replay-playing.png)
- [事件原始证据](../../../diagnostic/phase-d1.0/1600x900-event-evidence.png)
- [Track 放大](../../../diagnostic/phase-d1.0/1600x900-track-expanded.png)
- [Track 高度调整](../../../diagnostic/phase-d1.0/1600x900-track-height-adjusted.png)
- [Track 折叠](../../../diagnostic/phase-d1.0/1600x900-track-collapsed.png)
- [切回合成 Live](../../../diagnostic/phase-d1.0/1600x900-synthetic-live.png)

像素和交互记录见 [electron-layout-metrics.json](../../../diagnostic/phase-d1.0/electron-layout-metrics.json)。放大 Track 的图表实测 520px；拖动后实测图表 290px；折叠后标题和统计仍保留。

## 功能验收

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 选择 HZL10 `ARCHIVE / READ ONLY` | PASS | Electron 页面标签及真实查询 |
| 7 天真实历史 | PASS | 6,000 点有界返回；日期显示跨日 |
| Ping / MR / MESH 多 Track | PASS | 5 条 Track；显式添加状态和 MESH |
| 回放播放/暂停/速度控件 | PASS | 0.5x/1x/2x/5x 控件，播放按钮变为暂停 |
| 事件点击定位 | PASS | `archive://index.sqlite#ground_unattended_events/id=67906` |
| 放大/还原 | PASS | 图表 520px |
| 高度拖动 | PASS | 图表由 210px 调整到 290px |
| 折叠/展开 | PASS | 标题、当前值和统计保留 |
| 切回 SYNTHETIC / Live | PASS | 合成只读标签和 Live 控件恢复 |
| Quick Ping 真实数据 | NOT AVAILABLE | 备份目录和 SQLite 均为 0 |
| 30 天真实历史 | NOT AVAILABLE | 备份覆盖约 8 天 |

## Electron 日志说明

本轮仍看到既有的 `workspace route is not allowed`、隐藏 Tab ECharts zero-size warning；未见归档 endpoint、真实数据查询或源文件写入错误。上述既有警告不计为本轮功能 PASS 的依据。
