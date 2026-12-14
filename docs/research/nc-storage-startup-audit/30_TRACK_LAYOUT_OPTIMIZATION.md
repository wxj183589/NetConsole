# Phase D0.1.1｜30 Track 空间布局优化

状态：`PASS`（组件交互和类型检查）；真实 Electron 分辨率验收：`NOT VERIFIED`

## 布局规则

- 普通 Track 默认图表高度：`210px`；
- 最小高度：`160px`；最大可拖动高度：`520px`；
- 多轨道不再按数量压缩，页面继续纵向滚动；
- Event Track 使用相同的可读高度约束；
- 1920×1080、1600×900 的正式截图仍需在隔离 Electron 环境补做。

## 交互

`HistoryV2Track.vue` 增加：

- 折叠/展开：折叠后保留标题、当前值、统计和质量状态；
- 放大/还原：图表高度自适应为 `min(520px, 60vh)`，下限 `420px`；
- 底部拖动柄：只改变 `height_px`，限制在 `160–520px`，不触发历史查询；
- ResizeObserver：继续由 `HistoryV2Chart.vue` 响应容器变化，Tooltip 和共享时间光标不变；
- 放大、折叠、排序、隐藏均保留原 Track 的 metric/source/query 状态。

## 坐标轴

- 状态轨道固定 `0/1` 离散轴；
- 百分比轨道使用 `0–100%`；
- RTT、Rate、Counter 以 `0` 为合理下界；
- dBm 依据有效样本加少量留白，不截断异常峰值；
- 不同单位仍不共用同一 Track 轴；事件仍使用独立事件时间线。

## 验证

- `HistoryV2Track.test.ts` 覆盖折叠、放大事件和拖动高度事件；
- 高度事件只更新展示状态，没有调用 Adapter；
- `vue-tsc -b` 通过；
- D0.1 共享 viewport、selectedTime、Navigator 和取消/缓存合同保留。

