# 组件清单与 Token 对照

| 项目 | 来源 | UI-0 使用方式 |
| --- | --- | --- |
| 品牌、状态、字体、间距 | [tokens.css](../../apps/desktop_renderer/src/theme/tokens.css) | 品牌蓝与状态语义直接读取 CSS 变量，沿用 40 px 表格行高 |
| 深色表面和浮层 | [dark.css](../../apps/desktop_renderer/src/theme/dark.css)、[Element Plus 映射](../../apps/desktop_renderer/src/theme/element-plus.css) | 页面、侧栏、浮层、选中和边框按现有语义变量着色 |
| 状态 | [NcStatusTag](../../apps/desktop_renderer/src/components/NcStatusTag.vue) | 复用现有状态名称、状态点与 ElTag 映射 |
| 图标 | Renderer 已使用的 Element Plus Icons | 保持线性图标；纯图标控件提供名称、焦点和悬停提示 |
| 生产表格 | [NcDataTable](../../apps/desktop_renderer/src/components/table/NcDataTable.vue) | 原型固定小样本用本地 GridTable 验证列顺序、状态单元格与选择；正式表格迁移应使用 NcDataTable 的列宽和偏好能力 |
| 图表 | [ECharts Token 适配器](../../apps/desktop_renderer/src/theme/echarts.ts) | 共享轴线和提示框颜色，原型封装尺寸监听、样本线及销毁 |
| 页面与详情 | [原型 PageFrame](../../apps/desktop_renderer/prototypes/ui-0/PageFrame.vue) | 独立控制溢出和右栏，可由业务页注入不同结构 |
| 表单 | 原生 Select、Input、Dialog | 模拟编辑和入队；验证焦点、字段和取消 |

现行 Token 的展开侧栏为 208 px，UI-0 的模块导航目标为 232 px。原型用局部尺寸定义新增栏位，图标栏复用现行 56 px 折叠值。首选操作色直接读取 `--nc-primary`，深色应用背景读取 `--nc-bg-app`。原型避免使用旧品牌渐变。正式迁移验收后再决定是否将原型几何值提升为产品 Shell Token。
