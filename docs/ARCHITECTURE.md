# NetConsole 当前架构

NetConsole V2 是唯一正式产品，正式研发、集成和交付主线为 `main`；`nc-v2` 保留为迁移观察分支，`nc-v1` 为冻结的 V1 只读备份。批量历史导入暂缓。

从 `apps/desktop_electron` 运行 `pnpm dev:v2-product`。`src/main/entry.ts` 选择 product 后经 `v2-product-entry.ts` 调用 `startSelectedPersistentCatalog(..., 'product')`，再由受管 `--v2-product-child` 进入 `v2_product_entrypoint.py`。V2 源码与安装包均使用 Electron `app.getPath('appData')` 下的 `NetConsole-V2-Operator`。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。旧 `legacy` 分派和 `/api/v1` 源码消费者只属于开发诊断、兼容测试或迁移资产；正式 Product 不以它们为运行入口，详见 [V2 原生 Product 运行规范](./architecture/NETCONSOLE_V2_NATIVE_PRODUCT.md)。

## 产品边界

NetConsole 当前正式桌面产品只有 Electron。Electron Main/Preload 承载窗口、受管 Backend 生命周期和白名单本机能力；Vue 3 是唯一 Renderer；FastAPI/Python Core 是永久业务层。本机 Browser 与无 Shell Server 只用于源码开发、诊断和 API 联调，不构成独立产品或失败回退。

Qt/PySide6/QFluentWidgets 源码、入口、运行依赖和发布链已经删除。历史行为只通过 Git 与[冻结迁移矩阵](./archive/migrations/qt-to-electron/MIGRATION_MATRIX.md)追踪，不能恢复 Qt 入口规避未完成业务。

正式 Product 的局点与数据存储遵循 `Vue -> /api/v2/integer/* -> persistent Catalog/原生 owner -> 四库与 Raw`。旧 `/api/v1` 链路仅用于非 Product 的开发诊断、兼容测试和离线迁移；它不能作为 V2 Product 的回退入口。复制、SQLite、压缩和完整性校验只在 Python Worker 中执行；Electron Main 只维护 `bootstrap.json`、原生选择器和 Backend 生命周期。详见 [局点与数据存储](./storage/README.md) 及 [V2 原生 Product 运行规范](./architecture/NETCONSOLE_V2_NATIVE_PRODUCT.md)。

所有 SQLite、raw/Artifact、derived、cache、staging 与 backup owner 还必须登记到机器可读
Storage Registry，并遵循 [全局存储架构](./storage/STORAGE_ARCHITECTURE.md)：authority 不能按文件名
猜测，`UNKNOWN = PROTECT`，任何瘦身都必须保持功能、查询、恢复和原始测量精度，并通过
No-Reinflation replay。该契约不授权生产 DELETE/DROP/VACUUM、数据库替换或数据根迁移。

## 开发诊断启动链（非正式 Product）

```mermaid
flowchart LR
    P["PyCharm / python main.py"] --> D["Electron 开发编排"]
    D --> E["Electron Main / Preload"]
    E --> V["Vue Renderer"]
    E --> B["受管 FastAPI Backend"]
    V --> B
    B --> A["Application Service"]
    A --> S["Domain Service / Parser"]
    A --> R["Repository"]
    A --> J["Task / Export Process"]
    R --> DB["SQLite / 受控文件"]
```

- 无参数 `main.py` 与 `apps/desktop_electron` 的 `pnpm dev` 是开发/诊断编排链，不是正式 Product 入口。
- 正式打包态由 Electron 通过 `--v2-product-child` 启动冻结 V2 Backend；旧 `--electron-backend` 仅保留在非 Product 兼容/测试路径中。
- Backend 只监听随机 loopback 端口，桌面会话令牌每次启动重新生成，不写 URL、日志或 SQLite。
- `main.py --mode server` 只用于显式本机开发诊断。

## 永久分层

| 层 | 允许职责 | 禁止职责 |
| --- | --- | --- |
| Electron Main/Preload | 窗口、进程、IPC、原生选择器、受控打开/下载 | 设备命令、SQL、Parser、业务状态机、任意命令/路径桥接 |
| Vue Renderer | 页面、表单、表格、图表、轻量显示转换 | SSH/SNMP、数据库、文件业务、命令选择、核心算法 |
| FastAPI Router | 鉴权、DTO、Service 调用、HTTP/WS 映射 | 直接 SQL、设备连接、目录扫描、长任务和业务规则 |
| Application Service | 用例编排、校验、任务、事务与跨服务协作 | Electron/Vue/FastAPI Request、宿主对象 |
| Domain Service / Parser | 设备与业务规则、解析、归一化、报告 | UI、HTTP、IPC |
| Repository | SQLite 查询、事务、迁移、分页与记录映射 | UI、设备命令和业务判定 |

Vue 标准业务表格通过 `apps/desktop_renderer/src/components/table/NcDataTable.vue` 和强类型列定义表达展示契约；文本测量、自动列宽、缺失值、对齐和视图偏好属于共享 Renderer 基础，不由业务页面重复实现。该基础不读取数据库、不执行设备命令，也不改变 DTO 字段语义。现有直接 `el-table` 按 [表格迁移清单](./ui/TABLE_INVENTORY.md) 分域收敛，新增违规由 `scripts/ui/` Guard 阻止。

## 后台任务与导出

正式 Product 的长任务进入 V2 Catalog/原生 owner 链路，并将任务、会话、Raw 回执和 History 证据绑定到四库。`job_events`、`process_budget` 和 `windows_process_tree` 是 V2 仍需保留的共享工具；旧 `TaskApplicationService/TaskRuntime/LocalProcessAdapter` 及旧 `/api/v1` Job Center 只属于非 Product 兼容/开发消费者，迁移完成前不得打入 V2 Product。所有正式导出进入独立 Export Process，先写临时文件，成功后原子替换。

原始业务数据的破坏性生命周期操作遵循
`Vue -> API -> ApplicationService -> Raw Data Lifecycle Service -> Repository/File Adapter`。
Router 不接触 SQL、物理路径或文件 API；Application Service 负责 preview token、确认、审计和 Job 投递；
Lifecycle Service 负责锁、revision、原子重写和回滚；Repository 在单事务中更新 Registry 与 provenance
派生记录。地面无人值守 Syslog 是首个接入场景，READY 归档保持不可变。

页面关闭不等于停止任务。任务取消、重试、Artifact 下载和打开能力必须由任务 owner 明确授权，不能由前端伪造状态。

## 全局主题运行链

```mermaid
flowchart LR
    SS["系统设置 API\ntheme / theme_color"] --> AP["applySystemAppearance"]
    AP --> TOK["NetConsole Design Token\nlight / dark / auto"]
    TOK --> SHELL["App Shell / 侧栏 / 页面"]
    TOK --> EL["Element Plus 变量映射"]
    TOK --> EC["ECharts Token + 重绘事件"]
    TOK --> IPC["严格单向 IPC\nresolvedTheme: light | dark"]
    IPC --> BG["Electron BrowserWindow 背景"]
```

- 系统设置仍是主题与强调色的唯一持久化事实源，不新增 localStorage、Pinia 或 Electron 配置副本。
- `light`、`dark`、`auto` 统一作用于侧栏、顶部栏、内容区、Element Plus 浮层和图表；当前不提供隐式“深色侧栏 + 浅色内容”模式。
- Renderer 只向受信 Main 报告解析后的 `light|dark`，不能传任意颜色或窗口参数；Main 只映射到预定义安全背景色。
- 自动测试已经覆盖 Token、主题事件和严格 IPC 契约；当前 `MANUAL_GUI_ACCEPTANCE=PASS`，但 Electron 多尺寸、多缩放、主题和中英文真实页面的 `FULL_VISUAL_MATRIX=PENDING`，不能由单元测试替代。

## 数据与资源

- 版本唯一来源：`src/netconsole/core/version.py`。
- Feature 唯一来源：`src/netconsole/core/feature_registry.py`。
- 共享路径服务见 `src/netconsole/core/paths.py`。产品目录由 `apps/desktop_electron/src/main/persistent-catalog-entry.ts` 选择。
- 自动化测试使用独立测试根，禁止读写实际 operator 目录和原始数据。
- 主应用、Task、Traffic、Online MR 与 MESH 数据各有独立 Repository/领域路径，不跨线程或进程共享 SQLite connection。
- 随包 fping/iPerf 唯一来源为 `resources/tools/`，构建不得联网下载业务工具。

## 当前完成边界

“Qt 已删除”只表示技术栈和启动架构完成收口，不表示所有业务都通过人工或真实设备验收。当前模块状态以 Navigation Registry、Feature Registry、生产代码、测试、[真实设备能力矩阵](./development/REAL_DEVICE_CAPABILITY_MATRIX_20260920.md)和[正式包功能矩阵](./release/PACKAGED_FEATURE_MATRIX.md)为准；冻结迁移矩阵只用于解释历史去向。自动测试不能把 `PARTIAL`、`IMPLEMENTED_UNVERIFIED` 或 `REAL_DEVICE_PENDING` 提升为 `COMPLETE`。

## 演进约束

- 补齐尚未验证的模块时沿现有 Application Service、FastAPI、Vue 和 Electron 白名单能力建设，不恢复 Qt 或独立 Browser 产品。
- 非 Product 旧任务消费者按领域逐步迁移到明确的 V2 Service/owner；不能通过复制状态机制造第二套正式任务契约。
- 生产设备命令进入版本化 Command Profile；无可信厂商、角色、平台、版本或样本证据时失败关闭。
- Electron 托盘、签名、升级和安装包能力不得扩大 Native Bridge 的任意命令、路径或 URL 权限。
- 自动化、Electron 人工、真实设备/局点和正式制品是独立证据维度；只有对应证据完成后才能提升状态。

SNMP Center、通用 MIB/OID 平台和无线勘测属于批准删除项。设备管理只保留 SNMP v1/v2c 基础识别；网络工具无线扫描是独立能力。

## 架构门

新增功能必须沿 `Application Service -> FastAPI -> Vue` 建设，并通过 Electron 白名单本机能力完成桌面闭环。当前十个架构门已由 `scripts/architecture/run_all.py` 建立，其中动态图稳定性门覆盖 ECharts 时间轴的 Canvas、Tooltip、Resize、实例生命周期和 series 替换；长期规则见[架构一致性](./architecture/COMPLIANCE.md)，历史整改证据留在[迁移归档](./archive/migrations/electron-only/README.md)。
