# NetConsole V2 UI 完整性专项审查

审查日期：2026-12-30 UTC
审查基线：GitHub `nc-v2@25aad1e8b3a2834770079636292198e7b7531d7f`
产品判断：V2 是正式产品；本报告不把 `nc-v1`、V1 数据根或旧数据库作为 V2 运行证据。

最新提交仅更新 `docs/development/V2-Takeover-Gaps.md` 的验收证据与基线说明，未改变 Electron 入口、Renderer 路由、Product Guard、设备 Catalog API 或 V1 调用链；因此本报告对运行代码的审查结论保持不变。

## 1. 结论摘要

- Electron 正式入口已经进入 `entry.ts → v2-product-entry.ts → persistent-catalog-entry.ts → v2_persistent_product_child.py → v2_persistent_catalog.py`，没有从正式 V2 入口加载旧 `electron_runtime` 或旧 API Renderer。
- `/network/devices` 在可信 V2 Product 运行时实际挂载 `DeviceManagementInventory.vue`。旧 `DeviceManagementView.vue` 只存在于无 V2 绑定的兼容/TEST 分支；Product 分支在绑定缺失时明确报错，不回退旧设备页。
- V2 Product 使用单独的 `visibleV2ProductNavigation()` 和 `enforceV2ProductRoute()`。旧地址仍保留少量隐藏兼容重定向，但不会成为正式导航页面；不支持的页面进入 `v2-product-unavailable`。
- 截图中的设备数为 0，源码能排除“旧页面覆盖”“旧数据库回退”“硬编码设备”三类原因。正式页请求的是当前绑定 `site_id + launch_id` 的 `/api/v2/integer/catalog/devices?inventory=true`，后端从该局点的 `static` Catalog `devices` 表读取整数身份。若返回空数组，页面直接显示空状态。
- 截图中的“基础资料只读”与“0 台”是两个独立状态：只读来自当前 `ready` 能力未授予 Static 元数据写权限；0 台来自当前 Static 查询为空或筛选/局点上下文不匹配。仅凭源码不能把“确实没有设备”和“当前局点/数据目录错误”二选一，必须在受控现场读取同一 `site_id + launch_id` 的就绪响应和设备接口响应。
- 没有发现已证实的 P0。已确认的核心风险是 P1 级的设备资料可用性/写权限闭环和运行身份可见性；其余主要为 P2 一致性与可诊断性问题。

## 2. 正式入口、Shell、路由和调用链

### 2.1 正式入口

| 层级 | 证据 | 结论 |
| --- | --- | --- |
| Electron Main | `apps/desktop_electron/src/main/entry.ts` | 默认 Product 分支动态加载 `v2-product-entry`；Catalog 分支仍是同一 V2 持久 Catalog，不是 V1。 |
| Product Main | `apps/desktop_electron/src/main/v2-product-entry.ts` | 委托 `startSelectedPersistentCatalog(..., 'product')`。 |
| V2 Backend child | `src/netconsole/backend/v2_persistent_product_child.py`、`v2_persistent_catalog_child.py` | 通过 V2 持久 Catalog 建立受保护 loopback API。 |
| V2 Backend API | `src/netconsole/backend/v2_persistent_catalog.py` | 明确标注无 legacy fallback；设备查询、局点配置、任务和采集能力均由 V2 Catalog 路由装配。 |
| Renderer URL | `persistent-catalog-entry.ts` | Product 窗口加载 `/network/devices?persistent_catalog=1&v2_product=1`。 |
| Renderer Product 模式 | `apps/desktop_renderer/src/main.ts`、`router/v2ProductGuard.ts` | 先验证 `persistent-readonly`、模型、Schema、局点和 launch，再进入 Product Shell；失败时不启动旧版。 |

### 2.2 Shell 和导航

正式 Shell 是 `AppLayout.vue`，由标题栏、`WorkspaceTabBar`、`GlobalNavigationRail`、`ModuleSidebar`、`AppRouteView`、`GlobalTaskStatusBar` 组成。Product 模式选择 `visibleV2ProductNavigation()`，而不是普通 Web/旧运行时的 Feature 导航。

Product 导航的根模块为：

- 设备资料：设备管理、设备档案；
- 控制台；
- 无线管理：AC 管理；
- 轨道交通：组织结构、轨旁 AP 业务、基础资料、AP 布点设计、地面无人值守、归档回放、车载 MR 实时/归档、无线通信历史，以及替换后的 MR 原始日志预览；
- 任务中心：动态任务项、配置采集中心、其他网络设备任务；
- 文件管理；
- 网络服务：网络测试与计算、流量测试、无线扫描；
- 软件说明与维护：运行日志与关于、正式包环境自检、局点与数据管理、系统设置。

`registry.test.ts`、`router/index.test.ts` 和 `productRoute.integration.test.ts` 已对导航叶子与命名路由、重复导航 ID/路径、Product 路由封锁进行断言。当前没有发现同一个 Product 导航叶子同时挂两个正式页面。

### 2.3 正式页面清单

下表按实际路由和调用链建立，不能只按组件名称判断。

| 页面/业务 | 正式路由 | 实际 Vue 组件 | Product 导航 | V2 接入判断 |
| --- | --- | --- | --- | --- |
| 设备管理 | `/network/devices` | `DeviceManagementRouteView.vue` → Product 时 `DeviceManagementInventory.vue` | 是 | 原生 V2 Integer Catalog；旧页只在兼容/TEST 分支 |
| 设备档案 | `/devices/archive` | `DeviceArchiveListView.vue` | 是 | V2 整数身份、Static 读取/导出 |
| 设备详情 | `/devices/:deviceId` | `DeviceDetailView.vue` | 隐藏资源路由 | 仅接受精确整数设备身份和局点查询 |
| 设备控制台 | `/console` | `ConsoleEntry.vue` | 是 | Product 资源工作区 |
| AC/FIT-AP 工作台 | `/ac-management` | `WirelessWorkbenchView.vue` | 是 | Product 入口；FIT-AP、光衰通过工作台/原生能力进入 |
| AP 扩展信息 | `/ac-management/extensions` | `AcWebParityView.vue` | 否 | 路由存在，但 Product Guard 未放行，进入不可用页 |
| 组织结构 | `/rail-transit/infrastructure` | `RailTransitInfrastructureView.vue` | 是 | Product 路由 |
| 轨道交通基础资料 | `/rail-transit/base-data` | `RailTransitBaseDataView.vue` | 是 | Product 路由 |
| AP 布点设计 | `/rail-transit/ap-design` | `RailApDesignView.vue` | 是 | Product 路由 |
| 地面无人值守实时 | `/rail-transit/ground-unattended` | `GroundUnattendedEntry.vue` | 是 | Product 只放行 Quick Ping、Heartbeat、Syslog、AC/MR Mesh-Link tab |
| 地面无人值守回放 | `/rail-transit/ground-unattended-replay` | `GroundUnattendedReplayView.vue` | 是 | Product 只读回放 |
| 轨旁 AP 业务 | `/rail-transit/trackside-ap-business` | `TracksideApBusinessView.vue` | 是 | Product 路由；设备/地址须在当前 Static 绑定 |
| MR 原始日志分析旧页 | `/rail-transit/mesh-analysis` | 非 Product 才加载 `MeshAnalysisView.vue` | 被替换 | Product 构建/Guard 重定向不可用 |
| MR 原始日志预览 | `/rail-transit/mr-log-preview` | `V2LocalMeshLogView.vue` | 是 | Product 原生只读预览 |
| 车载 MR 实时 | `/rail-transit/online-mr` | `OnlineMrRealtimeEntry.vue` | 特殊放行 | 仅清理旧查询参数后进入 |
| 车载 MR 回放 | `/rail-transit/online-mr-analysis` | `OnlineMrAnalysisEntry.vue` | 特殊放行 | 旧 session/device 查询不会恢复到 Product |
| 无线通信历史 | `/rail-transit/history-v2` | `RailHistoryV2View.vue` | 是 | Product 可见；Registry 当前仍标为 `UI_ONLY/READ_ONLY`，完整度需继续验收 |
| 配置采集中心 | `/config-center` | `ConfigCollectionEntry.vue` | 是 | Product 显式解开 internal-only |
| 文件管理 | `/file-manager` | `FileManagerEntry.vue` | 是 | Product 只允许 `sftp`/空 view；本地下载被拒绝 |
| 设备诊断下载 | `/device-files/diagnostics` | `DeviceDiagnosticDownloadView.vue` | 否 | 路由存在，但不在 Product 路由白名单 |
| 任务中心 | `/tasks`、`/tasks/:kind` | `JobCenterView.vue` | 是 | 任务种类由 `deviceTaskEntries` 动态注册 |
| 局点与数据管理 | `/storage-management` | `SiteStorageView.vue` / `SiteStoragePanel.vue` | 是 | Product 只显示当前已核验局点；切换由窗口“局点”菜单负责 |
| 正式包环境自检 | `/runtime-self-check` | `RuntimeSelfCheckView.vue` | 是 | Product 路由 |
| 系统设置 | `/settings` | `SystemSettingsView.vue` | 是 | Product 路由 |
| 日志与关于 | `/logs` | `SystemMaintenanceEntry.vue` | 是 | Product 只允许 logs/about/command-reference tab |
| 网络测试与计算 | `/tools/connectivity` | `NetworkToolsView.vue` | 是 | Product 路由 |
| 流量测试 | `/tools/traffic` | `TrafficEntry.vue` | 是 | Product 路由 |
| 无线扫描 | `/tools/wireless-scan` | `WirelessScanView.vue` | 是 | Product 路由 |
| 网络测试组件/本机监听/外部工具 | `/tools/network-components`、`/tools/network-services`、`/tools` | 对应工具组件 | 否 | 组件和路由存在，但当前 Product 导航/Guard 未接入 |

### 2.4 新旧 UI 混用判断

已确认的“旧”部分主要是兼容路由和未接管页面，不是 Product 正式页面覆盖：

- `DeviceManagementView.vue` 由 `DeviceManagementRouteView.vue` 的 `legacy` 分支异步加载；Product 运行时没有 persistent binding 时进入错误页，不回退到它。
- 旧 AC/FIT-AP、Syslog、网络工具、文件管理地址通过隐藏 redirect 保留历史 URL，但 Product Guard 会把不支持的查询或页面导向 V2 不可用页。
- `MeshAnalysisView.vue` 只在非 `v2-product` 构建分支加载，Product 使用 `V2LocalMeshLogView.vue`。
- `V2IntegerDeviceManagementView.vue` 是独立 Integer/TEST 或 Catalog 只读入口；正式 Product 的 `/network/devices` 选择的是成熟库存页 `DeviceManagementInventory.vue`。这不是旧页面覆盖，而是两个 V2 原生设备实现的表面分层；但容易造成维护者误以为前者是正式 Product 页面。

因此，当前正式产品不是“旧页和新页同时被导航调用”，而是“正式 Product、独立 Catalog/TEST、兼容路由三套显式分支共存于同一源码”。这满足运行时 fail-closed，但增加了导航和页面清单维护成本。

## 3. 局点与设备数据链核查

### 3.1 局点管理

Product 窗口的“局点”菜单由 Main 生成，选项来自已核验 `siteChoices`，切换由 Main 关闭当前 owner、核验新局点并重新打开窗口完成。Renderer 的 `CurrentSiteIndicator` 在 Product 模式点击时只提示“请从窗口菜单切换”，`SiteStoragePanel` Product 分支也只读当前局点 Profile，并提示：

> V2 局点由窗口菜单管理，请从局点菜单切换。

这与截图一致，属于当前设计，不是意外调用旧局点管理页。Product 站点状态恢复依赖重新启动后的持久登记、Static Profile 和 `site_id + launch_id` 校验；本轮源码没有发现把 V1 站点注册表作为 Product 运行时数据源的路径。

### 3.2 设备列表实际调用链

1. `DeviceManagementRouteView.vue` 读取 Electron Runtime binding，并请求 `/api/v2/integer/ready`。
2. Product 分支只在 `model/schema/status/site_id/launch_id` 全部匹配时挂载 `DeviceManagementInventory.vue`。
3. `useDeviceInventory.ts` 请求 `listIntegerInventory()`。
4. Renderer 请求：

   `GET /api/v2/integer/catalog/devices?site_id=<site>&inventory=true&limit=<n>`

   搜索、组织和类型筛选只通过同一接口的 `search/org_id/unassigned/kind` 参数传入。

5. `v2_persistent_catalog.py` 的 `/api/v2/integer/catalog/devices` 在 `inventory=true` 时调用 `IntegerCatalog.list_inventory_devices()`。
6. `v2_integer_catalog.py` 只读当前局点的 `static` 数据库，查询 `devices` 表并联接当前有效管理地址和设备工程属性。
7. 返回空 `items` 时，页面显示 `没有符合条件的设备`；异常时才显示 `设备资料暂不可用`。没有旧数据库、旧 UUID、静态硬编码或 TEST 数据回退。

### 3.3 截图“0 台”的证据边界

可以确认：

- 不是旧 `DeviceManagementView.vue` 把新页覆盖掉；
- 不是从旧 API 或旧数据库读取；
- 不是设备身份类型转换失败后偷偷回退；
- 页面初始加载确实发起 V2 Static inventory 查询；
- 前端未把空数组改成非空，也没有硬编码设备。

尚不能仅凭仓库源码确认：

- 该选定局点的 `static.sqlite3` 的 `devices` 表是否真的为空；
- 运行中的 Product 是否绑定到用户以为的局点；
- 运行中的 `site_id` 是否与请求的 `site_id` 相同；
- 是否存在未返回 200 的 API/数据库错误（该类情况应显示“资料暂不可用”，但现场截图需对照 Network/Backend log）；
- 当前筛选是否残留了搜索、组织或类型条件。

现场核验必须保存同一时刻、同一会话的以下三项，不得读取 V1 数据库替代：

1. `/api/v2/integer/ready` 的 `site_id`、`launch_id`、`status`、各设备能力字段；
2. `/api/v2/integer/catalog/site-profile` 的局点 Profile；
3. `/api/v2/integer/catalog/devices?inventory=true` 的 HTTP 状态、查询参数、`items` 数量和错误正文。

若 1/2 指向预期局点且 3 返回 200 空数组，根因是该 V2 Static 局点确实没有设备或导入尚未发布；若 1/2 局点不符，根因是局点切换/登记；若返回 4xx/5xx，根因是 API/Static 读链路；若只带筛选参数返回空，则是查询条件问题。

## 4. 版本、构建和源码 Commit 一致性

### 已有保护

- `src/netconsole/core/version.py` 将 V2 产品版本定义为 `1.6.0-dev.0`，与历史 `APP_VERSION=v1.5.29` 分开。
- `apps/desktop_electron/scripts/build.mjs` 生成独立 `netconsole-v2-product` 包，不沿用 `apps/desktop_electron/package.json` 的历史 host 版本作为 Product 包版本。
- `apps/desktop_renderer/vite.config.ts` 生成包含完整 Git SHA、前后端 commit、构建号和 build ID 的 Renderer metadata。
- `package-v2-product.mjs` 在准备/打包时校验 Renderer、Backend 和当前 source commit 完全一致，并校验 Product package 名称、版本和 appId。
- `v2-product-build.test.mjs`、`v2-product-packaging.test.mjs` 已覆盖正式 V2 bundle 的入口和 provenance 约束。

### 当前缺口

正式 Product 的 `AppLayout.vue` 在 Product 分支只调用 `/api/v2/integer/ready` 和 `getAppInfo().version`。它不会像普通旧/开发页面那样读取 `/api/health` 和 `desktop-renderer-build-meta.json`，也不会在 Shell 中显示 source SHA、Renderer/Backend build ID 或 dirty 状态。

因此当前结论是：

- 构建期一致性：有强校验；
- 源码层版本：V2 Product 与历史 host 版本并存，但脚本有意生成独立 Product 包；
- 运行时实际包/源码 Commit 可见性：不足，不能只通过正式 UI 反证“当前运行包就是该 SHA”。

## 5. 严重程度问题清单

### P0：阻止正式使用

本轮未发现可由源码单独证实的 P0。

### P1：明显影响核心业务

| ID | 问题 | 证据/影响 | 处理边界 |
| --- | --- | --- | --- |
| P1-UI-001 | Product 设备管理在现场表现为“只读 + 0 台” | 正式页只读 V2 Static；写能力依赖受保护的 runtime admission/metadata writer；空数组不回退、不诊断数据目录。核心设备管理无法继续配置时直接影响业务。 | 需 ROG 协调 Product admission、Static 发布、局点绑定和现场核验；本轮不改公共架构。 |
| P1-UI-002 | 正式 Product 缺少可见的 Renderer/Backend/source SHA 运行身份 | 构建脚本强校验，但 Product Shell 只显示 App version，无法从实际运行窗口证明包与源码 commit 一致。 | 需 ROG 决定统一运行身份展示/诊断协议；不在本轮单独改 Shell。 |
| P1-UI-003 | Product 页面集合仍有明确的未接入业务页面 | AP 扩展信息、设备诊断下载、网络测试组件、本机监听服务、外部工具等有路由/组件但不在 Product 白名单；历史页 Registry 仍标为 UI_ONLY/READ_ONLY。 | 由业务 Owner 按接管矩阵决定正式接入或明确产品不包含，不能靠放开 Guard 解决。 |

### P2：体验和一致性问题

| ID | 问题 | 证据/建议 |
| --- | --- | --- |
| P2-UI-001 | 空设备列表把“无设备”“筛选无结果”“局点错误”都呈现为同一文案 | `DeviceManagementInventory.vue` 在无错误空数组时统一显示“没有符合条件的设备”。建议显示当前局点、筛选摘要和 Static 读回状态；不应切到旧数据源。 |
| P2-UI-002 | 只读时仍显示“新建设备”“导入”等入口，只是 disabled | 现场容易误认为按钮失效或页面未加载能力。可改为能力说明/权限提示，但必须保留 fail-closed。 |
| P2-UI-003 | Product 局点切换由原生菜单负责，Renderer 站点按钮只弹提示 | 行为安全且与当前设计一致，但发现性弱；可增加“打开局点菜单”的明确视觉提示，不应在 Renderer 再造第二套切站。 |
| P2-UI-004 | 同一源码同时保留 Product、Catalog/TEST Integer 页和兼容旧页 | 当前调用链有守卫，但手工维护两份设备 V2 页面、隐藏 redirect 和 Product whitelist，存在未来页面漂移风险。建议建立路由—导航—Product 白名单一致性检查。 |
| P2-UI-005 | 历史 host `package.json` 版本与 V2 Product 版本并存 | 构建脚本有意隔离并能生成正确 Product package，但源码审阅和现场排障容易误读。建议在 host manifest 中明确 `legacy host` 标识或由构建校验输出最终版本。 |

## 6. 可独立修复与 ROG 协调事项

### 可独立修复（需单独排期）

1. 为设备空状态补充当前 V2 局点、筛选条件和“Static 返回空/接口失败/授权只读”区分文案；不改变 API 数据源。
2. 只读状态下为新建/导入按钮提供能力说明，避免只显示 disabled。
3. 增加静态一致性测试：Product 白名单中的每个导航叶子必须有正式路由；有路由但不在 Product 白名单的页面必须显式标注 `not product`，防止新页面“开发完成但未接入”无法被发现。

### ROG 协调

1. 设备目录为 0 的现场闭环：核对 Static 发布包、局点登记、整数设备身份、`ready` 能力和真实目录；禁止使用 V1 DB 或硬编码填充。
2. 设备 CRUD/导入/地址/主备角色的 Product 写能力是否应在普通打开后可用，以及如何与 runtime admission/采集运行隔离。
3. Product Shell 的版本、build ID、源 SHA 展示和运行时一致性诊断。
4. AC 扩展、设备诊断、网络组件/监听服务、外部工具和历史页是否属于 V2 正式产品范围；决定接入、替换或保留为非 Product 工具。

## 7. 本轮验证证据

- Renderer 定向测试：8 个文件，299 tests passed。
- Electron Node contract 总套件：226 tests；207 passed、4 skipped、15 failed。14 项是 Linux Cloud 无 Windows TEST 路径/`cmd.exe` 的环境限制；1 项是当前新增 `mr-channel-busy` 能力与旧测试期望不一致，属于测试漂移，未作为 UI 失败结论。
- Python Static/Catalog 测试：Cloud Python 未安装 `pytest`，未执行；未把未执行伪装成通过。
- `scripts.check_workspace_layout`：PASS，工作区范围为 repository-only。
- 未访问、扫描、读取、迁移或删除 V1 生产数据根；未修改 `nc-v1`、V1 数据库、Raw、原始日志或配置。

## 8. 本轮交付判断

本轮没有生产代码修复；两份专项报告是唯一新增交付。设备数据根因和 Product 写能力需要 ROG/现场受控证据后再决定代码切片，不以任务编号制造提交。
