# Collection Engine 10-Domain Matrix

核验日期：2026-12-31（UTC+08:00）  
总体：**PARTIAL；严格 FULL=0**

判定规则：只有当前 Product 入口、Owner/Scheduler、Task、Raw receipt、Facts、Current/History、停止/排空/恢复，以及当前执行证据同时成立才是 FULL。仅有类、路由、测试文件或历史报告不算 FULL。

## 调用链

```text
Electron Main/Preload
 -> persistent Catalog child
 -> open_v2_persistent_catalog
 -> Catalog CollectionScheduler
 -> authenticated Product route
 -> native Owner/Adapter
 -> integer Task/Session/Generation
 -> Raw receipt -> Facts -> guarded Current/History
 -> Renderer readback/export
```

正式装配位于 `src/netconsole/backend/v2_persistent_catalog.py`；调度 admission 位于 `src/netconsole/backend/v2_persistent_collection_admission.py`；Electron 入口位于 `apps/desktop_electron/src/main/entry.ts` 和 `v2-product-entry.ts`。

## 矩阵

| # | 领域 | Product/Owner/Scheduler | Task → Raw → Facts → Current/History | Stop/Drain/Recovery | 状态 |
|---:|---|---|---|---|---|
| 1 | AC 管理、AC 光衰 | `v2_persistent_ac_resources.py`、AC Mesh route；Runtime AC owners 进入共享 Catalog scheduler | exact identity、Raw/receipt、Facts/History 代码存在；终态 Current 有保护 | stop/cancel/parked-owner/recovery 代码存在 | **PARTIAL / TEST_ONLY+NOT_VERIFIED** |
| 2 | FIT-AP 光衰、无线资源 | `v2_persistent_fit_ap_optical.py`、`v2_persistent_fit_ap_resources.py`；FIT-AP 通过 AC 关系归属 | `fit_ap_resource_facts`、optical Current、History index、Raw pair 路径存在 | DRAIN_UNCONFIRMED/Current 保护存在；当前只做普通入口边界回归 | **PARTIAL** |
| 3 | 交换机、LLDP | `v2_persistent_switch_lldp.py`、switch ports；native SSH owner 受共享 scheduler 管理 | Task/Session/Raw receipt/History/Current exact 约束存在 | cancel/recovery/park 代码存在；真实 SSH/Windows 未运行 | **PARTIAL / NOT_VERIFIED** |
| 4 | 轨旁 AP 光衰 | `v2_persistent_trackside_ap.py` 与父子 route 复用 AC/FIT-AP/switch adapters | scope verifier、Raw/evidence readers 存在；无当前现场闭环 | parent drain 汇总存在；真实站点未验证 | **PARTIAL / NOT_VERIFIED** |
| 5 | MESH/MR 在线 | Product runtime mesh coordinator、MR/AC Mesh owners、共享 scheduler | Task/Raw slot 绑定 session/generation；History/Current 读取代码存在 | cycle stop/shutdown/drain 代码存在，在线轮次未执行 | **PARTIAL / NOT_VERIFIED** |
| 6 | MESH/MR 离线 | `v2_local_mesh_log.py` 的 OFFLINE_REPLAY 路径，禁止 live acquire | analysis Task/Raw/History/report 代码存在；A188 当前等价补丁已在分支历史 | stop/retry/recovery 代码存在；本轮未回放 Product | **PARTIAL / TEST_ONLY** |
| 7 | Syslog TCP/UDP | `v2_product_runtime_syslog.py` 为 Catalog-owned site-level owner，不是普通有限 ticket | Raw run/receipt/Facts close/History readback 代码存在；F200 parser 已修复 | stop 依赖 `shutdown_resources_released`；TCP/UDP partial bind、Electron exit、句柄释放未验证 | **PARTIAL / NOT_VERIFIED** |
| 8 | Quick Ping | Catalog quick-ping start/status/stop/batch/history/raw；共享 scheduler | Task/session/receipt/history/raw 路由存在 | batch stop/park/recovery 代码存在；当前 Product 闭环未运行 | **PARTIAL / NOT_VERIFIED** |
| 9 | Heartbeat | Heartbeat Product/native owner 通过 admission 与受控执行器 | Facts/Current/History/Raw receipt readback 代码存在 | duplicate admission/drain/recovery 代码存在；Windows fping 未运行 | **PARTIAL / NOT_VERIFIED** |
| 10 | 有限 SSH/Telnet、配置采集、诊断 | finite owners/native SSH reservation 复用 `run_catalog_collection` | 各业务 proof 代码存在，但 Facts 形态不同 | 统一 stop/drain 代码存在，未逐项完成 Product 运行证据 | **PARTIAL / NOT_VERIFIED** |

## TEST_ONLY 与正式 Product 的边界

静态 `CollectionEngine` 直接实例主要落在 TEST、synthetic loopback、Ground wiring、OFFLINE_REPLAY 或 injected owner 文件中；不能凭这些实例证明正式 Product 入口已执行。Syslog 是 Catalog-owned 长生命周期 owner，也不能用普通 finite ticket 的测试替代 TCP/UDP 生命周期验收。

## 当前验证结果

- 相关 Python Product Syslog 回归：137 PASS、1 SKIP。
- F200 H3C/旧 Facts/页面/正式传输定向测试：78 PASS。
- FIT-AP 普通 inventory、单退役、批退役 HTTP 入口：3 PASS。
- Electron GUI、Windows、真实设备、全站采集、长稳：NOT RUN/NOT VERIFIED。

