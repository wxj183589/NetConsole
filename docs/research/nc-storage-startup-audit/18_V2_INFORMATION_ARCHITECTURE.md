# Phase D0｜18 V2 信息架构

状态：`PARTIAL`（四个隔离 V2 标签页原型已落地；尚未嵌回每个旧页面的原生业务 Tab）

## 边界

旧版入口、旧 API、旧数据库、采集器、历史查询和回放继续保留。D0 新增一个轨道交通模块内的只读入口：

`/rail-transit/history-v2` → `RailHistoryV2View.vue`

该入口内部提供四个 V2 标签页，作为后续分别嵌回 Ground、MESH、Online MR 实时和 Online MR 归档页面的安全垂直切片。它不修改原有四个页面的业务状态机。

## 四个标签页

| 标签页 | 第一层上下文 | 第二层内容 | 证据入口 |
| --- | --- | --- | --- |
| 地面无人值守 V2 | site / train / MR / 时间范围 | MR 在线、Heartbeat、Ping、丢包、MESH、Syslog/AC/AP 事件 | 事件 `raw_ref`、时间语义 |
| MR 原始 MESH V2 | MR / AP / 区间 / Session | RSSI、CPU、Memory、Tx/RxBusy、Rate、Noise、TxDesFreeCnt | MESH 原始日志引用 |
| 车载 MR 实时采集 V2 | MR 列表 / 采集状态 / 暂停状态 | 实时曲线、多 MR、多指标、数据质量和事件 | collector/raw 引用 |
| 车载 MR 归档回放 V2 | Session / 归档完整性 / 时间范围 | 长历史曲线、事件、缺口、区间比较 | archive/raw 引用 |

## 统一布局

```text
模块标题 + 只读/数据模式
└─ 查询栏：时间范围、分辨率、MR、指标、刷新/跳转/暂停
   ├─ 数据质量带：范围、点数、缺口、降采样、查询模式
   ├─ 指标摘要：count / min / max / average / quality
   ├─ 时间图：多指标、多 Y 轴、缩放、平移、事件线、选中时刻
   └─ 事件与 Raw 证据：独立事件结构、时间语义、raw_ref
```

## 事实来源边界

- 事件不是曲线点；事件使用独立 `HistoryV2Event`。
- 指标点保留 `source_id`、`data_quality`、`aggregation_type` 和 `raw_ref`。
- “采集时间”“事件发生时间”“接收时间”“归档时间”不互换。
- 缺口使用 `null`/缺口质量，禁止用前后点插值。
- V2 当前只使用 `synthetic-isolated`，真实来源绑定标为 `NOT VERIFIED`。
