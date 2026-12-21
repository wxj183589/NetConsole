# NC-V2-COLLECTION-AUDIT-001 — 统一采集与任务生命周期审计

审计基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。审查链：界面/API → 应用服务 → 调度 → 采集 → Raw 落盘 → 解析 → Facts → 查询 → 实时/回放 → 停止/取消/归档/释放。

## 一、全局并发预算缺失（NC-AUD-010，P0/E1）

- V2 引擎：`core/v2_collection_engine.py:167-213`，`Limits` 与 `CollectionEngine.__init__` 为**实例级** `BoundedSemaphore`（默认并发 2、单响应 256KiB、总预算 64MiB）；每个 wiring 工厂各自 `new` 引擎，互不共享。
- 正式链：`services/job_center/local_process_adapter.py` 的 `start_job`（189 行）无进程数上限，每任务直启子进程并额外开 3 条 IO 线程；仓库内 18 个服务文件各自新建 `ThreadPoolExecutor`（含嵌套池）；AC 侧多层 Semaphore（波次 20、平台上限 Win 64/其他 128，见 `fit_ap_optical_concurrency.py:10-61`）各自为政。
- 结论：**实际并发 = 各池上限之和，无上界可证**；配置值（UI 并发数）不等于实际值。此即 V1 F04/F12 在 V2 的存续形态。建议宿主级三维预算权威（子进程数/线程数/设备连接数）统一发牌，超限排队或拒绝并暴露计数。

## 二、统一引擎仅 TEST 接线（NC-AUD-011，P1/E1）

`backend/api/main.py:501-512`：`create_app` 要求 Ground V2 wiring 必须 `RuntimeMode.TEST` 且 `NETCONSOLE_COLLECTION_MODE=disabled` 且围栏匹配；`application/rail_transit/v2_ground_wiring.py:189/197/206` 工厂文案均为 TEST startup only。代码核查：`MeshLinkV2Capture(` 与 `SwitchLldpV2Port(` 在 `src/` 内**零构造点**（仅 `tests/test_v2_*product.py` 构造）；`FitApDirectCapture` 仅经 `fit_ap_direct_handoff.py:215/259` 的 TEST 门出现；`mesh_link_refresh_service.py:240-264` 的 `v2_capture` 与 `device_task_service.py:686/866` 的 `lldp_v2_port` 均为可选注入，正式调用方默认不传 → 落回 V1 路径。

结论：G1（统一采集引擎）在正式产品未达成。建议逐业务切换构造点：先 Syslog + QuickPing 双通道灰度（保留旧链开关），以 Raw 对齐与停止排空证据为门。

## 三、采集与目录读写结构性互斥（NC-AUD-012，P1/E1）

`repositories/v2_persistent_catalog.py:112-155`：只读目录打开前要求不存在 `-wal/-shm/-journal` 且文件头为 rollback 格式；写入方持事务期间 journal 存在 → Catalog 打开必失败。当前设计下「采集写入」与「只读看目录」不能同时进行。若该门禁进入正式链，将迫使用户二选一、长期串行化全部业务，与 G5 并行目标冲突。三选一论证（本报告不替研发拍板）：WAL + 只读连接、版本化只读快照目录、单进程读写租约带排空。

## 四、正式交换机/AC 链的逐条落盘未成立（NC-AUD-013，P1/E1）

`services/h3c_collect_service.py:1031-1088` `_write_raw_files`：全部命令结果驻留内存、整设备完成后一次拼写；`device_task_service.py:1011` `redact_web_task_text` 把每命令输出截断 4096 字符进入任务结果，全量原文仅在 LLDP V2 TEST 端口逐条确认。进程在采集途中崩溃 → 该设备本轮原始响应全丢；截断副本不可作原始证据。G3 在正式链不成立（丢失窗口 = 整设备采集时长）。

对照：V2 引擎 `execute`（`v2_collection_engine.py:215`）为「落盘确认后解析」，隔离链语义正确；缺口在正式链未接入（NC-AUD-011）。

## 五、Syslog：单协议失败静默 partial + TCP 空闲断连（NC-AUD-014 P1/E1；NC-AUD-015 P2/E1）

- `syslog_listener_config.py:52-95`：TCP/UDP 分别 bind，失败记 `bind_errors`，`availability` 返回 `partial` 而非失败；调用方不强制检查即以单协议对外「可用」，TCP-only 设备在假可用下持续丢日志。
- 既定目标「TCP 优先、兼容 UDP、同（址/端口）默认 514 双开」在整数 TEST 链已实现双协议同端口；`protocols.py:23/165`：TCP 空闲超时 300 秒断连（`SYSLOG_TCP_IDLE_TIMEOUT_SECONDS=300`），重连窗口日志可能丢失且无应用层提示；分帧以首字节是否数字区分 octet-counting 与行模式，行模式首字符为数字时会走前缀试探，厂商非标消息有误判可能。建议 partial 进入任务级可见状态，分帧以配置声明优先、嗅探兜底。
- 研发矩阵 PC-10/M13 自述与本结论一致（ISOLATED，正式启动/归档/重启未验收）。

## 六、取消收敛上界不确定（NC-AUD-016，P1/E2）

`netmiko_connection.py:1298-1385`：`conn_timeout=5/auth=8/banner=8` 秒，命令级 `read_timeout` 默认 40 秒（h3c 链 120 秒），`run_netmiko_with_retry` 按目标串行尝试；线程池上下文退出等待在途 future；父进程 terminate/kill 为最后手段。用户点停止到任务终态的上界最坏数分钟且随目标数线性（E2：取决于现场设备响应）。建议取消传播到 connect/banner/auth 阶段，executor 设预算看门狗，UI 展示「收敛中 + 剩余在途数」。

## 七、QuickPing 锁内 DB 与线性扫描（NC-AUD-017，P2/E1）

`quick_ping.py:768-790` `_reserve_ips` 在 `_reservation_guard` 内调 `repository.reserve_quick_ping_ips`（锁含 DB IO）；`_record_sample` 以 `next(...)` 线性找目标；主循环 `pending.remove(target)`（844/860 行）O(T) 删除、总 O(T²)，并以 25ms 忙轮询等待。F01/F11 的残留形态。

## 八、Flush 与 fsync 的持久语义未分级（NC-AUD-018，P2/E2）

`fleet_ping.py:204-222` `_SegmentWriter.write`：每 64 写或 1 秒 `flush()` 到 OS，无 `fsync`；封段时逐文件 SHA 并登记。进程崩溃不丢，断电可丢窗口内数据（每分片独立窗口，E2 取决于崩溃类型与分片数）。建议持久语义分级公示：进程崩溃级 flush 与断电级 fsync 分开标注，高价值通道保持 fsync。

## 九、任务生命周期双运行时（NC-AUD-019，P2/E1）

正式链为内存 dict `TaskRuntime`（`task_runtime.py:62-130`）+ 子进程适配 + tasks.db 快照；V2 整数所有者（`v2_integer_managed_owner.py:31-33`）为进程内单槽位 `BoundedSemaphore(1)` + 12 秒排空，注释自认 in-process only、未确认退出持续占额。两套在重复启动/异常退出/重启恢复/切站拦截上行为分叉；单槽位所有者若子进程挂死将永久拒绝新采集。建议统一生命周期状态机契约：登记→运行→终态→释放，含超时降级与人工放行审计。

## 十、已确认达成的隔离层能力（供接管矩阵定级）

- `CollectionEngine` 隔离链：逐条确认落盘、并发 2、大小预算、失败结构化（沙箱 25 项纯逻辑测试通过）；
- 整数 TEST 链：Shadow 四域隔离、强制 DELETE journal（`v2_shadow.py:276`）；
- Syslog 整数链双协议同端口、TCP 300s 空闲（需按 NC-AUD-015 产品化）；
- `_SegmentWriter` 分段 flush + 封段 SHA 登记的回执形态存在；
- 研发矩阵 PC-11/PC-12 记录 Windows 本机回环真实 fping 已验、隔离回执在同一确认事务中持久化——但矩阵同时注明「新回执未接入 Windows 产品」「尚非默认」，与代码结论一致，本报告按 L2 定级。
