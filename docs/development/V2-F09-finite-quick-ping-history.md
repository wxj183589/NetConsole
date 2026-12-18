# F09：受信快 Ping 批次经产品离线回放和历史界面

## 已接入的实际链路

1. 既有 `QuickPingService → timed_quick_ping_output` 先保存实际收取的进程原始输出，再保存采集时已知的主机读取时间（带原始时区偏移）和 timeout。发送端封段，使用原生 ZIP，不改变文件格式。
2. 仅受信的 POSIX TEST 启动装配 `GroundV2Wiring.for_received_quick_ping_batch` 可登记同一站点、MR、目标、地址角色、会话、代际的 2–32 条连续记录，总 Raw ≤2 MiB。ZIP/有序回执摘要与每条原始身份、字节摘要和采集见证摘要都由调用者独立配置，不从收到的归档推导。校验整批及每条见证后才在隔离接收端恢复原来的 Raw 代际。
3. 用户在既有 `POST /api/rail-transit/ground-unattended/start` 明确选择 OFFLINE_REPLAY。完整接收封段先重新校验，再解析每条记录。最后一条无效时可保留已确认 Raw，但任何一条均不会发布到 Catalog/History。没有采集回调。
4. 隔离库既有 History 事务（SQLite DELETE/FULL、BEGIN IMMEDIATE）同时写入全部 Catalog 观测和事实。不是逐条提交，也不是 Raw 文件与 SQLite 的跨介质事务。旧的、不完整的或冲突的投影不会被覆盖或补齐。相同证据并发或冷启动重试只能幂等返回；再次回放可以读取/解析全部，但新增投影为 0，不误计为重复 Raw 回执。
5. 既有地面无人值守归档页只在匹配局点、快 Ping 及显式能力下按按钮读取。已登记批次会一次读取有限一页并逐条展示；页面在批次混角色、缺项或换站时不会留下局部数据。不写 DB、不启采集、不回退旧历史，没有新缓存或默认开关。

## 同一路由的两个显式契约

`GET /api/rail-transit/ground-unattended/history?projection=v2_quick_ping&data_type=quick_ping&expected_site_id=…`。两者都不接受未登记的过滤、旧游标或隐式换站。可选精确 `run_id`、`mr_id`、`mr_role` 只能缩小到登记范围，不能改换来源；响应 no-store。

|启动登记|可选分页及排序|可见性|
|---|---|---|
|F07 单条|仍只接受 page=1、page_size=1|同一条原 Raw/单封段、已存在的 Catalog 与 History、采集见证内容一致才可见；不改变原 F06 写入流程|
|F09 有限批次|page/page_size 均 1–32；asc/desc 按原观测次序/反序，不推断设备时间。超出**已验证**结果范围的有效页返回空 items；仍报告批次 total|即使只请求一条，也须先验证整批 Raw/封段和同一快照的全部 Catalog/History；部分、未发布或不符直接 409，不假装空历史|

图表状态未改变：实际零 RTT 是 0 ms；一次超时没有 RTT，不代表 OFFLINE；未观测设备时钟仍为 null。相同原始字节在不同观测序号下各保留一条事实。PRIMARY/BACKUP 的权威流、注册和查询独立；本次一次装配只接一个流，两个角色不是组合运行，也不是跨源历史关联。

## 隔离证据与未覆盖项

测试使用实际快 Ping 工作器 + 模拟子进程、FastAPI TestClient、隔离 SQLite、现有 Vue 页面。验证主与备各自 3 条并保有相同字节的两次观测；过滤、分页、错站、错角色、损坏末条、缺回执、事务末条冲突，确认任何损坏都不能暴露首条。事务内实际子进程退出与已提交后丢响应均可重启重试，分别新增 3 和 0 条；重复时以数据库行数和文件 SHA-256 为依据，不依靠前端去重。相关 10 组 pytest 为 71 passed。依托已有环境（Node 24.24.0、Vue 3.5.39、Vitest 4.1.10、vue-tsc 3.3.7），归档页挂载测试 12 passed、应用 TypeScript typecheck 通过、架构门禁 12/12（0 finding/waiver）。挂载 Vue 测试并非现场或实际 Windows/Electron 验收。

未访问线路原始数据、用户本机、现场设备、正式数据库。未验证自动多机交换、身份认证、硬件掉电持久性、混合来源批次、更大数据规模或性能收益；未改变生产或发布路径。
