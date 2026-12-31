# DOT-V2-FITAP-API-RENDERER-BOUNDARY-AUDIT

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## CONFIRMED：正式产品列表与开发验证列表不同
- DeviceManagementRouteView.vue: template 的 Product 分支使用 DeviceManagementInventory，非 V2IntegerDeviceManagementView（后者224行已对 fit_ap 过滤）。
- useDeviceInventory.ts:114–124，listIntegerInventory 返回 items 直接赋值 rows；DeviceManagementInventory.vue:93、378（FIT-AP标签）、筛选 labels、746–796（AC关联和子资源）、写入/退役入口。
- backend/v2_persistent_catalog.py:221–231 将 inventory 请求传 IntegerCatalog.list_inventory_devices；repositories/v2_integer_catalog.py:257–288、377–413 默认仅 device_id 下界、不排除 fit_ap，显式 kind=fit_ap 仍允许。
- 在固定 SHA 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27 的独立源码/只读数据库副本上调用真实 IntegerCatalog.list_inventory_devices 默认分页，局点1 800条（683 FIT-AP），局点2 1026条（950 FIT-AP）。因此普通成熟 Product 列表泄露确认；非正式 Windows GUI 实机验证（尚未启动）。
## 普通写入/退役
- 普通 POST/PUT 共同使用 _device_write_values（backend/v2_persistent_catalog.py:545–559，2831–2847、3345–3405），明确拒绝 kind=fit_ap；普通导入 v2_persistent_device_import.py:248 也拒绝。Product Renderer 编辑器还包含 labels 选项，实际保存仍以后端为准。普通创建/编辑主要服务端保护已存在（源码证据，不宣称HTTP实测）。
- DELETE（3487–3512）调用 retire_managed_device（foundation:2856–2876），只保护现有 AC 不能被活动子资源遗留；并无对 FIT-AP 分支的拒绝。批退役 v2_persistent_device_batch.py:142–157 同样允许显式选择 AP。对两份独立 Static 副本运行真实仓库单项与批量退役函数：均成功把 FIT-AP retired=1、整数身份与 AC 关系仍留存、foreign_key_check=0。故普通退役边界已复现（并非物理删除；未调用HTTP，也未触碰正式库）。是否允许 AC 子资源退役由 ROG 定义，不能混同普通顶层退役。
## 普通采集边界
- v2_product_runtime_targets.py:25–48、70–88 通用 target resolver 检查整数ID、当前地址、source绑定和地址规范，未按设备种类限制；runtime_admission.py:489–518 传 operation 但 resolver 不用 operation 做种类筛选。
- 在9001只读副本执行真实 preview_runtime_target/resolve_runtime_target，孤立 FIT-AP 被接受为 kind=fit_ap；无网络、无入场或采集。这证明目标解析层可接纳 AP，但不能断言所有上层采集实际执行；需分业务确认 Quick Ping/Heartbeat、配置、诊断、终端以及光衰的策略。
- 专用 v2_product_optical_batch.py:313–324 验证 kind=fit_ap、当前 controller、精确地址，AC采集原生路径不可随普通入口修复而删除。可读 AP 详情、AC 下独立资料与历史保留；普通入口与专用业务能力不同。
