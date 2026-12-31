# W329｜API 与 Renderer 边界审计

## 1. 结论

**状态：PARTIAL。**

AC wireless 页面和路由已经形成可识别的产品边界，但后端数据模型没有强制该边界：

- V2 Catalog 的通用设备列表、归档导出、批处理仍把 `fit_ap` 作为 `devices.kind`；
- ordinary V2 write API/Repository 仍接受 `fit_ap`；
- AC wireless API 另有 AP 专用路由，但内部同时消费 V2 integer `devices/fit_ap_ac` 和旧 UUID `ap_entities/ac_fit_ap_*`；
- Renderer 还有 `temporary_fit_ap=1` 进入普通 console 的桥接路径。

因此不能把“有 `/aps` 页面”判为“普通设备 API 已拒绝 FIT-AP”。

## 2. 后端正式入口矩阵

### 2.1 AC wireless 正式入口

| API | 文件/位置 | 目标实体 | 当前身份 | 边界判断 |
| --- | --- | --- | --- | --- |
| `GET /api/ac-management/aps` | `backend/api/ac_management_router.py:133-193` | AC 下 AP 列表 | `ap_id` 由当前 service 解析，兼容层为 `ap_uuid`，integer 层为 AP integer | API 语义专用，但底层身份不统一。 |
| `GET /api/ac-management/aps/{ap_id}` | `216-237` | AP 详情 | AP + AC 关联 | 可以作为未来 `fit_ap_devices` 详情入口。 |
| `/aps/{ap_id}/history/{history_kind}` | `239-271` | AP 历史 | `ap_id` / UUID 取决于 service | 必须明确 typed ID 与 receipt。 |
| `/aps/{ap_id}/radios` | `274-281` | AP Radio | 旧/兼容 resource | 需落到 `fit_ap_radios`。 |
| `/aps/{ap_id}/lldp`、`/current` | `283-302` | AP LLDP | UUID/AP identity | 需和新 AP ID 建立可核证映射。 |
| `/aps/{ap_id}/optical` | `304-310` | AP 光衰 | 旧/兼容 AP key 或 V2 current | 需统一 AP typed reference。 |
| `POST /fit-aps/verbose` | `493-507` | AP refresh | `ac_id + ap_ids` | 应为唯一 AP 详细盘点操作入口。 |
| `POST /fit-aps/delete` | `511-529` | AP 退役/删除 | AC scope + AP IDs | 保留历史、拒绝普通设备 API 复用。 |

### 2.2 通用设备/V2 Catalog 入口

| API/调用 | 证据 | 当前问题 |
| --- | --- | --- |
| `GET /api/v2/integer/catalog/devices?kind=fit_ap` | `v2_persistent_catalog.py:213-245` | 通用 catalog allow-list 明确接受 `fit_ap`。 |
| `GET .../device-archive/export?kind=fit_ap` | `262-350` | 普通设备归档导出会枚举 FIT-AP。 |
| `DeviceBatchImportReceiptRow.kind` | `device_batch_import_export_router.py:15-20` | 普通设备批量导入契约允许 `fit_ap`。 |
| `register_device/save_device` | `v2_integer_foundation.py:2527-2573` | 普通 repository 写入口允许创建/编辑 AP。 |
| `v2_persistent_device_batch.py:27-30,142-159` | batch snapshot/retire | 普通批处理协议可携带 AP kind，并有 `fit_ap_ac` 特殊处理。 |
| `/api/v2/integer/catalog/devices/{device_id}` inventory | `v2_persistent_catalog.py:484-523` | AC 详情内嵌 AP inventory；可保留，但应明确这是 AC wireless projection。 |

## 3. Renderer 消费矩阵

| Renderer 文件 | 当前调用 | 目标边界 |
| --- | --- | --- |
| `api/acManagement.ts` | AC/AP 列表、refresh、delete、export | 保留为 AC wireless API client；不允许转调用普通设备 CRUD。 |
| `api/acWebParity.ts` | AC Web parity actions | 同上；应只传 AC scope + AP typed ID。 |
| `api/v2FitApResources.ts` / `v2FitApOptical.ts` | V2 resource/optical | 保留，API response 必须显式 `fit_ap_id`/`entity_type`。 |
| `api/v2FitApControllerHistory.ts` | controller history | URL/参数现在可能仍叫 `device_id`；需要改成 AP 专用命名或 typed target。 |
| `stores/acManagement.ts` | AC AP refresh/delete/metadata 状态 | 业务边界正确；需覆盖 ID 类型和错误状态。 |
| `views/ac-management/AcManagementView.vue` | AC wireless list/detail | 正式 Product AP 入口。 |
| `views/ac-management/AcFitAp*` | AP history/metadata | 正式 AP 页面。 |
| `views/devices/V2IntegerDeviceManagementView.vue` | 通用 Catalog/device | 必须不显示/不操作 FIT-AP。 |
| `views/devices/DeviceArchiveListView.vue` | 普通设备 archive | 过滤/导出不能包含 AP。 |
| `task-center/components/TaskDetailDrawer.vue`、`taskDetailPresentation.ts` | `FIT_AP` task target 显示 | 可保留，但 task target 必须带类型，不得只凭整数。 |
| `composables/useDeviceConsoleTab.ts:49-52` | `temporary_fit_ap=1` 打开普通 console | 这是边界例外，需明确为 AP 专用授权桥接；不能成为普通设备 API 复用。 |

## 4. 当前调用关系

```text
AcManagementView
  -> stores/acManagement.ts
  -> api/acManagement.ts / acWebParity.ts
  -> /api/ac-management/aps* or /api/v2/integer/catalog/...
  -> AC Web service / v2 catalog
  -> (a) core/database.py UUID AP tables
     or (b) devices + fit_ap_ac + fit_ap_* integer tables
  -> tasks / raw / facts / current / history
```

这不是一条单一身份链。W329 改造需要先选择并声明 AC wireless Product 的 canonical API/Repository，再将兼容链隔离；不能把两套数据层的相同字段拼成一个 AP 实体。

## 5. 必须增加的边界约束

### 5.1 普通设备 API

普通设备入口应满足：

1. `devices.kind` 的输入集合不含 `fit_ap`。
2. `DeviceBatchImportReceiptRow.kind` 不含 `fit_ap`。
3. ordinary `create/update/delete/batch-retire/export/console` 接收 AP ID 时返回明确的 typed-boundary error。
4. ordinary list/archive 永不返回 `fit_ap_devices` 行。
5. AC 退役先检查从属 AP，不能通过普通删除产生孤儿。

### 5.2 AC wireless API

1. AP discovery/refresh 是 AP 唯一创建/更新入口。
2. URL/DTO 的 AP ID 命名为 `fit_ap_id` 或同时带 `entity_type='fit_ap'`。
3. AP detail、Radio、WLAN、optical、history、Raw receipt 使用同一 AP typed identity。
4. `ac_id` 是执行主体/管理归属；`fit_ap_id` 是观测对象；二者不能复用同一字段。
5. AP delete 实际是退役/解绑语义，不能物理删除历史证据。

### 5.3 Renderer

1. 普通设备页不提供 AP create/edit/delete/batch-retire 操作。
2. AC wireless 页提供 AP inventory/detail/history/optical/radio/WLAN 操作。
3. 临时 console 需要同时展示 AC scope、AP typed identity 和授权来源。
4. 任务详情不可只显示一个数字 ID；必须显示 `FIT_AP` 类型和 AC scope。

## 6. 现有测试对边界的覆盖

已存在但尚未在本轮执行：

- `apps/desktop_renderer/src/stores/acManagement.test.ts`：AP refresh/delete/metadata store action；
- `apps/desktop_renderer/src/composables/useDeviceConsoleTab.test.ts`：temporary FIT-AP console 参数；
- `apps/desktop_renderer/src/task-center/taskDetailPresentation.test.ts`、`TaskDetailDrawer.test.ts`：FIT_AP task presentation；
- `tests/test_v2_product_fit_ap_discovery.py`：AP discovery idempotency、地址变化、replacement；
- `tests/test_v2_persistent_fit_ap_resources.py`：resource current/history/Raw；
- `tests/test_ac_management_web_api.py`：旧 AC management API。

缺失的关键负向测试：

- ordinary device create/import/update/delete 收到 FIT_AP typed target 必须拒绝；
- ordinary list/archive 不得出现 AP；
- AC delete/retire 有 AP 子资源时必须阻止或进入明确退役流程；
- 同数值 `device_id=7` 与 `fit_ap_id=7` 不能跨表互认；
- Radio/WLAN/optical/history 用错 AC/AP scope 必须拒绝。

## 7. 结论

**API/Renderer 边界状态：PARTIAL。**

页面层已经有良好分流，但数据库与通用 V2 API 仍未强制分流。实施时先修正后端边界和 typed reference，再调整 Renderer；不建议先用 UI 隐藏 AP 类型。

