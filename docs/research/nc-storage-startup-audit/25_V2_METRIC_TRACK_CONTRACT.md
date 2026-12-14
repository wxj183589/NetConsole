# Phase D0.1｜25 Metric Track 契约

状态：`PASS`（类型、状态分类和统计显示已实现）

## 定义

`apps/desktop_renderer/src/types/historyV2.ts` 新增：

```text
HistoryV2MetricDefinition
  key, label, unit, category, kind

HistoryV2Track
  id, metric, label, unit, category, kind, visible
```

`kind` 只允许：

```text
continuous | state | event
```

## 模块指标分类

| 模块 | 分类示例 |
| --- | --- |
| Ground | Heartbeat / MR、Quick Ping、MESH |
| MESH | 射频质量、设备资源、空口负载、链路速率、Counter |
| Online MR | 信号质量、RTT / 丢包、业务流量、信道负载、采集状态 |
| MR Archive | 信号质量、RTT / 丢包、业务流量、Session |

指标分类随当前 Tab 改变，页面不会把四个模块的指标放进一个全局选择器。

## 统计规则

- `count` 只统计非 null 样本。
- `min/max/average` 不把缺口当 0。
- `coverage` 使用当前时间域和分辨率计算期望样本数，再以有效时间戳计算覆盖率，上限 100%。
- `state` 当前值显示为在线/正常或离线/异常，并使用 `step: 'end'`。
- `event` 轨道不生成数值 Y 轴，显示事件点、级别、时间语义和 `raw_ref`。

## 兼容约束

Track 是 `HistoryV2Result` 的展示投影，不是新的存储权威。删除、排序和隐藏不会改动 Raw、SQLite、旧 API 或四个 Data Adapter 的事实来源。
