# V2 接管缺口清单

## 使用范围

本清单对应的本地 nc-v2 候选检查点为 71a65eda344953cbe4c47e3fd0ac36539c734668，GitHub nc-v2 为 aa9ebb23220f5bcf1e8e396992ab5b9dffe575ae，本地 ahead 7、未推送。V1 参考为冻结 github/main@3c4c23fd2681a2058f00d69318fce51364ea2234；Workspace 内没有发现独立 V1 checkout。源码版本文件标记 v1.5.30，但稳定发布版和现场部署版未核实。本资料绝对路径为 D:/study/NetConsole-Workspace/NetConsole/docs/development/V2-Takeover-Gaps.md。它依据源码、测试文件与范围受限的数据根一级元数据观察记录产品缺口及未验收边界；本轮相关专项测试 NOT RUN，不把分支状态或测试文件存在当作业务完成。

## P0 缺口

| 编号 | 缺口 | 责任通道 | 代码证据 | 完成条件 | 当前状态 |
| 编号 | 缺口 | 责任通道 | 代码与测试证据 | 完成条件 | 当前状态 |
| P0-01 | Timeline 与多源历史统一回放 | E | src/netconsole/core/v2_history_index_scope.py；src/netconsole/services/online_mr_*；src/netconsole/services/mesh_*；apps/desktop_renderer/src/views/rail-transit/ | 同一时间轴关联 Heartbeat、Quick Ping、Syslog、MESH、MR、AP 接入、车辆和异常，并追溯 Raw | PARTIAL；E080 已把 AP 接入事件加入多来源回放，定向回放测试 68 passed；其他来源统一关联、完整调用链和现场数据验收仍待完成 |
| P0-02 | 车辆管理和车辆通信质量正式产品闭环 | E | src/netconsole/services/vehicle_*；vehicle_mr_offline_excel_report.py | 车辆整数身份、AP 区间、统计口径、导出和原始证据形成 Electron 到数据库闭环 | OPEN |
| P0-03 | 所有成熟采集源接入统一 Owner/Scheduler | A/C/F | src/netconsole/core/v2_collection_engine.py；src/netconsole/core/v2_collection_scheduler.py；src/netconsole/backend/v2_persistent_heartbeat.py；各业务 job/service | 每个长期采集源均有 Owner、Tasks、Raw、Current/History、停止、恢复和归档链路 | PARTIAL；B075 Heartbeat 持久 Current consumer 已集成至 86d92cf32，正式页面读回有对应测试。resident multi-car CT/CW 计划进程重启后的恢复仍未获主线和现场证据确认 |
| P0-04 | 四库跨域一致性验收 | B | src/netconsole/core/v2_integer_identity.py；src/netconsole/services/history_store.py；src/netconsole/storage/v2_* | 设备、任务、批次、Raw、Facts、Current、History 在页面和导出中保持同一整数身份 | PARTIAL |
| P0-05 | AC/FIT-AP 真实采集和接入事件 | C | src/netconsole/services/fit_ap_*；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；tests/test_fit_ap_* | 真实 AC、主备地址、AP 发现、光衰、connection-record 和历史在 Windows 上完成验证 | PARTIAL；V1 connection-record 状态/IP/设备时间已有 Raw、Facts、Current、History、详情和导出代码链；真实设备与现场验收未验证 |
| P0-06 | 交换机、LLDP、轨旁 AP 和光衰真实闭环 | F | src/netconsole/services/switch_lldp_v2.py；src/netconsole/services/trackside_ap_* | 真实设备身份、端口、LLDP、双侧光衰和全站批量操作一致 | PARTIAL |
| P0-07 | History/Raw 全业务消费者闭环 | B/E | src/netconsole/services/raw_capture.py；src/netconsole/services/history_export_service.py | 失败、取消、重试和恢复结果保留 Raw，并可在正式入口查询、回放和导出 | PARTIAL |
| P0-08 | Electron 正式入口覆盖成熟业务 | D/E/F | apps/desktop_electron；apps/desktop_renderer/src/views | 设备、采集、任务、历史、诊断、导出、MR/MESH 通过正式 Electron 入口可用 | PARTIAL |
| P0-09 | Windows 实机与安装升级 | RC/D | apps/desktop_electron；scripts/packaging | Portable、NSIS、首次安装、升级、卸载和用户数据保护完成验证 | NOT VERIFIED |
| P0-10 | V1 历史数据受控读取和未来导入边界 | B/RC | scripts/storage/build_v1_v2_history_import_plan.py；tests/storage/test_build_v1_v2_history_import_plan.py；docs/development/V1-Data-Preservation-Plan.md | 来源身份、目标整数身份和可重复导入计划可审查；历史数据批量导入保持暂缓 | PARTIAL；不读取/迁移生产历史数据；原始资产实物清单、来源身份盘点与受控导入计划验收尚未完成 |
| P0-11 | 全来源无人值守与 Heartbeat Current/计划恢复 | A（计划生命周期）；B（Current） | src/netconsole/backend/v2_product_runtime_admission.py；src/netconsole/backend/v2_product_runtime_heartbeat_recovery.py；src/netconsole/repositories/v2_persistent_heartbeat_facts.py；src/netconsole/backend/v2_persistent_catalog.py；src/netconsole/repositories/v2_persistent_unattended_plan.py；src/netconsole/backend/v2_product_runtime_mr_mesh_recovery.py；apps/desktop_renderer/src/views/rail-transit/GroundNativeStartPlan.vue；tests/test_v2_product_runtime_heartbeat.py；tests/test_v2_saved_unattended_plan_route.py；tests/test_v2_unattended_cycle_owner.py；tests/test_v2_persistent_mr_mesh_link.py | Heartbeat 常驻计划和 Scheduler lease 在进程重启后按精确身份恢复；各来源计划通过统一生命周期控制，并保留 Task/Raw/Current/History 证据 | PARTIAL。Heartbeat Current 读回和 prior 单任务终态恢复已有正式调用链。Saved Plan 可持久读取/写入并需显式启动。未找到 resident multi-car plan/scheduler lease 冷启动恢复调用链。A079 MR/MESH recovery 在本地候选，未推送/GitHub 未集成；专项测试 NOT RUN。现场验证和长稳仍待完成 |
| P0-12 | V1 配置 `save force` 设备写入能力进入 V2 Product | D | V1 `ConfigCollectionView.vue` → `configCollection.ts` → `/api/config-collection/actions/save-force/{preview,confirm}` → `ConfigCollectionWebService` → `config_web_save_force` → `ConfigLifecycleService.save_force`；V2 `ConfigCollectionEntry.vue` → `ConfigCollectionNativeWorkspace.vue` → `/api/v2/integer/catalog/config-snapshot` → `ProductRuntimeConfigSnapshotCoordinator` | `tests/test_config_collection_web_api.py`；`tests/test_config_lifecycle_service.py`；`tests/test_device_command_profile_service.py`；`tests/test_ac_application_job_contract.py`；`ConfigCollectionView.test.ts`；`configDiff.test.ts` | D074 Consumer Audit：V1 旧实现接受去重后的 1–50 个 H3C 当前调试范围设备 ID，预览绑定局点/对象/摘要/有效期，确认令牌单次消费后启动不可逆 Job，设备间写入前检查取消并记录检查点；单设备 `save_force` 固定只执行该命令，将成功/失败 transcript 写旧 Config Raw audit，不生成 saved-configuration 快照。V2 Product Native 只有整数身份只读配置快照 Owner，未注册写入 Task/Owner。可复用契约审计：AC Action Plan 只服务固定的固化 AP/开启远程登录动作，AC 规范明确禁止扩展单独 save-force；Command Profile 校验只允许 `device.sftp.enable` 使用 `controlled_write`。**当前缺少一个明确产品决策**：V2 standalone `save force` 允许的设备 kind 范围，以及写入 Task/Raw/History（尤其发送后结果不确定）应如何持久表达。确认前不接入 V2 设备写入。当前假数据定向验证 Python 155 passed、Renderer 31 passed，未触碰真实设备或真实数据 | OPEN |
| P0-13 | MR 设备软件版本诊断入口接管 | D | V1 `models/device_detail.py`；apps/desktop_renderer/src/views/devices/DeviceManagementInventory.vue；src/netconsole/services/device_upgrade_lab.py；src/netconsole/backend/v2_persistent_device_diagnostic.py | V2 正式设备身份、诊断和版本 History 读取兼容 V1 mobile_router/MR | 代码已集成至 `github/nc-v2@d7b1d91f`；定向 Python 19 passed、Renderer 142 passed；现场设备和 Windows GUI 未验证 |
| P0-14 | 轨旁 AP 全局文本检索 | F | V1 `TracksideApBusinessView.vue`；src/netconsole/core/v2_persistent_trackside_ap.py；apps/desktop_renderer/src/views/rail-transit/TracksideApBusinessView.vue | V2 原生查询与 Excel 导出使用同一文本筛选结果，按 AP/站点/交换机/接口/MAC 检索，并保留整数身份、站点边界 | 已有代码实现，F081 集成；现场全站验收仍未完成 |
| P0-16 | FIT-AP connection-record 事实接管 | C | V1 `services/h3c_ac_collect_service.py`；src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py；apps/desktop_renderer/src/views/ac-management/AcManagementView.vue | V2 原生 refresh 采集 V1 支持的 `display wlan ap all connection-record`，保留 Raw 与 verified Current/History，并由正式 AC/FIT-AP 入口展示/导出 | 既有代码调用链已核实覆盖 V1 当前字段语义；C071 的旧 Raw Fact shape 兼容修正已选择性集成至当前主线并有回归；真实设备未验证 |
| P0-17 | 轨旁 AP 业务光衰异常筛选语义接管 | F | V1 TracksideApBusinessView.vue / is_current_optical_abnormal_row；src/netconsole/backend/v2_persistent_trackside_ap.py；src/netconsole/repositories/v2_persistent_trackside_ap.py；src/netconsole/core/settings.py；src/netconsole/application/rail_transit/v2_trackside_ap_export.py；tests/test_v2_persistent_trackside_ap.py；tests/test_v2_trackside_ap_export.py；tests/test_settings_store_safety.py | 查询和 XLSX 共用同一事实契约，覆盖 Settings 阈值/版本、AP/模块状态、交换机端口状态和精确采集失败，再落实 V1 适用性、链路、失败、模块/无光及阈值谓词 | OPEN。F087 f1dcc2d 本地候选只增加 threshold/version snapshot 读取及 query/export 透传，未集成且未实现 predicate。C072 FIT-AP Current patch-equivalent 已在本地 nc-v2 候选中，与 F087 的 repository/test 文件有交集，需串行审查。专项测试 NOT RUN |
| P0-18 | V1 CT/TC 车辆 MR Current/events 与 V2 Native 历史身份接管 | E | V1 VehicleMrOnlineQueryService / VehicleMrOnlineStore；V2 Static assignments；src/netconsole/backend/v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.ts；tests/test_v2_persistent_vehicle_history.py；apps/desktop_renderer/src/api/v2NativeVehicleHistory.test.ts；apps/desktop_renderer/src/views/rail-transit/NativeVehicleHistory.test.ts | 按精确整数 vehicle/device/address/role/effective interval 建立有界 History read model，保留归属冲突和 Task/Raw 追溯；独立核实可信 MR Current producer | PARTIAL。E081 Native History 已集成。71a65eda 本地候选增加 MR Channel Busy History consumer；增量测试本轮 NOT RUN。MR Current producer、非-Mesh V1 MR 指标和真实车辆数据仍未验证 |
| P0-19 | V1 设备 CSV 续导与字段更新 | D | V1 DeviceImportExportService / DeviceBulkImportService；V2 src/netconsole/services/v2_v1_device_csv_adapter.py；src/netconsole/repositories/v2_persistent_device_import.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.vue；tests/test_v2_device_batch_import.py；tests/test_v2_device_import_workbook.py；apps/desktop_renderer/src/views/devices/DeviceBatchImportDialog.test.ts | 保留精确身份匹配、全批冲突预检、UPDATE_ONLY/UPSERT、空值保留/显式清除和非敏感工程字段，并通过 V2 scope 与事务回读 | PARTIAL。D078 续导位于 github/nc-v2@aa9ebb232。53af57b06 本地候选增加拒绝 V1 设备 ID 创建导入；测试本轮 NOT RUN。V1 历史数据批量导入继续暂缓，且与设备 CSV 导入分开。现场 CSV 分布、权限、凭据边界和报告格式仍未核实 |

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
