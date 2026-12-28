# V2 接管缺口清单

## 使用范围

本清单核对基线为 `github/nc-v2@9b8c83a1dbf5b0fd3bc47ff7dd1d09808354fdac`。V1 参考为冻结 `github/main@3c4c23fd2681a2058f00d69318fce51364ea2234`；源码版本标记为 `v1.5.30`，稳定发布版和现场部署版未核实。本清单依据源码和测试文件记录产品缺口及未验收边界。历史测试结果继续按其原 SHA 与范围理解；Windows、真实设备和现场验收仍未完成。

## P0 缺口

| 编号 | 缺口 | 责任通道 | 代码与测试证据 | 完成条件 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| P0-01 | Timeline 与多源历史统一回放 | E/B | src/netconsole/core/v2_history_index_scope.py；src/netconsole/services/online_mr_*；src/netconsole/services/mesh_*；apps/desktop_renderer/src/components/ground-unattended/GroundNativeCombinedHistory.vue；apps/desktop_renderer/src/api/v2ApConnectionEvidence.ts | 同一时间轴关联 Heartbeat、Quick Ping、Syslog、MESH、MR、AP 接入、车辆和异常，并可从 AP 事件标记精确读取原始报文 | PARTIAL。E080 已把 AP 接入事件加入多来源回放，历史定向回放测试 68 passed。E086（`15f5a8bac`）恢复车辆归属、RTT 与 MR 观测展示，E087（`352816cda`）补齐中英文证据文案。G 线独立核查发现 `GroundNativeCombinedHistory` 显示 AP marker，但未调用现有 `readApConnectionRaw`，所选 marker 还不能在该视图读取原始报文。已排给 B 线下一项；完整关联与现场验收仍待完成。 |
| P0-02 | 车辆管理和车辆通信质量正式产品闭环 | E | src/netconsole/services/vehicle_*；vehicle_mr_offline_excel_report.py | 车辆整数身份、AP 区间、统计口径、导出和原始证据形成 Electron 到数据库闭环 | PARTIAL。E087（`a36dff6c0`）统一车辆质量报表查询与导出的分钟窗口。真实导出、现场数据和完整车辆质量回放待验收。 |
| P0-03 | 所有成熟采集源接入统一 Owner/Scheduler | A/C/F | src/netconsole/core/v2_collection_engine.py；src/netconsole/core/v2_collection_scheduler.py；src/netconsole/backend/v2_persistent_heartbeat.py；各业务 job/service | 每个长期采集源均有 Owner、Tasks、Raw、Current/History、停止、恢复和归档链路 | PARTIAL；Heartbeat Current consumer 已集成，正式页面读回有对应测试。A082 已实现 Heartbeat 常驻计划生命周期及恢复门控；A089 将 RECOVERY_CLAIM 延至预检成功后写入，拒绝时保留原 ACTIVE 意图。其余来源统一接管、真实设备与现场长稳仍待验证 |
| P0-04 | 四库跨域一致性验收 | B | src/netconsole/core/v2_integer_identity.py；src/netconsole/services/history_store.py；src/netconsole/storage/v2_* | 设备、任务、批次、Raw、Facts、Current、History 在页面和导出中保持同一整数身份 | PARTIAL |
| P0-05 | AC/FIT-AP 真实采集和接入事件 | C | src/netconsole/services/fit_ap_*；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；tests/test_fit_ap_* | 真实 AC、主备地址、AP 发现、光衰、connection-record 和历史在 Windows 上完成验证 | PARTIAL。V1 connection-record 状态、IP 和设备时间已有 Raw、Facts、Current、History、详情和导出链路。C076（`26911f5cf`）保留未确认启动返回的 `batchId`，按正式范围回读批次状态；C077（`945c2446e`）由核实的采集证据显示历史光衰 AC ID。真实设备、Windows 和现场仍待验收。 |
| P0-06 | 交换机、LLDP、轨旁 AP 和光衰真实闭环 | F | src/netconsole/services/switch_lldp_v2.py；src/netconsole/services/trackside_ap_* | 真实设备身份、端口、LLDP、双侧光衰和全站批量操作一致 | PARTIAL |
| P0-07 | History/Raw 全业务消费者闭环 | B/E | src/netconsole/services/raw_capture.py；src/netconsole/services/history_export_service.py；src/netconsole/application/rail_transit/v2_machine_transfer.py；apps/desktop_renderer/src/views/rail-transit/QuickPingPage.vue；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistoryTimeline.vue | 失败、取消、重试和恢复结果保留 Raw，并可在正式入口按精确任务/采集身份查询、回放和导出 | PARTIAL。B076 Raw 保存（源 `3db5eb19e`，主线 `5620c8388`）及 B077 精确 admission 恢复（源 `1daf73dec`、主线 `5bb069212` 代码树一致）已进入主线。B081（`1deddd6f7`）通过专用 probe 端点按任务、采集会话、探测序号、采集启动身份和回执摘要读取车辆 Quick Ping Raw。B082（`2edfb8b54`）按操作、设备、地址、角色、任务、会话和回执读取原生 MR Raw。B083（源 `c6b70e4f8`，主线 `505e3ef0e`）在车辆时间线筛选或分页变化时取消失效请求并丢弃过期页和 Raw 响应。全来源覆盖和现场仍待验证。 |
| P0-08 | Electron 正式入口覆盖成熟业务 | D/E/F | apps/desktop_electron；apps/desktop_renderer/src/views | 设备、采集、任务、历史、诊断、导出、MR/MESH 通过正式 Electron 入口可用 | PARTIAL |
| P0-09 | Windows 实机与安装升级 | RC/D | apps/desktop_electron；scripts/packaging | Portable、NSIS、首次安装、升级、卸载和用户数据保护完成验证 | NOT VERIFIED |
| P0-10 | V1 历史数据受控读取和未来导入边界 | B/RC | scripts/storage/build_v1_v2_history_import_plan.py；tests/storage/test_build_v1_v2_history_import_plan.py；docs/development/V1-Data-Preservation-Plan.md | 来源身份、目标整数身份和可重复导入计划可审查；历史数据批量导入保持暂缓 | PARTIAL；不读取/迁移生产历史数据；原始资产实物清单、来源身份盘点与受控导入计划验收尚未完成 |
| P0-11 | 全来源无人值守与 Heartbeat Current/计划恢复 | A（计划生命周期）；B（Current） | src/netconsole/backend/v2_product_runtime_admission.py；src/netconsole/backend/v2_product_runtime_heartbeat_recovery.py；src/netconsole/backend/v2_product_runtime_resident_plan.py；src/netconsole/backend/v2_persistent_unattended.py；src/netconsole/repositories/v2_persistent_heartbeat_facts.py；src/netconsole/backend/v2_persistent_catalog.py；tests/test_v2_product_runtime_resident_plan.py；tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_saved_unattended_plan_route.py；tests/test_v2_unattended_cycle_owner.py；tests/test_v2_product_runtime_syslog.py | Heartbeat 常驻计划和 Scheduler lease 在进程重启后按精确身份恢复；各来源计划通过统一生命周期控制，并保留 Task/Raw/Current/History 证据 | PARTIAL。A082 常驻计划生命周期与 A089 预检后恢复认领已有主线证据。A090（`e17dab18f`）在失败续轮中保留精确本地停止入口；合入后定向 27 Python、4 Renderer 测试通过。全来源统一生命周期、真实设备与长稳仍待完成 |
| P0-12 | V1 配置 `save force` 受控能力进入 V2 Product | D | V1 `ConfigCollectionWebService` → `config_web_save_force` → `ConfigLifecycleService`；V2 `device_command_profile_service.py`、`v2_config_snapshot_schema.py`、`v2_persistent_collection_tasks.py`；对应 `tests/test_device_command_profile_service.py`、`tests/test_v2_config_snapshot_schema.py`、`tests/test_v2_persistent_collection_tasks.py` | 已声明支持类型的正式能力范围和设备角色经核实，Product Owner、用户入口、Task/History/Raw 与现场写入闭环完成 | PARTIAL。V1 最多 50 台 H3C 调试范围设备，预览与确认单次消费，设备间可取消并记录检查点，命令结果保留 Raw 审计。D074 历史定向验证 Python 155 passed、Renderer 31 passed。`073ce7b3f` 明确登记 H3C Comware V7/V9 与 AC、交换机、MR 角色组合的六个 `config-save-force` profiles；`e99378fff` 接入局点关闭时的 `CONFIG_SAVE_FORCE_SCHEMA_V1` 升级、Tasks/History、精确尝试 Raw 和 `UNCONFIRMED` 终态，保存动作没有采集 Facts。用户提供的 V7/V9 使用经验是现场线索，所有已声明支持类型的正式能力范围及现场设备角色仍需核实。D083 Product Owner、用户入口与现场写入闭环待交付。 |
| P0-13 | MR 设备软件版本诊断入口接管 | D | V1 `models/device_detail.py`；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue；src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py | V2 正式设备身份、诊断和版本 History 读取兼容 V1 mobile_router/MR | 代码已集成至 `github/nc-v2@d7b1d91f`；定向 Python 19 passed、Renderer 142 passed；现场设备和 Windows GUI 未验证 |
| P0-14 | 轨旁 AP 全局文本检索 | F | V1 `TracksideApBusinessView.vue`；src/netconsole/core/v2_persistent_trackside_ap.py；apps/desktop_renderer/src/views/rail-transit/TracksideApBusinessView.vue | V2 原生查询与 Excel 导出使用同一文本筛选结果，按 AP/站点/交换机/接口/MAC 检索，并保留整数身份、站点边界 | 已有代码实现，F081 集成；现场全站验收仍未完成 |
| P0-16 | FIT-AP connection-record 事实接管 | C | V1 `services/h3c_ac_collect_service.py`；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；apps/desktop_renderer/src/views/ac-management/AcManagementView.vue | V2 原生 refresh 采集 V1 支持的 `display wlan ap all connection-record`，保留 Raw 与 verified Current/History，并由正式 AC/FIT-AP 入口展示/导出 | 既有代码调用链已核实覆盖 V1 当前字段语义；C071 的旧 Raw Fact shape 兼容修正已选择性集成至当前主线并有回归；真实设备未验证 |
| P0-17 | 轨旁 AP 业务光衰异常筛选语义接管 | F | V1 TracksideApBusinessView.vue / is_current_optical_abnormal_row；src/netconsole/backend/v2_persistent_trackside_ap.py；src/netconsole/repositories/v2_persistent_trackside_ap.py；src/netconsole/core/settings.py；src/netconsole/application/rail_transit/v2_trackside_ap_export.py；apps/desktop_renderer/src/views/rail-transit/NativeSwitchOpticalHistory.vue；tests/test_v2_persistent_trackside_ap.py；tests/test_v2_trackside_ap_export.py；tests/test_settings_store_safety.py | 查询和 XLSX 共用同一事实契约，覆盖 Settings 阈值/版本、AP/模块状态、交换机端口状态和精确采集失败，再落实 V1 适用性、链路、失败、模块/无光及阈值谓词 | PARTIAL。F087 阈值与版本快照及 PathResolver 修复已进入主线。`a960c72e5` 调整适用性、精确 AP 关联、链路断开、采集失败及明确无模块判定。F092（`91aca973e`）按已核验观测戳刷新精确交换机端口光衰及 LLDP 历史，默认光衰窗口推进，手选窗口固定。完整状态分布、XLSX 和现场验收仍待核实。 |
| P0-18 | V1 CT/TC 车辆 MR Current/events 与 V2 Native 历史身份接管 | E | V1 VehicleMrOnlineQueryService / VehicleMrOnlineStore；V2 Static assignments；src/netconsole/backend/v2_persistent_vehicle_history.py；src/netconsole/services/mesh_quality_analysis.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.ts；apps/desktop_renderer/src/views/rail-transit/VehicleQualityHistoryReport.vue | 按精确整数 vehicle/device/address/role/effective interval 建立有界 History read model，保留归属冲突和 Task/Raw 追溯；独立核实可信 MR Current producer | PARTIAL。MR Mesh-Link Dynamic Current producer、停止后的升级/回填与旧 generation 覆盖保护已有主线证据。车辆 Native History 现覆盖 MR Mesh-Link、switch-history、Channel Busy 的精确 Raw 读取；质量报表查询和导出共用分钟范围。E088（源 `f295a9ca3`，主线 `9b8c83a1d`）核验精确车辆 assignment、半开时间窗及 MR 分页游标。独立 V2 报表导出、其他 V1 MR 指标、跨来源车辆回放和真实车辆数据仍待验收 |
| P0-19 | V1 设备 CSV 续导与字段更新 | D | V1 DeviceImportExportService / DeviceBulkImportService；V2 src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue；tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.test.ts | 保留精确身份匹配、全批冲突预检、UPDATE_ONLY/UPSERT、空值保留/显式清除和非敏感工程字段，并通过 V2 scope 与事务回读 | PARTIAL：D078 续导、D079 拒绝 V1 设备 ID 创建导入及 D080 目标组织 org_id 事务回读校验已进入主线，最后一项为源 cb0ce3b7c / 主线 26d2582af；test_device_import_readback_rejects_organization_mismatch 覆盖组织不匹配拒绝。工程字段空值保留，__CLEAR__ 目前只清主/备用地址。历史主线定向结果为 63 passed、1 warning。工程属性清除语义、真实 CSV 分布/权限/凭据边界和报表格式仍未核验。V1 历史数据批量导入继续暂缓。 |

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

1. 先完成 P0-01、P0-02、P0-03 和 P0-04 的生产调用链。
2. 同步推进 P0-05、P0-06 和 P0-07 的真实设备与证据闭环。
3. 完成 P0-08、P0-09 后再评估 V1 停止日常使用的条件。
4. P0-10 保持接口和来源身份准备，不把批量导入作为当前研发门禁。
