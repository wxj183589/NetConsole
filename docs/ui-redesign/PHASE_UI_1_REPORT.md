# NetConsole Phase UI-1 验收报告

## 最终收尾本轮记录

本轮整体 **PARTIAL**。原始开发根完整备份至 `D:\NetConsoleData-ui1-backup-20261201`，再复制至独立验收根 `D:\NetConsoleData-ui1-acceptance`。复制各有 20,766 个文件，源目录与备份的 Robocopy 复核无增量。在验收副本重绑存储清单后，Electron 健康接口确认数据根为副本，后台采集状态为 `playback_only`。备份、复制日志和截图位于 Workspace 的 `reports/tests/ui-1`。

| 项目 | 状态 | 本轮证据 |
| --- | --- | --- |
| 组织真实写入和持久化 | PASS | Electron 编辑节点并保存改名，刷新和完整重启后读取新名称。UID、历史名称和 5 台设备关联保留。经 Electron 已认证会话的业务 API 预览、确认、保存并回读建设阶段和收集参与状态。 |
| 数据一致性和审计 | PASS | 样本原库 `devices.db` 和 `tasks.db` 的 SHA-256 等于备份。副本两库 `quick_check` 为 ok。读取到节点、组织资产及项目审计各 1、1、2 条。 |
| 组织写入错误及删除预检 | PARTIAL | 本轮 Python 隔离测试覆盖显式确认、拒绝写入和删除预检。未在真实副本上执行删除或人为构造失败。 |
| 设备 ContextPanel | PASS | 真实列表打开设备右栏，显示档案入口并关闭；两个内容区尺寸均有截图。 |
| FIT-AP ContextPanel | PARTIAL | 首选 AC 没有资源，改选同一局点中存有 189 条资源的 AC。真实列表打开、关闭、切换 AP 和完整详情通过。公共详情仍按后端既有约定隐藏序列号，逐 AP 采集历史仍缺少可验证的任务关联。 |
| 底栏入口与任务 ContextPanel | PASS | 修正 Element Plus 下拉菜单角色和触发器，任务抽屉挂载到窗口主体。真实 Electron 点击底栏成功统计，打开已有完成任务，右栏关闭通过。两个尺寸下任务右栏滚动内容宽度均为 449/449 px。 |
| 运行、失败任务实机覆盖 | PARTIAL | 当前局点真实任务列表仅返回 COMPLETED、CANCELLED。Renderer 行为测试覆盖活跃与失败状态，本轮未从真实运行验证这两类样本。 |
| 四类右栏双分辨率 | PASS | 组织、设备、AP 和任务分别生成 1920×1080 与 2560×1440 的真实 Electron 截图。以 `acceptance-*.png` 区分本轮证据。 |
| Windows 跨显示器 DPI | BLOCKED_EXTERNAL_ENVIRONMENT | 保留单屏原生窗口验证记录。实际会话没有第二个可用显示器，系统显示配置保留。 |
| 核心自动化 | PASS | TypeScript、修改范围 ESLint、Renderer 101 项、Python 48 项、Electron 3 项及 Electron TypeScript 通过。 |

ESLint 对照 `28ecdb10` 的设备页和 AC 页。移除设备页未使用常量，修正桌面能力计算引用。两处 Windows 文件名过滤继续拒绝 ASCII 控制字符，按行记录规则例外。TypeScript 同时校验运行时名称引用。

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。按产品门槛，仍需补齐 FIT-AP 序列号和采集历史，以及真实运行和失败任务样本。UI-2 尚未启动。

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
## UI-1 功能闭环补充记录

基线 `71f6c5a0`。产品功能门槛通过，阶段总状态为 **PARTIAL**。物理跨屏 DPI 仍为 `BLOCKED_EXTERNAL_ENVIRONMENT`，随发布验收收口。

| 门槛 | 状态 | 本轮证据 |
| --- | --- | --- |
| FIT-AP 序列号 | PASS | 序列号来自 AC 采集后保存的 AP 记录。验收副本真实 FIT-AP 接口读取 189 行，在 Electron 切换两台 AP 并比对详情接口和右栏。空白字段、有效值和公开接口脱敏使用独立自动化 fixture 验证。该局点样本均有存量序列号。 |
| FIT-AP 任务关联 | PASS | 以局点、AC UUID 和 AP UUID 匹配。记录单 AP 深度刷新、显式选择 AP 的详细刷新、单 AP 光衰刷新。在真实 Worker 和 Electron 中验证两台 AP 各自只显示自己的任务。第三台 AP 验证任务空态，链接打开对应任务，完整详情可打开。AC 全量和局点级任务、缺少身份依据的历史任务均排除。 |
| RUNNING、FAILED 与底栏 | PASS | 在验收副本通过正式 API 提交只读深度刷新。Worker 连接受控的 loopback 监听器后失败。Electron 底栏显示运行计数，经运行筛选打开同一任务，运行详情显示进度和日志区域，终态刷新为 FAILED。任务 `ac-web-34a1ae728b6f479c9ee39aa8a772b457` 验证 AC UUID、错误详情、8 行执行日志和 100% 终态进度。通过底栏另行打开既有成功任务。 |
| 右栏与分辨率 | PASS | 在正式 Electron 检查 AP、任务详情和关闭交互。本轮补充 AP、运行任务、失败任务各两张截图。设备与组织当前功能基线见下文前次验收。 |
| 定向回归 | PASS | Python AC API 与任务契约 16 项、Job Center 与任务存储 96 项、Renderer 37 项、Electron 3 项。Vue 和 Electron TypeScript、修改范围 ESLint、Ruff 与 Git 差异检查通过。 |
| 物理跨屏 DPI | BLOCKED_EXTERNAL_ENVIRONMENT | 双分辨率截图来自实际 Electron 内容区。物理跨屏切换等待有第二显示器的发布验收环境。 |

截图位于 Workspace 的 `reports/tests/ui-1/closure-*.png`。任务数据来自真实 Worker，连接失败由隔离环境控制。现场 AP 当前无重新采集验证，序列号证据使用隔离副本中已保存的真实采集记录。

本轮涉及 AC 详情 API、任务准备、终态记录、Job Center 查询和 FIT-AP 右栏。关联读取限于该局点最近 200 条相关 AC 任务，按 AP 返回最多 10 条。旧记录缺少明确的 AP 身份时保持空态。存量公开 Web 响应继续脱敏。权限、Worker 事件、任务状态、存储和查询消费者定向验证通过，Registry 要求的主线完整消费者套件留待最终合并提交复验。无新数据库字段、连接协议或轮询。

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。本轮设备与任务写入仅在 `D:\NetConsoleData-ui1-acceptance`。
