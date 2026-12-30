# NetConsole V1 退役专项审查

审查日期：2026-12-30 UTC
审查基线：GitHub `nc-v2@25aad1e8b3a2834770079636292198e7b7531d7f`
V1 历史基线：GitHub `nc-v1@3c4c23fd2681a2058f00d69318fce51364ea2234`
保护声明：本轮未修改或删除 `nc-v1`、V1 数据库、Raw、原始日志、现场工具和必要配置。

## 1. 结论摘要

- 未发现 V2 正式 Product 入口直接 import 或运行 `netconsole.backend.electron_runtime`、`backend.api.main`、V1 设备 Repository 或 V1 站点数据库。
- 正式 Product 的入口、Renderer API、设备目录和持久 Catalog 都是 V2 独立调用链：`entry.ts → v2-product-entry.ts → persistent-catalog-entry.ts → v2_persistent_product_child.py → v2_persistent_catalog.py → V2 Integer Catalog`。
- V1/旧 Web API、旧 Electron TEST runtime、旧站点存储和旧 Job Center 仍在仓库中，也仍被开发/兼容/迁移工具或测试使用。这些不能直接删除；它们属于“隔离开发/历史兼容/迁移工具”或“仍待逐项退役”，不是 V2 Product 已验证的运行依赖。
- V2 仍保留一批名字带 Legacy 的实现，但其中有些是 V2 对历史协议、原始日志或受控迁移的独立重实现，不能仅凭名称删除。
- 现场 V1 进程、服务、计划任务、部署包和实际数据资产未在 Cloud 中核验；因此“V1 已完全从所有现场退出”仍属于证据不足，不把源码审查替代现场停用证据。

## 2. 正式 V2 运行链核验

| 运行面 | 当前证据 | V1 退役判断 |
| --- | --- | --- |
| Electron 正式入口 | `apps/desktop_electron/src/main/entry.ts` 只分派 Product 或 V2 Catalog；没有旧 `main/index.ts` 入口文件被正式构建使用 | V1 Electron 正式启动入口已从 Product 入口退出 |
| Product Main | `v2-product-entry.ts` 委托 `startSelectedPersistentCatalog(..., 'product')` | V2 独立入口 |
| Backend child | `v2_persistent_product_child.py` / `v2_persistent_catalog_child.py` | V2 独立子进程；未发现对 `electron_runtime` 的 Product 调用 |
| Catalog backend | `v2_persistent_catalog.py` 文档和代码明确无 legacy fallback | V2 独立 API |
| Renderer Product | `main.ts` 验证 `persistent-readonly`、整数模型、Schema、局点和 launch；Product API 为 `/api/v2/integer/*` | V1 Renderer API 未进入正式 Product 页面 |
| 设备基础资料 | `IntegerCatalog` 从当前局点 `static` 数据库读取整数 `device_id`；Product inventory 请求不调用旧设备 Repository | V1 设备数据库不是 V2 运行后端 |
| Product 打包 | `build.mjs` 生成独立 `netconsole-v2-product`；Product bundle 的 main launcher 直接调用 `startSelectedV2Product`；打包校验 Renderer/Backend/source commit | V1 旧桌面 host 不作为正式 Product launcher |

## 3. V1 残留模块与分类

### 3.1 已完全退役（针对 V2 Product 运行时）

| 项目 | 证据 | 分类 |
| --- | --- | --- |
| 旧设备管理页面作为 Product 正式页面 | `DeviceManagementRouteView.vue` 只有在没有 Product binding 的兼容分支才加载 `DeviceManagementView.vue`；Product binding 缺失时显式报错 | 已完全退役为 V2 Product 入口；文件本身不能删除，见历史/兼容分类 |
| V1 设备 API/UUID 作为 Product 设备目录后端 | Product 页面使用 `v2DeviceInventory.ts`、`v2IntegerCatalog.ts` 和 `/api/v2/integer/catalog/devices` | 已从 V2 Product 运行链退役 |
| 旧 Electron `main/index` 作为正式打包入口 | 当前源码无 `src/main/index.ts`；V2 Product build test 检查 Product launcher 不包含旧入口 | 已从正式 Product launcher 退役 |
| V1 数据库作为 Product 设备回退 | `v2_persistent_catalog.py` 和 Integer Catalog 没有旧库回退；空设备会返回空结果/错误 | 已从 V2 Product 设备读取链退役 |

### 3.2 仅保留历史参考或兼容语义

| 模块/文件 | 当前作用 | 分类 |
| --- | --- | --- |
| `src/netconsole/backend/api/main.py`、`api/router.py` | 旧/通用 Web API 装配、旧业务服务和兼容配置；`electron_runtime.py` 通过它创建旧 Desktop/TEST app | 历史/兼容运行面，非 V2 Product 依赖；需继续隔离验证 |
| `src/netconsole/services/lightweight_site_database.py`、`site_storage.py` | 旧站点注册、轻量数据库、legacy site metadata、转换和存储维护 | 历史/迁移/兼容服务，非 Product Catalog 后端 |
| `src/netconsole/services/job_center/task_authority_index.py`、旧 `task_application_service.py` | 兼容读取 V1 task authority index、旧任务资源键和旧终态投影 | 旧任务历史兼容；V2 Product 使用持久 Catalog Tasks/History 路由 |
| `src/netconsole/services/database_upgrade/*` | `LegacyDatabaseArchiveService` 等用于旧库归档、备份和迁移审计 | 仅迁移/归档工具，不能进入 Product 运行链 |
| `src/netconsole/services/maintenance/site_database_recovery.py` | 维护入口仍把部分检查交给 legacy-compatible service | 兼容维护面，尚未完全退役 |
| `apps/desktop_electron/src/main/config.ts`、`backend-manager.ts`、`ipc.ts` 等 | 旧桌面开发/TEST host 及共享下载/IPC 类型和辅助代码仍在源树；正式 Product 使用自己的 Catalog IPC 注册 | 共享/兼容源代码；非已证实 Product V1 运行依赖 |

### 3.3 仅保留隔离迁移工具

以下模块的名字包含 Legacy，但调用链是 V2 受控迁移/历史证据链，不是把 V1 当 V2 后端：

- `src/netconsole/tools/v2_legacy_segment_intake.py`：只读、带来源/摘要/行序校验的历史片段接收；
- `v2_legacy_business_parity.py`：冻结业务列和双侧读回对账；
- `v2_frozen_legacy_adapter.py`、`_frozen_legacy_replay_86.py`：冻结协议重放/适配；
- `v2_frozen_legacy_business_db.py`：受控候选业务数据写入/读回；
- `v2_legacy_shadow_bridge.py`：历史片段到 V2 shadow receipt 的受控桥接；
- `src/netconsole/application/rail_transit/v2_legacy_wmesh_conversion.py`、`v2_legacy_wmesh_history.py`、`v2_imported_wmesh_history.py`：来源绑定、原始证据和隔离导入/回放。

这些模块应保留在受控迁移/历史工具范围；退役 V1 不等于删除历史解释能力。

## 4. V1 运行依赖核查

### 4.1 Python import

已核对正式 V2 Product child、V2 persistent Catalog、Product Renderer 所在调用链：没有直接 import `netconsole.backend.electron_runtime`、`backend.api.main`、旧 `device_repository` 或 `lightweight_site_database`。

发现的旧 Python import 主要落在：

- `electron_runtime.py → backend.api.main → backend.api.router`；
- 旧/通用 Web 服务、站点存储、旧 Job Center 和数据库升级服务；
- 独立的 `scripts/maintenance`、`scripts/storage`、历史测试和迁移工具。

结论：V1 Python 模块仍可被非 Product 开发/维护入口调用，但没有证据表明它们被 V2 正式 Product 运行时调用。

### 4.2 Electron IPC 与 Renderer API

Product Main 在 `persistent-catalog-entry.ts` 内注册 V2 Catalog runtime、Native collection、配置、SFTP、设备诊断和导出等 IPC，并通过 `persistent-catalog` preload 暴露受限 bridge。Product Renderer 调用 `api/v2IntegerCatalog.ts`、`v2DeviceInventory.ts` 等 V2 API。

旧 `ipc.ts`、旧 Backend manager 类型和通用下载能力仍存在源树；它们不构成旧 Backend 启动入口。当前没有证据显示 Product 页面通过旧 IPC 去访问 V1 API。

### 4.3 旧 API、旧 Service、旧数据库

旧 API/Service/数据库层仍然存在并有测试/维护消费者，不能宣布“代码全部删除”。但正式 Product 的设备、局点和任务链没有通过它们建立运行依赖。具体分类：

- V2 Product 运行依赖：否；
- 开发/TEST/旧 Web 运行依赖：是，仍可达；
- 迁移/归档/历史解释依赖：是，受控保留；
- V1 生产现场是否仍在运行这些模块：证据不足。

### 4.4 配置、环境变量、数据目录

Product 使用持久 Catalog 的受保护局点登记、操作员目录和 loopback token；Product 站点数据从选定的 V2 Persistent Site/Static scope 读取。旧 `NETCONSOLE_DATA_ROOT`、旧站点注册和旧 Desktop config 仍在开发/兼容代码中，但 V2 代码有 `rejectLegacyDesktopOnV2Root` 等边界检查，并拒绝把 V2 Persistent root 交给旧桌面 runtime。

本轮没有读取 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 或 `D:\NetConsoleData-dev-v2` 业务文件，没有用目录观察代替数据保全证据。

## 5. 打包与运行时隔离

### 已证实

1. `buildV2Product()` 生成 `netconsole-v2-product`，版本取 `V2_PRODUCT_VERSION`，入口由内联 launcher 直接调用 `startSelectedV2Product()`。
2. Product package 的 `main`、preload 和 Backend 资源有独立的 package/appId 约束。
3. `package-v2-product.mjs` 校验 Renderer metadata、Backend metadata 和 source SHA；不接受 legacy Renderer/Backend metadata。
4. 旧 common Desktop host 的 `electron_runtime` 仅用于开发/TEST 配置和隔离 sidecar，不是当前 Product child 的启动参数。
5. `persistent-catalog-launch.mjs` 仍有 Product/Catalog/TEST 选择和契约测试；这是 V2 runtime surface 的分层，不等于 V1 重新进入 Product。

### 尚未完全退役/未现场核验

- `apps/desktop_electron/package.json` 的 host `version` 仍是历史 `1.5.29`，而 build 脚本生成的 Product package 是 `1.6.0-dev.0`。这是有意的构建隔离，但在源码审阅、安装包排障和版本报告中容易混淆。
- 旧 `electron_runtime`、旧 API、旧 site storage、旧 Job Center 和旧升级维护工具仍可从开发/维护入口到达。若项目目标是仓库层面完全移除 V1 运行代码，需要逐项证明没有开发、迁移、现场维护消费者后再处理。
- Cloud 未做 Windows 安装、升级、服务、计划任务和进程现场核验，不能据此证明所有机器都已停用 V1。

## 6. 退役结果矩阵

| 项目 | 结果 | 证据结论 |
| --- | --- | --- |
| V1 代码作为 V2 Product 设备/局点后端 | 已完全退役 | Product 使用 V2 Integer Catalog/Static；未发现旧库回退 |
| V1 Electron Runtime 作为 V2 Product child | 已完全退役 | Product build 和入口指向 V2 child；旧 runtime 仅开发/TEST/兼容 |
| 旧 API/Service/DB 代码在仓库中 | 仅保留历史参考/兼容，部分仍可达 | 不能删除；需要分层审查与维护者确认 |
| V2 legacy observation/frozen adapter | 仅保留隔离迁移工具 | 受控来源、摘要、冻结协议和读回校验；不是 V1 运行后端 |
| V1 旧任务 authority/index | 仍有兼容读取依赖 | 旧 Job Center 仍读旧 index；V2 Product 不使用该链，需 ROG 决定最终归档策略 |
| V1 数据库、Raw、原始日志、现场工具 | 仅保留历史资产 | 本轮未访问/修改；物理清单、校验和、恢复演练未完成 |
| 现场 V1 进程/服务/计划任务 | 证据不足 | 需要 Windows/ROG 只读现场核验，不能由源码推断 |
| V1 稳定发布版/现场部署版 | 证据不足 | 当前只核实 `nc-v1` 分支 SHA，未核实现场安装版本 |

## 7. 仍未退役事项与建议

### 必须继续保留

- `nc-v1@3c4c23fd2681a2058f00d69318fce51364ea2234` 历史代码参考；
- V1 数据库、Raw、原始日志、配置、现场工具和恢复证据；
- V2 受控 Legacy migration/history adapters；
- 旧数据库升级/归档工具，直到迁移与恢复责任人完成交接。

### 需要 ROG 协调

1. 为旧 `electron_runtime`、旧 API、旧站点存储、旧 Job Center 建立“开发/TEST、迁移工具、现场维护、正式 Product”四类消费者清单，并逐项决定保留或退役。
2. 现场只读核验 V1 进程、Windows 服务、计划任务、安装包版本、数据根写入时间和最后一次采集证据；不要读取或迁移生产数据作为普通审查动作。
3. 维护 V2 Product 包的独立版本/commit 展示，避免 host `1.5.29` 与 Product `1.6.0-dev.0` 造成排障误判。
4. 完成 V1 数据资产实物清单、SHA-256、来源时间范围、归档位置和隔离恢复演练；在此之前不能宣称 V1 历史资产已完成保全。
5. 继续暂缓 V1 历史批量导入；若启动，必须使用独立来源身份、目标整数身份和导入收据，不能把旧数据库挂到 V2 运行时。

## 8. 本轮验证与边界

- Renderer 定向测试：8 个文件、299 tests passed，覆盖 Product 路由守卫、导航一致性、设备 Product 分派、Site Context 和 Site Storage。
- Electron Node contract：226 tests 中 207 passed、4 skipped、15 failed；Linux Cloud 限制导致的 Windows TEST/`cmd.exe` 失败已单独标注，另外 1 项为新增 `mr-channel-busy` 后的测试期望漂移。
- Python pytest：Cloud 未安装 `pytest`，未执行 Python 定向套件。
- `scripts.check_workspace_layout`：PASS，未创建额外 worktree。
- 只读核对 `git ls-remote`：`nc-v2=25aad1e8b3a2834770079636292198e7b7531d7f`，`nc-v1=3c4c23fd2681a2058f00d69318fce51364ea2234`。最新提交仅更新 V2 接管验收文档，未改变正式 Product 运行代码或 V1 调用链。
- 未访问、扫描、复制、迁移、删除或覆盖 V1 数据根、数据库、Raw、日志或配置。

## 9. 最终退役判断

从当前最新 `nc-v2` 源码和正式 Product 调用链看，V1 已不再参与 V2 Product 的设备、局点或持久 Catalog 运行；V1 代码和兼容层仍作为历史/开发/迁移资产存在，并且部分旧入口仍可被非 Product 路径调用。故本轮应记录为：

> **V2 正式运行依赖：已完全退役；仓库级 V1 残留：仅保留历史/兼容/隔离迁移，但仍有待逐项清理；现场 V1 全面停用：证据不足。**
