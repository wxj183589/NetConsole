# W313 十类业务接管矩阵

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
总体状态：PARTIAL。严格口径下当前 `FULL=0`：代码路径大部分存在，但本轮没有在当前 SHA 执行十类 Product/Electron/Windows 闭环。

## 判定规则

- **FULL**：当前主线正式 Product 链路、四库证据和对应执行证据均齐全。
- **PARTIAL**：正式实现和部分测试/历史证据存在，但链路、生命周期或当前重验不完整。
- **NOT IMPLEMENTED**：确认没有正式 Product 实现。
- **NOT VERIFIED**：源码可能存在，但缺少足够执行证据。
- **BLOCKED**：本轮因环境/权限无法核验。

本轮没有把 API 路由、Owner 类、历史文档或测试文件存在单独算成 FULL。

## 调用链总览

```text
Electron Main/Preload
 -> startSelectedV2Product
 -> persistent Catalog child
 -> open_v2_persistent_catalog
 -> one Catalog CollectionScheduler
 -> authenticated Product route
 -> native Owner/Adapter/Runtime
 -> Tasks integer identity + Session/Generation
 -> Raw + receipt
 -> Facts parser/projection
 -> guarded Current and/or History
 -> Renderer readback/history/export
```

主装配：`src/netconsole/backend/v2_persistent_catalog.py:728-860,1339-1383`。调度入口：`src/netconsole/backend/v2_persistent_collection_admission.py:68-216`。正式 Electron 入口：`apps/desktop_electron/src/main/entry.ts`、`apps/desktop_electron/src/main/v2-product-entry.ts`。

## 十类矩阵

| # | 业务 | Product 入口/API | Owner / Scheduler / Adapter | Tasks→Raw→Facts→Current/History | 暂停/停止/排空/恢复/资源 | 结论 |
|---:|---|---|---|---|---|---|
| 1 | AC 管理及 AC 光衰 | `v2_persistent_ac_resources.py`；Catalog `install_persistent_ac_resource_route`；AC Mesh `v2_persistent_ac_mesh_link.py` | `RuntimeAcResourceOwner`、`RuntimeAcMeshOwner`；共享 Catalog scheduler；AC parent-child adapters | `v2_product_runtime_ac_resources.py` 有 exact Task/History/Raw/receipt 校验，Current 只在终态证据可证时发布 | stop/cancel/recover/parked-owner 代码存在；本轮未运行 AC Product | **PARTIAL** |
| 2 | FIT-AP 光衰及无线资源 | `v2_persistent_fit_ap_optical.py`；`v2_persistent_fit_ap_resources.py`；discovery route | `RuntimeFitApOpticalOwner`，通过 `run_catalog_collection`/shared scheduler；AC 管理关系由 Static | `fit_ap_resource_facts`、`fit_ap_optical_current`、History index、Raw pair/receipt 路径存在；当前身份使用整数 `fit_ap_id/ac_id/address_id` | recovery、DRAIN_UNCONFIRMED、Current 保护存在；B214/C193 未集成，未重验 | **PARTIAL** |
| 3 | 交换机管理及 LLDP | `v2_persistent_switch_lldp.py`、`v2_persistent_switch_ports.py` | `RuntimeSwitchLldpOwner` / `RuntimeSwitchPortOwner`，共享 scheduler + native SSH drain | runtime owner 对 Task/Session/Raw receipt/History/Current 做 exact 约束 | cancel/recover/park 代码存在；D194 未集成，真实 SSH/Windows 未验证 | **PARTIAL** |
| 4 | 轨旁 AP 光衰 | `v2_persistent_trackside_ap.py` summary/list/export；父子 route 在 `v2_persistent_catalog.py:3743-3771` | Trackside parent 复用 AC/FIT-AP/switch child adapters，不是独立 Scheduler | optical/LLDP/port scope verifier 和父子 evidence readers 存在 | parent drain 汇总存在；D194/B214 相关 patch 未集成，未运行 | **PARTIAL** |
| 5 | MESH/MR 在线采集 | MR Mesh、switch history、channel busy、radio routes；AC Mesh route | `ProductRuntimeMeshCoordinator`、`RuntimeMrMeshOwner`、`RuntimeAcMeshOwner`；周期线程每轮仍进 shared scheduler | `v2_product_runtime_mesh.py` 预分配 Task/Raw slot，绑定 session/generation，terminal History/Current 读回 | `ProductMeshCycle` stop/shutdown/drain 代码存在；未执行在线轮次/异常退出 | **PARTIAL** |
| 6 | MESH/MR 离线分析 | `v2_local_mesh_log.py:63` inspect/analyze/history/raw/retry/report | `CollectionEngine.OFFLINE_REPLAY`，禁止 live acquire/persist；专用 analysis Task/History 路径 | 原始文件、分析任务、报告和 Raw 路由存在；Facts/Current 对账需当前运行 | A188 exact retry-stop patch 未集成；未执行离线 Product 回放 | **PARTIAL** |
| 7 | Syslog TCP/UDP | `v2_persistent_catalog.py:2063-2150` config/status/facts/readback/stop/reopen | `ProductRuntimeSyslog` 是 Catalog-owned site-level owner；TCP/UDP listener 不是有限 `run_catalog_collection` ticket | `v2_product_runtime_syslog.py:285-343,388-443` 有 Raw run/receipt/Facts close/History readback | stop 只有 `shutdown_resources_released` 后释放 held resources；TCP/UDP partial bind、Electron exit、句柄释放未验证 | **PARTIAL** |
| 8 | Quick Ping | Catalog `quick-ping/start/status/stop/batch/history/raw`，`v2_persistent_catalog.py:2251-2713` | 显式调用 `run_catalog_collection`，shared scheduler；batch owner 管理多目标 | History/raw route 绑定 task/session/receipt；失败和 DRAIN_UNCONFIRMED 状态代码存在 | stop/batch stop/park/recovery 代码存在；未在当前主线执行 | **PARTIAL** |
| 9 | Heartbeat | `v2_persistent_heartbeat.py:420` routes + history；Catalog batch install | `ProductHeartbeatBatch`/native Heartbeat owner 通过 scheduler admission；native probe 有受控执行器 | readback/facts/current/history 读取任务与身份；Raw/receipt 验证代码存在 | duplicate admission、drain、recovery 代码存在；Windows fping/句柄未执行 | **PARTIAL** |
| 10 | 其他有限 SSH/Telnet 任务 | Catalog config snapshot、device diagnostic、switch/optical finite owners 等 route | `run_catalog_collection` + finite runtime owners/native SSH reservation；旧 TEST owners 另有 guard | 各 owner 有 Task/Session/Raw/History proof，不同业务事实表不同 | 统一 stop/drain 代码存在；无法凭共享 scheduler 判定所有任务完整接管，未逐项执行 | **PARTIAL** |

## FIT-AP 架构差距（交给 ROG，不在本轮修改）

当前主线已经有符合要求的部分：

- 独立 FIT-AP 业务表和资源表：`fit_ap_resource_current`、`fit_ap_resource_facts`、`fit_ap_optical_current`、`fit_ap_ac` 等，见 `src/netconsole/repositories/v2_integer_foundation.py:1139-1249,1394-1399`。
- FIT-AP/AC/地址均使用正整数身份，`v2_persistent_fit_ap_target.py` 明确要求 distinct integer AC/AP identities。
- FIT-AP 通过 `fit_ap_ac` 关系由 AC 管理，正式资源 route 以 `ac_id/address_id/fit_ap_id` 读取。

但当前主线还保留显式 `assignment_period` 和地址/MAC period 语义，例如：

- `v2_integer_foundation.py:1754-1760` 的 `fit_ap_assignment_periods`。
- `v2_persistent_fit_ap_assignment.py:23-48` 更换 AC 时递增 assignment period。
- `v2_persistent_fit_ap_mac_periods.py` 的 MAC period 表。
- `v2_persistent_fit_ap_resources.py:186-214,448-649` 将 assignment period 纳入详情、历史和 Current scope。

这些字段当前更接近“AC 归属/设备替换证据”，不能直接断言就是 DHCP 租约；但它们与本轮 ROG 明确的“IP 只是每次 AC 采集的最新观测属性，不建设 DHCP 租约/地址生命周期模型”存在边界冲突，需要 ROG 确定最终契约。CW 不自行删除或改造该公共模型。

## 旁路判定

静态 `CollectionEngine(` 搜索找到的直接实例主要在 TEST、synthetic loopback、Ground wiring、OFFLINE_REPLAY 或 injected owner 文件中。未找到它们从正式 Product Catalog 入口可达的证据。结论是：

- 正式 Product：未证实 BYPASS。
- 测试/离线/历史工具是否被打包带入：NOT VERIFIED，需 package smoke/import graph 验证。
- `ProductMeshCycle` 的后台线程是 continuation，不等于第二个 Scheduler。

## 统一接管总评

正式路线“存在且大体挂接共享调度”，但以下条件尚未同时满足：当前主线集成、四库闭环执行、异常生命周期、Windows/Electron 资源释放、真实设备/Golden 数据。因此本矩阵不把任何业务标为 FULL。
