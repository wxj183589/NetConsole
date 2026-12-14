# D1.2 V2 业务工作区与公共 UI 设计

## 页面组合

业务页面只组合公共 UI 和业务状态，不把所有业务状态放进万能页面。

| 页面 | 公共组合 | 独立业务状态 |
| --- | --- | --- |
| Ground | `V2PageHeader`、现有状态/表格/事件组件、`ContextPanel` | `useGroundUnattended('live')` |
| Syslog | `V2PageHeader`、`V2QueryToolbar`、`V2StatusStrip`、`V2VirtualDataList`、`NcDataTable`、`ContextPanel` | Syslog 查询、接收/筛选/删除生命周期 |
| MESH | 现有 PageHeader、`V2StatusStrip`、`V2VirtualDataList`、`NcDataTable`、`ContextPanel`、现有 ECharts | MESH session、原始日志、图表缓存生命周期 |
| Ground Replay | 现有回放、归档、详情组件 | archive/replay context |
| Online MR | 现有实时采集页面 | 采集任务/设备接收/Renderer 展示生命周期 |
| History | `V2PageHeader`、`V2QueryToolbar`、`V2StatusStrip`、History Track/Navigator | HistoryV2 adapter、取消、缓存、统一光标 |

## 公共组件复用矩阵

| 公共契约 | Syslog | MESH | History | 说明 |
| --- | --- | --- | --- | --- |
| `V2PageHeader` | 独立 Syslog 路由 | 现有紧凑 Header | 已接入 | 标题、模式标识、动作统一 |
| `V2QueryToolbar` | 已接入 | 保留现有筛选工具栏 | 已接入 | 字段与动作通过 slot 组合 |
| `V2StatusStrip` | 已接入 | 已接入 | 已接入 | 不再复制业务统计卡样式 |
| `V2VirtualDataList` | 表格/流式切换 | 链路表格/虚拟列表切换 | 不适用 | 同一有界窗口化列表契约 |
| `NcDataTable` | 保留成熟表格 | 保留成熟表格 | 事件表 | 不以新组件替换成熟表格 |
| `ContextPanel` | Raw Syslog 详情 | MESH 分析上下文 | 事件详情仍为工作台内联 | 同时支持 `mode` 与布尔 `v-model` |
| Base/ECharts | 不作为主展示 | 现有 MESH 图表 | History Track/Chart | 实时与历史业务 adapter 独立 |

## 设计 Token

公共新增组件复用现有 `--nc-*` 和 Element Plus token：边框、背景、文本层级、状态色、8px 级间距、12px/13px 正文、18px 页面标题。组件只提供结构和交互契约，不重新定义业务颜色或数据语义。

## 关键取舍

History 的原有四个分析域 Tab 暂作为兼容分析域选择器保留；Ground、MESH、Online MR、Ground Replay 和 Syslog 已有独立路由或本轮新增独立路由。彻底删除 History 内兼容 Tab 需要单独的导航/用户习惯迁移，不在本轮扩大范围。
