# NetConsole Desktop Workspace · Phase UI-0

## 设计方向

在现有 NetConsole 深蓝灰主题上，把模块入口、模块内导航、工作标签和对象详情放在不同层级。最左图标栏负责模块切换，工作标签保存本次会话的任务位置，中央呈现当前工作，右侧随选择显示对象详情。借鉴桌面工作区的交互模式，视觉和组件仍使用 NetConsole 的语义。

表格、树和图表各自采用合适的信息结构。品牌蓝用于选择与主要动作，状态同时用颜色和文字表达。备链路采用橙色虚线，主链路采用蓝色实线。

## 当前实现审计

| 范围 | 当前代码 | UI-0 设计决策 |
| --- | --- | --- |
| 应用壳 | [AppLayout.vue](../../apps/desktop_renderer/src/layouts/AppLayout.vue) 承担全局导航、打开页签和缓存 | 在独立入口验证图标栏、功能导航和可关闭详情 |
| 组织 | [RailTransitBaseDataView.vue](../../apps/desktop_renderer/src/views/rail-transit/RailTransitBaseDataView.vue) 与组织节点弹窗 | 目录内编辑，右侧连续浏览所属节点和设备 |
| 无线 | [AcManagementView.vue](../../apps/desktop_renderer/src/views/ac-management/AcManagementView.vue) | 控制器作用域贯穿 AP、分组、无线和邻居列表 |
| MESH | [MeshAnalysisView.vue](../../apps/desktop_renderer/src/views/rail-transit/MeshAnalysisView.vue) 与现有截图 fixture | 将常用六指标放在一屏，采用共享采样游标 |
| 任务 | [GlobalTaskCenter.vue](../../apps/desktop_renderer/src/task-center/components/GlobalTaskCenter.vue) | 全局状态栏与任务工作区联动，任务详情集中审阅 |

本轮对四个模块做源码审计，并通过现有合成 fixture 跑过 MESH 可视用例。现有 MESH 证据显示大图承担整段趋势浏览，标签密集时会互相遮挡。UI-0 的 5–30 分钟比较窗口验证短窗口同步读数，长日志缩放与抽样仍由现有产品实现承担。其他三个模块的现行界面仅做源码审计。

## 交付边界

独立 Vue/Vite 入口使用内存 fixture。生产 Renderer、Electron、FastAPI、数据与任务契约继续使用当前实现。通过用户设计验收后，再确定迁移顺序与外观兼容策略。

- [全局工作台](./GLOBAL_SHELL_SPEC.md)
- [组件清单与 Token 对照](./COMPONENT_INVENTORY.md)
- [组织结构](./ORGANIZATION_STRUCTURE_DESIGN.md)
- [AC 管理](./AC_MANAGEMENT_DESIGN.md)
- [MESH 分析](./MESH_ANALYSIS_DESIGN.md)
- [任务中心](./TASK_CENTER_DESIGN.md)
- [验收与复现步骤](./UI_ACCEPTANCE_REPORT.md)
