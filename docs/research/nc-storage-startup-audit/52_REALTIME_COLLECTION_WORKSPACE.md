# D1.2 实时采集工作区审计

## 现状

`/rail-transit/online-mr` 已是独立车载 MR 实时采集入口，页面围绕采集对象、LOCAL 执行端、Task/Session、启动/停止/强制停止和状态刷新组织。Electron 隔离运行时实际显示“当前无实时采集任务”，因此本轮没有把历史数据循环播放成 Live。

地面无人值守 `/rail-transit/ground-unattended` 仍保留真实运行状态、Heartbeat/Ping、AC/MESH 和异常事件工作流；历史分析从独立 History 工作台进入。

## 数据边界

必须保持四层分离：设备采集、Backend 接收、Renderer 展示、历史归档。D1.2 只改 Renderer 页面组合和导航，没有改 Producer、数据库或采集任务配置。

## Electron 结果

| 检查项 | 结果 |
| --- | --- |
| 独立路由和页面身份 | PASS |
| 无实时任务时明确显示无任务 | PASS |
| 未使用定时器/Fixture 冒充 Live | PASS |
| 实际设备持续数据到达 | NOT VERIFIED；隔离 Electron 未启动设备采集 |
| 采集暂停/恢复实机链路 | NOT VERIFIED |

## 风险

真实设备采集验收需要用户授权和真实运行任务。本轮不连接设备、不下发命令、不修改采集配置，故整体只能标记 PARTIAL。
