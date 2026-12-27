# V1 / V2 功能接管矩阵

> 本文件是接管盘点和缺口证据，不是 V2 现行开发规范。V1 代码、数据库和固定数据根仅作只读审计对象；当前身份、四库、采集和 Electron 入口以[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)为准。

## 盘点基线

- 盘点日期：2026-12-28。
- V2 正式仓库：D:/study/NetConsole-Workspace/NetConsole。
- V2 正式主线：nc-v2，当前盘点基线为 a9d33cfcc8be1f9c65230b7ce406b3c040973e4f。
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
| FIT-AP 资源与历史证据 | B | C | src/netconsole/services/fit_ap_*；apps/desktop_renderer/src/api/v2FitAp*；V2FitApOpticalPanel.vue | tests/test_fit_ap_*；tests/test_v2_product_trackside_optical_parent_contract.py | 真实设备接入、跨批次历史和现场光衰 |
| 轨旁 AP | B | F | src/netconsole/services/trackside_ap_*；src/netconsole/core/sources/rail_transit/ | tests/test_v2_trackside_*；tests/test_v2_product_trackside_optical_parent_route.py | 站点边界、设备身份冲突和真实全站操作 |
| 交换机和端口 Current | B | F | src/netconsole/services/v2_switch*；src/netconsole/core/v2_switch_port_snapshot.py | tests/test_v2_switch_lldp_product.py；tests/test_v2_product_runtime_switch_ports.py | 现场采集、长期历史分页和异常恢复 |
| LLDP 关联 | B | F | src/netconsole/services/switch_lldp_v2.py；V2SwitchLldpPanel.vue | tests/test_v2_trackside_native_lldp_association.py | 多源身份冲突、真实拓扑和长历史性能 |
| MESH | B | E | src/netconsole/services/mesh_*；src/netconsole/services/mr_mesh_identity_shadow.py | tests/test_ac_mesh_link_*；tests/test_vehicle_mr_* | 真实原始日志、离线回放和现场数据规模 |
| MR 在线与离线分析 | B | E | src/netconsole/services/online_mr_*；src/netconsole/services/vehicle_mr_*；src/netconsole/storage/mr_db.py | tests/test_vehicle_mr_*；tests/test_d31_online_mr_late_raw.py；tests/test_d33_online_mr_main_link_time.py | 大文件流式、原始证据保全和真实车辆数据 |
| Syslog | B | B | src/netconsole/services/v2_syslog_history_replay.py；src/netconsole/storage/v2_syslog* | tests/test_v2_syslog_*；tests/test_v2_product_syslog_* | 真实 UDP、重启恢复、长期写入和 Windows |
| Quick Ping | B | B | src/netconsole/storage/v2_integer_quick_ping.py；apps/desktop_renderer/src/api/v2IntegerUnattended.ts | tests/test_v2_quick_ping_product.py；tests/test_v2_product_quick_ping_* | 多 IP、持续任务和真实网络质量 |
| Heartbeat | B | B | src/netconsole/storage/v2_integer_heartbeat_test.py；V2IntegerHeartbeatView.vue | tests/test_ground_heartbeat_phase2_history.py；tests/test_v2_product_runtime_heartbeat.py | 长期运行、重启恢复和真实现场数据 |
| Timeline / 统一时间轴 | C | E | src/netconsole/core/v2_history_index_scope.py；History、MR 和 MESH 服务 | tests/test_v2_vehicle_history_location.py 及相关 History 测试 | 多源事件、AP 接入区间、车辆和异常的统一回放 |
| 设备诊断 | B | D | src/netconsole/services/diagnostic_download_service.py；V2DeviceDiagnosticPanel.vue | tests/test_diagnostic_*；tests/test_v2_runtime_diagnostics.py | Windows 真实设备、诊断文件和凭据边界 |
| 软件版本 | B | D | src/netconsole/services/device_upgrade_lab.py；V2DeviceSoftwareVersionHistory.vue | tests/test_device_upgrade_lab.py；Renderer 组件测试 | 现场版本读取、升级保护和真实设备 |
| 车辆管理 | C | E | src/netconsole/services/vehicle_*；apps/desktop_renderer/src/api/onlineMr.ts | tests/test_vehicle_mr_* | 车辆基础资料、整数身份和正式管理入口 |
| 车辆通信质量 | C | E | src/netconsole/services/mesh_quality_analysis.py；vehicle_mr_offline_excel_report.py | tests/test_vehicle_mr_reconciliation.py | 统计口径、AP 区间、证据追溯和现场验收 |
| 无人值守 | B | A | src/netconsole/core/v2_collection_scheduler.py；src/netconsole/core/v2_unattended_plan_contract.py | tests/test_ground_* | 全来源统一接管、72 小时长稳和 Windows 实机 |
| History / Raw | B | B | src/netconsole/services/history_store.py；src/netconsole/services/raw_capture.py；history_export_service.py | tests/test_v2_product_tasks_history_exact.py；tests/test_audit_raw_registry_reconciliation.py | 全业务消费者一致性、历史导出和大规模性能 |
| Excel 导入导出 | B | D/E | src/netconsole/services/device_import_export.py；src/netconsole/services/excel_stream_exporter.py；docs/export/ | tests/test_device_import_export.py；tests/test_export_process_framework.py | 真实文件、取消行为、权限和报告格式 |
| 报表与数据库维护工具 | B | E/D | src/netconsole/services/*report*；scripts/storage/；docs/export/ | tests/test_export_*；tests/storage/* | 正式 Electron 入口、追溯和大数据量验收 |
| V1 原始日志、数据库和现场工具 | G | RC | D:/NetConsoleData、D:/NetConsoleData-dev 及 github/main | 数据根清单、版本和运行模式已核实 | 只读清单、校验和、恢复演练和归档介质 |

## 当前判断

- 已具备较完整 V2 原生代码的领域集中在四库、整数身份、设备管理、无人值守、AC/FIT-AP、交换机/LLDP、Syslog、Quick Ping、Heartbeat、MR/MESH、History/Raw 和导出。
- Timeline、车辆管理、车辆质量以及跨来源统一回放按 C 处理，不能因局部页面或测试存在而标记为完整接管。
- 所有 B 项仍需 Windows、真实设备、真实数据或长稳验收。
- G 类资产在 V1 退役前保持只读保留。
