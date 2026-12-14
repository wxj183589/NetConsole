# Phase D0.1｜24 V2 Track 可读性重构

状态：`PASS`（代码结构与合成数据路径）；真实 Electron 视觉验收：`NOT VERIFIED`

## 问题与决策

D0 原型把不同单位指标放进同一张图，导致多 Y 轴、图例和统计信息互相干扰。D0.1 将工作区改为纵向独立 Track：一个指标一条轨道，只有后续确认量纲和业务含义兼容时才允许合并。

实现文件：

- `apps/desktop_renderer/src/components/charts/HistoryV2Track.vue`
- `apps/desktop_renderer/src/components/charts/HistoryV2Chart.vue`
- `apps/desktop_renderer/src/components/charts/historyV2Chart.ts`
- `apps/desktop_renderer/src/views/rail-transit/RailHistoryV2View.vue`

## Track 类型

| 类型 | 例子 | 图形 | 语义 |
| --- | --- | --- | --- |
| `continuous` | RSSI、RTT、CPU、Memory、Rate、Busy | 独立折线图 | null 保持缺口，不插值 |
| `state` | MR 在线、MESH 状态、Session 状态 | 阶梯线，0/1 轴 | 保留状态切换时间与持续区间语义 |
| `event` | Ping 异常、MESH 切换、采集缺口 | 独立事件时间线 | 事件不再伪装成连续数值 |

每条 Track 展示：当前值、平均值、最小值、最大值、样本数、覆盖率、质量标签、单位和来源时间轴。轨道高度约 164px，标题和统计区约 42px，支持页面纵向滚动。

## 轨道管理

- 添加 Track：按当前模块分类搜索，只显示当前模块相关指标。
- 隐藏/显示：不删除查询结果，重新显示时不重复构造数据事实。
- 删除：移除对应指标请求；事件轨道也可独立删除。
- 上移/下移：调整轨道顺序。
- 已添加指标显示为绿色并禁用重复添加。

旧版数据 Adapter、`HistoryV2Result`、缓存、取消、事件和对账契约均保留；本轮只改变展示层和交互状态。
