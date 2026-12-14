## Phase D1.1 · Electron 交互验收

环境：旧版 NetConsole Electron，备用端口 5183/8100/9239，HZL10 `ARCHIVE / READ ONLY`；不使用浏览器开发环境代替 Electron。

### 截图

| 验收状态 | 截图 |
| --- | --- |
| 1309×780，7 天真实归档 | [12-clean-1309x780-archive-7d.png](../../../diagnostic/phase-d1.1/12-clean-1309x780-archive-7d.png) |
| 1600×900，7 天真实归档 | [13-clean-1600x900-archive-7d.png](../../../diagnostic/phase-d1.1/13-clean-1600x900-archive-7d.png) |
| 1920×1080，7 天真实归档 | [14-clean-1920x1080-archive-7d.png](../../../diagnostic/phase-d1.1/14-clean-1920x1080-archive-7d.png) |
| 指标 Popover，Quick Ping 源无数据 | [03-after-metric-picker-1600x900.png](../../../diagnostic/phase-d1.1/03-after-metric-picker-1600x900.png) |
| 时间范围 Popover | [06-time-range-popover-1600x900.png](../../../diagnostic/phase-d1.1/06-time-range-popover-1600x900.png) |
| 事件定位和 Raw ref | [05-event-location-1600x900.png](../../../diagnostic/phase-d1.1/05-event-location-1600x900.png) |
| 回放进行中 | [07-replay-playing-1600x900.png](../../../diagnostic/phase-d1.1/07-replay-playing-1600x900.png) |
| 单 Track 放大 | [08-track-expanded-1600x900.png](../../../diagnostic/phase-d1.1/08-track-expanded-1600x900.png) |
| 最终代码快速回归 | [15-final-1600x900-archive-7d.png](../../../diagnostic/phase-d1.1/15-final-1600x900-archive-7d.png) |

### 实测像素和控件

| 指标 | 1309×780 | 1600×900 | 1920×1080 |
| --- | ---: | ---: | ---: |
| 第一条 Track 起始 Y | 235 px | 235 px | 235 px |
| Track 总高度 | 306 px | 306 px | 306 px |
| 图表容器高度 | 210 px | 210 px | 210 px |
| 可见 Track | 3 | 3 | 3 |
| 可见全局 Navigator | 1 | 1 | 1 |
| 可见 Element Slider | 1 | 1 | 1 |
| Navigator Y | 624 px | 744 px | 924 px |
| 页面级横向溢出 | 0 px | 0 px | 0 px |
| 默认事件面板 | 折叠 | 折叠 | 折叠 |
| 当前挂载 Tab | 1 | 1 | 1 |

### 交互结果

- 共享光标：PASS；图表 pointer 后各 Track 显示同一时间，读数条显示值或“无数据”。
- 事件定位：PASS；点击事件行后更新光标、事件详情和 Raw ref。
- 回放：PASS；ARCHIVE 显示暂停回放、起点和速度选择，实测速度选项保留 0.5x/1x/2x/5x。
- 指标选择：PASS；当前模块仅一个 Popover，Quick Ping 在真实归档源显示“源无数据”。
- 事件列表：PASS；展开后最多渲染 200 行，过滤控件可见。
- 页面滚动：PASS；页面纵向滚动，未出现页面级横向滚动或控件重叠。
- 最终代码快速回归：PASS；`lazy` Tab 挂载后当前 Electron 仅挂载 1 个 Tab，3 个当前模块图表，未再出现隐藏 Tab 的 ECharts 0×0 警告。

### 限制

本轮真实归档中 Quick Ping 原始文件不存在，因此 Quick Ping 只有独立注册和明确不可用状态，没有真实曲线截图；其余模块仍按 D1.0 边界使用合成只读数据。

最终 Electron 快速回归日志还记录了一条 `workspace route is not allowed`，来源是验收脚本通过 `history.pushState` 直接进入内部路由触发的工作区持久化保护；页面、查询和交互均完成，未改变业务数据。未把该脚本级日志警告冒充为产品 PASS，也未修改工作区持久化规则。
