# Gate C：V2 产品运行隔离与 V1 退役证据

历史证据按各自实际测试 SHA 保留。当前主线回读为 GitHub `nc-v2@8308aadb8a6e402ffca2349c874d8e464596136a`。E201 及其后续 J008-J013 证据仍按原提交和环境解释，不能改写为当前 SHA 的新运行验证。GitHub 冻结的 `main` 与 `nc-v1` 继续按冻结资产处理。

**Gate C 为 PARTIAL。** 正式入口、受管调用、旧入口拒绝及构建隔离的定向验证通过。待验范围包括同源正式制品、实际运行中的 Backend 构建身份、Windows GUI、V1 实物保全和现场停用。V1 历史批量导入继续暂缓。[接管缺口](V2-Takeover-Gaps.md) · [数据保全](V1-Data-Preservation-Plan.md) · [V1 退役路线](V1-Retirement-Roadmap.md)

报告提交前，GitHub 主线回读到 `ceba9233feb8185bf49c17c29716c4925f122ec7`。相对 E201 测试基线，新增驻留计划管理和调度器顺序变更，涉及持久 Catalog 的业务路由及调度执行链。报告中的 Backend 测试状态仍绑定表中的实际测试版本。

## J015 当前主线回读

- **W247 已合入。** CW 分支 `cw/product-ui-22141` 的 W247 提交 `617e6440f100c514811e49688a13b99294a616db` 与主线 `eb220b91492436d596f128bec0774f36b3c86d5a` 的 patch-id 一致。主线已退役无消费者的旧 MR runtime layer，并将在线 MR 调度实现归位到 V2 服务路径。该结果只证明该切片已合入，不代表所有旧运行入口均已退役。
- **W251 已合入。** CW 分支提交 `343275fe2932d5c81550265bc7bbdf8ac80d8533` 与当前主线 `8308aadb8a6e402ffca2349c874d8e464596136a` 的 patch-id 一致。`src/netconsole/core/mr_collect/parser/mesh_parser.py` 已确认在正式代码、测试和 Product 构建图中无消费者并删除。旧 MESH 适配器删除仍不等于旧运行入口整体关闭。
- **六类消费者边界保持 PARTIAL。** 正式 Product 的 V2 入口和受管源码路径继续按整数身份、Product child、四库和公共 Tasks 验证。普通 Backend、`electron_runtime` 的 POSIX TEST replay sidecar、测试夹具、打包/启动辅助路径以及迁移和历史保全工具仍分别存在隔离消费者。它们必须继续按六类消费者记录，不能因为 W247/W251 的无消费者删除就改记为全部退役。
- **Gate C 不变。** 当前仍为 `PARTIAL`。W247/W251 只更新已完成的退役切片，未改变同源 Electron 制品、Backend 构建身份、Windows GUI、真实资产保全和现场停用的未验证边界。历史测试中的 PASS、SKIP、FAIL 和 NOT VERIFIED 继续绑定原 SHA、原环境和原测试范围。

## 六类消费者与处置

| 消费者 | 证据与结论 | 处置责任及退出条件 |
| --- | --- | --- |
| 正式 Electron、Renderer | **源码与定向验证 PASS。** Electron `entry.ts` 选 Product 后委托 `v2-product-entry.ts` 和 `persistent-catalog-entry.ts`。Renderer `main.ts` 校验 model、schema、site、launch 和 Catalog readiness 后进入 Product Shell，失败时停止挂载。设备路由经 `DeviceManagementRouteView.vue` 进入 `DeviceManagementInventory.vue`，Tasks 经 `JobCenterView.vue` 读取整数 Task 与 History，Ground 经 `GroundUnattendedEntry.vue` 进入 Product 分派。 | 保留正式入口、路由守卫和整数客户端。共享视图的旧分支、旧 API 及懒加载候选逐项迁出，CW/C 用 Product 路由真加载和受影响消费者回归证明结果。ROG 用同源 Electron 对设备、Tasks、Ground 实操并记录。 |
| Backend 旧服务、数据库、UUID 和 Tasks | **正式启动定向验证 PASS，源树退役 PARTIAL。** `persistent-catalog-launch.mjs` 固定打包 child 的参数 `--v2-product-child`，开发模式固定模块 `v2_persistent_product_child`。Product child 经 `v2_persistent_catalog_child.py`、`v2_persistent_catalog.py` 暴露 `/api/v2/integer/*`。受管历史 HTTP 子进程验证整数 Task/Session 绑定和关闭。`backend.api.main`、`core.database`、`DeviceRepository`、`TaskRepository` 和旧 `site_storage` 仍有旧入口或隔离候选消费者。 | 保留 V2 原生仓储、Raw/History 与共享运行组件。旧 DB、UUID 和旧 Tasks 的消费方由对应业务线路迁出。逐一确认 `backend/api/router.py`、Job Center 的 `handlers/ac_jobs.py` 和 `handlers/config_jobs.py`、演练与测试已迁移或归档后，再审定删除清单。 |
| 普通 Backend 与直接启动 | **拒绝边界 PASS。** `backend.api.main:create_app` 及旧 `electron_runtime` 拒绝 V2 保留数据根、模式或启动意图。Windows 上的普通 Backend 测试覆盖直接工厂、受保护 Catalog 路径和无正式上下文时拒绝写入。 | 暂保留给独立 V1 和旧工具消费者。ROG 在旧应用、Web 启动、旧 Backend 配置及开发脚本迁出后复测拒绝边界。V2 正式入口继续固定 Product child。 |
| TEST、fixtures 与开发工具 | **C00 迁出 PASS，整体迁出 PARTIAL。** J006 `fdb6e4f83ea372a85a1cc37079e14af7188d233c` 将 C00 Uvicorn 工厂和基准脚本迁到独立 TEST 只读入口。新进程加载四域查询，旧 Ground 和轨旁路由返回 404，旧 Backend、Runtime 和仓储入口未加载，活动数据根未创建，Shadow 摘要保持一致。Product 冻结构建图排除 C00 和旧入口。 | 保留隔离工具。普通 Backend 的领域 fixture、`electron_runtime` 的独立 TEST replay 和历史候选维护入口仍有旧消费者。各业务线迁出有价值的断言后再核对删除条件。 |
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

## Windows 制品与运行验收

E204 分别从 `4765014ef7bf959c616476ca1781c2f998db3d4a`、`31c0fa82938c8de0a446943240f576d9e9718b3a` 和 `0f1db80a1f12b6752f54f1095df4f566fee39ac6` 启动固定 Product Backend 模块，并以原生 Windows CONTROL、合成四库和独立局点运行。三个源码版本各 **1 PASS**。每版完成首次和冷启动、认证 readiness、正式整数 Catalog 读取和正常子进程退出。每次加载的 390 个 NetConsole 模块集合一致，退役名单零命中。观测到 Static、Dynamic、Tasks、History 分别 71、40、95、58 次 SQLite 打开，路径和四库文件身份均匹配，未观察到 ATTACH 或未批准 SQLite 打开，关闭后 `quick_check` 全部通过。启动探针首次尝试在 SQLite 初始化前启用审计钩子导致自身失败，另一次在用例结束后遇到夹具文件占用。只有正常退出的最终探针批次计为通过，最新证据 `E204-gatec-product-runtime/0f1db80a1-source-product-tip-02/summary.json`。该结果支持源码 Product Backend 运行边界，当前同源正式包、GUI 和真实资产验收保持待验。[正式 Product child](../../src/netconsole/backend/v2_persistent_product_child.py)

F 在 `0c16e195e8a5fca1e2c76cb4bddd78cc07e9e1de` 复用 E204 夹具，以真实 Windows Product Python child、合成 Renderer 静态挂载和隔离四库验证首启及冷启动。两次的认证 `/ready` 均为 200，原生整数 Catalog 可读，四库 `quick_check` 通过，child 正常关闭。启动公告和认证 `/ready` 均省略 `backend_build`，符合源码模式的 `UNKNOWN`。启动身份合同 10 PASS，Python 随包元数据合同 46 PASS。证据 `F-GateC-identity/0c16e195-build-announcement-01/authenticated-build-announcement.json`。正式 Electron Preload 和 Renderer 的运行层及当前同源制品继续待验。[认证取值](../../apps/desktop_electron/scripts/persistent-catalog-launch.mjs) · [Preload](../../apps/desktop_electron/src/preload/persistent-catalog.ts)

G035 基于 `b29ca68cc408e4b494360ae41a8979510098e8fc` 核对证据，并于 2026-12-30 独立回读 GitHub `nc-v2@50f8c680a0727e6ead1bccb31ac4f30935255dae`。受查的 Workspace 候选和构建报告均未提供绑定该回读提交的正式可交互制品。以下 Windows 验收证据绑定各自的来源提交。

| 范围 | 状态 | 复核结果 |
| --- | --- | --- |
| H019 历史制品与 Windows 客体 | **限定范围 PASS** | `release/candidates/nc-v2-b830db37` 的 v3 构建元数据将 Backend 和 Renderer 绑定 `b830db370bbf6322e353cdca72de074e5fc0adec`。本轮复算 Portable `4cbba9a22d5596a8d906da7c76dc23be2240e89d75d490ff2ea7a9db287fca86` 与 NSIS `9f848b7a82300dff4af251d82d666c0a55ea99ed84f6973b28e3200bfb1acc3d`，均与清单相符。`reports/build/H019-v2-windows-b830db37/acceptance.md` 对 NC-LowIO 合成局点的首登写入与冷读、Portable 搬移、NSIS 图形安装和卸载保数、同版本跨构建覆盖记录 PASS。跨软件版本升级 NOT RUN。 |
| 当前主线同源制品与 GUI | **NOT VERIFIED** | 回读提交缺同 SHA 的正式双包与实际 Windows GUI 验收。需要从同一制品证明交互首登、正常关闭、冷重开、安装和卸载的数据保护，以及无 V1 环境中的独立运行。真实设备、生产数据、物理 Windows 和 72 小时长稳继续待验。 |
| 受管 Backend 构建身份 | **源码及定向验证 PASS，正式制品 NOT VERIFIED** | G034 已合入 `096b811b05c75705481b960a27aef52527dd7c1b`。固定 Product Backend 从冻结包内读取元数据，Electron 经当前子进程的已认证 ready 后通过 `getAppInfo()` 返回构建身份。仍需在同源正式制品启动后核对该字段与包内 Backend 身份。 |

在 `7d49e996b662218cdd9552f4c7cc5417b38019ef` 的验收准备中，VirtualBox Windows 客体可通过 SSH 访问，Windows 版本为 `10.0.19044.7943`，控制台会话为 Active。检查的候选目录没有 NetConsole 源码工作区，SSH 环境未找到源码启动所需的工具，已核对的候选清单也缺同源正式制品。源码 GUI 与同源安装验收保持 **BLOCKED**。本次仅核验环境，桌面解锁及应用运行均待验证。[源码 Product 项目入口](../../apps/desktop_electron/package.json)

基线 `420a79d6315380caf8c37a1e0fb9ac76d6b92c74` 的复查发现 GitHub Actions 制品为 0，23 份已登记本地构建和制品元数据均未匹配。现成 `win-unpacked` 属于 `77890dd018894c4ef64957aefb6802468f822bf5`，历史 H019/H020 保持原版本结论。ROG 取得同源且清单、摘要可核验的 Product 制品后，在授权的独立 Windows 控制台核对窗口、四库首启、局点切换、正常关闭、冷重开和实际 Backend Build ID。[Windows 工作流](../../.github/workflows/engineering-hardening.yml)

J006 在主线 Windows 复验 **15 PASS、38 项原有 POSIX SKIP**，入口 smoke **12 PASS**。Product 构建图及冷导入同时验证独立 TEST 工厂和旧数据库入口的边界。未执行 POSIX replay 或实装验收。[隔离工厂](../../src/netconsole/backend/api/v2_isolated_repository.py) · [契约回归](../../tests/test_v2_product_repository_api.py)

J007 来源 `4403ff74f4589702af80acd65e2f6717360b42c2`，主线 `2b7755797c6910d703e66437971287fcefdf74a4`。普通和 Product 的 Main source map 先在父基线复现保留旧启动配置，正式分支删除只有旧测试调用的配置装配，保留窗口安全背景及主题。主线两条构建回归 2 PASS，启动合同 68 PASS、13 项既有条件 SKIP，Electron 消费者 90 PASS、3 项既有条件 SKIP，类型检查 PASS。源码及构建证据不包含 Portable/NSIS 实装。[Main 构建回归](../../apps/desktop_electron/scripts/v2-product-build.test.mjs) · [主题回归](../../apps/desktop_electron/tests/config.test.ts)

J008 来源 `04d9dfcfe`，主线 `88e659afb`。TEST replay 直接复用 `desktop_session`，两条真实命令预检在独立进程中核对旧 API、启动环境、Database 和 Tasks 模块均未加载。普通 Desktop 的恢复回执和原子退出继续通过回归。终态回执装配仍通过 `GroundUnattendedError` 导入旧应用依赖，实际读取的是受保护的封账 JSON。合成 Syslog 另有旧共享接收模块依赖，核对其使用收集模式和 V2 收据。两者均为 TEST 路径。Windows 主线 199 PASS、36 个既有 POSIX SKIP，POSIX sidecar 完整运行待验。[TEST 入口](../../src/netconsole/backend/electron_runtime.py) · [入口回归](../../tests/test_electron_runtime.py)

J009 在 `2df9c346a5682c902def3bb36fd36905703bd213` 将 TEST 终态回执及账本读取器的共享错误类型迁至轻量模块，旧调用方仍可从原路径导入同一类型。回归在独立进程装配原路由，核对 200、局点冲突 409、封账字节不变和旧应用、Database、Tasks 模块零加载。主线 Windows **137 PASS、9 个既有 POSIX SKIP**。Ruff 与差异检查通过。来源分支扩展组的 4 个失败及 7 个夹具错误在父基线同节点复现。合成 Syslog 旧接收依赖与完整 POSIX replay 待验。证据 `ROG-J009-integration/mainline-2df9c346.xml`。[回执装配](../../src/netconsole/backend/electron_terminal_receipt.py) · [共享错误类型](../../src/netconsole/services/ground_unattended/errors.py) · [独立进程用例](../../tests/test_electron_runtime.py)

J010 来源 `0fcadafa82227bf22bee51977779f925c71f0df0`，正式主线 `9b65787cff5c4ce21053ab64dbe57c9d6f8e91bf`。TEST Syslog 三条路由独立装配，原接收、停采排空与 Raw 收据共用行为保持。独立进程用例验证旧 Backend 启动、Database、Ground 应用和任务服务均未加载，并核对原导出对象同一性。主线 Windows **167 PASS、10 SKIP、0 FAIL**，执行 `tests/test_electron_runtime.py`、`tests/test_v2_syslog_product.py`、`tests/test_udp_syslog_reliable_spool.py`、`tests/test_v2_packaged_product_child.py`。来源扩展回归的普通 Ground API 缺 `schedule_start_time` 失败已在父基线复现，该组未纳入本次主线复验。来源 Product 构建图 449 项且前后摘要一致，排除旧 Runtime 和 TEST。完整 POSIX replay 和同源正式制品仍待验。[TEST 路由装配](../../src/netconsole/backend/electron_loopback_syslog.py) · [共享模式接口](../../src/netconsole/services/ground_unattended/v2_mode_ports.py) · [独立进程回归](../../tests/test_electron_runtime.py)

独立复核 `0f1db80a1f12b6752f54f1095df4f566fee39ac6` 到 `f8f8b8f480d7288256d4e0e12f26107dfbdfcd19`，净差异为两份验收文档。E204 源码模式的验证保留原 SHA。现有候选 H019 和 H020 分别绑定 `b830db37` 和 `20ea4681`，尚无 `f8f8b8f48` 同源双包或 GUI 证据。

在 `f083156bc853954bc61d91b910d483515f5a5cf2` 定向复核三条已挂载 Product 的路径。WMESH 经整数 Syslog Facts/History，MR 离线解析经 `v2_local_mesh_log.py`，任务中心经整数 Tasks 和 Resident Plan。Renderer 五文件 122 PASS，隔离后端 47 PASS（包含 `test_product_catalog_mounts_local_mesh_inspection_without_writing_or_opening_v1`）。这三条路径未发现旧运行依赖。旧 WMESH 读取保留供隔离历史演练。证据 `J003-runtime-review/f083156bc-product-paths-34eedd70`。

F194 来源 `4f75dbd0038e40a36e9826ee5882efb849b4ab05`，正式集成 `5c1262d668dcab218e01a16372739e6a4df8c8de`。[归档入口](../../apps/desktop_renderer/src/views/rail-transit/OnlineMrAnalysisEntry.vue)和[实时入口](../../apps/desktop_renderer/src/views/rail-transit/OnlineMrRealtimeEntry.vue)在 Product 构建排除旧 MR 视图动态导入。来源 Renderer 构建的 manifest 和产物均无两个旧分块，正式主线 Renderer 文件与该构建相同，定向四文件 45 PASS。普通 Backend 和非 Product 页面继续通过原入口。证据 `F194-mr-product-entry/integrated-5c1262d6.xml`。F195 来源 `a286c35cf`、正式 `cb2f5e2da` 将 AC Web Parity 和设备诊断下载的旧分块移出 Product 构建。干净的 `cb2f5e2da` 构建无四类旧分块，原生 MR 实时与归档继续可加载。`35a55ba66` 的正式 Renderer 回归 65 PASS，与该构建 350 个资源逐项同摘要。后者对比构建的输出目录被元数据计为 dirty，证据仅用于资产等价，不作正式制品验收。证据 `F195-product-retired-routes`。

E207 来源 `8a48c3de768610227929f1429f197cc1db253080`，正式 `90373f2f7519711445212705823e92c0fe590b5b`。Product 历史页和适配器在构建期排除通用 MESH 会话、链路和切换事件的旧客户端。基线 225 个 JS 中仅 History 分块命中 `/api/rail-transit/mesh-analysis`。主线构建 225 个 JS、旧路径 0 命中，正式 History 和原生离线 MESH 入口均保留。主线定向 Renderer **115 PASS**。来源 Renderer 266 PASS、类型检查 PASS、隔离 SQLite 原生 MESH 历史、Raw、报告冷读及 WMESH 历史 9 PASS。普通构建保留旧 API 和页面；普通 Backend、隔离 TEST、迁移预检与转换工具继续使用各自入口。当前同源安装与 GUI 待验。证据 `ROG-E207-integration/renderer-build-isolation.json`。[正式 History 页](../../apps/desktop_renderer/src/views/rail-transit/RailHistoryV2View.vue) · [兼容适配器](../../apps/desktop_renderer/src/adapters/historyV2.ts)

[Product Backend 构建图](../../scripts/build/clean_build_spec.py)在 `48bfb98e7dae9ac4f7f12550590b77631306349c` 纳入 448 个项目模块，退役名单命中 0。`5c1262d66` 的构建源码相同，在该版本的入口图和归档拒绝测试 7 PASS。历史 H020 后端身份及 EXE 摘要匹配 `20ea4681`，检查实际 PYZ 和 `_internal` 均发现后来由 `23d881bc4` 迁出的旧 WMESH 转换模块，因此当前归档规则会拒绝该旧制品。本次没有验证当前 SHA 的实际安装包内资源。证据 `J003-runtime-review/gatec-freeze-70972ce4`。

J005 来源 `e9e226415cd9d7a91a2e22bbc11d0b453b34378d`，正式集成 `b579cefce6a3680affd58e47784ecd5b0228c725`。复用已准备目录前，[Electron 打包入口](../../apps/desktop_electron/scripts/package-v2-product.mjs)调用现有 Python 归档检查，拒绝 PYZ 和 `_internal` 中的退役模块。正式集成的 Node 13 PASS、Electron 16 PASS、Python 7 PASS。只读验证实际 H020 `resources/backend` 明确拒绝旧 WMESH 模块，前后文件摘要一致。当前同源正式包、运行身份与 GUI 保持待验。

[打包规范](../../apps/desktop_electron/scripts/package-v2-product.mjs) · [受管 readiness](../../apps/desktop_electron/scripts/persistent-catalog-launch.mjs) · [Windows 产品验收条件](../testing/v2-native-ground-windows-product-acceptance.md)

在 `95fe177bca02ff31a5eeaecb30945d1af105cb0d` 上运行 `node --test apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs`，**68 PASS，13 SKIP，0 FAIL**。覆盖固定子进程选择、独立后端 Build ID 和认证 launch/关闭契约，跳过项没有当作本轮实际受管场景证据。

J011 来源 `11a53cc1056bd1c0200d9ef9acaf11697956d850`，主线 `75034decb7e63eb726ff5e7401fe89b7679d17d7`。新进程注册三项合成 Syslog 路由时，原先从接收器的共享模块载入普通 Ground 探测 Facts 仓储。现仅在普通 Heartbeat 压缩写入时按需载入。主线回归 128 PASS、10 个既有条件 SKIP。隔离 Schema 2 SQLite 核实原 gzip 字节、单批次和单条成功事实，`quick_check` 通过。Product 源码图仍为 449 个模块，旧仓储、旧运行时及 TEST 入口零命中。完整 POSIX replay 及同源实装保持待验。[普通压缩边界](../../src/netconsole/services/ground_unattended/syslog_runtime.py) · [新进程回归](../../tests/test_electron_runtime.py)

J012 来源 `077fd08aa1df0647ac8fdd863cba3c9f98fa77a3`，正式主线 `a66edf1a6efc19cc76576866954d54e62e8c33e9`。Electron TEST 合成 Syslog 装配经 Ground wiring 导入 Heartbeat 与 Quick Ping 的已登记证据查询。三种已登记历史读取器改用同一个轻量异常类型。独立进程验证原三条路由及 OpenAPI 装配，旧 SQL 查询模块保持未加载，活动数据路径未创建。普通 Backend 与历史导出继续使用隔离的旧查询服务，旧导出路径与普通 Backend 映射仍使用同一异常对象。Product 构建入口在来源前后的依赖图均为相同 449 个模块，核对的六项旧查询、仓储、Backend 与 TEST 入口零命中。历史迁移继续引用 E201 的隔离候选证据。[合成 Syslog 装配](../../src/netconsole/backend/electron_loopback_syslog.py) · [Ground wiring](../../src/netconsole/application/rail_transit/v2_ground_wiring.py) · [共享异常](../../src/netconsole/services/ground_unattended/errors.py) · [普通 Backend 查询映射](../../src/netconsole/services/ground_unattended/application_service.py) · [定向回归](../../tests/test_electron_runtime.py)

新增导入守卫在来源父基线 `6fb4573550b1018b5412bf5adad690f8f2b38f1a` 复现唯一命中 `ground_unattended.history_query`，主线合入后 Windows 定向回归 **186 PASS、18 个既有条件 SKIP**。来源父基线和 J012 来源的 Quick Ping 单次及批量历史组在 Windows 缺少 `/tmp` 时精确复现同名 **3 FAIL、7 项夹具 ERROR**。证据 `J012/source-verification.json` 和 `ROG-J012-integration/a66edf1a6/windows.xml`。完整 POSIX TEST replay 和同源产品实装继续待验。

## V1 资产保全证据

保全核对使用现有清单、摘要和回执。本轮未访问业务内容、迁移或修改真实资产。现有保全记录位于 Workspace 的 `test-data/NetConsole/_evidence/G-v1-retirement-readback/20261229-1446`。

| 范围 | 状态 | 复核结果 |
| --- | --- | --- |
| 冻结源码 | **PASS** | 本轮独立回读 `github/main` 与 `github/nc-v1` 均为 `3c4c23fd2681a2058f00d69318fce51364ea2234`，源码版本为 `v1.5.30`。`v1-git-backup-readback-20261229.md` 记录原始提交和 v1.5.30 发布提交均为冻结提交祖先。 |
| 九局点历史备份摘要 | **PARTIAL** | `provenance-reconciliation.md` 记录历史清单的 45,174 项中，有 45,161 项与升级前快照的 SHA-256 一致，v1.5.23 对照备份补齐 12 项，共 45,173 项具备匹配载体。余下原 `runtime/logs/app.log` 的 72,736 字节和 SHA-256 `a18830dc0629f7c49de4c0c6aacc387608eda491c11365a7b945c00cf25c01fc` 由两份历史清单记录，当前未找到可读载体或对应保管回执。上述覆盖分布于两份快照。 |
| 隔离恢复 | **历史演练 PASS，最终退役归档 NOT VERIFIED** | `retirement-evidence.md` 记录 2026-12-08 历史备份的逐项 SHA-256 对照、657 个 SQLite 按边车成组隔离还原和目录回滚，D2.1.1 的另一项隔离核验记录了 45 个关键库通过 `quick_check`。原报告记录的生产备份和演练目录当前均不在相应位置。最终停用归档仍缺可读取的来源绑定、权限与 WAL 回读、应用恢复和现场签收。[历史目录回滚](../autonomous-development/DATA_MIGRATION_FINAL_REPORT.md) · [关键库隔离核验](../investigations/D2_1_1_ARCHIVE_BASELINE.md) |
| 现场停用、末次采集和持久化 | **NOT VERIFIED** | 既有本机观察记录当时未识别到 V1 进程、服务和计划任务。`retirement-evidence.md` 与 `e1-additional-carriers-readback.md` 均记载未找到覆盖现场部署的停用签收、末次成功采集及末次已提交写入回执。 |

V1 最终实物保全继续标记 **NOT VERIFIED**。现场停用回执及末次采写、归档去向与隔离恢复签收由保全负责人交付。V1 历史批量导入暂缓。[保全完成条件](V1-Data-Preservation-Plan.md#保全完成条件)

## Gate C 逐项裁定

| 验收项 | 结果 | 证据及退出条件 |
| --- | --- | --- |
| 旧模块引用关系完整 | PARTIAL | CW 索引与正式调用链已核对。仍需覆盖剩余普通 Backend、测试和维护工具的动态消费者。 |
| 六类调用来源已区分 | PASS | 上文六类消费者表记录了入口、用途及隔离边界。 |
| 保留、迁出和删除决策完成 | PARTIAL | 已处理 CW、F194/F195 的旧页面、J005 的归档边界及 J007 的 Main source map。J008 至 J012 依次隔离 TEST replay 预检、终态回执、合成 Syslog 装配、探测 Facts 仓储和旧历史 SQL 查询。普通 Backend 与迁移工具仍有隔离消费者，按实际调用处理旧仓储和任务夹具。 |
| Product 无旧 Runtime 依赖 | PARTIAL | Windows 源码 Product Backend 与冷启动通过。当前同源 Electron 的实际运行待验。 |
| Backend 无旧服务依赖 | PASS（受管源码路径） | 三个来源版本的六次受管运行加载集合一致，退役名单零命中。 |
| 正式业务无旧数据库依赖 | PASS（受管源码路径） | SQLite 打开审计仅观察到获准的 V2 四库，首启及冷启检查通过。 |
| 正式采集无旧任务体系依赖 | PASS（受管源码路径） | 正式 Owner 与任务回放复用整数 Tasks 和 Session，证据见[采集引擎验收](V2-Collection-Engine-Acceptance.md)。 |
| 正式构建无旧运行时依赖 | BLOCKED（当前制品） | 现有构建图、归档检查和历史制品拒绝已核验。仍需实际检查并运行同源 Portable/NSIS。 |
| V1 原始资产完整保护 | PARTIAL | 冻结引用已核对，仍缺原日志载体、末次采写和最终归档恢复签收。 |
