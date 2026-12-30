# 统一采集引擎最终验收报告

Gate A 状态为 **PARTIAL**。本轮主线停采复验基线为 `nc-v2@1271ecc38ad66c99a253086eed87898345b2702b`。历史源码证据按各自 SHA 记录，包含 Resident Plan 暂停、恢复和删除 `304634689`，以及调度器设备键回收。本报告继承 CW W210–W214 的 Ground 十类入口证据，补核手工和无人值守执行点、调度实例及资源边界。[接管矩阵](V2-Takeover-Gaps.md)

## 正式生产 Owner

Electron 正式入口通过 `startSelectedV2Product` 选择 `product`，启动 Catalog Child。一个局点和启动实例打开一个 Catalog 有限调度器。Ground 计划继续调用 Catalog 内既有 Owner，持久计划意图保存启动、认领和停止证据。Task 和 Session 使用原整数身份。各 Owner 以已持久保存的 Raw 和收据核验 Facts，按业务契约更新 Current 或登记 History。[Electron 入口](../../apps/desktop_electron/src/main/entry.ts) · [产品启动](../../apps/desktop_electron/src/main/v2-product-entry.ts) · [Catalog Child](../../src/netconsole/backend/v2_persistent_catalog_child.py) · [Catalog 组装及生命周期](../../src/netconsole/backend/v2_persistent_catalog.py) · [Ground 计划入口](../../apps/desktop_renderer/src/views/rail-transit/GroundNativeStartPlan.vue) · [持久计划意图](../../src/netconsole/backend/v2_product_runtime_resident_plan.py)

| 来源 | 手工和常驻执行点 | 调度、传输与证据 |
| --- | --- | --- |
| AC、FIT-AP 资源和接入记录 | 手工 AC 资源单采、批采和 Ground 批次进入同一 AC 资源 Coordinator。资源确认后登记 FIT-AP 的 Static 写入是维护入口 | 单次经公共有限派发，批次按空槽提交。原 SSH 命令输出与收据先于资源 Facts、有效 Current 和地址归属期 History。[路由](../../src/netconsole/backend/v2_persistent_ac_resources.py) · [Owner](../../src/netconsole/backend/v2_product_runtime_ac_resources.py) · [批次](../../src/netconsole/backend/v2_product_ac_resource_batch.py) |
| FIT-AP、轨旁 AP 光衰 | 光衰单次、轨旁父子批次和 Ground 目标进入 Optical Coordinator | 单采和子任务共用 Catalog Scheduler、精确 AP/AC 地址及依赖键。子任务以原光衰 Raw 和收据结算，历史按原 AP、管理地址和位置连续性读取。[路由](../../src/netconsole/backend/v2_persistent_fit_ap_optical.py) · [Owner](../../src/netconsole/backend/v2_product_runtime_optical.py) · [批次](../../src/netconsole/backend/v2_product_optical_batch.py) |
| 交换机端口、端口光衰 | 正式端口面板、轨旁关联的子采集与 Ground 轮次复用 Catalog Switch Collection Service | 同一 Scheduler 调用端口 Owner；验证 SSH 命令事实、光模块历史、原 Task/Session 与 Raw。已准入目标和后续轮次有独立停采边界。[路由](../../src/netconsole/backend/v2_persistent_switch_ports.py) · [Owner](../../src/netconsole/backend/v2_product_runtime_switch_ports.py) · [Ground 轮次](../../src/netconsole/backend/v2_product_switch_cycle.py) |
| LLDP | 手工邻居采集、轨旁子采集与 Ground 轮次复用同一 Switch Collection Service | 同一 Scheduler 调用 LLDP Owner，经 SSH 持久命令回执及邻居证据，已核验结果可按原局点、设备和端口读回。[路由](../../src/netconsole/backend/v2_persistent_switch_lldp.py) · [Owner](../../src/netconsole/backend/v2_product_runtime_switch_lldp.py) · [共享派发](../../src/netconsole/backend/v2_catalog_switch_collection_service.py) |
| AC/MR MESH、在线 MR、车载 MR | MR Mesh-Link、AC Mesh-Link、MR 切换历史、Channel Busy、Radio 统计分别按操作选择原生 Owner。其有限请求和已支持在线周期共用 Catalog 调度 | SSH 使用原设备、地址和需要时的 Radio。Mesh-Link 有 Current，切换和 Radio 按原 Task/Session、Raw 与 History 回放。周期组有界，Radio 持久计划冷启与现场车辆仍待验。[有限路由](../../src/netconsole/backend/v2_persistent_mr_mesh_link.py) · [Owner](../../src/netconsole/backend/v2_product_runtime_mesh.py) · [周期](../../src/netconsole/backend/v2_product_mesh_cycle.py) |
| Quick Ping | 单目标正式路由执行 `run_catalog_collection`，直接批次和 Ground 探测轮次复用 ProductQuickPingBatch | Catalog 有限票约束设备及并发。受管 fping 进程输出按精确原探针、Task/Session、地址及 Raw 回执结算。页面显示本次探测结果。[Catalog 单次入口](../../src/netconsole/backend/v2_persistent_catalog.py) · [批次](../../src/netconsole/backend/v2_product_quick_ping_batch.py) · [进程传输](../../src/netconsole/application/rail_transit/v2_persistent_quick_ping_native.py) |
| Heartbeat | 产品直接窗口与 Ground 选择使用 Heartbeat Owner，直接多目标窗口与 Ground 多目标复用 ProductHeartbeatBatch | 两种产品路径均由 Catalog Scheduler 管理有限票。持久 fping 槽回执绑定原 Task/Session；失败或未执行槽保留有效 Current 并可核验历史。[单窗口](../../src/netconsole/backend/v2_persistent_heartbeat.py) · [多目标](../../src/netconsole/backend/v2_product_runtime_heartbeat_batch.py) · [进程和原结果](../../src/netconsole/application/rail_transit/v2_persistent_heartbeat_desktop.py) |
| Syslog / WMESH 上报 | 正式重开监听和 Ground 计划均进入 ProductRuntimeSyslog 与 IntegerSyslogDesktopRuntime。WMESH 事件由这一监听链提供原始消息 | 监听共享局点身份、写入保护、磁盘预留和 Catalog 整体停机。TCP、UDP 有独立的监听及有界接收缓冲，TCP 上限为 32 个客户端；监听持有自己的运行会话，有限 Scheduler 无监听票。原消息、回执、已核验事件、History/回放按原 Run/Session 结算。[Syslog Owner](../../src/netconsole/backend/v2_product_runtime_syslog.py) · [入口运行时](../../src/netconsole/application/rail_transit/v2_integer_syslog_desktop.py) · [接收缓冲及排空](../../src/netconsole/services/ground_unattended/integer_syslog_ingress.py) · [TCP 限额](../../src/netconsole/services/local_network_services/syslog_tcp_transport.py) · [WMESH 事件回放](../../src/netconsole/backend/v2_ap_connection_history.py) |
| 其他正式设备采集 | 配置快照、设备诊断、保存配置后核证都注册在 Catalog，执行共享有限票 | 这些操作与人工交互终端的产品作用域不同。终端使用自己的会话和相同 SSH 容量。主机、TCP 独立诊断与本地 MESH 文件分析各用专用有界执行；文件分析有自己的历史和停机确认。[配置快照](../../src/netconsole/backend/v2_persistent_config_snapshot.py) · [设备诊断](../../src/netconsole/backend/v2_persistent_device_diagnostic.py) · [保存后核证](../../src/netconsole/backend/v2_persistent_config_save_force.py) · [终端传输](../../src/netconsole/services/terminal_transport_io.py) · [本地文件分析](../../src/netconsole/backend/v2_local_mesh_log.py) |

核实范围内，正式有限采集未发现第二个设备任务 Scheduler。AC、光衰的两个线程池是有界批次提交器，每个子任务仍走 Catalog 票。Ground 和 Mesh 周期线程拥有轮次及停止信号，实际设备派发仍进对应 Owner 的既有准入。`CollectionEngine.execute` 在部分采集、离线解析及隔离链路中使用，正式有限执行共享的是 Catalog Scheduler。普通 Backend 的 Ground 路由、隔离 TEST 样本及离线回放按各自入口核对。[公共 Engine](../../src/netconsole/core/v2_collection_engine.py) · [普通 Backend 路由](../../src/netconsole/backend/api/ground_unattended_router.py) · [隔离 Ground 执行](../../src/netconsole/application/rail_transit/v2_ground_wiring.py) · [MR 切换记录采集](../../src/netconsole/services/online_mr/v2_switch_history.py) · [Ground 周期线程](../../src/netconsole/backend/v2_persistent_unattended.py)

## 预算和结算

原生 Product 的一个局点、一个 Catalog 启动实例最多同时执行 2 个有限任务。共 4 张已准入票计入活跃、等待和未确认排空保留项，Raw 总预留为 16 MiB。设备与依赖键互斥；具体操作还可要求独占屏障。有限入口在提交和实际开始时检查资源。等候任务有 5 秒开始期限，已开始的任务等待原 Owner 结算。取消传给原任务/会话及原 transport，关闭未确认时保留对应设备及预留。[Catalog 准入](../../src/netconsole/backend/v2_persistent_collection_admission.py) · [状态和预算计数](../../src/netconsole/core/v2_collection_scheduler.py) · [SSH 精确派发和停采](../../src/netconsole/backend/v2_product_runtime_ssh_drain.py)

SSH 实际连接由共用传输层在拨号前拿槽。固定 Windows Product 的默认 16 槽共享范围是同一操作员、同一受保护根目录。原生采集与 SSH 终端走同一预算。J003 让等待 SSH 租约的任务保留准入票和 Raw 预留，取得原生租约后才占用派发槽。已派发任务数和实际打开连接数仍分别计量。Catalog 的磁盘/CPU/RSS 资源快照未提供 SSH 连接量。场景化验证可以从 transport 端观察实际连接和释放。[原生 SSH 预算](../../src/netconsole/services/v2_native_ssh_budget.py) · [拨号与关闭](../../src/netconsole/application/rail_transit/v2_fit_ap_host_session.py) · [受管跨进程测试](../../tests/test_v2_product_operator_ssh_budget.py)

## 定向测试和运行证据

| 源码及环境 | 运行结果与验证范围 |
| --- | --- |
| `ceba9233feb8185bf49c17c29716c4925f122ec7`，Windows 隔离 fixture | **46 PASS，0 FAIL/SKIP**。公共 Scheduler/Engine、两对跨来源取消、轨旁读链及局点切换。证据 `J001-collection-engine-acceptance/ceba9233f-linear-junit.xml`。[Scheduler](../../tests/test_v2_collection_scheduler.py) · [Engine](../../tests/test_v2_collection_engine.py) · [跨源 AC/MR](../../tests/test_v2_product_ac_mr_ssh_budget.py) · [跨源端口/LLDP](../../tests/test_v2_product_cross_owner_ssh_budget.py) · [局点切换](../../tests/test_v2d_trackside_site_switch.py) |
| `ceba9233feb8185bf49c17c29716c4925f122ec7`，Product TestClient、隔离 SQLite、回环 TCP/UDP | **18 PASS，0 FAIL/SKIP，107 deselected**。双协议两轮、半启动回收、单源计划精确停采、UDP 接收故障和 TCP accept 故障组合。证据 `J001-collection-engine-acceptance/ceba9233f-listener-junit.xml`。[Syslog 定向回归](../../tests/test_v2_product_runtime_syslog.py) |
| H 跨来源 `340d70a30b96ceecdc1112e418a8f7e5f0c1a4d6`，Windows 单进程 Product Catalog、隔离 SQLite、socketpair、合成 SSH | **8 PASS，0 FAIL/SKIP**。AC/FIT-AP 与 MR Mesh-Link，端口与 LLDP 各测取消持有者和等待者。每例 2 个已派发任务，模拟 SSH 峰值 1、等待 1、Raw 预留 8 MiB。取消返回 HTTP 202、`DRAIN_PENDING`，耗时 11.645–12.469 ms；持有者获准退出后归还槽位 1.398–2.039 ms；重复取消读回 `DRAINED` 为发起后 76.986–212.217 ms。结束后 socket、活跃票、等待票、保留票及 Raw 预留均为 0，原 Task/Session、History 和应有 Raw 对应。该组未测 OS 级线程、进程泄漏或现场时延。证据 `H-gate-a-cross-source-ssh/mainline-340d70a3-01/verified-result.json`。 |
| 历史受管证据，保留原 SHA | D176 `f445abeb` 验证监听停采后精确区分已准入与未准入，Ground 扩展有父提交同现的一项失败。D179 `c3e93cc85` 验证读锁延迟和原 Raw 结算，宽回归有一项父提交同现失败。D184 `33a8eca97` 验证认领后连续强退与原任务恢复。H037 `dab871b25` 验证同一操作员固定根跨进程容量及异常释放。各项测试与适用边界保留在接管账本。[历史记录](V2-Takeover-Gaps.md) |

本轮生产改动为 `ceba9233feb8185bf49c17c29716c4925f122ec7` 的 Scheduler 与配套回归。父基线完成 2,000 个不同设备后，有限资源计数归零，但公平性历史仍保留 2,000 个设备键。现使用已有票号处理同优先级、同提交时刻的 FIFO，保留优先级老化逻辑并回收完成设备键。Regression 在固定时钟下检查设备键释放和相同时间的准入次序。生产文件 Ruff PASS，测试文件的 8 个 E702 在父基线已存在。[Scheduler 源码](../../src/netconsole/core/v2_collection_scheduler.py) · [定向回归](../../tests/test_v2_collection_scheduler.py)

## 默认 SSH 预算耗尽复验

J002 在 `d8f33cbd59901d8a8726985cb617e7b2099ed3ed` 使用隔离 Product Catalog 和 16 个真实预算租约，复现 2 个等待 SSH 的端口及 LLDP Owner 占住全部有限槽。独立 Quick Ping 和 Heartbeat 入队后，计数为 2 活跃、2 等待、16 MiB Raw 预留。两个探测分别在 5,004 ms 和 5,008 ms 返回 HTTP 503，均未启动 fping。精确取消原端口 Task/Session 用时 44 ms，预算仍满时两项探测均可恢复。释放一个 SSH 槽后，原 LLDP 成功，连接关闭。原 Syslog Run/Session 可独立排空、封账并回读 TCP/UDP 历史。最终票据、Raw 预留及保护占用归零，16 个 SSH 槽均可重新取得。探针 2 PASS 表示成功复现和恢复，当时默认预算隔离为 PARTIAL，后续 J003 集成与复验见下节。证据 `J002/d8f33cbd-saturation/junit.xml`、`j002_two_waiting_finite_owners.json` 和 `j002_non_ssh_progress.json`。

## Gate A 逐项裁定

在 `761c85871c87f4d85303d49a39b16f0e101bcad5` 上，Electron Product 局点切换合同 **30 PASS**，Backend Manager 生命周期定向 **10 PASS**。Electron Main 在 A→B 时先确认旧 owned window 和 Catalog child 关闭，再以新 launch 和 token 启动后继 child。验证覆盖旧 child 未确认时禁止新 owner、11 个合成 Owner 排空、监听器和 SQLite 关闭后的冷读、重复 token 拒绝。[切换调用链](../../apps/desktop_electron/scripts/persistent-catalog-switch.mjs) · [切换回归](../../apps/desktop_electron/scripts/persistent-catalog-switch.test.mjs) · [Backend Manager 回归](../../apps/desktop_electron/tests/backend-manager.test.ts)

在 `0c16e195e8a5fca1e2c76cb4bddd78cc07e9e1de`，真实 Windows Product Python child 双局点冷切换 **1 PASS**。A 接收并按原 Task/Session 归档一条回环 UDP Syslog，校验 Raw 收据、Facts 和 History。A 退出后可独占重绑 UDP 端口并独占打开四库。B 以新进程和启动身份打开独立四库，设备、任务及历史隔离，A 四库摘要保持一致。两侧四库 `quick_check` 均通过。B 拒绝旧局点和启动身份（409）及旧 token（401）。证据 `A-GateA-product-sites/0c16e195e8-dual-07/summary.json`。本次使用隔离 CONTROL/DATA 和最小静态页。原生 Windows GUI、真实设备、跨账户和长稳待验。

组合源码 `aa820ec14c80de042d3f15f1c6edd76aa22c1896` 验收了 J003 与 A181。J003 的 [Catalog 派发](../../src/netconsole/backend/v2_persistent_collection_admission.py) 在共用 [Scheduler](../../src/netconsole/core/v2_collection_scheduler.py) 申请原生 SSH 租约，等待期间保留原票及 Raw 预留，成功派发后把租约交给连接持有方。正式提交为 `eedccceed1fb29c4719a411f37298804fbb91ec0`、`3ef1e3790f6d5f4965577561d0add5cd8b6c129e`。A181 `c9a07e376522ae8293913cb8f1e1d2a0fb4a1c09` 从[原生监听和排空](../../src/netconsole/backend/v2_product_runtime_syslog.py)保存全协议绑定失败且未准入的正向证明，由[计划停止和冷启动恢复](../../src/netconsole/backend/v2_product_runtime_resident_plan.py)核验原代次、Raw 目录、Tasks 和 History 后结清。

| 集成复验 | 实际结果 |
| --- | --- |
| Scheduler、端口/LLDP、AC/MR、Ground 与 Windows CONTROL | **227 PASS，1 FAIL，5 POSIX SKIP**。6 项受管派发场景全部通过。16 个原生 SSH 租约满载时，端口和 LLDP 两张原票仍等待，派发槽为 0、Raw 预留 8 MiB，Quick Ping 与 Heartbeat 可执行，TCP/UDP Syslog 封账 2 条。精确取消约 38 ms，交互过期约 324 ms，结束后派发、队列和 Raw 预算归零，16 个租约可重取。Ground 轮次失败发生在原轮次还未准入时，父基线产生相同的初始 WAITING 时序；独立复跑 3 PASS。证据 `.local-reports/ROG-J003-Gate-A-aa820ec14-64e2.xml` 和 `.local-reports/ROG-J003-cycle-origin-aa820ec14-64e2.xml`。 |
| D176 与 A181 原计划冷停、封账和后继启动 | **46 PASS**，另有同站 Syslog 封账期间 Quick Ping 历史并行回读 **1 PASS**。全监听失败且正向证明完备时，冷启动可结清原计划并再次合法启动；证据缺失、篡改或 Raw 不符继续拒绝，旧 Run 无可归档任务时无新增 Raw、Task、Session 或 History。有效受理的旧轮次继续按原任务排空。首次调用的 CONTROL 路径命名不合规，39 个夹具 setup 错误由更正后的批次复验。证据 `ROG-aa820ec14/a181-managed.xml` 和 `a181-archive-control.xml`。 |
| J004 地面交换机轮次时序 | **49 PASS**，集成 `d06f1b09ee5217a316b5373d454d0d2a61883e63`。测试在轮次真正开始后辨认周期之间的 `WAITING`，保留业务断言、范围和超时。父基线及组合源码延迟首次准入后，三个原用例各 3 PASS。证据 `.local-reports/ROG-J004-postmerge-d06f1b09e.xml`。 |
| H-GateA 四轮混合资源释放 | **PASS（有限样本）**。在 Windows CONTROL 与隔离 SQLite 中完成四轮端口、LLDP、Quick Ping、Heartbeat、TCP/UDP Syslog 混采。每轮 16 个 SSH 租约满载时保留 2 张等待票，混跑采样为 1 活跃、2 等待、12 MiB Raw 预留，精确取消 26.47–34.25 ms，LLDP 对端 EOF，Syslog 每轮按原 Run/Session 封账 2 条。每轮结束槽、票和 Raw 预留归零，16 个租约均可重取。业务线程从 13 回到 9，Catalog 退出回到 1。两轮预算文件及 ACL 竞争探查为 86/85 次、0 获取、正常退出，最长打开 1.40 ms。四轮不足以判定长稳，证据 `H-GateA-multi-round/31c0fa82-1798658117244`。 |
| H Windows 24 轮混合资源采样，`18bf7bc35d380036605d7f8f16307e77bcd0f9cf` | **1 PASS（103.997 秒隔离运行）**。受控 SSH、真实回环 fping 及 TCP/UDP Syslog 共存。每轮最多 2 等待、2 派发、16 MiB Raw 预留，排空后三项归零并可重取全部 16 个 SSH 租约。24 条 LLDP 连接对端收到 EOF，48 个 fping 子进程退出并关闭 stdout。96 条 Heartbeat Facts 与 330 条 Syslog Facts 已核对。操作系统线程峰值 46，Catalog 退出后回到初始 27。首轮与末轮排空后 RSS 为 208.10 和 209.64 MiB，运行峰值 209.91 MiB。证据 `H-GateA-soak/18bf7bc3-1798669007954`。T18 的 8、24、72 小时分段仍待验。 |
| H Windows 原生 fping 回环，`f8f8b8f480d7288256d4e0e12f26107dfbdfcd19` | **3 PASS**。本机批准的随包 fping 5.5 和 Cygwin DLL 与来源清单匹配。Quick Ping 通过正式 Catalog 路由运行，子进程退出码为 0，三条回应和原 Task/Session、Raw 回执绑定，独立批准的新启动可回读相同 Facts，进程预算归还。Heartbeat 的两项 Windows 组件探针验证正常回读与停止后仅保留已确认前缀、子进程退出。证据 `H-GateA-native-fping/f8f8b8f4-1798659076898/pytest.xml`。 |
| H Heartbeat 正式路由，`f8f8b8f480d7288256d4e0e12f26107dfbdfcd19` | **2 PASS**。Windows 本机回环和真实随包 fping 子进程，Catalog 授权及 DATA/CONTROL 句柄使用隔离夹具。自然结束 16 条回应，精确停止保留 1 条回应并取消 15 个任务。冷启后原 16 对 Task/Session 与 Facts、Current、History 回执和 Raw 对账一致。子进程及输出流关闭，进程预算和调度槽归零。证据 `H-GateA-heartbeat-catalog/f8f8b8f4-1798659759778/pytest.xml`。 |
| A 单设备握手超时，`f083156bc853954bc61d91b910d483515f5a5cf2` | **1 PASS**。隔离 Catalog 在真实 TCP 回环故意不发送 SSH banner，端口采集由实际 Netmiko 握手进入生产连接超时处理（测试缩短超时至 3 秒）。端口原 Task/Session 持久为失败，未执行命令，因此无 Raw 回执或 Facts。独立 LLDP 等到连接容量后以原任务完成，回放 214 字节合成 Raw。两个套接字关闭，等待票、活跃槽和 Raw 预留归零，SSH 容量立即可重取。证据 `A-GateA-faults/f083156bc-mixed-ssh-setup-timeout-01/results.xml`。 |
| A 同 Catalog 命令中断，`f083156bc853954bc61d91b910d483515f5a5cf2` | **1 PASS**。真实 TCP 回环 SSH 中，FIT-AP 光衰收到部分回显后断开，原 Task/Session 结算为 `RAW_ONLY / FIT_AP_OPTICAL_SSH_DISCONNECTED`，保留 34 字节 Raw 和收据及原有效 Current。LLDP 在光衰独占期间保留 Scheduler 准入，随后以原 Task/Session 完成 1 条 Fact 和 210 字节 Raw。两条连接均观察到客户端 EOF，等待、派发和 Raw 预留归零。重放光衰令牌返回 403，Task/Session、History 和拨号数未增加。证据 `A-GateA-faults/f083156bc-mixed-real-ssh-disconnect-04/results.xml`。 |
| H 混合父批精确重试，`5c1262d668dcab218e01a16372739e6a4df8c8de` | **1 PASS**。隔离 Catalog 的原轨旁父批从排空未确认收敛为部分成功。AC 原 Task/Session 保留有效观测，FIT-AP 原 Task/Session 失败并保留 Raw 和收据，重复停止及启动未产生重新派发。冷启可回放原 Archive/Raw。同站真实随包 fping Heartbeat 产出两条回环回应。TCP/UDP Syslog 各归档一条，16 个 SSH 槽均可重取，调度、Raw 及进程预算归零。证据 `H-GateA-parent-retry/5c1262d6-1798661691390/pytest.xml`。 |
| D191 恢复轮次 Syslog 停止，源提交 `f7c2e3f7b43683d5e5c429e3613f93a0d1ff48b7` | 原失败追踪在首异常前截断。受控锁竞争复现同型异常链，测试把瞬态 `BUSY` 当作稳定状态断言后，直接 Catalog 夹具只探测一次便报退出未确认。相同竞争下受管 Host 经过 `pending → closed` 正常退出。修复仅让测试在原 10 秒期限内等待同轮稳定状态，原断言与业务代码保持。任务分支宽组合 **143 PASS、2 SKIP**，另有受控锁竞争 **2 PASS**、实际回环 Host stop **1 PASS**。恢复轮的三个 Raw 和封账记录齐全。证据 `D190-gateA-wide-audit`、`D191-resumed-syslog-test-snapshot`。[回归](../../tests/test_v2_product_runtime_syslog.py) |

D191 合入 `1271ecc38ad66c99a253086eed87898345b2702b` 后，Windows 主线恢复轮全参数和两项受管 Host 停止与排空验证 **19 PASS**。证据 `ROG-D191-integration`。

| 验收项 | 结果 | 剩余验证及退出条件 |
| --- | --- | --- |
| 所有正式 Owner 已盘点 | PASS | 覆盖上述十类核心来源、WMESH、MR 在线子操作和额外设备采集。 |
| Scheduler 统一 | PARTIAL | 有限生产采集共用同一 Catalog Scheduler。Syslog/WMESH 有受管监听生命周期和独立入站限额。A、F 与 ROG 按监听和有限任务模型确认共同管理验收，验证监听、探测与 SSH 同时满载时的限额、隔离和排空。 |
| 准入和并发预算统一 | PARTIAL | J003 复验通过默认 16 SSH 租约满载下两张原票等待、非 SSH 探测继续派发及预算释放。四张等待票可占满 16 MiB Raw 预留，届时准入有界拒绝。仍待核验长期混合负载下派发锁内 Windows 文件/ACL 操作的延迟。 |
| 连接及资源生命周期统一 | PARTIAL | J003/A181/H 的有限混合、取消、封账和跨进程预算证据通过，资源在每轮归零。真实 fping 已在本机回环验证 Quick Ping、Heartbeat 正式路径。真实设备、跨账户和长时间资源增长曲线待验。 |
| 取消、超时、重试正确 | PARTIAL | 已验证等待及在途取消、端口握手超时后的 LLDP 续跑、FIT-AP 中断后的原任务归档、光衰令牌重放拒绝及混合父批精确重试。实际设备断网和长时间接近预算上限条件下的表现待验。 |
| 排空和异常恢复正确 | PARTIAL | A181 已复验 F189 的全监听未准入冷启动、重复停止、坏证拒绝和后继合法启动。D176 的交换机与 Syslog 已受理任务原位排空回归通过。跨进程资源与真实生产负载的剩余验收见下文。 |
| 无未解释生产绕行路径 | PARTIAL | 所列原生有限路径未发现另开 Scheduler；监听和专用工具边界见上表。A、F 以共存时总资源上限和同一宿主排空证明入站监听受统一管理。 |
| 跨来源资源释放通过 | PASS（隔离限额场景） | J003 六项受管场景和 H 四轮混采覆盖受控 SSH 的保留、取消、关闭和释放。默认容量、多进程运行、真实设备和现场条件见上列。 |

长期运行结论为 **NOT VERIFIED**。H 已验证隔离混采可持续采样和排空；T18 需要在 2C4G、4C8G 两档分 8、24、72 小时核对 RSS 斜率、观测丢失、切站耗时和退出连接数。A/F 在已批准的独立 Windows 账户和受保护根核验预算隔离。ROG 在真实 Electron 会话复验混采停机、局点切换和旧局点回读，现场负责人补齐真实设备资源释放与证据对账。[T18 验收矩阵](../architecture/netconsole-v2/implementation-roadmap/06-ACCEPTANCE-MATRIX.md)

T18 首个 8 小时段的环境核验为 **BLOCKED**。已核实的 VirtualBox 客体为 4C/6GiB，所需两档独立真机、同源正式制品和数据集尚待落实。现有 TEST 采样覆盖受管资源，正式验收还需记录 Electron 可交互的切站终点，并在停机后逐源核对原 Task/Session、Raw、Facts、History 及 TCP/UDP 连接和租约。[T18 依赖](../architecture/netconsole-v2/implementation-roadmap/04-DEPENDENCY-GRAPH.md)
