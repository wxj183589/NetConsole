# V1 / V2 功能接管矩阵

## 盘点基线

- 盘点日期：2026-12-28。
- V2 正式仓库：D:/study/NetConsole-Workspace/NetConsole。
- V2 正式主线：nc-v2，当前盘点基线为 f176953aa（完整 SHA 以本文件所在提交为准）。
- V1 参考来源：同一仓库冻结的 github/main，版本文件记录为 v1.5.30。
- V2 开发数据根：D:/NetConsoleData-dev-v2。
- V1 开发数据根：D:/NetConsoleData-dev。
- V1 生产数据根：D:/NetConsoleData。

V1 代码、数据库和数据根仅作为只读参考。状态来自当前源码、测试文件、现有架构文档和已核实的数据根结构。测试通过不代表 Windows、真实设备或现场验收完成。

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
| 轨旁 AP | C | F | V1 `is_current_optical_abnormal_row`；src/netconsole/services/trackside_ap_*；src/netconsole/core/v2_persistent_trackside_ap.py | tests/test_v2_trackside_*；tests/test_v2_product_trackside_optical_parent_route.py | Raw、switch-port ports_json、Tasks/History 和 Settings 各自有部分异常判断证据，但 AP 型号/模块、switch port status、精确失败状态及阈值 revision 未进入同一正式查询事实契约；P0-17 OPEN，禁止把 observed 直接当异常 |
| 交换机和端口 Current | B | F | src/netconsole/services/v2_switch*；src/netconsole/core/v2_switch_port_snapshot.py | tests/test_v2_switch_lldp_product.py；tests/test_v2_product_runtime_switch_ports.py | 现场采集、长期历史分页和异常恢复 |
| LLDP 关联 | B | F | src/netconsole/services/switch_lldp_v2.py；V2SwitchLldpPanel.vue | tests/test_v2_trackside_native_lldp_association.py | 多源身份冲突、真实拓扑和长历史性能 |
| MESH | B | E | src/netconsole/services/mesh_*；src/netconsole/services/mr_mesh_identity_shadow.py | tests/test_ac_mesh_link_*；tests/test_vehicle_mr_* | 真实原始日志、离线回放和现场数据规模 |
| MR 在线与离线分析 | B | E | src/netconsole/services/online_mr_*；src/netconsole/services/vehicle_mr_*；src/netconsole/storage/mr_db.py | tests/test_vehicle_mr_*；tests/test_d31_online_mr_late_raw.py；tests/test_d33_online_mr_main_link_time.py | 大文件流式、原始证据保全和真实车辆数据 |
| Syslog | B | B | src/netconsole/services/v2_syslog_history_replay.py；src/netconsole/storage/v2_syslog* | tests/test_v2_syslog_*；tests/test_v2_product_syslog_* | 真实 UDP、重启恢复、长期写入和 Windows |
| Quick Ping | B | B | src/netconsole/storage/v2_integer_quick_ping.py；apps/desktop_renderer/src/api/v2IntegerUnattended.ts | tests/test_v2_quick_ping_product.py；tests/test_v2_product_quick_ping_* | 多 IP、持续任务和真实网络质量 |
| Heartbeat | C | B | src/netconsole/storage/v2_integer_heartbeat_test.py；V2IntegerHeartbeatView.vue；apps/desktop_renderer/src/views/rail-transit/HeartbeatPage.vue | tests/test_ground_heartbeat_phase2_history.py；tests/test_v2_product_runtime_heartbeat.py；HeartbeatPage.test.ts | V2 已有单地址有限探测的 Task/Raw/Facts/History；V1 多车/CT-CW resident Current 聚合及进程重启后常驻计划恢复尚未接管（P0-03/P0-11）；真实现场数据待验证 |
| Timeline / 统一时间轴 | C | E | src/netconsole/core/v2_history_index_scope.py；History、MR 和 MESH 服务 | tests/test_v2_vehicle_history_location.py；E080 回放定向测试 68 passed | AP 接入事件已纳入多来源回放并保留时间精度与 Raw 定位；Heartbeat、Quick Ping、Syslog、MESH、MR、车辆及异常仍需完整统一和正式调用链验收 |
| 设备诊断 | B | D | src/netconsole/services/diagnostic_download_service.py；V2DeviceDiagnosticPanel.vue | tests/test_diagnostic_*；tests/test_v2_runtime_diagnostics.py | Windows 真实设备、诊断文件和凭据边界 |
| 软件版本 | B | D | src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py；V2DeviceSoftwareVersionHistory.vue；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue | tests/test_device_upgrade_lab.py；V2 Device Diagnostic Panel tests | MR/mobile_router 已进入 V2 Product 诊断读取与版本 History；现场设备读取、真实版本解析和升级保护仍待验证 |
| 车辆管理与 CT/TC 在线状态 | C | E | V1 `VehicleMrOnlineQueryService` / `VehicleMrOnlineStore`；V2 Static vehicle assignments；apps/desktop_renderer/src/api/onlineMr.ts | tests/test_vehicle_mr_* | E079 Native History read model 已集成，按整数 vehicle/device/address/role/effective interval 读取，重叠归属显式 AMBIGUOUS；车辆 Current、MR events 完整范围仍待验收 |
| 车辆通信历史与质量回放 | C | E | src/netconsole/services/mesh_quality_analysis.py；vehicle_mr_offline_excel_report.py；V2 Native Quick Ping/Heartbeat facts | tests/test_vehicle_mr_reconciliation.py；tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_product_quick_ping* | Native Quick Ping/Heartbeat History 及 Raw receipt 追溯已进入正式 History 页面，定向 Python 46、Renderer 35 通过；AP 区间/车辆质量统一回放、Current/MR event 覆盖和真实车辆数据验收未完成 |
| 无人值守 | B | A | src/netconsole/core/v2_collection_scheduler.py；src/netconsole/core/v2_unattended_plan_contract.py；src/netconsole/core/v2_product_mesh_cycle.py | tests/test_ground_* | A077 MR/MESH 两目标计划切片与 stop UnboundLocalError 修复已集成至当前主线并通过定向 119 tests；其他来源统一接管、resident multi-car Heartbeat 重启恢复、72 小时长稳和 Windows 实机仍待完成 |
| 设备配置下发与保存 | C | D | V1 `github/main`：ConfigCollectionView.vue → configCollection.ts → config_collection_router.py → ConfigCollectionWebService → `config_web_save_force` Job → ConfigLifecycleService；V2：ConfigCollectionEntry.vue → ConfigCollectionNativeWorkspace.vue → `v2ConfigSnapshot.ts` → `v2_product_runtime_config_snapshot.py` | `tests/test_config_collection_web_api.py`；`tests/test_config_lifecycle_service.py`；`ConfigCollectionView.test.ts`；D074 audit 155 Python / 31 Renderer tests passed | V1 旧链只固定执行 `save force`，限 H3C 且 `work_scope_status=included`，最多 50 台，预览/确认 token+digest 单次消费，Task 在设备间检查点恢复；仅保存命令 Raw audit，不生成 saved-configuration snapshot。V2 Product 入口切到只读整数身份 ConfigSnapshot Owner，没有写入 Task/Owner。AC Action Plan 仅允许两项固定 AC 动作且规范明确排除 standalone save-force；Profile `controlled_write` 目前仅允许设备 SFTP。V2 standalone save-force 的设备 kind 范围与持久审计/Task 语义待产品决策 |
| History / Raw | B | B | src/netconsole/services/history_store.py；src/netconsole/services/raw_capture.py；history_export_service.py | tests/test_v2_product_tasks_history_exact.py；tests/test_audit_raw_registry_reconciliation.py | 全业务消费者一致性、历史导出和大规模性能 |
| Excel 导入导出 | B | D/E | src/netconsole/services/device_import_export.py；src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/services/excel_stream_exporter.py；apps/desktop_renderer/src/views/devices/DeviceArchiveNativeWorkspace.vue；docs/export/ | tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；DeviceBatchImportDialog.test.ts | D077 已接入受限 V1 CSV create-only 适配，继续复用 V2 预览、摘要复核、事务提交和回执回读；UPDATE_ONLY/UPSERT、非敏感工程字段续导和空值更新语义仍缺（P0-19）。凭据迁移范围未纳入；真实现场文件分布、取消行为、权限和报告格式仍待验收 |
| 报表与数据库维护工具 | B | E/D | src/netconsole/services/*report*；scripts/storage/；docs/export/ | tests/test_export_*；tests/storage/* | 正式 Electron 入口、追溯和大数据量验收 |
| V1 原始日志、数据库和现场工具 | G | RC | 冻结 github/main；D:/NetConsoleData-dev 及 D:/NetConsoleData-dev-v2 仅有受限元数据证据 | 冻结源码 SHA 和 v1.5.30 版本标记已核实；现场部署稳定版本待核实；生产数据根未访问 | MR 原始日志、Syslog、MESH、Heartbeat、Timeline、数据库及工具实物清单、校验和与恢复演练均未验证 |

## 当前判断

- 已具备较完整 V2 原生代码的领域集中在四库、整数身份、设备管理、无人值守、AC/FIT-AP、交换机/LLDP、Syslog、Quick Ping、Heartbeat、MR/MESH、History/Raw 和导出。
- Timeline、车辆管理、车辆质量以及跨来源统一回放按 C 处理，不能因局部页面或测试存在而标记为完整接管。
- 所有 B 项仍需 Windows、真实设备、真实数据或长稳验收。
- G 类资产在 V1 退役前保持只读保留。
