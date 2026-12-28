# V1 / V2 功能接管矩阵

## 盘点基线

- 盘点日期：2026-12-28。
- V2 正式仓库：D:/study/NetConsole-Workspace/NetConsole。
- V2 正式主线为 `nc-v2`。本轮源码核对基线为本地与 GitHub 独立回读一致的 `nc-v2@c81b6adf53109bd6c37b2ec0a1c604ff6a0581f0`。V2 产品版本以 `src/netconsole/core/version.py` 的 `V2_PRODUCT_VERSION` 为准。
- V1 退役准备已启动，V1 日常生产停用尚未启动。以下接管状态依据核对基线，历史结果保留原验证范围。
- V1 参考来源为同一仓库的冻结分支 `github/main@3c4c23fd2681a2058f00d69318fce51364ea2234`。源码标记为 `v1.5.30`，稳定发布版和现场部署版本待核实。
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
| AC 管理 | B | C | src/netconsole/services/ac_*；apps/desktop_renderer/src/views/devices/ | tests/test_ac_*；tests/test_ac_application_job_contract.py | C076（`26911f5cf`）保留启动结果为 `UNCONFIRMED` 时返回的 `batchId`，按正式范围回读批次状态。真实 AC、主备地址和持续采集待验收。 |
| FIT-AP 资源与历史证据 | B | C | src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.vue | tests/test_v2_persistent_fit_ap_resources_capture.py；tests/test_v2_product_runtime_ac_resources.py；tests/test_v2_device_batch_import.py；apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.test.ts | FIT-AP 由 AC 发现管理，普通设备写入及 CSV/工作簿导入拒绝创建顶层 FIT-AP。逐 AP 状态、IP 和设备时间已有 Raw、Facts、Current、History、详情和导出链路。C077（`945c2446e`）显示光衰 History 的历史 AC ID；C082（`e49183f79`）允许保存已取消的 AC 资源 Raw，保留任务会话与回执校验。C083（`b97eb2468`）在 AC 详情显示主备地址，区分已匹配、未匹配、不支持或拒绝、无法解析与未采集。C084（`2b3f67d80`）在任务中心按原任务、会话和收据核证连接记录命令回显，覆盖已退役地址。C085（`ce82b4120`、`d9da919b9`）仅在可选连接记录读取发生 `ReadTimeout` 时保留已采集的主资源 Raw，随后结束当前会话采集，不再发出后续命令。真实接入、跨批次、现场光衰和逐次 connection-record 事件时间轴待验收。 |
| 轨旁 AP | C | F | V1 TracksideApBusinessView.vue / is_current_optical_abnormal_row；src/netconsole/backend/v2_persistent_trackside_ap.py；src/netconsole/repositories/v2_persistent_trackside_ap.py；src/netconsole/core/settings.py；src/netconsole/application/rail_transit/v2_trackside_ap_export.py | tests/test_v2_persistent_trackside_ap.py；tests/test_v2_trackside_ap_export.py；tests/test_settings_store_safety.py | F087 阈值与版本快照及 PathResolver 修复保留。`a960c72e5` 的异常筛选覆盖适用性、精确 AP 关联、链路断开、采集失败和明确无模块。F092（`91aca973e`）按已核验观测戳刷新交换机端口光衰及 LLDP 历史，默认光衰窗口推进，手选窗口固定。F097（`81b7691ce`）贯通查询光衰 Settings 版本，导出在版本变化时返回 409，主线定向复验通过。F098（`94bcbc959`）将全局文本检索和规划筛选贯通正式 Electron 跨页 XLSX，主线定向复验通过。F099（`f80035fca`）已进入主线并贯通跨页仅异常 XLSX，列表与导出共用异常判定并校验光衰设置版本。全状态覆盖及现场验收待完成。 |
| 交换机和端口 Current | B | F | src/netconsole/services/v2_switch*；src/netconsole/core/v2_switch_port_snapshot.py | tests/test_v2_switch_lldp_product.py；tests/test_v2_product_runtime_switch_ports.py | 现场采集、长期历史分页和异常恢复 |
| LLDP 关联 | B | F | src/netconsole/services/switch_lldp_v2.py；V2SwitchLldpPanel.vue | tests/test_v2_trackside_native_lldp_association.py | 多源身份冲突、真实拓扑和长历史性能 |
| MESH | B | E | src/netconsole/services/mesh_*；src/netconsole/services/mr_mesh_identity_shadow.py | tests/test_ac_mesh_link_*；tests/test_vehicle_mr_* | 真实原始日志、离线回放和现场数据规模 |
| MR 在线与离线分析 | B | E | src/netconsole/services/online_mr_*；src/netconsole/services/vehicle_mr_*；src/netconsole/storage/mr_db.py | tests/test_vehicle_mr_*；tests/test_d31_online_mr_late_raw.py；tests/test_d33_online_mr_main_link_time.py | E093（`0479e7053`）将归档 Channel Busy 的半开时间窗及精确设备地址角色传给查询、翻页和 XLSX。E094（`49f727a2e`）已进入主线并接通原生采集 Owner 与 Raw。大文件流式、原始证据保全和真实车辆数据待验收。 |
| Syslog | B | B | src/netconsole/services/v2_syslog_history_replay.py；src/netconsole/storage/v2_syslog* | tests/test_v2_syslog_*；tests/test_v2_product_syslog_* | 真实 UDP、重启恢复、长期写入和 Windows |
| Quick Ping | B | B | src/netconsole/storage/v2_integer_quick_ping.py；apps/desktop_renderer/src/api/v2IntegerUnattended.ts；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.vue；src/netconsole/application/rail_transit/v2_machine_transfer.py | tests/test_v2_quick_ping_product.py；tests/test_v2_product_quick_ping_*；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.test.ts；tests/test_v2_machine_transfer.py（test_quick_ping_checkpoint_recovers_exact_admission_after_checkpoint_gap）；B076 Raw 入口已进 5620c8388，B077 源 1daf73dec 与主线 5bb069212 代码树一致并补唯一/精确/未领取 QUICK_PING collection admission 恢复核验；本轮未重跑 | B081（`1deddd6f7`）在车辆时间线通过专用 probe Raw 端点按任务、采集会话、探测序号、采集启动身份和回执摘要回读。B089（`3b9f082d6`）在地面组合历史读取本地已核证探针的 Raw 预览，调用同一精确端点，切换上下文时取消旧请求。长周期无人值守、真实网络和跨重启历史访问仍待验收。 |
| Heartbeat | B | A（计划生命周期）；B（Current） | src/netconsole/backend/v2_persistent_heartbeat.py；src/netconsole/backend/v2_product_runtime_heartbeat_recovery.py；src/netconsole/repositories/v2_persistent_heartbeat_facts.py；src/netconsole/backend/v2_persistent_catalog.py；apps/desktop_renderer/src/views/rail-transit/GroundNativeStartPlan.vue | tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_product_runtime_resident_plan.py；tests/test_v2_persistent_heartbeat_routes.py；tests/test_v2_saved_unattended_plan_route.py；apps/desktop_renderer/src/views/rail-transit/HeartbeatPage.test.ts | B075 Current 消费者和 prior 单任务终态恢复已有主线证据。A082（`4a25fba0a`、`b3b82192d`）接入常驻计划生命周期和启动恢复。A089（`1592153fe`）预检成功后才写入 `RECOVERY_CLAIM`，拒绝时保留原 `ACTIVE` 意图。B090（`3b191a2d9`）在历史范围替换或失效时清除旧 Raw 预览、取消在途读取，并防止失效的保存结果覆盖当前预览。B086（`47e17b13d`）已进入主线并按运行身份和接收时间窗口导出停机副本。真实设备、Windows 和长稳待验收。 |
| Timeline / 统一时间轴 | C | E/B | src/netconsole/core/v2_history_index_scope.py；apps/desktop_renderer/src/components/ground-unattended/GroundNativeCombinedHistory.vue；apps/desktop_renderer/src/api/v2ApConnectionEvidence.ts；src/netconsole/backend/v2_ap_connection_history.py | B085 定向验证为 Renderer 104 项及后端 14 项通过；E080 回放定向测试 68 passed | E086（`15f5a8bac`）恢复车辆归属、RTT、MR 等观测展示，E087（`352816cda`）补齐中英文证据文案。B083（源 `c6b70e4f8`，主线 `505e3ef0e`）处理切换筛选时的过期车辆时间线页和 Raw 响应。B085（主线 `adb84d674`）从地面组合时间轴 AP marker 调用 `readApConnectionRaw` 核对并读取原始报文。B089（`3b9f082d6`）补充已核证 Quick Ping 探针 Raw 预览。完整多来源关联、回放、导出和现场验收仍待完成。 |
| 设备诊断 | B | D | src/netconsole/services/diagnostic_download_service.py；V2DeviceDiagnosticPanel.vue | tests/test_diagnostic_*；tests/test_v2_runtime_diagnostics.py | Windows 真实设备、诊断文件和凭据边界 |
| 软件版本 | B | D | src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py；V2DeviceSoftwareVersionHistory.vue；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue | tests/test_device_upgrade_lab.py；V2 Device Diagnostic Panel tests | MR/mobile_router 已进入 V2 Product 诊断读取与版本 History。D086（`c81b6adf5`）增加设备诊断与软件版本 Schema 升级入口，D085/D086 主线定向复验通过。Windows GUI、真实局点数据库升级、现场设备读取和真实版本解析仍待验证。 |
| 车辆管理与 CT/TC 在线状态 | C | E | V1 VehicleMrOnlineQueryService / VehicleMrOnlineStore；V2 Static vehicle assignments；src/netconsole/backend/v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.ts | tests/test_v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.test.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistory.test.ts | E081 read model 和 MR Channel Busy History 已集成（`71a65eda3`）。E083（`28ef6a45b`、`4bb7c1ce2`、`025c498ba`）接入 MR Mesh-Link Dynamic Current、停机升级与回填，并保护 Current 免受旧 generation 覆盖。其他 V1 指标和真实车辆数据待验收。 |
| 车辆通信历史与质量回放 | C | E | src/netconsole/backend/v2_persistent_vehicle_history.py；src/netconsole/services/mesh_quality_analysis.py；V2 Native Quick Ping/Heartbeat facts | tests/test_v2_persistent_vehicle_history.py；tests/test_v2_vehicle_history_location.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.test.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistory.test.ts | B082（`2edfb8b54`）按操作、设备、地址、角色、任务、会话、回执从持久 MR Raw 端点读取原生 Mesh-Link、switch-history、Channel Busy，Heartbeat 仍走通用 Raw 路由。E087（`a36dff6c0`）统一质量报表查询与导出的分钟窗口。历史 Python 165、Renderer 23、vue-tsc 通过证据对应 `f0bf465ee`。E088（源 `f295a9ca3`，主线 `9b8c83a1d`）校验 assignment、半开时间窗与 MR 游标，主线定向 Python 62、Renderer 59 passed，Vue 类型和 diff 检查通过。独立 V2 报表导出、AP 区间、多来源回放与真实车辆数据待验收。 |
| 无人值守 | B | A | src/netconsole/core/v2_collection_scheduler.py；src/netconsole/core/v2_unattended_plan_contract.py；src/netconsole/backend/v2_persistent_catalog.py；src/netconsole/backend/v2_product_runtime_admission.py；src/netconsole/backend/v2_product_runtime_mr_mesh_recovery.py；src/netconsole/backend/v2_persistent_unattended.py | tests/test_v2_saved_unattended_plan_route.py；tests/test_v2_unattended_cycle_owner.py；tests/test_v2_persistent_mr_mesh_link.py；tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_product_runtime_syslog.py | 持久 Saved Plan 支持读取和显式启动。A079 MR/MESH pre-dispatch recovery 已在正式启动路径，源 `dcfbf6f2e`、`b5babffbb` 的 patch-id 分别匹配主线 `f61adf6bb`、`97bb4a683`，旧任务分支定向 48 passed。A082/A089 已接入并加固 Heartbeat 常驻计划恢复。A090（`e17dab18f`）保留失败计划的精确停止入口，合入后 27 Python、4 Renderer 定向测试通过。A094（`f5e014cfe`）按 Ground 计划实际登记的 MR/MESH cycle ID 停止并核实排空，保护独立或替换后的周期。A095（`0db368fe5`）已进入主线并恢复预派发取消写入失败后的排空。全来源接管、72 小时长稳和 Windows 实机仍待验收。 |
| 设备配置下发与保存 | C | D | V1 `ConfigCollectionWebService` → `config_web_save_force` → `ConfigLifecycleService`；V2 `device_command_profile_service.py`、`v2_product_runtime_config_save_force.py`、`v2_persistent_collection_tasks.py`、`apps/desktop_electron/scripts/persistent-catalog-launch.mjs` | `tests/test_device_command_profile_service.py`、`tests/test_v2_product_runtime_config_save_force.py`、`apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs`；D074 历史审计 Python 155 passed、Renderer 31 passed | V1 限调试范围内 1–50 台 H3C 设备，使用单次预览确认、设备间取消与检查点及命令 Raw 审计。D083（主线 `74bd6bf42`）已接入 Electron Owner。V2 精确登记 H3C Comware V7/V9 与 AC、交换机、MR 组合的六个 `config-save-force` profiles，已有 Tasks/History、精确尝试 Raw 和 `UNCONFIRMED` 终态。D084 正式配置入口与超时后原任务排空恢复，以及 D085 旧站点 V2 Schema 升级入口已进入主线。现场设备角色与真实写入仍待 Windows 验收。 |
| History / Raw | B | B | src/netconsole/services/history_store.py；src/netconsole/services/raw_capture.py；history_export_service.py | tests/test_v2_product_tasks_history_exact.py；tests/test_audit_raw_registry_reconciliation.py | 全业务消费者一致性、历史导出和大规模性能 |
| Excel 导入导出 | B | D/E | src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue；src/netconsole/services/excel_stream_exporter.py；docs/export/ | tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.test.ts；D080 cb0ce3b7c 已进 26d2582af，事务读回校验目标 org_id；已有主线定向结果 63 passed、1 warning，本轮未重跑 | 工程属性显式清除语义、真实 CSV 分布/权限/凭据边界和报表格式待核验；V1 历史批量导入暂缓 |
| 报表与数据库维护工具 | B | E/D | src/netconsole/services/*report*；scripts/storage/；docs/export/ | tests/test_export_*；tests/storage/* | 正式 Electron 入口、追溯和大数据量验收 |
| V1 原始日志、数据库和现场工具 | G | RC | 冻结 github/main；开发根仅有一级元数据观察，生产根未访问 | 冻结源码 SHA 和 v1.5.30 源码版本标记已核实；稳定发布版和现场部署版本待核实；数据库与原始日志未读取 | MR 原始日志、Syslog、MESH、Heartbeat、Timeline、数据库及工具实物清单、校验和、归档位置与恢复演练均未验证；不递归扫描或复制 V1 数据根 |

## 当前判断

- 本次核对 Ground 排空、Channel Busy、Heartbeat、设备配置保存与诊断升级、轨旁 AP XLSX 和 FIT-AP 连接记录。各切片的调用链及原验证范围见 [V2 接管缺口清单](V2-Takeover-Gaps.md#本轮主线证据)。现场验收等级沿用各业务记录。
- Quick Ping Raw 保存与 checkpoint recovery 已进入正式调用链，恢复时精确核验 collection admission。AP 时间轴 Raw 与 AC 资源取消 Raw 已有主线入口和定向验证；History/Raw 全业务消费者、统一时间轴和导出闭环仍未完成。
- P0-19 目标组织 org_id 读回校验已修复；工程属性显式清除、真实 CSV 分布/权限及历史批量数据接入仍未完成。
- 全来源无人值守、轨旁光衰全链路、其他 V1 MR 指标、车辆多来源回放及 Windows、真实设备、长稳仍有缺口。V1 历史数据批量导入继续暂缓，无需等待该项启动 P0 接管。
- V1 代码、数据库、原始日志和现场工具继续只读保留。当前没有达到停止日常生产使用 V1 的退役条件。
