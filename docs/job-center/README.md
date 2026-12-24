# Job Center 使用说明

`/tasks` 的设备任务列表和统计按当前 Site 查询，按 owner 与任务类型的组合在 SQLite 分页前筛选。设备采集与诊断、配置采集和比较、设备下载与终端 SFTP 传输进入此列表。MESH 导入、数据库维护、软件内部作业和通用导出仍由通用任务入口跟踪。设备任务页面切换 Site 时清空列表与详情并丢弃旧请求响应。

设备集中采集使用 Site 内的设备 UUID，已保存模板可按 ID 与版本追溯，运行参数和结果随任务实例记录。重试仅提交失败或部分失败的设备，复用历史命令快照，并重新校验当前局点设备和只读命令。停用模板会阻止历史重试。调度器的设备资源键与 worker 并发上限适用于设备集中采集。配置和文件传输仍通过各自现有入口提交。

集中采集支持一次性定时计划。计划固定创建时解析的设备 UUID、参数和模板快照，保存到局点配置目录的 `device-task-schedules.json`。应用运行且该 Site 处于活动状态时检查到期计划。关闭应用或切换 Site 后，计划继续保留，恢复运行并进入该 Site 时执行到期计划。设备被其他任务占用时保留等待状态。计划提交后使用相同任务 ID 进入执行历史，待执行计划可以取消，已提交任务通过既有任务详情停止。

Vue 根布局持有全局任务入口、右侧任务中心抽屉、可复用的完整任务详情抽屉和单个合并进度浮层。通知、全局任务列表、悬浮卡片及携带 `taskId` 的 Electron 事件会在当前页面直接打开同一个 `TaskDetailDrawer`，展示完整详情、日志和 Artifact，不切换路由；只有用户明确点击“进入完整任务中心”时才进入主工作区 `/tasks` 的完整历史、筛选和搜索页面。设备管理等业务页不再保留常驻任务状态条。`useTaskStore` 通过 REST 快照恢复状态，并由根布局持有唯一 `/ws/tasks` 消费者；普通 WebSocket 事件触发 300ms 合并刷新；轨旁 AP 光衰进度每秒至多触发一次列表刷新，停止及终态优先刷新，遇在途请求保留一次补读。切换局点时作废旧列表响应；断线或 Backend 重启后继续用 REST 补偿，不让每个业务页面各建连接。

Electron 不再创建任务专用 `BrowserWindow`，`/desktop/tasks`、`TaskWindowLayout` 和窗口控制器已经删除。历史调用保留 `openTaskWindow({taskId,module,status})` 兼容契约，但 Main 只恢复主窗口并向根布局发送任务中心事件：无 `taskId` 时打开任务列表抽屉，有 `taskId` 时直接打开完整任务详情抽屉。前台终态只显示 Vue Notification，程序化 Message/Notification 样式由 Web 入口显式按需加载；通知使用受控 VNode 内容和“查看详情”按钮并挂载到 `document.body`。窗口隐藏、最小化或失焦时才请求 Windows 原生通知，同一终态按任务状态去重，点击通知恢复主窗口并直接定位 `task_id` 详情。托盘只接收运行、失败和部分成功数量，不接收任务对象或查询数据库。

停止、重试、Artifact 下载和本机打开动作必须由任务 owner capability 明确授权，未支持能力不得假成功。统一取消只调用对应 owner 的既有 Application Service，owner 未接线时禁用；`STOPPING` 只在 owner 已确认停止请求后返回。设备数据与设备模板分别以 `web_export_device_csv`、`web_export_device_template_csv` 进入同一受管 Export Adapter；Worker 运行时丢失时收敛为 `FAILED / WORKER_RUNTIME_LOST`，不会遗留长期 `RUNNING 0%`。统一任务的 `message/error/error_summary/phase/stage` 等文本，以及日志的嵌套 `message/error/traceback/diagnostic/state/stage`，在 DTO 输出前统一脱敏 Windows/UNC 绝对路径；Artifact DTO 固定为安全 ID、显示名、大小、可用时的 SHA-256、类型和受控 endpoint。Task Center 的 Artifact 动作分为两类：当前 Renderer 会话中已有用户预选目标绑定的任务，Artifact 就绪后直接写入该授权位置，失败时显示“重新选择保存位置”并复用原 Artifact；没有绑定的历史任务继续显示“另存 Artifact/保存导出表格”，只在用户点击时打开一次 Electron Save As 或浏览器下载。取消或失败不改写服务端任务终态、不删除 Artifact，页面加载和历史恢复不自动弹保存窗口。关闭抽屉、完整任务中心页面或业务标签不改变后台任务生命周期。

任务执行结果、Artifact 当前可用性和原始 Source 当前可用性是三套独立语义。`Task status` 只记录执行结果；`Artifact availability` 固定为 `AVAILABLE / MISSING / INVALID / NOT_APPLICABLE`；Source 是否仍存在由各领域查询独立报告。`COMPLETED` 任务的输出被用户从资源管理器删除后仍保持 `COMPLETED`，列表和详情按磁盘现状返回 `artifact_available=false`、`artifact_availability=MISSING`，并移除下载能力。受管文件恢复且完整性锚点匹配后，下次只读刷新会重新返回 `AVAILABLE`。路径越界、符号链接、归属或完整性锚点不符返回 `INVALID`，Renderer 不获得绝对路径。

`ArtifactReconciliationService` 是任务元数据与受管磁盘文件之间的只读协调边界，支持单任务、单局点和多局点批量核对，不写 `tasks.db`、不新增事件，也不持久化临时 MISSING 状态。列表只校验路径、普通文件、大小和锚点，详情与明确打开下载继续执行 SHA-256 校验，避免轮询期间反复哈希大文件。启动兼容恢复只允许为仍存在输出的 `COMPLETED` 任务补做一次最终化；输出已删除时不恢复、不改 FAILED、不写“报告恢复校验失败”。`FAILED / CANCELLED` 只清理该任务明确登记的临时输出，不覆盖真实失败原因。该协调无需数据库迁移，旧任务库直接按现有 result 与 Manifest 动态判定。

Job Center 是普通后台任务的统一调度层；Export Process 是共享同一事件协议的专用导出通道。

> 2026-07-14 代码核对：Registry 当前注册 88 个 task type，分布于 11 个领域 handler 模块。新增三个本地 Traffic handler及两个 Online MR Agent 包同步/导入 handler；注册与进程协议已统一，但多数既有 handler 仍经 `legacy_tasks.py` 薄适配，领域迁移未完成。设备批量连接测试和批量详情采集仍是专用线程路径，不属于 Job Center。

## 代码组成

- `job_models.py`：`JobSpec / BackgroundJob / JobResult / JobProgress / JobError`。
- `job_events.py`：五类标准事件构造函数。
- `job_context.py`：params、progress、cancel、`PathResolver`。
- `job_registry.py`：`task_type → handler` 注册和分发。
- `job_runner.py`：统一捕获取消、异常和 traceback。
- `worker_protocol.py`：代码页无关的 ASCII JSON bytes 编码、严格 UTF-8 解析和分块缓冲。
- `services/job_center/runtime/task_state.py`：`PENDING / STARTING / RUNNING / STOPPING / COMPLETED / FAILED / CANCELLED` 状态契约。
- `services/job_center/runtime/task_event_hub.py`：统一任务 Worker/Service 事件并提供 WebSocket stream；Agent 配置和健康状态使用独立 `AgentEventHub`。
- `services/job_center/runtime/task_runtime.py`：Job/取消文件、JSONL 分块解析、状态、终态和清理；提供 `TaskApplicationService`。
- `task_application_service.py`：任务应用层、快照更新、恢复核对和跨进程协作取消。
- `repositories/task_repository.py`：每局点 `tasks.db` 的快照、事件、WAL 和查询。
- `services/job_center/task_authority_index.py`：数据根 `config/task-authority-index.json` 中维护
  `site_*` 生命周期 Task ID 到原始局点的稳定查询映射；它是轻量路由索引，不是第二套任务或 SQLite authority，
  任务快照/事件仍由原局点 `tasks.db` 保存。
- `repositories/online_mr_task_session_repository.py`：复用同一局点 `tasks.db` 保存 Online MR Controller Task 与 Session 的最小映射，不保存连接配置或凭据。
- 任务存储治理的只读 profiler、400 MiB 根因、连续相同 progress 的 30 秒采样、事务幂等修复和 DEV-only 结果 Blob authority/候选 compact 见 [Task Storage Governance](./TASK_STORAGE_GOVERNANCE.md)。新终态只在 `task_result_blobs` 保存完整结果，旧 `canonical_json` 仍可兼容读取；本阶段不做 Production migration、通用 retention、历史归档或 TaskHistoryStore 切换。
- 历史 `src/netconsole/ui/job_process_manager.py` 已删除；其状态、取消和事件职责分别由永久 Service/Runtime/Adapter 承担，旧路径只在冻结迁移矩阵中追溯。
- `local_process_adapter.py`：纯 Python Worker 进程宿主，复用同一 `TaskApplicationService/TaskRuntime`，供非 Qt 应用层启动本地 Job；stdout/stderr 使用可用字节增量读取，不能等到 64 KiB 缓冲区填满或进程退出后才发布 JSONL 事件。Windows 下使用 Job Object 回收子进程树，并通过完成回调同步外部业务 Run 终态。`force_stop_job()` 只在业务层有界协作停止失败后立即 terminate/kill 进程树，不替代普通取消。
- `handlers/`：AC、配置、数据库升级、设备、文件、Mesh、网络、在线 MR、轨道交通、Traffic 领域分区；网络工具无线扫描的既有任务由独立兼容 handler 承接。

### Task provenance（当前活动契约）

`task_snapshots` 持久化 `trigger_source`、`parent_task_id`、`retry_of_task_id` 和
`recovery_source` 四个任务来源字段。`trigger_source` 只接受 `ui`、`api`、`retry`、
`recovery`、`scheduler`、`internal`、`unknown`；旧任务和尚未迁移的创建入口使用
`unknown`，不从任务参数或 task type 反推来源。字段通过 `TaskSnapshot`、
`TaskRepository`、普通 Task API、Job Center DTO 和任务详情抽屉读取，旧 `tasks.db`
在兼容初始化时补齐默认值，不改变任务状态、事件或恢复语义。

当前 `trackside_ap_optical_update` 创建路径审计：

| 路径 | file / function | caller / trigger condition | params | 用户主动 | 自动调用 |
| --- | --- | --- | --- | --- | --- |
| Renderer | `apps/desktop_renderer/src/views/rail-transit/TracksideApBusinessView.vue` 的更新动作 | 用户点击更新站点/AP后调用 Trackside API | scope、可选 concurrency | 是 | 否 |
| Backend API | `src/netconsole/backend/api/trackside_ap_business_router.py` 的 `update` | `POST /api/v1/.../update` | `TracksideApUpdateRequestDTO` | 由 API 调用方决定；当前桌面入口是用户操作 | 否 |
| Application Service | `src/netconsole/application/rail_transit/web_application_service.py` 的 `start_trackside_ap_update` / `_start_task` | API 路径校验 scope、资源锁后提交 Worker | site、scope、resource keys、concurrency | 继承 API 入口 | 否 |
| Task persistence / Worker | `TaskApplicationService.prepare` → `LocalProcessAdapter.start_job` | 统一任务提交 | JobSpec 顶层 provenance + JSON 参数 | 继承调用方 | 否 |
| retry | 无当前正式 retry endpoint 或 owner 能力 | `retryable=false` | 不适用 | 否 | 否 |
| recovery / resume | `recover_tasks` 和启动 orphan reconcile 只恢复已有快照/任务状态 | 不创建新的 optical task | 不适用 | 否 | 否 |
| startup / scheduler / page open / Job Center | 当前代码无该 task type 的自动创建入口；启动、页面读取和 Job Center 读取均为只读/恢复已有记录 | 不适用 | 不适用 | 否 | 否 |

当前轨旁 AP API 任务明确记录 `trigger_source=api`；`parent_task_id`、
`retry_of_task_id`、`recovery_source` 在未发生对应关系时保持空值。该审计不把一次
历史未带来源的任务改写为新的事实，也不引入自动 replay。

### 数据库升级任务

数据库维护统一使用 `database_upgrade`、`database_backup_validation`、`database_backup_restore`、`legacy_database_archive_migration` 和 `database_backup_delete`。Worker 只接收 `database_kind/scope/profile/backup_id` 等语义标识，不接收 Renderer 路径、SQLite connection 或 Repository。第一阶段 `database_upgrade` 仅允许 `mesh_derived`；其他数据库必须先实现独立 Adapter，不能借通用 handler 直接删除重建。

局点瘦身使用 `site_retention_scan` 和 `site_retention_apply`，owner 为 `site-storage`，同一局点通过 `site-retention:<site_id>` 资源键互斥。扫描任务可取消且只读；执行任务只接收 `site_id + scan_token + candidate_ids`，写入前重新扫描并复验数据库、ZIP、WAL、活动任务和受控相对路径。执行包含不可逆删除或 `VACUUM`，因此提交后不可取消。完整策略见[局点数据保留与清理](../storage/SITE_RETENTION.md)。

升级和恢复任务通过 `resource_keys` 与当前局点的 `mesh-import:<site>` 冲突控制联动，并在 Worker 内再获取数据库范围的跨进程维护锁。进度阶段固定覆盖维护锁、暂停写入、WAL checkpoint、已验证旧库备份、影子构建、影子校验、原子切换、smoke 和完成。任务 `COMPLETED` 只表示维护流程正常收口；缺失 raw 等可恢复问题通过结构化 warning/result 字段表达。

MESH 来源维护使用 typed `mesh_analysis_maintenance` Job：`identity_projection_refresh` 只刷新 AP Identity 投影，`parser_rebuild` 才从 raw 重解析。页面 GET 不自动创建维护任务。多来源删除使用单个 `mesh_analysis_sources_delete` Job，最多 100 个 session，按顺序报告 `requested_count/success_count/failed_count/skipped_count/items`；单项 `already_missing` 不使整批失败，Renderer 只根据逐项终态更新来源列表。导入、重建、维护和删除共用 catalog/profile/source 资源键，防止同一 SQLite/来源并发写入。选中单个 MESH Source 后的“原始链路”导出使用独立 `mesh_raw_link_export` Export Process，从该 Source 的 parser 持久化 `mesh_links` 逐行读取，不走分析筛选或身份格式化；SQL `NULL` 保持空单元格，数值 `0` 保持数值 0。

备份删除在提交后不可取消，避免目录处于部分删除状态；验证、恢复和删除同时持有备份级锁。恢复和删除必须由 GUI 二次确认，恢复前先为当前活动库创建新的安全备份，删除还要拒绝非终态 journal 正在引用的备份。历史归档整理与 MESH 导入互斥，避免把正在切换中的 `rollback` 文件误识别为历史文件。所有操作写入 `runtime/logs/database_upgrade_audit.jsonl`，任务中心清理不会删除数据库备份或升级 journal。

文件管理下载仍以 `tasks.db` 为状态 SSOT。文件页面恢复时由 `TaskRepository` 在 SQL 层按
`file_management_download + web_file_management + local + site/status` 组合过滤，活动任务优先；本批任务
的 descriptor、hidden、waiting 事件一次查询并聚合，不遍历其他领域历史，也不逐任务读取完整事件流。

车载 MR 的下载完成后处理使用独立的 `file_management_mesh_import` Worker Task。下载任务在文件校验、原子落盘
后即可进入 `COMPLETED` 并释放下载队列槽位；MESH 子任务通过 `file_management_mesh_import` 外部事件回写父任务
的 `mesh_import_status`，失败、取消、重试和恢复均不把已完成下载改成 `FAILED`，也不会重新连接设备或再次下载。

## Worker Process 约束

- 普通任务由 `background_worker.py` 执行，导出由 `export_worker.py` 执行。
- Worker Process 不导入 Renderer、Electron 或 FastAPI 对象，也不访问 DOM。
- 网络、重 IO、重 CPU、解析和批量操作在进程内创建自己的 service/repository/数据库连接。
- stdout 只写统一 JSONL，原始日志和诊断信息进入 stderr 或结构化 log event。

Worker JSONL 是本程序内部协议，不使用 Windows 当前代码页。Worker 使用 `ensure_ascii=True` 序列化后直接向 `stdout.buffer` 写 ASCII bytes；Electron 启动 Backend、Backend 启动 Worker 时均默认设置 `PYTHONUTF8=1` 和 `PYTHONIOENCODING=utf-8`，Worker 入口同时把标准流重配为 UTF-8。环境变量是附加保护，二进制协议才是代码页无关的主保证。

`TaskRuntime` 对 stdout/stderr 各维护 strict 增量 UTF-8 decoder，汉字即使跨任意 chunk 也能恢复；非法 bytes、无效 JSON、协议 schema 错误、超长 frame、未知消息类型或当前 Worker 事件中的 U+FFFD 不执行 `errors="replace"`，也不写入损坏事件。首次 fatal 协议错误记录受控失败原因并停止接受该 Worker 后续事件；Adapter 在独立线程执行有界 `terminate -> kill -> Windows Job Object close`，避免 stdout reader 等待自身退出。Runtime 必须等进程退出并由 `complete(job_id, exit_code)` 收口后，才发布唯一 `FAILED / WORKER_PROTOCOL_CORRUPTED` 终态并注销，避免提前注销后丢失 exit code、重复终态或完成回调竞态。

Worker 写帧前使用固定的 `1,048,576 bytes`（1 MiB）上限执行 JSON 序列化和 UTF-8 字节检查；终态帧超限时先收缩重发（逐级截断列表至 50/10/0 条、超长字符串封顶 4096 字符，并在事件顶层 `frame_truncated` 记录各被截字段的原始长度），保留事件类型、业务终态与计数，不通过提高上限掩盖业务 payload；收缩后仍超限才改发小型结构化错误帧并按 `WORKER_PROTOCOL_CORRUPTED` 收口。轨旁 AP 光衰更新的领域 handler 已在源头把 `failures/skipped/warnings/port_errors/persistence_errors` 明细截断为前 200 条并返回 `*_total/*_truncated`，完整清单保留在会话 `session_meta.json` 与业务库中。协议失败详情投影 `reason / stream / frame_bytes / max_frame_bytes / worker_exit_code / data_persisted` 到任务详情；相关日志只记录这些结构化字段、task id 和生命周期动作，不记录原始协议 payload。普通任务终态只返回有界摘要，大列表、原始回显和明细通过 Repository 分页、受管 Artifact 或领域查询接口读取，目标建议小于 64 KiB。后续即使调整协议硬上限，领域 handler 的有界终态和查询/Artifact 分离规则仍保持不变。

配置正文、双快照内容、左右配置、原始 Diff、结构化 Diff 行和旧无线扫描原始文本均按 JSON ASCII 转义后的实际字节预算截断，而不是只按 Python 字符数估算。配置任务保留完整快照下载和完整 `.diff` Artifact；终态返回完整计数、原始长度、截断/省略标记和有界预览。旧无线扫描兼容 handler 同样返回总数、返回数、省略数和有界 raw 预览，不再把整份原始文件写入单个 Worker 帧。

任务快照持久化 `text_integrity / text_integrity_reason / text_integrity_updated_at / text_schema_version / producer_kind / producer_version / producer_commit`。新事件在写入时 O(1) 更新摘要，列表与详情读取同一字段；详情不再扫描完整事件历史，Vue 的 summary 与 `selectedDetail` 分开保存，列表轮询不会覆盖详情。旧 schema 只在迁移时扫描一次已有事件并写回摘要，后续查询复杂度不随事件总数增长。

`text_integrity` 支持 `ok / current_corrupted / historical_corrupted / unknown_corrupted`：当前 Local Worker/Backend 或已知当前版本 Agent 产生的损坏为 `current_corrupted`；schema v1 或明确 legacy 迁移记录为 `historical_corrupted`；未知版本 Agent、未知来源导入或缺少足够生产者证据时为 `unknown_corrupted`，不能仅因任务已结束就标记为历史损坏。旧任务中已经持久化的 `�` 缺少原始字节时不可恢复，系统只报告来源和状态，不替换或改写损坏文本。

### 一次性敏感 bootstrap

设备新增/编辑表单的未保存连接测试复用同一 `LocalProcessAdapter -> background_worker -> device_connection_test` 链路。Job 参数和 Job JSON 只保存地址、端口、用户名、厂商/类型、跳板元数据、`device_uuid` 与 `saved_device / ephemeral / none` 凭据来源；临时密码不进入参数、`tasks.db`、事件、日志或结果。`saved_device` 由 Worker 按 `device_uuid` 从设备 Repository 解析，`ephemeral` 由宿主通过 Worker stdin 的一次性敏感 bootstrap 注入。

敏感 bootstrap 不写临时文件、环境变量或 SQLite，只允许单次消费；宿主写入后、Worker 消费后以及任务完成/失败/取消时均清空受管缓冲和临时 Device 密钥字段。需要临时凭据的任务在宿主异常退出后不得恢复：恢复核对将其安全标记为失败并要求用户重新提交。该通道属于共享 Job Runtime 能力，不授权 Renderer 直连设备，也不允许用 base64、普通 Job 参数或独立线程绕过任务中心。

## 模型关系

- `JobSpec` 是普通后台任务的正式模型。
- `BackgroundJob` 是 `JobSpec` 的兼容名称，旧导入继续有效。
- 永久入口是 `TaskApplicationService`、`TaskRuntime`、`LocalProcessAdapter` 与领域 handler；已删除的 Qt Manager/Adapter 名称不得重新作为兼容入口。
- `ExportJob` 是导出专用模型，增加 output/tmp/db/filter/context 等字段。
- 两类任务共享事件字段和 JSONL 解析，但使用不同 worker 和 manager，避免导出规则污染普通任务。
- 七状态是宿主生命周期契约，不改写 Worker 的五类既有 JSONL 事件；现有页面继续消费 `progress/log/finished/error/cancelled`。
- 当前已提供任务历史、TaskRepository、FastAPI 任务路由和 WebSocket；历史外部任务字段仍可读取，但当前 Job Center 只创建本地任务。

## 调度状态与业务结果

七状态只描述任务宿主生命周期：`PENDING / STARTING / RUNNING / STOPPING / COMPLETED / FAILED / CANCELLED`。其中 `COMPLETED` 表示 Worker 已正常返回并完成状态收口，不等于所有批量目标成功。业务层还可能返回 `SUCCESS / PARTIAL_SUCCESS / WARNING / FAILED`、成功/失败/跳过数量和原因聚合；页面提示、任务详情与导出摘要必须引用同一份结构化结果。

当前公开 DTO 包含 `status`、`error_code`、`error_summary`、`has_warning` 和按任务白名单返回的 `details`。轨旁 AP 光衰任务 `trackside_ap_optical_update` 已在详情白名单中返回 `status/success_count/failed_count/skipped_count/actionable_skipped_count/ignored_skipped_count/target_count` 及原因计数，Vue 详情可在 `COMPLETED` 旁独立显示“部分成功”。这些字段不是第八个 Task 状态，也不能把 `COMPLETED` 改写为 `FAILED`。

轨旁 AP 业务导出 `web_export_trackside_ap_business` 的详情白名单还返回快照时间、business/export revision、来源 revision、业务/工作簿 hash、行数、异常与 Identity 计数以及构建/渲染耗时。冻结快照缺失或损坏时，Worker 在 error result 中保存 `TRACKSIDE_AP_SNAPSHOT_NOT_FOUND` 或 `TRACKSIDE_AP_SNAPSHOT_INVALID`；Artifact 拒绝协调保留该结构化错误，不把它降级成无法区分的“导出失败”。

当前 Job Center 查询层已把结构化业务结果投影为统一字段：`lifecycle_status`、`business_status`、成功/失败/跳过/告警计数、`partial_success` 和 `primary_failure_reason`。列表、详情和顶部告警使用同一投影；历史 `NO_TARGET` 仅在读取时显示为 `NO_EFFECTIVE_TARGET`，不改写历史记录。仍有部分异构 legacy handler 只提供旧 `details` 结构，后续按领域继续收敛。

轨旁 AP 的 WPS 正式同步仍是一个本地 `trackside_ap_wps_sync` Worker，但内部正式 Workbook 执行使用 WPS 官方异步任务。WPS 的 `REMOTE_SUBMITTING / REMOTE_RUNNING / REMOTE_RESULT_UNKNOWN` 是业务执行/同步健康状态，不是第八个 Job Center 生命周期状态。Worker 通过结构化 progress 提供脱敏 Remote Task ID、提交时间、最近轮询和远端状态；完整 ID 与恢复载荷只在局点 `sync/wps_sync.sqlite` 中持久化。已有远端 ID 的网络异常和程序重启只恢复轮询，不能创建第二个远端任务。

后续代码收口应满足：

1. 剩余 legacy handler 逐域补齐稳定的业务结果、成功/失败/跳过/警告计数；
2. 列表与详情继续读取同一聚合结果，`has_warning` 覆盖部分失败、可行动跳过和完成警告；
3. `COMPLETED + PARTIAL_SUCCESS/WARNING` 使用警告样式，完全失败仍为 `FAILED`，取消与强停保持各自终态；
4. 页面 toast、Job Center、结果摘要、失败数量和详细原因必须一致；
5. 自动测试覆盖列表、警告筛选、详情、汇总计数和刷新后的持久状态。

排查“页面提示部分失败、任务中心显示全部完成”时，先读取任务详情 `details` 和 `result_json` 的结构化计数，再检查列表 DTO 的 `has_warning`，不要从绿色标签反推业务全部成功。

## Online MR Application 映射

阶段 5B-2A 的 `OnlineMrApplicationService` 是纯 Python LOCAL 启动边界。它通过 `LocalProcessAdapter` 提交既有 `online_mr_collection_start` Job，并把 `site_name`、`device`、`device_id` 和 owner 作为顶层任务摘要传入，避免 Task Center 从嵌套连接配置推断归属。创建任务前先在所属局点 `tasks.db` 写入可空 Session 映射；采集侧创建会话后发出 `online_mr_session_created`，应用层再幂等关联 Session。

Online MR 业务阶段使用 `OnlineMrPhase`，不会扩展七状态 Task 契约。启动连接失败时 Task 为 `FAILED`，已创建会话 metadata 同步为 `FAILED`；显式恢复核对可将没有活动 Task 宿主的旧会话标为 `ABORTED`，但不触发解析、打包或 raw 清理。

LOCAL 入口通过 Worker 内纯 Python `OnlineMrTrafficCoordinator` 管理 fping/iPerf；普通停止、显式时长到期和 SSH 异常都必须等 Traffic 与 SSH writer 收口后才写 metadata、发布 ZIP 并结束 Task。`stop_operation()` 使用协作取消；`force_stop_operation()` 先短暂协作等待，再调用有界进程树强停。`online_mr_task_sessions` schema v2 保存实际时长、停止原因、强停标记和错误摘要；Task/Session/Mapping 终态由同一应用服务幂等 reconcile，重复停止不得二次取消或重复生成 ZIP。

历史 `online_mr_agent_packages_sync`、`online_mr_agent_package_import` Job 已随独立 Agent 退役；当前 Job Center 不注册 Agent handler，历史任务只按兼容读取并保留原始记录。

## Task Center API

- `GET /api/tasks`：任务列表，可按七状态过滤；
- `GET /api/tasks/{id}`：任务详情；
- `GET /api/tasks/{id}/events`：结构化状态、进度和日志事件；
- `POST /api/tasks/{id}/cancel`：只对本地 Runtime-backed 任务写协作取消并进入 `STOPPING`；通用任务 API 不伪造已经退役的远端停止成功；
- `/ws/tasks`：初始快照与 Event Hub/SQLite 增量事件。

面向 Vue 全局任务中心的 `/api/job-center` 还提供受控历史管理：

- `POST /api/job-center/cleanup`：按 `completed / cancelled / expired / completed_and_expired / resolved_alerts / all_history` 预览或清理当前局点及已登记任务归属局点的 operational rows；`dry_run=true` 返回相同策略下的匹配、可删除和保护数量；该接口是显式操作，不是自动 retention scheduler；
- `POST /api/job-center/acknowledge`、`POST /api/job-center/tasks/{id}/acknowledge`：将失败或业务告警标记为已处理，停止顶部提醒但仍保留在历史列表；
- `POST /api/job-center/tasks/{id}/dismiss`：从任务中心移除单条终态记录；失败或告警必须先标记为已处理；
- `delete_artifacts=true` 固定拒绝。任务中心 GC 只删除安全任务的 task-owned snapshot/event/result rows，不删除长期 Log Center 日志、Ground/Online MR 事实、采集文件、raw、导出结果或 Artifact。

`tasks.db` schema v5 继续复用既有 `finished_time`，不建立重复的 `finished_at`，并为快照保留 `expires_at / acknowledged_at / dismissed_at / dismissed_by / dismiss_reason` 兼容字段。`expires_at` 不是本专项新增的自动删除授权；本专项不新增保留期计算、scheduler 或永久任务归档。默认任务列表只查询未 dismiss 的当前/近期 operational rows；显式移除和清理必须先 preview、重新校验终态与引用，再由 Repository 在事务内删除 task-owned rows，并写 tombstone 防止迟到事件复活。它不删除 Ground、Online MR、长期历史事实、Artifact 或 raw 文件。

清理策略在 SQLite `BEGIN IMMEDIATE` 事务内再次校验状态。`PENDING / STARTING / RUNNING / STOPPING` 永远不会更新或删除；未确认的 `FAILED` 或 `COMPLETED + WARNING/PARTIAL_SUCCESS` 不进入普通完成、过期或全部历史清理。清理后 Event Hub 发送 `tasks.dismissed`，确认后发送 `tasks.acknowledged`，Vue Store 按任务 ID 增量更新；这两类 UI 管理事件不写入 Worker 的五类执行事件流。

本地 Worker 由宿主进程持有。正常关闭宿主会走既有取消/清理；崩溃后重启会将失去 PID 宿主的活动快照核对为 `FAILED`。任务中心不得仅依据旧数据库状态显示伪 `RUNNING`。

Worker 内为只读映射恢复临时创建的 `TaskApplicationService` 必须关闭启动期孤儿回收；只有宿主进程可以核对并回收宿主所有的活动任务，避免子进程把仍存活的父任务误判为遗留任务。

### AC Mesh-Link 常驻轮询

`ac_mesh_link_resident_poll` 是地面无人值守专用的长期本地 Worker Task，owner 为
`ground_unattended_ac_mesh_link`。每个 `site_id + run_id + controller_id` 同时最多一个活动 Task；
Task 参数只保存局点、run、控制器标识、稳定 `poll_session_id`、轮询间隔和数据根等非敏感信息，凭据由
Worker 每次连接或重连时从受控设备库读取。

该类型使用 `task_mode=resident` 和 `progress_mode=indeterminate`。列表显示“常驻运行 · 已完成 N 次
轮询”，不渲染 0～100% 百分比；详情公开连接状态、间隔、轮询/成功/失败/重连次数、最近成功、下次
轮询、最近快照、心跳和脱敏异常。`BACKOFF/RECONNECTING` 不能显示为连接成功。

无人值守的正常停止通过控制文件请求 Worker 关闭 SSH 并返回，Task 终态为 `COMPLETED`，完成消息为
“无人值守运行结束，AC 常驻轮询已正常停止”；任务中心用户主动点击停止仍使用标准取消语义。协作停止
超时后 Application Service 才调用 `LocalProcessAdapter.force_stop_job()` 有界回收进程树。

Backend 崩溃后旧 Worker 不作为孤儿继续运行。启动时 Job Center 先把失去实际进程的旧活动 Task 按
现有 orphan reconciliation 收敛；若无人值守 run 仍有效，Supervisor 为该控制器创建新 Task，但延用
相同逻辑 `poll_session_id`。因此重启最多增加一条可解释的恢复 Task，不会按轮询周期新增历史记录。

### 地面无人值守 Syslog 生命周期 Job

`ground_syslog_delete` 只接收由 `GroundRawDataDeletionApplicationService` 生成并确认的删除计划。
Renderer 先请求 preview，显示原始记录、文件和 provenance 派生事件影响，再输入运行日期或局点名；确认
后 Application Service 写入 `PREVIEWED/PENDING` 审计并提交一个 Job，不能由页面逐行创建任务。

Worker 依次报告 `LOCKING_FILES / REWRITING_FILES / UPDATING_REGISTRY / VERIFYING / COMPLETED`。
生命周期服务只改写已完成 run 的受管 active Syslog，不触碰 Ping、深采或 READY ZIP。文件锁超时、
revision 冲突、路径/文件/归档状态异常和原子替换失败都进入 `FAILED`，审计记录稳定 failure code；
成功记录删除数量、派生事件数量和前后 revision。Job 参数不含物理任意路径、原始报文或凭据。

## 事件协议

每个事件至少包含：

```text
type, job_id, stage, current, total, message,
result, error, traceback, cancelled
```

进度：

```json
{"type":"progress","job_id":"a1","stage":"query","current":20,"total":100,"message":"正在查询","result":null,"error":"","traceback":"","cancelled":false}
```

`progress` 可选携带 JSON `details`，仅用于同一任务的可恢复计数，不增加新事件类型或第二套状态机。例如安全清理使用 `processed_files/deleted_files/failed_count/freed_bytes`；普通 handler 继续传字符串 `message`，现有消费者保持兼容。任务取消仍只产生一个 `cancelled` 终态，最后一条持久进度可用于恢复取消前的部分计数。

日志：

```json
{"type":"log","job_id":"a1","stage":"query","current":0,"total":0,"message":"已读取缓存","result":null,"error":"","traceback":"","cancelled":false,"level":"info"}
```

完成：

```json
{"type":"finished","job_id":"a1","stage":"","current":0,"total":0,"message":"后台任务完成","result":{"rows":[],"total":0},"error":"","traceback":"","cancelled":false}
```

`finished` 可选携带 `terminal_state=COMPLETED|FAILED|CANCELLED`。它只用于 Worker 已正常返回、仍需保留结构化 `result`，但业务结果应落成失败或取消终态的场景；未提供时仍按 `COMPLETED` 处理，不新增事件类型。

失败：

```json
{"type":"error","job_id":"a1","stage":"","current":0,"total":0,"message":"连接设备失败","result":null,"error":"连接设备失败","traceback":"...","cancelled":false}
```

取消：

```json
{"type":"cancelled","job_id":"a1","stage":"","current":0,"total":0,"message":"后台任务已取消","result":null,"error":"后台任务已取消","traceback":"","cancelled":true}
```

stdout 不得混入设备原始回显或普通 print；诊断内容写 stderr。

## 新增后台任务

1. 在对应领域 service 实现业务用例。
2. 在 `handlers/<domain>_jobs.py` 新增接收 `JobContext` 的 handler。
3. 将 `task_type` 加入该模块 `HANDLERS`，禁止改兼容 dispatcher。
4. 在循环、批量和阶段边界调用 `context.check_cancelled()` 与 `context.progress(...)`。
5. 返回 JSON 可序列化 dict。

需要保留统计结果但让任务终态不是 `COMPLETED` 的 handler，可在返回 dict 中加入 `terminal_state`；`JobRunner` 会提升到 `finished` 事件字段并从 `result` 中移除。

```python
def device_status_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    context.progress("connect", 0, 1, "正在连接设备")
    service = DeviceStatusService(context.paths)
    result = service.refresh(dict(context.params))
    return {"device": result}

HANDLERS["device_status_refresh"] = device_status_refresh
```

应用日志与安全维护复用 `system_maintenance_cleanup`：扫描只返回白名单候选，正式清理必须携带 1～365 天、非空且不重复的类别白名单和明确确认。自动模式固定只选择 `runtime_logs`，不自动清理缓存、临时文件或任何局点业务日志；同一数据根使用跨进程认领，成功后 24 小时内不重复提交，持续运行的 Backend 每 24 小时复查。Worker 按每条记录时间流式过滤当前日志，删除前重新扫描，并在每项后写带 `details` 的标准进度；取消保留未处理文件。CSV/TXT/XLSX 通过现有 Export Process 和公共 `WebArtifactStore` 最终化，Task DTO 与 Renderer 只获得安全显示名和 Artifact ID，不获得服务端物理路径。

## 从 Vue 提交普通任务

Vue 只向具名 FastAPI endpoint 提交白名单 DTO；Router 调用对应 Application Service 创建或复用 Job，并返回安全 task id/状态。页面通过 Task API 或 WebSocket 恢复状态，取消时调用 owner 的正式取消入口。页面不得自行创建进程、解析 JSONL 或在完成回调中做重查询/解析。

## 新增导出任务

1. 在 `services/export/export_handlers.py` 或专用导出 service 实现 handler。
2. UI 只传筛选、业务 ID、格式和明确确认；数据库路径、临时输出根与 Artifact 由 Application Service 解析。
3. 由导出进程读取数据、生成临时文件、完成后替换目标文件。
4. 通过同一 JSONL 协议回传进度和终态。

不得从 Renderer 当前表格遍历无上限行后塞进 Job。小型静态数据的 inline 例外必须符合现有导出 builder 限制。

## 取消任务

- 普通任务：调用 owner Application Service 的 `cancel` 入口。
- 导出任务：调用 Export Application Service 的专用取消入口，且必须确认受管 spec/进程仍存在。
- manager 写入 UTF-8 取消文件并请求进程退出；超时后 kill。
- handler 应在批次边界检查取消文件，返回 cancelled 终态。
- 失败/取消后 manager 清理 Job、cancel 和临时输出文件。

## 统一 Traffic Job

- 本地类型固定为 `traffic_local_iperf_server / traffic_local_iperf_client / traffic_local_fping`，handler 只调用 `LocalTrafficAdapter`；
- Controller 侧 `LocalProcessAdapter` 只负责 `Popen`、双管道读取、等待、Job Object 进程树回收和 terminate/kill，状态仍由既有 `TaskApplicationService/TaskRuntime` 管理；`shutdown(timeout_seconds)` 的 timeout 是取消派发、协作等待、terminate、kill 和最终状态收口共用的总预算，不再按阶段累加；取消持久化或磁盘写入变慢时不会阻塞宿主超过 deadline；`prepare/Popen/mark_running` 不持有状态锁，关闭与慢启动并发时会拒绝登记并立即回收新进程；Traffic 只订阅完成回调同步自身 Run 终态；
- Worker Job JSON、Task 快照和日志不得写入设备密码、Community 或临时凭据；确需向本地 Worker 传递时，只能通过带长度上限的一次性 stdin 敏感启动帧，消费后清零字节缓冲。敏感启动帧丢失时任务明确失败，不得从 Task 数据恢复或把凭据降级写入参数。
- Worker stdout 只返回低频进度、摘要和唯一终态；iPerf interval、RTT、丢包和原始区间直接写 `TrafficEventStore`/业务 Repository，不进入全局 Task Event 表；
- 历史 Agent Traffic 任务不再进入 Worker Process、轮询或状态同步；本地 Traffic 继续沿用宿主 PID 退出后标记 `FAILED` 的规则。旧 `sync_state` 仅为兼容字段，完整边界见 [统一流量测试架构](../traffic/README.md)。

## 在线 MR 长运行 Job

- `online_mr_collection_start` 是持续运行的本地 Worker Process 任务，而不是一次性查询；任务建立 SSH 会话后持续采集并把状态作为 JSONL progress 事件返回。
- 页面只提交可序列化配置。设备连接目标由 Worker 使用自己的 repository/数据库连接重建，页面不携带 Netmiko 会话对象。
- terminal monitor、隐藏 probe 模式和 ar5drv 命令序列集中在 `src/netconsole/services/online_mr/collection_commands.py`，原始设备回显只写 session 的 UTF-8 raw log。
- 用户停止由对应 owner Application Service 请求 TaskRuntime 写入协作取消。在线 MR 使用可配置的清理宽限期，让 handler 关闭采集循环、SSH 和文件句柄、更新会话状态并完成打包；超时再由 LocalProcessAdapter 强制回收进程树。
- 停止后的压缩包原子写入 session 的 `outputs` 目录；失败时删除临时包但保留完整 session/raw 目录。
- Vue 可通过受控游标轮询或 WebSocket 跟踪日志尾部，但不得在 Renderer 做大文件解析。手动和实时解析使用 `online_mr_parse` Job，分析报告使用 Export Process。
- LOCAL 执行端仍是本地 Worker Process；独立 Agent 执行器已退役，历史 Agent 任务只保留只读兼容，不再提供远程启动、停止或包导入。

## MESH 本地扫描与补录 Job

- `mesh_local_scan` 只在用户点击“扫描本地日志”后提交，参数仅包含当前局点和随机 `scan_id`；Worker 通过
  `PathResolver` 限定当前局点 MESH raw 根，递归检查 `.log`、`.log.gz`、`.zip`，并把结构化候选和统计写入
  有 TTL 的受管 manifest。Renderer 不接收服务器绝对路径。
- `mesh_local_scan_import` 只接收扫描 ID 和最多 200 条 `candidate_id + profile_id` 映射；Worker 重新校验候选仍在
  允许根内、文件大小/mtime/指纹未变化后，复用现有 MESH 导入服务逐项登记和解析。单项损坏或解析失败以业务
  结果汇总，不影响其他候选继续处理。
- 两个 Job 均在目录遍历、哈希和逐文件导入之间检查取消；普通页面进入只查询 catalog，不隐式启动扫描。
- 设备下载后的精确自动导入由独立 `file_management_mesh_import` Job 承担。下载终态与 MESH 导入业务状态分离，
  子任务失败不把已经校验并原子落盘的下载改成失败；父任务仅通过结构化外部事件展示 `pending/running/completed/
  duplicate/failed/repair_failed`。

## AC 资源刷新 Job

- `ac_fit_ap_resources_refresh` 保持原 task_type；`mode=load` 读取现有资源，`mode=collect` 通过 `AcService / AcResourceService` 执行设备采集，兼容旧调用方。
- 页面不再创建 `AcResourceCollectThread`。Worker 内加载 AC 设备、创建 repository，并调用已有 `collect_h3c_fit_ap_resources` 完成 AP 列表、状态、地址、Radio、BSSID 和 LLDP 采集解析。
- `ac_info_refresh`、`ac_fit_ap_detail_refresh` 与 `ac_fit_ap_resources_refresh(mode=collect)` 的成功终态只返回 AC、collect run、FIT-AP/未认证/BSSID/LLDP 计数、失败命令摘要、snapshot revision、`data_persisted`、`reload_required` 及页面所需的小型 collection 摘要，不携带完整 `resources`、LLDP、BSSID 或 raw。`ac_fit_ap_resources_refresh(mode=load)` 也只返回 AC、summary、资源数量和 `loaded`，页面通过正常分页 GET 读取 SQLite。
- `ac_overview_refresh`、`ac_trackside_business_refresh` 和 `ac_ap_extensions_refresh` 的本地重建终态只返回行数、总览统计和有界 AP Identity 聚合，不返回完整总览、离线台账、轨旁业务行、扩展行或逐项 Identity 明细。
- `source=auto` 只选择已验证的数据策略。当前 H3C AP 资源由 CLI 信息最完整，因此默认继续使用 CLI；不得因架构迁移强制改成 SNMP。
- AC Domain 只接受现有 H3C CLI 采集；`source=snmp` 必须明确拒绝，不能借设备管理 SNMP v1/v2c 基础识别恢复 AC SNMP 采集。
- CLI 原始回显、命令 JSONL、collect run、parser 和 repository 写入规则保持原状。命令失败转换为 Job error，用户取消转换为唯一 cancelled 终态。
- AP 统一模型和轨旁业务不属于本阶段，继续使用现有专用服务。

## AC 光衰刷新 Job

- `ac_fit_ap_optical_refresh` 保持原 task_type；`mode=load` 读取并关联现有光衰，`mode=collect` 在 Worker 内调用 `AcOpticalService`。`refresh_scope=all/single` 分别承载全量和单 AP 刷新，不增加平行 task_type。
- 页面不再创建 `FitApOpticalCollectThread`，只提交 device/AP 标识、并发、来源和取消宽限期，并在 finished/failed/cancelled 后恢复按钮。未显式传入并发时默认使用共享 FIT-AP 光衰并发 64；旧设置或旧调用传入 1000/200 时，Worker 仍按目标 AP 数、用户请求值和当前平台安全上限裁剪实际 worker 数。
- `AcOpticalService` 继续调用既有 `collect_h3c_fit_ap_optical`；AP 控制台启用、Telnet 命令、解析、重试、历史合并、raw log 和 repository 写入语义均不改变。
- `mode=collect` 成功终态只返回成功/失败数量、collect run、并发裁剪、轮次、`data_persisted`、`reload_required` 和 AP Identity 聚合，不携带完整 FIT-AP 资源、光衰行或逐项 Identity 明细；页面在终态后通过正常查询重新读取 SQLite。`mode=load` 同样只返回 AC、summary、资源/光衰行数量、有界 Identity 聚合和 `loaded`。
- 单 AP 完成事件的 `elapsed_ms` 从线程实际开始执行时计算，不包含等待线程池槽位的排队时间；Windows 平台安全并发上限仍为 64，不通过虚增并发或缩短设备命令超时掩盖现场耗时。
- AP 在线/离线关联和交换机侧光模块状态在 Domain 层合并。交换机侧无光不直接改写在线 AP 的 AP 侧异常；AP 离线仍按现有状态映射为历史光衰展示。
- 采集取消转换为唯一 cancelled 终态；全部失败转换为结构化 error；部分失败以 finished 返回 `partial_success/failed_aps`，便于 UI 保留现有结果并提示。
- `ac_fit_ap_optical_refresh` 与轨旁 `trackside_ap_optical_update` 对同一 `site_id + ac_device_uuid + fit_ap_optical` 写入 `resource_keys`，`TaskApplicationService` 通过所属局点 `tasks.db` 的 `BEGIN IMMEDIATE` 原子检查和保存阻止同一 AC 重复光衰任务；任务进入 completed/failed/cancelled 或重启 orphan reconcile 后即释放占用，不使用永久文件锁。
- 轨旁 `trackside_ap_optical_update` 的业务结果 `status` 使用 `SUCCESS / PARTIAL_SUCCESS / FAILED / NO_TARGET / CANCELLED`；其中 `FAILED/CANCELLED` 通过 `finished.terminal_state` 映射为 Task 终态，仍保留 `success_count/failed_count/target_count` 等统计。
- 轨旁业务结果与 Task 调度终态分层：Worker 正常结束时 `SUCCESS / PARTIAL_SUCCESS / NO_TARGET` 的 Task 均可为 `COMPLETED`，任务详情单独展示业务结果。原始 `skipped_count` 仅用于审计；`actionable_skipped_count` 统计连接信息不完整、无设备连接、厂商不支持、FIT-AP 资源失败、取消等导致计划目标未执行的记录，`ignored_skipped_count` 统计 `no_station_switches` 等不适用或可选分支记录。只有真实失败或可处理跳过会把有成功结果的任务判为 `PARTIAL_SUCCESS`；仅有忽略项不降级 `SUCCESS`。
- `trackside_ap_optical_update` 的完成结果保留 `skipped` 明细及 `skipped_reason_counts`，统一任务详情 API 只白名单暴露业务状态、成功/失败/未执行/忽略数量和原因统计，不向 Renderer 透传包含目标地址的原始跳过明细。
- 光衰采集结果的 `collection` 会返回 `requested_concurrency`、`effective_concurrency`、`platform_concurrency_limit` 和 `round_summaries`，用于诊断旧并发配置是否被裁剪以及重试轮次是否下降。
- FIT-AP/AP 侧光衰采集会通过同一 `progress.details` 携带单 AP 结构化事件，不新增事件类型。轨旁 `trackside_ap_optical_update` 和 AC `ac_fit_ap_optical_refresh` 均可收到 `plan_ready / ap_started / ap_completed / ap_retry_started`，字段包含 `phase/event/round/index/total/completed/ap_uuid/ap_name/ap_mac/ap_ip/station/status/reason_code/error_message/rx_power/tx_power/elapsed_ms/success_count/failed_count/effective_concurrency`。任务窗口只展示阶段、当前 AP、单 AP 结果、重试、摘要和必要失败原因；原始 CLI 回显继续写入采集 raw log，不灌入任务中心日志。
- 轨旁光衰更新的总体进度由交换机分支、FIT-AP 分支和最终保存/聚合步骤共同聚合；FIT-AP 目标数未确认前不能只按交换机数报满，运行态快照带 `prevent_running_100` 时最多显示 99%，只有任务终态事件才显示 100%。
- 本阶段不修改数据库 schema、AP 统一模型、轨旁 AP 业务或 MR/Mesh；旧 MIB/SNMP Collection 已在后续 E6A 阶段删除。

## AC 命令动作 Job

- `ac_command_action_execute` 统一承载现有 AC 命令动作，动作由 `action` 参数区分，不为固化 AP、远程登入、保存等动作增加细碎 task_type。
- 页面保留危险动作确认弹窗，并提交 device/action/command_sequence/confirm_required 等可序列化参数；页面不再创建 `AcCommandActionThread` 或直接执行 CLI。
- 页面关闭或切换 AC 功能页时请求取消当前命令动作 Job，终态统一恢复按钮，避免遗留命令进程或把取消误报为失败。
- `AcCommandService` 复用 `H3cAcCommandProfile` 和 `run_h3c_ac_action`。固化新上线 AP 保留 `system-view → wlan auto-ap persistent all → save force → return → quit`；开启 AP 远程登入保留 `screen-length disable → system-view → probe → wlan ap-execute all exec-console enable → return → quit`。
- 原有命令白名单、逐命令超时、提示符/命令回显处理、尾部 read-timeout 特殊成功判定、连接清理、raw log 和 commands JSONL 均保持不变。
- `custom_sequence` 只接受与已验证动作完全一致的命令序列，禁止借统一任务开放任意配置命令。
- 连接、认证、超时、设备命令和保存错误由 Domain 返回结构化错误；handler 转换为标准 error 终态，用户取消转换为唯一 cancelled 终态。
- Worker stdout 只输出 UTF-8 JSONL。设备普通输出即使被旧执行器 print，也会被 background worker 重定向到诊断通道；结构化 command result 可作为 JSON 字段返回。
- 本阶段不迁移 AP 统一模型、轨旁业务、光衰规则、MR/Mesh、Online MR 或 Agent；旧 MIB/SNMP 平台已在后续 E6A 阶段删除。

## 避免 UI 卡死

- UI 不直接等待进程，不调用 `subprocess.wait()`。
- LocalProcessAdapter 对 stdout/stderr 做可用字节增量读取，不等待缓冲区填满或进程退出。
- 大表结果分页或写入结果文件，避免通过 signal 传输超大对象。
- progress slot 只更新控件，不执行查询、解析、导出或逐行昂贵布局刷新。

## Frozen / PyInstaller / Nuitka

- 开发模式普通 worker：`python -m netconsole.background_worker --job <job.json>`。
- 开发模式导出 worker：`python -m netconsole.export_worker --job <job.json>`。
- frozen 普通 worker：`NetConsole.exe --background-worker --job <job.json>`。
- frozen 导出 worker：`NetConsole.exe --export-worker --job <job.json>`。
- `main.py` 必须在加载 UI 前处理 worker 参数。
- manager 在开发模式补充项目代码根到 PYTHONPATH；冻结模式使用应用根。

## 临时文件与取消文件

- Job JSON 和 cancel 文件位于 `.local/runtime/cache/background_jobs` 或 `.local/runtime/cache/export_jobs`。
- 导出先写目标旁的 `.tmp` 文件。
- 成功后使用原子替换；异常、取消、启动失败和进程退出均执行清理。
- 占用错误保留“关闭 WPS/Excel 后重试”的用户提示。

## 永久任务接入核对

1. 标记业务操作的输入、进度、结果、错误、取消和恢复语义。
2. 将重逻辑放入 Application/Domain Service 或 Export handler。
3. 用 Job/ExportJob 表达最小可序列化输入。
4. 复用统一 Service/Runtime/Adapter，不在页面创建进程或解析 JSONL。
5. 回归成功、失败、取消、窗口关闭、应用退出和冻结模式。

完成不能只以“已注册 task type”为依据。还需确认生产页面已接线、owner capability 正确、取消/失败/恢复/冻结态经过验证，且不存在第二套状态源。当前状态以 Feature/Navigation Registry、生产代码、测试和[正式包功能矩阵](../release/PACKAGED_FEATURE_MATRIX.md)为准；[冻结迁移矩阵](../archive/migrations/qt-to-electron/MIGRATION_MATRIX.md)只用于历史追溯。

## 禁止事项

- Worker/handler 不得操作 DOM/Electron 对象或持有页面对象。
- Job params 不得传 SQLite connection、Repository/Client 实例、Renderer/Electron 对象或不可 JSON 序列化对象。
- 子进程协议 stdout 不得混入普通 print、设备回显或第三方库输出；诊断统一进入 stderr/日志。
- 不得绕开 `.cancel` 和 manager 生命周期另造取消语义，也不得同时发出 finished/failed/cancelled 多个终态。
- 不得在 Renderer 执行大型 Excel/CSV/PDF/图片导出；正式文件导出统一走 Export Process。
