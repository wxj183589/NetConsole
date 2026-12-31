# W313 统一采集引擎专项审计

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
总体状态：PARTIAL（CODE 多数 VERIFIED；Product/Electron/Windows/Field 未由本轮执行验证）。

## 1. 核心组件与责任

| 组件 | 实际职责 | 证据路径 | 当前判断 |
|---|---|---|---|
| CollectionEngine | 单次有界 acquire/receive、Raw durable receipt、parse/project/dispatch；`COLLECT_ONLY` 与 `OFFLINE_REPLAY` 有明确限制 | `src/netconsole/core/v2_collection_engine.py` | CODE VERIFIED |
| CollectionScheduler | 固定 worker、pending queue、device key、duplicate admission、owner token、resource budget、park/release、shutdown/join | `src/netconsole/core/v2_collection_scheduler.py` | CODE VERIFIED |
| Catalog scheduler | 每个持久 Catalog 创建一套 scheduler，runtime shared 时 max_active=2，queue=4，Raw budget=4 MiB | `src/netconsole/backend/v2_persistent_collection_admission.py:68-84` | CODE VERIFIED |
| Product Owner/Runtime | 持有目标、整数身份、地址角色、generation、credential scope、Task/Raw/History terminal proof，并调用共享 admission | `src/netconsole/backend/v2_product_runtime_*.py` | CODE VERIFIED（按模块） |
| `run_catalog_collection` | 统一有限任务 submit/wait、queue deadline、native SSH reservation、停止前取消 pending；不替代 owner 的 durable authority | `v2_persistent_collection_admission.py:140-216` | CODE VERIFIED |
| Tasks/Session/Generation | 任务、会话、来源、代次和父子关系的持久身份；限制旧代次回写 | `v2_persistent_collection_tasks.py`、runtime binding/repository modules | CODE VERIFIED（静态） |
| Raw-first | 先取得 receipt/Raw，再允许 Facts/Current/History 由 exact evidence 发布 | `v2_collection_engine.py`、各 `v2_product_runtime_*` | CODE VERIFIED（静态） |
| Drain | request stop -> native exit -> Raw close/Facts/History finalization -> scheduler job/park release；不能把未证实排空当成功 | `v2_product_runtime_ssh_drain.py`、Catalog shutdown | CODE VERIFIED（静态） |
| Recovery | Catalog child/runtime admission 恢复未完成任务、Raw、parked owner；以原凭证核证后才收口/续采 | `v2_product_runtime_*_recovery.py`、`v2_persistent_catalog_child.py` | CODE VERIFIED（静态） |

## 2. 实际调度路径

正式 Product 组合点：`src/netconsole/backend/v2_persistent_catalog.py:728-860,1339-1383`。同一个 `collection_scheduler` 被传入 FIT-AP optical、AC resources、switch LLDP/ports、MR/AC Mesh、Heartbeat、config snapshot 和 diagnostic routes。Quick Ping 在 `:2251-2298` 直接调用 `run_catalog_collection`。

当前静态证据支持下面的正式路径：

```text
Electron startSelectedV2Product
 -> Catalog child
 -> open_v2_persistent_catalog
 -> open_catalog_collection_scheduler
 -> route admission
 -> owner/runtime
 -> scheduler.submit / native SSH reservation
 -> Task/Session/Generation + Raw receipt
 -> Facts parser/projector
 -> Current or History exact readback
```

## 3. 一致性检查结果

### 3.1 Scheduler bypass

没有发现正式 Product 路径构造第二套 `CollectionScheduler`。`ProductMeshCycle` 在 `src/netconsole/backend/v2_product_mesh_cycle.py:72,498,711` 使用后台 continuation thread，但每个周期仍通过 coordinator 和共享 scheduler 进行有限采集，不能静态定性为第二调度器。

静态发现的直接 `CollectionEngine()` 实例：

- `services/ground_unattended/heartbeat_v2.py`、`quick_ping_v2.py`：TEST/Windows loopback adapter。
- `services/ac/mesh_link_v2.py`、`services/online_mr/v2_switch_history.py`、`services/switch_lldp_v2.py`：injected/test owner。
- `application/rail_transit/v2_integer_trackside_switch.py`：明确为 TEST owner。
- `backend/electron_loopback_syslog.py`、`v2_ground_wiring.py`：synthetic/offline replay。
- `v2_h3c_optical_replay.py`、`v2_syslog_history_replay.py`：`OFFLINE_REPLAY`。

这些文件有运行模式/数据根 guard，未找到正式 Product 可达调用链；但当前没有执行 bundle static import 或 package smoke，故 Product 包隔离为 NOT VERIFIED，而不是 VERIFIED。

### 3.2 Owner 生命周期

有限 SSH/光衰/交换机/MR owners 都继承或复用 native drain coordinator，使用 exact owner token、parked device 和 terminal proof。Heartbeat 有 scheduled ticket 并拒绝 prior window 未 drain；Quick Ping 以 exact device key park；AC/FIT-AP runtime 对 Current 发布有 Task/History/receipt 约束。

代码路径存在不等于组合行为已经通过：本轮没有执行重复启动、单源 stop、不同源并行、异常退出、冷启恢复或真实 SSH/fping。

### 3.3 Syslog 特殊生命周期

`ProductRuntimeSyslog`（`src/netconsole/backend/v2_product_runtime_syslog.py:36-57`）是站点级 TCP+UDP owner，不是一条有限 `run_catalog_collection` ticket。其内部保留 `_owner`、`_held`、`_run` 和 finalization recovery；`start()` 通过 Raw run、site/identity/profile holds 后启动 listener；`stop()` 只有 `shutdown_resources_released` 后释放 held resources（`:418-431`）。

这属于 Catalog-owned 的受控混合资源，不是已证实 bypass；但统一采集引擎的完成条件必须额外证明：

1. TCP/UDP 是否共享同一 run/session/generation 证据。
2. 一侧 bind 失败时另一侧是否按契约继续或回滚。
3. stop/global shutdown 后 socket、listener thread、文件句柄是否真实为零。
4. Electron 异常退出后 Raw tail、Facts、History 和新一轮 listener 是否一致。
5. Syslog 与有限 collector 并发时是否受同一站点/资源预算约束。

当前这些是 NOT VERIFIED/P1，不据静态代码直接判定失败。

## 4. 资源释放矩阵

| 资源 | 代码保护 | 当前证据等级 |
|---|---|---|
| native 子进程/SSH | native SSH drain、park/release、owner shutdown、Catalog shutdown | CODE VERIFIED；Windows 进程树 NOT VERIFIED |
| TCP/UDP socket | Syslog listener owner stop、`shutdown_resources_released`、Raw close | CODE VERIFIED；实际 socket 释放 NOT VERIFIED |
| SSH/Telnet session | connection reservation、credential scope、exact target/generation | CODE VERIFIED；真实连接超时 NOT VERIFIED |
| Raw writer/file handles | Raw pair/receipt holds、close proof、Facts promotion 后释放 | CODE VERIFIED；句柄快照 NOT VERIFIED |
| SQLite | site transaction guard、resource probe、四库持有范围 | CODE VERIFIED；锁冲突/强退恢复本轮未执行 |
| temporary files | Raw/replay owners 各有 scope/recovery 处理 | NOT VERIFIED；缺本轮运行清单 |
| worker/thread | scheduler shutdown/join、Heartbeat batch coordinator、Mesh cycle、Syslog owner drain | CODE VERIFIED；8/24/72h NOT VERIFIED |

## 5. 统一引擎结论

当前代码具备统一有限任务接纳、Raw-first、身份绑定、停止/排空/恢复的实现骨架；但统一引擎不能因“没有 bypass”而判定完成。完成还需要：

- 当前主线集成后的十类 Product 闭环执行。
- Syslog 长驻资源作为混合 owner 的独立验收。
- Windows/Electron 的异常退出、冷启动和资源释放证据。
- FIT-AP 最终身份/地址契约与当前 `assignment_period` 模型的 ROG 决策。
- 未集成分支的主线回归，而不是沿用分支测试结果。
