## Phase D1.1 · Track 交互重构

### Track 标题栏

- 标题栏可拖动排序；保留上移/下移菜单作为键盘和精细调整入口。
- 折叠保留当前值、覆盖率、质量状态和操作入口。
- 放大保留同一查询结果、viewport、selectedTime 和时间同步；图表高度沿用 420–520 px 自适应区间。
- 更多菜单收纳显示/隐藏、排序和删除，避免常驻按钮挤压标题。

### 摘要

当前值、覆盖率和质量状态常驻；平均、最小、最大、样本数进入“统计详情”轻量 Popover。这样 Track 标题和图表尽早进入视野，同时没有删除业务统计。

### 图表

- 每个 Track 仍独立 Y 轴；状态轨道使用阶梯线，事件轨道使用 marker。
- 连续指标保留缺口和长历史 First/Min/Max/Last 结果。
- Track 内只保留 ECharts inside zoom，不再展示独立底部 dataZoom slider。
- 图表点击、axis pointer 和事件点击都写入同一个 `selectedTime`。

### 兼容性

`HistoryV2Track` 的查询输入仍是 `HistoryV2Result + HistoryV2Viewport`；拖动、折叠、放大、删除和排序都是前端交互状态，不修改数据层和数据库。
