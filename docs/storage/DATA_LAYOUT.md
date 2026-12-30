# 数据与路径布局

Electron `app.getPath('appData')/NetConsole-V2-Operator` 是 V2 的 operator authority，用于桌面控制状态和受控运行目录；它不是业务 DataRoot。业务四库、局点和 Raw 必须位于单独的 `NETCONSOLE_DATA_ROOT` 下。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。

[正式四库契约](../architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)中，`static.sqlite3` 管理资源，`dynamic.sqlite3` 保存动态状态，`tasks.sqlite3` 记录任务，`history.sqlite3` 保存历史事实与索引。`raw/` 保存原始证据。核对 `src/netconsole/backend/v2_product_closed_site_copy.py` 的文件清单。

## V2 Product 路径边界

## 路径原则

`src/netconsole/core/paths.py` 的 `PathResolver` 是 Backend 业务路径的事实源。程序安装目录与业务数据根是两个不同概念；当前 Product Electron 要求调用方显式提供绝对 `NETCONSOLE_DATA_ROOT`，不得根据运行方式切换到当前目录、仓库或安装目录。`appData/NetConsole-V2-Operator` 只属于 Electron operator authority，不是四库数据根。

当前 Product Electron 的解析入口是显式 `NETCONSOLE_DATA_ROOT`（或受控调用方传入的等价 resolved root）；未配置时停止启动，绝不猜测或创建空白回退根。通用 Python 层仍保留 HKLM 读取/迁移兼容代码，但当前产品构建明确不引用 V1 `build/installer-data-root.nsh`，所以 HKLM 不能写成 Product 的已验证启动事实。Windows 安装器的选择、持久化、升级和恢复仍待实机验收。`config/storage-manifest.json` 若存在，记录该根的 manifest/兼容信息。

自动测试必须显式设置 `RuntimeMode.TEST` 和 `NETCONSOLE_DATA_ROOT=<repository-parent>/test-data/NetConsole/<run-id>`。测试根不存在、直接指向 `<repository-parent>/test-data/NetConsole`、或位于该根以外都会失败。测试清理仅限自己的 `run-id`，不得接触任何未由本次测试显式分配的生产或开发数据根。

根目录不得出现第二个 `data/` 或 `development/` 业务子树。历史仓库 `data/`、`.local/`、LocalAppData 和 `D:\study\NC-data*` 只可由受控迁移脚本读取；正常运行不会读取、创建或删除它们。

## 顶层布局

```text
<data_root>
├─ config/
│  ├─ application.json          # 当前局点和应用设置
│  ├─ site_registry.json        # 局点 Registry
│  ├─ bootstrap/                # 受控 bootstrap 材料
│  └─ storage-manifest.json     # schema 与最低版本兼容门
├─ sites/
├─ backups/
│  └─ database_upgrade/          # 统一数据库升级备份中心，默认永久保留
├─ runtime/
│  ├─ electron/
│  ├─ logs/
│  ├─ cache/
│  ├─ temp/
│  ├─ database_upgrade/          # 升级 journal 与跨进程维护锁
│  └─ locks/netconsole-backend.lock
├─ migrations/
├─ staging/
└─ .trash/                       # 普通局点安全删除时按需创建
```

Electron 的 `userData`、`sessionData`、`cache`、`logs`、`crashDumps` 和 `temp` 都在 `runtime/`；Backend 日志位于 `runtime/logs/`。应用日志与设备 raw/artifact 分离：`runtime/logs/` 只保存受控事件、诊断和外部 WPS 输出，设备原始回显、MESH/Syslog、配置和 iperf 结果继续写入所属局点的 raw/artifact 目录，不受应用日志 16 KB 摘要限制。`staging/` 只用于正在进行且可恢复的迁移，完成后应为空。迁移报告、冲突保留文件、备份和中断 staging 回收记录写入 `migrations/`，不是普通缓存。`.trash/` 只保存普通局点安全删除后移入的完整目录，目标名为 `<site-id>-<UTC timestamp>`；它与空壳 cleanup 的 `migrations/archive/site-recycle/` 各自保留独立语义。

## 数据库升级备份中心

数据库升级框架只通过 `PathResolver.database_upgrade_backups_dir` 写入 `<data_root>/backups/database_upgrade/`。目录按 `scope_type/scope_id/database_kind/backup_id/` 分区，每个可管理备份包含 `database.sqlite`、`manifest.json`、`validation.json` 和 `migration.log`；成功切换时保留的原始 rollback 文件及 MESH `parsed/` 目录也进入同一 `backup_id`，不得留在业务目录中被后续升级覆盖。

升级前必须先暂停相关写入、完成 WAL checkpoint，并用 SQLite Backup API 创建可独立打开的旧库副本。只有大小、SHA-256、`quick_check` 和 `integrity_check` 均通过后才允许构建影子库和原子切换。`runtime/database_upgrade/*.json` 记录 active、shadow、rollback、备份和切换阶段；Backend 启动时只恢复未到终态的 journal，不删除失败影子库或诊断文件。`runtime/database_upgrade/locks/` 只保存短期跨进程锁文件，不是业务备份。

数据库升级备份不属于缓存，默认不按时间、数量或磁盘空间自动删除。用户只能在“系统设置 / 数据库升级与备份”中查看、重新验证、恢复、打开目录或二次确认后删除；恢复前还会为当前活动库创建新的安全备份。历史 `mesh.sqlite.legacy_*`、`mesh.sqlite.schema_archive_*` 和 `mesh.sqlite.rollback_*` 由显式整理任务迁入该中心，并标记为 `VALID_BACKUP / DUPLICATE_BACKUP / ZERO_BYTE_ARCHIVE / INVALID_DATABASE / UNREADABLE_DATABASE`；0 KB 和损坏文件仍保留在 `_invalid/`，不会被自动清理。

## 局点布局

```text
<data_root>/sites/<site>/
├─ db/
│  ├─ devices.db
│  ├─ tasks.db
│  ├─ agents.db                  # 仅旧数据/局点包兼容读取；当前 Product 无 active producer
│  └─ site_ssh_credentials.sqlite3  # 仅 DPAPI 密文，不保存明文 Jump 密码
├─ files/
│  ├─ backups/
│  ├─ config_center/
│  ├─ file_manager/
│  ├─ imports/
│  ├─ network_tools/
│  └─ rail_transit/
├─ cache/
├─ sync/
└─ site_meta.json
```

切换局点只改变 `sites/<site>` 的业务上下文，不改变 `data_root`。局点名和稳定 `site_id` 的映射由 `config/site_registry.json` 管理；Repository、任务和历史数据继续使用受控的实际局点目录。不得以显示名称、当前工作目录或源代码位置推导局点路径。

`devices.db`、`tasks.db` 使用各自进程/线程独立的 SQLite 连接，保持 WAL、busy timeout、foreign keys 和幂等初始化。`agents.db` 仅作为旧数据/局点包兼容读取对象，注册表标记为无 active producer，不由当前 Product 创建、更新或打包。轨旁 AP 正式规划以 `rail_ap_design_project.published_version_id` 对应的已发布版本及其设计点为唯一事实源；`ac_trackside_ap_plan(mode='unified')` 仅作为尚未建立正式 AP 设计项目局点的历史兼容来源，并只补充 VLAN、备注等兼容元数据，不提供正式 AP 数量，也不与已发布设计点叠加统计。`rail_ap_vlan_plans / groups / group_members / assignments / allocations` 只作为历史留存，不由当前读取链投影，也不再由数据库初始化根据逐站规划生成。当前逐站保存不删除这些历史表。逐站字段和唯一索引升级在数据库初始化事务内幂等执行，失败整体回滚。不可逆 schema 升级必须先备份，并更新 storage manifest；不得以删除或重建真实数据库代替迁移。

`site_ssh_credentials.sqlite3` 只保存 Windows DPAPI 密文和凭据引用，不保存 Jump Host 明文密码；它按局点隔离，Relay 配置修改或切换局点时不会复用其他局点的 Transport。由于 DPAPI 绑定当前 Windows 安全上下文，跨电脑迁移不携带可用凭据，目标机器必须重新录入密码。

`tasks.db` schema version 5 增加不可变 `task_results` 与按内容寻址的 `task_result_blobs`。B3 对含对象结果的 `finished/error/cancelled` 在同一 `BEGIN IMMEDIATE` 中写 result reference、blob authority、snapshot 和 terminal event；确定性 `result_id` 绑定 task、真实结果生产事件类型和 canonical JSON SHA-256。Snapshot 当前状态不能替代结果生产事件身份：legacy 数据中的 `FAILED snapshot + finished result event` 按 task/hash 读取，后续 Artifact finalization 可更新 snapshot 的兼容投影而不改写 terminal authority；event ref 仍精确校验 task、event type 和 Blob 内容。旧 full-only、dual-write 和 ref-only 数据均可读；新 runtime rows 不再把完整 body 写回 `task_results.canonical_json`。Site Return Package 以单事务合并 `task_results -> task_snapshots -> task_events -> online_mr_task_sessions`，不可变结果、事件或 mapping 冲突失败关闭。任务运行事件由 `TaskEventRetentionService` 按系统设置自动保留，默认 7 天，仅删除完整生命周期已结束且超过 cutoff 的 `task_events`；活动任务、Online MR/Ground 当前引用、快照、结果、Blob、Artifact、Log Center 和业务数据均不删除。任务中心显式“从列表移除/清理已完成任务”仍属于另行定义的、逐任务引用检查后的 operational GC，不等同于事件 retention 或数据库 compact。

## devices.db 当前态与历史态（HistoryStore 退役）

正式运行时不再创建、打开或排空外部 `db/history`。Legacy external HistoryStore 的 catalog、月分片、lock 和迁移/退役命令均已退役；新站点初始化也不会创建该目录。四类曾依赖外部 HistoryStore 的事实在 `devices.db` 内使用 Current + change-only Recent10 projection：`fit_ap_resource`、`device_fact`、`fit_ap_unauthenticated` 和 `station_online_summary`。Current 保留最新业务事实，Recent10 只保留每个稳定资源最近 10 条有效变化；采集时间、批次 UUID、raw 路径和 uptime 等 heartbeat 元数据不得单独造成 change。

| 数据类别 | 当前态 producer / storage | 新历史写入路径 | 兼容 consumer / legacy 表 | 业务语义与索引 |
| --- | --- | --- | --- | --- |
| Device fact | `DeviceFactRepository.upsert_device_fact` -> `device_facts` | `device_fact_recent`（每设备最多 10 条） | `list_fact_history` 只读本地 Recent10 | 设备型号、版本、MAC 等有效事实变化；Current 不丢失 |
| Device interface / optical / LLDP | 各自 current repository | 既有领域 history 表按原有兼容策略保留；本次不把它们接入外部 HistoryStore | 各自 repository 当前/既有 bounded projection | 不属于本次四类外部 HistoryStore source retirement |
| FIT AP resource | `AcRepository.replace_fit_ap_resources` -> `ac_fit_ap_resources` / `ap_entities` | `fit_ap_resource_recent`（每 `ac_device_uuid + ap_uuid` 最多 10 条） | AC 资源历史、身份补全和 Trackside AP 只读本地 Recent10 | AC 资源有效变化；`ap_resource_snapshots` 仍是独立快照实体 |
| FIT AP unauthenticated | `replace_fit_ap_unauthenticated` -> `ac_fit_ap_unauthenticated` | `fit_ap_unauthenticated_recent`（每 AC 与稳定推断身份最多 10 条） | 未认证历史和资源 enrichment 只读本地 Recent10 | 保留“历史新上线/已固化”证据，不回溯已删除的外部源 |
| Station online summary | `save_station_online_summary_history` -> Current | `station_online_summary_current` + `station_online_summary_recent`（每站最多 10 条） | 在线率列表、分页/count 只读本地 Current/Recent10 | 站点级有效变化；heartbeat 不增长 Recent |
| AP resource snapshot | 站点包/身份兼容写入 | 本阶段不进入通用 history shard | `site_sync` + `ap_resource_snapshots` | `snapshot_uuid` 是快照实体，不是 AC 资源时间线；不得与 `fit_ap_resource` 合并 |
| Station online summary（历史记录） | 站点聚合保存 | 领域内历史表；不接入外部 HistoryStore | `list_station_online_summary_history` + `ac_station_online_summary_history` | 当前运行时不读取外部 HistoryStore，不应按 AP 资源 change-aware 规则去重 |

### 退役边界

Legacy external HistoryStore 已完成退役：不存在迁移、退役、drain、scheduler、catalog rollover 或 History maintenance CLI。正常启动、安装、Update All 和无人值守任务均不得创建或读取外部 `db/history`。

Current、Recent10 和各领域有界 `*_history` 仍按其现有 repository 规则运行。Task Center 不再把 `TaskHistoryStore` 作为永久任务归档能力；任务中心只保留当前/近期 operational rows，长期业务日志由 Log Center 和各领域事实源负责。

### 写入、查询与升级流程

```mermaid
flowchart LR
    C["设备 / AC 采集"] --> S["devices.db Current"]
    C --> R["同一事务: bounded Recent10 projection"]
    R --> Q["历史查询 / enrichment / 导出"]
    U["SERVER_UNATTENDED ACTIVE"] -."不创建外部 HistoryStore".-> R
```

```mermaid
flowchart LR
    Q["历史 API / Export"] --> C["Current + Recent10"]
    C --> R["按 changed_at / collected_at 排序、分页"]
```

`tasks.db` 的 Current Task Result Blob authority 不在本次 Legacy HistoryStore 退役范围内。

每个局点的 `sync/wps_sync.sqlite` 保存 WPS 云文档配置、DPAPI 加密凭据、同步批次和远端异步任务恢复状态；`sync/baselines/**` 与 `sync/imports/**` 分别保存现场回传基准和幂等导入审计。三者都是 FULL_MIGRATION 必须 round-trip 的 operational authority，metadata-only/脱敏包可以省略；WPS SQLite 必须通过 Backup API 快照，Token 不得解密后写入包。正式 Workbook 请求在提交前以不含 Token 的 JSON 持久化，完整远端 `task_id` 仅保存在该库；API、任务参数和日志只输出脱敏 ID。常规升级只做幂等增量迁移，不删除、重建或覆盖当前云文档的配置、凭据和历史。产品功能明确退役时允许精确删除对应本地目标及运行状态：必须在同一事务内按稳定旧代码匹配、先处理外键运行记录、保留混合批次中的当前目标历史，并仅在无剩余引用时删除凭据；迁移重复运行必须为 no-op，且不得访问或修改远端文档。程序重启后以原 `target_batch_id + remote_task_id` 恢复查询，不能因本地 Worker 丢失重复提交已取得 ID 的任务。

## Agent 与 Electron

独立 Windows Agent 已退役。历史 `<data_root>/agents/` 内容只作为旧数据迁移和局点包兼容来源保留，不由当前运行时创建、更新或打包；当前 Electron 与 Backend 只使用既有 `sites/`、`runtime/`、`migrations/` 和 `staging/` 边界。

Electron 多窗口共用一个 Electron Main 和一个受管 Backend。所有窗口、Backend 子进程和 Worker 都传递同一个 `NETCONSOLE_DATA_ROOT`。Backend 排他锁位于 `runtime/locks/netconsole-backend.lock`，因此开发版和正式版不能同时写同一真实根。

## 会话、导入与导出

Online MR、MESH、配置采集和网络工具的 raw、parsed、view、logs、outputs 都在所属局点的 `files/` 子树中。例如 Online MR Session 位于：

```text
<data_root>/sites/<site>/files/rail_transit/online_mr/<mr>/sessions/<session>/
```

`raw/` 与 session metadata 是采集事实源；现有 parsed SQLite 仍可能被历史查询、图表或报告使用，不能因为“可重建”而自动删除。正式导出写入用户明确选择的目录或业务 `outputs/`，先写临时文件，成功后原子替换。

数据根迁移、`.ncsite`、现场采集包和回传包遵守 [局点与数据存储](./README.md)。迁移使用 staging、逐文件 SHA-256、SQLite 完整性检查和冲突保留；来源目录在数据库、文件和哈希均核验完成前不得删除。

```text
files/rail_transit/
├─ mr_raw_mesh/
│  ├─ catalog.sqlite
│  └─ <mr>/
│     ├─ raw/
│     ├─ parsed/
│     ├─ outputs/
│     └─ mesh.sqlite
├─ online_mr/<mr>/sessions/<session>/
├─ ac_mesh_link/
│  ├─ snapshots/<session_id>/raw/ # 一次性与常驻采集共用的原始回显和快照目录
│  ├─ failures/<task_id>/         # 快照提交失败时保留的受控现场
│  └─ resident/<run-hash>/<controller-hash>/
│     ├─ control.json             # 间隔、立即轮询和正常停止请求；不含凭据或命令文本
│     └─ status.json              # Task、连接、心跳、计数和最近快照健康状态
├─ ground_unattended/
│  ├─ active/<run_date>/
│  │  ├─ fleet_ping/<train>/<mr>/<date>/<hour>_<generation>.ndjson
│  │  │                           # 按 MR/小时顺序追加的 Ping 原始流；含预热标记和采样时 AP/站点/区间快照
│  │  ├─ realtime/syslog/<train>/<mr>/<date>/<hour>_<generation>.ndjson
│  │  │                           # UDP WMESH/IFNET/CFGMAN 原始流；保留接收序号、时钟偏差和安全编码原始字节；未识别来源写入 _unidentified
│  │  ├─ ac_snapshots/           # 按小时 AC 快照 JSONL
│  │  ├─ timeline/               # AC/Ping 关联 JSONL
│  │  ├─ scheduler_events.jsonl
│  │  ├─ coverage_summary.csv
│  │  ├─ deep_collection_manifest.json
│  │  ├─ daily_summary.json
│  │  ├─ errors.jsonl
│  │  └─ manifest.json
│  ├─ archives/<run_date>_ground_unattended.zip
│  └─ index.sqlite               # additive schema v7：配置、运行/覆盖/事件、Ping 目标激活时间、停止/归档操作、分段索引和汇总；结构化 Syslog 事件、射频接口/MR 状态投影和 CFGMAN-IFNET 关联；原始文件索引按 run/类型/列车/MR/端位/时间预筛；Boot Session 保存设备前后时钟/uptime/时区/误差，高频原始报文仍只在 NDJSON/READY ZIP
├─ base_data_import/             # 仅显式授权的受控基础资料写入产生
│  ├─ backups/<operation>.sqlite # SQLite Backup API 生成的写前备份
│  └─ operations/<operation>.json# 脱敏审计与相对备份引用
├─ trackside_ap/
│  ├─ raw/
│  ├─ parsed/
│  ├─ outputs/
│  └─ sessions/
└─ car_network/
   ├─ raw/
   ├─ parsed/
   └─ outputs/
```

无人值守 READY ZIP 是封账后的原始事实源之一。查询历史 Ping/Syslog 时，服务优先读取仍存在的
`active/` 普通文件；文件已按归档策略清理时直接流式读取受校验 ZIP 成员，不解压、恢复或覆盖
`active/`。`index.sqlite` 只保存相对路径、时间范围、记录数、大小、哈希和状态；同一运行的
active/archive 并存时返回 `MIXED` 并去重。ZIP 下载只能通过后端按 `archive_id` 解析的 Artifact 端点，
Renderer 和 Electron Bridge 都不接受数据根物理路径。

Syslog 数据分四层：NDJSON/READY ZIP 是不可变原始证据；`ground_unattended_wmesh_events` 兼容保存去重后的
WMESH、IFNET 和 CFGMAN 结构化事件；`ground_unattended_syslog_position_states` 保存按 MR 归并的当前
位置及 Event/Receive/Raw Persist/Parse Complete/Position Commit 时间，是可重建投影；
`ground_unattended_radio_interface_states`、`ground_unattended_mr_runtime_states` 与
`ground_unattended_radio_correlations` 是其他可重建投影。
位置投影按有效事件时间处理乱序和重复，未识别或不完整事件不能清空已有 AP；原始记录、解析失败和
有意义的切换历史仍保留在原始流与事件/时间轴中。位置表的更新与事件投影在同一 Repository 事务内完成。
重复 UDP 报文仍保留在原始流，只增加结构化事件的 `duplicate_count`，不会重复切换接口状态或生成综合事件。

活动长 Ping 首次查询按受控时间范围最多返回 3000 个点，完整运行最多返回 10000 个降采样点；增量游标
保存已登记 OPEN 文件的稳定 `file_id` 与下一字节偏移，并绑定 run、列车、MR、目标和预热选项。游标只在
API 调用方内存/Renderer 状态中流转，不写 SQLite、不修改 NDJSON，也不是可提交的物理路径。后续读取从
完整换行结束的位置继续，尚未 flush 完整的一行留到下一次；同一文件中时间较早的晚到记录仍会读取，并由
前端按时间与 sequence 重排。CLOSED/READY 历史数据保持静态有界查询，不通过活动游标修改或恢复原文件。

## 清理边界

局点业务数据的物理瘦身由独立的 Site Retention 用例处理，长期规则见[局点数据保留与清理](./SITE_RETENTION.md)。扫描报告位于 `<data_root>/runtime/site_retention/<site_id>/`，只保存局点相对路径、策略、证据摘要和服务端令牌；它不是业务事实源，也不允许 Renderer 回传任意路径。历史数据库备份/过时版本和已被完整会话 ZIP 覆盖的 Online MR 松散 raw 保持既有受控流程。Task Center 的显式移除/清理先做 typed preview 和资源引用检查，再由任务 Repository 在事务内删除安全的 task-owned rows；它不删除事件所代表的长期 Log Center 日志、Ground/Online MR 事实、raw、导出文件或 Artifact。另有独立的 Task Event Retention 只在既有启动维护路径中每日最多运行一次，按 3/7/14/30 天设置清理终态 `task_events`，不创建新 scheduler、不做通用历史归档、不触碰快照/结果/外部文件，也不执行 VACUUM；数据库 compact 仍属于独立的受控维护。当前数据库、未知数据库、MESH、无人值守、设备采集历史和人工保留数据不自动清理。

自动和手动缓存清理只能处理已白名单的 `runtime/cache/`、`runtime/temp/` 与受认可的运行日志；日志 Housekeeper 每小时 best-effort 检查 `runtime/logs/`，总量超过 300 MB 时按最旧 rotated electron、app、WPS、diagnostic、archive 顺序清到 250 MB。活动 `electron.log`/`app.log`、启动/崩溃诊断、`database_upgrade_audit.jsonl`、最近 5 分钟仍可能被 WPS 占用的文件和未识别文件均受保护；不能因单个文件锁定或删除失败阻断启动。该清理不触及局点数据库、配置、raw、会话业务日志、正式 outputs、报告、备份、Agent 包、迁移材料或 `.trash/`。普通局点删除只允许把 Registry 中的一级 `sites/<site>/` 普通目录原子移动到 `.trash/`，不递归永久删除；移动和 Registry 更新任一阶段失败都必须回滚。执行前必须重新确认规范化路径位于数据根允许子树，并拒绝符号链接和路径逃逸。

任务中心的“清理”不是通用磁盘清理。当前 GUI 的“从列表移除”和批量“清理已完成任务”只接受终态、非活动引用、非未确认告警且资源引用可核验的任务，并在 `tasks.db` 事务内删除 task-owned 的 snapshot/event/result rows，写入 tombstone 防止旧 Worker 迟到事件复活；外部采集结果、会话文件、正式导出、Artifact、Ground/Online MR 事实及 Log Center 日志均保留。它不提供自动保留期框架、scheduler 或 VACUUM；跨任务历史 retention 仍由独立授权的数据库维护用例处理。

用户可在 NetConsole 外部删除单个导出、Artifact 目录、局点目录或隔离数据根。系统不把这种外部变化回写成新的任务失败：任务列表存在时动态报告 Artifact `MISSING/INVALID`，`tasks.db` 或局点目录不存在时返回空任务状态，新的空数据根不会从旧根恢复任务。必要顶层目录仍由 `PathResolver` 启动流程按当前根创建；任何协调和下载都只解析当前数据根与当前局点下的受控相对路径，不跟随越界路径或符号链接。恢复同一文件后可再次动态识别为 `AVAILABLE`，无需持久化可用性字段。

磁盘统计与缓存清理的默认运行目录是 `<data_root>/runtime/`，而不是数据根同级目录。系统设置和维护脚本只能报告历史目录；未经完成迁移核验和人工保留期确认，不得自动合并或删除它们。
