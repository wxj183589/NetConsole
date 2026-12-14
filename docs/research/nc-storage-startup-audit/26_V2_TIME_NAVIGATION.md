# Phase D0.1｜26 V2 时间导航

状态：`PASS`（共享 Navigator 与 Track viewport 联动）；真实 Electron 手势验收：`NOT VERIFIED`

## 实现

组件：`apps/desktop_renderer/src/components/charts/HistoryV2TimeNavigator.vue`

页面和所有 Track 共享：

```text
HistoryV2Viewport { start_time, end_time }
selectedTime
full_start_time / full_end_time
```

## 支持范围

- 最近 5 分钟、15 分钟、1 小时、6 小时、12 小时、24 小时、7 天、30 天；
- 自定义起止时间；
- 历史模式 / Live 模式切换；
- 回到最新；
- 暂停/继续按钮；
- ECharts DataZoom 缩放/平移；
- 底部 Overview Navigator 拖动可视区间；
- 点击 Overview 事件点和事件列表定位所有 Track；
- 跨日期显示完整年月日和时分，避免只有时分秒造成歧义。

## 联动规则

任意 Track 的 DataZoom 或光标事件回写共享 `viewport`/`selectedTime`；其余 Track 重新应用同一时间域和游标。没有样本的 Track 保持空值，不显示 0。

事件点击顺序为：定位共享时间 → 展示事件详情 → 显示来源、时间语义和 Raw 引用。当前 Raw 引用仍为合成 fixture URI，真实日志定位留待 D1 授权接入。

## 限制

本轮的 Live 模式只改变展示控制状态；没有启动真实采集或轮询线程，符合 D0.1 禁止接入未经授权真实数据的边界。实时消费队列与真实时间回放仍由后续 D1 只读接入完成。
