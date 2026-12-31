# W311 十类业务接管审计

状态：PARTIAL（整体）  
审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
审计分支：`cw/w311-w312-collector-audit`  
审计起止：本次只读审计开始和结束均为上述 SHA，未发现 `origin/nc-v2` 在审计期间变化。

## 结论先行

当前源码显示，十类业务的正式 Product 路由大多已经挂到 Catalog 内的同一个 `CollectionScheduler` 和原生 Owner/Runtime；没有在正式 Product 静态调用链中发现已证实的第二套 Scheduler 或 V1 服务运行路径。因此不能把这些业务判为 `BYPASS`。

但是本轮没有运行 Python Product、Electron、Windows 或现场/G0-G2 数据链，不能把“源码存在”和“单元测试资产存在”写成完整接管。按用户要求的严格口径，`FULL` 需要执行证据；本轮十类业务均最多为 `PARTIAL`，其中 Syslog 的长驻 TCP/UDP listener 还需要专门的混合资源验收。

## 统一调用链基准

```text
Electron entry.ts
  -> startSelectedV2Product (apps/desktop_electron/src/main/v2-product-entry.ts)
  -> Catalog child (src/netconsole/backend/v2_persistent_catalog_child.py)
  -> open_v2_persistent_catalog (src/netconsole/backend/v2_persistent_catalog.py)
  -> open_catalog_collection_scheduler / CollectionScheduler
  -> authenticated Product route
  -> native Owner/Runtime/Adapter
  -> Tasks admission + Raw receipt
  -> Facts parser / projection
  -> Current publication or History terminal row
  -> Renderer consumer
```

`src/netconsole/backend/v2_persistent_catalog.py:728-860,1339-1383` 是本轮核对的主装配点。`src/netconsole/backend/v2_persistent_collection_admission.py:68-216` 是有限采集的正式调度入口。`docs/development/V2-Collection-Engine-Acceptance.md` 对该入口有同样描述，但文档不替代运行证据。

## 十类业务矩阵

| 业务 | Product 入口/API | Owner / Engine 路径 | Tasks / Raw / Facts / Current / History 证据位置 | 生命周期静态证据 | 结论 |
|---|---|---|---|---|---|
| 1. AC 管理及 AC 光衰 | `v2_persistent_catalog.py:1354` 安装 `v2_persistent_ac_resources.py`；AC Mesh 路由在 `v2_persistent_ac_mesh_link.py` | `RuntimeAcResourceOwner`（`v2_product_runtime_ac_resources.py`）和 `RuntimeAcMeshOwner`（`v2_product_runtime_mesh.py`）复用 Catalog scheduler；AC parent-child 由 `v2_product_trackside_optical_parent*` 组装 | Owner 先建 admission/Raw，再以 `CollectionHistoryItem` 和 exact receipt 约束 Current/History；`v2_product_runtime_ac_resources.py:798-900` 对 parent-child、Raw、History、Current 有显式校验 | stop/recover/parked-device 处理在 `v2_product_runtime_ac_resources.py:421-484,719-850` | **PARTIAL**：代码闭环较完整；无当前 Product/现场执行证据 |
| 2. FIT-AP 光衰及无线资源 | `v2_persistent_fit_ap_optical.py:56`，`/fit-ap-optical/*`；资源/注册入口在 `v2_persistent_fit_ap_resources.py`、`v2_persistent_fit_ap_discovery.py` | `RuntimeFitApOpticalOwner`（`v2_product_runtime_optical.py:115`）接收共享 scheduler；运行时选定 AC/role/address/assignment period | `v2_product_runtime_optical.py:253-450,795-1031` 校验 Tasks/History、Raw pair、receipt、Current；`v2_persistent_fit_ap_optical.py:135-157` 提供 History/Raw 读取 | `v2_product_runtime_optical_recovery.py` 负责重启后的 retired optical task recovery；暂停/排空状态保留 | **PARTIAL**：身份/地址证据已有代码；B214/C193 未集成，未做当前 Product 执行 |
| 3. 轨旁 AP 光衰 | `v2_persistent_trackside_ap.py:194` 的 summary/list/export/placement；父子采集入口在 `v2_persistent_catalog.py:3743-3771` | Trackside parent 通过 AC/FIT-AP/switch child adapters 调用已挂载的 optical/switch owners，不是独立 Scheduler | `v2_persistent_trackside_ap.py:35-194` 对 optical/LLDP/port source scope 做验证；parent route 读取子任务、Raw、History 并做 scope 校验 | 主 Catalog shutdown 汇总 trackside parent drain（`v2_persistent_catalog.py:3946-3967`） | **PARTIAL**：父子接管路径存在；D194 未集成、无现场执行 |
| 4. 交换机管理及 LLDP | `v2_persistent_switch_lldp.py:26`、`v2_persistent_switch_ports.py:30`，collect/recover/status/history/export | `RuntimeSwitchLldpOwner`、`RuntimeSwitchPortOwner` 继承 `RuntimeFiniteSshDrainOwner`，由 `run_catalog_collection` / shared scheduler dispatch | LLDP/port runtime 对 terminal History、Raw locator、receipt、Current 做 exact 校验（`v2_product_runtime_switch_lldp.py:362-431`、`v2_product_runtime_switch_ports.py:346-419`） | park/recover/cancel 在两类 runtime owner；Catalog shutdown 汇总 switch/switch-port drain | **PARTIAL**：代码证据充分；D194 尚未进入主线，SSH/Windows 未执行 |
| 5. Syslog TCP/UDP | `v2_persistent_catalog.py:2063-2150`；config/status/facts/readback/stop/reopen；`v2_product_runtime_syslog.py:36` | `ProductRuntimeSyslog` 是站点级 TCP+UDP owner，内部 `IntegerSyslogDesktopRuntime`/Raw owner 管理 listener；它是 Catalog 受信运行资源，但不是一个有限 `run_catalog_collection` ticket | `v2_product_runtime_syslog.py:285-343,388-432` 保持 Raw marker、Tasks/Facts promotion、site/identity hold 和 close proof；History/Fact readers 在 Catalog routes | `stop()` 仅在 `shutdown_resources_released` 后释放 held resources；`request_shutdown()` 只发出 stop 请求；需要实际证明 socket/线程释放 | **PARTIAL**：正式接管存在，但这是受控的长驻资源例外，需独立 TCP/UDP drain 证据；F200 未集成 |
| 6. Quick Ping | `v2_persistent_catalog.py:2202-2596`，start/status/stop/batch/history/raw | Product route 显式调用 `run_catalog_collection`（`v2_persistent_catalog.py:2251-2298`），由 shared scheduler admission；batch owner 负责多目标 | Quick Ping history/raw routes（`2596-2713`）与 task id 绑定；`DRAIN_UNCONFIRMED` 时 park exact device（`2393` 附近） | stop/batch stop、park/recovery、scheduler admission 路径存在；未运行实际 ping/stop | **PARTIAL**：统一有限入口可见；未执行 Product/Windows 资源释放 |
| 7. Heartbeat | `v2_persistent_heartbeat.py:420`，start/current/readback/facts/stop/history；Catalog 装配 `v2_persistent_catalog.py:848-859` | `ProductHeartbeatBatch` / Heartbeat owner 使用 Catalog scheduler；`v2_persistent_heartbeat.py:157-360` 处理 ticket、native application、drain | `readback/facts/current` 路由和 `v2_product_runtime_heartbeat.py` 读取 Task/receipt/current；History route 独立安装 | `_start_scheduled` 防重复 admission；stop 等待 native application drained；长驻 native fping/Windows 控制未实际执行 | **PARTIAL**：代码有生命周期边界；未证明 Windows fping/句柄释放 |
| 8. Online MR/MESH | MR mesh/switch history/channel busy/radio routes 在 `v2_persistent_catalog.py:1361-1370`；AC Mesh 同处 | `ProductRuntimeMeshCoordinator`、`RuntimeMrMeshOwner`、`RuntimeAcMeshOwner`；`v2_product_mesh_cycle.py` 的周期线程每轮仍调用共享 scheduler | `v2_product_runtime_mesh.py:665-829` 预分配 Task/Raw slot、exact owner、History/Current；`v2_product_mesh_cycle.py` terminal/cancel proof | `ProductMeshCycle` 是 continuation thread，不能误判为 second scheduler；`ProductRuntimeMeshCoordinator.request_shutdown()` 先停 cycle 再停 owners | **PARTIAL**：统一有限调度路径存在；周期线程/SSH drain 尚无 Product 执行证据 |
| 9. Offline MESH | `v2_local_mesh_log.py:63`，inspect/analyze/history/raw/retry/report（`113,207,341-460`） | Offline replay 使用 `CollectionEngine.OFFLINE_REPLAY`，禁止 live acquire/persist；它不是在线 Scheduler 旁路 | task/history/raw/report 路由存在；解析失败与原始日志消费由 local mesh service 管理；当前主线没有 A188 exact-stop patch | `v2_collection_engine.py` 的 OFFLINE_REPLAY 模式只读 replay；retry/analysis 生命周期需 Product replay 运行证明 | **PARTIAL**：业务入口和离线模式存在；A188 尚未集成，未执行重试、Raw/Facts/History 对账 |
| 10. AP 接入事件及无线事件 | `v2_ap_connection_history.py:111` History route，`v2_persistent_history_index.py:115` 安装；WMESH/syslog export/history consumers | 事件读取依赖 Syslog/WMESH Product owner/parser，不是独立采集 Scheduler；事件源和在线采集需跨模块组合 | `v2_ap_connection_history.py`、`v2_wmesh_event_export.py`、Syslog Facts/History readers；未发现本轮可证明的完整十层执行样本 | 事件查询有 scope/lease 检查；listener stop 与事件 Facts/History 的端到端连续性未执行 | **PARTIAL**：正式读取入口存在；事件源、Raw receipt、History 回放尚未由当前 Product run 证明 |

## `BYPASS` 检查结论

本轮静态搜索 `CollectionEngine(` 找到的直接实例集中在：

- `services/ground_unattended/heartbeat_v2.py`、`quick_ping_v2.py`、`services/ac/mesh_link_v2.py`、`services/online_mr/v2_switch_history.py`、`services/switch_lldp_v2.py`：代码有 TEST/runtime guard，未找到其进入正式 Catalog Product 的调用链。
- `application/rail_transit/v2_integer_trackside_switch.py`：文件自述为 injected-transport 的 TEST owner，拒绝非 TEST runtime。
- `electron_loopback_syslog.py`、`v2_ground_wiring.py`：合成/离线/历史 replay wiring，不是正式 Product 入口。
- `v2_h3c_optical_replay.py`、`v2_syslog_history_replay.py`：OFFLINE_REPLAY 工具路径。

因此：**没有静态证据足以把正式 Product 业务判为 BYPASS**。但测试/离线模块仍须由打包清单和 Windows Product smoke 再核实没有被带入生产运行时；该项留在 W312 的 NOT VERIFIED/P2 风险中。

## 本轮未验证

- 没有 Windows Electron 启动、安装包、真实 socket/SSH/fping、文件句柄或进程树证据。
- 没有当前主线的 Product API 实际请求、四库事务对账或 Golden/现场设备回放。
- 没有运行 pytest；当前环境没有 pytest，也没有 worktree 内 Python venv。
- 未把未集成分支的测试结果算作主线结果。
