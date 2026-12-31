# W312 统一采集引擎独立架构审计

状态：PARTIAL  
审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
范围：当前 `nc-v2` 的正式 Product 装配、统一有限调度、长驻资源、停止/排空/恢复和测试隔离。只读检查，不修改生产代码。

## 1. 责任边界

| 组件 | 当前源码职责 | 证据 |
|---|---|---|
| `CollectionEngine` | 单次 capture 的 bounded acquire -> durable Raw receipt -> parse/project/dispatch；区分 `STANDARD`、`COLLECT_ONLY`、`OFFLINE_REPLAY`，不拥有 sockets/threads/data roots | `src/netconsole/core/v2_collection_engine.py` |
| `CollectionScheduler` | Catalog 内有限任务 admission；固定 worker、pending queue、device active key、owner token、resource budget、park/release、shutdown/join | `src/netconsole/core/v2_collection_scheduler.py` |
| `open_catalog_collection_scheduler` | 每个已打开 Catalog 创建一个正式 scheduler；默认 max_active=1，runtime-shared 为 2，queue=4，Raw budget 4 MiB | `src/netconsole/backend/v2_persistent_collection_admission.py:68-84` |
| Product `Owner` / `Runtime` | 持有目标、身份、地址、generation、credential scope 和 terminal proof；调用 scheduler admission 后执行本业务 transport/parse/projection | `src/netconsole/backend/v2_product_runtime_*.py` |
| `run_catalog_collection` | 所有有限 Product collect 的统一提交/等待/取消前置，负责 queue deadline、native SSH reservation、owner outcome，不替代 owner 的 durable authority | `v2_persistent_collection_admission.py:140-216` |
| `Task Center` | Durable admission、session/task identity、terminal outcome；各 owner 用 exact Task/History/Raw proof 决定 Current/History | `src/netconsole/backend/v2_persistent_collection_tasks.py` 及各 runtime owner |
| `Session` / `Generation` | 绑定一次 launch/source/device/address 的证据范围，阻止旧代次或错误地址回写 | `src/netconsole/backend/v2_product_runtime_admission.py`、各 runtime binding/receipt 模块 |
| `Drain` | Owner request stop -> native resource exit -> Raw close/Facts promotion -> scheduler job/park release；未证明则保留 `DRAIN_UNCONFIRMED` | `src/netconsole/backend/v2_product_runtime_*.py`、`v2_persistent_catalog.py:3881-4008` |
| `Recovery` | Catalog cold start/recovery 读取未完成 Task/Raw/parked owner，只有 exact evidence 才回收或发布 Current/History | `src/netconsole/backend/v2_product_runtime_*_recovery.py`、`v2_persistent_catalog_child.py` |

## 2. 正式 Product 路径

```text
entry.ts
  -> startSelectedV2Product()
  -> persistent Catalog child
  -> open_v2_persistent_catalog()
  -> one Catalog CollectionScheduler
  -> install_persistent_*_route(... scheduler=collection_scheduler)
  -> native runtime owner / run_catalog_collection()
  -> Tasks admission + session/generation + Raw receipt
  -> parser / immutable Facts
  -> guarded Current or terminal History
  -> renderer API consumer
```

主装配证据：`src/netconsole/backend/v2_persistent_catalog.py:728-860,1339-1383`。该处把 Heartbeat、FIT-AP optical、AC resources、switch LLDP/ports、MR/AC Mesh、config snapshot、diagnostics 都传入同一个 `collection_scheduler`。Quick Ping 在 `:2251-2298` 显式调用 `run_catalog_collection`。

## 3. 调度一致性审计

### 3.1 未发现已证实的正式 Product 第二套 Scheduler

静态路径显示有限 Product collectors 都收到 Catalog scheduler；`CollectionScheduler` 的构造集中于 `open_catalog_collection_scheduler`。`ProductMeshCycle` 在 `src/netconsole/backend/v2_product_mesh_cycle.py` 建立 continuation thread，但每一轮仍通过 coordinator/native finite SSH drain 使用共享 scheduler；它不是第二个 admission queue。

### 3.2 长驻 Syslog 是受控例外，仍需验收

`ProductRuntimeSyslog`（`src/netconsole/backend/v2_product_runtime_syslog.py:36-57`）是站点级 TCP+UDP owner。它通过 Catalog 的 trusted runtime admission、site/identity hold、Raw run、Facts promotion 和 `shutdown_resources_released` 形成产品生命周期，但不表现为 `run_catalog_collection` 的有限 ticket。`stop()` 只有在 owner 已确认释放后才关闭 held resources（`:418-431`）。

这不是已证明的绕过；但它是统一引擎审计中最重要的混合资源边界：必须有 TCP/UDP start -> receive -> stop -> socket/thread/file-handle release -> Raw/Facts/History close 的 Product 证据，否则只能 `PARTIAL`。

### 3.3 直接 `CollectionEngine()` 的非 Product 消费者已发现，但未证实进入生产

静态结果包括：

| 文件 | 用途/保护 | 审计判定 |
|---|---|---|
| `services/ground_unattended/heartbeat_v2.py` | Windows TEST loopback/fping shards | TEST-only guard；需打包隔离核验 |
| `services/ground_unattended/quick_ping_v2.py` | opt-in TEST adapter | TEST/runtime guard；未找到 Product path |
| `services/ac/mesh_link_v2.py`、`services/online_mr/v2_switch_history.py`、`services/switch_lldp_v2.py` | injected/legacy test owners | TEST/data-root guard；不应作为 Product owner |
| `application/rail_transit/v2_integer_trackside_switch.py` | injected transport test owner | 明确拒绝非 TEST runtime |
| `backend/electron_loopback_syslog.py` | synthetic Electron loopback | synthetic test only |
| `application/rail_transit/v2_ground_wiring.py` | historical/offline replay wiring | replay/test only |
| `services/v2_h3c_optical_replay.py`、`v2_syslog_history_replay.py` | OFFLINE_REPLAY | 离线工具，不能进入 Product capture |

结论：本轮没有 `BYPASS` 证据；打包静态图、Windows Product smoke 仍是 NOT VERIFIED。

## 4. 生命周期与资源审计

| 资源 | 释放机制的代码证据 | 当前结论 |
|---|---|---|
| 子进程 / native SSH | `RuntimeFiniteSshDrainOwner`、`v2_product_runtime_ssh_drain.py`、scheduler park/release；Catalog shutdown 先 request owner stop 再等 drain | CODE VERIFIED；Windows 进程树未执行，NOT VERIFIED |
| TCP/UDP Syslog socket | `ProductRuntimeSyslog.stop()`、listener owner、`shutdown_resources_released`、Raw close/finalization recovery | CODE VERIFIED；长驻 listener 的实际 socket/线程释放 NOT VERIFIED，P1 |
| SSH/Telnet session | finite owner 的 native dispatch reservation、credential scope、exact terminal proof | CODE VERIFIED；实际设备/超时/强退 NOT VERIFIED |
| 文件句柄 / Raw writer | Raw pair/receipt hold、owner shutdown、Facts promotion 后 release | CODE VERIFIED；运行时句柄计数 NOT VERIFIED |
| SQLite connection / transaction gate | `hold_site()`、`transaction_guard()`、Catalog scheduler resource probe；四库写入在 owner/reader 中有 guard | CODE VERIFIED；锁冲突恢复未执行 |
| 临时文件 | 各 Raw/replay owner 保留 scope 并在 close/recovery 处理；未有本次运行清单 | NOT VERIFIED |
| 后台线程 / async worker | scheduler worker join；Heartbeat batch coordinator、Mesh cycle、Syslog listener 各自有 drain/shutdown property | CODE VERIFIED；Windows 8/24/72h 资源证据 NOT VERIFIED |

## 5. 关键缺口

### P1-W312-01：统一生命周期缺少当前 Product/Electron/Windows 执行证据

证据边界：源码和测试资产存在，但本轮没有运行正式 Product。无法证明十类业务均已实际通过启动、重复启动、单源停止、全局停止、排空超时、异常退出、冷启动恢复、多源并发和单源失败继续。

建议：ROG 用隔离四库在 Windows Product 入口执行一组逐项证据测试，记录 Task/session/generation、Raw receipt、Current/History 和进程/socket/句柄快照。

### P1-W312-02：Syslog 混合资源边界需要独立契约

`ProductRuntimeSyslog` 不走有限 scheduler ticket，但与 Catalog admission、Raw/Facts/History、site guard 绑定。需要明确并验证它与有限 collector 的并发预算、全局 shutdown 顺序、TCP/UDP partial-bind、retry-missing 和 stop/drain 的统一状态契约。

### P1-W312-03：未集成专项会影响接管闭环

以下分支仍未进入 `origin/nc-v2`：A188（offline MESH exact stop）、B214（FIT-AP same-IP isolation）、C192/C193（identity/current MAC）、D194（trackside LLDP address period）、E211（vehicle role window）、F200（H3C year parser/Facts replay）。这些不是本轮重复开发建议，而是必须由 ROG 先确认是否集成、再做主线回归的依赖。

### P2-W312-04：测试/离线直接 Engine 实例的打包隔离未复核

源码有 TEST/OFFLINE guard，未见正式入口调用，但本轮未运行 package smoke 或静态 bundle allow/deny 复核。建议只补充打包/入口检查，不要删除有效历史解析能力。

## 6. 现有成果集成状态

| 成果 | 远端分支 tip | 与 `origin/nc-v2` 的关系 |
|---|---|---|
| A187 | `f11707f...` | patch-equivalent 已在主线，主线等价提交为 `9d2b351...`；不要重复开发 |
| F199 | `aad02df...` | patch-equivalent 已在主线，主线等价测试提交为 `3b7374d...`；不要重复开发 |
| A188 | `bbc7a2c...` | 未集成，4 个 `+` patch |
| B214 | `f720ceec...` | 未集成，5 个 `+` patch |
| C192/C193 | `3e1eff...` / `e22fa7...` | 未集成 |
| D194 | `d886c07...` | 未集成，3 个 `+` patch |
| E211 | `5e607ba...` | 未集成，2 个 `+` patch |
| F200 | `08dfcde...` | 未集成，3 个 `+` patch |

上述状态来自 `git cherry origin/nc-v2 origin/<branch>`；`+` 表示未被主线识别为等价 patch，不能写成“已集成”。

