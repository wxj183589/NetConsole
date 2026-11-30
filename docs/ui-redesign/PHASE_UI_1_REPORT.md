# NetConsole Phase UI-1 验收报告

## 收尾验证

状态仍为 **PARTIAL**。设备列表的详情入口读取当前真实列表记录，显示地址、连接状态、分组、工程归属和最近采集任务，并保留档案导航。FIT-AP 详情沿用现有查询和 LLDP 数据，以 AC 和 AP ID 核对选中对象。任务页右栏复用任务详情、日志和结果组件，底栏沿用当前任务抽屉。窄窗口的二级导航可以手动展开。

本轮 Windows 原生操作验证了活动 Electron 主窗口的最大化、还原及调整尺寸，窗口 DPI 为 96。可用显示器列表只有一个。Renderer 定向 133 项、Python 定向 43 项和 Electron 定向 3 项通过。新增组织回归验证了显式确认、重命名持久化、UID、历史名称和设备关联。

ESLint 全文件扫描仍报告设备页和 AC 页的基线问题，涉及未用常量、计算引用和文件名过滤正则。本轮保留扫描结果。

正式 Electron 只读会话通过了设备列表详情、档案入口显示和右栏关闭。当前局点的 FIT-AP 资源页返回零行，无法选中 AP。底栏任务入口的 Electron 点击等待超时，自动化组件回归通过。

真实业务写入、跨显示器切换、FIT-AP 和任务右栏的真实 E2E、FIT-AP 序列号及历史任务关联仍有缺口。按当前验收门槛保持 UI-1，详情见[工作台未结事项](UI_REDESIGN_ISSUES.md)。

2026-12-01 · `codex-A/ui-1` · 基线 `74df78eb` · **PARTIAL**

## 产品集成

- `src/layouts/AppLayout.vue`、`GlobalNavigationRail.vue` 和 `ModuleSidebar.vue` 提供正式工作台。图标导航来自现有注册表，模块导航按活动路由显示，并以会话存储保留收藏与最近访问。原生标题区、版本、当前局点和 Backend 恢复逻辑继续使用原入口。
- 顶部复用 `WorkspaceTabBar.vue`、WorkspaceStore 和单一 `AppRouteView`。路由深链接、关闭、固定、溢出和 KeepAlive 保持既有契约。
- `components/workspace/ContextPanel.vue` 提供通用详情承载。组织工作台按节点、设备或 AP 切换内容，收缩保留选择，关闭释放中央宽度。同类任务信息通过稳定设备 ID 对应任务 Store，任务详细页通过既有路由打开。
- `GlobalTaskStatusBar.vue` 复用 `GlobalTaskCenter.vue` 现有 Store、列表调度与任务抽屉，状态计数按实际状态过滤。服务和无人值守采集来自既有健康响应，数据库按钮按权限查询现有数据库维护快照，统计范围为该快照。运行日志使用既有维护路由。
- `InfrastructureWorkbench.vue` 和 `infrastructurePresentation.ts` 增加类型筛选、区间入口和右侧上下文。组织工作台沿用组织结构 API、节点与资产编辑弹窗、工程关系编辑和 AP Identity 读取。参与收集状态继续使用现有资产编辑流程。站点删除继续走基础资料页的后端预检及既有约束。
- `i18n/runtime.ts` 补充主要 Shell 和筛选控件翻译。测试文件更新了新结构的选择器及导航、收藏和详情面板断言。

上述 Renderer 路径均相对于 `apps/desktop_renderer`。

## 变更影响与验证

共享 Shell 消费者包括所有子路由、标签持久化、Feature Gate、局点切换、任务抽屉和 Electron 主窗口。按 L3 验证。产品端写入、事务与修订管理仍由现有 API 承担。上下文读取沿用当前局点、节点 UID、设备 UUID 与任务 Store，不新增轮询。站点切换和保存仍使用既有失效流程。当前主工作树有独立任务进行中，本阶段使用独立工作树提交。合并后需在最终主线提交重跑相关消费者及 Electron 验证。

| 验证 | 状态 | 结果 |
| --- | --- | --- |
| Renderer TypeScript、Vite 构建 | PASS | 正式入口构建成功。现有 Console 高亮 CSS 与大型分块仍有构建提示 |
| Renderer 定向回归 | PASS | 15 文件、128 用例。含导航、标签、组织详情、基础资料、任务 Store 和任务抽屉 |
| Python 组织与 AP 上下文 | PASS | 5 用例 |
| Electron 工作区布局与 Main/Preload 构建 | PASS | 3 用例，Electron TypeScript 和构建通过 |
| 正式 Electron 开发态与组织真实只读 | PASS | 使用长期开发数据 Authority，采集关闭。真实局点视图加载组织和关联设备 |
| 1920×1080 / 2560×1440 / 125% | PASS | Electron Renderer 经 CDP 调整内容区与设备像素比，检查根布局宽度，截图及尺寸记录见下方 |
| Windows 系统 DPI 切换与现场写入验收 | PARTIAL | 125% 使用 Renderer 设备像素比模拟。物理显示器切换和实际数据写入留待验收 |

Workspace 证据目录为 `reports/tests/ui-1`，含 `electron-1920x1080-scale1.png`、`electron-2560x1440-scale1.png`、`electron-1920x1080-scale1.25.png` 和 `electron-layout.json`。

没有新增 RouterView、任务轮询或全局图表实例。正式构建仍按路由分块，MESH 不随 Shell 初次挂载。当前执行的是功能与布局验证，尚无冷启动、长会话或现场设备性能对比数据。

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。真实开发验收运行在只读业务模式。现有工程编辑及删除路径的自动化验证使用隔离测试数据。AP、设备或任务独立页面的全局上下文接入、Windows 原生 DPI 实机验证和后续模块迁移仍在后续阶段。
