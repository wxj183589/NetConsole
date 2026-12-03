# Stage 3 业务页面设计规范

## Token 与组件

| 用途 | 已有或新增 Token | 使用方式 |
| --- | --- | --- |
| 页面、面板、浮层 | nc-bg-app、nc-bg-panel、nc-bg-card、nc-bg-elevated | 页面背景、工作区卡片、抽屉和弹层分层 |
| 分隔与边框 | nc-divider、nc-border-light | 卡片边界及相关内容分区 |
| 文字 | nc-text-primary、nc-text-secondary、nc-text-tertiary | 主值、字段说明和次要信息 |
| 品牌与状态 | nc-primary、nc-success、nc-warning、nc-danger 及对应状态背景 | 悬停和选中反馈，状态同时保留文字 |
| 间距 | nc-space-1 至 nc-space-6 | 4、8、12、16、20、24 px |
| 形状与层级 | nc-radius-sm、nc-radius-base、nc-radius-lg、nc-shadow-floating | 保持控件、卡片和浮层层级 |
| 控件 | nc-control-height-compact、nc-control-height | 28、32 px，和 Element Plus 现有尺寸结合 |
| 表格密度 | nc-table-row-height-compact、nc-table-row-height、nc-table-row-height-comfortable | 34、40、50 px，宽松模式允许内容撑高度 |

定义见 Renderer 的 theme/tokens.css、dark.css、light.css 和 element-plus.css。沿用系统主题偏好和默认深色初始化。Vue 继承语义颜色，Element Plus 映射仍通过现有主题文件维护。

## 设备管理

应用模块导航复用 ModuleSidebar 的功能注册表与原收藏、最近访问状态。按收藏、最近访问和其余页面顺序展示，每个入口最多出现一次。模块搜索只筛当前允许访问的路由。设备组搜索属于 DeviceGroupPanel。

两栏沿用 DeviceGroupPanel、DevicePaneDivider 和 NcDataTable。仪表区合并标题、总数和工具栏，筛选和批量操作各有独立区域。覆盖式 ContextPanel 按基本信息、连接运行及工程关联排列，按现有记录显示非空字段。详情继续复用设备档案、编辑、控制台和采集任务入口。

Feega 写回只在专项工作树运行。优先把确认后的值落实为语义 Token，瞬时实验通过源码差异及双端计算值核对后撤销。
