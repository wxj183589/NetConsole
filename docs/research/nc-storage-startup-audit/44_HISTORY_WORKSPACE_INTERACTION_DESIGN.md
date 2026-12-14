## Phase D1.1 · 历史数据工作台交互设计

### 交互主流程

`选择数据源 / MR → 打开指标 Popover → 按类别或搜索添加 Track → 在独立 Track 中观察趋势 → 用共享光标对比 → 在事件面板定位 Raw 证据 → 用底部 Navigator 缩放、拖动和回放`

### Argus 参考与 NC 业务化处理

| Argus 交互 | NC 实现 | NC 语义约束 |
| --- | --- | --- |
| 指标搜索、分类、添加 | 当前模块的紧凑 Popover、左侧分类、已添加/源无数据状态 | Ping RTT 与 Heartbeat 只保留规范指标；Quick Ping 独立 Source ID |
| 多指标独立轨道 | `HistoryV2Track` 独立 Y 轴、摘要、折叠、放大、排序、调高 | 不同单位不共轴；状态/事件不画成普通连续线 |
| 单一时间导航 | `HistoryV2TimeNavigator` sticky 底部控件、Overview、范围 Slider | 所有 Track 共用 `viewport` 和 `selectedTime` |
| 全局光标 | ECharts axis pointer → `selectedTime` → 全 Track 竖线和共享读数条 | 缺失点显示“无数据”，不填充 0 |
| 事件标记 | Event Track 只保留 marker，详情移入折叠面板 | 点击事件定位时间并显示 source、time semantic、Raw ref |
| 长历史概览 | 时间桶和现有 First/Min/Max/Last 结果继续复用 | 不重新加载全目录，不改 Raw |

### 已实现与非目标

已实现：单全局时间控制、范围拖动/滚轮缩放/双击还原、回放速度入口、紧凑指标选择、Track 拖动排序、共享光标、事件过滤和有界渲染。

非目标：不引入新的归档查询服务、不改变 Adapter/SQLite/Schema、不把 Quick Ping 伪造成真实可用数据、不重写旧业务页面。
