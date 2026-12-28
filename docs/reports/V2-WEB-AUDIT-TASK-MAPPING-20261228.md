# NetConsole V2 第二轮四项问题调查与 ROG 任务映射

## 1. 交接状态与审计基准

| 项目 | 结果 |
| --- | --- |
| 独立审计分支 | `codex-web/independent-code-review-20261228` |
| 已提交报告 | `docs/reports/V2-WEB-INDEPENDENT-CODE-REVIEW-20261228.md` |
| 已推送提交 | `79f7ef652b512e95f1eb68d53c903c2d7c7955dd` |
| 远端分支 | `origin/codex-web/independent-code-review-20261228` |
| 本轮源码基线 | `origin/nc-v2@950fd10a412bfb40a2762b61adfd2e9ed48d12db` |
| 首轮报告基线 | `b10de519a5967f8f0da469bc4b710ca11ceb8fd1` |
| 本轮工作树 | `/workspace/NetConsole-Audit-Latest`，只读 detached 检查树 |
| 本轮代码修改 | 无；仅新增本任务映射报告 |
| ROG 本地数据 | 未访问、未读取、未验证、未导入 |

`nc-v2` 在首轮之后已经从 `b10de519a` 推进到 `950fd10a4`。本报告的源码路径和测试证据以最新 SHA 为准；已推送的独立审计分支仍然只包含审计文档，不包含 `nc-v2` 的合并内容。

## 2. 结论先行

本轮没有发现需要重复实现的 V2 业务页面，发现的是四个边界问题：

1. FIT-AP 顶层创建不是静态 schema 的假设，而是 Electron V2 catalog 的 POST/PUT、V1 CSV 适配器和批量导入共同允许的真实写入路径。它与“AC 下无线资源”的产品模型冲突。
2. V1 四库历史导入仍没有生产能力。当前可写的只是普通设备元数据导入和 TEST-only Quick Ping 历史导入；Static 转换与历史导入计划明确禁止生产四库写入。
3. Electron `unconfirmed` 失败点已经定位到 `ac-resource-batch-start` 私有事件协议：内层函数接受 `unconfirmed`，外层 stdout 状态白名单不接受；超时后返回裸字符串，造成 `batchId` 和 fence 丢失。
4. 正式 V2 Windows 产品包使用独立 product launcher，不直接进入 legacy router；但通用 Electron 默认无参数仍进入 legacy，通用 FastAPI `create_app` 仍实例化 legacy service 并注册大量旧 router。V2 还保留少量必要的 V1 数据/协议解析依赖，二者必须区分。

## 3. 问题一：FIT-AP 顶层 `devices.kind` 创建路径及影响范围

### 3.1 已确认的实际创建调用链

#### 普通设备 POST/PUT

```text
Renderer 设备管理器
  -> POST/PUT /api/v2/integer/catalog/devices
  -> v2_persistent_catalog.create_device/update_device
  -> write_scope(..., metadata=True)
  -> site.create_managed_device / site.save_device
  -> v2_integer_foundation.save_device
  -> INSERT devices(kind='fit_ap') / UPDATE devices.kind
```

证据：

- `src/netconsole/backend/v2_persistent_catalog.py:2430-2445` 的 `create_device` 接受 native V2 `name/kind/org_id/primary_address/backup_address`，并调用 `site.create_managed_device` 或 `site.save_device`。
- `src/netconsole/backend/v2_persistent_catalog.py:2609-2665` 的 `update_device` 将 payload 的 `kind` 继续传入 `site.save_device`。
- `src/netconsole/repositories/v2_integer_foundation.py:1708-1741` 的 `save_device` 明确允许 `{"switch", "ac", "fit_ap", "mr", "other"}`，随后直接插入 `devices`。
- Static schema `src/netconsole/repositories/v2_integer_foundation.py:878-902` 仍将 `fit_ap` 列为合法顶层 `devices.kind`，并另外创建 `fit_ap_ac(fit_ap_id, ac_id)` 关系。

#### V1 CSV/工作簿批量导入

```text
Renderer 上传 .csv/.xlsx
  -> POST /api/v2/integer/catalog/devices/batch-create/workbook
  -> read_v1_device_csv / read_device_workbook
  -> POST /api/v2/integer/catalog/devices/batch-create/preview
  -> preview_device_import / create_device_import
  -> _KIND['FIT-AP'] = 'fit_ap'
  -> site.save_device / create device import rows
```

证据：

- `src/netconsole/backend/v2_persistent_catalog.py:2473-2510` 对 `.csv` 调用 `read_v1_device_csv`，并把结果交给后续 V2 device import contract。
- `src/netconsole/backend/v2_persistent_catalog.py:2525-2534` 的 preview/commit route 调用 `preview_device_import` 和 `create_device_import`。
- `src/netconsole/repositories/v2_persistent_device_import.py:17-29` 的 `_KIND` 明确把 `FIT-AP`、`fit_ap` 映射为 `fit_ap`。
- `src/netconsole/services/v2_v1_device_csv_adapter.py:1-29` 还将 `FIT-AP`、`FAT-AP`、`Cloud-AP` 映射为 `fit_ap`。这是设备档案导入，不是历史数据导入，但它确实可以制造顶层 FIT-AP。

#### AC 关联不是创建约束

`src/netconsole/backend/v2_persistent_catalog.py:2550+` 的 `add_fit_ap_controller` 调用 `register_fit_ap_controller`，最终写入 `fit_ap_ac`。关联要求 AP 已经是 `kind='fit_ap'`、AC 已经是 `kind='ac'`；它是创建之后的第二步，而不是让 FIT-AP 只能从 AC 子资源产生的唯一入口。

### 3.2 影响范围

| 影响区域 | 代码证据 | 影响 |
| --- | --- | --- |
| Schema/身份 | `v2_integer_foundation.py:878-902` | FIT-AP 拥有独立整数 `device_id`，同时另有 AC 关系，形成双重建模入口 |
| 创建/编辑 | `v2_persistent_catalog.py:2430-2445,2609-2665`；`v2_integer_foundation.py:1719-1760` | 直接 POST/PUT 可创建或编辑顶层 `fit_ap`；已有关系时只禁止改 kind，不禁止初始独立创建 |
| CSV/工作簿 | `v2_persistent_device_import.py:17-29`；`v2_v1_device_csv_adapter.py:21-29` | V1 设备档案可以继续产生独立 FIT-AP |
| 设备管理 UI | `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue:333-362,934-935` | 编辑器显式提供 `fit_ap` 选项；`:898-911` 又把它显示为有 controller 的子资源 |
| AC 资源 UI | `apps/desktop_renderer/src/views/ac-management/AcManagementView.vue`、`src/api/v2FitApResources.ts` | 这部分已经是正确的 AC→FIT-AP 子资源视图，但不能阻止另一条顶层写入链 |
| 设备列表/档案导出 | `v2_persistent_catalog.py:180-342` | list/search/archive export 把 `fit_ap` 当一等 device kind 过滤和导出 |
| 设备详情 | `v2_persistent_catalog.py` 的 device detail route | AC 详情和 FIT-AP 详情都沿用独立 device identity；历史上容易出现孤立 AP 或双重入口 |
| 光衰采集 | `v2_product_runtime_optical.py:48,305,704,948`；`v2_persistent_fit_ap_optical.py:133-137` | native optical owner 需要 `kind='fit_ap'`，所以不能简单删除 kind；应改成 AC-scoped 资源身份/兼容读模型 |
| 轨旁工程 | `v2_persistent_rail_placement.py:29,64,74,159` | 轨旁 placement 也按独立 `fit_ap` 行查询和计数；需要明确轨旁 AP 与 AC 下 FIT-AP 的边界 |
| History location/segment | `v2_history_location_devices.py:48,124`、`v2_integer_foundation.py:1467` | 位置/区段关系同样依赖独立 FIT-AP 行 |
| 批量组织/退役 | `v2_persistent_device_batch.py:1-150` | batch move/retire 将 FIT-AP 作为普通 device target；退役 AC 时还要求显式处理当前 AP 依赖 |
| 测试契约 | `tests/test_v2_persistent_catalog.py:757-783,2192-2262`、`apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.test.ts:807,891-912` | 测试在主动创建 synthetic FIT-AP，当前没有“普通设备创建必须拒绝 FIT-AP”的门禁 |

### 3.3 判断

这是一个已确认的 P0 产品模型冲突，不是“代码可能存在旧字段”。V2 已有 AC 页面、AC/FIT-AP resource owner、光衰 Current/History/Raw 和导出能力；缺口是所有写入口没有收口到 AC 资源模型。

不能直接把 `fit_ap` 从 SQLite CHECK 删除：当前光衰、轨旁工程、History location、关联和历史数据都用整数 FIT-AP ID。安全方向是：

1. 新建/导入路径禁止普通 device API 产生新的顶层 FIT-AP。
2. 既有 FIT-AP 整数行先保留为历史兼容读模型，做孤立/重复/多 AC 关联清单。
3. FIT-AP 新建、发现、换 AC、AC 退役和批量导入只能从 AC-scoped resource/assignment 入口发生。
4. 逐步把 optical/History/rail placement 的 domain contract 从“可任意 device kind”收敛为“AC resource identity + historical FIT-AP ID”，但保留旧 ID 回放能力。

### 3.4 建议修复任务

**任务 FIT-AP-01：收口写入口**

- 文件：`src/netconsole/backend/v2_persistent_catalog.py`、`src/netconsole/repositories/v2_integer_foundation.py`、`src/netconsole/repositories/v2_persistent_device_import.py`、`src/netconsole/services/v2_v1_device_csv_adapter.py`。
- 修改：普通 POST/PUT/CSV import 不能创建新的 `fit_ap`；AC 资源入口负责发现/关联；历史旧行只读或要求显式 reconciliation。
- Renderer：`apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue` 移除新建/编辑顶层 FIT-AP 选择；历史 FIT-AP 只显示关联 AC 入口。
- 验收：普通创建/导入返回明确拒绝；AC 子资源发现可创建；换 AC 后旧 History 仍按旧关系可回看；退役 AC 不删除 AP 历史；导出没有重复主体。

## 4. 问题二：V1 四库历史数据导入缺少的生产能力

### 4.1 当前能力边界

| 当前代码 | 实际能力 | 不是的能力 |
| --- | --- | --- |
| `scripts/storage/build_v1_v2_history_import_plan.py` | 只读 inventory/四库身份预检/生成计划 | 不写 Static、Dynamic、Tasks、History，不迁移记录 |
| `scripts/storage/convert_v1_device_static.py` | 只读 V1 `devices.db`，生成 schema-3 Static JSON；可选严格 FIT-AP 静态关联 | 不创建目标 DB，不导入 Current/History/Tasks/Raw，不恢复业务状态 |
| `src/netconsole/services/v2_v1_device_csv_adapter.py` | 将 V1 CSV 设备档案转成 V2 设备 import 表 | 只导入设备元数据，不导入历史事实、任务、Raw 或四库映射 |
| `scripts/storage/import_v1_quick_ping_history.py` | 仅 `RuntimeMode.TEST`、隔离 `_runs` History DB、可重复导入 Quick Ping | 不是生产历史导入，也不覆盖其他业务域 |
| `src/netconsole/application/rail_transit/v2_imported_quick_ping_history.py` | additive `IMPORTED_V1` Quick Ping tables、import id 和 readback | 不把 V1 全量历史转换成正式 V2 Current/History 业务事实 |
| V2 运行时 history routes | 读取已经存在的 V2/TEST History | 不等于 V1 schema migration 或 V1 Raw relocation |

证据：

- `build_v1_v2_history_import_plan.py` 顶部 docstring 明确“read-only plan”；`V2_DATABASES` 仅列出 `static.sqlite3`、`dynamic.sqlite3`、`tasks.sqlite3`、`history.sqlite3`；`UNPROVEN_IDENTITY_FIELDS` 包含 device/task/fact identity、Raw provenance、timezone；生成结果中 `business_database_writes=False`、`history_import_enabled=False`。
- `scripts/storage/README.md` 明确 V1 batch import suspended；静态转换不写目标库，端口/车辆/历史/业务状态不在转换范围。
- `import_v1_quick_ping_history.py` 的函数 docstring 是“Write only to one pre-created TEST History database”，并要求 `RuntimeMode.TEST` 和 Workspace `_runs`；成功状态只有隔离导入的 `IMPORTED`/`ALREADY_IMPORTED`。
- `src/netconsole/backend/v2_persistent_catalog.py:2405-2422` 的 imported Quick Ping route 只是读取已导入表，不负责生产导入。

### 4.2 缺少的生产能力

1. **全域 V1 schema reader**：没有覆盖 V1 AC/FIT-AP、交换机/LLDP、轨旁 AP、Syslog、Heartbeat、MR、车辆质量、任务中心、导出/回放等历史表和外部 Raw 文件的统一只读读取器。
2. **持久 identity registry**：计划只列出 V1 UUID→V2 integer ID、task→task、history row→fact 的未证明字段，没有生产持久映射表、冲突记录和审计收据。
3. **四库写入编排**：没有把 Static/Dynamic/Tasks/History 以及 Raw provenance 放进可恢复的阶段提交；不能证明跨库失败时不会留下半套事实。
4. **Raw provenance/搬运**：没有生产级 Raw 文件复制/固定身份/哈希/来源路径/解析版本/时间区间记录；复制文件不等于 V2 Raw 可读。
5. **Current/Facts/History 投影规则**：没有全域规则把 V1 旧状态转换成 Raw、Facts、Current、History，尤其是失败、未知、过期、无角色数据不能覆盖有效 Current。
6. **任务和生命周期转换**：没有通用 V1 task/run→V2 Tasks 映射、取消/失败/未确认语义和重启恢复策略；Quick Ping 的 TEST 表不能代表所有 owner。
7. **时间语义**：`historical_timestamp_timezone` 未证明；没有生产级 UTC 转换、原始文本保留和时区冲突报告。
8. **幂等与断点恢复**：Quick Ping 有独立 import id，但没有全域导入批次、分域 checkpoint、断点重试、rollback 和“源文件变更即停止”的生产流程。
9. **容量与锁控制**：没有真实大数据量的分批、事务、锁等待、内存、磁盘和恢复基线；不能直接把只读脚本扩大为生产导入。
10. **产品授权和回滚**：没有把迁移授权、目标局点、V1 只读保护、V2 备份和人工确认组合成生产操作门禁。

### 4.3 建议修复任务

**任务 IMPORT-01：只读盘点与映射设计**

- 文件：`scripts/storage/inventory_v1_v2_history.py`、`build_v1_v2_history_import_plan.py`、新建的导入设计说明。
- 输出：按领域列出 V1 schema、数据量、Raw 文件、时间/时区、identity、缺证和映射状态；不写两个真实数据根。
- 验收：同一源 hash 重复生成相同 inventory；源变更时拒绝继续；缺证不会被默认推断。

**任务 IMPORT-02：TEST-only 四库导入骨架**

- 范围：只允许 `test_data/.../_runs`，保留现有 `import_v1_quick_ping_history.py` 的源只读/目标隔离原则。
- 实现目标：导入批次、identity registry、Raw provenance、分域 checkpoint、事务/rollback、`quick_check`、`foreign_key_check`、业务计数和重复执行结果。
- 验收：两次执行无重复；中途失败可恢复；源 V1 从不写入；缺少 Raw/时区/角色时保持 unresolved，不生成假 Current。

**任务 IMPORT-03：真实数据副本验收**

- 仅由 ROG 在 `D:\NetConsoleData-dev` 和 `D:\NetConsoleData-dev-v2` 的受控副本执行；本节点不访问这两个目录。
- 必测：inventory hash、Static UUID→integer 映射、AC/FIT-AP 关联、四库 identity、Raw hash/provenance、UTC、Quick Ping 幂等、失败恢复、磁盘/锁/大数据量。
- 通过标准：所有未证明字段都有证据或明确 unresolved 清单；不能以“脚本运行结束”代替业务一致性验收。

## 5. 问题三：Electron `unconfirmed` 取消/批量状态失败的具体调用链

### 5.1 失败路径

本轮当前 SHA 定向复现：

```text
owned.startAcResourceBatch(targets)
  -> runtimePrivateAction(..., 'ac-resource-batch-start', 15000, validator)
  -> child.stdout 'ac-resource-batch-start'
  -> outer event status allowlist
  -> settleAction / timeout
  -> persistent-catalog-entry IPC handler
```

关键代码：

- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs:917-926` 的 `startAcResourceBatch` 内层 validator 已经接受 `msg.status === 'unconfirmed'`，并希望返回 `{status:'unconfirmed', batchId: requestId}`。
- 但 `apps/desktop_electron/scripts/persistent-catalog-launch.mjs:1376-1384` 的通用 stdout 解析器，对 `ac-resource-batch-start` 使用默认状态集合 `[accepted, exists, failed]`，没有把 `unconfirmed` 放入协议白名单。
- 收到合法 fixture 的 `unconfirmed` 时，外层分支不调用 `settleAction`，而是设置 `protocolFailure=true`。随后 15 秒 `runtimePrivateAction` timeout 以裸字符串 `'unconfirmed'` 结算；`startAcResourceBatch` 只包装 `accepted`/内层响应，不保证把 timeout 字符串转成对象。
- `apps/desktop_electron/src/main/persistent-catalog-entry.ts:1226-1253` 只有在 `typeof result !== 'string'` 时才设置 `acResourceBatchFenced=true` 并启动 `monitorAcResourceBatchFence(result.batchId)`。裸字符串路径没有 `batchId`，也不会启动精确 status monitor，最后只返回 `{status:'unconfirmed'}`。

### 5.2 测试证据

当前 `origin/nc-v2@950fd10a4` 执行：

```text
node --test --test-name-pattern "actual private child runtime finite prepare" \
  scripts/persistent-catalog-launch.test.mjs
```

结果：

```text
1 test，0 pass，1 fail
actual private child runtime finite prepare, credentials, numeric Tasks/Raw readback and cancel
断言位置：apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs:1185
期望：uncertainAcResourceBatch.status === 'unconfirmed'
实际：uncertainAcResourceBatch.status === undefined
```

fixture 在 `persistent-catalog-launch.test.mjs:1060-1067` 明确对第二次 AC resource batch 返回 `status:'unconfirmed'`，所以不是随机设备或本地网络失败，而是私有 child 协议状态处理的自动化回归。

### 5.3 风险判断

这不是简单的测试类型错误：当真实 child 的批量启动 ACK 超时或连接异常时，Main 可能拿到没有 `batchId` 的 `unconfirmed`，从而不建立 `acResourceBatchFenced`，不能继续通过准确的 batch status 观察来释放或保留资源。它可能导致 UI 只看到未确认，却没有可恢复的精确批次身份；也可能让后续文件/采集操作的 fence 语义不一致。

当前失败与首轮报告中的 `node --test` 结果一致；首轮之后 `nc-v2` 的 6 个提交没有修改 `persistent-catalog-launch.mjs`，因此问题仍在最新 SHA。

### 5.4 建议修复任务

**任务 ELECTRON-01：统一 private action 结果封装**

- 文件：`apps/desktop_electron/scripts/persistent-catalog-launch.mjs`、`apps/desktop_electron/src/main/persistent-catalog-entry.ts`。
- 修改：外层 parser 对 `ac-resource-batch-start` 接受 `unconfirmed`；所有 batch start 的 timeout/error 都返回带当前 `requestId` 的结构化 `{status:'unconfirmed', batchId}`，禁止裸字符串进入批量 IPC。
- 约束：不能自动重发不确定的写/启动请求；只能携带原 requestId 做 status/stop/recover 观察。
- 验收：测试通过；`batchId` 始终可追溯；`acResourceBatchFenced` 在 accepted/unconfirmed 两条路径都建立；status terminal 后才能解除 fence；重复 stop/recover 幂等；child 最终关闭前不会伪造成功。

**任务 ELECTRON-02：补齐其他 batch start 状态契约审计**

- 同样核对 `startOpticalBatch`、`startConfigBatch`、`startMeshCycle` 的 outer allowlist、timeout 类型和 IPC return type，避免只修 AC resource 后留下同构缺陷。

## 6. 问题四：Legacy service/router/default Electron entry 的真实运行依赖

### 6.1 正式 V2 Windows 产品的实际链路

正式 V2 product build 不是把 legacy `entry.ts` 打包后靠参数切换，而是生成独立 launcher：

- `apps/desktop_electron/scripts/build.mjs:110-128` 生成的 product `dist/main/index.cjs` 直接执行 `startSelectedV2Product()`，并写入独立 package name `netconsole-v2-product`。
- `apps/desktop_electron/scripts/build.mjs:128-140` 使用 `appId='com.loveok.netconsole.v2'`、`productName='NetConsole V2'`、`executableName='NetConsoleV2'`。
- `apps/desktop_electron/src/main/v2-product-entry.ts:1-8` 进入 `startSelectedPersistentCatalog(..., 'product')`。
- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs:320-330` 对 product child 使用固定 `netconsole.backend.v2_persistent_product_child` 或打包参数 `--v2-product-child`。
- `src/netconsole/backend/v2_persistent_product_child.py:54-78` 检查固定 Windows invocation、`desktop-packaged`、非 TEST storage，并调用 `serve_from_parent`。
- `src/netconsole/backend/v2_persistent_catalog_child.py:1014-1016,1533-1535` 的 product child 最终调用的是 `open_v2_persistent_catalog`，不是通用 `backend.api.main.create_app`。

**结论**：在正式 V2 product artifact 的主路径上，没有证据表明 `api_router` 或 `LegacyMeshV1ApplicationService` 被直接挂入 product child。首轮报告中“通用应用组合仍保留 legacy”不能误写成“正式 V2 child 一定走 legacy router”。

### 6.2 仍然存在的真实 Legacy 运行链

通用 Electron/Backend 路径仍然是 legacy-first：

```text
apps/desktop_electron/src/main/entry.ts
  -> dispatchCatalogDesktopEntry(argv, app.isPackaged, ...)
  -> no V2 flag => legacy()
  -> require('./index')
  -> generic backend/app composition
```

证据：

- `apps/desktop_electron/src/main/entry.ts:4-16` 默认分支 `legacy: () => { require('./index') }`。
- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs:14-32`：无 `--v2-product`/`--v2-persistent-catalog` 时返回 `legacy`；在 packaged generic entry 中 V2 flag 还会被 block。
- `apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs:29-50` 明确测试无参数进入 legacy、精确 dev `--v2-product` 才进入 product。
- `apps/desktop_electron/package.json:8,18-31` 的通用 `main` 是 `dist/main/index.cjs`，`start` 使用 `electron .`；只有 `dev:v2-product` 明确追加 `--v2-product`，V2 package 则走独立 build 脚本。

通用 FastAPI `create_app` 仍有 legacy service/router 依赖：

- `src/netconsole/backend/api/main.py:139-140` 导入 `LegacyMeshV1ApplicationService`，`:1534` 无条件实例化 `app.state.legacy_mesh_v1_application_service`。
- `src/netconsole/backend/api/main.py:1900-1907` 无条件 include `api_router`/`ws_router`，再按条件挂 V2 repository router。
- `src/netconsole/backend/api/router.py:5-155` 注册 AC、设备、任务、在线 MR、轨旁 AP、车辆、Ground unattended、Mesh analysis、文件、终端等完整通用 router 集合。
- `src/netconsole/backend/api/mesh_analysis_router.py:688-765` 的 `/legacy-v1/summary`、`/legacy-v1/sessions`、`/legacy-v1/sessions/{session_ref}/replay` 直接调用该 service。

这表示：

- V1 代码在通用默认运行/兼容 API 中仍是实际运行依赖，不能直接删除。
- 这不等同于正式 V2 product child 走这条 router；正式 product child 是另一条 `open_v2_persistent_catalog` 链。
- 默认开发命令和通用包如果没有显式选择 V2，仍可能启动 legacy，这是 Windows/开发交付门禁问题。

### 6.3 V2 必须保留的 V1 数据/协议依赖

以下不是应立即删除的 V1 业务 runtime，而是 V2 为历史/协议兼容保留的窄依赖：

- `src/netconsole/services/v2_v1_device_csv_adapter.py`：V1 设备 CSV → V2 设备 metadata contract；应在 FIT-AP 模型修复后继续保留或改为 AC-scoped adapter。
- `src/netconsole/backend/v2_product_runtime_syslog_history.py:9-10,458-474`：读取 `v2_legacy_wmesh_history` 的旧 WMESH 历史段和 control approval；这是历史数据/Raw 解析边界，不能等同于恢复 V1 采集引擎。
- `src/netconsole/backend/v2_persistent_history_index.py:387`：使用 legacy WMESH origin 进行历史索引分类。

处理原则是“保留协议、解析规则、历史格式和转换证据；退役旧 service/runtime 入口”，而不是删除所有名字带 `legacy` 的文件。

### 6.4 建议修复任务

**任务 LEGACY-01：明确三种运行表面**

- 范围：通用 `entry.ts`、正式 V2 product launcher、`backend.api.main.create_app`。
- 产出：启动矩阵明确默认命令、V2 dev 命令、正式 Windows 包、TEST runtime 各自的 entry、backend child、data root、router surface。
- 验收：正式 V2 包不加载通用 legacy router；通用 legacy 只能显式进入；V2 data root 不能被 legacy entry 接管；product identity 不再显示 V1。

**任务 LEGACY-02：逐路由退役而非直接删文件**

- 先用调用/日志/route inventory 证明哪些旧 router 仍被使用；对已由 V2 替代的路径增加 disabled/read-only gate；对未替代的历史回放/协议解析保留只读能力。
- `LegacyMeshV1ApplicationService` 只有在 `/legacy-v1/*` 和所有调用方有 V2 替代/历史导出证据后才可移除。

**任务 LEGACY-03：隔离必要历史解析依赖**

- 将 WMESH/V1 CSV 等保留逻辑标记为 `historical adapter`/`conversion parser`，不允许作为 V2 采集 Owner、Scheduler 或 Current producer 使用。
- 验收：V2 采集调用链不进入 V1 service；历史回放/转换仍能读取原格式并保留来源标记。

## 7. 审计问题到 ROG 研发任务映射

| 审计问题 | 优先级 | 负责方向 | 具体文件 | 完成定义 |
| --- | --- | --- | --- | --- |
| FIT-AP 顶层创建与产品模型冲突 | P0 | AC/设备模型 | `v2_persistent_catalog.py`、`v2_integer_foundation.py`、device import、`V2IntegerDeviceManagementView.vue` | 新建/导入不再产生孤立顶层 FIT-AP；AC 子资源、历史 ID、换 AC、退役和导出闭环 |
| V1 四库历史生产导入缺失 | P0 | 数据保全/迁移 | `scripts/storage/*`、四库 repository/Raw provenance | TEST-only 先完成幂等/恢复/四库一致；真实副本验证通过后再讨论生产开关 |
| AC resource batch `unconfirmed` 丢 batchId/fence | P0 | Electron/采集 | `persistent-catalog-launch.mjs`、`persistent-catalog-entry.ts`、launcher test | `unconfirmed` 是结构化结果，精确 batch status/stop/recover 可继续，不能自动重发 |
| 通用默认入口仍 legacy | P1/P0 交付门禁 | Electron/发布 | `entry.ts`、`persistent-catalog-launch.mjs`、`build.mjs`、`package.json` | 正式 V2 包独立启动；默认命令/开发文档不再误导进入 V1 |
| Legacy router/service 尚未退役 | P1（退役阻断） | Backend/兼容 | `api/main.py`、`api/router.py`、`mesh_analysis_router.py` | 已替代路由关闭或只读；未替代历史解析保留；无调用方后再删 service |
| 运行证据不足 | P0 验收门槛 | QA/发布 | Electron/Windows/真实数据副本 | 取消恢复、四库导入、FIT-AP 换 AC、72h/磁盘/DB lock/安装升级均有 PASS/FAIL 记录 |

## 8. 本轮验证与限制

- 当前 `nc-v2` baseline 已核对为 `950fd10a412bfb40a2762b61adfd2e9ed48d12db`。
- `node --test --test-name-pattern "actual private child runtime finite prepare" scripts/persistent-catalog-launch.test.mjs`：1 test，0 pass，1 fail；失败证据为 `unconfirmed` 结果对象缺失。
- Python 环境无 `pytest` 模块，因此未运行 Python pytest；不能把环境缺失写成产品 FAIL。
- 本轮没有访问 ROG 本地 `D:\NetConsoleData-dev` 或 `D:\NetConsoleData-dev-v2`，没有声称真实数据导入、schema、数据量或 Raw provenance 已验证。
- 没有修改生产代码、测试断言、scripts 实现或 ROG 工作树；本轮仅新增本报告。

## 9. 最终判断

V2 正式 product child 已经和通用 legacy router 形成技术隔离，但仓库默认入口、通用后端组合和部分兼容 API 仍保留 V1 运行依赖。FIT-AP 模型和 `unconfirmed` batch contract 是当前最直接的代码级阻断；V1 四库导入和真实 Windows/数据验证是 V1 退役阻断。ROG 不需要重新研发已经存在的 V2 AC/FIT-AP、History、Owner/Scheduler 页面和服务，应优先完成上述四条边界任务及其验收证据。

