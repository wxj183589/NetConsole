# V1 / V2 功能接管矩阵

## 盘点基线

- 盘点日期：2026-12-28。
- V2 正式仓库：D:/study/NetConsole-Workspace/NetConsole。
- V2 正式主线：nc-v2，本轮核对基线为 1999bb2cc9f5fb4a80a7e64a5d338f92f4603ca8；github/nc-v2 已独立回读到相同 SHA，本地与远端同步。
- 当前阶段：V1 退役准备已启动，V1 日常生产停用尚未启动；本次基于当前主线核对，仅刷新 A085 文档修正状态，不纳入未集成 Worker 结果，也不改变既有功能缺口状态。
- V1 参考来源：Workspace 内未发现独立 V1 checkout；使用同一仓库冻结的 github/main@3c4c23fd2681a2058f00d69318fce51364ea2234。版本文件标记为 v1.5.30，该标记不是已验证的稳定发布版或现场部署版本。
- 本资料绝对路径：D:/study/NetConsole-Workspace/NetConsole/docs/development/V1-V2-Feature-Mapping.md。
- V2 开发数据根：D:/NetConsoleData-dev-v2。
- V1 开发数据根：D:/NetConsoleData-dev。
- V1 生产数据根：D:/NetConsoleData。

V1 代码仅作为只读参考。D:/NetConsoleData-dev 与 D:/NetConsoleData-dev-v2 仅完成一级目录/标记元数据观察，未读取数据库、日志或业务文件；D:/NetConsoleData 生产根未访问。状态来自当前源码、测试文件、架构文档和明确标注范围的数据观察。测试证据不等同于 Windows、真实设备或现场验收。

## 状态定义

| 状态 | 含义 |
| --- | --- |
| A | V2 已具备完整生产调用链，剩余环境或现场验收单独记录 |
| B | V2 已有主要原生实现和定向测试，仍有调用链、边界或环境缺口 |
| C | V2 已有部分实现，业务闭环或正式入口仍不完整 |
| D | 当前源码未找到可确认的 V2 正式接管闭环 |
| E | V1 独有或需要专门迁移的业务语义 |
| F | 经当前源码和产品目标确认不再作为 V2 业务需求 |
| G | 数据、日志、工具或证据资产，必须长期保留 |

## 功能矩阵

| V1 业务 | V2 状态 | 责任通道 | V2 证据 | 测试或验收证据 | 剩余缺口 |
| --- | --- | --- | --- | --- | --- |
| Static 基础资料、组织和设备身份 | B | D | src/netconsole/core/v2_integer_identity.py；src/netconsole/services/device_management_web_service.py；apps/desktop_renderer/src/views/devices/ | tests/test_v2_static_catalog_native_roundtrip.py；tests/test_device_management_web_api.py | 真实数据升级、Windows GUI 和现场操作 |
| AC 管理 | B | C | src/netconsole/services/ac_*；apps/desktop_renderer/src/views/devices/ | tests/test_ac_*；tests/test_ac_application_job_contract.py | 真实 AC、主备地址和持续采集 |
| FIT-AP 资源与历史证据 | B | C | src/netconsole/services/fit_ap_*；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；apps/desktop_renderer/src/api/v2FitAp*；V2FitApOpticalPanel.vue | tests/test_fit_ap_*；tests/test_v2_persistent_fit_ap_resources_capture.py；tests/test_v2_product_runtime_ac_resources.py | V1 connection-record 的逐 AP 状态/IP/设备时间已进入 V2 Raw、Facts、Current、History、详情和导出；真实设备接入、跨批次历史及现场光衰仍待验收。没有证据表明 V1 提供逐次 connection-record 事件时间轴 |
| 轨旁 AP | C | F | V1 TracksideApBusinessView.vue / is_current_optical_abnormal_row；src/netconsole/backend/v2_persistent_trackside_ap.py；src/netconsole/repositories/v2_persistent_trackside_ap.py；src/netconsole/core/settings.py；src/netconsole/application/rail_transit/v2_trackside_ap_export.py | tests/test_v2_persistent_trackside_ap.py；tests/test_v2_trackside_ap_export.py；tests/test_settings_store_safety.py | F087 threshold/version snapshot 与 PathResolver 修复已进入主线；C072 FIT-AP 光衰续导 Current 校验源提交 c47b96709 与主线提交 a0551e19d 的 patch-id 一致（另有等价提交 65d452788），已进入当前 nc-v2。C 线在 c4da08c7 上报告相关两套定向测试 42 passed、1 warning。F087 尚未实现统一异常 predicate，不能把 observed 直接当异常；P0-17 仍 OPEN，现场验收待完成 |
| 交换机和端口 Current | B | F | src/netconsole/services/v2_switch*；src/netconsole/core/v2_switch_port_snapshot.py | tests/test_v2_switch_lldp_product.py；tests/test_v2_product_runtime_switch_ports.py | 现场采集、长期历史分页和异常恢复 |
| LLDP 关联 | B | F | src/netconsole/services/switch_lldp_v2.py；V2SwitchLldpPanel.vue | tests/test_v2_trackside_native_lldp_association.py | 多源身份冲突、真实拓扑和长历史性能 |
| MESH | B | E | src/netconsole/services/mesh_*；src/netconsole/services/mr_mesh_identity_shadow.py | tests/test_ac_mesh_link_*；tests/test_vehicle_mr_* | 真实原始日志、离线回放和现场数据规模 |
| MR 在线与离线分析 | B | E | src/netconsole/services/online_mr_*；src/netconsole/services/vehicle_mr_*；src/netconsole/storage/mr_db.py | tests/test_vehicle_mr_*；tests/test_d31_online_mr_late_raw.py；tests/test_d33_online_mr_main_link_time.py | 大文件流式、原始证据保全和真实车辆数据 |
| Syslog | B | B | src/netconsole/services/v2_syslog_history_replay.py；src/netconsole/storage/v2_syslog* | tests/test_v2_syslog_*；tests/test_v2_product_syslog_* | 真实 UDP、重启恢复、长期写入和 Windows |
| Quick Ping | B | B | src/netconsole/storage/v2_integer_quick_ping.py；apps/desktop_renderer/src/api/v2IntegerUnattended.ts；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.vue；src/netconsole/application/rail_transit/v2_machine_transfer.py | tests/test_v2_quick_ping_product.py；tests/test_v2_product_quick_ping_*；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.test.ts；tests/test_v2_machine_transfer.py（test_quick_ping_checkpoint_recovers_exact_admission_after_checkpoint_gap）；B076 Raw 入口已进 5620c8388，B077 源 1daf73dec 与主线 5bb069212 代码树一致并补唯一/精确/未领取 QUICK_PING collection admission 恢复核验；本轮未重跑 | 长周期无人值守、真实网络和跨重启历史访问仍待验收 |
| Heartbeat | B | A（计划生命周期）；B（Current） | src/netconsole/backend/v2_persistent_heartbeat.py；src/netconsole/backend/v2_product_runtime_heartbeat_recovery.py；src/netconsole/repositories/v2_persistent_heartbeat_facts.py；src/netconsole/backend/v2_persistent_catalog.py；apps/desktop_renderer/src/views/rail-transit/GroundNativeStartPlan.vue | tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_persistent_heartbeat_routes.py；tests/test_v2_saved_unattended_plan_route.py；apps/desktop_renderer/src/views/rail-transit/HeartbeatPage.test.ts；tests/test_v2_persistent_mr_mesh_link.py（A079 MR/MESH 启动恢复覆盖相邻功能，不是 Heartbeat 计划恢复证据） | B075 Current consumer 和页面读回有主线代码/测试证据。Admission 冷启动恢复针对 prior Heartbeat 单任务终态；Saved Plan 可读、可存并需显式启动。未找到 resident multi-car 计划与 scheduler lease 的冷启动恢复调用链。A079 MR/MESH pre-dispatch recovery 已确认等价集成：A079 dcfbf6f2e/b5babffbb 分别对应主线 f61adf6bb/97bb4a683，patch-id 匹配；正式入口见 v2_product_runtime_admission.py，主线测试见 test_v2_persistent_mr_mesh_link.py。旧任务分支定向测试曾记录 48 passed，本轮未重跑主线测试。现场数据待验证 |
| Timeline / 统一时间轴 | C | E | src/netconsole/core/v2_history_index_scope.py；History、MR 和 MESH 服务 | tests/test_v2_vehicle_history_location.py；E080 回放定向测试 68 passed | AP 接入事件已纳入多来源回放并保留时间精度与 Raw 定位；Heartbeat、Quick Ping、Syslog、MESH、MR、车辆及异常仍需完整统一和正式调用链验收 |
| 设备诊断 | B | D | src/netconsole/services/diagnostic_download_service.py；V2DeviceDiagnosticPanel.vue | tests/test_diagnostic_*；tests/test_v2_runtime_diagnostics.py | Windows 真实设备、诊断文件和凭据边界 |
| 软件版本 | B | D | src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py；V2DeviceSoftwareVersionHistory.vue；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue | tests/test_device_upgrade_lab.py；V2 Device Diagnostic Panel tests | MR/mobile_router 已进入 V2 Product 诊断读取与版本 History；现场设备读取、真实版本解析和升级保护仍待验证 |
| 车辆管理与 CT/TC 在线状态 | C | E | V1 VehicleMrOnlineQueryService / VehicleMrOnlineStore；V2 Static vehicle assignments；src/netconsole/backend/v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.ts | tests/test_v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.test.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistory.test.ts | E081 read model 已集成。当前 nc-v2@c4da08c7 包含 MR Channel Busy History consumer（主线提交 71a65eda3）。MR Current producer、非-Mesh V1 专属指标和真实车辆数据仍未验收 |
| 车辆通信历史与质量回放 | C | E | src/netconsole/backend/v2_persistent_vehicle_history.py；src/netconsole/services/mesh_quality_analysis.py；V2 Native Quick Ping/Heartbeat facts | tests/test_v2_persistent_vehicle_history.py；tests/test_v2_vehicle_history_location.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.test.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistory.test.ts | E081 的 MR Mesh-Link、MR switch-history 与当前 nc-v2@c4da08c7 中 MR Channel Busy History（主线提交 71a65eda3）使用 V2 Tasks/Facts/Raw 车辆范围读取。此前 Python 165、Renderer 23、vue-tsc 通过证据对应 f0bf465ee；AP 区间/车辆质量统一回放、MR Current 和真实车辆数据仍未完成 |
| 无人值守 | B | A | src/netconsole/core/v2_collection_scheduler.py；src/netconsole/core/v2_unattended_plan_contract.py；src/netconsole/backend/v2_persistent_catalog.py；src/netconsole/backend/v2_product_runtime_admission.py；src/netconsole/backend/v2_product_runtime_mr_mesh_recovery.py | tests/test_v2_saved_unattended_plan_route.py；tests/test_v2_unattended_cycle_owner.py；tests/test_v2_persistent_mr_mesh_link.py；tests/test_v2_product_runtime_heartbeat.py | 有持久保存方案及显式读取/启动控制。A079 MR/MESH pre-dispatch recovery 已确认通过主线 f61adf6bb、97bb4a683 等价纳入；启动调用由 runtime admission 执行，精确 MR/MESH admission 恢复与启动调用测试在主线。它不代表 Heartbeat resident multi-car plan/scheduler lease 冷启动恢复已实现。其他来源统一接管、72 小时长稳和 Windows 实机仍待完成 |
| 设备配置下发与保存 | C | D | V1 `github/main`：ConfigCollectionView.vue → configCollection.ts → config_collection_router.py → ConfigCollectionWebService → `config_web_save_force` Job → ConfigLifecycleService；V2：ConfigCollectionEntry.vue → ConfigCollectionNativeWorkspace.vue → `v2ConfigSnapshot.ts` → `v2_product_runtime_config_snapshot.py` | `tests/test_config_collection_web_api.py`；`tests/test_config_lifecycle_service.py`；`ConfigCollectionView.test.ts`；D074 audit 155 Python / 31 Renderer tests passed | V1 旧链只固定执行 `save force`，限 H3C 且 `work_scope_status=included`，最多 50 台，预览/确认 token+digest 单次消费，Task 在设备间检查点恢复；仅保存命令 Raw audit，不生成 saved-configuration snapshot。V2 Product 入口切到只读整数身份 ConfigSnapshot Owner，没有写入 Task/Owner。AC Action Plan 仅允许两项固定 AC 动作且规范明确排除 standalone save-force；Profile `controlled_write` 目前仅允许设备 SFTP。V2 standalone save-force 的设备 kind 范围与持久审计/Task 语义待产品决策 |
| History / Raw | B | B | src/netconsole/services/history_store.py；src/netconsole/services/raw_capture.py；history_export_service.py | tests/test_v2_product_tasks_history_exact.py；tests/test_audit_raw_registry_reconciliation.py | 全业务消费者一致性、历史导出和大规模性能 |
| Excel 导入导出 | B | D/E | src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue；src/netconsole/services/excel_stream_exporter.py；docs/export/ | tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.test.ts；D080 cb0ce3b7c 已进 26d2582af，事务读回校验目标 org_id；已有主线定向结果 63 passed、1 warning，本轮未重跑 | 工程属性显式清除语义、真实 CSV 分布/权限/凭据边界和报表格式待核验；V1 历史批量导入暂缓 |
| 报表与数据库维护工具 | B | E/D | src/netconsole/services/*report*；scripts/storage/；docs/export/ | tests/test_export_*；tests/storage/* | 正式 Electron 入口、追溯和大数据量验收 |
| V1 原始日志、数据库和现场工具 | G | RC | 冻结 github/main；开发根仅有一级元数据观察，生产根未访问 | 冻结源码 SHA 和 v1.5.30 源码版本标记已核实；稳定发布版和现场部署版本待核实；数据库与原始日志未读取 | MR 原始日志、Syslog、MESH、Heartbeat、Timeline、数据库及工具实物清单、校验和、归档位置与恢复演练均未验证；不递归扫描或复制 V1 数据根 |

## 当前判断

- 当前核对基线为 nc-v2@1999bb2cc9f5fb4a80a7e64a5d338f92f4603ca8，与 github/nc-v2 一致。A081 文档证据、B076 Quick Ping Raw 保存入口、D080 目标组织读回校验及 B077 Quick Ping checkpoint gap 恢复校验均已进入主线。
- Quick Ping Raw 保存与 checkpoint recovery 已进入正式调用链，恢复时精确核验 collection admission。History/Raw 全业务消费者、统一时间轴和导出闭环仍需继续核验，不能据单项恢复补丁标记完成。
- P0-19 目标组织 org_id 读回校验已修复；工程属性显式清除、真实 CSV 分布/权限及历史批量数据接入仍未完成。
- Resident Heartbeat plan/scheduler lease 恢复、P0-17 轨旁 AP 统一异常判定、P0-18 MR Current producer 与车辆历史闭环、Windows/真实设备/长稳验收仍未完成。
- V1 代码、数据库、原始日志和现场工具继续只读保留。当前没有达到停止日常生产使用 V1 的退役条件。
