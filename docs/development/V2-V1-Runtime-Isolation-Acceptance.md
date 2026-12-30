# Gate C：V2 产品运行隔离与 V1 退役证据

本轮由 E201 负责源码、受管 Backend 和隔离候选验证，ROG 负责主线集成和产品验收。E201 从 `22141e3920f015685997c1872255341f0b91ac8f` 建立，在 GitHub `nc-v2@340d70a30b96ceecdc1112e418a8f7e5f0c1a4d6` 上提交连接修复 `4f7d28d0e6447b6e5bbbe8ce735f72383d23bcf9`。自动化结果绑定到这两个实际测试提交。GitHub 冻结的 `main` 与 `nc-v1` 均回读为 `3c4c23fd2681a2058f00d69318fce51364ea2234`，冻结源码版本标记为 `v1.5.30`。

**Gate C 为 PARTIAL。** 正式入口、受管调用、旧入口拒绝及构建隔离的定向验证通过。待验范围包括同源正式制品、实际运行中的 Backend 构建身份、Windows GUI、V1 实物保全和现场停用。V1 历史批量导入继续暂缓。[接管缺口](V2-Takeover-Gaps.md) · [数据保全](V1-Data-Preservation-Plan.md) · [V1 退役路线](V1-Retirement-Roadmap.md)

报告提交前，GitHub 主线回读到 `ceba9233feb8185bf49c17c29716c4925f122ec7`。相对 E201 测试基线，新增驻留计划管理和调度器顺序变更，涉及持久 Catalog 的业务路由及调度执行链。报告中的 Backend 测试状态仍绑定表中的实际测试版本。

## 六类消费者与处置

| 消费者 | 证据与结论 | 处置责任及退出条件 |
| --- | --- | --- |
| 正式 Electron、Renderer | **源码与定向验证 PASS。** Electron `entry.ts` 选 Product 后委托 `v2-product-entry.ts` 和 `persistent-catalog-entry.ts`。Renderer `main.ts` 校验 model、schema、site、launch 和 Catalog readiness 后进入 Product Shell，失败时停止挂载。设备路由经 `DeviceManagementRouteView.vue` 进入 `DeviceManagementInventory.vue`，Tasks 经 `JobCenterView.vue` 读取整数 Task 与 History，Ground 经 `GroundUnattendedEntry.vue` 进入 Product 分派。 | 保留正式入口、路由守卫和整数客户端。共享视图的旧分支、旧 API 及懒加载候选逐项迁出，CW/C 用 Product 路由真加载和受影响消费者回归证明结果。ROG 用同源 Electron 对设备、Tasks、Ground 实操并记录。 |
| Backend 旧服务、数据库、UUID 和 Tasks | **正式启动定向验证 PASS，源树退役 PARTIAL。** `persistent-catalog-launch.mjs` 固定打包 child 的参数 `--v2-product-child`，开发模式固定模块 `v2_persistent_product_child`。Product child 经 `v2_persistent_catalog_child.py`、`v2_persistent_catalog.py` 暴露 `/api/v2/integer/*`。受管历史 HTTP 子进程验证整数 Task/Session 绑定和关闭。`backend.api.main`、`core.database`、`DeviceRepository`、`TaskRepository` 和旧 `site_storage` 仍有旧入口或隔离候选消费者。 | 保留 V2 原生仓储、Raw/History 与共享运行组件。旧 DB、UUID 和旧 Tasks 的消费方由对应业务线路迁出。逐一确认 `backend/api/router.py`、Job Center 的 `handlers/ac_jobs.py` 和 `handlers/config_jobs.py`、演练与测试已迁移或归档后，再审定删除清单。 |
| 普通 Backend 与直接启动 | **拒绝边界 PASS。** `backend.api.main:create_app` 及旧 `electron_runtime` 拒绝 V2 保留数据根、模式或启动意图。Windows 上的普通 Backend 测试覆盖直接工厂、受保护 Catalog 路径和无正式上下文时拒绝写入。 | 暂保留给独立 V1 和旧工具消费者。ROG 在旧应用、Web 启动、旧 Backend 配置及开发脚本迁出后复测拒绝边界。V2 正式入口继续固定 Product child。 |
| TEST、fixtures 与开发工具 | **定向验证 PASS，迁出 PARTIAL。** `create_isolated_v2_app` 由旧 Backend 模块提供给隔离测试与开发脚本，`tests/test_v2_product_repository_api.py` 验证隔离合同。普通 Backend 的大量领域 fixture 仍从 `create_app` 获取旧契约。 | 各业务线路先把有价值的身份、数据和生命周期断言迁至 V2 原生入口。旧演练 fixture 保留于隔离用途。以实际 import、脚本入口和测试归属为迁出依据。 |
| 构建、启动与制品 | **源码和构建隔离定向验证 PASS，正式制品 NOT RUN。** `scripts/build/clean_build_spec.py` 的 Product 构建图和归档验证排除旧入口。归档检查同时覆盖 PYZ 和 `_internal/netconsole/*.py` 收录路径。`job_events`、`process_budget`、`web_export_event_safety`、`windows_process_tree` 有 Product 消费者。 | 保留共享模块和构建验证。ROG/Windows 验收须记录实际启动的 BrowserWindow、Backend 进程及同源制品 SHA，在无 V1 数据和运行时的环境中验证首次启动、四库创建、正常关闭和再次启动。 |
| 迁移、保全和历史导入 | **隔离演练 PASS，真实资产保全 NOT VERIFIED。** Tasks、Ground、Ground Syslog 共用候选连接，E201 修复候选连接被每批事务提前关闭。`validate_migrated_candidate.py` 仍由旧 `create_app` 检查旧候选。`build_v1_v2_history_import_plan.py` 生成关联 V2 整数身份的计划。 | 保留现有隔离快照、校验、幂等和保全工具。RC/现场保全负责人完成真实资产清单、校验和、备份位置、隔离恢复、末次采集及最后写入回执后，ROG 审定旧迁移消费者归档或删除。 |

沿用 CW 的六类引用索引（来源 `0688208c090cf9ad7ddf7b9d9b11cb58793fe63e`，扫描分支 `3b357072d`），并核对当前正式调用。该索引采用字面量搜索，包含定义和同名项，动态分派和别名仍须由实际调用链验证。CW 的 `967e8ae69` 提供 Product 设备路由旧懒加载排除及 Vue 组件导航验证，按 CW 来源提交记录，主线集成须另行回读。[CW 退役矩阵](../investigations/CW-W001-v1-retirement-matrix.md) · [前期退役审计](../investigations/NC_V1_RETIREMENT_AUDIT_20261230.md)

## 验证证据

Windows 上使用仓库已安装 Python 环境、隔离 `RuntimeMode.TEST` 和 SQLite fixture。测试详单在 Workspace 的 `test-data/NetConsole/_evidence/E201`，各运行的 `result.json` 记录实际选择，`run-cleanup.json` 记录所属测试目录回收。受管历史 HTTP 用真实 Python 子进程与合成采集边界。

| 代码与证据目录 | 测试范围 | 结果 |
| --- | --- | --- |
| `22141e392-product`、`4f7d28d0-product` | Product 历史 HTTP 与关闭、打包 child 分派、Renderer profile、受管启动、冷导入与归档断言 | 每轮 72 PASS，1 SKIP，66 deselected |
| `22141e392-catalog`、`4f7d28d0-catalog` | 持久 Catalog、精确 Tasks/History、整数四库、Static export | 每轮 131 PASS，4 SKIP |
| `22141e392-boundaries` | 普通 Backend 拒绝、隔离入口、旧 Tasks 演练、MESH 转换和历史 intake | 58 PASS，4 FAIL，26 SKIP，62 deselected。失败为候选连接提前关闭 |
| `340d70a3-migration-fixed` | Tasks、Ground、Ground Syslog 多批事务、断点恢复、幂等和原证据保留 | 44 PASS |
| `4f7d28d0-boundaries-fixed` | 同一边界选择，补入 Ground 和 Ground Syslog 两组演练 | 85 PASS，26 SKIP，62 deselected |
| `22141e392` | Node `persistent-catalog-launch.test.mjs` 中的入口选择、旧模式拒绝、受限 Preload、固定 Product child | 5 PASS |

Product 和 Catalog 跳过项要求显式 Windows 原生 CONTROL 启用与一次性工作区。边界套件的 26 个跳过项依赖 POSIX/Linux。E201 修复后，候选库连接由整次演练负责关闭，每批仍独立提交或回滚，外键和 busy timeout 沿用原配置。失败用例和断言全部保留。Ruff 定向检查与 `git diff --check` 通过。[候选连接](../../scripts/maintenance/rehearse_legacy_site_tasks.py) · [Tasks 演练回归](../../tests/test_isolated_legacy_site_task_migration.py) · [Ground 演练回归](../../tests/test_isolated_legacy_site_ground_migration.py) · [Syslog 演练回归](../../tests/test_isolated_legacy_site_ground_syslog_migration.py)

在 `22141e392` 上，干净 Python 进程导入 Product child 载入 307 个 NetConsole 模块，退役模块名单命中 0 个。`NETCONSOLE_RENDERER_PROFILE=v2-product` 构建图包含 442 个源码模块，覆盖启动、业务和共享依赖。正式 Product 归档仍须按最终制品身份再查。[Product child](../../src/netconsole/backend/v2_persistent_product_child.py) · [Build Spec](../../scripts/build/clean_build_spec.py)

## Windows 制品与退役退出条件

- 历史 Workspace 制品 `release/candidates/nc-v2-3264f5f3` 含 Portable、NSIS 及 schema v2 的构建元数据，来源提交 `3264f5f3cf72b4c39ccab6f682030afe5f416bf0`。本轮只读元数据。当前打包规范使用 v3 schema，同源新制品归档验证和启动为 **NOT RUN**。[打包规范](../../apps/desktop_electron/scripts/package-v2-product.mjs)
- CW 来源 `2d10a4d9b` 的关于页显示 Renderer HTML 构建身份、时间和 Electron 应用版本。`/api/v2/integer/ready` 确认当前子进程的站点、启动代次、profile 与租约。关于页进程身份仍需核验。Python 已有 `read_embedded_build_metadata()` 读取 Backend 随包构建元数据，Electron 打包验证绑定 Backend 可执行文件及两端构建元数据的 SHA。运行验收须把实际启动的 Backend 与对应包内身份关联起来。[Backend 元数据](../../src/netconsole/core/build_metadata.py) · [受管 readiness](../../apps/desktop_electron/scripts/persistent-catalog-launch.mjs)
- Windows GUI、安装、升级、卸载保数、真实设备和长稳分别为 **NOT VERIFIED**。ROG 保留真实 Electron 和同 SHA 制品的证据，现场负责人分别交付真实设备及长稳回执。V1 资产清单、校验和、独立恢复和末次写入证据归档后，再确认 V1 源树退役及工具清单。真实历史导入另按保全计划决策。[保全完成条件](V1-Data-Preservation-Plan.md#保全完成条件)
