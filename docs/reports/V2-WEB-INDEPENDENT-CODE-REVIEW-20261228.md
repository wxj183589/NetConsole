# NetConsole V2 网页 Codex 独立代码审计与 V1 退役摸底报告

## 1. 审计基准

| 项目 | 结果 |
| --- | --- |
| 仓库 | `wxj183589/NetConsole` |
| 分支 | `nc-v2` |
| 审计对应 SHA | `b10de519a5967f8f0da469bc4b710ca11ceb8fd1` |
| 审计时间 | 2026-12-28 |
| 审计工作树 | `/workspace/NetConsole-Audit`，独立 detached 基线后建立审计分支 |
| 审计分支 | `codex-web/independent-code-review-20261228` |
| 范围 | V2 生产调用链、V1/V2 接管关系、历史导入源码、FIT-AP 产品结构、性能/架构、CI/定向测试 |
| 代码变更 | 无；本轮只新增本报告 |

基线取自最新远端 `nc-v2`，不是旧会话快照。审计开始时远端最新提交为：

```text
b10de519a  接管轨旁AP光衰异常判定
```

审计过程中没有读取、修改或导入 ROG 本地的 `D:\NetConsoleData-dev`、
`D:\NetConsoleData-dev-v2`，也没有操作 ROG 本地工作树、A–F 分支或真实设备。

仓库当前 `docs/` 范围清单为 1,793 个文件，其中 Markdown 1,626 个、JSON 88 个；本报告是代码调用链审计报告，不将文档数量误写成产品验收结果。

## 2. 结论摘要

V2 已经具备一条真实的产品调用链：正式 Electron V2 入口 → 受控 IPC → persistent catalog → 统一 Owner/Scheduler → Repository → 四库/Raw 证据。Scheduler 具备固定 worker、有限队列、单设备互斥、取消/停止和未确认子进程保留等控制，不能把当前项目描述成“只有页面没有后端”。V2 产品构建也能生成独立的 portable/NSIS 产物。

但是，V1 退役目前不能宣布完成。当前最重要的阻断不是再写一套 UI，而是：

1. FIT-AP 在 AC 页面中按无线资源展示，但 Static schema、设备管理编辑器和 CSV 导入仍允许它作为顶层 `devices.kind='fit_ap'` 创建/编辑；这与产品要求直接冲突。
2. V1 历史数据目前只有只读 inventory/plan、只读静态转换和 TEST-only Quick Ping 导入，尚无生产四库历史批量导入、幂等恢复和真实数据验收证据。
3. 默认 Electron 启动仍是 legacy，V2 依赖显式 `--v2-product`；FastAPI 总组合仍注册 legacy router 和 `LegacyMeshV1ApplicationService`。旧代码可以逐步退役，但现在还不能删除或声称已隔离完成。
4. Electron 私有子进程有限采集/取消定向测试有 1 项失败：期望返回 `unconfirmed`，实际结果为 `undefined`。它直接触及无人值守和取消后的状态语义，应由 ROG 复现并关闭。
5. 车辆 MR Current 生产者、真实设备/Windows 安装升级、72 小时无人值守和真实 V1 数据转换仍未在本节点验证。

## 3. 真实生产调用链审计

### 3.1 入口和 IPC

已确认的入口链如下：

```text
Electron entry.ts
  -> v2-product-entry.ts
  -> persistent-catalog-launch.mjs / persistent-catalog-entry.ts
  -> preload/persistent-catalog.ts
  -> V2 renderer API / views
  -> /api/v2/integer/*
  -> persistent catalog / runtime admission
  -> Owner / CollectionScheduler
  -> Repository
  -> Static / Dynamic / Tasks / History + Raw
```

关键证据：

- `apps/desktop_electron/src/main/entry.ts:4-16` 只在精确 `--v2-product` 下进入产品启动；默认无参数仍选 legacy。
- `apps/desktop_electron/src/main/v2-product-entry.ts:1-8` 将产品入口委托给 `startSelectedPersistentCatalog(..., 'product')`。
- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs` 限制开发态产品选择必须是最后一个精确 `--v2-product`；打包产品禁止调用方任意选择 child/module。
- `apps/desktop_electron/src/preload/persistent-catalog.ts:12-37` 暴露的是受限 catalog/runtime、native collection、diagnostic、recover、mesh/config/optical/AC-resource/switch batch、SSH/terminal/SFTP 等通道，而不是任意 renderer→主进程执行入口。
- `apps/desktop_electron/src/shared/validation.ts:112-144` 对 V2 API、Raw、History、export 等 route 做 allowlist 校验。
- `apps/desktop_electron/src/main/persistent-catalog-entry.ts:927-1506` 注册 runtime、diagnostic、recover、optical、AC resource、mesh/config/switch、native collection 和终端相关 IPC；native collection 经过 runtime admission、credential scope 和 Owner 调用。
- `src/netconsole/backend/v2_persistent_catalog.py:421` 打开 V2 catalog，校验 parent session、runtime admission/enrollment 和 launch match，并在 `:585-590` 安装 collection scheduler。

因此，不能把 V2 归类为“页面先行、后端未接入”。但由于默认入口仍是 legacy，必须把“V2 产品正式入口”和“仓库默认开发入口”分开作为发布门禁，不可只凭存在 `v2-product-entry.ts` 就宣称 Windows 用户默认运行 V2。

### 3.2 统一采集、任务、Raw 和 Current

`src/netconsole/backend/v2_persistent_collection_admission.py:51+` 创建 `CollectionScheduler` 时使用有限参数：runtime shared 时 `max_active=2`，否则为 1；`max_queue=4`；Raw budget 为 `4 * 4MiB`。`src/netconsole/core/v2_collection_scheduler.py:45+` 进一步实现固定 worker、有限 pending work、单设备 active job、协作式 cancel/stop、parked native device 和 shutdown drain。

`run_catalog_collection` 以精确 job id、owner token、dependency key 排队，约 5 秒启动窗口后 join 已开始工作；超时不会直接当成“没有任务”。这部分是 V2 统一 Owner/Scheduler 的真实证据。

已确认的后端路由范围包括：

- collection history、tasks、raw、unattended export、ready：`src/netconsole/backend/v2_persistent_catalog.py:793,899,930,964,1228`。
- Syslog：`src/netconsole/backend/v2_persistent_catalog.py:1726-1809`。
- Quick Ping start/stop/batch/history/raw：`src/netconsole/backend/v2_persistent_catalog.py:1856-2389`。
- device/catalog/management：`src/netconsole/backend/v2_persistent_catalog.py:2428-2980`。
- unattended cancel/stop/live summary：`src/netconsole/backend/v2_persistent_catalog.py:3331-4058`。
- FIT-AP optical collect/current：`src/netconsole/backend/v2_persistent_fit_ap_optical.py:27,135-163`。
- AC/FIT-AP resource collection/detail/export/history：`src/netconsole/backend/v2_persistent_ac_resources.py:25,77+`、`src/netconsole/backend/v2_persistent_fit_ap_resources.py:90-305`。
- switch/LLDP current/recovery/collect：`src/netconsole/backend/v2_persistent_switch_lldp.py:26,51,133,150`。
- MR Mesh-Link、MR switch history、MR channel busy、AC Mesh-Link：`src/netconsole/backend/v2_persistent_mr_mesh_link.py` 的独立 route installer 与 finite SSH collection。
- History index、vehicle history、heartbeat fact、AP connection history：`src/netconsole/backend/v2_persistent_history_index.py:78`、`src/netconsole/backend/v2_persistent_vehicle_history.py:358`。

FIT-AP 的 Current/History 提交也不是伪实现：

- `src/netconsole/repositories/v2_persistent_fit_ap_resources.py:129-157` 在事务中提交 History fact 和 Dynamic Current，并保留 Raw locator、source/generation 和 collection finish 语义。
- `src/netconsole/repositories/v2_persistent_fit_ap_resources.py:212+` 读取 Current 时检查 source generation 和有界 JSON，非法或缺失 Current 返回 absent，而不是用无效值覆盖有效数据。

### 3.3 业务调用链状态矩阵

| 领域 | 当前确认的真实链路 | 当前状态 | 不能据此声称的事项 |
| --- | --- | --- | --- |
| AC | AC 资源 collection → Owner/Scheduler → AC resource repo → Current/History/Raw；AC UI 还有批量操作 | PARTIAL | 未验证真实 AC、主备地址、长时间运行和 Windows 现场 |
| FIT-AP | AC 页面嵌套资源、光衰 collection/current/history/export 均有后端链路 | PARTIAL/P0 模型冲突 | 设备管理仍可把 FIT-AP 当顶层 kind；未验证更换 AC 后完整历史追溯 |
| 交换机/LLDP | switch/LLDP route、native finite SSH collection、History/Raw scope 均存在 | PARTIAL | 未验证多设备大批量、取消恢复和现场协议差异 |
| 轨旁 AP | parent route journal、child Owner、startup recovery、current/status/stop、optical predicate 已存在 | PARTIAL | b10de 代码已补齐异常判定，但现场光衰和跨重启验证未完成 |
| Syslog | History route、原始证据下载和 Raw locator route 已存在 | PARTIAL | 未完成大文件/权限/历史数据回放验证 |
| Quick Ping | start/stop/batch/history/raw，checkpoint recovery 和 Raw save 入口存在 | PARTIAL/TEST FAIL | 取消后 unconfirmed 回读的 Electron 定向测试当前失败 |
| Heartbeat | History index、committed evidence 和 persistent heartbeat route 存在 | PARTIAL | 未完成 72 小时无人值守、异常网络和恢复验证 |
| Timeline/History | bounded cursor history index、vehicle history、raw/history/export route 存在 | PARTIAL | 多源完整回放、所有 V1 事件类型和真实 Raw 可追溯性未验收 |
| MESH/MR | Mesh-Link、switch history、channel busy、AC link 和恢复 route 存在 | PARTIAL | MR Current 生产者以及 V1 非 Mesh 车辆指标未证实 |
| 车辆质量 | vehicle History 允许 QUICK_PING/HEARTBEAT/MR_MESH_LINK/MR_MESH_SWITCH_HISTORY/MR_CHANNEL_BUSY，31 天 bounded range | PARTIAL/P0 缺口 | 不能写成已完整接管 V1 CT/TC 车辆质量 |
| 无人值守 | bounded scheduler、cancel/stop/live summary、启动恢复路径存在 | PARTIAL | 未完成长稳、磁盘耗尽、DB lock、异常进程恢复证据 |

## 4. 新确认的 P0 / 退役阻断项

### P0-01：FIT-AP 仍是可独立创建的顶层设备类别

**缺口与影响**：产品要求是“设备管理 → AC → FIT-AP 无线资源”，而不是设备管理的独立顶层设备。当前 Static schema 仍把 `fit_ap` 作为 `devices.kind` 合法值，设备管理编辑器也提供 FIT-AP 选项，CSV import 还会保留该 kind。这会造成同一 FIT-AP 既能成为独立设备，又能成为 AC 子资源；AC 退役、换 AC、批量导出和历史归属容易出现双重事实。

**源码证据**：

- `src/netconsole/repositories/v2_integer_foundation.py:878-902`：`devices.kind` CHECK 包含 `fit_ap`，`fit_ap_ac(fit_ap_id, ac_id)` 另存 AC 关系。
- `src/netconsole/repositories/v2_persistent_device_import.py:23-29`：设备导入映射 `FIT-AP`/`fit_ap`。
- `src/netconsole/repositories/v2_persistent_fit_ap_assignment.py:1-29`：以 `ap.kind='fit_ap'` 和 AC relation 校验分配。
- `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue:23-28,333-362,934-935`：设备管理列表、编辑器和选择框显式支持 `fit_ap`。
- `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue:898-911`：设备管理页又按 `controller_id` 和 `kind === 'fit_ap'` 显示 AC 关联/光学面板。
- `apps/desktop_renderer/src/views/ac-management/AcManagementView.vue`、`apps/desktop_renderer/src/api/v2FitApResources.ts`：AC 页面已经按嵌套资源展示，说明问题是跨入口模型不统一，而不是缺少 AC 子资源页面。

**建议**：由 ROG 选择并落地唯一产品模型：移除设备管理创建/编辑中的 `fit_ap` 顶层选项；FIT-AP 只能由 AC 资源发现/关联产生；保留现有整数 ID 作为历史主体的兼容读模型，不能直接删除已有记录。需要补一条迁移/校验：孤立 FIT-AP、重复 AC 关联、退役 AC 下的 FIT-AP 都应被报告并阻止继续写入。验收应覆盖 AC 创建、AP 发现、更换 AC、AC 退役、导出、History/Raw 回溯和重复导入。

### P0-02：生产 V1 历史导入尚未形成可执行的四库导入链

**缺口与影响**：当前代码提供 inventory、转换计划和 TEST-only Quick Ping 导入，不提供生产 V1→V2 四库批量导入。没有生产导入，就不能以“V2 已替代 V1 数据”作为退役前提；直接补一个 SQLite copy 也会破坏四库、整数 ID、Raw provenance 和幂等要求。

**源码证据**：

- `scripts/storage/build_v1_v2_history_import_plan.py` 明确是 read-only plan，不迁移记录、不写两个 data root；其 authorization 中 `business_database_writes=False`、`history_import_enabled=False`，并将 device/task/fact/raw provenance/timezone mapping 标为 unproven。
- `scripts/storage/README.md` 明确 V1 batch import suspended；静态转换不写 target DB，不转换 history/current/task；WMESH、switch、heartbeat、MR 工具只做离线核对，不具备产品导入权限。
- `scripts/storage/convert_v1_device_static.py` 只在内存中映射 `device_uuid`，输出 schema-3 Static JSON；FIT-AP 只做可证明关联，不创建管理地址、Current、History 或 collection state。
- `scripts/storage/import_v1_quick_ping_history.py` 仅允许 `TEST` 模式和隔离 `test_data/.../_runs` History DB，支持 idempotency import id，但不是生产导入。

**建议**：先由 ROG 在真实数据副本上执行只读 inventory，再定义四库导入 transaction boundary、整数 ID 映射表、Raw provenance、UTC/timezone、失败重试和 rollback。只有迁移工具明确禁止写入生产 V1、支持 dry-run、可重复执行且 quick_check/foreign_key_check/业务计数均通过，才能再评估生产启用。当前项应保持 OPEN/PARTIAL，不能通过文档改名关闭。

### P0-03：legacy 代码和默认入口仍参与应用组合

**缺口与影响**：V2 产品有独立入口，但旧 API、旧 service 和默认启动路径尚未清理。若 Windows 包、开发脚本或诊断人员没有显式选择 V2，可能仍进入 legacy；旧 router 继续注册也会保留错误 API/数据路径被调用的风险。

**源码证据**：

- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs`：默认 no flags 选择 `legacy`，只有精确 `--v2-product` 选择 product。
- `src/netconsole/backend/api/main.py:139-140,1534`：仍导入并实例化 `LegacyMeshV1ApplicationService`。
- `src/netconsole/backend/api/router.py`：仍聚合 device management、AC management、online MR、trackside、ground unattended、mesh analysis 等 legacy routers。
- `src/netconsole/backend/api/main.py:1901`：`create_app` 仍无条件 include `api_router`，然后再挂 V2 repository router。
- `apps/desktop_electron/package.json` 的 productName 仍为 `NetConsole v1.5.29 by wxj`，是 Windows 正式交付时需要单独处理的产品身份风险。

**建议**：不要立即删除旧模块。先建立 V2 product-only 启动矩阵，确认打包入口、默认命令、服务端路由和 data root 不会落入 V1；再按领域关闭 legacy route，保留必须的协议解析、旧数据读取和转换代码。删除前必须有 V1/V2 回归证据和旧数据保全副本。

### P0-04：取消后 `unconfirmed` 结果的 Electron 合约当前失败

**缺口与影响**：有限 native collection 在取消/子进程未确认关闭时，调用链应该保留 owned child，并把结果标为 `unconfirmed`，否则上层可能把“未确认”当成没有任务、清理过早或错误成功。该状态是无人值守和停止恢复的安全边界。

**证据**：

- `node --test scripts/persistent-catalog-launch.test.mjs`：35 tests，34 pass，1 fail。
- 失败测试：`actual private child runtime finite prepare, credentials, numeric Tasks/Raw readback and cancel`，`scripts/persistent-catalog-launch.test.mjs:950`，断言位置 `:1185`。
- 期望 `unconfirmed`，实际为 `undefined`；耗时约 15.1 秒。
- 相关生产逻辑位于 `apps/desktop_electron/src/main/persistent-catalog-entry.ts` 的 native collection/child lifecycle，后端 admission 也有 parked native device 设计。

**建议**：先在当前 SHA 重现并打印 result contract，确认是实现回归、测试 fixture 过期还是 child exit event 的竞态。验收应包括取消前后 Task 状态、Raw 是否保留、History 是否可读、重复 stop/recover 是否幂等，以及 child 最终关闭后是否从 unconfirmed 正确收敛。

### P0-05：车辆 MR/质量接管和真实现场闭环仍不充分

当前 vehicle History route 只允许 `QUICK_PING`、`HEARTBEAT`、`MR_MESH_LINK`、`MR_MESH_SWITCH_HISTORY`、`MR_CHANNEL_BUSY`，并将时间窗限制为 31 天（`src/netconsole/backend/v2_persistent_vehicle_history.py:358`）。这证明有 V2 车辆历史查询边界，但不能证明 V1 CT/TC 质量、MR Current producer、非 Mesh 指标已经完整接管。该项仍是 P0 接管缺口，应补 producer/consumer 证据和真实数据验证，而不是重复开发已有 History UI。

## 5. V1/V2 接管矩阵

### 5.1 已有 V2 实现、无需重复开发

| 能力 | V2 证据 | 结论 |
| --- | --- | --- |
| 正式 V2 Electron product entry | `entry.ts`、`v2-product-entry.ts`、`persistent-catalog-launch.mjs` | 已有实现；需要把启动选择纳入交付门禁 |
| V2 IPC route/credential allowlist | `persistent-catalog-entry.ts`、`validation.ts` | 已有实现；不应再开任意 IPC |
| 统一有限 Scheduler/Owner | `v2_collection_scheduler.py`、`v2_persistent_collection_admission.py` | 已有实现；需要稳定性和取消回归 |
| 四库 catalog 打开及 route 安装 | `v2_persistent_catalog.py` | 已有实现；迁移/保全边界仍未完成 |
| AC 页面内 FIT-AP 资源视图 | `AcManagementView.vue`、`v2FitApResources.ts` | 已有实现；模型需统一 |
| FIT-AP optical Current/History/Raw 提交 | `v2_persistent_fit_ap_resources.py` | 已有实现；需真实设备和换 AC 验证 |
| Syslog Raw/History 下载 | `v2_persistent_catalog.py` 相关 route | 已有实现；需大文件和权限验证 |
| Quick Ping checkpoint/Raw 入口 | `v2_persistent_catalog.py`、近期提交 `5bb069212`/`5620c8388` | 已有实现；取消回读测试未关闭 |
| Trackside optical parent/child/recovery | `v2_product_trackside_optical_parent_route.py` | 已有实现；现场判定和文档证据需刷新 |
| V2 portable/NSIS 产品构建 | `scripts/v2-product-build.test.mjs` | 定向构建测试 3/3 PASS |

### 5.2 部分接管或尚未确认

| V1 能力 | 当前判断 | 退役结论 |
| --- | --- | --- |
| AC 主备、FIT-AP 关联、光衰 | UI、route、Current/History 存在；顶层 kind 冲突，真实主备/换 AC 未验 | 暂不能退役 V1 对应业务；先修模型并做数据验证 |
| 交换机、LLDP、轨旁 AP | V2 route/Owner/Raw/History 存在；协议现场和大批量未验 | 业务能力必须保留，旧实现暂不能删 |
| Syslog、Quick Ping、Heartbeat | V2 route 和证据链存在；取消/长稳/历史导入未闭环 | 旧解析规则和 Raw 格式必须保留 |
| Timeline、历史回放、分页、导出 | cursor/history/raw/export route 存在；多源完整回放未验 | 旧历史数据不能删除，V2 回放需真实数据验证 |
| MESH/MR | 多个 V2 route 已有；MR Current producer 和 V1 非 Mesh 指标不明 | 尚无替代的部分不能退役 |
| 车辆质量 | V2 vehicle history 边界存在；V1 CT/TC 完整语义未确认 | P0，不能写成完整接管 |
| 无人值守 | bounded queue、recover、cancel/stop 有代码 | 未完成 72h、磁盘、DB lock、异常进程证据 |
| V1 旧 API/service/Electron entry | 仍在通用组合和默认入口中 | 实现可退役但当前不可删除 |

### 5.3 必须保留或转换的 V1 资产

- 设备 UUID、V1 task/history identity 与 V2 整数 ID 的可追溯映射证据；不能将 UUID 直接当作 V2 identity，也不能丢失原值。
- V1 Raw 文件、采集时间、时区、来源路径、设备身份和解析版本；Raw provenance 未证明前不得删除。
- 仍有业务价值的协议、Syslog/MR/WMESH/交换机/Heartbeat 解析规则；可迁移到 V2 Owner/Repository，但不能因为旧 service 名称而删除算法。
- V1 静态设备和 FIT-AP/AC 关联关系的只读快照；转换前先保留 inventory SHA 和原始快照。
- 生产故障、迁移和历史数据证据；应归档为历史资料，不应继续作为 V2 现行开发规范。

## 6. V1 历史数据导入审计与 ROG 本地测试要求

本节点没有访问 `D:\NetConsoleData-dev` 或 `D:\NetConsoleData-dev-v2` 的权限/路径，也没有读取、验证或导入其中数据。以下是源码层面的结论和必须由 ROG 在真实数据副本执行的测试，不是已完成的本地数据验收。

### 6.1 当前映射能力

| 映射 | 当前源码状态 |
| --- | --- |
| V1 `devices.db` → V2 Static | 有只读 schema-3 转换；仅生成 JSON，不写 V2 DB |
| V1 UUID → V2 integer device ID | 计划文件要求映射，但生产导入未实现/未证明 |
| AC/FIT-AP 关系 | 静态转换可在 exact identity 证据下包含 FIT-AP association；不创建 Current/History/collection state |
| V1 task/history → V2 Tasks/History | 计划列为 unproven；没有生产批量导入 |
| Raw 文件 → V2 Raw locator/provenance | 计划列为 unproven；不能靠文件复制视为完成 |
| UTC/timezone | 计划列为 unproven；必须保留原始时间和转换规则 |
| Quick Ping | 仅 TEST-only isolated History 导入，可验证幂等，不是生产导入 |

### 6.2 必须由 ROG 执行的最小测试集

1. 对两个目录做只读 inventory、文件 hash、SQLite schema/quick_check/foreign_key_check；确认 V1 root 未被写入，V2 root 使用独立副本。
2. 运行静态转换 dry-run，核对设备总数、角色、MAC/地址、AC/FIT-AP 关系；缺失、重复、歧义 identity 必须阻止提交并生成报告。
3. 生成并审阅 UUID→integer ID、task→task、history row→fact 的持久映射；重复执行必须得到相同映射，不允许依赖运行顺序临时分配。
4. 在 TEST 隔离 History DB 运行 Quick Ping import 两次，第二次应得到 `ALREADY_IMPORTED`/等价幂等结果，History/Raw 不应重复；再验证失败后重跑不会留下半条 Current。
5. 对每一个历史 Raw 检查 source path、hash、采集时间、timezone、设备 identity 和解析版本；缺任一关键 provenance 时保留为 unresolved，不得伪造 Current/History。
6. 迁移失败时验证四库事务边界、备份恢复、未提交任务清理、Raw 残留处理、`quick_check`、`foreign_key_check` 和业务计数一致性。
7. 用大数据样本测导入内存、单事务时间、锁等待、重试和磁盘占用；不允许把全表一次性加载作为默认生产策略。

## 7. FIT-AP 专项结论与建议调用链

### 7.1 当前结构

当前存在两套语义：

```text
正确的产品视图：设备管理 -> AC -> FIT-AP 无线资源 -> 光衰/连接/历史/导出

当前仍可走的错误写入视图：设备管理 -> devices.kind=fit_ap -> 独立编辑/导入
```

AC 页面已经满足第一套视图的主要 UI/route 形态：`AcManagementView.vue` 读取 `nativeControllerDetail.fit_aps`，使用 `ac-fit-ap-resources` 表和 `v2FitApResources.ts`；后端 detail route 通过 `fit_ap_ac` join 且检查 AC kind 和 AP kind。

问题在 Static/设备管理写入口：`devices.kind` 仍允许 `fit_ap`，导入和编辑器都可写入。这里需要改的是产品模型和写入口，不是重新实现光衰采集。

### 7.2 推荐修复边界

- `src/netconsole/repositories/v2_integer_foundation.py`：保留历史记录可读性，但新建/更新设备不再把 `fit_ap` 当普通顶层资源接受；具体是 schema migration 还是 application-level gate 由 ROG 结合历史数据决定。
- `src/netconsole/repositories/v2_persistent_device_import.py`：禁止普通设备 CSV 直接创建 FIT-AP；改为 AC-scoped association/import，并报告孤立/重复映射。
- `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue`：移除创建/编辑的 FIT-AP 顶层 option；历史 FIT-AP 只显示只读关联入口，跳转 AC 资源详情。
- `src/netconsole/repositories/v2_persistent_fit_ap_assignment.py`：作为唯一 AC↔FIT-AP 关系校验入口，补退役 AC、换 AC、重复 association 和审计事件验收。
- `apps/desktop_renderer/src/views/ac-management/AcManagementView.vue`、`apps/desktop_renderer/src/api/v2FitApResources.ts`：保留现有 AC 子资源页面；补换 AC 后旧 History 仍按旧 AC 关联可查询的 UI/测试。
- `src/netconsole/repositories/v2_persistent_fit_ap_resources.py`：保留 Raw/Current/History 提交，确保 AC 变化不覆盖历史来源；加入旧 AC/新 AC 关系的明确 provenance。

## 8. 性能、架构和 Windows 风险

### 8.1 已有保护

- Scheduler 有固定 active 数、bounded queue、单设备互斥和 Raw budget，不是无界线程池。
- 多个 History/Raw 查询使用 bounded cursor/limit；vehicle history 还有 31 天范围限制。
- persistent catalog 在启动时做 runtime admission、lease、resource probe，并在 native child 未确认时保留观察状态。
- 当前源码没有足够证据证明需要引入 Rust、PyO3 或第二套运行时；在四库/SQLite/采集稳定性未完成前不应增加生产语言和依赖。

### 8.2 有证据的风险

1. `src/netconsole/backend/v2_persistent_catalog_child.py:402` 将 `fit_ap_ac` 全部 `fetchall()` 后构造 dict；若站点关联规模很大，启动峰值内存和启动时间可能增长。当前只能列为 P1 潜在风险，需用大样本测量，不能直接认定为缺陷。
2. 72 小时无人值守、Raw 大文件、磁盘耗尽、SQLite lock、进程崩溃/恢复、重复采集和 cancel race 尚无本节点的生产数据证据，应进入 Windows/现场验收而不是靠静态阅读关闭。
3. Renderer 大表分页/导出调用链存在，但未做大数据 DOM/IPC 性能测量；不能把小样本 Vitest 通过写成大型现场表格已验收。
4. `productName` 仍带 V1.5.29 标识，可能影响 Windows 安装包、快捷方式、升级识别和用户认知；需与正式 V2 发布身份一起核对。

### 8.3 Rust/PyO3/Rattle 判断

本次源码审计没有发现必须用 Rust/PyO3 替换当前 Python Scheduler、SQLite repository 或 Electron IPC 的证据。Rattle 如继续使用，应仅作为离线分析/回放或实验性工具，不能未经基准测试变成生产依赖。先测量 RSS、队列长度、锁等待、Raw 吞吐和 72 小时恢复，再决定是否需要单独进程或语言边界。

## 9. CI 与定向验证

状态采用 `PASS / FAIL / SKIPPED / NOT RUN / NOT VERIFIED`，不把定向测试写成全量验收。

| 检查 | 结果 | 证据/原因 |
| --- | --- | --- |
| 最新 `nc-v2` 基线 | PASS | 远端 SHA `b10de519a5967f8f0da469bc4b710ca11ceb8fd1` |
| Renderer AC/device/trackside 定向 Vitest | FAIL | 4 files，281 pass，1 fail；`AcManagementView.test.ts` 的 optional command empty text case 未调用 `getV2CollectionHistoryRawEvidence`，断言在约 `:266` |
| Electron persistent catalog launcher | FAIL | `node --test scripts/persistent-catalog-launch.test.mjs`：35 tests，34 pass，1 fail；取消后期望 `unconfirmed`，实际 `undefined` |
| V2 product build | PASS | `node --test scripts/v2-product-build.test.mjs`：3/3 pass，portable/NSIS contract 通过 |
| Python pytest | NOT RUN | 环境 Python 3.12.14 无 `pytest` 模块；不能归因产品缺陷 |
| `vue-tsc -b` | NOT VERIFIED / 环境 FAIL | Node heap OOM：`Ineffective mark-compacts near heap limit`; 未修改配置或代码规避 |
| Windows CI 全流程 | NOT RUN | 本节点未启动 GitHub Windows runner；workflow 仅作为审计参考 |
| 真实设备、真实 V1/V2 data root、安装升级 | NOT VERIFIED | 本节点不能访问 ROG 本地数据和现场设备 |
| 全量业务测试 | SKIPPED | 用户要求只做定向检查，未修改断言 |

Renderer 定向命令：

```text
pnpm --dir apps/desktop_renderer exec vitest run \
  src/views/ac-management/AcManagementView.test.ts \
  src/views/ac-management/AcManagementView.behavior.test.ts \
  src/views/devices/V2IntegerDeviceManagementView.test.ts \
  src/views/rail-transit/TracksideApBusinessView.test.ts \
  --pool=threads --no-file-parallelism --maxWorkers=1
```

Electron 定向命令：

```text
node --test scripts/persistent-catalog-launch.test.mjs
node --test scripts/v2-product-build.test.mjs
```

## 10. 给 ROG 的可执行任务

| 任务 | 文件/范围 | 验收标准 | 建议线路 |
| --- | --- | --- | --- |
| FIT-AP 资源模型收口 | `v2_integer_foundation.py`、device import、`V2IntegerDeviceManagementView.vue`、assignment | 顶层创建/编辑/CSV 不再产生新的孤立 FIT-AP；历史 ID 可读；AC 子资源、换 AC、退役 AC、导出、History/Raw 全通过 | 负责设备/AC 线路 |
| 关闭 unconfirmed 取消回归 | `persistent-catalog-entry.ts`、launcher test、相关 result contract | 测试不再出现 `undefined`；取消、重复停止、子进程最终关闭、Raw/History 读回均有明确状态 | Electron/采集线路 |
| 设计 V1 四库导入最小闭环 | `scripts/storage/*` 与 V2 四库 repository | dry-run、映射快照、幂等、失败恢复、Raw provenance、UTC、quick_check/foreign_key_check；先 TEST/副本 | 数据保全线路 |
| 补 MR/车辆质量 producer 证据 | MR Current、vehicle history、CT/TC 相关调用链 | 明确 producer→Current→History→vehicle query；缺失能力给出 FAIL，而非空列表当成功 | MR/车辆线路 |
| 证明 V2 产品默认启动 | Electron packaging/startup、Windows workflow | 正式包默认使用 V2 product；legacy 只能显式隔离；data root 和产品身份不再误标 V1.5.29 | Electron/发布线路 |
| 做真实稳定性验证 | scheduler、SQLite、Raw、Windows runner/现场副本 | 至少覆盖 72h、取消/恢复、磁盘、DB lock、崩溃、重复采集、大表分页、导出 | 发布/质量线路 |
| 刷新接管文档基线 | `docs/development/V2-Takeover-Gaps.md`、feature mapping、retirement roadmap、data preservation plan | 文档引用当前 SHA；区分代码已实现、现场未验证、仍 OPEN；不要把旧 PR #148 当当前基线 | 文档/总控线路 |

## 11. 文档和历史基线风险

以下现行文档仍引用旧基线 `1999bb2cc9f5fb4a80a7e64a5d338f92f4603ca8`，与本次审计 SHA 不一致：

- `docs/development/V2-Takeover-Gaps.md:5`
- `docs/development/V1-V2-Feature-Mapping.md:7,58`
- `docs/development/V1-Retirement-Roadmap.md:7`
- `docs/development/V1-Data-Preservation-Plan.md:5`

这不是代码缺陷证据，但会使 b10de/d5e19 等最新轨旁光衰接管提交在文档中不可见，容易重复研发或误判 P0 状态。GitHub 当前唯一可见的相关开放 PR 是 #148：
`https://github.com/wxj183589/NetConsole/pull/148`，其 base/head 仍是旧基线，不能直接当作本轮最新主线文档结果。

## 12. 本轮结论分类

### 已确认问题

- FIT-AP 顶层设备 kind 与 AC 子资源产品要求冲突。
- V1 生产历史导入没有实现；现有脚本是只读计划/转换和 TEST-only Quick Ping。
- legacy service/router/default Electron entry 仍存在，V1 代码不能立即删除。
- Electron private child cancellation 的 `unconfirmed` 定向测试失败。
- 现行接管文档引用的基线已落后于当前 SHA。

### 潜在风险

- `fit_ap_ac` 启动时无界 `fetchall()` 的规模风险。
- Windows 正式包产品身份和默认入口可能仍显示/进入 V1。
- 大表、Raw、大批量、SQLite lock、长稳和异常恢复风险缺少运行证据。

### 尚待本地验证

- 两个 ROG 本地数据根的实际 schema、数据量、UUID/整数映射、Raw provenance 和导入可行性。
- AC 主备地址、FIT-AP 更换 AC、退役 AC 后历史追溯。
- 真实设备的交换机/LLDP、轨旁 AP 光衰、Syslog、MR/车辆质量、Heartbeat 长稳。
- Windows 安装升级、72 小时无人值守、磁盘/锁/崩溃恢复。

### 已由主线解决或不应重复开发

- V2 product IPC/route allowlist、四库 catalog、统一有限 Scheduler、AC 页面 FIT-AP 子资源、多个 Raw/History route、Quick Ping Raw/checkpoint、轨旁 AP parent/child optical route 已有生产代码。
- 本报告不建议另起采集引擎、重复实现 History UI、引入 Rust/PyO3/Rattle 生产依赖或修改测试断言来掩盖失败。

### 退役门槛

在 FIT-AP 模型、V1 历史导入/保全、MR/车辆质量、取消恢复、Windows 默认入口和真实现场/长稳证据闭合前，V1 只能进入“受控保留/只读参考”阶段，不能安全退出生产。

