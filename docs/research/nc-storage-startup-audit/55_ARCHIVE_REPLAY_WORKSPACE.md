# D1.2 归档回放工作区

## 路由与职责

Ground 归档回放使用 `/rail-transit/ground-unattended-replay`，车载 MR 归档分析使用 `/rail-transit/online-mr-analysis`。两者都是独立路由，不再依赖 History 页面承载文件管理或 Session 管理。

Ground Replay 继续复用既有归档校验、运行选择、时间范围、回放、暂停/继续、Syslog 详情和 Raw 引用；Online MR Analysis 继续复用 Session、解析数据库、MESH 动态图、原始文件和报告能力。

## 时间边界

归档回放使用历史/归档时间语义；实时采集使用当前接收/采集生命周期；History 使用统一查询窗口和共享光标。公共 UI 只传递明确的时间范围或选中对象，不把所有页面塞进一个全局时间 Store。

## Electron 结果

`08-ground-replay-1600x900.png` 和基线中的 Online MR 归档截图确认两个独立入口、无归档时的空状态和只读说明。真实设备文件播放、长历史跳转和原始记录定位沿用 D1.0/D1.1 证据，本轮未重新读取备份源。
