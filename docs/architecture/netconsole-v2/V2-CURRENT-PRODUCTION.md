# NetConsole V2 当前生产运行模型

本文是 `nc-v2` 当前生产实现的唯一总入口。它描述代码已经具备的运行边界，不把历史设计、阶段报告或未验证能力写成正式规范。与本文冲突时，以 `src/netconsole`、`apps/desktop_electron`、`apps/desktop_renderer`、`config/architecture/product_architecture.json`、`feature_registry.py` 及自动化测试为准。

## 1. 产品边界和权威入口

NetConsole V2 是 Electron Desktop 产品：

```text
Electron Main/Preload
        -> Vue Renderer
        -> FastAPI/Python Core
        -> Application Service / Domain Parser
        -> Repository / V2 Runtime
        -> Static | Dynamic | Tasks | History + Raw
```

- 产品入口是 `apps/desktop_electron` 的 `--v2-product` 分派，开发命令是
  `pnpm --dir apps/desktop_electron run dev:v2-product`。
- `v2-product-entry.ts` 进入 `persistent-catalog-entry.ts`；Main 负责窗口、受控 Backend 生命周期、IPC 白名单和用户目录选择，不能承载设备命令、SQL 或业务状态机。
- Vue 3 是唯一正式 Renderer；FastAPI/Python 是业务和采集层。Browser、`main.py --mode server` 和诊断脚本只用于开发或联调，不是产品入口。
- V1 的 Qt、独立 Browser、Windows Go Agent、旧 Electron 分派、旧 `/api/v1` 资源链、旧 UUID 业务身份和旧数据根不是 V2 新功能的实现路径。源码中仍存在的兼容消费者只用于逐域收口和历史数据读取，不能被新文档或新代码继续扩展。

## 2. 身份、局点和四库

### 2.1 整数身份

V2 资源使用正的 SQLite 64 位整数身份。跨 Python、SQLite 和 TypeScript 传输时遵循整数身份 helper：能安全放入 JavaScript Number 的值可用数字，否则使用十进制字符串；禁止用名称、IP、MAC 或显示顺序猜测资源身份。

设备观测的来源作用域由 `SourceDeviceKey(source_id, generation_id, local_device_id)` 表示。局点、来源代次、设备绑定、AP/端口/线路等关系先在 Static 中确认，再允许 Current、Facts 或 History 引用；更换设备不能把新旧历史拼成同一资产。

### 2.2 四库和数据层

每个整数 `site_id` 使用一个独立目录，包含四个 SQLite 库：

| Store | 责任 | 典型内容 |
| --- | --- | --- |
| `static.sqlite3` | 稳定资源和关系 | organizations、devices、管理地址、端口、AC/FIT-AP、线路/AP 关系、来源代次、轻量包登记 |
| `dynamic.sqlite3` | 最近状态和当前投影 | 设备状态、FIT-AP 光/资源 Current、交换机 LLDP/端口 Current |
| `tasks.sqlite3` | 任务和采集会话 | Task、Session、admission、owner、父子任务、attempt、取消/恢复/归档记录 |
| `history.sqlite3` | 已确认事实和可分页索引 | device events、Quick Ping、Heartbeat、Syslog、MR/MESH、配置快照、端口/光衰事实 |

四库旁的 `raw/` 保存原始证据；代码定义的数据层为 `raw`、`facts`、`derived`、`archive`。Raw 是证据，不直接等于 Current；Facts 是解析后的事实；Current 是最近状态投影；History 是可确认、可分页、可回放的长期事实。失败时保留 Raw 和诊断信息，不用半成品覆盖上一次有效 Current。

### 2.3 数据根和保护

- 产品 operator authority 位于 Electron `app.getPath('appData')/NetConsole-V2-Operator`。
- 首次运行由用户选择父目录，创建 `netconsoledata-v2`；产品不会把旧 `D:\NetConsoleData`、`LocalAppData\NetConsole` 或仓库目录当作 V2 默认数据根。
- 自动化测试必须使用隔离的测试根，不能读取或修改 operator 目录、真实局点、旧数据库或用户凭据。
- 备份、导入、导出、升级和迁移必须保留 manifest、哈希、SQLite 完整性结果和冲突记录；异常目录保留现场，不删除重建，不回退旧库。

存储目录、备份和保留细节见 [存储与数据安全](../../storage/README.md) 和 [全局存储架构](../../storage/STORAGE_ARCHITECTURE.md)。这两个文档不能重新引入旧 HKLM 指针或 V1 数据根作为现行步骤。

## 3. 统一采集、Owner 和 Scheduler

所有新的设备采集都走 V2 collection engine 和 `CollectionScheduler`，不再为单个页面复制一套 Service、Repository、进程状态机或回传协议。

1. Application Service 根据整数资源身份、能力和依赖关系创建 Task/Session。
2. Scheduler 以精确资源 key 做 admission，校验 owner、同设备/同依赖冲突、并发上限、队列上限和 Raw 预算。
3. Owner 持有生命周期 token，负责 start、running、stop、cancel、failed、recover、close；页面关闭不等于采集停止。
4. Collection Engine 采集并先保存 Raw，再解析 Facts，按事务更新 Current/History 和任务事件。
5. 失败、取消、超时或重启恢复都必须留下结构化状态、Raw 和可诊断原因；不得把“请求已发送”写成“设备事实已确认”。

默认调度器有界运行（当前默认活动并发为 2，队列和 Raw 预算由运行时配置裁剪）。`v2_persistent_collection_admission.py` 是产品持久化 admission 入口；它不是旧 `tasks.db` 任务中心的别名。任务页应展示 V2 Task/Session 状态，不能从文件名或旧缓存重建状态。

## 4. 当前生产能力矩阵

下表只表示当前代码中的 V2 入口和数据归属；`feature_registry.py`、能力矩阵和真实设备证据仍决定某一型号或现场是否可用。

| 领域 | V2 生产入口/事实 | 语义边界 |
| --- | --- | --- |
| 设备、AC、FIT-AP | Static 资源与绑定；V2 catalog/owner；AC/FIT-AP inventory、光学/资源 Current 与 History | 关系以整数身份和明确绑定为准，不按名称或一次发现补关系 |
| 交换机、轨旁 AP | 端口/LLDP Current 与 Facts；轨旁 AP 业务投影 | LLDP 是观测证据，不能替代 AP Identity 或工程归属 |
| MESH | AC/MR link、switch history、channel busy 的 V2 runtime/history | 保留 Raw 和解析事实；不恢复旧远程 Agent 控制 |
| Syslog | V2 SYSLOG operation、Raw 和 History facts | 归档 Raw 后才能形成 READY；日志文件不是 Current 的唯一事实源 |
| Quick Ping | V2 QUICK_PING operation、事实和分页索引 | 结果按资源/采集会话隔离，不能跨局点合并 |
| Heartbeat | V2 HEARTBEAT operation、History facts | 心跳事实不能伪装为设备配置或在线保证 |
| MR 原始日志 | V2 MR/MESH history runtime 和 Raw artifact | 当前支持本机采集/离线解析；旧远程 Agent 包仅兼容读取，不恢复远端控制 |
| 车辆质量 | 车辆/MR 探测事实的历史报告和导出 | 当前实现是 facts/report，不是未经证据支持的评分或质量等级模型 |
| 历史、回放、导出 | History 分页/索引、Raw 证据和受控 Export Process | 回放必须可追溯到来源和时间；导出先写临时文件并原子完成 |
| 轻量包 | V2 Static/Raw/Facts/History 的受控 package receipt、校验和合并 | 只读证据包和真实局点合并必须分开，冲突 fail-closed |

产品原生 catalog API 以 `/api/v2/integer/...` 为准。代码中残留的 `/api/v1` 路由或旧 service 只属于兼容/迁移边界，不能继续作为 V2 文档中的调用样例。

## 5. Electron 运行、构建和发布

开发、构建和打包命令以 `apps/desktop_electron/package.json` 为准：

```text
pnpm --dir apps/desktop_electron run dev:v2-product
pnpm --dir apps/desktop_electron run build:v2-product
pnpm --dir apps/desktop_electron run package:v2-product:dual
pnpm --dir apps/desktop_electron run package:v2-product:portable
pnpm --dir apps/desktop_electron run package:v2-product:nsis
```

发布前至少确认：V2 product entry、Renderer、打包 Backend、operator authority、四库创建、Raw 保护、IPC 白名单、版本来源、制品清单和回滚/备份说明。旧安装器的 productName、appId、HKLM include 或旧数据迁移脚本若仍存在于构建配置，只能作为待收口的代码耦合，不能在 V2 运行指南中当作产品流程。

## 6. 开发、测试和文档规则

- 新功能只能沿 `Application Service -> FastAPI -> Vue` 建设，并由 Electron 白名单承载本机能力。
- 新数据模型优先使用四库、整数身份、Owner/Scheduler、Raw/Facts/Current/History；不得新增 UUID 主键、旧单库、旧 API 或页面私有采集状态机。
- 质量证据按自动化、Electron 人工、真实设备/局点和制品四个维度记录；`PARTIAL`、`IMPLEMENTED_UNVERIFIED` 和 `REAL_DEVICE_PENDING` 不能写成 COMPLETE。
- 阶段报告、SQL 审计、UI 方案、V1 发布记录和迁移矩阵可保留为历史证据，但必须从活动规范入口降级，不能作为开发命令、数据路径或功能授权来源。

入口：

- [开发规则](../../DEVELOPMENT_RULES.md)
- [测试基线](../../testing/BASELINE.md)
- [构建与发布](../../release/BUILD_AND_RELEASE.md)
- [文档索引](../../README.md)

## 7. 已知代码耦合和未完成事项

本轮只治理文档，不修改生产代码。当前仍需由后续代码工作处理或验收的耦合包括：

- `apps/desktop_electron/src/main/entry.ts` 仍保留 legacy 分派，部分 Python legacy router/service 仍被源码消费者引用；它们不是 V2 新功能的规范入口。
- Electron 打包配置中仍有旧 productName/appId/include 兼容项，V2 package 脚本通过专用参数覆盖的范围需要持续核对。
- 开发脚本中仍有旧 `D:\NetConsoleData` 的只读/验证保护分支；它不是产品默认数据根，但说明代码收口尚未完全完成。
- 某些真实设备、全尺寸 Electron 视觉矩阵、签名/现场安装和跨版本升级证据仍是待验收项。文档不得把这些状态提升为完整生产承诺。

以上耦合的发现和证据记录在 [V2 文档退役与统一报告](../../reports/V2-DOCS-RETIREMENT.md)；该报告是审计记录，不替代本文件。
