# D25 · 隔离 STANDARD 与只读历史同进程并行（T03 子项）

## 实际入口与边界

同一个真实 create_app(RuntimeMode.TEST) 实例和 lifespan，同时走两条既有产品入口：

- 显式 POST /api/rail-transit/ground-unattended/start 的 STANDARD + isolated_v2:true + expected_site_id → C03 GroundV2Wiring._standard → C01 CollectionEngine → 实际 FileReceiptSink → C11 ProjectionDispatcher。注册输入是有限、纯合成 fping JSON 字节，使用实际既有解析器和隔离 Shadow。未挂生产采集或启动 fping 进程、SSH、心跳、Syslog 监听、AC 轮询。传统 STANDARD 受 TEST 现场禁用门禁阻止。
- 既有 GET /api/rail-transit/ground-unattended/history-v2/archive → _read_history_archive → 原只读 GroundArchiveHistoryV2Service，使用独立的合成不可变 SQLite。使用真实产品门禁和 site pin，未跨任务读取实际现场数据。F10/F11 的双接收来源绑定仍明确排斥 STANDARD；本实例请求 F11 预检确实返回 409。不据此宣称同进程 F11 预检、在线设备采集或同库生产并行。

## 缺陷与修复

原 _available_range 和 _table_time_range 将所有 SQLite 错误当成旧归档缺少某来源，连客户端断开产生的 SQLite 执行中断也会吞掉，并把不完整或空的范围放进既有缓存。实际两条红测都见到已返回 204 后的下一次正常读仍受影响。一次复现的全量起点真值 2026-11-18T00:00:00.000Z 被截成 2026-11-20T09:00:30.000Z；另一用例中局部中断导致 WMESH 范围丢失。

修复仅容忍明确的旧 schema 缺表/缺列；SQLite SQLITE_INTERRUPT 且本请求真实触发取消才返回 204，繁忙/锁、损坏、不明查询失败分别报告错误而不是缺目录。取消的计算不进入范围缓存；SQLite 链路在 finally 关闭。未增加缓存、修改站点默认值、指标、UNKNOWN/GAP、时钟或用另一来源补值。

## 同进程证据

两个夹具各用同一产品应用比较查询前独立采集、历史读取仍在途期间采集、取消并恢复后的采集。合成历史中包含 50,000 条 Ping 汇总和 40,000 条 WMESH 行；分别对真实的全归档范围 SQL、WMESH 表范围 SQL，在 SQLite progress 回调已执行至少约 12,000 个 VM 指令后，发出 ASGI http.disconnect。人为停在回调处只为复现交错，不计为自然磁盘/CPU 争用等级。

- 历史 SQL 在途且 C11 首条解析被测试夹具暂缓时，8 条 Raw 已写并可逐条验真；8 个派生任务待办（含正在处理的 1 个），解析/投影均为 0。重复开始被既有 BUSY 拒绝，不创建新代次或多投递。
- 历史请求取消返回 204，实际 SQLite 连接已关闭；不撤销 Raw，也不结束仍在运行的独立采集接口。C11 尚待核验时立即重新查询归档，得到完整日期和 ONLINE/UNKNOWN/GAP，归档 SQLite 的 SHA-256 不变。
- 再放行 C11，原 8 条全部解析/投影，队列清零且派生线程退出；第三个独立代次还能开始，应用关闭后已退役绑定拒绝开始。三个代次都逐条对照 Raw 和已保存事实。
- 补验真实缺表与损坏索引、注入 BUSY/损坏、无本请求取消的中断；均不伪装成成功的空目录。

一次云端夹具实测 FileReceiptSink.commit（含实际持久化）耗时 P50 / 最大值，单位 ms（每格 8 条；不含解析、归档时间、网络或 UI，不能据此报告提速或 SLA）：

| 断连用例 | 采集单跑 | 归档在途 | 断连和恢复后 |
|---|---:|---:|---:|
| 全范围 | 4.001 / 15.485 | 2.449 / 4.511 | 3.885 / 5.584 |
| WMESH 表范围 | 4.208 / 4.964 | 2.825 / 5.417 | 4.922 / 5.795 |

没有验收真实设备、持续采集压力、低配机器、Windows/Electron 或生产库；此为 T03 部分通过证据，不是整个运行形态的通过。

相邻回归组合 68 项通过（含 D25 的 7 项）；另有 4 个旧 HTTP fixture 在 cloud Linux 进入业务前寻找 Windows iperf 而失败，不列为通过。架构门禁 12/12、Ruff PASS。
