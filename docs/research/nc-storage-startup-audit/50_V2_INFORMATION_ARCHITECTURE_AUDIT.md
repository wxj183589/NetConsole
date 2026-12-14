# D1.2 V2 信息架构审计

## 结论

旧版 NetConsole 已具备可复用的 AppLayout、全局导航、模块侧栏、工作区 Tab、`ContextPanel`、`NcLogWorkspace`、`NcDataTable`、MESH 图表和历史 Track。D1.2 本轮没有重写这些成熟组件，而是补齐公共 V2 组合层，并将 Syslog 增加独立路由入口。

## 现状矩阵

| 工作区 | 现有入口 | 主要职责 | 时间语义 | 主要展示 | 本轮处理 |
| --- | --- | --- | --- | --- | --- |
| 地面无人值守 | `/rail-transit/ground-unattended` | 运行监控、MR/Heartbeat/Ping、AC/MESH、异常 | 当前运行/增量 | 状态卡、表格、事件、详情 | 保留；不改采集链路 |
| 地面归档回放 | `/rail-transit/ground-unattended-replay` | 归档、运行回放、历史 Syslog | 归档时间/设备时间 | 回放控件、归档表、详情 | 保留独立入口 |
| Syslog | 原先嵌入 Ground Tab；新增 `/rail-transit/syslog` | 实时接收、历史检索、筛选、原始证据 | `receive_time` 与设备时间分离 | 表格或有界虚拟列表 | 新增独立路由壳，复用原页面/Context |
| MR 原始 MESH | `/rail-transit/mesh-analysis` | 原始日志、链路、RSSI、统计、导出 | 原始样本时间 | 表格、图表、详情、Raw | 保留专业页面；链路预览复用 VirtualDataList |
| 车载 MR 实时采集 | `/rail-transit/online-mr` | 真实采集任务状态和控制 | 采集接收时间 | 任务状态、控制、当前采集 | 保留独立入口；未伪造实时流 |
| 车载 MR 归档回放 | `/rail-transit/online-mr-analysis` | Session、解析、指标和报告 | Session/归档时间 | 表格、MESH 图表、详情 | 保留独立入口 |
| 历史数据分析 | `/rail-transit/history-v2` | 跨指标趋势、Track、时间联动 | 查询窗口/统一光标 | Track、Navigator、事件 | 保留 D1.1 工作台；兼容分析域 Tab 暂未删除 |

## Electron 基线证据

本轮基线由真实 Electron 采集，启动端口为 5183/8100/9239，运行模式为隔离测试运行时。截图位于 `diagnostic/phase-d1.2/audit-baseline/`：

- `01-history-1309x780.png`、`02-history-1600x900.png`、`03-history-1920x1080.png`：历史工作台基线。
- `04-ground-1600x900.png`、`05-mesh-1600x900.png`、`06-online-realtime-1600x900.png`、`07-online-archive-1600x900.png`、`08-ground-replay-1600x900.png`、`09-logs-1600x900.png`：业务入口基线。

基线确认历史页仍承载四个分析域 Tab，Syslog 仍嵌在 Ground Tab，MESH/Online MR 已有独立路由但公共交互契约不统一。

## 边界

本轮只修改旧版 Renderer 导航和公共 UI 组合层；没有访问 NetConsole-Next，没有修改数据库 Schema、采集逻辑、正式数据或 Raw 文件。
