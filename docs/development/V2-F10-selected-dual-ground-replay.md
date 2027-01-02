# F10：同一 Ground 产品运行中的显式双源离线重放

`GroundV2Wiring.for_received_quick_ping_and_syslog` 是仅用于私有 POSIX TEST 的显式启动装配。它复用 F09 的带逐条采集见证的快 Ping 原生批次和 F03 的一条 Syslog 应用载荷；独立包及原始身份凭据，必须属于同一接收目录、同一站点权威，来源 ID 不能相同。两个捕获会话及各自时钟依旧独立。启动阶段验证两个登记，坏登记不会自动缩成另一种装配；即使早先已保存合法 Raw，也不会在启动时写入任何 Catalog 或 History。只有两边成功登记才提供双选能力，换站或换活动 TEST 运行不再提供。没有轮询现场设备、网络采集、默认开启或传输身份认证。

## 可用操作

- 原任务中心的 OFFLINE_REPLAY 显示“离线重放来源”，必须选择“快 Ping 批次”或“Syslog”。`POST /api/rail-transit/ground-unattended/start` 的正文在双绑定下必须明确 `mode: OFFLINE_REPLAY`、准确 `expected_site_id`、`replay_source: quick_ping | syslog`；遗漏、非法值和显式 null 拒绝，不能借 STANDARD/COLLECT_ONLY 或无登记绑定使用。既有单源 POST 保持原来不带来源的请求；不会将新字段忽略或回退到采集。
- 同一进程同源重入返回 BUSY；快 Ping 与 Syslog 的锁槽独立，不在两个任务间共享提交或取消状态。锁在正常、错误或异常退出调用路径的 finally 中释放。前端按实际提交选择标明结果，不把上一来源的测量显示在新选择下。
- 原归档页在匹配站点同时提供两种按钮。只按所选发送原 `GET /history` 的 `projection=v2_quick_ping` 或 `projection=v2_syslog`，保留各自筛选及分页合同，明确区分空页和未核验错误。切换时放弃未完成的旧请求，只展示手动选择的来源；两个投影响应均为 no-store，不回退旧历史。
- 已转移的一条 Syslog 不单看字节，还在重放和查询时核对独立固定的单条封段；非转移的旧本机 Syslog 路径不添加此条件。原一个批次的快 Ping 同库 Catalog/事实仍原子提交。Syslog 仍用旧两阶段 Catalog 先写、事实后写流程；重复事实由完整键比较且数据库 PK 不会重复写，冷进程顺序重放新增 0。**没有**跨两个来源或 Raw/SQLite 的整体事务；同进程的来源锁不覆盖跨进程同时提交，不据此保证跨进程的活动计数。

## 验收证据

- 使用实际快 Ping 产品工作器、模拟子进程及 C06 Syslog 持久化接口，不启动监听器。一个 FastAPI 后端按两个明确请求分别发布 3 条快 Ping 和 1 条 Syslog，独立 HTTP 查询；产出计数及数据库 SHA 核对。独立子进程重新构造该后端并读两类事实，重复重放各新增 0。
- 在另一来源成功后使快 Ping 或 Syslog 接收封段失效，受影响来源在 POST 与 GET 均拒绝，已提交的另一来源内容与 SQLite SHA 原样，反方向同样成立。验证另一站点、运行变化、未登记来源、默认与错误行为、主地址不冒充备用地址。制造同源同时请求验证 BUSY、另一来源可提交。
- 两个 Vue 页面挂载测试覆盖无默认来源、分别启动、切换取消和来源不混；当前应用 TypeScript 和架构检查同时验证。
- 不将 Quick Ping 的样本状态与 Syslog 消息做因果关联；没有跨源时间校准、业务合并、大数据吞吐、Windows/Electron、任何真实线路、正式库或正式发布的验收成绩。
