# MR/Mesh 日志分析规则

## 1. 适用范围

本文描述 MR 原始 MESH 日志的导入、解析、链路区段、切换/乒乓、质量规则、页面和 Excel 报表。原始日志是事实来源；目录库、单文件 parsed SQLite、缓存、图表和报表都是可重建产物。

解析兼容性以实际行格式为准，不按“Comware V5/V7/V9”名称做无条件保证。没有 Peer Name 时仍可依据合法 Peer MAC 解析；名称、物理 AP 或站点归属无法解析时必须保留空值/未解析状态，不能猜测。

### V2 单文件离线预览

正式 V2 的「MR 原始 MESH 日志预览」只读取用户当次选择的单个 LOG、TXT 或 GZIP 文件。桌面后端按块计算完整原始字节和解压内容的 SHA-256。解压内容摘要与现有 MESH 指纹一致，去掉文件开头的 UTF-8 BOM。可提供已知原始摘要进行比对，摘要不匹配、损坏的 GZIP、超限或中断均不返回预览。

文件及解压后内容各限 100 MiB。初次显示前 64 KiB 的完整行，末尾被字节上限截断的采样块只显示原文。初次预览为空观测时，后半段仍可能有观测。用户可点击「查找后续观测」，按前一结果的原始 SHA-256 核对同一文件，再从被截断的真实时钟或下一行开始流式查找。页面显示找到的首个不超过 64 KiB 的完整有效采样块，最多展示 100 条观测。超长采样块会跳过，查到文件末尾仍无完整观测时单独提示。

块边界使用下一条不同的原文采样时钟头或文件末尾。相邻的相同 Radio、采样时钟和采样标识归为同一采样块。异常时钟不沿用上一段时钟，展示时间仍使用日志原时钟，时区未知。每次请求流式复核全文件双摘要，不缓存整份文件。入口复用既有活动链规则，仅展示当前已检查采样块内的主链切换、无主链和多主链事件；结果受预览范围限制，不代表完整文件结论。此入口不重新启用 V1 分析路由，不读旧目录库，也不创建归档、任务、Facts 或 History。

预览和续查分别显示本次实际检查的完整采样时间块数，以及超限跳过的块数。完整时间块只说明时钟有效且块边界已读到，块内可以没有可用记录。链路观测沿用下方的 LinkCnt 事实规则；主链 LinkCnt=0 导致整个快照被排除，其他零值槽位单列，均保留在源文件原文。续查略过的零值快照也计入本次检查摘要，到文件末尾时保留上一段原文。未检查完整时间块、完成检查但无可用记录、发现零值槽位会分别提示，不能据此判断设备离线或发生断链。

预览页按局点保存最近一次成功预览的续查位置和源文件摘要，有效期七天。正式 V2 通过当前受信窗口的 IPC 将续查记录写入 Electron 用户目录中的局点偏好文件，重新打开同一局点时可跨临时分区、后端端口和启动会话读取。重新选择日志并点击「从上次位置继续查找」，当前后端仍复核整个文件的原始摘要，页面核对解压摘要一致后才显示结果。记录包含版本、有效期、摘要、大小、格式和位置。确认到达该文件末尾后清除记录。只读副本的续查记录限当前窗口。

## 2. 导入与存储

### 2.1 统一入口与本地扫描

手工文件、设备下载完成文件、本地扫描和无人值守采集最终都调用同一 `register_mesh_source()` /
`enqueue_mesh_import()` 语义，解析器、去重、错误和 catalog 发布规则保持一致。来源元数据至少保留
`source_type`（`manual_upload`、`device_download`、`local_scan`、`unattended_collection`）、原始路径、
文件名、大小、`sha256`、修改时间、设备/列车/MR/角色、导入状态、解析任务 ID 和错误信息。

“扫描本地日志”只允许用户显式触发，范围限定为当前局点
`<data_root>/sites/<site>/files/rail_transit/mr_raw_mesh/` 下各 MR 的 `raw/` 子目录，递归识别 `.log`、
`.log.gz` 和 `.zip`，跳过 `.part`、`.tmp`、符号链接及正在写入的文件。扫描 manifest 保存 `path`、大小、
`mtime_ns` 与 `sha256`，只有大小或修改时间变化时才重新计算指纹；扫描不会在页面进入时全量执行。
内容指纹优先于文件名判断重复，重命名文件或根目录/年份子目录中的同一正文不会生成第二个来源。无法从
设备任务、父目录（例如 `列车07-MR-CT`）或文件名识别列车/MR/角色时，候选进入待补充信息状态，不直接拒绝。

- 原始文件归档到当前数据根的局点 MESH MR `raw/` 目录，重名使用防冲突归档名；路径由 `PathResolver` 解析，不写死仓库或历史 `.local` 位置。
- `catalog.sqlite` 和目录型 `mesh.sqlite` 管理文件目录与入口；明细数据可能在 `source_files.parsed_db_path` 指向的单文件 parsed SQLite。`catalog.sqlite` 中的 `mesh_session_index`、`mesh_source_fingerprints` 和 `mesh_catalog_index_state` 是可重建的中央查询目录：会话摘要、筛选和分页只查询中央目录，不得在 HTTP 请求中遍历 Profile 或打开单文件 parsed SQLite。旧数据先从各 Profile 的 `source_files` 后台发现并发布基础行，再逐来源低优先级补齐明细统计；页面必须展示 `pending/discovering/enriching/ready/failed` 状态，回填失败时继续显示最近一次可用目录。
- `raw/` 永不因解析失败而删除；`parsed/` 和 `outputs/` 可重建。
- 解析保留源文件、源行号和必要原始证据，便于从报表回溯。
- 当前派生库 schema 为 `meshlog_compact_v3_tagged_samples`，当前 parser 语义版本为 `meshlog_parser_v1`，中央 catalog schema 为 `mesh_catalog_v3_source_lifecycle`。历史版本曾把 schema 字符串写入 `parser_version`；该值只作为兼容别名读取，不能据此提示新来源升级。新导入必须直接写入当前 schema、parser 和 Identity revision。同一毫秒内日志携带的 `(2)`、`(4)` 等 `timestamp_tag` 属于采样身份的一部分，解析、唯一键、链路分组、质量分析和报告不得把它们合并。
- 正式启动和查询不兼容旧派生 schema，也不自动移动、删除或清空用户数据。检测到旧版或损坏的 `mesh.sqlite` 时，统一入口会登记等待操作并由当前局点唯一的 `mesh_derived_data_repair` Job 自动维护；设备下载完成后的精确导入只修复该设备对应的 Profile，本地扫描/ZIP/手工导入只合并当前等待请求中明确映射的 Profile，不遍历局点内全部 Profile。维护服务按 `SCHEMA_MIGRATION`、`EMPTY_DATABASE_RECREATE`、`PARTIAL_SOURCE_REBUILD` 区分模式；当前 compact v3 解析结果没有可证明安全的跨版本迁移规则时，空库场景创建空派生库，历史来源场景只重建旧库中真实登记且仍有 raw 的来源，未登记的 raw 文件只能由当前导入请求或用户显式扫描进入，缺失 raw 的来源保留元数据并记录警告。
- MESH 派生库已作为第一类 Adapter 接入共用 `DatabaseUpgradeCoordinator`。升级先完成 Profile 级维护锁、WAL checkpoint 和统一备份中心的大小/SHA-256/SQLite 完整性校验，再在独立 `mesh.sqlite.new.<operation-id>` 和 `parsed.new.<operation-id>` 中重建；影子校验通过后才原子切换并执行 smoke test。切换任一阶段失败时恢复 rollback 或已验证备份，失败新库/parsed 保留在对应 `backup_id` 目录诊断。成功后的旧库、旧 parsed、manifest、validation 和 migration log 位于 `<data_root>/backups/database_upgrade/`，默认永久保留，只能通过 GUI 显式验证、恢复或删除。
- 历史 `mesh.sqlite.legacy_* / schema_archive_* / rollback_*` 只由“数据库升级与备份”中的显式整理任务处理。整理任务与 MESH 导入互斥，按内容 SHA-256 区分有效、重复、0 KB、损坏和不可读文件；所有类别均进入受控备份中心，0 KB/损坏文件进入 `_invalid/`，不自动删除。`scripts/maintenance/rebuild_mesh_parsed_data.py` 仅保留为开发/运维包装层，普通用户流程不会显示或执行 Python 命令。
- 设备文件下载链路不得为归档原始 `meshlog` 而初始化派生 SQLite；旧 schema 只能影响后续导入/查询状态，不能阻止 raw 文件落盘。
- 正式资产来源是当前局点基础资料/设备管理中的车载 MR。打开导入时由显式 ApplicationService POST 按 `linked_device_id → device_uuid → 规范化名称` 幂等准备内部 Profile；设备改名只更新显示名，稳定 `safe_folder_name` 和已有数据目录不变，普通 GET 不隐式写库。
- 导入弹窗首次打开只请求轻量 `GET /api/rail-transit/mesh-analysis/import-context`，一次返回当前 Profile 与不拼接运行态的车载 MR 身份；不得因此启动全量同步。`POST /api/rail-transit/mesh-analysis/import-context/prepare` 只用于用户显式重新准备，且仅写入新增或身份确有变化的 Profile；全局异常必须记录完整 Backend 堆栈，并返回 `MESH_IMPORT_CONTEXT_PREPARE_FAILED`/`MESH_IMPORT_CONTEXT_SERVICE_UNAVAILABLE` 结构化 JSON。单条基础资料 MR 同步失败只计入 `skipped_count`/`warnings`，不得清空已有 Profile 或使 Backend 连接中断；重复 prepare 的 `created_count` 必须为 0。
- ZIP、单个/多个 LOG/GZ 和文件夹统一为“安全预览 → 自动确认唯一列车号/CT-CW/正式 MR 映射 → `mesh_bundle_import` Job → 隔离 Profile/SQLite 导入 → 路径复验 → 原子目录提交 → 成功 manifest”。非 ZIP 上传只在运行时缓存以 `ZIP_STORED` 封装成员边界，不做 DEFLATE 压缩；一次 Multipart 中允许多份同名 `meshlog.log`，每份使用唯一 `__uploads__/序号/文件名` 作为临时传输成员，并在 manifest 中单独保留原始名称/相对路径。临时传输路径不得进入正式归档名、来源文件名或普通 UI。用户 ZIP 自身仍拒绝重复成员路径。Preview 使用有 TTL/总容量限制的随机 ID，Renderer 不接收绝对路径；检查成员数、单文件/总解压量、压缩比、加密、符号链接、路径穿越和扩展名。每个成员的正文指纹只查询一次中央 `mesh_source_fingerprints`，预览不得为补历史指纹而读取既有 raw；未匹配 36 个候选时不得为每个候选预先扫描归档名。整批成功前不得发布成功 manifest，失败或取消恢复原 Profile/catalog。
- 导入 UI 选择文件后立即显示逐文件占位、阶段和取消入口；默认支持“一次选择车载 MR”批量派生列车号、CT/CW 和内部 Profile，并只做一次整批确认。逐文件修正保留在高级区，不要求对每行重复输入和勾选。
- 同一预览批次的业务成员统一使用批次内唯一且可复验的 `member_id`；Vue key、人工映射、批次重复关系、提交 payload、worker 解压定位和来源 provenance 都不得以 `original_name`、`safe_name` 或 `stored_filename` 代替。弹窗内直接显示结构化预览错误并允许保留已选文件重新预览，迟到请求按 generation 丢弃。
- `source_files` 保存 `raw_relative_path`、`parsed_relative_path`、bundle/archive SHA 与成员 ID/SHA。读取优先使用当前 MR 相对路径，其次安全文件名、SHA、bundle 归档，最后才读旧绝对路径。当前来源重建走 `mesh_source_rebuild`，只恢复/替换一个 detail SQLite；局点级维护只依赖真实 `source_files` 和本次冻结的待导入候选，不从全部 Mesh Profile 推导“应该存在”的 raw 列表。修复成功后自动恢复手工导入、ZIP 导入、本地扫描和设备下载导入；修复失败保留等待状态并可重试。
- 当前来源的 detail SQLite 健康且 schema 可用时，**AP Identity 重映射维护**才允许执行 identity-only remap：按 distinct Peer MAC 查询当前 AP Identity 索引，在单事务中原子替换 mapping/cache 和链路身份投影，只更新 AP 名称、物理 AP MAC、Radio、站点、区间、来源、状态与原因。原始 Peer MAC、时间戳、RSSI、Busy、ACTIVE/STANDBY、链路状态、样本和事件保持不变；失败回滚旧身份结果。用户显式点击“重新解析当前日志”时，无论 detail SQLite 是否健康，都必须从受保护 raw 重新解析、重建派生事实并原子替换当前来源 detail SQLite，不能复用旧 RSSI、gap、切换或统计结果。事务提交前可响应取消并完整回滚；提交/checkpoint 后才到达的取消请求不能把已提交结果覆盖成 cancelled，Job 以成功终态收口。
- 页面打开来源只读取上述版本和 revision，不自动提交任务。`identity_projection_refresh` 使用 `force_reparse=false`，`parser_rebuild` 使用 `force_reparse=true`；二者都通过单一 typed maintenance API 和 Job Center 显式提交。身份 remap 的记录数守恒以写入 detail SQLite 后的去重链路数为准，不能用 parser 原始列表长度与 `INSERT OR IGNORE` 后的记录数比较。
- API 来源摘要明确区分三个标识：`source_file_id` 是索引库 `source_files.id` 数字值，用于分析查询、重建和导出；`source_action_id` 是受控 raw tail/来源操作的安全 ID，可以是哈希值；`bundle_member_id` 仅用于 ZIP manifest 成员恢复。旧 `source_id` 仅作为等同 `source_action_id` 的兼容别名，新客户端不得将其转换为导出 ID。
- 同一 ZIP SHA 默认幂等。真实 12 文件包已在系统临时数据根验证：6 列车/12 MR、353,035 条解析记录、0 个解析问题；最终 353,033 条链路中 ACTIVE 129,524、STANDBY 223,509。重复导入同一 SHA 返回 12 个 duplicate，不重复写入；manifest 不含临时根/staging 路径，退出后无 staging/backup 残留。该结果证明当前样本闭环，不等同于所有 H3C 版本现场兼容。
- 新导入的通用 `meshlog.log`、`meshlog.txt` 及 `.gz` 复合扩展名按正文首个有效时间戳归档为 `YYYY_MM_DD_<daily_sequence>meshlog.<ext>`；序号作用域是当前局点 + MESH Profile + 日志日期，按目录中最大有效序号递增，跨日期从 1 开始。无有效首时间戳使用 `unknown_date_<sequence>meshlog.<ext>` 并保留 `timestamp_not_found` 告警；已经规范命名或已有业务名称的历史文件不静默重命名。
- 预览会在已有目录序号基础上为同一批次、同一 Profile 和日期的不同正文临时保留连续预计序号；批次内重复正文不占第二个预计序号。正式提交仍在局点导入锁内重新检查正文 hash 并按实际目录原子确认最终序号，因此并发导入时预计名称可以顺延。
- `source_files` 同时保存 `original_filename`、`stored_filename`、`raw_sha256`、解压正文 `content_sha256`、首尾日志时间、`log_date`、`daily_sequence` 和重命名状态。普通文件 raw/content hash 相同；GZ/ZIP 成员的 content hash 来自解压正文，明确 UTF-8 BOM 只在正文 hash 中移除，禁止排序、去空格或修改大小写。
- 同一 Profile 的正文 hash 是强重复键：重复导入返回已有 source/session/归档名，不增加序号、不复制 raw、不重新解析或生成新分析结果。批次内相同正文只保留一个待导入成员；相同正文映射到其他 Profile 默认阻断并要求检查 MR 映射。预览只提供建议归档名，正式提交在局点导入锁内再次检查 hash 和序号。
- 2026-07-20 使用同一真实包复验统一入口与来源恢复：12/12 自动匹配，raw/parsed 各 12 份；移走一个 raw 后从 bundle 恢复并重解析 39,160 条，SHA 一致。宁波地铁 1 号线既有 06/34 四个 missing 来源使用现存 raw 原位修复为 ready，合计解析 189,468 条；未移动或删除 raw，也未重建同 MR 其他来源。
- 来源列表、批量操作和当前详情提供显式来源删除。单来源使用 `mesh_analysis_source_delete`，多来源必须合并为一个 `mesh_analysis_sources_delete` Job 并在 Worker 内顺序处理；不能由 Renderer `Promise.all` 并发创建 N 个任务。两者均支持仅删除 parsed/detail、mapping/cache 与可选关联报告并保留归档 raw，后续走显式重建；或删除当前数据根内归档 raw、全部派生结果、指纹和关联报告，使同一外部文件可以重新导入。删除前必须二次确认，活动导入/解析/重建/报告/同源删除任务会由 `mesh_catalog:<site>`、`mesh_profile:<site>:<profile>` 和 `mesh_source:<session>` 资源键阻断。
- 来源删除只处理当前局点、当前 Profile 允许根内的归档副本、parsed SQLite 及 `-wal/-shm`、受管报告和 manifest；永不读取或删除用户最初选择的外部源文件。文件先移动到同 Profile `.quarantine`，索引更新失败时恢复来源元数据、中央目录和文件；提交后清理隔离目录，重复删除返回 `already_deleted`。删除测试只能使用显式测试数据根。
- Profile 根、raw、parsed、报告或整个受管目录已被人工删除时，删除与重新导入都必须幂等。导入 preflight 把失配持久化为 `BROKEN_SOURCE`，重导同正文恢复同一 session；目录创建统一使用受管 Storage/PathResolver 且 `parents=True, exist_ok=True`。当前数据模型仍是“一条 source 即一条 analysis session”，因此本轮只开放安全恢复/覆盖；在独立 analysis-run 模型落地前，不伪造“同一内容创建新分析记录”。

## 3. 解析模型

解析器按时间和 Radio 识别 ACTIVE/STANDBY/DOWN 等链路记录，规范化 MAC、RSSI、Tx/Rx Busy、链路计数、建立时间和持续时间。缺失指标写空值/N/A；RSSI 最小值、分位数或抖动只从真实有效样本计算，禁止用 0 或默认值补齐。

`LinkCnt` 是链路事实的前置条件。解析器先以 `source_file + Radio + sample_time + timestamp_tag`（存在时）组装采样快照：快照中只要出现 `ACTIVE` 且 `LinkCnt=0`，整组主备记录即为不可信采样并一起忽略；它不产生 `NO_ACTIVE`、RSSI gap、零 RSSI、角色切换中断或任何统计/图表/报告事实。若 ACTIVE 有效而某条 STANDBY 为 `LinkCnt=0`，则只丢弃该备用占位行并保留同快照其余正数链路。`LinkCnt=0` 即使原行仍带有 Peer、AP 名称、角色、建链时长或 `RSSI=0/0`，也只保留在不可变 raw 文件和 INFO diagnostic 中。所有 `LinkCnt>=1` 都是有效链路事实，必须保留原始数值：`1` 是普通直接链路；`2` 以非故障的 `△ 三角链路` 拓扑标记展示，正常参与 RSSI、主备、切换和统计；`>2` 同样保留并参与业务事实，同时记录 diagnostic warning 供协议确认，不自动推断故障或因果关系。缺失、无法解析或负数值记录 warning 后拒绝。所有 RSSI `0` 的展示和统计规则只适用于已通过正数 `LinkCnt` 校验的有效链路记录，不能据 `RSSI=0` 反推记录有效性。该规则改变解析事实，已有来源必须通过“重新解析当前日志”从 raw 重建派生结果。

解析诊断按 `INFO`、`WARNING`、`ERROR` 分别持久化并在来源摘要中分别计数。`INFO` 只记录正常过滤、协议诊断或排查证据：不计入用户可见“告警”、不将来源完整性降为 `partial`、不进入异常摘要或正式报告。`WARNING` 与 `ERROR` 才是可操作告警，来源列表使用 `actionable_warning_count = warning_count + error_count`。当 `ACTIVE LinkCnt=0` 导致整帧拒绝时，来源级诊断只保留一条快照 INFO；同一快照中已拒绝的单行 `LinkCnt=0` 不再重复持久化为来源级 issue。历史来源没有 severity 计数时，目录暂将旧 `issue_count` 作为保守兼容告警；重新解析后升级到上述口径。

## 3.1 双来源 AP 覆盖核查

“AP 覆盖核查”从当前局点选择恰好两个已解析 MESH 来源；不限定 CT/CW 组合。它只读取两个 `parsed/*.mesh.sqlite` 的 `mesh_links` 聚合结果，不重新解压或解析 raw 日志。观测集合使用 `LinkCnt>0` 的 `ACTIVE` 与 `STANDBY` 链路；`LinkCnt=2` 正常计入，并另计三角链路次数。已 remap 的 `canonical_ap_mac`（兼容 `peer_ap_mac`）是观测物理 AP 的唯一主键，直接复用其持久化 AP 名称、站点和区间，禁止降级回 Peer Radio MAC 再解析一次，也禁止按 AP 名称去重。仅历史 parsed 库缺少两个物理 MAC 投影时，才以 Peer Radio MAC 走只读 `ApIdentityQueryService` fallback；索引不是 `ready` 时核查直接失败，提示刷新 AP Identity，不把基础设施不可用统计为“资料未匹配”。每个局点独立 `devices.db` 内的 Identity scope 固定为 `current`，与 MESH remap 共用该契约，不允许用真实局点 ID 再查一次或双 scope 回退。结果返回两来源与全集的 Peer Radio/物理 AP 去重数、持久化命中和 fallback 诊断；只有 fallback 后仍无唯一物理 AP 的观测才单列为“资料未匹配”。

期望集合来自当前局点 FIT-AP 资源。先依据轨旁 AP 基础资料的 `participates_in_mainline` 和 `location_class` 排除非正线；缺少结构化资料时才按“车辆段、停车场、出入段线、出段线、入段线”名称关键词兼容排除，并在结果记录 `exclude_reason`。结果明确区分“已连接、未连接、资料未匹配、已排除”；“未连接”仅表示两个所选来源中未观测到，绝不等同 AP 故障。默认范围是已观测站点/区间对应的正线 AP；若无法形成范围则回退全正线，并同时返回全正线总数。每一行保留来源 A/B 是否出现、ACTIVE/STANDBY、`LinkCnt=2` 次数及首末时间。

Peer 身份解析严格分离观测与物理身份：原始文本、规范化 Peer Radio
MAC、Radio、链路角色、source file、raw line/offset 始终保留；物理 AP
名称、基础 MAC、站点、区间和里程只来自精确 Radio/BSSID/BBSSID 或完整
H3C R1/R2 alias。36/40 位前缀、AP 名称和位置不参与匹配；没有精确
证据时返回 `unresolved` 并将解析身份字段留空。H3C alias 只能由明确
H3C、合法且末位为 `0` 的物理 AP MAC 预先生成；末位为 `F` 的 Radio
观测不得再次衍生。一个完整 alias 指向多个物理实体时返回
`ambiguous`，不得按名称、站点或相似 MAC 消歧。

MR 端位资料与运行结论必须分离：`MR-CT` 固定为 `CT / 1车厢端`，`MR-CW` 固定为 `CW / 6车厢端`，二者都不是固定“车头/车尾”。行程分析接入后，当前运行角色只能由“实际运行方向 + `increasing_direction_leading_end` + `physical_end`”得到 `leading_end / trailing_end / turnback_transition / unknown`；RSSI 不得用于静默交换 CT/CW。届时切换信号模型使用 `LEADING_END_FAST_DROP`（行驶头端型快速衰减）和 `TRAILING_END_SMOOTH_CROSSOVER`（行驶尾端型平滑交叉）等代码，这些模型用于一致性验证而不是覆盖基础资料结论。

相邻同一物理 AP 的双 Radio 可按参数合并。默认参数：

| 参数 | 默认值 |
| --- | --- |
| 链路分析基准时间 `link_time_window` | 4000 ms |
| 切换阈值 `link_switch_threshold` | 10 RSSI |
| 维持链路阈值 `link_hold_rssi` | 22 RSSI |
| 发现链路阈值 `link_establish_threshold` | 4 RSSI |
| 建链信号阈值 | 26 RSSI（22 + 4） |
| 切换稳定时间阈值 | 与 `link_time_window` 相同，4000 ms |
| 短区段容差 | 500 ms（仅保留兼容记录，不参与正常/短时切换分类） |
| 乒乓临界容差 | 500 ms |
| 乒乓返回窗口 | 500 ms |
| 同物理 AP 双 Radio 合并 | 是 |
| 边界区段纳入异常 | 否 |
| PIS 返回窗口下限 | 10000 ms |
| 其他业务返回窗口下限 | 8000 ms |

返回窗口若未显式配置，取业务下限与 `3 × (link_time_window + 乒乓容差)` 的较大值。`link_time_window` 是正常切换/短时建链唯一稳定阈值，不再从中扣减短区段容差。

区段持续时间根据首末样本并结合采样间隔计算；跨大间隙不得硬连为连续区段。

## 4. 切换与乒乓

- 仅相邻有效 ACTIVE 的物理身份从 A 变为 B 才形成切换事件；首个 ACTIVE 区段和身份未变的长区段均是稳定主链，不计正常切换。
- 新 ACTIVE B 的连续有效持续时间 `>= link_time_window` 为正常切换，`< link_time_window` 为短时建链；边界值采用 `>=`。
- `LinkCnt=0` 的 ACTIVE 快照在状态机前整帧丢弃，不能开始/结束 epoch、触发切换或影响时长；`LinkCnt=2` 是有效三角链路，连续身份不变时持续计入 epoch。
- A-B-A 且返回在窗口内形成 AP return/乒乓候选。
- 乒乓仍按独立返回窗口与容差判定；正常/短时切换分类不复用乒乓容差。
- 同一物理 AP 的 Radio 切换归类为 `same_ap_radio_switch`，不直接计为异常 AP 乒乓。
- 事件严重度必须附诊断原因和证据 ID，不只输出一个布尔值。

## 5. 质量规则

规则源为 `resources/mesh_quality_rules.json`。当前主要 profile：

| Profile | RSSI 优/良/警告/差 | Busy 警告/差 | 无备链 | 差链持续 | fping 丢包警告/差/严重 |
| --- | --- | --- | --- | --- | --- |
| `PIS_WIFI6_40_80_STANDARD` | 42/32/26/20 | 60/75 | 5 s | 3 s | 1%/3%/10% |
| `DCS_WIFI6_DOT11A_20_REMOTE` | 35/28/22/18 | 55/70 | 15 s | 5 s | 0.5%/2%/5% |

RSSI 数值按规则文件既定口径比较。两套 profile 当前 fping 平均延迟阈值为 50/100/200 ms，jitter 警告/差阈值为 20/50 ms。规则变更必须同时更新 JSON、规则加载测试、诊断说明和本文，不能只改 UI 标签。

## 6. 大数据与图表

- `apps/desktop_renderer/src/components/rail-timeline/RailRssiComparison.vue` 是轨道交通 RSSI 双图公共布局，`railTimeline.ts` 是 viewport/cursor/selectedTime 控制器；离线 MESH 与 Online MR 都复用它们。共享层只理解标准时间域、图表状态和 slot，不依赖 MESH/Online MR API、parser 或数据库 DTO。`MeshRssiChart` 与 `MeshTracksideSignalChart` 仍保留既有 MESH 数据语义，抽取公共框架不得改变原页面查询、降采样、切换映射或缓存边界。
- 页面按源文件解析到实际的 compact v3 tagged samples 明细库，直接读取版本化标量列；不在正式查询路径回退旧 JSON 指标列。
- 主链 RSSI 图的数据精度与业务 Overlay 分离。默认 `resolution_mode=full` 时，Repository 按 Radio 和可选时间范围从 `samples LEFT JOIN mesh_links` 读取全部有效 ACTIVE MR 侧 RSSI，并以紧凑 `[timestamp, rssi, gap_before]` 数组返回；该主线不进入 `critical/trend/ordinary` 选点、`max_points` 或 ECharts sampling，返回数必须等于范围内有效样本数。切换、三角链路、异常、站点/区间、Peer RSSI 和 Tooltip 上下文继续使用富 `MeshChartPoint` 与独立 Overlay Budget。`high/overview` 模式及空口负载仍使用三级采样：一级为首尾、有效切换/快速回切、真实缺口、持续 0 边界和短时 0 后恢复点，以及每个连续 `NO_ACTIVE`/`MULTI_ACTIVE` 状态段的起止边界；二级为链路/角色/区段边界及按剩余预算自适应时间桶保留的 RSSI/Busy 峰谷；三级为自然秒真实代表点。统一 `MeshChartResponseBudget` 继续限制富 point/event/location/series/frame/annotation 规模，响应目标 4 MiB、硬上限 16 MiB；不得以 Overlay 的 `total/returned` 冒充 Full 主线统计。
- RSSI 明确数值 `0` 使用统一的连续区间规则，并且必须在服务端降采样前识别。同一自然秒内出现一条或多条连续 0 均标记为 `suppressed`；同一逻辑 series 的连续 0 覆盖至少两个不同自然秒才标记为 `sustained`。原始 `sample_count` 仍保留全部记录数，不按行数把同秒重复上报误判为持续 0。持续时长仍从第一条 0 的时间算到下一条有效非 0 采样；序列尾部没有恢复点时，使用同一逻辑 series 相邻有效时间差的中位数估算一个采样周期，估算值限制在 100～5,000 ms，样本不足回退 1,000 ms。普通空值、非法值、来源/series/run 边界和明显日志时间缺口结束当前区间，不得归入连续 0。
- `suppressed` 与 `sustained` 0 都保留原始角色快照和状态元数据，但图表 DTO 的对应 RSSI 值为 `null`；ECharts 使用 `connectNulls: false`，不绘制或合成 `0` 端点，不跨缺口连线。无有效 RSSI 区间统一为半开 `[start, end)`：恢复样本位于 `end` 时只属于新的有效状态，不得同时生成 gap Tooltip 条目。Tooltip 以原始 ACTIVE/STANDBY 快照为骨架；同帧同 AP/Radio/角色若意外同时有 gap 与有效记录，优先有效记录。主用链路信号按聚合主链处理，允许跨 AP/Radio 切换桥接短时 0；夹在前后唯一有效 ACTIVE 之间、且没有来源或时间缺口的单个 `MULTI_ACTIVE` 帧只在 RSSI 显示层跳过，连续歧义、`NO_ACTIVE`、普通空值和真实缺口仍断线。事件事实和点身份均不改变。轨旁AP信号图及其他按 AP/Radio 拆分的图按物理 series/run 独立处理，禁止跨 series 连接。
- 主链、Peer、轨旁及复用共享时间折线配置的 RSSI series 显式设置 `smooth: false`，只绘制采样点之间的直线，不使用贝塞尔、spline、移动平均或其他显示插值。无有效 RSSI 的 `null` 不扩展 Y 轴。原始 `0` 始终保留在 raw、parsed SQLite、链路明细和原始明细导出中；所有 `0` 均排除在平均值、最小/最大值、分位数、抖动、低 RSSI、趋势和正常 RSSI 样本数之外，持续/抑制区间数量及时长通过独立字段报告。
- 轨旁AP信号图的业务语义是 Trackside Link RSSI（轨旁链路 RSSI）：每个采样帧同时展示真实 `ACTIVE` 主链和 `STANDBY` 备链在轨旁侧观测到的信号。结构化 `run_segment.rows` 是首选来源；旧结果仅在缺少结构化 STANDBY 行时使用真实 `standby_links_by_index/backups` 回退并按帧和物理身份去重，不从 ACTIVE 猜测备链。轨旁值优先读取 `peer_rssi_db`，缺失时回退 `peer_signal_dbm`，两者都缺失则跳过并计数，禁止使用 MR 侧字段代替。
- 轨旁物理序列身份依次使用 `peer_radio_mac`、`peer_ap_mac`、规范化 `peer_mac`、规范化 AP 名称，再与本地 Radio 组成 `series_key`。`ACTIVE/STANDBY` 是点属性；角色变化不拆图例、不换色、不开始新 run。来源、Radio、Peer Radio/物理身份变化、链路在有效采样帧中消失、连续性大间隙或明确日志缺口才开始新的链路存在区段，前端仅在新区段前插入空值断线。
- 轨旁接口的 `max_points` 表示目标采样时刻数，兼容字段 `requested_max_points/effective_max_points` 与 `requested_max_frames/effective_max_frames` 同值。后端先按 `(source_file_id, sample_time, timestamp_tag, local_radio)` 建帧；角色/主链切换、异常、缺口、持续 0 边界和短时 0 恢复为一级帧，链路出现/消失、run 首尾和 RSSI 极值为二级帧，自然秒代表为三级帧。一旦选中某帧，必须返回该帧全部 ACTIVE/STANDBY 原始角色快照；无有效 RSSI 的链路点以 `null` 保留，不得因没有绘图数值而删除角色。单次最多 20,000 帧、50,000 个链路点和 16 MiB JSON；链路点超限时只减少二/三级帧，一级帧自身超限则返回 413 并要求缩小窗口。DTO 分别报告 frame、链路点、序列、链路存在区段数量、`payload_bytes` 和 `query_duration_ms`。
- 单 AP 选择以正式建链顺序区段为边界；同一 AP 的全部经过时段可以合并显示，但 run 切换强制插入空值断线，不跨经过时段连线。
- 链路明细导出进入独立 Export Process，并以只读 Repository 打开 compact v3 派生库；导出阶段不得初始化 schema、写回解析结果或触发 WAL/checkpoint。
- ACTIVE/STANDBY 主链图 Tooltip 的备链按来源、采样时间、`timestamp_tag` 和 Radio 严格匹配；“MR / 轨旁 AP 接收信号”按业务展示要求只读取 compact v3 的 `local_rssi_db / peer_rssi_db` 差值，不得回退 `local_signal_dbm / peer_signal_dbm`。主链、备链和可选切换事件使用一个 Tooltip 与主题分隔线；原始 MESH 页面不展示不可靠的切换耗时和事件类型。图表切换事件仍携带前后 AP 与区段序号，点击可定位建链顺序。
- 切换节点由 Query Service 在估算采样间隔容差内映射到真实 ACTIVE RSSI，并作为强制锚点加入当前返回折线。红色节点只能使用同一返回点的 `timestamp/local_rssi`，不得用事件自带 RSSI 形成第二套坐标；未进入当前返回点集、缺失 RSSI、RSSI 为 `0` 或异常采样只保留事件事实，不绘制普通切换节点。轨旁图复用 ACTIVE 主链图 `chartData.events` 这一唯一事件事实源：节点按真实对齐时间、Radio、ACTIVE 角色和目标 AP/Peer 匹配轨旁缓存点，纵坐标只取 `peer_rssi` 或其 `peer_signal` 回退值；时刻线按 `render_point_timestamp -> point_timestamp -> event.timestamp` 保留真实毫秒坐标。上下图共用默认关闭的黄色时刻线开关和默认开启的红色节点开关，轨旁兼容字段 `events` 保持为空，不重复计算或传输事件。
- 站点/区间时间带由完整 ACTIVE 序列生成，按 `source_file_id + Radio` 分界，连续相同位置才合并；来源变化、Radio 变化、大时间间隙、未匹配位置和往返后的再次经过均拆成独立区段。
- 表格列偏好使用稳定表 ID，不包含 session、来源、MR 或局点；Electron 只通过白名单 UI preference Bridge 持久化，Renderer 不获得路径或任意文件能力。
- Rate 图直接读取 `mesh_links.local_rate_raw/peer_rate_raw` 并明确标注原始值，不猜单位。Retry/Error 图由 Python Query Service 使用同 source、Radio、session/peer 的采样顺序计算非负增量；首样本、缺值和计数器回退/重置返回空值，Vue 不重算。切换 RSSI 复用正式 `switch_events.before_rssi/after_rssi` 事件事实，只展示前后散点，不伪装为连续趋势。
- MR/源文件切换使用防抖、懒加载和 repository 缓存，避免重复解析和重复查询。
- RSSI 与空口负载使用独立响应和视口状态。主用链路信号与轨旁AP信号图由父级维护唯一的完整日志时间域、绝对毫秒 viewport、来源和 revision；完整时间域优先使用会话 `first_sample_time/last_sample_time`，两个图的 `xAxis.min/max` 和 `dataZoom startValue/endValue` 完全相同，不按各自采样点吸附。inside/slider dataZoom、轴最小间隔和共享 viewport helper 共同将最小可见范围限制为 1,000 ms；小于 1 秒的交互或程序化范围按真实毫秒中心扩展并在完整日志边界内平移，日志自身不足 1 秒时保持完整范围，不对采样或事件时间取整。轴标签显示到秒，Tooltip 和事件详情保留毫秒。用户缩放先静默纠正当前图，再只产生一次父级状态变更；镜像图以静默 `dispatchAction(dataZoom)` 应用相同 revision，不反向回写。重置、建链顺序、链路明细和切换定位统一更新该 viewport。两图还共享绝对 axis pointer 时间；上方主链图保持自身既有 Tooltip 规则，轨旁图只响应本图本地指针，来自另一图的共享指针仅保留参考线。
- RSSI 页使用 `ResizeObserver + getBoundingClientRect()` 按宿主元素真实顶部位置计算剩余视口高度，并提供“对比 / 主链 / 轨旁”三种布局。对比模式的页面标题、来源、日志摘要和工具栏自动进入紧凑状态，pane 内标题、告警摘要和统计标签固定为单行；告警完整文本通过 Popover 查看。工作区默认 50/50，Pointer Events 拖动以 RAF 合并，比例严格限制为 0.35～0.65；2K 可用工作区中每个 pane 至少 400px，较矮窗口至少 320px，图表组件自身 `min-height: 0`，空间不足只滚动工作区而不继续压缩曲线。专注模式以 `v-show` 保留另一图的数据、ECharts 实例、series cache、选择和 viewport；页面内“沉浸对比”只收起非必要顶部区域并保留左侧导航。恢复显示和拖动只执行 `resize()` 与静默共享 viewport 应用，不调用图表 API、不重建 series、不 dispose/init，也不修改共享时间域、pointer、切换标记和最小 1 秒视口。布局模式和合法分隔比例只通过白名单 UI preference Bridge 或浏览器 localStorage 保存，不进入业务数据库；旧的 0.25～0.75 偏好超出新范围时回退 0.5。
- 主窗口页面标签与组件缓存职责分离：标签 Store 以 route name 记录已打开页面，query/session 变化只更新同一个 `mesh-analysis` 标签；`AppRouteView` 只对路由声明的 KeepAlive 组件使用显式 include 白名单，普通页面即使保留标签也在离开时卸载。MESH 路由离开进入 `deactivated` 时只保存 `.app-main` 滚动位置、停止概览/任务轮询、断开轨旁 IntersectionObserver、清除瞬时共享 pointer 并将图表置为 inactive；不得 abort 已发出的只读图表请求、释放轨旁 cache、清空 payload、关闭固定 frame 或 dispose ECharts。点击仍打开的 MESH 标签返回后，等待 DOM 回插，刷新可用高度，对可见图表各执行一次 `resize()` 并静默应用原 viewport，再恢复滚动和轮询；不得调用 `openSession()`、重新加载已完成 RSSI 数据或重建颜色/cache。关闭 MESH 标签后从 include 白名单移除 `MeshAnalysisView`，触发真实 `onBeforeUnmount`，停止 timer/polling/Observer、dispose ECharts 和轨旁 series cache；再次从导航打开时创建全新实例。同一进程隐藏到托盘后恢复仍保留标签和内存图表；应用进程重启固定回到 Dashboard，不恢复 MESH 标签、路由或滚动位置。
- 默认 MESH 页面使用稳定的 `singleton` 工作区身份和 `mesh-analysis` 组件缓存 key；`session_id` query 只表达待打开会话，不参与标签身份或 KeepAlive key，也不允许复制出第二个同窗口实例。MESH `session_id` 是后端生成的 opaque identifier，现行来源会生成 `<mr_id>:<source_file_id>`；Renderer 只做 string、空值、长度、控制字符与本地路径/穿越检查，不用字符白名单重新定义 ID，并由 Vue Router 与 `encodeURIComponent` 完成路由/API 编码。工作区命中已有 MESH 标签时先原子更新该标签的路由和身份再激活；页面在首次 mounted、query 变化和 KeepAlive activated 时统一消费会话意图。同一会话的重复点击复用进行中的请求且不重新加载，不同会话切换先 Abort 旧详情请求并按 generation 执行 last-wins，迟到响应不得更新详情、标签标题或轨旁缓存。进入新会话只加载基本详情和默认建链顺序，RSSI 与轨旁图继续按 Tab 懒加载。局点切换的 `before-site-switch` 会中止在途详情/轨旁请求并释放图表与 series cache；旧 MESH 标签和 `session_id` 不进入新局点工作区快照。
- Online MR 主链图、离线主用链路信号和轨旁AP信号图复用 `apps/desktop_renderer/src/components/charts/multiSeriesTimeChart.ts` 的 Canvas 初始化、图例、网格、坐标轴、dataZoom、toolbox、Tooltip 基础样式和大数据符号策略。共享初始化默认保留 Canvas `useDirtyRect=true`；离线主用链路信号与轨旁AP信号图因多层 overlay 和高频 axis pointer 显式使用 `useDirtyRect=false`，以完整重绘避免局部 Canvas 擦除。普通数据保留系统 DPR，5,000 点以上上限 1.5，20,000 点以上上限 1.0，图片导出仍使用 pixel ratio 2。Electron 不关闭 Chromium 硬件加速；开发模式只记录 `app.getGPUFeatureStatus()` 的 feature 状态，读取失败时继续软件渲染且不阻止启动。
- 轨旁 payload 使用 `shallowRef + markRaw`，到达时只遍历一次并建立非深度响应式缓存。ECharts 点固定为 `[timestampMillis, rssi, metaId, roleCode]`，不得携带完整 point、series、`seriesMeta` 或 `points`；Tooltip 必需的紧凑标量元数据、dataIndex 和 frame 索引保存在 ECharts 外部 Map。viewport、位置带、主题和 resize 复用同一紧凑 data，dataZoom 不执行完整 `setOption`，不再复制或排序全部 AP 序列。缓存构建时还按每条 series 的相邻有效点、`break_before`、run 身份和空 RSSI 生成真实渲染覆盖区间，再合并为全局有序区间。本地 pointer 精确命中已返回 frame 时直接使用该 frame；否则先二分确认其位于连续折线覆盖区间，再从有序 frame 时间中二分选择最近的真实 frame，等距时取前一帧。真实断线、范围外或无有效 entries 时隐藏 Tooltip，不显示空提示，不跨缺口吸附，不生成时间、不插值 RSSI，也不改变共享 pointer 原始时间。
- 轨旁 Tooltip 和固定 frame 详情都由 Vue 在 Canvas 外独立渲染。悬停框显示一次真实 frame 时间、分行的角色与 AP/Radio、轨旁/MR RSSI、站点/区间及有效 ACTIVE 持续时间；持续 0 端点改为显示状态、区间起止和持续时间，不显示普通 `RSSI: 0`。最大高度取图表可用高度与 640px 的较小值，同半区内固定在对侧上角，内容超高时内部滚动且滚轮不冒泡到图表。“固定查看”只复制当前 frame 的时间与紧凑 entries，右侧独立面板完整保留全部 ACTIVE/STANDBY 条目；指针、dataZoom 和布局变化不更新固定内容，离开 RSSI Tab 或更换缓存上下文才关闭。Tooltip、固定面板的打开、选择、滚动和关闭不得调用 `setOption`、`clear`、`resize`、cache rebuild、API 或 viewport 变更，来自上方主链图的共享指针只显示参考线而不打开轨旁 Tooltip。小数据下 ACTIVE 使用实心圆、STANDBY 使用空心圆；5,000 点以上仍关闭业务曲线 animation、symbol、emphasis 和每点 label，但切换信息始终只使用一个 scatter 数组和首条业务 series 上的一份 markLine，展示开关通过轻量 overlay `setOption` 更新，不重建缓存或业务 series。轨旁 series 颜色针对整个 payload 一次性建立同帧、相邻 frame、run 重叠和短间隔冲突图，再按冲突度、首次出现时间和 series ID 稳定贪心着色；扩展调色板至少 32 色，冲突节点不得使用相同颜色，同一物理 series 的角色和 run 变化不换色，viewport、pointer 和布局变化不重算。曲线、当前范围列表、已选 AP、Tooltip 和固定面板标记统一读取该颜色表，切换节点仍使用 danger 色。轨旁图默认关闭 ECharts 全量图例并释放其底部空间；点击真实点后只显示 AP 名称、AP MAC、Radio、稳定颜色标记和该点轨旁 RSSI，选择只更新 Vue 标量状态，不调用 ECharts `setOption/highlight` 或复制 data，避免 770-series Canvas 状态重绘。可选“当前范围 AP”列表按每条有序数字元组二分判断 viewport 交集，统一显示范围内最近一条有效值并明确标为“最新 RSSI”，不随 pointer 移动遍历数万点。Peer Radio MAC、Peer MAC、series/run/link 标识和数据来源只留在内部缓存、物理身份、去重和稳定颜色逻辑，不进入轨旁图例、选择条、范围列表、Tooltip 或固定面板。轨旁图接近可视区域时才初始化 ECharts，但数据请求仍提前完成，初始化后立即应用当前共享 viewport。
- 离线 MESH RSSI 图按设备日志和现有 DTO 的原始数值直接展示，纵轴统一标注 `RSSI`，主链与轨旁 Tooltip 不追加 `dBm`；显示层不得取负数、换算或修改 `local_rssi/peer_rssi` 等值，内部兼容字段名保持不变。
- 切换会话、来源、Radio 或重新请求轨旁数据时，前端先 Abort 旧请求、推进 generation、卸载旧图、清空外部 Map 和 payload 引用，下一次 tick 才安装新 payload；迟到响应不得重新挂回页面。组件卸载必须 dispose ECharts、解绑 ECharts/ZRender/Window/Resize 监听并取消 RAF/计时器。
- 每个 Renderer 同时处于加载或缓存状态的轨旁图最多两份，第 3 份请求必须在构建 cache/ECharts 前拒绝并提示先释放现有图表。会话切换和组件卸载按顺序释放 ECharts/Canvas、轨旁 series cache、颜色表及其冲突 Map/Set，并断开 metadata、frame、Tooltip 和选择状态引用；运行时同时统计 MESH 实例、活动详情请求、cache/chart 当前数与累计 build/dispose、series/point/metadata/conflict edge/Canvas/ECharts 数量。Electron 将该快照以 `MESH_MEMORY_PROFILE` 记录，并补充 `app.getAppMetrics()` 可获得的 Renderer private bytes 和 working set；当前 bridge 无法可靠取得 array buffer 时必须明确记录 unavailable，不得用 heap 或其他值代替。
- Peer、切换线、切换节点、位置带、主题和 resize 属于纯展示更新，必须保持当前视口。页面内锁定范围不持久化，切换会话、来源、Radio、ACTIVE/Peer 模式或 AP 经过区段时解除。
- `active-path` 首次打开按记录规模选择：已知不超过50,000条请求 Full，大于50,000条或规模未知请求 overview；概览模式缩放局部窗口请求 high，恢复全域回到 overview，显式 Full 仍保留。`trackside-signal` 仍按完整日志域请求受预算约束的概览。RSSI 父页明确分离完整日志 `fullDomain`、本地实时 `previewViewport`、最近发布成功的 `committedViewport` 和待查询 `queryRange`：Full 主线加载后保存在 `shallowRef/markRaw`，用户缩放只由客户端 DataZoom 裁剪，不重新请求或替换主线；轨旁图在 pointer/touch 结束 200 ms 或无可靠 pointerup 的 450 ms idle 后请求最终窗口。程序化镜像同步、布局切换、Resize、共享 pointer 和 KeepAlive 恢复不得触发主线查询。
- `high/overview` 精度兼容原同窗口批次语义：主链与轨旁请求使用相同 session、Radio、`time_from/time_to` 和 generation，两个结果与新轨旁 cache 全部就绪后成组发布，失败或 Abort 保留旧图。Full 模式中只有轨旁窗口响应替换轨旁 cache，主链继续使用完整数据；重置视图恢复客户端完整主线 viewport，并按需重载轨旁完整域概览。
- 两个 RSSI 图表分别维护逻辑 viewport、最后真实应用到当前 ECharts render epoch 的 applied viewport。ECharts init、`clear()` 或包含 DataZoom 的全量 `setOption` 会使 applied 状态失效；即使逻辑范围和 revision 未变化，数据全量替换后也必须对 inside/slider 两个 DataZoom 执行 silent `dispatchAction` 恢复 `startValue/endValue`。会话 `first_sample_time/last_sample_time` 始终作为完整时间域，窗口响应不能缩短共享 xAxis/DataZoom 边界。锁定范围后的同期空口负载查询继续使用相同窗口语义。
- 固定规模转换回归由 `tracksideSeriesCache.test.ts` 覆盖 770 个主备混合序列、44,251 个返回链路点和 18,188 个 frame，并验证十次 cache 释放。真实 Chromium Canvas 的 API payload、浅层安装、cache/option 构建、首次 `setOption`、首次可交互、当前 frame Tooltip 100 次构建耗时、两批共 40 次纯 resize 布局切换、long task、heap、十次会话残留 heap、Renderer/GPU 退出和 GPU feature status 可在 `apps/desktop_electron` 运行 `pnpm run profile:mesh-chart` 复验；设置 `NETCONSOLE_MESH_PROFILE_SOFTWARE=1` 时只在画像进程中验证软件渲染。脚本默认使用上述真实规模和显式 GC，不访问现场日志或设备，正式应用不增加 V8 内存参数也不关闭硬件加速。
- 锁定 RSSI 后进入空口负载，必须使用相同来源、Radio、ACTIVE/Peer 模式、锚点、全部经过标记和 `time_from/time_to` 重新查询，不得只筛选前端降采样数组。响应分别报告 requested、effective、首末实际采样、范围内总点数和返回点数；无 Busy 样本时不扩大范围或伪造 `0`。
- 表格分页/按需读取，详情导出在独立进程中流式/分批查询完整数据；屏幕行数上限不能被误当成导出上限。

## 7. Excel 报表

正式报表走 Export Process，先写临时文件再原子替换。综合工作簿固定围绕：报告总览、分析参数与阈值、原始文件清单、数据质量总览、主链路建链顺序、主链路切换分析、全部 ACTIVE RSSI 分析、单 AP 分时段统计、空口负载分析、无备份链路风险、解析问题、原始证据。综合报告不输出完整链路明细或 Peer 排名；新增基于完整唯一 ACTIVE MR RSSI 的物理 AP 信号质量及连续单链路风险表。

每个 `source_file_id`/原始日志独立生成和追溯报告，不得把不同日志拼成一份无法定位来源的结论。报告面向业主、项目经理和普通维护人员：总览先用可读语言说明有效数据、主要异常、影响范围和建议，再提供算法字段与证据表。AP 明细与问题 AP 必须尽可能带发生时间、归属站点、区间、MAC、里程和来源；缺失时明确“未解析”，不能猜测。WiFi 4/5/6、旧日志和只有 Peer MAC 的兼容结论只按实际 parser/fixture 覆盖范围声明。

报告只能读取当前来源的真实 raw、派生库和参数快照。示例、空模板或随机数据不得冒充现场分析；数据不足时生成“证据不足/无法判断”的真实结论或拒绝生成，而不是补造样本。

“分析参数与阈值”逐项记录最终有效值、单位、业务含义、来源和四级候选。优先级固定为：任务临时覆盖 > 当前局点默认 > 业务模板默认 > 系统默认；来源快照仅作为不可变历史追溯信息，不参与新任务的有效值选择。局点默认以当前局点上下文 ID 写入 `site_meta.json` 并原子替换，包含弹窗全部字段；创建任务时先规范化并冻结完整参数快照，之后修改局点默认不能改变已创建任务。布尔值显示“是/否”，未配置值显示“未配置”，不得只写一段 JSON。链路明细导出额外写入“分析参数”Sheet，使用与综合报告相同的最终快照。

宽列、原始行、诊断和建议使用受控列宽与换行，兼顾 Microsoft Excel/WPS。目标文件被占用时给出可操作提示；取消或失败不得保留伪完整 workbook。

独立“导出链路明细”使用 `mesh_link_detail_export`，创建“链路明细”“主链路明细”“分析参数”“AP 信号质量”“单链路风险”工作表。默认 business 精简模式，diagnostic 保留原宽列；原始导出完整契约不变。链路明细分批读取完整来源数据，主链路明细直接复用 `query_active_link_build_order`，不得按当前页面分页截断或在导出器重算建链结果。

Electron 的“生成分析报告”和“导出链路明细”都在创建任务前选择最终 `.xlsx` 路径；取消不创建任务。Artifact 就绪后按预选路径、大小和 SHA-256 落盘，不再弹第二次窗口。本地保存失败保留原 Artifact，Task Center 可重新选择位置且不重新分析或生成；历史报告/明细仍由用户点击后另存，页面或任务恢复不得自动打开 Save As。Browser 开发模式只能报告下载已启动，不能报告已保存到具体本地目录。

报告与导出列表可以删除派生 `outputs` 中的报告、sidecar 和临时文件，但必须显式确认。默认重建、查询和报告删除仍保护 raw、parsed SQLite 与 catalog；只有用户在来源级删除对话框中二次确认后，才按上述受控范围删除当前来源的 parsed 或归档 raw，不能扩大为自动清理。

## 8. 存储、身份与失败恢复

MESH catalog、Profile `mesh.sqlite` 与来源 detail SQLite 分别保存会话摘要、来源索引和解析事实。物理目录被外部删除时，查询不得重建目录或把单个悬空来源扩大成页面 500：整个根缺失返回空快照，单个 detail DB 缺失只过滤该来源；正式删除仍需清理 catalog/source 关系并区分已删、缺失和幂等重复。

来源保存 `identity_index_revision`、映射时间和状态。普通 GET 只读比较 revision，不重建 Identity；健康 parsed DB 通过 identity-only remap 批量替换 Peer 映射与身份投影，不重解析 raw、不改变链路、ACTIVE/STANDBY、切换或 RSSI 事实。缺失、损坏或旧结构 detail DB 才进入 raw 重建。索引和基础资料不完整时保持 `unresolved/ambiguous`，不得恢复前缀、OUI、名称或位置模糊匹配。

导入顺序固定为：校验预览与映射，刷新 stale 的当前局点派生 Identity，复制一致的数据库与 catalog 到 staging，在 staging 中解压/解析/精确映射，最后原子发布 Profile、catalog 和成功 manifest。普通查询不承担写入补偿。

重型图表先加载主链首帧，再按可见性和 idle 门加载轨旁图；两者具有独立 loading/error/retry。相同请求 key 复用在途 Promise，新 session/Radio/revision 通过 Abort 与 generation 阻止迟到响应。KeepAlive 暂停只停止页面轮询和瞬时 pointer，关闭标签或切换局点才释放 ECharts、series cache、外部 Map 和请求。

## 9. 验证清单

- UTF-8、GB18030/GBK 输入与 gzip/普通日志；
- 缺 Peer Name、未知 MAC、重复样本、乱序、跨大间隙和截断日志；
- 单/双 Radio、同物理 AP 切换、A-B-A 临界与异常乒乓；
- 覆盖 ACTIVE `LinkCnt=0` 整个 source/Radio/time/tag 快照拒绝、仅 STANDBY `LinkCnt=0` 的单行过滤、`LinkCnt=1/2/>2` 有效入库且保留原值、`LinkCnt=2` 三角标记、无法解析/负数 diagnostic warning；无效快照不得产生 `NO_ACTIVE`、RSSI `0`、synthetic gap 或切换中断；降采样后仍保留三角拓扑状态边界；缺失 RSSI/Busy 时不伪造统计；明确 RSSI `0` 只在有效链路记录中保留并排除正常 RSSI 统计；
- 目录库到 `parsed_db_path` 的正确解析；
- compact v3 `timestamp_tag` 唯一键、同毫秒多块顺序和旧派生 schema 显式重建；
- ZIP 路径/压缩安全、预览 TTL、人工映射、隔离提交补偿、manifest 时机、SHA 幂等和绝对路径脱敏；
- Multipart 四份同名 `meshlog.log` 的唯一 `member_id`、四行映射、同日连续预计序号、批次正文重复跳过、弹窗内错误重试，以及冻结 Backend 的真实 `FormData` 导入；
- `scripts/maintenance/benchmark_mesh_analysis_loading.py` 提供 36 Profile / 1000 来源的隔离性能基准，同时输出旧遍历链和中央目录链的耗时、数据库/明细库打开次数、SQL 数与峰值内存；基准目录必须位于测试数据根并在默认结束时清理；
- 单个 LOG/TXT/GZ 上传文件及 GZIP 解压正文上限统一为 25 MiB；批次总解压大小仍限制为 100 MiB，并继续执行压缩比、路径和成员数量检查；
- Rate 原始值、Retry/Error 回退空值、切换前后 RSSI 事件散点以及图表卸载资源释放；
- 连续 RSSI `0` 的 3,000 ms 临界值、短段桥接、长段端点/Tooltip、尾部采样周期估算、普通缺失/大缺口断线、按 series 隔离和直线配置；
- 可见窗口、全量下采样、连续 `NO_ACTIVE/MULTI_ACTIVE` 状态段边界压缩、切换及持续 0 边界锚点保留、严格请求点数预算、安全上限告警和重复加载防抖；
- RSSI 双图在相同 viewport 下替换数据或执行 `clear/setOption` 后重新应用 inside/slider DataZoom，完整时间域保持不变；
- RSSI 拖动期间上下图只同步 preview 且不发查询，结束后只提交最后窗口；窗口请求并行、成组发布、Abort/乱序 last-wins，失败和 413 保留旧图与当前 viewport；
- 大表导出取消、WPS/Excel 占用、临时文件清理和源证据回溯。
- 来源级 parsed-only、raw+parsed、外部原文件保护、跨来源隔离、失败补偿、重复删除幂等、活动任务阻断及删除后重新导入。

## 10. Production maintenance authority

- RAW、PARSED/DERIVED、IDENTITY PROJECTION 与 REVISION/METADATA 是四个独立写层。rebuild 只读 RAW 并受控替换派生结果；identity remap 只改 identity projection 与对应 revision metadata，不得解析、恢复、改名或改写 RAW。
- Production rebuild、identity remap 与 source delete 分别要求 `MESH_DERIVED_REBUILD_AUTHORIZED`、`MESH_IDENTITY_REMAP_AUTHORIZED`、`MESH_SOURCE_DELETE_AUTHORIZED`。通用 Production 布尔开关只表达 operator intent，不能替代 persisted SiteRegistry、allowlist、canonical path、source identity 或 plan authority。
- CLI 与 HTTP/Job Center 计划必须绑定 canonical site/profile/source、operation、source/catalog revision、实际 RAW/parsed identity、parser 或 Identity revision、peer set（identity remap）及稳定 plan digest。worker 在 canonical site 级 MESH lock 内重新读取并验证；任何 drift、provider failure、越界路径或 reparse point 都拒绝并要求重新计划。
- Production identity remap 固定一个已有 AP Identity revision，不调用 `ensure_index()`，不触发 AP Identity rebuild；投影与 detail/source metadata 失败时恢复维护前 SQLite snapshot。RSSI、Busy、链路行数、ACTIVE/STANDBY 与 switch facts 必须保持不变。
- Production raw/archive source delete 在 durable recovery owner 完成前 fail closed；Production batch source delete 在逐来源 immutable plan 完成前 fail closed。单来源 parsed-only delete 仍需独立 delete capability、显式确认、引用/active-task 保护、plan revalidation 与同一 MESH lock。Development/isolated 行为保持原有能力。

## 11. 物理 AP 与单链路专项统计

物理 AP 以规范物理 MAC 唯一归并，精确 Alias/历史投影冲突保留未识别和 Peer 证据，不凭名称或 Peer MAC 猜设备。信号只取唯一 ACTIVE 的正有限 MR RSSI，精确线性插值 P10 以有效良好/关注阈值分级；未达 minimum_samples 标为数据不足。任务覆盖 > 当前局点 > 既有规则资源；原全局规则资源不变。

单链路复用 build_sample_quality 的 active_peer_count=1 且 available_backup_count=0，区分无STANDBY、备链弱、备链RSSI缺失。同 source/Radio/AP/类型且间隙<=2秒合并，时长为末减首；所有区段保留，qualifies_no_backup_event 单独表达旧NO_BACKUP事件时长门槛，不改变原事件。多Radio时长累加可重叠。

新增业务摘要及按需分页API，旧ap-statistics保留。统计/导出始终读取完整事实；缓存含DB/WAL、来源、有效规则/参数与身份快照，风险区段过大不缓存。综合报告和建链列表仍物化，不声明全链路恒定内存。
