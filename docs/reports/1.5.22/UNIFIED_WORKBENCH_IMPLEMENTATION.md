# NetConsole 1.5.22 统一工作台实现说明

## 审计范围

本报告核对 `apps/desktop_renderer/src/router/routes.ts` 中的活动业务路由、导航注册、左侧资源组织方式和详情呈现方式。目标契约为：

- 默认只保留左侧业务资源区和中间工作区；
- 详情按需从右侧浮动覆盖，不为关闭状态预留第三栏；
- 左侧资源按业务关系筛选，不复制设备分组或组织结构数据；
- 展开、关闭详情不触发无关列表请求；
- 无合理分组的工具、设置和维护页面可以保持单工作区。

状态定义：

- `PASS`：当前结构满足目标，或经本轮最小调整后满足目标。
- `PARTIAL`：已有部分结构或安全契约，但仍缺业务资源树、统一浮动详情或状态恢复中的至少一项。
- `NOT_IMPLEMENTED`：目标业务关系导航尚未建立，现有页面仍以平铺列表或 Tab 代替。
- `COMPATIBILITY`：隐藏详情页或旧路由，只承担兼容职责，不作为一级工作台验收对象。

## 结论

当前产品并非所有模块都已经统一为同一物理组件，但已有可复用基础：设备管理/档案、AC 详情、MESH 分析上下文和多数 `el-drawer` 详情均采用浮动覆盖；控制台已有可调整并记忆的左侧会话资源栏；组织结构已有真实工程关系树。

主要缺口是业务资源树尚未覆盖轨旁 AP、MR 原始日志、地面无人值守、Online MR、配置采集和 AC/FIT-AP。不能用名称字符串或第二套分组表快速补齐，必须分别复用 Rail Infrastructure、AC/AP 关系、Train/MR 关系和设备分组查询契约。

本轮修复了一个无歧义的占位问题：Online MR 归档动态图的“分析信息”不再作为宽屏固定左列，现为默认关闭的右侧浮动面板；关闭时动态图使用完整宽度。

## 路由与模块矩阵

| 路由 / 模块 | 左侧业务资源 | 中间工作区 | 详情行为 | 状态 | 依据与缺口 |
| --- | --- | --- | --- | --- | --- |
| `/` 运维工作台 | 无专属树 | 汇总工作台 | 无固定详情栏 | PASS | 聚合首页没有单一设备关系层级，不强制添加空导航。 |
| `/network/devices` 设备管理 | 真实设备分组树 | 设备表格 | 右侧 absolute 浮动，默认关闭，可调宽 | PASS | 复用 `DeviceGroupPanel`；关闭不保留第三列。 |
| `/devices/archive` 设备档案 | 真实设备分组树 | 档案表格 | 右侧 absolute 浮动，默认关闭，可调宽 | PASS | 与设备管理同构；当前专项继续补编辑和批量维护。 |
| `/console` 控制台 | 会话/终端资源栏，可折叠、调宽和记忆 | 终端与 SFTP 工作区 | 历史使用 `el-drawer` | PASS | 左栏是控制台真实资源，不应强行替换为完整设备树。 |
| `/ac-management` AC 管理 | 表格和分组筛选 | AC 列表 | `ContextPanel` absolute 浮动，默认关闭 | PARTIAL | 详情布局合格；尚未形成 `AC -> AP 组 -> FIT-AP` 左树。 |
| `/ac-management/fit-aps` FIT-AP 资源 | AC/筛选控件 | FIT-AP 表格与图表 | AP `ContextPanel` absolute；其他详情为 drawer | PARTIAL | 详情不占位；左侧关系导航仍不是树。 |
| `/rail-transit/infrastructure` 组织结构 | Rail Infrastructure 真实层级树 | 节点/设备关系维护 | `ContextPanel` 当前承载核心编辑，默认 open 且在流内 | PARTIAL | 树的数据权威正确；需先把节点资料/关系编辑拆出中间主区，才能安全改为浮动详情。不可直接 absolute，否则会丢失核心工作区。 |
| `/rail-transit/base-data` 基础资料 | Tab/分类筛选 | 多类基础资料表格 | 冲突处理使用 drawer/dialog | PARTIAL | 没有空白第三栏；分类导航尚未统一为左侧资源区。 |
| `/rail-transit/wireless-dashboard` 无线看板 | 站点条件来自查询参数/数据 | 仪表盘 | 无固定详情栏 | PARTIAL | 适合站点资源导航，但当前没有左侧线路/站点树。 |
| `/rail-transit/trackside-ap-business` 轨旁 AP | 站点筛选 | 轨旁 AP 表格 | 工程上下文使用 drawer | NOT_IMPLEMENTED | 仍缺 `站点 -> 交换机 -> AP` 左树；必须复用真实 Rail/LLDP/设备关系。 |
| `/rail-transit/mesh-analysis` MR 原始 MESH | 会话选择器 | 图表、时间轴、表格 | 分析上下文 absolute，默认关闭 | NOT_IMPLEMENTED | 详情行为合格；仍缺 `车载 MR -> 列车 -> CT/CW` 左树。 |
| `/rail-transit/ground-unattended` 地面无人值守 | Tab 和列车表格 | 实时运行、Ping、Syslog、深采 | 详情主要使用 dialog/drawer/floating window | NOT_IMPLEMENTED | 仍缺 `车辆 -> MR -> 当前接入 AP` 资源树。 |
| `/rail-transit/ground-unattended-replay` 归档回放 | Tab/归档列表 | 回放和文件清单 | 选中归档详情仍在页面流内 | PARTIAL | 没有永久空白列，但详情尚未统一成右侧浮动面板。 |
| `/rail-transit/online-mr` Online MR 实时采集 | 设备选择控件 | 采集控制与会话表格 | 弹窗/展开内容 | NOT_IMPLEMENTED | 仍缺按真实 Train/MR 关系组织的左树。 |
| `/rail-transit/online-mr-analysis` Online MR 归档 | 会话选择器 | 动态图、明细和报告 | 分析信息已改为默认关闭的右侧浮动面板 | PARTIAL | 固定详情占位已修复；会话/MR 仍未形成左侧业务树。 |
| `/config-center` 配置采集 | 设备列表列 | 快照与对比列 | 两列均为核心工作区 | PARTIAL | 双核心列不是“第三详情栏”；仍需设备分组树驱动设备范围。当前导航注册未直接暴露此路由。 |
| `/file-manager` 文件管理 | 真实受支持设备分组/设备、本地文件、传输记录 | 远程左、本地右；本地工作区和传输记录复用原能力 | 默认隐藏的右侧浮层显示当前设备、选中文件和真实传输任务 | PARTIAL | 唯一入口、单次设备清单、分组驱动和任务详情已完成；远程文件选择详情与完整操作历史仍待 Terminal SFTP 统一事件契约。设备工作区本地目录的直接 rename/delete 为 `NOT_SUPPORTED`，不伪造入口。 |
| `/tasks/:kind`、`/tasks` 任务中心 | 类型与筛选 | 任务表格 | 详情正在同专项调整 | PARTIAL | 生成路由包括 diagnostic、backup、upgrade_lab、config_generate；需以最终集成结果复验。 |
| `/tools/connectivity`、`/tools/traffic`、`/tools/wireless-scan` | 工具自身输入和目标选择 | 单工具工作区 | 无固定第三栏 | PASS | 无稳定业务层级时不创建伪设备树。 |
| `/tools/network-components`、`/tools/network-services`、`/tools` | 工具/服务清单 | 工具配置与运行区 | dialog 按需显示 | PASS | 属于分类工具，资源列表比设备树更符合职责。 |
| `/settings`、`/logs` | 设置/维护分类 | 单工作区 | dialog 按需显示 | PASS | 非设备业务模块，不需要设备资源树。 |

## 兼容与隐藏路由

以下路由不作为独立工作台，不应在导航中重复显示：

| 路由 | 状态 | 说明 |
| --- | --- | --- |
| `/devices/:deviceId` | COMPATIBILITY | 独立设备技术档案深链。 |
| `/device-files`、`/file-management` | COMPATIBILITY | 跳转到 `/file-manager` 并保留 query/hash。 |
| `/device-files/diagnostics` | COMPATIBILITY | 设备诊断下载专用深链，保留原安全契约。 |
| `/ac-management/optical`、`/ac-management/mesh-links`、`/ac/mesh-link-monitor` | COMPATIBILITY | 跳转到现行 FIT-AP 或地面无人值守页面。 |
| `/rail-transit/train-online`、`/rail-transit/car-network-diagnostic` | COMPATIBILITY | 跳转到地面无人值守。 |
| `/rail-transit/trackside-ap-plan` | COMPATIBILITY | 跳转到基础资料中的轨旁 AP 规划。 |
| `/network-tools/*` 旧路径 | COMPATIBILITY | 跳转到 `/tools/*` 现行路由。 |
| `/storage-management`、`/feature-flags`、`/command-reference` | COMPATIBILITY | 设置/维护深链或隐藏页面。 |

## 详情面板核对

### 已符合

- `DeviceManagementView`、`DeviceArchiveListView`：浮动覆盖，关闭后主区恢复。
- `AcControllersView`、`AcManagementView`：`ContextPanel` 为 absolute，默认 `closed`。
- `MeshAnalysisView`：分析上下文为 absolute，默认 `closed`。
- `TracksideFrameDetailPanel`：图表内部 absolute 浮层。
- Ground、轨旁 AP、AC、控制台中的 `el-drawer`：由 Element Plus Teleport 覆盖，不参与页面 grid/flex。
- `OnlineMrAnalysisInfoPanel`：本轮改为 absolute 右侧浮层，默认关闭。

### 尚未统一

- `InfrastructureWorkbench`：`contextMode` 默认 `open`，`ContextPanel` 同时承担节点资料、关系编辑和设备内容，不是可直接移走的纯详情。
- `GroundUnattendedReplayView`：归档详情仍在主页面流内。
- 文件管理：当前设备、本地选中文件和最近传输任务已进入统一右侧浮层；远程选中文件属性和完整操作记录尚未暴露统一只读事件契约。

## 左侧业务关系核对

禁止为补齐视觉结构新增第二套关系表或按名称猜测归属。建议的真实数据来源如下：

| 业务 | 必须复用的数据关系 | 当前状态 |
| --- | --- | --- |
| 设备管理/档案 | Device Group 与稳定 device UUID | 已复用 |
| 组织结构 | Rail Infrastructure node/device relationship | 已复用 |
| AC/FIT-AP | AC membership、AP group、FIT-AP identity | 待形成树 |
| MR/MESH/Online MR | Train/MR 关系、CT/CW role、稳定 device UUID | 待形成树 |
| 地面无人值守 | Vehicle/Train -> MR -> resolved AP | 待形成树 |
| 轨旁 AP | Station -> switch -> AP，结合 Rail/LLDP/AP Identity | 待形成树 |
| 配置采集 | Device Group -> device -> snapshots | 待形成树 |
| 文件管理 | 支持文件操作的设备集合、Device Group、受管目录 | 部分完成 |

## 本轮代码调整与验证

调整文件：

- `apps/desktop_renderer/src/components/online-mr-analysis/OnlineMrAnalysisInfoPanel.vue`
- `apps/desktop_renderer/src/components/online-mr-analysis/OnlineMrAnalysisInfoPanel.test.ts`
- `apps/desktop_renderer/src/views/rail-transit/OnlineMrAnalysisView.vue`

定向验证：

- Online MR 信息面板与归档页测试：`2 files / 37 tests PASS`。
- 本轮只调整 Renderer 布局和测试，没有新增 API、数据库字段或业务关系。

## 后续实施边界

1. 先抽象可复用的“业务资源选择 -> 中间查询范围”接口，不先统一所有树的视觉组件。
2. 每个模块从现有关系查询构建节点，选择节点只改变中间数据范围，展开树不发业务请求。
3. 组织结构先保留一个真实中间编辑区，再把纯查看信息迁入浮动详情；不能直接把当前 `ContextPanel` absolute 化。
4. 详情打开/关闭不得修改列表查询 key；仅对象变化时请求详情。
5. 多窗口和局点切换必须让树缓存、当前选择和详情对象一起按 site 隔离。
