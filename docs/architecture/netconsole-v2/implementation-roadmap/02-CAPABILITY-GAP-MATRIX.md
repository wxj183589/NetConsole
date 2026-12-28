# 02 能力差距矩阵（代码级）

> 历史评估。NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。

状态定义：`DONE` 正式产品路径完整且有证据；`PARTIAL` 部分实现有缺口；
`TEST_ONLY` 仅隔离测试实现；`SHADOW_ONLY` 影子/只读对账；`NOT_IMPLEMENTED` 无实现；
`NOT_VERIFIED` 代码在但验收缺失；`DESIGN_PENDING` 只有规范要求。
判定基准为「V2 正式接管」：Legacy 已交付的业务能力写在「已有」栏，
状态按 V2 接管缺口判定。证据等级：A=本轮代码+定向测试复跑，B=本轮代码核实，
C=仓库文档登记（矩阵/C15/台账，未复跑），D=需 Windows/真机（沙箱不可见）。

## A. 产品运行与基础架构（RUN）

| 编号 | 能力（规范） | 状态 | 代码入口（真实路径:符号） | 正式调用链 | 已有 | 缺失 | 复用 | 依赖 | 验收/证据 |
|---|---|---|---|---|---|---|---|---|---|
| RUN-01 | Electron 正式入口（§2.2） | PARTIAL | `entrypoint.py:460 main / :519 launch_electron_desktop`；`apps/desktop_electron/src/main/entry.ts:4 dispatchCatalogDesktopEntry` | Electron→spawn Backend→`create_app(DESKTOP)` | Legacy 默认入口、会话握手、打包态拒独立启动完整 | 默认不进 V2；V2 整数运行时需 TEST 参数+未打包；正式安装包无 V2 通道 | Legacy 入口直接复用；V2 入口改造复用 | DAT-07、T01 决策 | B |
| RUN-02 | Renderer 正式业务页面（§2.1/§10.4） | PARTIAL | `apps/desktop_renderer/src/views/**`（ground/trackside/devices 等 Legacy 页）；`src/main.ts:63-82` persistent 门控 | preload→`platform/runtime.ts`→`api/client.ts` | 全部 Legacy 业务页在产；2117 条前端测试曾全过（上轮） | 整数三件套（QuickPing/Syslog/Heartbeat）无 Vue 页面接线；V2 只读目录仅设备页 | Legacy 页直接复用（轨旁 12 列等禁止重写）；整数页须新建绑定 | DAT-07、COL-05/06/07 | A（定向 29 passed） |
| RUN-03 | Backend 组合根（§2.2） | PARTIAL | `backend/api/main.py:369 create_app`（3102 行）、`:859 lifespan`；`backend/electron_runtime.py:254 build_app / :366 _build_integer_runtime` | 三入口共用组合根，靠模式参数分流 | 装配严格（owners 校验、未就绪 503、退出拒写） | 单体耦合；TEST 旁路与正式装配同文件，新增分支风险高 | 渐进拆分组合根，禁止再堆分支 | T02 契约冻结 | B |
| RUN-04 | API 路由与功能门（§23） | PARTIAL | `backend/api/router.py`（`require_feature`）；`ground_unattended_router.py:500/567/961` | Vue→`/api/rail-transit/ground-unattended/*`→Service→Repository | Legacy 全路由在产；V2 投影四档切换（legacy/v2_syslog/v2_quick_ping/v2_heartbeat/test） | 多数 GET 无 capability 门；`online_mr_control` 等无门路由（上轮审计） | 直接复用，补门禁需评审 | RUN-06、T09 | B |
| RUN-05 | Service/Repository 分层（§2.1） | PARTIAL | `services/**`、`repositories/**`；架构门 `scripts/architecture/check_product_architecture.py`（12 门） | Router→Service→Repository→SQLite/文件 | 分层存在且有门禁测试 | `ground_unattended_repository.py` 约 6600 行巨型单文件；`legacy_tasks.py` 被六个 handler 转发 | 按域拆分，不推倒 | DAT-09、T04 | B |
| RUN-06 | Runtime/Supervisor（§11） | PARTIAL | `services/ground_unattended/supervisor.py:109 GroundUnattendedSupervisor`；`heartbeat_supervisor.py:77` | lifespan→`build_ground_runtime`→Supervisor 常驻 | Heartbeat/Scheduler/Deep/Syslog UDP/ARP 组合在产 | V2 受管装配仅隔离 HTTP；正式常驻仍旧 Supervisor 独占 | 保留旧 Supervisor 至逐源切换完成 | COL-12、T08 | B/C |
| RUN-07 | 任务中心（§4.3/§23.1） | PARTIAL | `services/job_center/task_application_service.py:51,535`；`backend/api/task_router.py:108` WS | Vue→`/api/job-center/tasks*`→`LocalProcessAdapter` 子进程 | 按局点 `tasks.db`+authority index、取消/清理/WS 在产 | QuickPing/Syslog/Heartbeat 常驻不建 Job（双轨）；四级进度（采集/落地/解析/业务）未统一 | 任务域直接复用；常驻任务登记为新增适配层 | DAT-03、T09 | B |
| RUN-08 | 多局点管理（§3.1/§9.2） | PARTIAL | `core/paths.py:169-196`；`backend/api/main.py:1779 rebind_runtime_site`；Electron warm handoff（`apps/desktop_electron/src/main/index.ts`） | 切站=换进程（正式）/进程内 rebind（诊断） | 进程级隔离+`expected_site` 409 守卫在产 | V2 整数局点仅 TEST/只读目录进程级隔离，无正式多站管理器 | Legacy 机制直接复用 | DAT-07、T03 | B |
| RUN-09 | 权限与会话隔离（§6.2） | PARTIAL | `DesktopSessionMiddleware`（`main.py`）；`apps/desktop_electron/src/preload/bridge.ts` 白名单；`security.ts` sandbox/contextIsolation | Electron 内存令牌→`X-NetConsole-Session` 头 | 安全默认值成立；preload 无通用 invoke | 整数 TEST 能力头（一次性）与正式会话是两套，正式化需统一设计 | 直接复用正式会话；TEST 头只作过渡 | T01、T03 | B |
| RUN-10 | 安装/升级/恢复（§19/§26） | PARTIAL | `apps/desktop_electron/scripts/{package.mjs,package-v2-product.mjs,build-edition-installer.mjs}`；`services/database_upgrade/coordinator.py:54`；`main.py:561 recover_incomplete_upgrades` | PyInstaller 后端 + electron-builder extraResources | V2 Product 默认打包链与升级恢复编排在产 | 执行台账 PC-30：旧 appId/HKLM 指针与便携并存不满足新旧共存安全测试包；V2 安装形态仍需 Windows 验收（见 D01） | 改造复用，须隔离应用身份后重验 | T19、PERF-09 | C |

## B. 数据底座（DAT，§3~§5/§19）

| 编号 | 能力 | 状态 | 代码入口 | 调用链 | 已有 | 缺失 | 复用 | 依赖 | 证据 |
|---|---|---|---|---|---|---|---|---|---|
| DAT-01 | Static 静态域（§4.1） | TEST_ONLY | `repositories/v2_integer_foundation.py:21-70`（org/device/address/port/segment 表）；`export_static_snapshot:281` | 整数运行时→snapshot 导出（≤50000 条/16MB）→只读目录 | schema3 四表族+区间扩展+Syslog 配置位（台账） | 仅 TEST 根 `_runs`（`:228`）；正式局点静态库无接管入口；已存在站升级路径缺失（台账明示） | 改造复用（schema 单一所有者） | T02 | A（43 passed） |
| DAT-02 | Dynamic 动态域（§4.2） | TEST_ONLY | `v2_integer_foundation.py` `_STORES["dynamic"]`；attempt/success 区分（远程 `67b49a1` 增量） | 采集批次→动态事实 UPSERT | 表骨架+「尝试≠有效结果」区分在 TEST 域落地 | 正式动态事实权威仍在 Legacy `devices.db`+publication 表；attempt/success/过期/失败四态未统一契约 | 改造复用；Legacy publication 代次可借鉴 | DAT-01、COL-01 | B/C |
| DAT-03 | Jobs 任务域（§4.3） | PARTIAL | Legacy `repositories/task_repository.py`；整数 `tasks.sqlite3`（`_STORES`） | JobCenter→按站 `tasks.db` | 双实现均可运行 | 正式任务权威未切整数域；常驻采集不在 Job（RUN-07） | Legacy 直接复用至切换点 | T09 | B |
| DAT-04 | History 历史域（§4.4/§10） | SHADOW_ONLY | `services/ground_unattended/history_v2_*.py`；`backend/api/ground_unattended_router.py:567` 投影门 | 归档→投影→回放页 | OPC/规范化投影与回放页贯通（D04/D06/D11/D12） | 默认 `legacy`；真 V2 投影需 enroll 的 product repo；高频格式终局未决 | 投影代码改造复用 | DAT-08、COL-02 | B |
| DAT-05 | Raw 原始域（§7/§20） | PARTIAL | Legacy NDJSON/gzip（`ground_unattended/raw_lifecycle.py`、`archive_service.py`）；V2 `storage/v2_collection_file_raw.py:81 FileReceiptSink` | 接收→fsync 落盘→回执→解析 | 两条链均先落盘（Legacy 按文件、V2 按收据+fsync） | 统一分段权威未立；Legacy 多为解码文本非传输字节（C15 原话） | V2 收据机制改造复用为正式标准 | DAT-08、T04 | A（80 passed 含 file_raw） |
| DAT-06 | Facts/Derived 事实与派生（§17/§22） | PARTIAL | Legacy publication 三表（`core/database.py:546-595`）；V2 projector（`core/v2_collection_engine.py` 合同） | Raw→解析→Facts→业务投影 | 代次发布防迟到覆盖已在正式库（轨旁） | AC/FIT-AP 独立入口未入统一发布事务（矩阵 G05-B 自述）；Derived 版本化部分 | 代次机制直接复用至全域 | DAT-02、COL-04 | B |
| DAT-07 | 整数 ID 体系（§4.5） | TEST_ONLY | `core/v2_integer_identity.py:5,15,21`（encode/decode，≤2^53-1 数字）；`SourceDeviceKey:32` | DB INTEGER→JSON 编码→Renderer `IntegerWireId` | 编解码+BigInt 前端校验（`api/v2IntegerCatalog.ts:4`）完整 | Legacy 仍 UUID 双轨（`database.py:459-460`）；无正式迁移/映射登记（台账：新 V2 不读旧库） | 编解码直接复用；映射登记待建 | T01 决策、DAT-01 | A |
| DAT-08 | 跨库关联与查询维度（§5.2） | NOT_IMPLEMENTED | 无 `dim_*` 表（全仓 grep 零）；Legacy 靠同库 JOIN，V2 靠单域门面 | 历史查询→仓储投影 | E 系列局部批读优化（E13/E14 等同输入一致） | 六维投影表不存在；四库跨库引用完整性仅 TEST 域校验 | 不能复用（须新建，依赖 DAT-01~04） | T02、T10 | B |
| DAT-09 | 数据库迁移（§26.1） | PARTIAL | Legacy `CURRENT_SCHEMA_VERSION`（`core/database.py:39`）+`database_upgrade/coordinator.py:54`；B09 预览仅指纹（`docs/…/B09-migration-preview.md:1-15`） | 启动升级编排→逐库迁移 | Legacy 迁移框架在产 | UUID→整数映射仅预览级；与台账「不迁移旧历史」口径冲突待 D02 决策 | Legacy 框架复用；整数迁移按决策新建或放弃 | D02、T02 | B/C |
| DAT-10 | 完整性与异常恢复（§19） | TEST_ONLY | `storage/v2_batch_journal.py:263 TestBatchJournal`（头部自述 POSIX TEST、不碰产品库）；`core/backend_instance_lock.py`；只读目录拒 WAL（`repositories/v2_persistent_catalog.py`） | 批次→四域步进→幂等恢复 | 步进日志+fsync+幂等键在 TEST 域完整 | 正式多域可恢复提交无实现；断电恢复零证据；PC-22 自动续补 BLOCKED | 改造复用（步进协议） | DAT-01~04、T02 | B |

## C. 统一采集体系（COL，§6~§8/§11~§13）

| 编号 | 能力 | 状态 | 代码入口 | 调用链 | 已有 | 缺失 | 复用 | 依赖 | 证据 |
|---|---|---|---|---|---|---|---|---|---|
| COL-01 | 统一采集引擎（§6.1） | TEST_ONLY | `core/v2_collection_engine.py`；合同 `docs/…/C01-collection-engine.md` | 适配器→引擎（准入/序列/收据）→投影 | 有界、无内部队列、BUSY 准入、STANDARD 先落盘 | 自述「no default legacy path is switched」；无正式协议入口装配 | 改造复用为正式引擎（逐源接） | DAT-05、T04 | A（engine 测试通过） |
| COL-02 | Raw 先落盘协议（§7.1/A01/A15） | PARTIAL | `storage/v2_collection_file_raw.py:81,185,196`；`storage/v2_batch_journal.py:225-238` | 接收→文件+目录 fsync→回执→解析 | V2 域完整；Legacy Ground 按文件先行 | 逐协议推广未完（SSH/AC/MR 字节边界）；「采到解码文本≠字节」 | 协议直接复用 | COL-01 | A/B |
| COL-03 | SSH/Telnet 与连接策略（§6.2/A10） | PARTIAL | `services/netmiko_connection.py:158,594`；中转 `services/site_ssh_relay.py`、`host_key_trust_service.py:107-438` | 任务→Netmiko 直连；终端走受管 host key | 普通 SSH 不再写 known_hosts（定向 54 passed 登记）；中转/SFTP 例外隔离 | 终端域仍用受管 known_hosts 缓存，A10 整项未逐点复核 | 直接复用 | — | C |
| COL-04 | 交换机/FIT-AP 采集（§6.3） | PARTIAL | `services/rail_transit/trackside_optical_collection.py:635,896,991`（开关分支并行） | 轨旁任务→双分支→Raw→发布 | 交换机与 FIT-AP 并行、结果即持久（整改登记） | 正式登记 Worker 未接受信 Raw 确认（PC-13）；远程新增整数交换机仅 TEST | 改造复用分支结构 | COL-01、DAT-06 | B |
| COL-05 | Quick Ping（§11.2） | TEST_ONLY | Legacy `services/ground_unattended/quick_ping.py:343`；整数 `backend/electron_integer_quick_ping.py` + `storage/v2_integer_quick_ping.py:79` | Legacy：页面→fping→NDJSON；整数：harness→一次性能力头→TEST 事实 | Legacy 全链在产（主备独立、≤32 目标、4 并发槽） | 整数版无 Vue 接管；Windows 产品进程桥（HEAD 提交）仍属有限进程桥，非默认 | Legacy 业务逻辑直接复用；整数收据协议改造复用 | COL-01、T05 | A/B |
| COL-06 | Heartbeat（§11/§13） | TEST_ONLY | Legacy `heartbeat_supervisor.py:77`+`fleet_ping.py:292`；整数 `backend/electron_integer_heartbeat.py`（原生回环门） | 常驻 tick 1s→fping 分片→状态引擎 | Legacy 常驻在产；GAP 不填零、计时见证在 TEST 域 | 整数版无正式 UI；驻留全模块 Windows 未验（PC-12） | Legacy 直接复用；见证协议改造复用 | COL-01、T06 | B/C |
| COL-07 | Syslog 接收（§11/PC-10） | TEST_ONLY | Legacy `syslog_runtime.py:1313 SyslogUdpReceiver`+TCP handler `:1294`；TEST `backend/electron_integer_syslog.py` | UDP/TCP→Raw→解析→投影 | Legacy 双协议在产；TEST 域 NTFS 句柄+WAL 回执+中断取证（文档） | PC-10 正式契约（0.0.0.0:514 双开、单协议部分可用）未进 Electron 默认装配 | Legacy 接收器改造复用；TEST 持久化协议复用 | COL-01、T04 | B/D |
| COL-08 | MESH 处理（§12/§13.3） | PARTIAL | `services/mesh_storage_service.py:52 MeshStorageService`；`parsers/mesh_log_parser.py` | 日志→解析→会话/切换事实 | 切换/建链/断链解析与独立存储在产 | 与 Syslog/在线 MR 的同事件去重（A17）无权威实现 | 解析器直接复用 | DAT-04、T11 | B |
| COL-09 | MR 原始日志（§12） | PARTIAL | `core/mr_collect/parser/*`；`services/mesh_source_rebuild_service.py`；目录 `paths.py:232-245` | 下载/导入→原件保存→流式解析→接入区间（部分） | 原件内容哈希保存、重建服务在产 | 百万行流式/失序/血缘未验；结构化十模型未统一 | 存储与重建框架改造复用 | T11、CH15 模型 | B/C |
| COL-10 | 并发控制（§6.3/A03） | PARTIAL | 多处 `BoundedSemaphore`（`quick_ping.py:347`/`history_query.py:27`）；轨旁统一 Semaphore（整改登记） | 全局/单设备/单 AC 预算分散实现 | 局部有界成立 | 无统一预算账本（连接/待写字节/待解析字节/盘延迟） | 局部直接复用，统一账本新建 | PERF-04、T04 | B |
| COL-11 | 资源自适应（§8） | TEST_ONLY | `core/v2_collection_resources.py:14-27` 四级压力；`services/v2_collection_resource_probe.py:119`；隔离装配 `v2_ground_wiring.py:302,460` | 探针→准入决策→延后分析/停采 | 决策函数+迟滞维度在 TEST 装配被消费 | 正式链未接；容量估算器 UI 零实现；低配联动未验 | 决策逻辑直接复用 | COL-10、T17 | A（resources 测试） |
| COL-12 | 停止与归档（§11.4） | PARTIAL | `application_service.py:1902 stop`；`supervisor.py:1547,2668 STOP_REQUESTED`；冷恢复回执（D10 系列） | 停机→排空→封段→异步压缩 | 状态机与失败不报成功在产；冷恢复保留失败码 | 统一五步契约仅隔离双源逐项验；手动 QP 与每日归档仍分轨 | 状态机直接复用 | COL-05/06/07、T08 | B/C |

## D. 业务体系（BIZ，§9~§18/§21）

| 编号 | 能力 | 状态 | 代码入口 | 调用链 | 已有 | 缺失 | 复用 | 依赖 | 证据 |
|---|---|---|---|---|---|---|---|---|---|
| BIZ-01 | 设备管理（§4.6） | PARTIAL | Legacy `views/devices/DeviceManagementView.vue`+`device_management_router.py`；V2 只读目录页 `V2IntegerDeviceManagementView.vue` | 双轨：Legacy 全功能 / V2 只读分页 | Legacy 在产；V2 目录只读链（ready/catalog）完整 | 双轨并存；V2 设备写操作（增/退役）仅 TEST 仓储 API | Legacy 直接复用；目录页改造复用 | DAT-01/07、T03 | B |
| BIZ-02 | 组织结构与拓扑（§15.2） | PARTIAL | `organizations(kind)`（整数库）；Legacy `rail_infrastructure_repository.py` | 组织树→站点归属→业务统计 | station/depot/parking_yard 三型约束在整数库 | 折返/分支/公里标 product 模型未接管（C15 M04 底座相邻） | 组织模型改造复用 | DAT-01、T14 | B |
| BIZ-03 | 轨旁 AP 业务与光衰（业务规范全篇/§17） | PARTIAL | `views/rail-transit/TracksideApBusinessView.vue:182-195`（12 列）；`services/trackside_ap_business.py:70` 30 分钟窗；`trackside_ap_export_service.py:1522` | 页面→查询服务→publication 代次→Excel | **12 列、规划独立、双向时间窗、两时刻语义全部在产**（禁止重写） | V2 引擎接管未完成；首光衰大批量写锁/资源现场未验 | 业务层直接复用，只换底层 | COL-04、DAT-06、T07 | B |
| BIZ-04 | 光衰历史（§17.3） | PARTIAL | `services/rail_transit/trackside_optical_history.py:10,15` | 接口→历史查询（分页 200） | 历史接口在产；过期样本 stale 标记 | 与丢包事件的「事件时有效光衰+时间差」关联未产品化 | 直接复用基础，关联逻辑新建 | BIZ-10、T14 | B |
| BIZ-05 | 无人值守实时监控（§11.3） | DONE* | `views/rail-transit/GroundUnattendedView.vue`、`HeartbeatPage.vue`、`QuickPingPage.vue`；增量端点 `router.py:961` | Live→增量系列→事件分组 | 在产完整（*以 Legacy 正式产品论 DONE；V2 底座替换见 COL-05/06/07） | 与 V2 整数底座的正式切换未做 | **直接复用，禁止重写页面** | T05/T06/T08 | B |
| BIZ-06 | 历史回放工作台（§14） | PARTIAL | `components/ground-unattended/GroundHistoryPlayback.vue`、`MrMonitoringChart.vue` | 归档→视口查询→共享游标→事件定位 | 共享游标/Peer 区间/切换事件/RSSI 0~100 在产 | 统一工作台十二项能力未整装（主备双 IP+AP 区间+原始证据定位分散） | 组件改造复用，不新建页面 | DAT-04、T10 | B |
| BIZ-07 | AP 接入区间（§15.1） | NOT_IMPLEMENTED | 仅 `monitoring.py:162 ac_peer_intervals`（Legacy 内部投影） | — | Peer 区间原始投影存在 | 规范模型（车辆/MR/AP/链路/起止/RSSI/可信度/证据）无表无 API；区间统计不独立建模 | 投影算法改造复用为输入 | BIZ-02、DAT-04、T14 | B |
| BIZ-08 | 车辆运行片段（§15.3） | NOT_IMPLEMENTED | 全仓 grep 零实现 | — | 无 | 同一区间多次经过独立片段、推断可信度全缺 | 不能复用（新建，依赖 BIZ-07） | T14 | B |
| BIZ-09 | 车辆×AP 质量矩阵（§16.2/NC-FIELD-036） | DESIGN_PENDING | 无模型实现（grep 仅 WPS 无关命中）；台账 PC-21 明示暂停至现场数据积累 | — | 输入数据（Peer/Ping/MESH）存在 | 加权统计、多车多 AP 分布判定全缺；且缺 V2 现场数据积累期 | 不能复用（新建） | BIZ-07/08、T15 | B/C |
| BIZ-10 | 区间与切换质量（§16.3/NC-FIELD-037/044） | DESIGN_PENDING | 切换事件源：`MESH_ACTIVELINK_SWITCH`（`syslog_runtime.py` 正则族）；D21 只读证据切片 | 事件→只读下钻 | 事件级证据可查 | 有向 A→B/B→A 统计、光功率×质量关联未建模 | 事件源直接复用 | BIZ-07、T15 | B |
| BIZ-11 | MR 事件分析（§12.3/§13.3） | PARTIAL | `services/online_mr/*`、`mesh_analysis_report.py:628`（含 parser 版本） | 会话→时间轴→报告 | 切换时间轴、双时钟展示、报告生成在产 | 多源同事件融合计数（A17）、因果措辞门禁未验 | 报告框架改造复用 | COL-08/09、T16 | B |
| BIZ-12 | 专项工程与报告体系（§21） | NOT_IMPLEMENTED | 仅 `mesh_analysis_report.py` 单报告器；工程范围仅筛选标记（`effective_trackside_ap_scope.py:2317`） | — | Excel 导出链在产（BIZ-13） | 工程范围=筛选条件、八类报告统一引擎、证据版本化全缺 | 导出链改造复用 | BIZ-09/10、T16 | B |
| BIZ-13 | Excel/导入导出（业务规范十二） | DONE* | `services/trackside_ap_export_service.py:1522,1543`；导出 Worker 子进程 | 页面→Worker→XLSX 下载 | 12 列主表+业务时间同源、缺规划不填 0、stale 不伪造当前值（*Legacy 口径 DONE） | V2 底座替换后需回归对账（同输入逐格比对） | **直接复用** | T07 回归 | B |
| BIZ-14 | 时间语义与多源融合（§13） | PARTIAL | `syslog_runtime.py:1158,3166-3211`；`raw_query.py:1817-1824` | device/receive→event_time 归一 | 双时间+质量状态+偏移字段在产 | 六时间语义仅三者成字段；时区用查看机本地非局点时区（偏差，D04）；融合去重未验 | 改造复用（时区契约须先定） | D04、T02 | A（TZ 实验） |

## E. 多电脑协作（XCH，§18）

| 编号 | 能力 | 状态 | 代码入口 | 调用链 | 已有 | 缺失 | 复用 | 依赖 | 证据 |
|---|---|---|---|---|---|---|---|---|---|
| XCH-01 | 主机创建局点（§18.1） | PARTIAL | `services/site_manager.py`（Legacy 建站）；整数首导建站 TEST（`v2_integer_foundation.py` + 台账） | 建站→四库/目录→ready | 两域均可建站 | 正式 V2 建站入口未进安装包；整站复制路径未产品化 | 改造复用 | DAT-01、T13 | B |
| XCH-02 | 轻量包导出（§18.3/18.4） | TEST_ONLY | 整数 Static 快照导出（schema 2/3/4 扩展，台账）；Legacy `services/lightweight_site_database.py` | Static 事务→独立文件 | 整数快照可导出（容量上限拒绝）；Legacy 轻量包在产 | 新格式无「已有站安全升级」；完整工程资料导出/确认见证未接（台账明示） | 改造复用（快照格式为基） | DAT-01、T12 | B/C |
| XCH-03 | 从机导入（§18.4） | TEST_ONLY | 整数首导（TEST 仓储整包预校验）；Legacy `site_package_staging.py:160-228` | 文件→预检→合并发布→回执 | 首导原整数键写入、坏包不占目录；Legacy 合并日志可恢复 | 已有站升级、版本跳跃规则产品化缺失；§18.4 示例 V1→V5 无合同（D05） | 合并日志直接复用 | XCH-02、T12 | B |
| XCH-04 | 从机新增设备（§18.2） | TEST_ONLY | 整数来源映射登记（`v2_integer_identity.py:32 SourceDeviceKey`；台账「显式登记、不可改指」） | 本地编号→映射登记→汇总可识别 | 映射契约在 TEST 域成立 | 正式汇总/冲突裁决入口缺失 | 契约直接复用 | DAT-07、T12 | B |
| XCH-05 | FIT-AP 身份合并（§4.6/§18.2） | PARTIAL | `services/ap_identity/*`（Legacy 解析器）；整数 `fit_ap_ac/fit_ap_segments` 表 | MAC/序列号证据→物理身份→AC 关系 | Legacy 发现与去重在产；物理/资源/点位三分离在整数库 | 跨机同名同 IP 不覆盖靠合成证据；物理多机未验（PC-13） | Legacy 规则直接复用 | XCH-04、T12 | B/C |
| XCH-06 | 主机新增/删除与墓碑（§18.5） | PARTIAL | 整数 `retired` 软退役（`v2_integer_foundation.py:34,491,602`）；删除保护（`D27` 文档） | 退役→保留历史引用 | 软退役+历史保留在 TEST 与 Legacy 局部成立 | 正式 tombstone 变更语义（包内显式删除标记）未成协议；物理删除清历史的旧路径仍在（D27 自述） | 软退役改造复用 | XCH-02、T12 | B |
| XCH-07 | 增量升级与冲突（§18.5） | PARTIAL | `site_package_staging.py:160 begin_lightweight_merge`；冲突预检（矩阵 G07 系列） | 预检→事务→冲突登记→人工处理 | 缺席≠删除、名称冲突预检在产（合成） | 三方合并全规则未产品化；自动续补 BLOCKED（PC-22） | 预检逻辑复用；自动续补禁止先行 | D06、T12 | C |
| XCH-08 | 重复导入幂等（§18.6） | PARTIAL | 观测键幂等（`v2_identity_contract.py:125`；B01 契约） | 同包重放→0 新增 | 轻量包十次重放合成为 0（F01 登记）；观测键级幂等成立 | 整包多源/循环转发十次场景未整验（T11/T12） | 直接复用 | T12、COL-02 | C |
| XCH-09 | 多版本兼容（§18.3） | PARTIAL | `PACKAGE_FORMAT_VERSION`（`site_storage.py:2264`）；快照 schema 版本并存（台账 schema2/3/4） | manifest 版本→兼容分支 | 版本字段在 | V2 新格式无版本协商矩阵；不兼容包「写前识别」仅部分（B09 指纹级） | 版本机制改造复用 | D05、T12 | B |
| XCH-10 | 数据一致性验证（§18.7/§20.5） | SHADOW_ONLY | B09 指纹预览、影子对账（`docs/…/B09/B12`）；E 系列同输入比对 | 源→指纹/影子→对账报告 | 对账工具链存在 | 正式导入后全量对账门禁未进产品流程 | 工具改造复用 | T12/T13 | B |

## F. 性能与稳定性（PERF，§8/§25）

| 编号 | 能力 | 状态 | 代码入口 | 缺失/已有要点 | 依赖 | 证据 |
|---|---|---|---|---|---|---|
| PERF-01 | 启动速度（§25.3 ≤5s 低配） | NOT_VERIFIED | `backend/api/main.py:561-594` 启动恢复段；`core/startup_detailed_profile.py` 埋点在 | 有埋点无真机成绩；启动不扫全历史无轨迹证明（A07） | T18/T19 | B |
| PERF-02 | 数据库查询（P95≤500ms） | PARTIAL | E02/E13/E14 同输入局部达标登记；索引在各仓储 | 整机口径 P95 无；大窗视口待 T10 | T10、T18 | C |
| PERF-03 | 大数据分页（视口≤500ms/游标） | PARTIAL | `raw_query.py` cursor+扫描预算；Syslog 四类服务端分页（`router.py:1051`） | NC-FIELD-027 大范围连续浏览仍 PARTIAL | T10 | B |
| PERF-04 | 高频写入（落地 P95≤250ms、零丢失） | PARTIAL | `FileReceiptSink` fsync；E06 登记 fsync 占主要耗时（隔离） | 低配真机 P95 无；静默降采样禁止项靠代码审查 | COL-11、T18 | C/D |
| PERF-05 | 内存/CPU 有界（A03） | PARTIAL | 各 `BoundedSemaphore`+队列上限散布；E03 代码规模口径 1296 文件/约 50 万行，50% 目标差约 26 万行（台账 PC-23） | 无全局 RSS 账本；Renderer 曾测 ~863MiB（NC-FIELD 真实验收登记） | T17/T21 | B/C |
| PERF-06 | 磁盘写入与容量（§8.4） | PARTIAL | `services/raw_capture.py:501-504` 容量拒绝；保留期配置（`quick_ping.py:1124-1133`） | 容量估算器 UI 缺失；渐进耗尽场景（T15）合成级证据 | T17、D07 | B |
| PERF-07 | 后台压缩（§20.2） | PARTIAL | gzip 封存链（`archive_service.py`）；受压降速在隔离装配有闸 | Zstd 未选型；「边写边压」禁止项在旧链靠流程非机制 | D03、T20 | B |
| PERF-08 | 资源降级（§8.2/§8.3） | TEST_ONLY | `v2_collection_resources.py` 四级决策（见 COL-11） | 正式链未接；迟滞阈值未真机调参 | T17 | A |
| PERF-09 | 多局点切换性能（≤2s） | NOT_VERIFIED | warm handoff 进程切换（正式路径） | 无真机计时；A→B→A 仅合成/隔离证据（D24/F27） | T18/T19 | C/D |
| PERF-10 | 长时运行 8/24/72h（T17） | NOT_VERIFIED | 无长稳台账（LOCAL_REQUIRED） | 全部待真机；模拟不得替代 | T18 | C |
| PERF-11 | 取消与释放（遗留连接=0） | PARTIAL | `task_application_service.py:400 cancel_task`；QuickPing 进程退出确认（矩阵 G05-A 系列） | Electron 真机下连接/句柄清零无量化台账 | T08/T18 | B/C |
| PERF-12 | 低配适应（2C4G/4C8G，T19/A23） | NOT_VERIFIED | 无真机记录 | 云端限制模拟≠真机（矩阵明示） | T18/T19 | D |

## 8. 与 C15 M01~M34 的对照摘要

C15 34 项中：隔离接入 9（M08/M09/M10/M11/M12/M13/M16 等）、局部接入 6
（M02/M14/M15/M18/M19/M20）、底座相邻 4（M01/M04/M05/M29）、相邻证据 3
（M07/M17 等）、未切换 12（M03/M06/M21~M26/M30/M31 等）、未达产品目标 1
（M34）。**无一项完成默认生产切换**（C15 原文）。上表能力与 M 项映射见
04 文档的依赖边；C15 的逐行验收准则即本矩阵各行的「验收」来源。

## 9. 统计

68 项能力（按矩阵实际能力行逐行计数复核）：DONE 2（BIZ-05/BIZ-13，均 Legacy
正式口径，不代表 V2 正式接管完成）、PARTIAL 41、TEST_ONLY 13、SHADOW_ONLY 2、
NOT_IMPLEMENTED 4（DAT-08、BIZ-07/08/12）、DESIGN_PENDING 2（BIZ-09/10）、
NOT_VERIFIED 4（PERF-01/09/10/12）。按类别：RUN 10、DAT 10、COL 12、BIZ 14、
XCH 10、PERF 12，合计 68；按状态合计亦为 68（2+41+13+2+4+2+4），无重复编号、
无缺失编号、每项只有一个主状态。TEST_ONLY/SHADOW_ONLY 合计 15 项——这是下一步
路线图的主战场：不是把 Legacy 已有业务全部重新开发，而是**接管、统一契约与
整链验收**；TEST_ONLY 仅表示隔离 TEST 域实现，不得描述为正式产品已经接管。
NC-FIELD-028~067（40 项历史任务，台账 DESIGN_PENDING）是历史任务口径，不计入
本矩阵能力数；此前将「028~067 群」额外计入 DESIGN_PENDING 系统计错误，已纠正。
以上为未加权行数计数，不换算为 V2 完成百分比（无合理加权模型，不生成完成率）。
修正前原文统计（54 项：PARTIAL 27、TEST_ONLY 11、NOT_IMPLEMENTED 5、
DESIGN_PENDING 3）保留于 `review/originals-round3/02-CAPABILITY-GAP-MATRIX.md` §9，
仅作历史快照，不再作为当前统计口径。

---

## 附录 A（第四轮补）：架构红线 A01~A25 → 能力/任务映射

原文仅显式引用 7 条红线（A01/A03/A07/A10/A15/A17/A23），现补齐全表：

| 红线 | 覆盖能力行 | 主任务 | 状态依据 |
|---|---|---|---|
| A01 整批后存 | COL-02 | T04 | V2 域成立、逐源未完 |
| A02 解析压缩显示不阻塞采集 | COL-11/PERF-07 | T17/T20 | 隔离装配有闸，正式未接 |
| A03 无界池/缓存/队列禁 | COL-10/PERF-05 | T02 定上限 | 局部有界、无全局账本 |
| A04 高频禁长 UUID | DAT-07 | T02/T03 | V2 成立、Legacy 不成立 |
| A05 禁无价值重复字段 | DAT-01~04 | T02 | 契约级，逐表审计待 T02 |
| A06 禁逐条跨库查身份 | DAT-08 | T10 | dim 投影未建 |
| A07 禁启动全量加载 | PERF-01 | T18/T19 | 无冷启动轨迹证据 |
| A08 禁切站保留工作集 | RUN-08/PERF-09 | T18 | 无 RSS 量化 |
| A09 禁重复权威事实 | DAT-06 | T02 | 双轨并存 |
| A10 普通 SSH 禁 known_hosts | COL-03 | T04 附带核 | 定向证据在、逐点复核缺 |
| A11 禁仅 IP/名称合并 | XCH-05/BIZ-03 | T07/T12 | 规则在产 |
| A12 轻量包禁覆盖历史 | XCH-03/07 | T12 | 合成证据 |
| A13 未采集≠离线 | BIZ-03/DAT-02 | T07 | 状态分离在产 |
| A14 重复导入禁重复观测 | XCH-08 | T12 | 观测键级成立 |
| A15 未落盘禁报成功 | COL-02/COL-12 | T08 | 受管源成立 |
| A16 禁用导入时间代事件时间 | BIZ-14 | T02 | MR 侧成立、时区待修 |
| A17 多源同事件禁重复统计 | COL-08/BIZ-11 | T11 | 无融合权威 |
| A18 禁虚构 RSSI/位置 | BIZ-06 | T10/T14 | 展示端成立、位置端无模型 |
| A19 禁升级全库重建 | DAT-09 | T02 | Legacy 框架在 |
| A20 禁每业务自研整套采集 | COL-01 | T04~T07 | 逐源接管中 |
| A21 禁静默删未到期原始 | PERF-06 | T20 | 策略未终值（D07） |
| A22 禁以正确性换性能 | PERF-02 | T10/T18 | E 系列同输入对账 |
| A23 禁仅高性能机验收 | PERF-12 | T18 | 无真机 |
| A24 禁推断当根因 | BIZ-11/12 | T16 | 无跨源报告可核 |
| A25 禁未验目标冒称成果 | 全部 | 全部 | 口径纪律维持 |

## 附录 B（第四轮补）：规范 30 章 → 能力行映射

CH01→RUN 总则；CH02→RUN-01~05；CH03→DAT/RUN-08；CH04→DAT-01~07；
CH05→DAT-08/PERF-02；CH06→COL-01~04/10；CH07→COL-02/DAT-05；
CH08→COL-11/PERF-08；CH09→RUN-08/PERF-09；CH10→DAT-04/BIZ-06；
CH11→COL-05~07/12、BIZ-05；CH12→COL-09；CH13→BIZ-14；CH14→BIZ-06；
CH15→BIZ-02/07/08；CH16→BIZ-09/10；CH17→BIZ-03/04；CH18→XCH 全行；
CH19→DAT-10；CH20→PERF-06/07；CH21→BIZ-12；CH22→DAT-06（parser 版本行）；
CH23→RUN-07/PERF-05（诊断呈现归 G 通道 T17）；CH24→08-D03（技术选型行）；
CH25→PERF 全行；CH26→DAT-09/D02；CH27→附录 A；CH28→RUN/DAT/COL 总览（01 文档）；
CH29→08 决策册；CH30→07 路线图里程碑。无章节遗漏；CH24 原文无显式能力行，
以 D03 补位，属有意合并而非遗漏（复核确认）。

## 附录 C（第四轮补）：规范场景 T01~T20 → 本路线图任务

场景 T01→T07（全线并行采集）；T02→T07；T03→T10；T04→T05/T14；
T05→T11；T06→T11；T07→BIZ-03/T07；T08→RUN-08/T18；T09→T12/T13；
T10(V1→V5)→T12/D05；T11(重复十次)→T12；T12(循环转发)→T12 后段；
T13→XCH-06/T12；T14(异常关机)→T08/T20 故障注入；T15(盘满)→T17/T20；
T16→T08；T17(长稳)→T18；T18(安装/便携)→T19；T19(低配降级)→T17/T18；
T20(对账)→T21。场景编号引用时必须与任务号区分（见 00 复核注记 1）。
