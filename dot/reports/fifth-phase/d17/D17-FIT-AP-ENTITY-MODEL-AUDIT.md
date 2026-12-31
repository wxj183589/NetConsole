# D17｜FIT-AP 独立实体模型专项审计

**状态：PARTIAL（设计及现状证据已完成；独立实体未实现、未执行 Product 验收）。**

- 主线固定版 `4e326890e7ac56a7f28178f9f6d227afa01e189b`，本轮启动前已从远端核对。
- CW 设计全套 `cw/w314-w318-v2-data-architecture@2567dab5b56ea22057e2e671db7f268cc8844db9`，读取 W314–W318 共14个 Git blob，逐一记录 SHA-256。
- 通过隔离数据副本重核杭9/杭10/9001共12个 SQLite 文件；原审计 SHA、读取前后 SHA 完全一致，SQLite 3.50.4 的 quick_check 12/12，通过文件内 FK 检查12/12。源代码23个 Python 文件文本与固定 Git blob 一致（仅 CRLF/LF），5个 Renderer blob 独立回读；精确 blob 哈希见 `D17-READONLY-EVIDENCE.json`。
- 未打开原始生产库、未迁移、未改代码、未执行建库/重建、未重新扫描原始现场资产、未研究 DHCP/地址周期。本次仅核查结构及原有引用边界。

## 1. 核心结论

当前 Static 仍将 FIT-AP 与普通设备存在同一个物理业务表 `devices` 中。DDL 允许 `kind='fit_ap'`；`fit_ap_ac.fit_ap_id/ac_id` 双端均引用 `devices.device_id`；`fit_ap_segments`、管理地址、端口、来源绑定亦引用混合设备 ID。这个模型绝非用户确认的独立实体，即使某个 Renderer 页面隐藏 AP 也不成立。目标应为普通设备实体（含 AC/MR/switch）与 FIT-AP 实体分别存储，AC 无线入口管理 FIT-AP，任何普通设备列表/写入/批量/导入不能触及 FIT-AP；AP 整数身份、历史、Raw 引用保留。

本轮建议优先使用 **同一局点内全局不重复的整数实体 ID 分配器/最小身份登记表 + 两个独立物理业务表**。登记表只储 `entity_id/entity_class`，不存名称、地址、组织或业务属性，不作为普通设备目录。W314 提议 AP 与普通设备各自序列；该建议若直接落地会造成现有 `device_id` 引用的歧义和 `ac_id!=device_id` 约束冲突，因此必须先经 ROG 冻结：选共同数字命名空间，或彻底引入 typed target（全部跨库/DTO/Raw 引用带实体类型）。不得在无批准下混用。详细方案见 ER 与四库引用矩阵。

## 2. 现状源码证据（精确主线）

| 证据 | 固定版路径及定位 | 判断 |
|---|---|---|
| Static DDL | `src/netconsole/repositories/v2_integer_foundation.py:1375-1411`，`devices`、`management_addresses`、`ports`、`fit_ap_ac`、`fit_ap_segments` | 两端共用设备表；独立 AP 表尚未实现 |
| 分配/来源绑定 | 同文件 1922-1932、2527-2557、2915-2938；1430-1448；`source_device_bindings` 引用 devices | 数字身份统一，不能用 AP 独立序列直接冒充全局 target |
| 当前归属保护 | `v2_persistent_fit_ap_assignment.py:12-78`，可核验 AC kind、AP kind、retired、expected owner/revision | 应保留显式归属及原子变更，当前仍依赖混合表 |
| 普通库存读取 | `v2_integer_catalog.py:257-288,377-413`；`v2_persistent_catalog.py:211-231,263-301` | 默认查询无 AP 排除，显式 kind=fit_ap 仍允许；此前真实隔离库存探针返回杭9 800、杭10 1026，非 GUI 实测 |
| Product Renderer | `DeviceManagementRouteView.vue:7,94` 使用 `DeviceManagementInventory.vue`；`useDeviceInventory.ts:114-124` 读取 listIntegerInventory；`DeviceBatchImportDialog.vue:233` 仍声称支持 FIT-AP | W316 引用 `V2IntegerDeviceManagementView.vue` 的过滤不是当前成熟 Product 实际路由，文案与 API 不一致 |
| 普通写边界 | `v2_persistent_catalog.py:545-559,2831-2847,3090-3118,3487-3512`；`v2_persistent_device_import.py:247-248` | create/update/import 已局部拒绝 AP；此前独立 clone 单退役、批退役实测可误退役 AP；当前源 `v2_integer_foundation.py:2856-2876`、`v2_persistent_device_batch.py:142-157` 仍直接 UPDATE devices；未本轮重复变更探针 |
| AC 无线入口 | `v2_persistent_fit_ap_resources.py:155-237,356,439,560,612` 后端，`v2_persistent_fit_ap_discovery.py:102-179,272`，`v2_persistent_fit_ap_optical.py:202-247` | 专用路由已存在，不能另建采集引擎；切换底层实体表/DTO 并保留 Raw 验证 |
| 通用 target | `repositories/v2_product_runtime_targets.py:25-47,70-88`；`backend/v2_product_runtime_admission.py:489-518` | 当前通用 device_id/address_id 解算未强制业务实体种类；专用 AP 入口另有控制：不得以过渡期 UI 修复当结构合规 |
| AC/API 生命周期 | `v2_persistent_fit_ap_target.py:19-59`，`_OPTICAL_BATCH_ORIGINS_DDL` 619-631 | `ac_id != fit_ap_id/device_id` 以全局不重复数字为前提 |
| 初始化 | `v2_integer_foundation.py:59,1944-1963,3032-3150`；`v2_integer_persistent_bootstrap.py:108-142,210-272` | 当前 v3 SQLite 和 Windows pin/marker/staging 已有，不能另建与原 Product enrollment 不兼容的根 |

## 3. 数据量与可核证边界

实查杭9普通117/AP683/AC3，杭10普通76/AP950/AC3，9001普通0/AP1/AC0。两线正式静态快照内共1633个 AP 归属记录，未见关系错种类、孤儿或在役 AP 挂退役 AC；但两个站点 AP 均无已核证组织、位置区间、source binding 或管理地址，Dynamic/Tasks/History 业务均空，因此只能作为静态资源存在及 AC 关系证据，不能证明真实采集闭环。9001 的 AP 缺 AC 且无站点 profile；另有 FIT_AP_OPTICAL OBSERVED 历史记录引用该缺 AC 目标。来源 UNKNOWN，不以测试/生产/现场定性，不补造关系，不删除或重建。

**重要更正：本报告更正先前 65c99d044a305f223a9e2357d50099768eeebe10 审计对 9001 的 SYSLOG RAW_ONLY 解释。** 旧核验将 SQLite NULL 等值与站点级任务错误当作引用不一致；D17 独立按正式 schema 的操作类型及 NULL-safe 语义复核后，9001 的 SYSLOG 行是规定的 site-scoped 五个 NULL，任务、session、admission 均对应，Static device/address 不适用，三个原计数是假阳性。真正现存结构缺口是 AP optical 目标无 AC、站点 profile 缺失。详见数据数量及归属报告中的精确查询、更正范围；旧报告及证据原样保留。

## 4. 交付与决策

- `D17-RECOMMENDED-SCHEMA-ER.md`：独立实体、ID 两方案、归属/删除/索引及初始化方案（纯设计）。
- `D17-FOUR-STORE-REFERENCE-MATRIX.md`：各库、Raw、跨库提交/恢复、当前可复用契约。
- `D17-DATA-OWNERSHIP-VERIFICATION.md`：重核真实副本、9001 NULL 纠偏。
- `D17-W314-W318-DESIGN-GAPS.md`：14 份设计逐项收口及遗漏。
- `D17-ROG-IMPLEMENTATION-ACCEPTANCE.md`：ROG 执行清单、验收条件。
- `D17-READONLY-EVIDENCE.json`：只含汇总、DDL列名及 SHA-256，不含原始报文、账号、MAC/IP、设备名称或业务身份值。

**PASS**：所选12库只读核证、14文档实际取证、28固定源码引用、静态关系统计。**PARTIAL**：独立实体方案与 W314–W318 设计审计。**BLOCKED**：公共身份命名空间、跨库契约、API/schema family 需 ROG 决策批准。**NOT VERIFIED**：新库初始化正式 Product 路径、真实采集、停止/恢复、Windows/Electron、历史冷读，D20 等待 ROG 提供实际证据。
