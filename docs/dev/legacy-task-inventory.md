# Legacy Task Inventory

复核日期：2026-09-04；W033/W038/W040/W041 更新：2026-12-29。本文记录 `legacy_tasks.py` 的迁移边界；已完成退役的兼容任务不再作为当前入口列出。

## 规模与当前入口

| 项目 | 当前事实 |
| --- | --- |
| Legacy 文件 | `src/netconsole/services/job_center/handlers/legacy_tasks.py`：1262 行、43 个顶层函数、1 个类 |
| Legacy 分支 | `run_background_task` 中 28 个仍保留的 `job.task_type` 分支 |
| Job Registry | `builtin_handlers()` 动态合并各领域 handler；当前 task type 以启动时 Registry 为准 |
| Legacy 兼容 handler | 当前有 25 个 handler 通过 `legacy_handler` 委托到 `legacy_tasks` |
| 运行时入口 | `job_registry.dispatch_job()` → `get_handler()` → `builtin_handlers()` 返回的模块级 `HANDLERS`；`background_tasks.py` 只是兼容调用面，不是第二套运行时 |
| 本表覆盖 | 28 个仍在 `legacy_tasks.py` 分支中的 task type；模块是当前注册入口模块，入口表达式统一写成 `handlers/<module>.HANDLERS[task_type]` |

W033 已退役 `wireless_scan_history_refresh` 与 `wireless_scan_result_load`：正式无线扫描由 `network_tools.wireless_scan`、`network_tools.wireless_export` 和 `WirelessScanService` 接管；旧任务没有其他正式生产消费者，旧 handler、旧分支和专属测试已删除。

W038 已退役 7 个配置快照/比较旧分支：`config_jobs.py` 的 `JobContext` Handler 已接管正式查询、比较、读取、复制和删除入口；源码、Web Service、Renderer 和配置测试均不再引用 `legacy_tasks` 实现，旧兼容分支及其仅供旧实现使用的数据库/文本辅助函数已删除。

W040 已退役 `device_csv_import` 的旧兼容分支和 `_device_csv_import` 实现：正式设备 CSV 导入由 `handlers/device_jobs.HANDLERS["device_csv_import"]` 的 `run_device_csv_import` 接管；V2 Renderer/API 使用原生整数身份导入链，源码中不再引用旧实现。

W040 继续退役 `file_management_navigation_refresh`：正式文件管理页面使用 `FileManagementApplicationService.list_remote_devices()` 和 `/api/file-management/devices`，全仓无旧任务消费者；旧兼容分支、handler 和专属入口已删除。

H010 已退役 `fit_ap_extension_preview` 的 legacy 分支和 helper：正式 task type 已由 `handlers/ac_jobs.fit_ap_extension_preview` 的 `JobContext` handler 注册，服务层使用 `FitApImportExportService.preview_ap_extension_import()` 并返回 V2 identity shadow；全仓没有 Renderer、Electron IPC 或 API 直接调用 legacy task。原生 handler 的身份适配测试保留。

W041 已退役 `fit_ap_extension_commit` 的 legacy 分支和 `_fit_ap_extension_commit` 实现：正式 task type 由 `handlers/ac_jobs.fit_ap_extension_commit` 的 `JobContext` handler 接管，使用同一 `FitApImportExportService` 预览、身份 shadow 和提交契约；全仓无旧实现调用方。

W041 继续退役 `ac_ap_extension_save` 的 legacy 分支和 `_ac_ap_extension_save` helper：现有 `handlers/ac_jobs.ac_ap_extension_save` 直接执行 `AcRepository.upsert_ap_extension_point()` 和 AP Identity 索引重建，保留原结果与 identity shadow 契约。

W041 继续退役 `ac_ap_extension_delete` 与 `ac_ap_extension_clear` 的 legacy 分支/helper：现有 AC JobContext Handler 直接执行对应 Repository 写入和 AP Identity 索引重建，保留原 count 结果契约。

W041 继续退役 `ac_ap_extensions_refresh` 的 legacy 分支和 `_ac_ap_extensions_refresh` helper：现有 Handler 直接读取 `AcRepository.list_ap_extension_points()`，保留查询筛选、进度和 identity shadow 结果契约。

W041 继续退役 `ac_station_overview_value_save` 的 legacy 分支和 helper：现有 Handler 直接执行站点备注/容量 Repository 写入，保留原输入校验和返回契约。

W046 退役无消费者的 `ac_devices_refresh`：全仓没有 Renderer/API/IPC 调用方，正式 AC 页面使用 `ac_info_refresh` 的 V2 JobContext/AC Application Service 刷新链；旧分支、helper 和 Registry 项已删除。

W047 迁移 `fit_ap_metadata_import`：`RailApEngineeringService` 已提供文件校验、AC 作用域、任务投递和暂存清理，原生 `ac_jobs.fit_ap_metadata_import` 直接调用 `FitApImportExportService.import_metadata_file()`，保留更新/跳过/错误结果。

W048 迁移 `fit_ap_metadata_save`：正式 Handler 移入 `ac_jobs`，直接调用 `RailApEngineeringRepository.save()` 和 AP Identity 索引重建；task type、AC/AP 作用域校验、参数和结果契约保持不变。

W048 继续迁移 `ac_fit_ap_resources_refresh` 与 `ac_fit_ap_optical_refresh`：正式 Handler 已分别由 `AcResourceService` 与 `AcOpticalService` 接管，保留原 task type、JobContext 取消语义、AC/FIT-AP 身份校验和资源/光衰结果契约；旧分支及重复读取/光衰拼装 helper 已删除。

W050 退役无消费者的 `ac_station_online_history_page` 与 `ac_ap_history_page`：全仓没有正式 Renderer、IPC、API 或脚本调用方，V2 AC History Repository/查询链已提供正式读取能力；旧分支、helper、兼容 Registry 项和专属入口已删除。`ac_overview_history_snapshot` 因仍有历史生产读写证据继续保留。

W051 迁移 `ac_fit_ap_delete_many`：正式 Handler 已使用当前局点 AC 校验、FIT-AP Repository 删除和 AP Identity 索引重建；旧兼容分支/helper 已删除，保留原 task type、删除计数和失败边界。

W051 退役无消费者的 `fit_ap_detail_load`：全仓没有正式 Renderer、IPC、API 或 Service 调用方，FIT-AP 详情已由 `ac_fit_ap_detail_refresh` 原生任务链提供；旧 `device_jobs` Registry 项、legacy 分支/helper 和专属入口已删除。

W055 退役无消费者的 `trackside_fit_ap_detail_resolve`：全仓没有正式 Renderer、IPC、API 或 Service 调用方；轨旁 AP 身份匹配已由 `TracksideApIdentityShadowService` 及轨旁业务查询/导出链直接提供。旧 `rail_transit_jobs` Registry 项、legacy 分支/helper 和仅覆盖该旧任务的测试已删除。

W056 退役无消费者的 `trackside_device_detail_resolve`：全仓没有正式 Renderer、IPC、API、动态任务生产者或测试配置引用；V2 设备目录、整数身份 Catalog 和 `DeviceManagementInventory` 已提供正式设备详情读取链。旧 `rail_transit_jobs` Registry 项及 legacy 分支/helper 已删除。

W057 退役无消费者的 `device_detail_load_all`：全仓只有旧 `device_jobs` Registry 与 legacy dispatch 引用，没有正式 Renderer、IPC、API、动态任务生产者或测试配置消费者；V2 `getIntegerInventoryDetail`、`DeviceManagementInventory` 和设备详情 Application/Query Service 已提供正式读取链。旧 `device_jobs` Registry 项、legacy 分支/helper 已删除。

W057 继续退役无消费者的 `device_group_refresh`、`device_group_create`、`device_group_rename`、`device_group_count_devices`、`device_group_delete`：全仓只有旧 `device_jobs` Registry 引用；正式设备管理已由 `/api/device-management/groups*`、`DeviceManagementWebService`、`DeviceGroupRepository` 和 Renderer API 直接提供，旧任务没有正式生产调用方。5 个旧 Registry 项、legacy 分支/helper 已删除。

W057 继续退役无消费者的 `device_list_page` 与 `device_object_history_page`：前者的正式设备目录已由整数 Catalog/`listIntegerInventory` 分页提供，后者已由 `/api/device-management/devices/{device_uuid}/history` 提供；全仓没有旧 task type 的 Renderer、IPC、API、动态生产者或正式测试消费者。两个旧 Registry 项与 dispatch 分支已删除；`_device_object_history_page` 仅作为仍在使用的 `trackside_interface_history_page` 内部查询 helper 保留。

`legacy_tasks.py` 中的分支和当前 Handler Registry 的注册项不是一一等价的“第二套任务中心”：部分模块已经把同一 task type 接到较新的本地 handler，另一部分仍通过 `legacy_handler` 委托到 `_legacy` 函数。迁移时必须以当前 `HANDLERS` 实际入口、参数契约、结果 DTO、文件副作用和取消语义为准，不能只按文件名搬运。

## 风险与迁移优先级口径

- `LOW`：查询、历史页、导出、文件/Profile 或简单本地读取；主要风险是参数/结果契约漂移。
- `MEDIUM`：本地数据库/文件写入、删除、领域刷新或身份关联；主要风险是副作用、回滚和跨模块数据一致性。
- `HIGH`：Online MR、Vehicle MR 在线状态、MESH 解析/派生库，或会影响持续运行/无人值守链路；必须先固化输入、持久化、取消、失败恢复和现场验收证据。

优先级不是本阶段的实施授权。尤其 HIGH 项只登记，不在本阶段创建迁移 handler 或移动代码。

## W069 消费者核对

按退役前 29 个分支的任务名及 helper 在 src、apps、scripts、tests 中的引用分类，排除注册和实现本身。静态引用不能证明运行频率，也不能排除外部动态调用。

- 13 项有生产引用。铁路业务 Web Service 涉及 `car_network_generate_point_table`、`car_network_save_point_table`、`trackside_ap_plan_save`、`vehicle_mr_online_refresh_all`、`vehicle_mr_ap_mapping_refresh`、`vehicle_mr_mapping_save`、`online_mr_parse`、`mesh_log_import`。AC Web Service 涉及 `ac_overview_refresh`、`ac_trackside_business_refresh`、`omnipeek_name_table_preview` 和允许的刷新类型 `trackside_ap_plan_refresh`。MESH 路由引用 `mesh_derived_rebuild`。
- 7 项仅见测试或契约证据，保留 `car_network_refresh_all`、`vehicle_mr_mapping_load`、`ac_overview_history_snapshot`（实际写入快照）、`online_mr_mark_stale_sessions`、`mesh_mr_profiles_refresh`、`device_mutation`、`network_profile_store`。
- 9 项未找到独立调用方。其中只退役只读的 `car_network_point_table_load`。铁路业务 Web Service 的 `get_car_network_point_table` 已直接读取配置和点表，保存前也调用该方法。其余 `trackside_interface_history_page`、`car_network_point_table_import`、`trackside_ap_plan_import`、`vehicle_mr_mapping_import`、`vehicle_mr_event_page`、`vehicle_mr_history_query`、`online_mr_report_export`、`online_mr_collection_devices_refresh` 保留待领域核验。

注册路径另计。两个 AC 刷新任务由 JobContext handler 调用旧 helper，`online_mr_mark_stale_sessions` 由独立 JobContext handler 处理。其余 25 项使用 legacy_handler。

## 28 个 Legacy task type

| task type | module | current entry | risk | migration priority |
| --- | --- | --- | --- | --- |
| `trackside_interface_history_page` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 轨旁接口历史查询 | LOW |
| `car_network_point_table_import` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 点表文件导入与本地持久化 | MEDIUM |
| `car_network_refresh_all` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 设备资料与车内通信投影刷新 | MEDIUM |
| `car_network_generate_point_table` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 从设备资料生成本地点表 | MEDIUM |
| `car_network_save_point_table` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 点表本地写入 | MEDIUM |
| `trackside_ap_plan_import` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 轨旁 AP 规划文件导入 | MEDIUM |
| `trackside_ap_plan_refresh` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 轨旁规划本地读取/刷新 | LOW |
| `trackside_ap_plan_save` | `rail_transit_jobs.py` | `job_registry.dispatch_job` → `handlers/rail_transit_jobs.HANDLERS` | 轨旁规划写入和排序契约 | MEDIUM |
| `vehicle_mr_mapping_import` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 车载 MR 映射文件导入 | MEDIUM |
| `vehicle_mr_mapping_load` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 车载 MR 映射读取 | LOW |
| `vehicle_mr_mapping_save` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 车载 MR 映射写入 | MEDIUM |
| `vehicle_mr_online_refresh_all` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 在线状态、当前态和历史清理 | HIGH |
| `vehicle_mr_ap_mapping_refresh` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 在线事件与轨旁 AP 映射回填 | HIGH |
| `vehicle_mr_event_page` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 在线事件历史查询 | LOW |
| `vehicle_mr_history_query` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 在线历史筛选查询 | LOW |
| `ac_overview_refresh` | `ac_jobs.py` | `job_registry.dispatch_job` → `handlers/ac_jobs.HANDLERS` | AC 概览领域刷新 | MEDIUM |
| `omnipeek_name_table_preview` | `ac_jobs.py` | `job_registry.dispatch_job` → `handlers/ac_jobs.HANDLERS` | 本地名称表预览 | LOW |
| `ac_overview_history_snapshot` | `ac_jobs.py` | `job_registry.dispatch_job` → `handlers/ac_jobs.HANDLERS` | AC 概览历史快照写入 | MEDIUM |
| `ac_trackside_business_refresh` | `ac_jobs.py` | `job_registry.dispatch_job` → `handlers/ac_jobs.HANDLERS` | AC 与轨旁 AP 业务聚合刷新 | MEDIUM |
| `online_mr_parse` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | parsed DB 重建及 identity shadow | HIGH |
| `mesh_log_import` | `mesh_jobs.py` | `job_registry.dispatch_job` → `handlers/mesh_jobs.HANDLERS` | 原始 MESH 日志导入、解析和映射 shadow | HIGH |
| `mesh_derived_rebuild` | `mesh_jobs.py` | `job_registry.dispatch_job` → `handlers/mesh_jobs.HANDLERS` | 派生分析库重建 | HIGH |
| `online_mr_report_export` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | Online MR parsed 数据导出 | HIGH |
| `online_mr_collection_devices_refresh` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | 在线采集设备范围刷新 | HIGH |
| `online_mr_mark_stale_sessions` | `online_mr_jobs.py` | `job_registry.dispatch_job` → `handlers/online_mr_jobs.HANDLERS` | Online MR 会话过期标记 | HIGH |
| `mesh_mr_profiles_refresh` | `mesh_jobs.py` | `job_registry.dispatch_job` → `handlers/mesh_jobs.HANDLERS` | MESH/MR Profile 与设备资料同步 | HIGH |
| `device_mutation` | `device_jobs.py` | `job_registry.dispatch_job` → `handlers/device_jobs.HANDLERS` | 设备资料本地写入 | MEDIUM |
| `network_profile_store` | `network_jobs.py` | `job_registry.dispatch_job` → `handlers/network_jobs.HANDLERS` | 本地网络 Profile 文件读写 | LOW |

## 后续迁移排序

1. 先为 HIGH 项补齐输入/输出 DTO、持久化 owner、取消与失败恢复、数据隔离和真实验收证据，再讨论 handler 迁移。
2. 再处理 MEDIUM 项，逐项核对数据库写入、文件格式、索引刷新、审计和回滚，不以“函数较短”作为迁移依据。
3. LOW 项适合先做契约冻结和最小迁移，但仍需保留旧 task type 的兼容读取/历史数据边界，直到调用方完成切换。

W069 仅移除点表加载旧入口，保留点表导入、生成和保存任务，未修改数据文件或数据库。
