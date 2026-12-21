# NC-V2-PERF-AUDIT-001 — 性能与稳定性审计（算法/内存/SQLite/文件 IO/前端/启动切站/长稳）

审计基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。方法：调用链静态审计 + 合成库 `EXPLAIN QUERY PLAN` 沙箱实测（2 万行，Linux/Python 3.11/SQLite 本地版本）。**本报告所有跨机器时延数字均为合成夹具形态证据，不构成生产性能宣称。**

## 一、Raw 保存：全树扫描 × 全局锁（NC-AUD-020，P1/E1，R0）

`services/raw_capture.py:285-330`：`store` 路径在 `_global_lock` 内顺序执行 cleanup（再次 `_global_bytes` 扫描）、`_global_bytes` 签名（全树 `rglob+stat+逐文件 SHA256`）、签名变化时重建索引再扫描、写后 `_write_usage_index` 再算签名，单次保存至少 2–3 次全树扫描；签名在每次写入后必然变化，索引缓存近乎永不命中；全局锁（285/311/320/493-536 行段）使 N 个并发工作线程退化为单线程串行。复杂度：每次保存 O（全站原始文件数）。与 NC-AUD-010 的并发叠加时形成 convoy。修复：增量用量台账替代每次签名全扫，锁只护台账短临界区，cleanup 时间驱动节流。归档链同型问题见 V1 回归专项 F10（`archive_service.py:620/663/689` 清单与打包双遍全树 + 逐文件 SHA）。

## 二、任务事件：每事件「全量读 + 写事务」（NC-AUD-021，P1/E1，R0）

`services/job_center/task_application_service.py:1121-1140` `_persist_event`：每事件先 `repository.get`（经 `_snapshot_from_connection_row` 逐行解压校验结果，`task_repository.py:2865` 起），再 `record()` 开 `BEGIN IMMEDIATE`、去重查询、upsert 快照、插事件、提交。仓储侧虽有重复进度采样（`PROGRESS_EVENT_HEARTBEAT_SECONDS=30`，`task_repository.py:298`），但仅当 payload 与 source 全等且间隔 <30s 才跳过；逐 AP 进度事件因 `ap_uuid/current` 不同永不命中。结论：每 AP ≥1 次全量读 + 1 次写事务，与 NC-AUD-022 叠加成读写双放大。修复：进度事件进内存合并器按里程碑批量落盘，状态读取只取状态列。

## 三、任务列表双路径：旧路径逐行解压验哈希（NC-AUD-022，P1/E1，R0）

- 旧仓储 `task_repository.py:1127-1158` `list_filtered`：`SELECT *` 载入 `result_json` 后逐行 `_snapshot_from_connection_row`，每行额外 `SELECT task_results`、`read_blob` 解压、`_verified_result_row` 重算 SHA-256（`task_result_blob_repository.py:78` 起）；验证缓存上限 128 条（`_MAX_VERIFIED_RESULT_CACHE_ENTRIES=128`，304 行）仅覆盖 legacy inline 行，blob_ready 行每次绕过。
- 新 `JobCenterQueryService.list_tasks` 已用单查询 + `include_result=False` 批量水合——证明正确形态已知，但两套并存，正式 `GET /tasks` 与 WS 快照仍可能走旧路径。
- WS 快照：`backend/api/task_router.py:45/112/114/125` 每连接发送最多 200 个含完整 `result` 的 TaskDTO。复杂度 O（任务数 × 结果大小）/每次列表请求与每次 WS（重）连。

## 四、前端事件模型未收敛（NC-AUD-023 P2/E1；NC-AUD-027 P2/E1）

- `apps/desktop_renderer/src/stores/tasks.ts:390-465`：非 heartbeat 事件进 `scheduleSocketRefresh`（300ms 合并）后 `refresh → listTasks` 全量；后端 WS 发送循环每轮无条件 `list_all_events(limit=500)` 轮询 DB（0.5s 等待后）。事件 payload 未被前端直接应用（dismissed/acknowledged 例外）。防抖避免最坏风暴，但语义仍是全量刷新。
- `ConsoleCommandBar.vue:368-395` 以 300ms 轮询批量发送任务状态（有在途守卫）；全仓非测试 `setInterval` 27 处（含任务详情 1s/2s、日志 1s）；深度 watch 多处；`el-table` 直接使用 169 处对 `NcDataTable` 39 个文件，迁移清单未清零。

## 五、JobCenter 搜索全表扫描（NC-AUD-024，P1/E1）

`query_service.py:264-310`：过滤条件下不拼 LIMIT/OFFSET，`fetchmany(100)` 扫全部可见行逐行构建搜索文本；device_filter 时还批量 hydrate 完整结果（含解压）只为匹配 `device_uuid`。任务存量大时单次搜索成本与总行数线性。修复：过滤下推 SQL + 预计算列（device_uuids 索引/映射表）。

保留清理同型：`task_repository.py:2053-2090` 一次性载入含 `result_json` 的全部快照行到内存排序决策（NC-AUD-025，P2/E1）。

## 六、批结果整批驻留（NC-AUD-026，P1/E1）

`device_task_service.py:765-815`：concurrency 窗口提交使在途有界（优于无限提交），但 `results` dict 累积全部设备结果、结束时组装 items 全量返回；FIT-AP 光衰波次同样在途有界但 rows 累积至整 AC 采集结束；配合 `raw_capture` 的 content 全量持内存压缩，单任务内存 ≈ 全批原始输出。修复：流式落盘 + 摘要聚合，内存只留计数与摘要。

## 七、SQLite 策略多轨（归入 NC-AUD-012/004 证据面，P1/E2）

`connect_sqlite`（`core/sqlite_utils.py`）统一 busy_timeout 30s/10s 两档且不设全局 WAL 策略；22 个文件各行其是；Shadow 子系统强制校验 DELETE journal（`v2_shadow.py:276`）与持久 Catalog 的 rollback 准入与正式库 WAL 实践并存。策略多轨导致：同机不同库的锁行为不可预测、备份/复制语义不一（见数据安全专项 NC-AUD-052）、只读共存问题被结构化放大（NC-AUD-012）。

## 八、启动与切站急切初始化（NC-AUD-028，P2/E2）

`backend/api/main.py:595-700` `create_app` 同步构造任务/流量/AC/在线 MR/基础资料/设备等全部应用服务（`app.state` 引用 225 处量级），基础信息与重型业务未分阶段；每次启动/切站经 `_initialize_active_site_database` 执行初始化、孤儿回收、AP 身份索引 ensure。时延量级 E2（取决于库规模与索引状态）。已有 `startup_profile` 分段记录可作基线。建议两段式启动：壳+基础信息先可用，业务服务懒构造/后台预热（带取消），索引 ensure 结果版本化缓存。

## 九、排序索引失效（沙箱实测，NC-AUD-029，P2/E1）

`ground_unattended_repository.py:3703/6435` 两处 `ORDER BY julianday(ts/started_at) DESC`，索引 `idx_ground_events_timeline(site_id,run_id,ts DESC,event_type)`（404-405 行）无法服务函数表达式排序。沙箱实测（合成 2 万行、代码 schema）：

- `ORDER BY julianday(ts) DESC` → `USE TEMP B-TREE FOR ORDER BY`（全匹配集排序）；
- `ORDER BY ts DESC, id DESC` → `USE TEMP B-TREE FOR RIGHT PART OF ORDER BY`（`id` tiebreak 不在索引内）。

千万级事件下每页翻动全量排序。修复：ISO8601 可排序文本直接排序或建表达式索引，禁止 `julianday()` 进 ORDER BY。

## 十、OFFSET 深页（NC-AUD-030，P2/E1）

ground 仓储 ≥6 处 `LIMIT ? OFFSET ?`（2350/3011/3471/3703/6435 等行段），mesh 查询同型；偏移越深扫描越大，且 5650 行单 SELECT 注释自认并发漂移风险。大表应改 keyset 分页（V2 integer catalog 已用游标形态可移植），导出用游标流式。

## 十一、Electron 主进程同步 IO（NC-AUD-031，P3/E1）

`apps/desktop_electron/src/main/bootstrap.ts:1-97` 等主进程 `*Sync` 调用 31 处，集中于启动/设置小文件读写，无大文件同步读检出。当前风险低；建议维持「主进程只处理小配置文件」评审规则，防止目录扫描类逻辑进入主进程。

## 十二、长稳结论（证据边界）

可判定：全局预算缺失（NC-AUD-010）、锁内全树扫描（NC-AUD-020）、事件级写放大（NC-AUD-021）三项构成低配机长时运行的结构性风险，与 V1「并发大就卡」同源。不可判定：任何具体倍数、RSS、时延数值——仓内无 Windows 低配长稳测量（PC-31 状态 BLOCKED，研发矩阵自述未验 4C/8GiB、2C/4GiB 与 8/24/72h）。本报告不输出未经测量的倍率结论。
