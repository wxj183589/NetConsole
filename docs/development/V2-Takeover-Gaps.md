# V2 接管缺口清单

## 使用范围

本清单原盘点基线为 `nc-v2@c81b6adf53109bd6c37b2ec0a1c604ff6a0581f0`。C086 和 E097 已按本地与 GitHub 独立回读一致的 `nc-v2@67340cf6407aaedf848517aad34b8a9d3e2160f5` 补录。F103、A100、B095 的本轮证据按 nc-v2@9600cd0aca37d743aeee77709f803bdefb8d2aff 核对。V1 参考为冻结 `github/main@3c4c23fd2681a2058f00d69318fce51364ea2234`；源码版本标记为 `v1.5.30`，稳定发布版和现场部署版未核实。本清单依据源码和测试文件记录产品缺口及未验收边界。历史测试结果继续按其原 SHA 与范围理解；Windows、真实设备和现场验收仍未完成。

## P0 缺口

| 编号 | 缺口 | 责任通道 | 代码与测试证据 | 完成条件 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| P0-01 | Timeline 与多源历史统一回放 | E/B | src/netconsole/core/v2_history_index_scope.py；src/netconsole/services/online_mr_*；src/netconsole/services/mesh_*；apps/desktop_renderer/src/components/ground-unattended/GroundNativeCombinedHistory.vue；apps/desktop_renderer/src/api/v2ApConnectionEvidence.ts；src/netconsole/backend/v2_ap_connection_history.py | 同一时间轴关联 Heartbeat、Quick Ping、Syslog、MESH、MR、AP 接入、车辆和异常，并可从 AP 事件标记精确读取原始报文 | PARTIAL。E080 已把 AP 接入事件加入多来源回放。B085（主线 `adb84d674`）已在地面组合时间轴接入 AP marker 的精确 Raw 读取，Renderer 104 项及后端 14 项定向测试通过。E086（`15f5a8bac`）恢复车辆归属、RTT 与 MR 观测展示，E087（`352816cda`）补齐中英文证据文案。B089（`3b9f082d6`）补充已核证 Quick Ping 探针 Raw 预览。其他来源的完整关联、回放、导出与现场验收仍待完成。 B095（072d2b66e）在地面历史回放中核验 Heartbeat 原生 Raw 的精确回执与负载摘要。 |
| P0-02 | 车辆管理和车辆通信质量正式产品闭环 | E | src/netconsole/services/vehicle_*；vehicle_mr_offline_excel_report.py；apps/desktop_renderer/src/views/rail-transit/NativeVehicleQualityHistory.vue | 车辆整数身份、AP 区间、统计口径、导出和原始证据形成 Electron 到数据库闭环 | PARTIAL。E087（`a36dff6c0`）统一车辆质量报表查询与导出的分钟窗口。E097 已接通正式车辆质量历史查询。独立 V2 报表导出仍缺产品级持久 Export Tasks、可复用 Artifact 和保存授权绑定。Windows GUI、现场数据和完整车辆质量回放待验收。 |
| P0-03 | 所有成熟采集源接入统一 Owner/Scheduler | A/C/F | src/netconsole/core/v2_collection_engine.py；src/netconsole/core/v2_collection_scheduler.py；src/netconsole/backend/v2_persistent_heartbeat.py；各业务 job/service | 每个长期采集源均有 Owner、Tasks、Raw、Current/History、停止、恢复和归档链路 | PARTIAL；Heartbeat Current consumer 已集成，正式页面读回有对应测试。A082 已实现 Heartbeat 常驻计划生命周期及恢复门控；A089 将 RECOVERY_CLAIM 延至预检成功后写入，拒绝时保留原 ACTIVE 意图。其余来源统一接管、真实设备与现场长稳仍待验证。A100（5b5763a68）在 Catalog 重启后保留精确 STOP_REQUESTED 意图，旧 launch 的停止确认仍需对应计划的排空证据。 |
| P0-04 | 四库跨域一致性验收 | B | src/netconsole/core/v2_integer_identity.py；src/netconsole/services/history_store.py；src/netconsole/storage/v2_* | 设备、任务、批次、Raw、Facts、Current、History 在页面和导出中保持同一整数身份 | PARTIAL |
| P0-05 | AC/FIT-AP 真实采集和接入事件 | C | src/netconsole/services/fit_ap_*；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.vue；tests/test_fit_ap_*；apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.test.ts | 真实 AC、主备地址、AP 发现、光衰、connection-record 和历史在 Windows 上完成验证 | PARTIAL。V1 connection-record 状态、IP 和设备时间已有 Raw、Facts、Current、History、详情和导出链路。普通 FIT-AP 顶层设备写入及导入被拒绝，资源由 AC 发现管理。C076（`26911f5cf`）保留未确认启动返回的 `batchId`，C077（`945c2446e`）以核实采集证据显示历史光衰 AC ID。C082（主线 `e49183f79`）补充 AC/FIT-AP 历史 Raw 保存，包含取消回执，并在保存前校验任务会话绑定。C083（`b97eb2468`）在 AC 详情显示主备地址和连接记录的匹配、缺失、拒绝、解析失败及未采集状态。C084（`2b3f67d80`）接入任务中心连接记录命令回显，按原 task/session/receipt 核证，覆盖已退役地址。C085（`ce82b4120`、`d9da919b9`）仅在可选连接记录读取超时时保留主资源，其他异常继续走原失败处理。C086 已在 AC 采集快照 XLSX 导出逐 AP 匹配证据。真实设备、Windows 和现场仍待验收。 |
| P0-06 | 交换机、LLDP、轨旁 AP 和光衰真实闭环 | F | src/netconsole/services/switch_lldp_v2.py；src/netconsole/services/trackside_ap_* | 真实设备身份、端口、LLDP、双侧光衰和全站批量操作一致 | PARTIAL。F103（fd8d66f7d）在正式轨旁 AP 状态汇总核验 LLDP Raw，并在身份歧义计算中保留被拒观察的 MAC。 |
| P0-07 | History/Raw 全业务消费者闭环 | B/E | src/netconsole/services/raw_capture.py；src/netconsole/services/history_export_service.py；src/netconsole/application/rail_transit/v2_machine_transfer.py；apps/desktop_renderer/src/components/ground-unattended/GroundNativeCombinedHistory.vue；apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.vue；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.vue；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistoryTimeline.vue | 失败、取消、重试和恢复结果保留 Raw，并可在正式入口按精确任务/采集身份查询、回放和导出 | PARTIAL。B076 Raw 保存（源 `3db5eb19e`，主线 `5620c8388`）及 B077 精确 admission 恢复（源 `1daf73dec`、主线 `5bb069212` 代码树一致）已进入主线。B081（`1deddd6f7`）通过专用 probe 端点按任务、采集会话、探测序号、采集启动身份和回执摘要读取车辆 Quick Ping Raw。B082（`2edfb8b54`）按操作、设备、地址、角色、任务、会话和回执读取原生 MR Raw。B083（源 `c6b70e4f8`，主线 `505e3ef0e`）在车辆时间线筛选或分页变化时取消失效请求并丢弃过期页和 Raw 响应。B085（主线 `adb84d674`）在地面组合时间轴从 AP marker 精确读取 Raw。C082（主线 `e49183f79`）支持保存已取消 AC 资源的 Raw 回执，并在写出前核对任务会话身份。B089（`3b9f082d6`）通过精确探针端点预览地面组合历史中的 Quick Ping Raw，切换范围时取消旧请求。E093（`0479e7053`）统一归档 MR Channel Busy 的查询、分页与 XLSX 半开窗。B090（`3b191a2d9`）清理失效的 Heartbeat 历史 Raw 及在途响应。C084（`2b3f67d80`）补任务中心 AC 连接记录 Raw 回显。B086（`47e17b13d`）已进入主线并支持按运行与接收时间导出停机副本 Heartbeat。全来源覆盖、导出闭环和现场仍待验证。B095（072d2b66e）为地面 Heartbeat 历史回放接入精确回执及 Raw 负载摘要校验，区分原生采集、Machine Return 和副本证据。 |
| P0-08 | Electron 正式入口覆盖成熟业务 | D/E/F | apps/desktop_electron；apps/desktop_renderer/src/views | 设备、采集、任务、历史、诊断、导出、MR/MESH 通过正式 Electron 入口可用 | PARTIAL |
| P0-09 | Windows 实机与安装升级 | RC/D | apps/desktop_electron；scripts/packaging | Portable、NSIS、首次安装、升级、卸载和用户数据保护完成验证 | NOT VERIFIED。ROG 现有 Windows 解包候选的 Product、Backend 和 Renderer 元数据绑定 `77890dd018894c4ef64957aefb6802468f822bf5`。以下主线切片仅有源码级定向验收。当前主线的正式 Windows 包、GUI、安装升级与现场验证待完成。 |
| P0-10 | V1 历史数据受控读取和未来导入边界 | B/RC | scripts/storage/build_v1_v2_history_import_plan.py；tests/storage/test_build_v1_v2_history_import_plan.py；docs/development/V1-Data-Preservation-Plan.md | 来源身份、目标整数身份和可重复导入计划可审查；历史数据批量导入保持暂缓 | PARTIAL；不读取/迁移生产历史数据；原始资产实物清单、来源身份盘点与受控导入计划验收尚未完成 |
| P0-11 | 全来源无人值守与 Heartbeat Current/计划恢复 | A（计划生命周期）；B（Current） | src/netconsole/backend/v2_product_runtime_admission.py；src/netconsole/backend/v2_product_runtime_heartbeat_recovery.py；src/netconsole/backend/v2_product_runtime_resident_plan.py；src/netconsole/backend/v2_persistent_unattended.py；src/netconsole/repositories/v2_persistent_heartbeat_facts.py；src/netconsole/backend/v2_persistent_catalog.py；tests/test_v2_product_runtime_resident_plan.py；tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_saved_unattended_plan_route.py；tests/test_v2_unattended_cycle_owner.py；tests/test_v2_product_runtime_syslog.py | Heartbeat 常驻计划和 Scheduler lease 在进程重启后按精确身份恢复；各来源计划通过统一生命周期控制，并保留 Task/Raw/Current/History 证据 | PARTIAL。A082 常驻计划生命周期与 A089 预检后恢复认领已有主线证据。A090（`e17dab18f`）在失败续轮中保留精确本地停止入口；合入后定向 27 Python、4 Renderer 测试通过。A094（`f5e014cfe`）仅停止本 Ground 计划持有的 MR/MESH cycle ID，并按该 ID 核验排空。B090（`3b191a2d9`）保护切换历史范围后的 Heartbeat Raw 预览。A095（`0db368fe5`）已进入主线并恢复未派发任务的取消排空。全来源统一生命周期、真实设备与长稳仍待完成 |
| P0-12 | V1 配置 `save force` 受控能力进入 V2 Product | D | V1 `ConfigCollectionWebService` → `config_web_save_force` → `ConfigLifecycleService`；V2 `device_command_profile_service.py`、`v2_config_snapshot_schema.py`、`v2_persistent_collection_tasks.py`、`apps/desktop_electron/scripts/persistent-catalog-launch.mjs`；对应 `tests/test_device_command_profile_service.py`、`tests/test_v2_config_snapshot_schema.py`、`tests/test_v2_persistent_collection_tasks.py`、`apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs` | 已声明支持类型的正式能力范围和设备角色经核实，Product 页面、Owner、Task/History/Raw 与现场写入闭环完成 | PARTIAL。V1 最多 50 台 H3C 调试范围设备，预览与确认单次消费，设备间可取消并记录检查点，命令结果保留 Raw 审计。D083（主线 `74bd6bf42`）已将受控保存接入 Electron Owner；主线 Product Profile 精确登记 H3C Comware V7/V9 与 AC、交换机、MR 角色组合的六个 `config-save-force` profiles（见 `device_command_profile_service.py`）。配置快照升级、Tasks/History、精确尝试 Raw 和 `UNCONFIRMED` 终态已有主线证据，保存动作不采集 Facts。D084 Product 页面、IPC 与结构化超时排空恢复，以及 D085 旧站点 V2 Schema 升级入口已进入主线。Windows 与真实设备写入仍待验收。 |
| P0-13 | MR 设备软件版本诊断入口接管 | D | V1 `models/device_detail.py`；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue；src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py | V2 正式设备身份、诊断和版本 History 读取兼容 V1 mobile_router/MR | 原诊断接管代码在 `d7b1d91f` 的定向结果为 Python 19、Renderer 142 项通过。D086（`c81b6adf5`）接入设备诊断与软件版本 Schema 升级，D085/D086 主线定向复验通过。Windows GUI、真实局点数据库升级和真实设备未验收。 |
| P0-14 | 轨旁 AP 全局文本检索 | F | V1 `TracksideApBusinessView.vue`；src/netconsole/backend/v2_persistent_trackside_ap.py；apps/desktop_renderer/src/views/rail-transit/TracksideApBusinessView.vue；apps/desktop_electron/src/shared/validation.ts | V2 原生查询与 Excel 导出使用同一文本筛选结果，按 AP/站点/交换机/接口/MAC 检索，并保留整数身份、站点边界 | PARTIAL。F081 已接入原生文本查询，Backend XLSX 接收 `query` 和 `planning_state`，Renderer 导出也传递这两个字段。F098（`94bcbc959`）补齐 Electron 对 `query` 和 `planning_state` 的校验，正式跨页 XLSX 已贯通，主线定向复验通过。现场全站验收仍待完成。 |
| P0-16 | FIT-AP connection-record 事实接管 | C | V1 `services/h3c_ac_collect_service.py`；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；apps/desktop_renderer/src/views/ac-management/AcManagementView.vue | V2 原生 refresh 采集 V1 支持的 `display wlan ap all connection-record`，保留 Raw 与 verified Current/History，并由正式 AC/FIT-AP 入口展示/导出 | 既有代码调用链已核实覆盖 V1 当前字段语义；C071 的旧 Raw Fact shape 兼容修正已选择性集成至当前主线并有回归。C083（`b97eb2468`）明确 AC 详情的连接记录证据状态，C084（`2b3f67d80`）提供原采集任务的连接记录命令回显。C086 在快照保留命令结果，并为命令可解析时的逐 AP 匹配输出 TRUE/FALSE。未采集、失败或无法解析时留空。逐次接入事件时间轴和真实设备仍待验收。 |
| P0-17 | 轨旁 AP 业务光衰异常筛选语义接管 | F | V1 TracksideApBusinessView.vue / is_current_optical_abnormal_row；src/netconsole/backend/v2_persistent_trackside_ap.py；src/netconsole/repositories/v2_persistent_trackside_ap.py；src/netconsole/core/settings.py；src/netconsole/application/rail_transit/v2_trackside_ap_export.py；apps/desktop_renderer/src/views/rail-transit/NativeSwitchOpticalHistory.vue；tests/test_v2_persistent_trackside_ap.py；tests/test_v2_trackside_ap_export.py；tests/test_settings_store_safety.py | 查询和 XLSX 共用同一事实契约，覆盖 Settings 阈值/版本、AP/模块状态、交换机端口状态和精确采集失败，再落实 V1 适用性、链路、失败、模块/无光及阈值谓词 | PARTIAL。F087 阈值与版本快照及 PathResolver 修复已进入主线。`a960c72e5` 调整适用性、精确 AP 关联、链路断开、采集失败及明确无模块判定。F092（`91aca973e`）按已核验观测戳刷新精确交换机端口光衰及 LLDP 历史，默认光衰窗口推进，手选窗口固定。`010f4fba1` 已在原生列表落实 `optical_anomaly_only`。F097（`81b7691ce`）将查询页 Settings 版本传至下载校验和 XLSX Backend，版本漂移返回 409，主线定向复验通过。F098（`94bcbc959`）完成跨页文本与规划筛选。F099（`f80035fca`）已进入主线并让列表与跨页 XLSX 共用仅异常判定，并要求与查询页相同的光衰 Settings 版本。完整状态分布和现场验收仍待核实。 |
| P0-18 | V1 CT/TC 车辆 MR Current/events 与 V2 Native 历史身份接管 | E | V1 VehicleMrOnlineQueryService / VehicleMrOnlineStore；V2 Static assignments；src/netconsole/backend/v2_persistent_vehicle_history.py；src/netconsole/services/mesh_quality_analysis.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleQualityHistory.vue | 按精确整数 vehicle/device/address/role/effective interval 建立有界 History read model，保留归属冲突和 Task/Raw 追溯；独立核实可信 MR Current producer | PARTIAL。MR Mesh-Link Dynamic Current producer、停止后的升级/回填与旧 generation 覆盖保护已有主线证据。车辆 Native History 现覆盖 MR Mesh-Link、switch-history、Channel Busy 的精确 Raw 读取；质量报表查询和导出共用分钟范围。E088（源 `f295a9ca3`，主线 `9b8c83a1d`）核验精确车辆 assignment、半开时间窗及 MR 分页游标。E093（`0479e7053`）将归档 Channel Busy 的半开时间窗贯通查询、分页和 XLSX，E094（`49f727a2e`）已进入主线并修复原生 Channel Busy 采集 Owner 与 Raw 接线。E097 按局点及启动身份、车辆地址分配和半开接收时间窗读取 Quick Ping 与 Heartbeat 并分页。独立 V2 报表导出、其他 V1 MR 指标、跨来源车辆回放和真实车辆数据仍待验收。 |
| P0-19 | V1 设备 CSV 续导与字段更新 | D | V1 DeviceImportExportService / DeviceBulkImportService；V2 src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue；tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.test.ts | 保留精确身份匹配、全批冲突预检、UPDATE_ONLY/UPSERT、空值保留/显式清除和非敏感工程字段，并通过 V2 scope 与事务回读 | PARTIAL：D078 续导、D079 拒绝 V1 设备 ID 创建导入及 D080 目标组织 org_id 事务回读校验已进入主线，最后一项为源 cb0ce3b7c / 主线 26d2582af；test_device_import_readback_rejects_organization_mismatch 覆盖组织不匹配拒绝。工程字段空值保留，__CLEAR__ 目前只清主/备用地址。历史主线定向结果为 63 passed、1 warning。工程属性清除语义、真实 CSV 分布/权限/凭据边界和报表格式仍未核验。V1 历史数据批量导入继续暂缓。 |

## 本轮主线证据

以下代码和测试已从对应提交核实。测试结果按原执行范围保留，文档更新未重跑产品测试。现场验收状态见上表。

| 切片 | 主线提交 | 正式调用与定向测试位置 |
| --- | --- | --- |
| A094 | `f5e014cfe` | [Ground Catalog](../../src/netconsole/backend/v2_persistent_catalog.py) 按已登记周期调用 [MR/MESH Owner](../../src/netconsole/backend/v2_product_mesh_cycle.py) 停止及排空，[混合计划测试](../../tests/test_v2_ground_mixed_batches.py) 覆盖周期隔离。 |
| E093 | `0479e7053` | [归档入口](../../apps/desktop_renderer/src/views/rail-transit/GroundArchiveWmeshSwitches.vue) 向 [通用历史面板](../../apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.vue) 传递固定窗，[归档入口测试](../../apps/desktop_renderer/src/views/rail-transit/RailHistoryV2NativeWmesh.test.ts) 与 [历史面板测试](../../apps/desktop_renderer/src/views/devices/V2CollectionHistoryPanel.test.ts) 覆盖读取、分页和导出。 |
| C083 | `b97eb2468` | [AC 详情](../../apps/desktop_renderer/src/views/ac-management/AcManagementView.vue) 消费既有 FIT-AP 证据字段，见 [AC 行为测试](../../apps/desktop_renderer/src/views/ac-management/AcManagementView.behavior.test.ts)。 |
| B089 | `3b9f082d6` | [地面组合历史回放](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.vue) 复用已核证的 Quick Ping Raw 读取入口，见 [回放测试](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.test.ts)。 |
| F097 | `81b7691ce` | [轨旁 AP 原生页](../../apps/desktop_renderer/src/views/rail-transit/TracksideApBusinessView.vue) 将 Settings 版本传过 [Electron 下载校验](../../apps/desktop_electron/src/shared/validation.ts)，[Backend 导出](../../src/netconsole/backend/v2_persistent_trackside_ap.py) 校验版本后生成 XLSX。H 在该主线 SHA 复验 [下载校验](../../apps/desktop_electron/tests/backend-download.test.ts) 57 项通过，Renderer 206 项通过，Python（含 [XLSX 测试](../../tests/test_v2_trackside_ap_export.py)）105 项通过、1 项跳过。两端类型及 diff 检查通过。L4 架构检查 5/12 失败，失败报告未命中本次 8 个文件，完整 L4 消费者验证和现场验收待完成。 |
| B090 | `3b191a2d9` | [Heartbeat 历史页](../../apps/desktop_renderer/src/views/rail-transit/HeartbeatPage.vue) 清理失效预览、取消在途读取，并约束保存回执的作用范围。主线 Renderer 148 项通过，包括 [历史页面](../../apps/desktop_renderer/src/views/rail-transit/HeartbeatPage.test.ts)、Heartbeat API、导出审计、Heartbeat 视图、保存交互与原生 Syslog。vue-tsc 通过。 |
| F098 | `94bcbc959` | [Electron 下载校验](../../apps/desktop_electron/src/shared/validation.ts) 接入全局文本与规划筛选，复用 [Backend XLSX](../../src/netconsole/backend/v2_persistent_trackside_ap.py) 查询。主线 Electron 118、Renderer 206 项通过，[Python XLSX](../../tests/test_v2_trackside_ap_export.py) 14 项通过、1 项跳过。两端类型检查通过。 |
| C084 | `2b3f67d80` | [任务中心](../../apps/desktop_renderer/src/views/job-center/PersistentTaskHistory.vue) 通过 [精确 Raw 读取入口](../../apps/desktop_renderer/src/api/v2CollectionHistory.ts) 核证原会话及回执，预览已登记命令的回显，覆盖已退役地址。主线 Renderer 150 项通过，Python 任务历史和 AC Raw-first 15 项通过，vue-tsc 通过。 |

### 后续主线切片

以下切片已进入主线。定向验证按各次实际基线记录，Windows 和现场验收待完成。

| 切片 | 主线提交 | 代码和测试证据 |
| --- | --- | --- |
| A095 | `0db368fe5` | [有限采集恢复](../../src/netconsole/backend/v2_product_runtime_ssh_drain.py) 修复未派发任务取消写入失败后的排空，见 [交换机 LLDP 回归](../../tests/test_v2_product_runtime_switch_lldp.py)。 |
| E094 | `49f727a2e` | [MR Channel Busy 采集路由](../../src/netconsole/backend/v2_persistent_mr_mesh_link.py) 接入 Runtime Owner 和 Raw，见 [MR 原生采集测试](../../tests/test_v2_persistent_mr_mesh_link.py)。 |
| B086 | `47e17b13d` | [停机副本 Catalog](../../src/netconsole/backend/v2_persistent_copy_catalog.py) 按运行及接收时间导出 Heartbeat，见 [无人值守历史导出测试](../../tests/test_v2_unattended_history_export.py)。 |
| D084 | `feb2875c3`、`288b20257` | [产品配置页](../../apps/desktop_renderer/src/views/config-collection/ConfigCollectionNativeWorkspace.vue) 通过 Electron 接入受控保存。结构化超时保留任务和会话，恢复原 Owner 排空。定向证据见 [Electron 保存配置测试](../../apps/desktop_electron/tests/config-save-force.test.ts)。 |
| D085 | `d5bf0cb4b` | [Electron 产品入口](../../apps/desktop_electron/src/main/persistent-catalog-entry.ts) 支持旧站点设备配置保存 Schema 升级，见 [启动合约测试](../../apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs)。 |
| D086 | `c81b6adf5` | [Electron 产品入口](../../apps/desktop_electron/src/main/persistent-catalog-entry.ts) 增加设备诊断与软件版本 Schema 升级入口。源分支 `0565f7f9a` 定向结果为 Node 64 PASS/13 SKIP、Electron Shell 19 PASS、Python 32 PASS/1 依赖警告、Renderer 16 PASS、Electron 类型 PASS。D085/D086 在主线 `c81b6adf5` 的定向复验为 Launcher 34 PASS、13 项既有平台或可执行路径条件跳过，Electron 33 PASS，Python Schema 19 PASS，Electron tsc 与 diff 检查通过。Windows GUI、真实局点数据库升级和设备未验收。 |
| F099 | `f80035fca` | [轨旁 AP XLSX](../../src/netconsole/application/rail_transit/v2_trackside_ap_export.py) 复用光衰异常谓词，要求匹配查询页光衰设置版本，见 [XLSX 测试](../../tests/test_v2_trackside_ap_export.py)。 |
| C085 | `ce82b4120`、`d9da919b9` | [AC/FIT-AP 采集](../../src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py) 仅在可选连接记录读取发生 `ReadTimeout` 后保留主资源。验证范围见 [Capture 测试](../../tests/test_v2_persistent_fit_ap_resources_capture.py) 和 [Runtime 测试](../../tests/test_v2_product_runtime_ac_resources.py)。 |
| C086 | `441a7ce4c`、`1bb9b6b1c` | [产品快照导出](../../src/netconsole/backend/v2_persistent_fit_ap_resources.py) 读取已提交的地址范围 Current，并使用 [XLSX 生成器](../../src/netconsole/application/rail_transit/v2_fit_ap_inventory_export.py) 保留原列契约。末列记录逐 AP 匹配。主线 [Runtime 定向复验](../../tests/test_v2_product_runtime_ac_resources.py) 为 33 PASS、1 SKIP。 |
| E097 | `d602d7f66`、`67340cf64` | [正式历史页](../../apps/desktop_renderer/src/views/rail-transit/RailHistoryV2View.vue) 通过 [车辆通信质量查询](../../apps/desktop_renderer/src/views/rail-transit/NativeVehicleQualityHistory.vue) 读取 [原生车辆地址分配历史索引](../../src/netconsole/backend/v2_persistent_vehicle_history.py)。[页面测试](../../apps/desktop_renderer/src/views/rail-transit/NativeVehicleQualityHistory.test.ts) 和 [正式入口测试](../../apps/desktop_renderer/src/views/rail-transit/RailHistoryV2NativeWmesh.test.ts) 覆盖调用。源分支 `72a3210fd` 的 Renderer 75 PASS、Python 48 PASS、Vue 类型检查 PASS。H 在主线 `67340cf64` 复验 Renderer 五套 90 PASS、Python 直接及相邻消费者 22 PASS，0 FAIL、0 SKIP，Vue 类型和 diff 检查通过。Windows GUI、真实设备和数据未验收。 |
| F103 | fd8d66f7d9fd9808a46c8d492bb6868a88598894 | [轨旁 AP 状态汇总](../../src/netconsole/backend/v2_persistent_trackside_ap.py) 核验 LLDP Raw。[关联计算](../../src/netconsole/repositories/v2_persistent_trackside_ap.py) 保留被拒观察中的 MAC 参与身份歧义判定。[Python 定向复验](../../tests/test_v2_trackside_native_lldp_association.py) 所在范围 113 passed、0 skipped。 |
| A100 | 5b5763a6896b9703706456e814e911ddf694a2a0 | [Catalog 停止恢复](../../src/netconsole/backend/v2_persistent_catalog.py) 在重启时保留精确 STOP_REQUESTED，旧 launch 的停止确认须有对应计划的排空证据。[常驻计划测试](../../tests/test_v2_product_runtime_resident_plan.py) 所在范围由 I 线复验，23 passed、0 skipped。 |
| B095 | 072d2b66ea7d8f29c3dce167669e91d021222ebc | [地面历史回放](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.vue) 经 [History API](../../apps/desktop_renderer/src/api/v2IntegerHistoryIndex.ts) 调用 [Heartbeat 证据端点](../../src/netconsole/backend/v2_persistent_history_index.py)，核验精确回执及负载摘要，区分原生采集、Machine Return 和副本。[Python 定向复验](../../tests/test_v2_persistent_history_index.py) 10 passed、144 deselected，另有一条 Starlette/httpx 弃用警告。[Renderer 定向复验](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.test.ts) 4 files、175 passed。 |

- `ce82b4120` 的 A095、E094、C085 等交叉回归为 123 项通过、1 项跳过。A095 补充消费者回归为 51 项通过、11 项跳过，E094 补充回归 32 项通过。C085 最终版 `d9da919b9` 独立定向 46 项通过、1 项跳过。
- D084/D085 定向 Electron 90 项通过、Node 31 项通过及 13 项跳过、Renderer 207 项通过、Python 51 项通过及 11 项跳过，两端类型通过。B086 定向 9 项通过。F099 定向 Python 14 项通过、1 项跳过。架构检查的 5/12 项既有失败未命中本批生产路径。

### `44b268033` 核对的正式调用链

| 切片 | P0 缺口 | 源码与定向证据 |
| --- | --- | --- |
| B110 `0fbc813d9` | P0-07 | [地面历史回放](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.vue) 为已核证的单地址 Syslog 记录提供 Raw 预览，通过 [Syslog Raw 客户端](../../apps/desktop_renderer/src/api/v2CopySyslogHistory.ts) 检查回执、字节长度和摘要。切换筛选条件时取消旧请求。[Renderer 用例](../../apps/desktop_renderer/src/components/ground-unattended/GroundNativeHistoryPlayback.test.ts) 覆盖预览和失败重试。 |
| C098 `8a51b0c2e` | P0-05 | [FIT-AP 历史读回](../../src/netconsole/backend/v2_persistent_fit_ap_resources.py) 使用 [状态事件投影](../../src/netconsole/application/rail_transit/v2_fit_ap_snapshot_events.py)。前后快照的已知序列号冲突时记录 `AP_SERIAL_CONFLICT`，跳过该状态事件。[持久资源测试](../../tests/test_v2_persistent_fit_ap_resources.py) 覆盖拒绝及冲突原因。 |
| A109 `44b268033` | P0-03、P0-05 | [AC 批次 Owner](../../src/netconsole/backend/v2_product_runtime_ac_resources.py) 在原生 SSH 关闭未确认时保留 Scheduler 和 Raw 资源，核证同一任务的终态后才完成停机确认。[AC Runtime](../../tests/test_v2_product_runtime_ac_resources.py)、[任务历史](../../tests/test_v2_product_tasks_history_exact.py) 和 [Catalog 停机](../../tests/test_v2_persistent_catalog.py) 的 4 个正式提交定向用例通过，使用合成数据。 |

三项切片仍沿用各自 P0 缺口的 PARTIAL 状态。Windows、真实设备和现场接管均待核验。

A112 已进入主线 `9af0632f8`，对应 P0-03、P0-05，均为 PARTIAL。[地面无人值守入口](../../apps/desktop_renderer/src/views/rail-transit/GroundNativeEntry.vue)可从当前窗口手工启停 AC 资源周期，[AC 资源 Owner](../../src/netconsole/backend/v2_product_runtime_ac_resources.py)在周期等待和停机未确认时拒绝单次采集准备，已有单次准备也会阻止地面周期准入。排空确认后可重新准备。[运行时用例](../../tests/test_v2_product_runtime_ac_resources.py)核验两轮 Task、Raw 和 History，拒绝请求时无新增 Task 或 Raw，A112 当时只覆盖手工启停。后续 A113（`560c903a4`）已接通 AC 资源保存计划、原轮次排空和冷恢复。Windows GUI、真实设备和现场长稳待验。

### 交换机保存计划与采集恢复

通过 GitHub 回读核对至 `nc-v2@78ae18539f30d3867afa4ac0e83b4c8b05b52c72`。以下为对应提交的定向结果，关联缺口仍为 PARTIAL。

| 切片 | 主线提交 | 正式调用与定向证据 |
| --- | --- | --- |
| B127 | `1411e9a17` | P0-03、P0-07。[Ground 常驻计划](../../src/netconsole/backend/v2_product_runtime_resident_plan.py)经原启动关闭凭证核验后，允许 Quick Ping、Heartbeat、Syslog 混合计划从已认领的中断状态继续，保留原 Syslog Raw。[Python 定向验收](../../tests/test_v2_product_runtime_resident_plan.py) 26 项通过。旧构建无法解释新增的重复认领转换，正式产品升级与回退矩阵待验。 |
| E130 | `68e2421f8` | P0-07。[任务历史仓储](../../src/netconsole/repositories/v2_persistent_collection_tasks.py)在原生退出已确认且原任务、会话与回执匹配时，允许从任务中心及闭合副本回读 MR 切换历史和 Channel Busy 的失败 Raw。[Python 定向验收](../../tests/test_v2_persistent_mr_mesh_link.py) 14 项、Renderer 4 项通过。 |
| F128 | `faf143181` | P0-03、P0-04、P0-06。Static 15 保存并冷读有序交换机 LLDP 和端口目标，经[目标端点复核](../../src/netconsole/backend/v2_ground_switch_cycle.py)后可在 Ground 显式启动。F128 当时仍拦截交换机目标的常驻恢复。F131 后续新增常驻计划与原轮次绑定，跨启动自动续跑仍关停。[Python 定向验收](../../tests/test_v2_saved_unattended_plan_route.py) 57 项、Electron 13 项、Renderer 58 项与 Vue 类型检查通过。 |
| A123 | `e48e589bc` | P0-03、P0-06。[Ground 停止入口](../../src/netconsole/backend/v2_persistent_catalog.py)续停时根据最新排空凭证结算原交换机轮次。[Python 定向验收](../../tests/test_v2_ground_switch_launch.py) 19 项通过，覆盖端点、错误代次和混合 Heartbeat。 |
| D117 | `57d035a64` | P0-03、P0-04。[配置批采预检](../../src/netconsole/backend/v2_product_config_batch.py)将已确认地址传到共享准备入口，凭据核验期间 CSV 改绑会在分配 Task、会话、来源绑定及 Raw 之前拒绝旧地址，也不会发 SSH。[Python 定向验收](../../tests/test_v2_product_config_batch.py) 8 项通过。AC/MESH 聚合计数另有基线失败，本切片未重跑该用例。 |
| E125 | `5f98b1701` | P0-07。[正式 MR 页面](../../apps/desktop_renderer/src/views/rail-transit/NativeMrRealtimeWorkspace.vue)续页失败后保留同一会话的上一已核证页，可用原轮次游标重试。切站取消旧请求。[Renderer 定向验收](../../apps/desktop_renderer/src/views/rail-transit/NativeMrRealtimeWorkspace.integration.test.ts) 4 个文件 36 项通过，Vue 类型检查通过。 |
| C114 | `78ae18539` | P0-05、P0-16。[FIT-AP 接入事件投影](../../src/netconsole/application/rail_transit/v2_fit_ap_snapshot_events.py)在前一或当前快照存在共享物理 MAC 时，标记身份冲突并跳过该状态事件，原 Raw 仍可下载。[Python 定向验收](../../tests/test_v2_persistent_fit_ap_resources.py) 58 项通过。 |

### 主线续录

下列生产切片已从 GitHub 主线回读至 `e6ca0905fc33df65b093be566aa5157b6fea9cdb`。本次文档更新依据对应源码和定向证据。接管矩阵仍为 16 项 B、5 项 C，另有 1 项 G 归档资产。

| 业务 | 正式主线证据 | 剩余验收 |
| --- | --- | --- |
| Ground 统一采集和交换机常驻计划 | `3fc2c9898` 在冷启动时结算原已派发任务，`3d99982c2` 持久化精确轮次与端点。`c2300a78b` 将已保存交换机目标绑定 cycle ID 和原轮次证据，贯通常驻启动、停止和撤销。见 [交换机常驻逻辑](../../src/netconsole/backend/v2_product_runtime_resident_plan.py)及[定向用例](../../tests/test_v2_product_runtime_resident_plan.py)。 | 含交换机目标的计划仍禁止在新启动中自动续跑。待验证真实设备与多来源长稳。 |
| Ground 多来源停止和 Syslog | `def8d270d` 独立确认各来源停止，`83f7fdf6e` 允许 MR 周期复用精确核对的独立 Syslog 监听。`e0b213e74` 在周期轮间核对原监听端点、状态和丢失证据，失效后停止续轮并保留原 Raw。见[正式入口](../../src/netconsole/backend/v2_persistent_catalog.py)和[定向用例](../../tests/test_v2_product_runtime_syslog.py)。 | 全来源统一运行、多轮现场异常及长稳。 |
| 采集任务排空和回读 | `1eab8aab0` 保留 Heartbeat 事实写入失败的原 Raw，`8d5bb1b5b` 等待原任务回读后确认排空，`b63ebcda8` 保留 Quick Ping 清理失败的停止证据。`1e0aa3e52` 关闭后补写光衰任务索引，`d57cbd9fc` 保留父任务未排空时的 AC Raw，`522c16deb` 和 `4bdaad4d0` 加固 AC 与 FIT-AP 子采集关闭及原任务回读。 | 快慢来源混合排空、现场光衰和 Windows。 |
| 静态身份与地址复用 | `3ec9f703d` 复核车辆关联的精确 MR 地址，`8f76bf3bd` 恢复本机采集来源登记的原待提交意图。`61544bd08` 和 `ffa05ee0c` 隔离退役地址复用前后的轨旁 AP 观测，并保留全局 MAC 歧义。 | 真实基础资料和跨业务四库一致性。 |
| MR 历史及 Raw | `65d41322a` 在冷启动按原在线 MR 轮次保全 Raw，`3e50941e4` 补齐较旧 History 时保留已有 Current，`6198b0e5` 保留 MR/MESH 归档翻页失败前的核证页面和 Raw。见[原生历史用例](../../tests/test_v2_persistent_mr_mesh_link.py)及[归档页用例](../../apps/desktop_renderer/src/views/rail-transit/RailHistoryV2NativeWmesh.test.ts)。 | 真实大日志、全时间窗跨来源回放与长期运行。 |
| AC/FIT-AP 接入证据 | `1bcbb35e8` 支持按完整 MAC 查询旧 AC 的已登记地址连接记录。`5afb3ba62` 在已知型号和软件版本证据匹配的端点上可选采集 AP 主备切换报表，沿既有任务保留原始命令回显。见[AC 管理业务说明](../rail-transit/AC_MANAGEMENT.md)及[AC 原生采集用例](../../tests/test_v2_product_runtime_ac_resources.py)。 | 完整接入事件时间轴、全站身份连续性和真实设备验收。 |
| FIT-AP 同名身份和 WMESH 报告地址 | `f176e30db` 阻止已退役同名 FIT-AP 观测串入新设备详情。`e6ca0905f` 为首次核证入库的本机 WMESH 报告绑定采集时整数设备、地址及原回执，独立显示当时角色。旧 Fact 和回传数据继续保留原角色未知。已有 V2 局点可在停机备份后加空表，保留旧数据。见 [AP 接入证据读取](../../src/netconsole/backend/v2_ap_connection_history.py)及[旧库升级用例](../../tests/test_v2_product_closed_config_upgrade.py)。 | 定向用例覆盖本机史料、旧库与回滚。Machine Return 的真实联调用例在升级前后的共同基线均于保存 Syslog listener 时返回 409，回传链待复验。 |

V1 退役准备已启动，按只读归档保护代码、数据库、原始日志及必要工具。现场 V1 停用、末次采集和写入待核验。批量历史导入继续暂缓。V2 仍需完成全来源无人值守、真实设备和数据、Windows 正式安装与 GUI、长稳验收。

## 历史验证记录

- 早期候选基线 11-file suite 为 393 passed、11 failed，11 项失败在固定干净 aa9 基线的相同节点复现。F087 定向为 167 passed、1 skipped，Renderer 4 files 为 10 passed，vue-tsc PASS。
- C072 FIT-AP 光衰续导 Current 校验源 `c47b96709` 与主线 `a0551e19d` 的 patch-id 一致（另有等价提交 `65d452788`）。C 线在 `c4da08c7` 上的 `test_v2_machine_transfer_optical_current_recovery.py` 和 `test_v2_product_runtime_optical.py` 共 42 passed、1 warning。
- E087 在 `352816cda` 的定向验证为 Renderer 7 files、59 passed，Vue 类型检查通过；真实导出与 Windows GUI 未验证。A090 在 `e17dab18f` 合入后 27 Python、4 Renderer 定向测试通过。Ground 扩大回归中的 8 项失败在同基线复现。
- B083 合入后 `505e3ef0e` 的 Renderer 定向为 29 passed。E088 合入后 `9b8c83a1d` 的定向为 Python 62 passed、Renderer 59 passed，Vue 类型和 diff 检查通过。

## P1 验收缺口

- 低配置 Windows 启动、局点切换、历史查询、原始落地和导出性能基线。
- 72 小时及更长时间的无人值守、采集、历史查询和后台归档长稳。
- 网络中断、设备超时、数据库锁冲突、异常退出、系统重启、磁盘不足、任务取消和停止归档恢复。
- 重复采集、重复导入、跨局点污染、失败结果覆盖 Current 和残留连接的验证。
- V2 调用链已经替代的 V1 旧实现识别、迁移和回归。

## 当前最高优先级

1. 优先完成统一采集引擎和 Owner/Scheduler，再验收四库跨域一致性。对应清单 P0-03、P0-04。
2. 依次推进基础业务、MESH/MR 采集与回放、AC/FIT-AP 接入事件和全来源无人值守，按本清单对应业务缺口验收。
3. 主体业务成熟后推进正式产品与 Windows 验收，最后完善车辆质量指标和报表。
4. P0-10 保留历史来源身份与接口准备，批量导入继续暂缓。
