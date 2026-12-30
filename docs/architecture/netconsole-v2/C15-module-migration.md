# NetConsole V2-C / C15：34 项模块迁移清单

**核对范围**：NetConsole NC。沿用 V2-A 的全部 34 项迁移决策和验收准则。原产品基线 `997037d270301037cef49354e115b9f97dfe5dd4`，8.6 冻结点 `b8ae8de9`，V2-B `c2f3e023`，本表基础代码证据点 `5eed9389`，分源及隔离产品证据追加核对至 `6ce6b09b`，每项按注明提交单独验收。

**来源**：V2-A 交付附件 `NetConsole-V2-Module-Mapping.xlsx`，工作表「模块迁移」第 6–39 行。文件 SHA-256：`3da49822ca05e0a2f64dc2e1fb107519eedd6eea49932c7dc7fa9a2231b633f3`。M01–M34 仅为本表行号，保持原工作表顺序，不是 C 阶段编号。处置统计：KEEP 6、REUSE 13、REFACTOR 13、REPLACE 0、DEPRECATE 2。

- **迁移决策**是长期意图，不是删除或切换授权。“旧路径”列继续列出 V2-A 各层证据；列中路径是同一业务域的位置，不保证彼此直接调用。
- **当前接入**和**旧路径**独立：隔离接入/局部接入不等于生产替换；底座或相邻证据更不等于模块完成。范围内没有模块完成默认生产切换，没有本次获准移除的新旧实现。
- **确认边界**：云端/Linux 隔离 Backend、指定合成数据与模拟设备；只有标出的入口和证据。没有现场、Windows/Electron 安装态、真实正式库、全采集源迁移或发布结论。本表也不关闭 10 号线独立 SHA 风险。
- **滚动更新**：新切片必须同时登记实际调用入口、隔离和兼容边界、证据、未完成事项及撤除旧实现的条件。新代码存在、静态扫码通过或离线实验并不等于已接入。

## 34 项台账

| ID | 原模块 | 决策 / 优先级 | C 阶段证据 | 旧路径与保留状态（仓库根相对路径） | 原验收准则 |
|---|---|---|---|---|---|
| M01 | 设备管理与设备档案 | REUSE / P1 | **底座相邻证据**：[C00](#c00) 可读精确设备绑定；原设备管理详情、分页和历史未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/deviceManagement.ts`<br>`src/netconsole/backend/api/device_management_router.py`<br>`src/netconsole/services/device_management_web_service.py` | 相同局点设备详情、分页、历史变更两次保留逐项对账 |
| M02 | 设备采集／批量诊断 | REFACTOR / P0 | **局部接入**：[C02](#c02) 验证轨旁 H3C 采集分支（M09）；设备任务中心的独立 LLDP 已接入 [C10](#c10)；一般批量操作未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/deviceOperations.ts`<br>`src/netconsole/backend/api/device_operations_router.py`<br>`src/netconsole/services/h3c_collect_service.py` | 每条已完成响应先落盘并关联任务；后续失败仍可重放 |
| M03 | SSH/Telnet 终端 | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/terminal.ts`<br>`src/netconsole/backend/api/terminal_router.py`<br>`src/netconsole/services/terminal_workspace.py` | 普通会话、退出清理、直连与 Relay 分路径验证 |
| M04 | 组织、线路拓扑 | REUSE / P0 | **底座相邻证据**：[C00](#c00) Static 已挂产品只读入口，组织、线路拓扑调用链未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/railInfrastructure.ts`<br>`src/netconsole/backend/api/rail_infrastructure_router.py`<br>`src/netconsole/repositories/rail_infrastructure_repository.py` | station/depot/parking_yard 覆盖，不按名称强并 |
| M05 | 轨道基础资料、关系 | REFACTOR / P0 | **底座相邻证据**：[C00](#c00) Static 设备身份可读，不等于轨道关系、基础资料或轻量包切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/railTransitBaseData.ts`<br>`src/netconsole/backend/api/rail_transit_base_data_router.py`<br>`src/netconsole/services/rail_transit/base_data_query_service.py` | 独立从机修改与主机轻量包跨版本升级，冲突保留 |
| M06 | AP 布点与工程设计 | KEEP / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/railApDesign.ts`<br>`src/netconsole/backend/api/rail_ap_design_router.py`<br>`src/netconsole/repositories/ap_design_repository.py` | 方向与区间分开；重复里程保留多解，历史设计版本可查 |
| M07 | AC 管理和 FIT-AP 资源 | REFACTOR / P0 | **相邻证据**：[C08](#c08) 仅 AC Mesh-Link 手动/驻留轮询，[C09](#c09) 接入直连 FIT-AP 的光学/LLDP，未切换一般 AC 资源管理或 FIT-AP 发现。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/acManagement.ts`<br>`src/netconsole/backend/api/ac_management_router.py`<br>`src/netconsole/services/ac/ac_resource_service.py` | 本机发现的 FIT-AP 在主机无 ID 时可保留；显式部分状态 |
| M08 | AC MESH Link | REUSE / P1 | **隔离接入**：[C08](#c08) 实际手动和常驻 worker 经注入逐命令落地，默认产品装配未启用。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/acMeshLink.ts`<br>`src/netconsole/backend/api/ac_mesh_link_router.py`<br>`src/netconsole/services/ac/mesh_link_archive_reader.py` | 接收/设备时间分离，同刻多记录不覆盖 |
| M09 | 轨旁 AP 业务与光衰 | REFACTOR / P0 | **隔离接入**：[C02](#c02) H3C 交换机逐命令落地；[C11](#c11) 单交换机、单光口历史重放；[C09](#c09) 有直连 FIT-AP 光功率/LLDP 证据；普通业务投影和旧导出未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/tracksideApBusiness.ts`<br>`src/netconsole/backend/api/trackside_ap_business_router.py`<br>`src/netconsole/services/rail_transit/trackside_optical_collection.py` | 无 AC/交换机一侧不能补测量值，部分成功/库写失败可复算 |
| M10 | 无人值守生命周期 | REFACTOR / P0 | **隔离接入**：[C03](#c03) 真实后端和 Vue 模式入口，含显式合成 STANDARD 预览、一个有限纯采集任务内的分源状态；默认 STANDARD 仍走原 supervisor，隔离能力不自动启用。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/groundUnattended.ts`<br>`src/netconsole/backend/api/ground_unattended_router.py`<br>`src/netconsole/services/ground_unattended/supervisor.py` | 多源独立，原始封段失败不得报成功；后台解析不挡停止 |
| M11 | Quick Ping | REUSE / P0 | **隔离接入**：[C04](#c04) 实际 Quick Ping worker 可注入进程输出回执；未切换后端默认构造、旧历史查询或其他 Ground Ping 路径。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/groundUnattended.ts`<br>`src/netconsole/backend/api/ground_unattended_router.py`<br>`src/netconsole/services/ground_unattended/quick_ping.py` | 主备独立，重复导入不新增，历史 JSON 与采样帧分型 |
| M12 | Heartbeat | REUSE / P0 | **隔离接入**：[C05](#c05) 实际驻留原生分片在隔离 STANDARD/COLLECT_ONLY 接入原文回执和正常停止封段；不是独立真实设备运行或 Heartbeat 离线投影。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/groundUnattended.ts`<br>`src/netconsole/backend/api/ground_unattended_router.py`<br>`src/netconsole/services/ground_unattended/heartbeat_supervisor.py` | GAP 不是实测丢包；区分结构化历史和 stdout |
| M13 | Syslog | REFACTOR / P0 | **隔离接入**：[C06](#c06) 真实接收路径先保存 TCP/UDP 应用载荷；[C11](#c11) 一个固定应用载荷通过实际 Ground 离线路径投影到 TEST History。旧实时查询、默认任务及生产保留策略未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/groundUnattended.ts`<br>`src/netconsole/backend/api/ground_unattended_router.py`<br>`src/netconsole/services/ground_unattended/syslog_runtime.py` | TCP/UDP 不混淆，收包/设备时间分别保留，解析坏行不丢证据 |
| M14 | 历史归档/回放 | REFACTOR / P0 | **局部接入**：[C00](#c00) 观测元数据读取及 [C11](#c11) 单光口与单条固定 Syslog 证据的独立 History 重放；旧 History V2 图表/归档及跨源查询未迁移。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/groundUnattended.ts`<br>`src/netconsole/backend/api/ground_unattended_router.py`<br>`src/netconsole/services/ground_unattended/history_v2_archive.py` | 使用同站实际重建库；视口分页、取消、缺口、峰值不被稀释 |
| M15 | 车载 MR 在线/离线会话 | REFACTOR / P0 | **局部接入**：[C07](#c07) 实际切换历史逐命令确认原文；在线/离线会话重建与 Channelbusy 未切换。车载 MESH repeat 流另见 M16 的隔离接入，不代表默认会话已迁移。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/onlineMr.ts`<br>`src/netconsole/backend/api/online_mr_router.py`<br>`src/netconsole/services/online_mr/query_service.py` | 双地址、重试及无观测分开；时间窗和数据来源可追溯 |
| M16 | MR 原始 MESH 日志 | REUSE / P0 | **隔离接入**：[C07](#c07) 实际车载 MESH repeat 流保存解码片段，旧历史重建/默认持续采集未切换。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/meshAnalysis.ts`<br>`src/netconsole/backend/api/mesh_analysis_router.py`<br>`src/netconsole/services/mesh_source_rebuild_service.py` | 已支持/未知格式分别保留原文；解析器重建后相同事实可对账 |
| M17 | 车辆主备映射与在线信息 | REUSE / P0 | **相邻证据**：[C04](#c04) 独立主备逻辑通道，及 [C05](#c05) 分片固定目标清单；不迁移车辆 MR 归属和历史对账。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/vehicleMrOnline.ts`<br>`src/netconsole/backend/api/vehicle_mr_online_router.py`<br>`src/netconsole/services/rail_transit/vehicle_mr_reconciliation.py` | 区分 IP、MR、无线链路和点位，未确认关系不猜 |
| M18 | 通信质量模型 | REFACTOR / P1 | **局部产品改进，未迁移完整模型**：[D13](D13-mesh-physical-ap-scope.md) 为当前 MESH 会话 AP 信号统计增加已匹配物理 MAC 精确范围，未确认的 AP 禁止作为指定设备打开历史。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/meshAnalysis.ts`<br>`src/netconsole/backend/api/mesh_analysis_router.py`<br>`src/netconsole/services/mesh_quality_analysis.py` | 现有 MESH 质量规则并非完整跨源车辆×AP 模型；要逐样本回溯来源 |
| M19 | 任务中心、队列与结果 | REFACTOR / P0 | **局部接入**：[C00](#c00) 只读 Tasks 回执，[C03](#c03) 独立运行状态/停止 API 和隔离耐久登记，[C11](#c11) 部分异步链路；旧任务中心未切换，运行登记和停机恢复并非所有来源可用。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/tasks.ts`<br>`src/netconsole/backend/api/job_center_router.py`<br>`src/netconsole/services/job_center/task_application_service.py` | 采集/落地/解析分状态，异常退出与恢复幂等，取消不中断已持久化事实 |
| M20 | 多局点/导入导出 | REFACTOR / P0 | **局部隔离证据**：[C00](#c00) 单站、路径及跨站拒绝；[C14/C16](C14-native-sealed-transfer.md) 可本地导出并独立核验已封段的原生 V2 Raw 文件。原站点包、8.6 Bundle 兼容、接收端产品导入和多电脑交换尚未接入。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/siteStorage.ts`<br>`src/netconsole/backend/api/site_storage_router.py`<br>`src/netconsole/services/lightweight_site_database.py` | 轻量包三方升级、从机现场事实不清空；逐字段读取而非仅数行 |
| M21 | 配置采集/Netconfig | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/configCollection.ts`<br>`src/netconsole/backend/api/config_collection_router.py`<br>`src/netconsole/services/config_collection_web_service.py` | 别丢配置原始响应；按类型保留归档，权限和路径不跨局点 |
| M22 | 文件管理、SFTP 与诊断导出 | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/fileManagement.ts`<br>`src/netconsole/backend/api/file_management_router.py`<br>`src/netconsole/services/file_management_service.py` | 独立传输预算、失败重试/续传、禁止覆盖用户原件 |
| M23 | 轨旁报表、Excel/WPS | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/tracksideApBusiness.ts`<br>`src/netconsole/backend/api/wps_sync_router.py`<br>`src/netconsole/services/wps_trackside_ap_sync.py` | 原生 Excel/WPS 分开取证；明细、口径、唯一设备可回到原始事实 |
| M24 | 网络工具、计算与扫描 | KEEP / P2 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/networkTools.ts`<br>`src/netconsole/backend/api/network_tools_router.py`<br>`src/netconsole/services/network_tools` | 保持既有工具交互；测试只用离线 fixture 不启动探测 |
| M25 | 本机流量工具 | KEEP / P2 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/traffic.ts`<br>`src/netconsole/backend/api/traffic_router.py`<br>`src/netconsole/services/traffic` | 本机能力保持；退役的远端代理不随迁移恢复 |
| M26 | 本地网络服务 | KEEP / P2 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/localNetworkServices.ts`<br>`src/netconsole/backend/api/local_network_services_router.py`<br>`src/netconsole/services/local_network_services` | 不因其他业务页切换启动服务；退出无遗留 |
| M27 | 系统配置、版型与升级 | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/systemSettings.ts`<br>`src/netconsole/backend/api/system_settings_router.py`<br>`src/netconsole/services/settings_application_service.py` | 局点隔离、安装/便携配置边界；兼容读取、不能连接正式库 |
| M28 | 运行维护与诊断 | REUSE / P1 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/systemMaintenance.ts`<br>`src/netconsole/backend/api/system_maintenance_router.py`<br>`src/netconsole/application/system_maintenance.py` | 有界诊断和清理可追溯，不含凭据/现场包 |
| M29 | 库升级及回滚 | REFACTOR / P0 | **底座相邻证据**：[C00](#c00) 隔离数据库读取，非产品升级/回退入口；不操作正式库。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/databaseUpgrades.ts`<br>`src/netconsole/backend/api/database_upgrade_router.py`<br>`src/netconsole/services/database_upgrade` | 隔离重建后逐行校验和撤回，禁止正式库迁移 |
| M30 | 命令参考与业务日志 | KEEP / P2 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/commandReference.ts`<br>`src/netconsole/backend/api/command_reference_router.py`<br>`src/netconsole/services/command_reference_application_service.py` | 旧深链按日志页重定向，保存原语义 |
| M31 | 系统工具目录 | KEEP / P2 | **未切换**：无本检查点可核实的新产品调用链。 | 保留（默认或兼容）<br>`apps/desktop_renderer/src/api/externalTools.ts`<br>`src/netconsole/backend/api/system_settings_router.py`<br>`src/netconsole/services/external_tool_service.py` | 保留工具位置与外部程序边界；不触发外部进程 |
| M32 | 独立旧 Syslog 工作区 | DEPRECATE / P2 | **旧入口兼容**：旧 Syslog 深链仍重定向到地面无人值守 Syslog 标签；[C03](#c03) 调整入口组件，不建立独立工作区，也不删除旧书签。 | 保留旧链接兼容<br>`apps/desktop_renderer/src/router/routes.ts`<br>`AGENTS.md` | 保留旧书签兼容，不新建双权威工作区 |
| M33 | 历史远端执行 Agent | DEPRECATE / P2 | **禁止恢复**：未变更只保留本地能力的旧边界；不是 V2 远端执行任务。 | 仅保留历史兼容边界<br>`apps/desktop_renderer/src/router/routes.ts`<br>`AGENTS.md` | 保留历史字段只读，禁止重新开放远端执行 |
| M34 | 完整跨源通信质量模型（V2 新目标） | REFACTOR / P1 | **未达产品目标**：现有指标为基础；没有完整跨源模型及端到端血缘。 | 现有局部能力保留；无旧版完整实现<br>`src/netconsole/services/mesh_quality_analysis.py` | 发送量加权、有效经过、覆盖率与源丢失分离；原始观测可回执 |

## 产品调用链与替换条件

以下路径均相对仓库根。箭头表示代码中的实际调用或明确的依赖注入。未接入默认构造器的适配器明确标注；测试用的模拟 transport 不是现场验收。

### C00

- **入口与新路径**：`src/netconsole/backend/api/v2_isolated_repository.py:create_isolated_v2_app` → `src/netconsole/backend/api/v2_product_repository_router.py` 的站点只读路由 → `src/netconsole/services/v2_product_repository.py:ProductRepositoryReader` → `src/netconsole/repositories/v2_shadow.py:Shadow`。独立环回 Backend 提供四域版本、Static 身份绑定、Tasks 阶段回执、Dynamic 投影和 History/Catalog 观测元数据。另一路 `command_evidence` 验证 C02 Raw 制品，只返回有限元数据，按产品局点键供独立只读核对；不得据此推导生产局点的稳定 UUID。
- **旧路径与后续**：不改设备管理、任务中心、历史/API 的既有查询权威。Catalog 摘要不等于读验 Raw。后续须逐业务切换读路径，确保站点和格式兼容、旧缺失语义、查询性能及可回退，再考虑撤除旧 DAO。
- **证据**：`97fdf517`、`b177c115`、`4809aa87`、`16dfcf39`；`tests/test_v2_product_repository_api.py`；复核 [C00](../../development/v2-c00-product-reader.md)。

### C02

- **旧入口到新实现**：`src/netconsole/services/rail_transit/trackside_ap_update_job.py:run_trackside_ap_optical_update` 调用 `src/netconsole/services/rail_transit/trackside_optical_collection.py:collect_trackside_optical`。显式隔离配置下，该入口的 `_collect_one_target` → `src/netconsole/adapters/trackside_switch.py:H3CTracksideSwitchAdapter.collect`，使用 `src/netconsole/services/netmiko_connection.py` 的现有连接并通过 `src/netconsole/core/command_observation.py` 合同提交 `src/netconsole/services/h3c_command_journal.py:IsolatedH3CJournal`。逐命令确认早于下一次采集/后续解析，已确认项不因后续失败而撤回。保存的是解码后的 CLI 文本，不是 SSH 或 Telnet 线上字节。
- **旧路径与后续**：环境开关不启用时回到原代码。业务入口、接口/光功率/LLDP 解析保留；不表示原设备操作批量路由、普通终端、ZTE、AC 和直连 FIT-AP 都已使用该过程。继续核对相同真实业务字段、每协议失败边界、存储耐久性与回退；不得把测试 journal 当跨所有采集源的 Raw 权威。
- **证据**：`00369154`；`tests/test_v2c_h3c_command_capture.py`；复核 [C02](../../development/V2-C02-H3C-command-capture.md)。

### C03

- **旧入口到新实现**：`apps/desktop_renderer/src/router/routes.ts` 的 `ground-unattended` → `apps/desktop_renderer/src/views/rail-transit/GroundUnattendedEntry.vue` → `apps/desktop_renderer/src/views/rail-transit/GroundExecutionModes.vue`/原 `GroundUnattendedView.vue`。模式面板使用 `apps/desktop_renderer/src/api/groundUnattended.ts` → `src/netconsole/backend/api/ground_unattended_router.py` 的 `GET /execution-modes`、`POST /start`、`GET /execution-runs/{run_id}`、`POST /execution-runs/{run_id}/stop`（地面无人值守路由前缀）→ `src/netconsole/services/ground_unattended/application_service.py:GroundUnattendedApplicationService`。`src/netconsole/backend/api/main.py:create_app` 显式注入 `src/netconsole/application/rail_transit/v2_ground_wiring.py:GroundV2Wiring`，进入 `src/netconsole/core/v2_collection_engine.py:CollectionEngine.execute` 和相应隔离能力；绑定同一产品局点及 V2 权威站点。状态/停止仅对额外配置且已登记的受管任务生效，不能借用原任务 ID。
- **旧路径与后续**：无 V2 能力注入的 STANDARD 仍走原 supervisor；非标准模式无能力即拒绝，不回落到真实采集。显式注入 `src/netconsole/services/v2_ground_run_registry.py:GroundRunRegistry` 后，`GroundV2Wiring._start` 使用有界异步任务登记和协作停止，应用关闭时尝试协作停止和排空；进程重启将此前未终态任务标为失败并说明中断，不恢复 transport。未配置 registry 时仍是有限请求工作。旧全局任务中心、生产任务续跑和所有模式长期监控未接入。不以模拟采集源替代各源真实适配器迁移。
- **新增隔离能力**：显式 `isolated_v2:true` 的 STANDARD 预览执行有限合成样本，先持久化，再由 C11 异步 worker 解析和投影；不调用原 supervisor。另在一个实际 Ground 受管 COLLECT_ONLY 作业内通过 `v2_multi_source_capture.py` 注册和同时运行两个有限合成来源，分别报告已持久化和封段，聚合时不冒充单个总封段。该验收使用模拟输入，不等同默认调度所有实际采集源。
- **证据**：`14ab277c`、`8f598557`、`1daa86a2`、`67a5e217`、`9f315a5d`、`bf9f1037`、`33f54bb6`、`065eecab`、`44d454ab`、`26731cb3`、`6ce6b09b`；`tests/test_v2c_ground_run_registry.py`、`tests/test_v2c_ground_mode_api.py`、`tests/test_v2c_product_ground_wiring.py`、`apps/desktop_renderer/src/views/rail-transit/GroundExecutionModes.test.ts`；复核 [C03](../../development/V2-C03-product-ground-wiring.md)。

### C04

- **旧入口到新实现**：`src/netconsole/backend/api/ground_unattended_router.py:start_quick_ping` → `src/netconsole/services/ground_unattended/application_service.py:GroundUnattendedApplicationService.quick_ping_start` → `src/netconsole/services/ground_unattended/quick_ping.py:QuickPingService.start/_run_target`。显式注入 `src/netconsole/services/ground_unattended/quick_ping_v2.py:QuickPingV2Output` 后，实际 `src/netconsole/core/ping/fping_v5_runner.py:run_fping_v5_json` 原字节回调先经 C01 逐条确认，再进入原 STANDARD 解析，或在 COLLECT_ONLY 跳过解析。保留诊断行、CRLF 和非法 UTF-8；类型为 fping 合并 stdout/stderr，不是 ICMP 原始帧，更不是历史 JSON。主备分别建流。
- **旧路径与后续**：使用真实 worker 和进程读取逻辑，测试用模拟原生进程；默认 app 装配未注入 Quick Ping V2 sink。原业务写入、查询与默认工具启动兼容。还需受控 composition、完整 Catalog 与离线投影、长时磁盘预算、Windows/旧版行为与现场验收。其他 Ground Ping 不因此迁移。
- **证据**：`45dd1aa6`；`tests/test_v2_quick_ping_product.py`。

### C05

- **旧入口到新实现**：`src/netconsole/services/ground_unattended/supervisor.py:GroundUnattendedSupervisor` 注入 Heartbeat V2 → `src/netconsole/services/ground_unattended/heartbeat_supervisor.py:HeartbeatSupervisor._tick` → `src/netconsole/services/ground_unattended/fleet_ping.py:FleetPingSupervisor._start_worker` → `src/netconsole/core/ping/fping_v5_runner.py:run_fping_v5_json`；`src/netconsole/services/ground_unattended/heartbeat_v2.py:HeartbeatV2Output` 按分片固定 roster、Generation、收取顺序提交原进程输出。混合分片原记录不会伪标某一主备身份；解析后的各地址业务身份仍分开。
- **旧路径与后续**：隔离 STANDARD 和 COLLECT_ONLY；普通应用默认不启用。纯采集不展开业务解析/投影，优雅停止核对已确认前缀。驻留 OFFLINE_REPLAY、按地址重新封段及统一 Catalog 未完成。旧结构化 Heartbeat 历史与新进程输出分型，未知/缺口与实际丢包仍需分别验收。
- **证据**：`5eed9389`、`a75c98a6`；`tests/test_v2_heartbeat_product.py`；复核 [C05](../../development/V2-C05-Heartbeat-native-output.md)。

### C06

- **旧入口到新实现**：`src/netconsole/services/ground_unattended/syslog_runtime.py:SyslogUdpReceiver.start` 的 UDP 接收和同文件 `_GroundTcpHandler`（复用 `src/netconsole/services/local_network_services/protocols.py:SyslogTcpHandler`）→ `SyslogUdpReceiver._enqueue_frame` → `src/netconsole/services/ground_unattended/syslog_v2.py:BoundSyslogCapture.commit`。在 POSIX 私有 TEST、明确禁止生产写入、回环绑定并显式注入配对能力时，先验证 TCP/UDP 负载的作用域和持久化收据，再进入 STANDARD 既有解析；COLLECT_ONLY 不启原业务投影及临时解析落盘。原始证据是应用负载，不是包含传输头的抓包；TCP 长度和行定界各自保存约定字节，不把截断冒充完整记录。
- **旧路径与后续**：默认运行不启用。仍需验证生产吞吐、背压下 UDP 的实际丢失、持续任务和收据写入策略、Windows 持久性及原 Syslog 网页历时行为。模拟 socket/对端不代表现场验收。
- **证据**：`9db2ff40`；`tests/test_v2_syslog_product.py`；复核 [C06](C06-syslog-application-capture.md)。

### C07

- **旧入口到新实现**：`src/netconsole/services/online_mr/collection_service.py` 的周期收集 → `OnlineMrCollector.run_once` 的切换历史分支 → `src/netconsole/services/online_mr/v2_switch_history.py`。测试使用既有解析器及模拟连接；实际选中的地址角色决定 Raw 作用域。时钟与切换历史都是已解码 CLI 文本；未确认命令不冒充记录，不向下一次普通任务自动扩展。
- **旧路径与后续**：实际车载 MESH repeat 流的 `NetmikoShellConnection.run_repeat_stream` 在 normalize/拆行和 legacy 业务前确认 `CLI_STREAM_FRAGMENT`，不冒充完整消息或 SSH 原始字节。尚需自动轮转、持久 GAP，以及实际跨源/长期验证；MR 实时 Channelbusy 和 MESH 历史归档未切换。
- **证据**：`9073f006`、`61691f8c`；`tests/test_v2c_mr_switch_history_capture.py`；复核 [C07](C07-mr-switch-history.md) / [C07b](C07b-vehicle-mesh-repeat.md)。

### C08

- **旧入口到新实现**：`src/netconsole/services/ac/mesh_link_refresh_service.py:AcMeshLinkRefreshWorkerService.execute` 和 `src/netconsole/services/ac/mesh_link_resident_polling_service.py:AcMeshLinkResidentPollingWorkerService.execute` → `src/netconsole/services/ac/mesh_link_refresh_service.py:AcMeshLinkSnapshotCollector.collect` → 注入 `src/netconsole/services/ac/mesh_link_v2.py:MeshLinkV2Capture` → `src/netconsole/storage/v2_collection_file_raw.py:FileReceiptSink`。保留时钟、V9 主命令、可选切换记录和 V5 回退的已解码响应；逐条确认先于后续命令和业务解析。失败不覆盖上次成功快照。连接准备消息不等于采样原始证据。
- **旧路径与后续**：显式 TEST 装配拒绝真实 Netmiko 工厂；未改变默认后台、生产 API/快照、常用解析或 Ground Router，不合并成一般 AC/FIT-AP 采集。仍需实际产品默认切换证据、Catalog、模式边界、长期或 Windows 耐久性和现场验证。
- **证据**：`c5ff67c8`；`tests/test_v2_ac_mesh_link_product.py`；复核 [C08](../../development/V2-C08-AC-Mesh-Link.md)。

### C09

- **入口**：`src/netconsole/services/h3c_ac_collect_service.py:collect_h3c_fit_ap_optical` → 既有 worker 和 Fit-AP 本侧 LLDP/光功率读命令 → `src/netconsole/services/ac/fit_ap_direct_v2.py` 作用域回执 → 原解析器。保存模拟适配器精确 UTF-8 内容，归属局点、控制器、AP；不接现场，不改 AC 设置或已存在的 10/20/50/100/200/500 并发选项。
- **证据**：`2b98913e`；[C09](C09-fit-ap-direct-capture.md)。

### C10

- **入口**：`src/netconsole/services/device_task_service.py:run_device_maintenance_collection` 的独立 LLDP 任务 → `src/netconsole/services/switch_lldp_v2.py` → list/verbose 确认后原解析器。默认设备任务未切换；不能等同整个资产、ZTE 或生产调度已迁移。
- **证据**：`82e91758`；[C10](../../development/V2-C10-Switch-LLDP.md)。

### C11

- **入口与新路径**：复用 C03 OFFLINE_REPLAY 的 `GroundV2Wiring._replay` → `src/netconsole/services/v2_h3c_optical_replay.py:H3COpticalReplay.run`；经 C01 校验已绑定的 CLI 文本和位置 → `src/netconsole/core/v2_projection_dispatch.py:ProjectionDispatcher` 的有界定位队列 → 既有光功率解析 → `src/netconsole/repositories/v2_shadow.py:Shadow` 的版本化 History 完成回执，Dynamic 显式刷新。另有 `src/netconsole/storage/v2_collection_file_raw.py:FileReceiptSink.recovery_scan` → `src/netconsole/storage/v2_receipt_recovery.py:ReceiptRecoveryScan.page`，逐条复核并恢复可验证的丢通知，不使用内存队列或目录顺序当权威。
- **旧路径与后续**：实际 Ground 离线路径可重放已绑定单光口，以及独立固定的 Syslog 应用载荷（`v2_syslog_history_replay.py`）。后者形成单来源、版本化隔离 History 事件，不推定设备/时间，也不写 Dynamic current。这不是旧 History V2 视图替换，不自动重投生产 Dynamic，也未使所有在线源使用异步流水线。旧 `src/netconsole/services/ground_unattended/history_v2_archive.py:GroundArchiveHistoryV2Service.query` 保留。H3C 光口失败已在隔离 Tasks 按观测/版本/原因保留；后续仍需各源等价失败登记、联合封段复核、真实多源 projection/API/UI、旧查询等价及回退才能考虑撤除同步分析。
- **证据**：`9d21c679`、`3049f90d`、`6b3b26aa`、`b21b5588`、`7f9bb104`、`e361213a`、`2b30b96c`；`tests/test_v2_projection_dispatch.py`、`tests/test_v2c_h3c_optical_replay.py`、`tests/test_v2c_syslog_history_replay.py`、`tests/test_v2_collection_file_raw.py`；复核 [C11 异步解析](C11-projection-dispatch.md)及 [Syslog 历史重放](C11-syslog-history-replay.md)。


### C12（横切资源边界，不增加第 35 项）

`src/netconsole/application/rail_transit/v2_ground_wiring.py:GroundV2Wiring` 的隔离构造可注入 `src/netconsole/services/v2_collection_resource_probe.py:IsolatedResourceProbe`；用 `src/netconsole/core/v2_collection_resources.py:decide_pressure` 和 C01 执行边界停止新采集或推迟分析。已读取的完整记录仍尝试取得必要的 Raw 回执。真实读取 TEST Raw 所在文件系统、Linux 主机总体 CPU 及进程当前 RSS；连接、SQLite 等待和持久化 I/O 指标必须有实测信号，否则保持未知。不是所有在线适配器已经采用该调度，不证实低配 Windows 性能、所有指标 UI 或长期运行。证据：`54e9a748`、`766c488f`、`33f54bb6`；`tests/test_v2_collection_resource_probe.py`、`tests/test_v2c_product_ground_wiring.py`；复核 [C12](../../development/v2-c12-resource-probe.md)。

### C14、C16（横切产品验收）

- `GroundResourceReadout.vue` 通过 _Ground_ 隔离 API 取一次实际资源快照，支持手动刷新/切站取消，不能用假零填补缺测，也不挂载高频图表。有限任务显示正在运行的阶段计数、Raw 封段、分源封段及已配置导出的状态。只有已登记单代次的完整封段才有产品自动生成的原生 V2 文件；可用独立固定信息做本地核验。停止或资源压力会阻止尚未开始的可选导出，不撤销封段。封段不是导出包，导出状态也不等于跨机接收成功。线上默认未启用。证据：`5760e338`、`e97f012b`、`d23c1db6`、`b1d11cae`、`78cf604c`、`dd5ca03a`、`28ef719f`、`6ce6b09b`。独立 Vue 类型检查与 Vite 开发构建不等于 Windows/Electron 验收。
- 两源同时工作已通过实测：实际 Quick Ping 产品 worker（4 执行、2 排队）＋实际 Syslog 接收代码（1 接收线程）共用一个隔离 Raw 根，8 条可回读；内容相同不混同来源/会话/主备/类型，未调用真实 fping 或连接。证据：`1ffe8d9e`、`tests/test_v2c_concurrent_product_sources.py`。联合验证不等于单按钮启动所有真实设备。

## V2-D 滚动接入记录（不增加模块行号）

以下状态覆盖上表相应业务在 C 后的**有限范围**。恢复分支从精确 C `6702ed01` 继续；引用均为重建后可核对的 Git 对象。其余行维持 C 状态。当前没有模块因此完成正式默认切换或具备淘汰旧实现的条件。

| 模块 | 现有产品入口及 D 变更 | 证据与回退 | 仍阻止旧路径退役的事项 |
|---|---|---|---|
| M01 设备档案 | 既有概览 GET 及详情面板可由受控 V2 Static 提供名称；另行启用 D08 后，同一只读快照提供已发布位置。缺字段和显式空不混同；不把展示位置当工程关系。 | [D02](D02-device-overview-static-candidate.md)、[D08](D08-device-overview-location.md)，`9d292c90`；关闭 D08 回旧位置，取消 D02 总装配回完整旧概览。 | 地址、分组、动态事实、其他管理入口仍使用旧版；没有生产全量对账。 |
| M07 AC / FIT-AP | 既有单 AP 历史 HTTP 可选择只组装目标 AP，而不是组装全站设备对象后过滤。 | `0b139400` / `tests/test_v2d_fit_ap_history_recovered.py`；旧读器保持默认。 | 不是 AC/FIT-AP 资源管理、发现或默认查询迁移；缺生产规模和现场证据。 |
| M10、M12 无人值守 / Heartbeat | 既有驻留采集的隔离运行路径保留耐久停止回执与代次拦截；终态仍需确认，已写原始字节停机后可读。 | `79a6a193`、`9b1be301`；默认 supervisor 保持旧装配。 | 未覆盖各采集源、长期运行、Windows 进程与资源边界。 |
| M13、M14 Syslog / 历史回放 | Ground 既有历史路由及挂载回放页可选择同站、固定且已经投影的单条 Syslog 证据。没有检查通过就不显示，不将未知归为离线。 | [D04](D04-ground-history-syslog.md)、[D06](D06-ground-pinned-syslog-history-ui.md)，`03487c11`、`26b404b3`；不注入隔离读能力回到原有回放。 | 非通用历史归档、跨源图表、批量查询或正式导出替换。 |
| M19 任务中心 | 既有 Ground 状态 GET 和执行模式页可只读查看明确登记的终态；新进程不会把硬中断误记为完成。 | [D05](D05-ground-terminal-receipt-readback.md)、[D07](D07-ground-terminal-readout.md)，`70cbf11e`、`1a7c3619`；撤销只读能力即可回退。 | 非全局任务中心改造；不支持自动重启、发现或猜测运行身份。 |
| M09 轨旁 AP / 光衰 | 另有 E 的候选更正缓存年龄语义，仅在隔离配置生效。 | [E 年龄证据](E-trackside-request-age-restored.md)，`13c34af3`；旧路径默认。 | 不是正式缓存退役、最新光衰存储改造或完整业务性能结论。 |

**D 到 E/F 的条件**：需在实际产品入口验证无配置、隔离配置、异常拒绝和回退四条路径，并分别记录哪一层仍由旧实现供数。端到端性能、真实浏览器、Windows/Electron、现场及 10 号线可信 SHA-256 单独验收；任何一项不能由本表的隔离结果代签。
