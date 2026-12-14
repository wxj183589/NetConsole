# Phase D0｜19 V2 图表交互设计

状态：`PASS`（基础组件与合成交互原型）；真实 Electron 视觉验收：`NOT VERIFIED`

## 已复用与新增

复用 `apps/desktop_renderer/src/components/charts/multiSeriesTimeChart.ts` 的 ECharts 基础选项、绝对时间域、DataZoom、Canvas/DPR 策略和空值断点约束。新增：

- `historyV2Chart.ts`：多单位 Y 轴、系列摘要、事件线和数据质量 Tooltip；
- `HistoryV2Chart.vue`：单实例、ResizeObserver、主题订阅、卸载释放、窗口变化和选时刻事件；
- `RailHistoryV2View.vue`：四个 V2 标签页、窗口查询、指标切换、跳转、暂停、事件表。

## 交互规则

| 交互 | 规则 | 失败保护 |
| --- | --- | --- |
| 分钟/小时/天/自定义 | 查询栏选择范围，结果带完整域 | 非法范围回退隔离 fixture 默认域 |
| 缩放/平移 | inside + slider DataZoom，共享绝对时间域 | 不改原始点；视图外数据不进入 Renderer |
| 指定时间跳转 | “跳到末端”或点图选中时刻 | 只改变游标，不伪造数据 |
| 指标显示/隐藏 | 每个指标独立开关 | 不同单位绑定不同 Y 轴 |
| Tooltip/十字参考 | 显示值、单位、质量、聚合类型 | `null` 显示为 `—`，不显示为 0 |
| 事件定位 | 事件线区分 warning/error | 事件详情使用独立结构和 raw_ref |
| 长历史 | `limit` + 分辨率 + Min/Max 保峰值 | 缺口保留；放大后可重新查询高精度 |
| 实时暂停 | 暂停图表消费 | 不停止采集器，不阻塞后台队列 |

## 数据质量呈现

`raw`、`aggregated`、`downsampled`、`gap`、`parse_failed`、`archive_missing`、`not_ready` 均保留在点或结果中。当前合成原型至少验证了原始点、降采样点和缺口的显示路径；解析失败、归档缺失和 Backfill 状态的真实来源绑定留待后续阶段。

## 性能约束

- 不使用 `smooth`，不连接 null gap。
- 大点数关闭 symbol/emphasis，保留 Canvas 和点数上限。
- `replaceMerge: ['series', 'yAxis', 'dataZoom']` 清理旧系列。
- 查询必须可 AbortSignal 取消；缓存有条目数和点数上限。
- 组件卸载释放 ECharts、ResizeObserver、主题订阅和窗口监听。
