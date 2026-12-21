# NC-V2-ARCH-AUDIT-001 — 总体架构审计（四库 / 整数身份 / TEST 边界 / 旧版依赖）

审计基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。既定架构判断基线：四库 Static/Dynamic/Tasks/History + 文件分层 Raw/Facts/Derived/Archive；紧凑正整数 ID；V2 不兼容旧 UUID/旧 DB；TEST 与正式隔离。本报告不重提与上述约束相反的方案，只核对实现与目标的差距。

## 一、正式产品形态与开发态能力脱节（NC-AUD-001，P0/E1）

调用链：`apps/desktop_electron/src/main/entry.ts` 按 argv 分发 → `scripts/persistent-catalog-launch.mjs:11-16` `selectCatalogDesktopEntry`：无 `--v2-persistent-catalog` 走 legacy 后端；带标志仅「未打包 + 标志位于末尾」才进 catalog；`src/main/persistent-catalog-entry.ts:18` 以 `app.isPackaged` 直接 blocked；后端 `core/runtime_environment.py:168-171` 的 `reject_legacy_desktop_on_v2_root()` 对 V2 数据根抛 `V2_PERSISTENT_RUNTIME_NOT_WIRED`（`backend/electron_runtime.py` 侧同门）。

结论：审计基线下不存在任何「可安装的 V2 正式桌面入口」。V2 能力存在于两个非正式形态：开发窗口（dev catalog）与隔离 TEST 窗口（`*TestApplication`）。RC1 若以 V2 正式产品口径发布，将与代码不符。修复前置为产品形态决策：同一 Electron 双入口、或独立 V2 包，二选一并把持久 Catalog 接入 packaged 构建。证据：https://github.com/wxj183589/NetConsole/blob/0e4e5f5f4ebb20ae5d79cf6dc61e7a19297/apps/desktop_electron/scripts/persistent-catalog-launch.mjs#L11-L16

## 二、整数身份：目标形态只在 TEST 与开发态成立（NC-AUD-003，P0/E1）

- 正式库 `core/database.py:458-460` 起，`devices` 表业务唯一键与外键锚定 `device_uuid TEXT`，多表 `REFERENCES devices(device_uuid)`；全仓 `device_uuid` 引用 3,590 处、`uuid4` 生成 437 处。
- V2 整数 foundation（`repositories/v2_integer_foundation.py`，schema v3）定义四域，但 `IntegerSite._scoped()`（227 行）要求 TEST 运行时；`core/v2_integer_identity.py` 的 JS 安全整数校验只在该链路内生效。
- 由此，正式产品每新增一条数据，都在扩大未来整数化迁移的存量。按任务书 G4（统一紧凑整数身份），此项为结构性偏差而非局部缺陷。

## 三、双身份体系并存（NC-AUD-002，P1/E1）

`core/v2_identity_contract.py:45-122` 的 `DeviceKey/StreamKey` 以 UUID 字符串承载 site/source/session/generation/device 身份，并被 `CollectionEngine` 与 Ground 接线实际使用；`uuid4` 仍在采集键构造点出现（如轨旁交换机 `StreamKey(uuid4)`、mesh_link_v2）。整数 foundation 另行一套。同一观察在两套子系统以两种键标识，长期重放与对账将需要双键翻译——与「不建永久转换层」约束冲突。建议冻结新增 UUID 键，把 `StreamKey/ObservationKey` 改为整数四元组。

## 四、四库职责在正式产品未落地（NC-AUD-004，P1/E1）

正式按局点布局为 `devices.db`、`tasks.db`、mesh `catalog.sqlite`、每 MR 一个 `mesh.sqlite`、`online_diagnosis.sqlite` 与 ground 库等；TEST foundation 的四域中 dynamic 仅 `device_state`、tasks 仅 2 表、history 为 `device_events` 加测试表；shadow 为 UUID 四域隔离实验。无正式四库初始化/升级/所有权登记的单一路径。千万级下按域归档与冷热分离无法实施。

## 五、TEST 夹具上限进入候选正式 schema（NC-AUD-005，P1/E1）

`v2_integer_foundation.py:145-200`：`quick_ping_test_samples_v1` 限制 `receipt_sequence 1..8`；`heartbeat_test_facts_v1` 限制 `receipt_sequence 1..128`、`probe_sequence 0..2`、`timeout_ms=1000` 且 deadline 差恒定。此类约束是单次 TEST 夹具边界；写入 schema 后正式 History 无法承载真实长稳采集（上万样本必触发 CHECK）。需在正式 schema 版本中移除，并把夹具上限改为参数化或独立 `_test` 表。

## 六、数据根与注册表仍为 V1 语义（NC-AUD-006，P2/E2）

`core/data_root_configuration.py`：推荐根硬编码 `D:\NetConsoleData`（101 行），注册表键 `SOFTWARE\NetConsole\DataRoot` 为 V1/V2 共用名；仅认环境变量/HKLM，不按 dev-v2 分流。`docs/ARCHITECTURE.md` 声明的正式架构仍写 `D:\NetConsoleData`，与任务书 V2 根 `D:\NetConsoleData-dev-v2` 不一致。RC 身份文件定义了独立 namespace，但后端真实启动未接线（`buildEnabled=false`）。未来同机双装时有串写风险（E2，当前无事故证据）。

## 七、巨型模块（NC-AUD-007，P2/E1）

单文件规模：`ground_unattended_repository.py` 6,948 行、`database.py` 5,829 行、`mesh_analysis_query_service.py` 6,795 行、`application_service.py` 5,778 行、`trackside_ap_business.py` 5,174 行、`syslog_runtime.py` 4,492 行、`MeshAnalysisView.vue` 5,303 行、`Electron/index.ts` 2,477 行。热点修复（NC-AUD-020/021/029）都需穿越巨型文件，评审与回归面失控；建议按所有权拆分且以测试护栏为前置，新增 >2,500 行文件增长报警门。

## 八、仅测试引用的生产树模块（NC-AUD-008，P2/E1）

静态引用核查发现 `core/v2_identity_mapping.py`、`core/v2_integer_watermark.py`、`core/v2_migration_preview.py`、`repositories/v2_integer_restore_preflight.py`、`core/rc_storage_admission.py` 在 `src/` 内无生产导入者，仅测试/脚本引用（handlers 等经相对导入注册形成假阳性，已逐模块复核）。此类模块增加审计噪声，使「代码存在」被误读为接管完成。建议逐个标注正式入口与期限，或移入 tools/删除。

## 九、已确认正确的基线（避免误判）

- V2 引擎 `CollectionEngine` 的落盘确认后解析语义（`core/v2_collection_engine.py:215` 起）在隔离链内成立；
- 整数 TEST 链的 Shadow 四域隔离与强制 DELETE journal（`v2_shadow.py:276`）在 TEST 边界内自洽（与正式 WAL 策略的并存问题见性能专项）；
- 轻量包导入有路径规范化 + `resolve()` 归属校验，ZIP 导入无穿越（总量上限问题见数据安全专项）；
- 文档体系（`docs/architecture/netconsole-v2/` 114 文件、B/C/D/E 编号）完整且矩阵自述诚实标注未验项——本报告的接管判断与矩阵 ISOLATED/PARTIAL 口径大体一致，分歧仅在正式入口证据层（矩阵 PARTIAL 不等于 L4 正式接线，下文接管等级以代码调用链为准）。
