# W292｜V2 验收规范与现有代码映射

## 1. 基线与结论口径

- **仓库**：`wxj183589/NetConsole`
- **分支**：`cw/w292-code-acceptance-traceability-latest`
- **审计基线**：`8442ee02e79c3e74e90f9ad80dd13af3877a318a`（远端 `origin/nc-v2` 当前 HEAD）
- **范围**：将 W290/W291 的虚拟现场和 Golden Dataset 场景映射到当前主线真实源码、API、测试与 fixture。
- **本轮行为**：只读审计；未修改生产代码、API、四库、采集引擎或 V1 资产。

结论只使用以下含义：

- **CODE VERIFIED**：源码中找到闭合或可定位的实现调用链；不代表实际设备执行成功。
- **TEST VERIFIED**：本轮或已有可复核证据显示测试实际执行通过；仅有测试文件不算通过。
- **FIXTURE AVAILABLE**：仓库中存在可定位的样本/fixture；不代表它是 Golden Dataset。
- **SIMULATION REQUIRED**：需要协议模拟器或 Virtual Field Lab 才能闭环。
- **GOLDEN DATA REQUIRED**：需要 W291 定义的不可变、已核证历史样本。
- **REAL FIELD REQUIRED**：需要真实设备、Windows 或现场网络证据。
- **NOT VERIFIED**：当前源码和测试不足以证明该断言。
- **BLOCKED**：验证动作因环境或明确前置条件无法执行。

## 2. 正式 Product 公共调用链

当前源码给出的正式入口是：

```text
Electron main
  apps/desktop_electron/src/main/entry.ts
    -> src/main/v2-product-entry.ts
      -> startSelectedPersistentCatalog(..., "product")
        -> src/netconsole/backend/v2_product_entrypoint.py
          --v2-product-child
            -> src/netconsole/backend/v2_persistent_product_child.py
              -> v2_persistent_catalog_child.serve_from_parent
                -> open_v2_persistent_catalog
```

有限采集的公共路径是：

```text
Product API / Renderer action
  -> product runtime owner
    -> admit_collection_task / run_catalog_collection
      -> v2_persistent_collection_admission.open_catalog_collection_scheduler
        -> core.v2_collection_scheduler.CollectionScheduler
          -> adapter / native host session
            -> Raw receipt
              -> parser / projection
                -> Facts / Dynamic Current / Tasks / History
                  -> Product API readback / Renderer
```

源码依据：`v2_product_entrypoint.py`、`v2_persistent_product_child.py`、`v2_persistent_catalog.py`、`v2_persistent_collection_admission.py`、`core/v2_collection_scheduler.py` 以及各 `v2_product_runtime_*` owner。

这个调用链的静态存在是 **CODE VERIFIED**。本轮未启动 Electron、真实 Product child 或现场设备，因此“运行时确实走完这条链”仍为 **NOT VERIFIED / REAL FIELD REQUIRED**。

四库边界按 W290/W291 和当前文档处理：`static.sqlite3`、`dynamic.sqlite3`、`tasks.sqlite3`、`history.sqlite3`；Raw、Facts、Derived、Archive 是证据/文件层，不另造第五库。

## 3. 业务场景映射

### 3.1 AC 资源发现与光衰（`VF-AC-01`）

- **正式入口**：AC 管理页面（`AcManagementView.vue`、`AcControllersView.vue`）和 Product AC 路由。
- **实际 API**：`src/netconsole/backend/api/ac_management_router.py`，前缀 `/ac-management`；控制器、部署、资源、AP、光衰、历史及 refresh 端点均在此路由族。
- **Owner / 调度**：`RuntimeAcResourceOwner`（`v2_product_runtime_ac_resources.py`）继承 `RuntimeFiniteSshDrainOwner`；实现中调用 `run_catalog_collection`，并使用 `admit_collection_task` / `finish_collection_task`。
- **Adapter / 传输**：AC/FIT-AP host-session adapter（`application/rail_transit/v2_ac_mesh_host_session.py`、FIT-AP host session）在共享 native SSH drain 内执行；静态代码显示 adapter 层可建立 socket/SSH，不足以单独证明绕过调度。
- **Raw / Parser / Facts**：AC owner 要求 committed Raw receipt，并校验 parent/child Tasks、History、source generation；AC/FIT-AP 文本解析及 optical projection 分布在 `v2_persistent_fit_ap_discovery.py`、AC/FIT-AP parser/service 及测试 fixtures 中。
- **Current / Tasks / History**：AC runtime 明确检查 Current 的 source、generation、terminal History、Raw locator 和 task identity；失败时拒绝发布不一致 Current。
- **Renderer**：`apps/desktop_renderer/src/views/ac-management/*`，API client `acManagement.ts`、`v2AcResourceBatch.ts`、`v2FitApOptical.ts`。
- **测试**：`tests/test_v2_product_ac_web.py`、`tests/test_v2_product_fit_ap_discovery.py`、`tests/test_fit_ap_optical_partial_success.py`、`tests/test_v2_product_cross_source_managed_drain.py` 等。
- **真实 fixture**：`tests/fixtures/h3c/ac/real_display_wlan_ap_all*.txt`、`real_fit_ap_lldp_neighbor*.txt`、`real_fit_ap_transceiver_diagnosis*.txt`。
- **状态**：CODE VERIFIED；FIXTURE AVAILABLE；TEST VERIFIED 本轮 BLOCKED（pytest 缺失）；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；端到端 NOT VERIFIED。

### 3.2 FIT-AP DHCP、身份和换机（`VF-FIT-AP-01`）

- **正式入口**：AC/FIT-AP 管理页面和 AC management API；当前主线新增 DHCP 退休/重放覆盖。
- **实际 API**：`/ac-management/aps`、`/ac-management/ap/{id}`、`/ac-management/ap/{id}/history`、`/ac-management/ap/{id}/optical` 及 refresh 端点。
- **Owner / 调度**：由 AC/FIT-AP Product runtime owner 进入 AC finite SSH drain；`run_catalog_collection` 是静态确认的正式收集入口。
- **Adapter**：`v2_persistent_fit_ap_discovery.py` 及对应 AC/FIT-AP host session；DHCP address 是观测/代次属性，不是设备身份。
- **Raw / Parser / Facts**：DHCP publication、retirement 和 replay 由 `v2_persistent_fit_ap_discovery.py`、`v2_persistent_catalog_writer.py`、`v2_persistent_management_address.py` 支撑；事实投影必须保留原始证据与代次。
- **Current / Tasks / History**：当前主线有 `tests/test_v2_fit_ap_retired_dhcp_replay.py`，覆盖 DHCP address reuse / retirement 的历史重放；最新提交还加入 interrupted publication recovery。
- **Renderer**：AC/FIT-AP views 与 `v2FitApOptical.ts` 等 client。
- **测试**：`tests/test_v2_product_fit_ap_discovery.py`、`tests/test_fit_ap_identity_reconciliation.py`、`tests/test_v2_fit_ap_retired_dhcp_replay.py`、`tests/test_v2_fit_ap_mac_periods.py`。
- **真实 fixture**：H3C AC FIT-AP discovery/LLDP/transceiver fixture；未发现可直接宣称“现场换机 Golden”的不可变样本。
- **状态**：CODE VERIFIED；FIXTURE AVAILABLE；TEST VERIFIED 本轮 BLOCKED；GOLDEN DATA REQUIRED；SIMULATION REQUIRED（DHCP lease/reuse/retire）；REAL FIELD REQUIRED；实际 DHCP 网络行为 NOT VERIFIED。

### 3.3 交换机 SSH、LLDP、端口（`VF-SW-01`）

- **正式入口**：`V2SwitchBatchPanel.vue`、`V2SwitchLldpPanel.vue` 及 switch API clients。
- **实际 API**：交换机/LLDP Product routes 与 `v2SwitchBatch.ts`、`v2SwitchLldp.ts`；旧 API 兼容路由不得作为 Product 入口结论。
- **Owner / 调度**：`v2_product_runtime_switch_ports.py` 的 `RuntimeFiniteSshDrainOwner`；`v2_product_runtime_switch_lldp.py` 的 `RuntimeSwitchLldpOwner`；两者使用 shared native finite SSH runner。
- **Adapter**：`v2_switch_host_session.py`；直接 `ConnectHandler`/socket 是 host adapter 传输，不应被静态搜索单独判定为绕过 Scheduler。上游 owner 调用 `run_native_finite_ssh_collection`，但运行时 E2E 尚未执行。
- **Raw / Parser / Facts**：Comware/ZTE fixture parser；LLDP owner 明确要求 Raw locator、receipt digest、Facts/Current neighbor 一致性。
- **Current / Tasks / History**：LLDP runtime 具备 terminal History、Current source/generation、Raw/receipt identity 校验；端口 owner 同样通过 shared drain/History。
- **Renderer**：`V2SwitchBatchPanel.vue`、`V2SwitchLldpPanel.vue`；相关 switch API clients。
- **测试**：`tests/test_lldp_*`、`tests/test_switch_vendor_sample.py`、`tests/test_v2_persistent_collector_lease.py` 及 `tests/test_v2_product*switch*` 文件。
- **真实 fixture**：`tests/fixtures/device_cli/h3c_comware9/display_interface.txt`、`display_lldp_list.txt`、`display_lldp_verbose.txt`、`display_transceiver*.txt`，以及 `tests/fixtures/zte/*lldp*.txt`。
- **状态**：CODE VERIFIED；FIXTURE AVAILABLE；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；跨设备 SSH/LLDP E2E NOT VERIFIED。

### 3.4 轨旁 AP（`VF-TRACK-01`）

- **正式入口**：`TracksideApBusinessView.vue` / `V2TracksideApBusinessPanel.vue`。
- **实际 API**：`trackside_ap_business_router.py`，前缀 `/rail-transit/trackside-ap-business`，包含 rows/issues/plan/update/tasks 等业务读写端点。
- **Owner / 调度**：Trackside Product consumer 与 switch adapter 的收集链；具体统一采集运行时需以 Product child 的实际实例复现，当前静态证据不足以把所有业务读接口等同于一次采集。
- **Adapter**：trackside switch adapter；`tests/test_trackside_switch_adapter.py` 是协议/适配测试。
- **Raw / Parser / Facts**：存在轨旁 AP 业务 DTO、issue/history、switch adapter sample/export；没有完整 Product E2E 证据证明每个 rows 结果都可回到一次 Raw receipt。
- **Current / Tasks / History**：业务层有 tasks/history 端点，但跨四库证据闭环尚未现场核验。
- **Renderer**：trackside views 与 `v2TracksideAp.ts`。
- **测试**：`tests/test_trackside_ap_*`、`tests/test_trackside_ap_business_*`、`tests/test_trackside_switch_adapter.py`。
- **真实 fixture**：部分 switch/optical fixture 可复用；独立轨旁 AP Golden fixture 未确认。
- **状态**：CODE VERIFIED（入口/路由/适配器）；TEST VERIFIED 本轮 BLOCKED；FIXTURE AVAILABLE（部分）；GOLDEN DATA REQUIRED；SIMULATION REQUIRED；REAL FIELD REQUIRED；四库闭环 NOT VERIFIED。

### 3.5 Quick Ping（`VF-PING-01`）

- **正式入口**：Ground/无人值守 Quick Ping 页面；`QuickPingPage.vue`、`GroundUnattendedView.vue`。
- **实际 API**：`ground_unattended_router.py` 的 `/quick-ping`、`/quick-ping/{run_id}`、`/quick-ping/{run_id}/samples`、stop/target-stop；另有 `/traffic` API 用于交通/批量调用。
- **Owner / 调度**：Product Catalog 注册 `ProductQuickPingBatch` / native quick ping runtime；`v2_persistent_quick_ping_recovery.py` 负责 Task/Session/Raw identity 和 recovery。
- **Adapter / worker**：`v2_persistent_quick_ping_native.py` 使用受控 `fping` subprocess/reader thread；该进程不是“无调度独立任务”的证据，需验证它由 Product admission 创建和回收。
- **Raw / Parser / Facts**：每次 run/sample 有持久化 identity、Raw/readback/recovery 代码；本轮未执行实际 ping，未证明 packet loss/timeout 语义与设备现场一致。
- **Current / Tasks / History**：quick ping run、samples、history routes；stop/retry/recovery 逻辑存在。
- **Renderer**：`QuickPingPage.vue`、`groundUnattended.ts`、traffic client。
- **测试**：`tests/test_ground_unattended_quick_ping.py`、`tests/test_ground_unattended_quick_ping_ip_exclusivity.py`、`tests/test_ground_unattended_quick_ping_repository.py`、`tests/test_fping_v5*.py`、`tests/test_electron_v2_integer_quick_ping.py`。
- **真实 fixture**：未发现可替代真实 ICMP/fping 网络的 Golden fixture。
- **状态**：CODE VERIFIED（API/recovery）；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；进程释放和网络误差 NOT VERIFIED。

### 3.6 Heartbeat（`VF-HEART-01`）

- **正式入口**：`HeartbeatPage.vue`、`V2IntegerHeartbeatView.vue`；Ground heartbeat API。
- **实际 API**：`ground_unattended_router.py` 的 `/heartbeat/config`、`/heartbeat/runtime`、`/heartbeat` 及 inventory endpoints。
- **Owner / 调度**：`v2_product_runtime_heartbeat.py` / `v2_product_runtime_heartbeat_batch.py` 使用 durable per-slot Tasks/Facts 和 resident runtime authority。它是受控 resident owner，不可简单按 finite SSH job 断言；需独立验证是否由统一 Product lifecycle 管理。
- **Adapter**：heartbeat native desktop/application modules；设备探测适配器位置由 `v2_persistent_heartbeat*` 体系提供。
- **Raw / Parser / Facts**：Heartbeat native seal / trusted slot / Facts 读回代码存在；本轮未实际启动 resident runtime。
- **Current / Tasks / History**：per-slot Task/Facts、runtime readback、history API 存在；失败保护和跨启动连续性需场景执行。
- **Renderer**：`HeartbeatPage.vue`、`V2IntegerHeartbeatView.vue`、`v2IntegerHeartbeat.ts`。
- **测试**：`tests/test_ground_unattended_heartbeat_*.py`、`tests/test_ground_unattended_heartbeat_state.py`、`tests/test_heartbeat_scheduler_timing.py`、`tests/test_v2_persistent_heartbeat.py`。
- **真实 fixture**：未发现现场 Heartbeat Golden sample；测试多为 deterministic/local。
- **状态**：CODE VERIFIED；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；resident lifecycle/跨启动 NOT VERIFIED。

### 3.7 Syslog TCP/UDP（`VF-SYSLOG-01`）

- **正式入口**：`SyslogPage.vue` / `V2IntegerSyslogView.vue`；Ground syslog routes。
- **实际 API**：`ground_unattended_router.py` 的 `/syslog-transport-status`、`/syslog-records`、raw/history export/delete routes；Product runtime syslog settings route。
- **Owner / 调度**：`ProductRuntimeSyslog` 和 `TrustedPersistentSyslogRawRun` 是受控 rolling Raw ingress。Syslog listener 是文档明确的 managed ingress 特例，不等同于第二套有限设备 Scheduler；但其 listener/finite capture 生命周期必须用 E2E 验收。
- **Adapter / transport**：`v2_product_runtime_syslog.py`、`v2_integer_syslog_desktop.py`、TCP/UDP listener config；内部有 socket/thread 资源。
- **Raw / Parser / Facts**：Raw segment close/flush、Facts batches、History identity 和 retry/stop 校验均有源码防护；解析失败后的保留行为仍需故障注入。
- **Current / Tasks / History**：当前/历史查询、records、raw export；运行时要求旧 Raw/Facts 关闭后才能应用新配置。
- **Renderer**：`SyslogPage.vue`、`V2IntegerSyslogView.vue`、`v2IntegerSyslog.ts`。
- **测试**：`tests/test_integer_syslog_tcp_transport.py`、`tests/test_udp_syslog_reliable_spool.py`、`tests/test_ground_unattended_syslog_*`、`tests/test_syslog_listener_config.py`。
- **真实 fixture**：`tests/fixtures/ground_unattended/h3c_mr_syslog_3cd.txt` 可作协议样本；不是已核证 Product listener Golden。
- **状态**：CODE VERIFIED；FIXTURE AVAILABLE；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；突发、断连、listener 释放 NOT VERIFIED。

### 3.8 MESH/MR 在线采集（`VF-MESH-01`）

- **正式入口**：`AcMeshLinkPage.vue`、`MrMeshLinkPage.vue`、`NativeMeshBatchPanel.vue`、`NativeMrRealtimeWorkspace.vue`、`OnlineMrRealtimeView.vue`。
- **实际 API**：`online_mr_router.py` 前缀 `/online-mr`，以及 `ac_mesh_link_router.py` 的 `/ac-management/mesh-links`。
- **Owner / 调度**：`RuntimeMrMeshOwner`、`RuntimeAcMeshOwner` 及 `RuntimeMr*Owner`；源码注释和调用显示通过 shared authenticated Catalog scheduler；owner 使用 `admit_collection_task` / `finish_collection_task` 和 native Raw slot。
- **Adapter**：`v2_mr_mesh_host_session.py`、`v2_ac_mesh_host_session.py`；adapter 层直接 SSH/socket 是已知传输细节，仍需要运行时 trace 证明上游没有绕过 shared admission。
- **Raw / Parser / Facts**：native MR mesh projection、radio statistics、online session repository、raw tail/summary/logs/metrics/timeline/parse routes；Raw-first 与 retry pinning 逻辑存在。
- **Current / Tasks / History**：online sessions current/recent/detail、task detail/cancel/recover；History/Raw 关联由 owner 校验。
- **Renderer**：MESH/MR views、`onlineMr.ts`、`v2MeshBatch.ts`、`v2NativeMrHistory.ts`。
- **测试**：`tests/test_online_mr_*`、`tests/test_mesh_native_tasks.py`、`tests/test_mesh_log_*`、`tests/test_v2_ac_mesh_link_product.py`。
- **真实 fixture**：MR Syslog sample 和部分 raw/log fixtures；完整 MR/MESH field capture/G1 Golden 未确认。
- **状态**：CODE VERIFIED（V2 native owner/service）；FIXTURE AVAILABLE（partial）；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；大日志/中断恢复 E2E NOT VERIFIED。

### 3.9 MR 原始日志离线解析（`VF-MR-RAW-01`）

- **正式入口**：Online MR artifacts/report/parse/raw-tail endpoints；`OnlineMrAnalysisView.vue`、`MeshAnalysisView.vue`。
- **实际 API**：`/online-mr/{sessions, sessions/{id}, raw-tail, raw-summary, logs, metrics, timeline, parse, artifacts, report}` 以及 task detail/cancel/recover。
- **Owner / 调度**：离线 replay/parse 是 read-only evidence consumer，不应重新创建采集任务；在线生成仍由 `RuntimeMrMeshOwner` 受控采集。
- **Adapter / Parser**：`online_mr` native parser/projection modules；`v2_imported_wmesh_history.py` 等历史转换工具应保持离线隔离，不得作为 Product runtime 依赖。
- **Raw / Facts / Current / History**：raw-tail/summary、parse result、artifacts/report 和 session history route 存在；当前未用不可变 Golden bytes 验证 parser version/result digest。
- **Renderer**：`OnlineMrAnalysisView.vue`、`MeshAnalysisView.vue`、`NativeMrRealtimeWorkspace.vue`。
- **测试**：`tests/test_online_mr_collection.py`、`tests/test_online_mr_native_tasks.py`、`tests/test_online_mr_collection_job.py`、`tests/test_mesh_log_*`。
- **真实 fixture**：存在 `h3c_mr_syslog_3cd.txt` 和部分 MR/log fixtures；完整、带 manifest/hash/parser-version 的 G1/G2 未确认。
- **状态**：CODE VERIFIED；FIXTURE AVAILABLE（partial）；TEST VERIFIED 本轮 BLOCKED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；解析失败保 Raw、重复解析稳定性 NOT VERIFIED。

### 3.10 车辆通信质量（`VF-VEHICLE-01`）

- **正式入口**：`NativeVehicleQualityHistory.vue`、`VehicleQualityHistoryReport.vue`；Ground vehicle-quality history route。
- **实际 API**：`ground_unattended_router.py` 的 `/history/vehicle-quality` 与 export route；`v2CrossSourceVehicleQuality.ts`、`vehicleQualityHistory.ts`。
- **Owner / 调度**：跨来源聚合是 History/Current consumer；源数据采集由 AC/MR/Syslog/Heartbeat/Quick Ping owners 分别负责，不能将聚合 API 本身当作一次统一采集。
- **Adapter / Parser**：各来源原生 parser/Fact projection；质量聚合在 V2 cross-source service/consumer 层。
- **Raw / Facts / Current / History**：代码有跨来源 summary/status/result/location evidence 读取；本轮未核验缺源、乱序、重复和多局点隔离下的事实数量与原始证据一致性。
- **Renderer**：`NativeVehicleQualityHistory.vue`、`VehicleQualityHistoryReport.vue`。
- **测试**：`tests/test_ground_unattended_vehicle_quality.py`、`tests/test_ground_unattended_vehicle_quality_api.py`、`tests/test_v2_vehicle_quality_report.py`、`tests/test_train_communication_contract.py`。
- **真实 fixture**：未确认一套包含多个来源、同一采集周期、Raw/Facts/History 绑定的 Golden dataset。
- **状态**：CODE VERIFIED；TEST VERIFIED 本轮 BLOCKED；GOLDEN DATA REQUIRED；SIMULATION REQUIRED；REAL FIELD REQUIRED；跨来源统计一致性 NOT VERIFIED。

### 3.11 无人值守（`VF-UNATTENDED-01`）

- **正式入口**：`GroundUnattendedView.vue`、`GroundUnattendedEntry.vue`、`V2IntegerUnattendedPanel.vue`；ground-unattended Product routes。
- **实际 API**：`/status`、`/profile`、`/start`、`/pause`、`/resume`、`/stop`、`/stop-and-archive`、`/runs`、`/execution-runs/{id}`、`/history`、raw-files、timeline、archives 以及 heartbeat/ping/syslog children。
- **Owner / 调度**：Ground application service/supervisor 负责 resident plan/exec state；其下的 finite child work 应接入 Product shared admission。当前源码有 `GroundUnattendedSupervisor`、mixed-plan tests 和 task/history persistence，但尚未用完整跨启动运行证明“计划、代次、父子任务、Raw/History”全部闭合。
- **Adapter**：由各子来源 native owners 提供；Ground 不是第二套采集 engine 的许可。
- **Raw / Facts / Current / History**：routes 和 repository/archival consumers 存在，包含 raw files、history、timeline、archives；失败保护和部分启动失败需故障注入。
- **Renderer**：Ground views、`v2IntegerUnattended.ts`、history/replay clients。
- **测试**：`tests/test_ground_unattended_*`、`tests/test_v2_product_cross_source_managed_drain.py`、最近的 mixed-plan paused-after-writer-exit coverage。
- **真实 fixture**：测试 fixtures 多为 deterministic/local；无现场驻留计划样本。
- **状态**：CODE VERIFIED（入口/状态/任务接口）；TEST VERIFIED 本轮 BLOCKED；SIMULATION REQUIRED；GOLDEN DATA REQUIRED；REAL FIELD REQUIRED；跨启动、排空和多来源故障恢复 NOT VERIFIED。

### 3.12 Job Center（`VF-JOB-01`）

- **正式入口**：`JobCenterView.vue`、`PersistentTaskHistory`、`ResidentPlanManager`。
- **实际 API**：`job_center_router.py` 前缀 `/job-center`；tasks、summary、workbench-summary、task detail、logs、artifacts、cancel、acknowledge/dismiss。
- **Owner / 调度**：Job Center 是统一 Tasks/History 的 Product consumer，不应另建 Scheduler；实际 task producer 来自 AC/MR/ground/ping/syslog/heartbeat owners。
- **Adapter / Parser**：按具体任务源映射；Job Center 本身不应直接建立设备连接。
- **Raw / Facts / Current / History**：task detail/log/artifact 和 History consumer 存在；跨类型任务是否始终含 Raw receipt/session/generation 需要用真实任务样本逐项核验。
- **Renderer**：`JobCenterView.vue`、job center client、`PersistentTaskHistory`。
- **测试**：`tests/test_job_center.py`、`tests/test_job_center_web_api.py` 及 cleanup/history tests。
- **真实 fixture**：未确认标准 Job Center Golden manifest；现有测试通常自建临时 task state。
- **状态**：CODE VERIFIED；TEST VERIFIED 本轮 BLOCKED；GOLDEN DATA REQUIRED；SIMULATION REQUIRED；REAL FIELD REQUIRED；全任务类型证据完整性 NOT VERIFIED。

## 4. 关键约束核验

### 4.1 是否绕过统一 Scheduler

- AC、交换机端口、LLDP、MR/MESH 的 Product runtime 静态调用都能追到 `run_catalog_collection`、`run_native_finite_ssh_collection` 或共享 `admit_collection_task`：**CODE VERIFIED（静态）**。
- host-session 中存在 `ConnectHandler`、socket 和线程，这是 transport adapter 级别实现；不能仅凭该引用判定绕过 Scheduler。
- Syslog 是受控 rolling ingress 特例；Heartbeat 是 resident per-slot runtime；Quick Ping 使用受控 `fping` worker。它们需要独立运行时生命周期证据：**NOT VERIFIED**。
- 本轮没有真实 Product child execution trace、线程/进程/句柄采样或停止后资源报告：**REAL FIELD REQUIRED / NOT VERIFIED**。

### 4.2 旧 MR runtime 消费者

- 正式 Product runtime 使用 `services.online_mr.v2_native_*`、`v2_online_mr_sessions` 等 V2-native modules：**CODE VERIFIED**。
- `backend/api/main.py` 仍组合 `OnlineMrApplicationService`/query/web control 等旧 API/runtime consumer；`backend/electron_runtime.py` 也保留 legacy startup/runtime 组合。架构文档将它们定位为非 Product 的开发/诊断/兼容/离线资产，而不是正式 Product child：**NON-PRODUCT classification documented; complete absence from every packaged/dynamic import path NOT VERIFIED**。
- 需要增加/执行 packaged import graph 或 Windows Product child smoke test，证明正式 child 不加载这些旧 runtime：**ROG/交付验证项**。

### 4.3 Raw、Task、Session、Generation

- AC、LLDP、MR、Syslog、Quick Ping 源码包含 Raw receipt、task/history identity、source/generation 或 run identity 校验：**CODE VERIFIED（按模块静态）**。
- 车辆质量、轨旁 AP、Job Center、无人值守跨来源聚合在当前材料中没有一套统一可重复的端到端断言，能证明所有子结果都绑定相同 generation：**NOT VERIFIED**。

### 4.4 解析失败和 Current 保护

- Collection Engine 文档和核心实现要求 Raw first；AC/LLDP/MR/Syslog owner 有多个显式拒绝无 Raw、证据不一致 Current 的分支：**CODE VERIFIED**。
- “解析失败后保留 Raw、失败不覆盖有效 Current”仍需注入 parser failure / write failure 并读取四库和 Raw：**SIMULATION REQUIRED / NOT VERIFIED**。

### 4.5 设备身份和 DHCP 改址

- 当前规范和 FIT-AP retirement/replay 代码使用整数身份、DHCP address 作为代次/观测属性；主线新增测试覆盖 address reuse/retirement：**CODE VERIFIED**。
- 本轮未执行该测试，且没有现场 DHCP、换机和地址复用链路：**TEST EXECUTION BLOCKED；REAL FIELD REQUIRED**。

### 4.6 无人值守是否使用统一任务体系

- Ground routes、resident plan tests、child task/history consumers 和 shared finite owners 均存在；**CODE VERIFIED（部分）**。
- 不能仅凭 `GroundUnattendedSupervisor` 存在判定没有第二套调度；必须在 Virtual Field Lab 运行中证明 child dispatch 通过 Product admission、Task identity 与 generation 一致：**SIMULATION REQUIRED / NOT VERIFIED**。

### 4.7 Mock-only 测试风险

现有测试大体分为 parser/adapter/unit、repository/API contract、Product owner/managed drain、Electron/Renderer。当前未有 pytest 执行证据，且没有完整真实四库+Product child+protocol simulator 证据。因此：

- 测试文件存在：**CODE/TEST INTENT VERIFIED**。
- 本轮通过：**BLOCKED**。
- 仅 mock/本地临时 state 不能替代 Product E2E、Golden 或现场：**明确 NOT VERIFIED**。

## 5. 最新主线相对 W290 旧基线的增量影响

最新主线相对 W290 基线增加/变化的相关证据包括：

- `tests/test_v2_fit_ap_retired_dhcp_replay.py`：DHCP address reuse/retirement 历史重放测试。
- `src/netconsole/backend/v2_persistent_catalog_writer.py`：中断后的目录/发布恢复。
- `src/netconsole/backend/v2_persistent_fit_ap_discovery.py`：FIT-AP discovery/retirement 相关实现。
- `src/netconsole/backend/v2_product_static_publication.py` 与 `repositories/v2_persistent_management_address.py`：Static/management address 发布和恢复链。
- `tests/test_v2_product_cross_source_managed_drain.py`：managed drain/mixed plan 增量覆盖。
- `src/netconsole/backend/v2_product_runtime_resident_plan.py` 与 `tests/test_v2_resident_mixed_syslog_probe_recovery_gap.py`：新增 staged three-source pause revocation recovery，覆盖 Quick Ping + Heartbeat + Syslog mixed probe 在中断发布、原始证据损坏、未知 writer、重复/截断 stage 等情况下的冷恢复阻断或恢复条件。

这些变化提高了 FIT-AP、mixed-plan 和 resident three-source pause recovery 的静态/单元证据等级，但没有替代 W290/W291 要求的协议模拟、Golden dataset、真实 Product child 或现场验收。

## 6. 只读检查结果

- `python -m scripts.check_workspace_layout`：PASS。
- `python -m scripts.architecture.check_runtime_paths`：PASS（0 finding）。
- `python -m scripts.architecture.check_product_architecture`：PASS（0 finding）。
- 选定领域 pytest 命令：BLOCKED，当前环境报错 `No module named pytest`；未安装依赖，也未修改项目依赖。

## 7. 总结

当前主线的 Product 入口、主要 owner、共享有限采集入口、Renderer/API 消费者和大量单元/API/owner 测试均可定位；因此不能把项目描述为“没有实现”。但 W292 的验收目标是证明可执行的业务闭环，仍缺 Virtual Field Lab、Golden Data、真实 Product child trace、故障注入、Windows/现场证据。总体结论为 **PARTIAL**：代码映射可交付，端到端验收未完成。
