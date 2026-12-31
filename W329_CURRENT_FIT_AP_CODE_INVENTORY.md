# W329｜当前 FIT-AP 代码与消费者清单

## 1. 基线与扫描口径

- 仓库：`wxj183589/NetConsole`
- 分支：`nc-v2`
- 审计 HEAD：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 审计分支：`cw/w329-fit-ap-separation-audit`
- 工作区状态：审计开始时 clean；本轮只新增报告文件。
- `origin/nc-v2` 在审计期间未发生变化。

扫描结果（用于定位，不是质量分数）：

| 搜索对象 | 命中文件数（`src/netconsole`、Renderer、tests 范围） |
| --- | ---: |
| `fit_ap` | 609 |
| `fit_ap_id` | 153 |
| `fit_ap_ac` | 69 |
| `kind.*fit_ap` | 129 |
| `ap_uuid` | 157 |
| `ac_device_uuid` | 96 |

数量不能替代调用链判断；以下按真实数据层和入口分组。

## 2. 实体与 Schema 层

### 2.1 V2 integer Static

文件：`src/netconsole/repositories/v2_integer_foundation.py`

| 位置 | 当前实现 | 影响 |
| --- | --- | --- |
| `1375-1381` | `devices.device_id` 是所有设备和 AC/AP 的主键；`kind` 允许 `switch/ac/fit_ap/mr/other` | FIT-AP 不是独立实体主表。 |
| `1394-1398` | `fit_ap_ac(fit_ap_id REFERENCES devices, ac_id REFERENCES devices)` | AP 与 AC 关系存在，但 AP FK 仍指普通设备表。 |
| `124-158` | `fit_ap_point_metadata.fit_ap_id` | 位置附表依赖 `devices.device_id` 语义。 |
| `1139-1166` | `fit_ap_optical_current` / assignment periods | 当前光衰以整数 AP ID 保存，但没有 AP 主表 FK。 |
| `1228-1253` | `fit_ap_resource_current` / `fit_ap_resource_facts` | 资源快照以 AC ID 保存；单个 AP 对象来自 payload/下游关联，不是独立 FK。 |
| `1407-1410` | `fit_ap_segments` | 轨旁位置附表以普通 `devices.device_id` 为 AP ID。 |
| `1475-1485`、`320-339` | `tasks`、`collection_admissions`、`collection_history_index` | 共享任务/历史入口有 `device_id`，但没有 FIT-AP 类型列。 |

### 2.2 V2 integer 写入口

| 文件/位置 | 直接行为 | 结论 |
| --- | --- | --- |
| `v2_integer_foundation.py:2527-2533` | `register_device(name, kind=...)` 直接 INSERT `devices` | 通用写入口可创建 `fit_ap`。 |
| `v2_integer_foundation.py:2557-2573` | `save_device()` 的 allow-list 包含 `fit_ap` | 普通设备写模型没有排除 FIT-AP。 |
| `v2_integer_foundation.py:2739-2756` | `enroll_fit_ap()` 校验 `devices.kind='fit_ap'`，再写 `fit_ap_ac` | 现有 AC 无线关联依赖混合模型。 |
| `v2_persistent_fit_ap_discovery.py:156-191` | 发现 AP 时用 `save_device(...kind='fit_ap')`/`fit_ap_ac`/地址/metadata | AC 盘点写入普通设备表。 |
| `v2_persistent_fit_ap_assignment.py:53-68` | 通过 `devices` 查询 AP/AC 的 name/kind/org/retired | 分表后必须改为 AP 表 + AC 表联合校验。 |

### 2.3 旧/兼容 AC-FIT-AP 数据层

文件：`src/netconsole/core/database.py` 及 `src/netconsole/core/storage/*`。

| 对象 | 当前键 | 主要位置 | 说明 |
| --- | --- | --- | --- |
| `ac_fit_ap_resources` | `ac_device_uuid`, `ap_uuid` | `core/database.py` 的 AC/FIT-AP schema | AC 作用域资源表，保存 APID/MAC/serial/IP 等观测属性。 |
| `ac_fit_ap_optical` | `ac_device_uuid`, `ap_uuid` | `1378-1443` | 光衰/LLDP/原始路径字段混合在旧数据库模型中。 |
| `ac_fit_ap_optical_history` | `ac_device_uuid`, `ap_uuid` | `1703-1757` | 历史仍以 UUID 键。 |
| `ac_fit_ap_lldp_history` | `ac_device_uuid`, `ap_uuid` | `1760-1786` | LLDP 历史仍以 UUID 键。 |
| `fit_ap_lldp_current/history` | `ac_device_uuid`, `ap_uuid` | `1796-1871` | bounded current/history 以 `(AC UUID, AP UUID)` 为主键/索引。 |
| `optical_current/history` | `site_id`, `ap_identity`, `ap_uuid` | `1882-1951` | 轨旁光衰层使用 `ap_identity` 与可选 UUID。 |
| `ap_entities` | `ap_uuid` UNIQUE | `2197-2247` | 旧实体表，包含 AC UUID、APID、MAC、serial、IP 和状态。 |
| `fit_ap_resource_recent` | `ac_device_uuid`, `ap_uuid` | `1630-1643` | retention/current 兼容层。 |
| `radio_current/history` | `site_id`, `ap_identity`, `radio_id` | `core/storage/radio_retention.py` | Radio 历史并未引用 V2 integer `fit_ap_id`。 |

这些对象不能被误判为 `fit_ap_devices` 的已实现版本：它们不是当前 V2 fresh Static 的独立 AP 实体，且使用另一套 UUID/identity key 体系。

## 3. Product API / Service 消费者

### 3.1 V2 integer Catalog

文件：`src/netconsole/backend/v2_persistent_catalog.py`、`src/netconsole/repositories/v2_integer_catalog.py`。

| 入口 | 调用关系 | 分表影响 |
| --- | --- | --- |
| `/api/v2/integer/catalog/devices`（`213-245`） | `kind` allow-list 含 `fit_ap` → `catalog.list_devices/list_inventory_devices` | 普通设备目录必须禁止 `fit_ap`，另建/改为 AC wireless AP inventory。 |
| `/api/v2/integer/catalog/device-archive/export`（`262-350`） | archive filter 与导出字典含 `fit_ap` | 普通设备归档需排除 AP；AP 导出另走 AC wireless。 |
| `/api/v2/integer/catalog/fit-ap-inventory/export`（`352-379`） | 通过 `ac_id`、AP IDs 导出 | 可保留为 AP 专用入口，但底层读取必须改到 `fit_ap_devices`。 |
| `/api/v2/integer/catalog/devices/{device_id}`（`484-523`） | 设备详情 `inventory=true` 内嵌 `fit_aps` | AC 详情可以继续展示 AP，但 AP identity 不能再是 `devices.device_id`。 |
| `.../fit-ap-controller-history`（`452-482`） | URL 仍名为 `devices/{device_id}`，内部调用 `read_fit_ap_controller_history` | 应改为明确的 AP 资源 URL/typed target，或明确声明该 ID 是 `fit_ap_id`。 |
| `v2_integer_catalog.py:546-606` | SQL `FROM fit_ap_ac JOIN devices`、`fit_ap_segments` | 是分表迁移的核心读路径。 |

### 3.2 AC wireless API

文件：`src/netconsole/backend/api/ac_management_router.py`。

| 路由 | 位置 | 当前用途 |
| --- | --- | --- |
| `GET /api/ac-management/aps` | `133-193` | AP 列表/筛选/分页。 |
| `GET /aps/{ap_id}` | `216-237` | AP 详情，并读取任务与 MESH 链接。 |
| `GET /aps/{ap_id}/history/{history_kind}` | `239-271` | AP 历史。 |
| `GET /aps/{ap_id}/radios`、`/lldp`、`/optical` | `274-310` | AP 子资源与光衰。 |
| `POST /fit-aps/verbose` | `493-507` | AC 侧 AP 详细刷新。 |
| `POST /fit-aps/delete` | `511-529` | AC 侧 AP 删除动作。 |

这些入口已经体现了产品边界；但它们与 V2 integer/AP 表和 `core/database.py` UUID 体系的对应关系尚未统一。

### 3.3 普通设备入口的风险消费者

| 文件/位置 | 证据 | 风险 |
| --- | --- | --- |
| `src/netconsole/backend/api/device_batch_import_export_router.py:15-20` | 导入回执的 `kind` 正则包含 `fit_ap` | 普通设备批量导入协议可以制造 FIT-AP。 |
| `src/netconsole/backend/v2_persistent_catalog.py:221-245` | 通用 Catalog list/filter 接受 `kind=fit_ap` | 普通设备目录与 AP 目录没有 Schema/API 强制分离。 |
| `src/netconsole/repositories/v2_persistent_device_batch.py:27-30,85-159` | 批处理快照允许 `kind='fit_ap'`，retire 逻辑直接查询/处理 `devices` | 迁移前不能让普通设备批处理继续覆盖 AP。 |
| `apps/desktop_renderer/src/composables/useDeviceConsoleTab.ts:49-52` | 通过 `temporary_fit_ap=1` 打开普通 `/console` 目标 | AP 的临时终端是从普通设备控制台借道，需显式保留为受控专用入口或拆出 AP 控制上下文。 |

## 4. Renderer 消费者

### AC wireless 专用消费者

- `apps/desktop_renderer/src/api/acManagement.ts`
- `apps/desktop_renderer/src/api/acWebParity.ts`
- `apps/desktop_renderer/src/api/v2FitApResources.ts`
- `apps/desktop_renderer/src/api/v2FitApOptical.ts`
- `apps/desktop_renderer/src/api/v2FitApControllerHistory.ts`
- `apps/desktop_renderer/src/api/v2AcFitApConnectionHistory.ts`
- `apps/desktop_renderer/src/api/v2AcFitApHistoryEvents.ts`
- `apps/desktop_renderer/src/stores/acManagement.ts`
- `apps/desktop_renderer/src/views/ac-management/AcManagementView.vue`
- `apps/desktop_renderer/src/views/ac-management/AcFitApConnectionHistory.vue`
- `apps/desktop_renderer/src/views/ac-management/AcFitApHistoryEvents.vue`
- `apps/desktop_renderer/src/views/ac-management/AcFitApPointMetadata.vue`
- `apps/desktop_renderer/src/views/devices/V2FitApOpticalPanel.vue`
- `apps/desktop_renderer/src/views/devices/FitApControllerHistory.vue`

### 设备/任务消费者

- `apps/desktop_renderer/src/api/v2IntegerCatalog.ts`
- `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue`
- `apps/desktop_renderer/src/views/devices/DeviceArchiveListView.vue`
- `apps/desktop_renderer/src/task-center/components/TaskDetailDrawer.vue`
- `apps/desktop_renderer/src/task-center/taskDetailPresentation.ts`
- `apps/desktop_renderer/src/composables/useDeviceConsoleTab.ts`
- `apps/desktop_renderer/src/views/console/useConsoleWorkspace.ts`

Renderer 侧已经有“AP 专用页”和“普通设备页”两个体验层，但 API/ID 的实体边界仍由后端混合模型决定；不能以页面是否分组作为数据库边界已完成的证据。

## 5. 测试资产清单

### V2 integer/Product 方向

- `tests/test_v2_product_fit_ap_discovery.py`
  - `test_discovered_ap_registration_is_exact_and_idempotent`
  - DHCP 地址变化、替换、冷恢复、Raw publication 等场景。
- `tests/test_v2_persistent_fit_ap.py`
  - `enrolled_fit_ap` fixture 通过 `site.register_device(... kind='fit_ap')` 建 AP。
  - 目标校验、retired pair、跨 scope、Raw/optical owner 场景。
- `tests/test_v2_persistent_fit_ap_resources.py`
  - Current/History/raw locator、AC 归属切换、失败回滚、AP 详情读回。
- `tests/test_v2_fit_ap_assignment.py`
  - AC 重新关联、assignment period、历史和晚到发布保护。
- `tests/test_v2_catalog_ac_fit_ap_parent_child_adapter.py`
  - task/receipt/evidence/child kind 保护。

### 旧/兼容模型方向

- `tests/test_fit_ap_identity_reconciliation.py`
- `tests/test_fit_ap_global_serial_unique.py`
- `tests/test_fit_ap_resource_export.py`
- `tests/test_ac_management_web_api.py`
- `tests/test_ac_management_query_service.py`

这些测试对当前实现有价值，但多数断言的是 `devices.kind='fit_ap'`、`fit_ap_ac` 或 `ap_uuid/ac_device_uuid`。分表后不能只改 fixture 名称；需要将“普通设备拒绝 AP”作为 Product 级负向断言，并验证四库/Raw typed identity。

## 6. 调用关系分类

| 分类 | 模块 | 实际用途 | 处理建议 |
| --- | --- | --- | --- |
| 当前 V2 正式消费者 | Catalog、integer FIT-AP discovery/optical/resources、AC management API | V2 AP 盘点、光衰、资源、历史和任务 | 迁移到 `fit_ap_devices`，保留业务能力。 |
| 产品边界消费者 | device catalog、device batch import/retire/export、temporary console | 普通设备管理/归档/终端 | 排除 AP；只允许 AC wireless 入口调用 AP 操作。 |
| 旧/兼容消费者 | `core/database.py` AC-FIT-AP schemas、AcRepository、retention | 旧 Web/兼容页面、脱敏/历史消费 | 独立隔离；确认是否为 V2 Product 运行依赖后再迁出。 |
| 历史/解析资产 | H3C parser、fixtures、offline conversion | 协议解析与离线核证 | 保留解析规则，切断旧 Repository/数据库运行依赖。 |

## 7. 本轮不作删除判断

没有证据证明任何旧/兼容 AP 模块可以安全删除。尤其不删除：

- `job_events`、`process_budget`、`windows_process_tree` 等公共资源资产；
- `online_mr_parser`、H3C AP parser 和原始 fixtures；
- `core/database.py` 的历史/兼容表；
- 任何数据库、Raw、日志和 V1 资产。

