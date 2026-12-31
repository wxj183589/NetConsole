# W316｜AC 无线管理与 FIT-AP 产品边界审计

## 1. 范围和状态

- 起始基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；结束回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量 FIT-AP identity/replay 改动已核对，但没有改变 Product API/Static DDL 边界。
- 目标边界：普通设备管理只管理普通设备；AC 管理管理 AC；AC 无线管理管理 AC 下 FIT-AP；FIT-AP 详情展示 Radio/WLAN、光衰、在线状态和历史。
- 结论：`PARTIAL`。Renderer/API 已有明显边界，但持久化实体仍混用，不能宣称边界完成。

## 2. 入口核对

| 产品能力 | 当前入口/证据 | 结论 |
|---|---|---|
| 普通设备列表 | `src/netconsole/backend/v2_persistent_catalog.py` `/api/v2/integer/catalog/devices`；`V2IntegerDeviceManagementView.vue` 过滤 `kind !== 'fit_ap'` | UI/读取层有过滤，结构边界未完成 |
| 普通设备新增/更新/退役 | 同文件 `/api/v2/integer/catalog/devices` POST/PUT/DELETE、batch routes；`useDeviceInventoryWrite.ts` | 仍是通用 device writer，必须确认后端不接受 AP 目标 |
| AC/FIT-AP 资源读取 | `v2_persistent_fit_ap_resources.py` `/api/v2/integer/catalog/ac-fit-ap-resources/*` | 正式 AC 无线读取入口存在 |
| FIT-AP 光衰 | `v2_persistent_fit_ap_optical.py`；Renderer `v2FitApOpticalScope.ts`/`V2FitApOpticalPanel.vue` | 专用入口存在 |
| AP 详情/历史 | `v2_persistent_catalog.py` 的 `fit-ap-controller-history`、`fit-ap-point-metadata`，以及 `v2AcFitApConnectionHistory.ts` | 有专用历史入口；产品闭环未在本轮执行 |
| AC 页面从属 AP | `DeviceArchiveNativeWorkspace.vue` 展示 `fit_aps`，`v2DeviceInventory.ts` 定义 `fit_aps` | 有子资源投影，但投影仍源自混合设备表 |

## 3. 边界风险

### P1：后端实体边界缺失

`devices.kind` 允许 `fit_ap`；`fit_ap_ac.fit_ap_id` 引用 `devices.device_id`。即使普通列表前端隐藏 AP，普通设备 API 仍共享 `/devices/{device_id}` writer。必须由后端明确拒绝 FIT-AP 的普通 create/update/retire/organization/address 操作，或在新库模型中从结构上消除可达性。

### P1：批量操作误伤风险

普通设备 batch organization/retire 路由位于 `v2_persistent_catalog.py`，当前代码有“AC 仍有在役 FIT-AP 时需要显式选择”的保护测试/提示；这保护了部分 AC 退役流程，但不等价于 AP 独立表边界。新模型应让批量目标解析器根本不能返回 `fit_ap_id`。

### P1：普通设备导入文案仍包含 FIT-AP

`apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue` 的帮助文案描述可导入“交换机、AC、FIT-AP、MR、其他”。在独立实体模型落地后，这个入口必须改为只导入普通设备/AC，FIT-AP 只能从 AC 无线管理入口注册/更新。

### P2：地址/身份语义容易混淆

现有页面和 API 同时传递 `fit_ap_id`、`ac_id`、`address_id`，并有 assignment/MAC period。页面必须明确“地址是本次 AC 观测属性”，不能把地址变更显示成 AP 身份变更。

## 4. 目标操作矩阵

| 操作 | 普通设备管理 | AC 管理 | AC 无线管理 | FIT-AP 详情 |
|---|---:|---:|---:|---:|
| 创建普通交换机/MR/其他 | 允许 | 不适用 | 禁止 | 禁止 |
| 创建/编辑 AC | 允许按 AC 业务入口 | 允许 | 禁止 | 禁止 |
| 发现/登记 FIT-AP | 禁止 | 可进入 AC 无线管理 | 允许 | 只读/受控 |
| 修改 AP 位置/名称 | 禁止 | 可受控 | 允许 | 只读/跳转 |
| AP 光衰采集 | 禁止 | 触发/查看 | 允许触发/查看 | 查看 |
| AP 退役/换机 | 禁止 | 受控审批 | 允许受控 | 查看历史 |
| AP 历史/Raw 回放 | 禁止 | 可跳转 | 允许 | 允许 |
| 批量退役 AP | 禁止 | 不允许隐式批量 | 仅显式 AP 业务操作 | 禁止 |

## 5. 需要的验收证据

1. 普通设备 API 对 FIT-AP 目标返回明确 4xx，且不写 Static/Tasks。
2. AC 无线 API 可创建/发现/更新 AP，并绑定独立 `fit_ap_id`。
3. AC 删除/退役在有 AP 时拒绝或要求明确迁移/退役，不能级联删除历史。
4. AP 改 IP只更新观测，不创建新身份。
5. AP 换机使用新 ID，旧 Raw/Facts/History 可回放。
6. UI 普通设备列表、导入、批量操作和 AC 无线页面均不互相越界。

本轮没有执行以上 Product/Electron/Windows 验收，状态为 `NOT VERIFIED`。

