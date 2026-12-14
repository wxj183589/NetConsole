# D1.2 导航与路由设计

## 既有路由

| 路由 | 页面 |
| --- | --- |
| `/rail-transit/ground-unattended` | 地面无人值守实时监控 |
| `/rail-transit/ground-unattended-replay` | 地面无人值守归档回放 |
| `/rail-transit/syslog` | 独立 Syslog 日志工作区（本轮新增） |
| `/rail-transit/mesh-analysis` | MR 原始 MESH 分析 |
| `/rail-transit/online-mr` | 车载 MR 实时采集 |
| `/rail-transit/online-mr-analysis` | 车载 MR 归档回放 |
| `/rail-transit/history-v2` | 综合历史趋势分析 |

新增 Syslog 项目只在旧版 Rail 模块下注册，未新增一级导航，避免破坏原有用户习惯。旧 Ground 内 Syslog Tab 继续保留作为兼容入口。

## 按需加载

路由使用动态 import；AppLayout 的工作区 Tab 和业务页面继续按需挂载。History 原有 lazy Tab 保留。公共组件无后台轮询、无数据扫描；数据生命周期仍由各业务页面负责。

## 兼容说明

History 内四个分析域 Tab 暂未删除，作为 D0/D1.1 兼容入口保留。独立业务路由已可直接进入，后续若要完全移除兼容 Tab，应另行做导航迁移和用户行为验收。
