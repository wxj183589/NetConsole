# 问题清单与证据

基线：`main@eba91c7`（v1.5.30）。行号均指该提交，数据均为修复前。N15 已在本分支修复（见 N15 一节）。测试环境与局限见 [README.md](README.md)。

级别：**P0** = 结果丢失/缺失或任务结论错误，正常使用即可触发；**P1** = 规模场景下的显著性能或正确性问题；**P2/P3** = 次要。
状态：**已复现**（测试中实际观察到）／**源码确认**（读代码确认路径，未单独复现或量化）／**待验证**。

| ID | 级别 | 状态 | 问题 | 旧编号 |
|----|------|------|------|--------|
| N15 | P0 | 已复现 · 本分支已修复 | 交换机与 AC 并行分支竞态，整台 AC 的 AP 光衰被跳过 | 新 |
| N01 | P0 | 已复现 · 本分支已修复 | 停止超过约 3 s（关闭应用约 2 s）即强杀 Worker，当前 AC 的全部结果丢失 | F02/F09 |
| N02 | P1 | 已复现 · 本分支已修复 | 失败 AP 过多时终态帧超过 1 MiB，任务被判为协议损坏 | 新 |
| N16/N04 | P1 | 已复现 · 本分支已修复 | 缺索引 + 逐 AP 全表扫描，读放大随规模平方增长 | F08 |
| N18 | P1 | 已复现 · 本分支已修复 | 轨旁快照计算前端从不使用的 O(N²) `identity_shadow` | 新 |
| N08 | P2 | 已复现 · 本分支已修复 | Raw 归档每次保存都在全局锁内解析全部历史清单 | F01/F03 |
| N05 | P2 | 已复现 · 本分支已修复 | 每 AP 约 3 个事件，每个事件一次读 + 一次写事务 | F05 |
| N06 | P2 | 已复现 | `/ws/tasks` 重复推送事件 | 已修复 ✓ |
| N11 | P2 | 源码确认 | 每台交换机/AC 完成后在写事务内加载全站数据做组织同步 | 已修复 ✓ |
| N14 | P2 | 源码确认 · 本分支已修复 | 磁盘低于阈值时 Raw 归档静默跳过 | 新 |
| N17 | P2 | 源码检索确认 | 单 AP 原始日志目录没有保留期/清理 | 已修复 ✓ |
| N03 | P2 | 源码确认 | AP 连接许可持有到落盘、DB 匹配结束 | 已修复 ✓ |
| N07 | P3 | 源码确认 | 重试覆盖同名单 AP 原始日志 | 新 |
| N09 | P3 | 源码确认 | 同一任务内 AP Identity 全量重建两次，第二次无异常保护 | 新 |
| N10 | P3 | 源码确认 | AC 启用 AP console 的连接不占许可、命令间不检查取消 | 新 |
| N12 | P3 | 源码确认 | 在线状态接口在请求线程重建快照 | 新 |
| N13 | P3 | 源码确认 | `replace_lldp_neighbors` 在写事务内做身份解析 | 新 |

---

## N15 · P0 · 已复现、已修复：并行分支竞态导致整台 AC 的 AP 光衰被跳过

**现象**：任务结果 `PARTIAL_SUCCESS`、`failed_count=1`，AC 失败原因是 `AP Identity sources changed while the index was being built`，该 AC 下**全部** AP 不采集光衰。界面上只表现为 1 个失败项。

**根因**：
- 轨旁更新用两个线程并行跑交换机分支和 AC 分支（`services/rail_transit/trackside_optical_collection.py:874`）。
- AC 分支保存 FIT-AP 资源后同步重建 AP Identity 索引（`services/h3c_ac_collect_service.py:703` `ensure_index`，无异常处理）。
- 索引构建期间只要 `device_lldp_neighbors` 等源表有写入（触发器 `core/database.py:2443` 起使 revision +1），`repositories/ap_identity_repository.py:63` 就抛 `RuntimeError`，整个 AC 被记为失败。
- 交换机分支此时正在逐台落库 LLDP，因此两者自然重叠。

**引入**：`0696d82378`（2026-12-18，“采集链路并行落地”）引入并行分支；该提交不在 v1.5.11 / v1.5.12 中。

**确定性复现**：`harness/race_proof.py`。在索引构建中插入一次交换机 LLDP 提交，AC 采集即返回失败；不插入则成功。

**命中频率**（本次沙箱，假设备）：

| 场景 | 命中/尝试 |
|------|-----------|
| 0 延迟，100 AP | 2/8 |
| 0 延迟，500 AP | 1/4 |
| 0 延迟，1000 AP | 2/4 |
| 0 延迟，2000 AP | 7/10 |
| 0 延迟，5000 AP | 3/3 |
| 2000 AP：交换机/AC 每命令 2 s，连接 0.5 s，±50% 抖动 | **4/8** |
| 慢设备（AC 2 s、交换机/AP 10 s/命令），100 与 500 AP | 0/4 |

慢设备下未命中，是因为 AC 分支在任何交换机落库前就完成了重建。现场频率取决于 AC 保存时是否还有交换机在落库，**待用真实设备验证**。

**建议**：
1. 最小修复：捕获该异常并延后重建（任务末尾 `trackside_ap_update_job.py:85` 已有一次全量 `rebuild_index`），同时给末尾那次也加保护（见 N09）。
2. 更彻底：两分支都结束后再做一次重建，或发现 revision 变化时有限次重试。

实验补丁做了第 1 步的前半部分。在捕获实际触发的 2000 AP 运行中，业务表与未触发竞态的基线逐行一致。

**后续修复（本分支，晚于上述基线数据）**：没有采用延后重建（索引会保持过期，消费端按约定一律 unresolved），而是改在仓库层：`repositories/ap_identity_repository.py` 发布时发现来源 revision 变化，就在同一个 `BEGIN IMMEDIATE` 事务内重读来源并重建一次，不再抛异常。代价是冲突时写锁覆盖一次完整构建，其他写入方按 busy_timeout（10 s）排队。N09 所说的末尾那次重建走同一方法，也不会再因 revision 变化报错；一个任务重建两次的开销仍在。验证结果见下。

验证（Linux 沙箱、假设备）：

- 回归测试 `tests/test_ap_identity_index.py::test_rebuild_survives_sources_committed_while_it_is_building`：修复前报同一错误，修复后通过；另一条测试确认无冲突时仍只构建一次。
- `race_proof.py`：修复前 AC 采集失败，修复后成功（构建 2 次）。
- 2000 AP、带时延：8 次 0 失败，其中 6 次发生冲突并走加锁重建（修复前 4/8 失败）。
- 2000 AP、零延迟：5 次 0 失败，5 次都发生冲突；重建总耗时 0.8–1.1 s（含作废的第一次）。
- 与无冲突对照组（未修改代码，让 AC 晚于交换机返回）逐行比较 6 张业务表（含 `ap_identity_entities`），差异为 0。
- 5000 AP / 250 台交换机（未加索引）：SUCCESS，冲突 1 次，重建总耗时 2.2 s，无 `database is locked`。
- 全量 pytest（6621 项，Linux / Python 3.11）：5905 通过、663 失败、48 跳过、5 项排除（2 项既有基线、3 项伪装 Windows 的用例）。663 项失败在未修改代码上同样失败，其中 4 项只在相同执行顺序下复现（测试串扰）。

AOCI 索引中 `ap_identity_repository.py` 条目仍写“漂移即整体失败”，需用 AOCI 工具维护（本环境没有该工具）。

---

## N01 · P0 · 已复现：停止超过约 3 s 即强杀 Worker，当前 AC 结果全部丢失

**现象**：500/1000+ AP 采集进行中点“停止”后，已完成 AP 的光衰**没有写入数据库，也没有 Raw 归档**。

**根因**：
- AP 光衰按“整台 AC”落库：所有轮次结束后才 `_persist_successful_fit_ap_optical_rows`（`h3c_ac_collect_service.py`，`_collect_fit_ap_optical_round` 起于 `:1992`）。
- 协作取消只阻止提交新 AP；在途 AP 的命令之间不检查取消。
- 宽限期固定 3000 ms（`application/rail_transit/web_application_service.py:2584`），超时后 `local_process_adapter.py:518` 直接 terminate/kill Worker。
- 协作取消路径本身会保存已完成行，但只有在途 AP 全部在 3 s 内跑完才走得到。

**复现**（100 AP，并发 20）：

| 单 AP 时长 | 取消时机 | 结果 |
|-----------|----------|------|
| ≈1.2 s | 中途 | 协作结束，40 行落库 |
| ≈7.8 s | 在途 AP 恰好可在 3 s 内结束 | 60 行落库 |
| ≈7.8 s | 45/106（在途剩余 > 3 s） | 强杀：40 份单 AP 日志、**0 行落库、无 ZIP** |

真实设备单 AP（Telnet + 3 条命令）通常明显超过 3 s，因此默认结果是丢失。

**关闭应用/后端重启**同样丢失（源码确认）：后端退出时调用 `LocalProcessAdapter.shutdown()`（`backend/api/main.py:1109`，默认总预算 5 s），取消任务后只等约 2 s 就 terminate（`local_process_adapter.py:356` 起）。另有一次 500 AP 慢设备运行在约 395/526 时被中止（推断：沙箱挂起使测试脚本超时并关闭后端），落库同样为 0 行。

这与 v1.5.30 CHANGELOG“停止/取消可退出等待并保留已完成结果”不符。

**建议**：Worker 内按批次（如每 50 个或每 10 s）增量落库；取消时关闭在途连接或在命令边界退出；宽限期内先落已完成行，再等在途。

**后续修复（本分支）**：没有延长 3 s 宽限期（会让“停止”迟迟不退出，也治不了在途 AP 单命令阻塞），而是三处配合：

1. **轮次内增量落库**：`_collect_fit_ap_optical_round` 新增 `on_success_batch` 回调，`collect_h3c_fit_ap_optical` 传入后每完成 `FIT_AP_OPTICAL_INCREMENTAL_FLUSH_BATCH_SIZE`（10）个成功 AP 即写库一次；检测到取消时立即冲刷未满批；轮次结束时冲刷尾批。整轮结束后的最终落库保持不变（仍按 `_final_fit_ap_optical_rows` 合并复核，重复写入同一观测由仓库层指纹去重，不产生重复历史）。失败行仍在任务收口时写入。
2. **命令边界响应取消**：单 AP 的 3 条命令之间增加取消检查，在途 AP 最多再执行完当前一条命令即退出（连接在 `finally` 中断开），使协作取消能在宽限期内收口到 `_persist_fit_ap_raw_capture`；被取消 AP 已执行的命令部分同步写入逐 AP 原始日志。
3. **仓库层只写变更行**：`AcRepository.replace_fit_ap_optical` 以前每次调用都重写整台 AC 的全部光衰行，增量落库会把它放大成 O(批次数 × 全表)。现只 UPDATE/INSERT 本批变更的键，未触及的既有行不再重写（语义不变：原实现对未触及行写回的也是库中原值）。

强杀 Worker 时损失上界从“整台 AC”缩小为“在途 AP（≤并发数）+ 未满一批（<10 个成功 AP）”；已落库的成功光衰、历史与 `optical_current` 不受影响。

验证（Linux 沙箱、Python 3.11、假设备）：

- 新增回归测试 3 个，修复前全部失败、修复后通过：单 AP 在首条命令后取消即停止且保留部分原始日志；轮次按 2 个一批冲刷（尾批单独冲刷）；整台 AC 集成场景中，第三个 AP 仍阻塞时前两个 AP 已调用落库（直接证明“不等整轮结束”）。
- `tests/test_ac_management.py` 249 项通过；`tests/test_ac_optical_domain_job.py` 8 项通过；`tests/test_trackside_ap_web.py` 91 项通过；轨旁业务快照/优化/运行一致性/作用域与任务中心共 162 项通过。
- Ruff：改动文件 45 项 vs 基线 43 项，多出的 2 项为新增冲刷/写日志处的宽口径异常捕获（与该文件既有风格一致，均有日志记录），无其他新增。
- 未做整链 harness 复测（沙箱测试环境已重建）；未在真实设备、Windows 或 Python 3.13 上验证。

残余限制：强杀时 RawCapture 批次记录仍可能缺失（逐 AP 原始日志文件已即时写入运行目录）；在途 AP 未完成的采集仍会丢失；任务运行期间业务页面可能看到分批更新的光衰行（快照按 revision 读取，不会拼不同版本的数据，但翻页选择可能因 revision 变化而重置）。

---

## N02 · P1 · 已复现：失败过多时任务被判为“协议帧超限/损坏”

**现象**：2000 AP 全部失败（如 AP Telnet 全部连不上）时，任务最终是 `FAILED`，错误码 `WORKER_PROTOCOL_CORRUPTED`，提示“Worker 终态结果超过协议帧限制。”，结果摘要仅剩 191 字节；此时数据库里 2000 条失败行其实已经写入。

**根因**：终态帧携带全部 `failures`/`skipped`/`warnings`；`services/job_center/worker_protocol.py:21` 上限 1 MiB（`ensure_ascii`）。

**实测**：

| 场景 | 终态帧 | 结果 |
|------|--------|------|
| 1000 AP 全失败（消息 318 字符） | 811,825 字节 | 正常 |
| 2000 AP 全失败（消息 138 字符） | 1,261,938 字节 | FAILED |
| 2000 AP 全失败（消息 318 字符） | 1,622,118 字节 | FAILED |

每个失败 AP 约 630–800 字节，阈值大约在 **1300–1900 个失败 AP**。部分成功的大任务也会被同样判失败。

**建议**：终态帧只带计数和前 N 条失败（如 200 条），完整清单写入 DB 或结果文件。

**后续修复（本分支）**：双层处理，完整清单原本已在业务库与会话 `session_meta.json` 中，不新增存储：

1. **源头截断**：`run_trackside_ap_optical_update`（`services/rail_transit/trackside_ap_update_job.py`）对 `failures/skipped/warnings/port_errors/persistence_errors` 只返回前 200 条（`TERMINAL_DETAIL_LIMIT`），并新增 `failures_total/failures_truncated/skipped_total/skipped_truncated/warnings_truncated/port_errors_truncated/persistence_errors_truncated`；既有计数（`failed_count/skipped_count/warning_count` 等）不变，任务详情仍按计数展示，明细列表展示前 200 条。
2. **Worker 兜底收缩**：`background_worker` 写终态帧超限时先调用 `worker_protocol.shrink_event_to_fit` 收缩重发——逐级把列表截断到 50/10/0 条、字符串封顶 4096 字符，事件顶层 `frame_truncated` 记录每个被截字段的原始长度；事件类型、业务终态（`terminal_state`）与全部计数保留，退出码按原结果（成功 0/取消 2/失败 1）。收缩后仍超限（例如单个巨型字典）才维持原有 `WORKER_PROTOCOL_CORRUPTED` 小帧兜底。宿主侧对真正超限帧的拒绝逻辑不变。

验证（Linux 沙箱、Python 3.11、假结果）：

- 新增回归测试 3 个，修复前全部失败、修复后通过：轨旁 handler 对 5000 条失败/2500 跳过/各 500 条告警与端口错误只回 200 条且总数与截断标志正确、终态帧小于 1 MiB；Worker 对 5000 条失败的终态帧收缩后保留 `FAILED` 终态与 `failed_count=5000` 并记录 `frame_truncated["result.failures"]=5000`；不可收缩的巨型字典仍回协议错误帧并返回退出码 1。
- `tests/test_task_center.py` + `tests/test_trackside_ap_web.py`：158 项通过，5 项失败与未修改基线逐项一致（存量环境问题，如 SPA 路由）；`tests/test_wps_trackside_ap_sync.py`、`tests/test_ac_optical_domain_job.py`、三个 job_center 文件共 135 项通过，68 项失败与基线失败集合逐项一致。
- Ruff：改动文件 21 项，与基线 21 项相同（无新增）。

残余限制：任务详情抽屉只能看到截断后的前 200 条失败/跳过明细（完整清单在会话文件与业务库中，当前无单独下载入口）；Worker 收缩会截断包括 `traceback` 在内的超长字符串（仅发生在终态帧原本必然被丢弃的场景）。未在真实设备/Windows/Python 3.13 验证，未重跑整链 harness。

---

## N16/N04 · P1 · 已复现 · 本分支已修复：缺索引 + 逐 AP 全表扫描（旧 F08）

每个 AP 成功后做邻居匹配与光衰写入，多条查询是全表扫描。500 AP 时 Worker 累计读取 1.92 GB，其中 SQLite 1.85 GB：

| 读取量 | 次数 | 语句（摘要） |
|--------|------|--------------|
| 0.37 GB | 500 | MAC 匹配：`devices`/`device_interfaces`/`device_facts` 归一化 MAC（`services/neighbor_matcher.py:388`） |
| 0.36 GB | 500 | `optical_current WHERE site_id=? AND (ap_identity=? OR ap_uuid=?)`（`core/storage/optical_retention.py`） |
| 0.28 GB | 500 | LLDP 反向匹配（`device_lldp_neighbors`） |
| 0.20 GB | 500 | `ap_identity_entities` ⋈ `ap_extension_points` |
| 0.18 GB | 500 | `device_optical_modules WHERE device_uuid=? AND interface_name=?` |
| ≈0.27 GB | >3000 | `PRAGMA table_info(devices)`、`sqlite_master` 结构探测 |

`device_lldp_neighbors`、`device_optical_modules` 上没有索引，逐端口 upsert 也会全扫：5000 AP 时仅交换机落库阶段两张表就分别读了约 29.9 GB 和 15.8 GB。Worker 单任务累计读取：2000 AP **49 GB**，5000 AP **331 GB**（5000 AP 基线仅加了 N15 异常捕获，否则 AC 分支会被跳过）。此前“58 GB 读取”线索量级落在 2000–5000 AP 之间（是否同一现象**待确认**）。

**实验**（[experiment.patch](experiment.patch) + `harness/add_indexes.sql`）：
- 9 个索引（含 MAC 表达式索引）。
- `optical_current` 的 OR 条件改写为 `(site_id=? AND ap_identity=?) OR (ap_uuid=? AND +site_id=?)`。只加索引无效，必须改写。
- MAC 匹配先用索引列 `UNION` 预过滤。

2000 AP：100.0 s → 63.2 s，读取 49 GB → 2.3 GB。5000 AP：369 s → 170 s，读取 331 GB → 8.5 GB。1000 与 2000 AP 下 6 张业务表逐行比较（忽略 ID/时间戳列）差异为 0。
等价性只在合成数据上验证过；合入前仍需覆盖缺 `ap_uuid`、重复 MAC、多局点等边界。剩余最大热点是结构探测，建议按连接缓存。

**正式修复（本分支）**：

- 9 个索引进入正式 schema（`CURRENT_SCHEMA_VERSION` 提升至 `2026.12.22.fit_ap_query_indexes_v1`）：`optical_current(ap_uuid, site_id, side)`、`optical_history(ap_uuid, changed_at DESC, id DESC)`、`device_lldp_neighbors(device_uuid, local_interface)`、LLDP 归一化 MAC 表达式部分索引（`WHERE neighbor_present = 1`）、`device_optical_modules(device_uuid, interface_name)`、`ap_identity_entities(ac_ap_uuid)`、以及 `devices`/`device_interfaces`/`device_facts` 的归一化 MAC 表达式索引（与查询表达式逐字一致）。新库由建表脚本创建；旧库经现有维护路径（备份 + 单事务）以 `CREATE INDEX IF NOT EXISTS` 增量补齐，全部幂等。
- OR 改写落到三处：`optical_retention._current_side_rows`、`ac_repository.list_optical_current`、`list_fit_ap_optical_history`，均改为 `(site_id=? AND ap_identity=?) OR (ap_uuid=? AND +site_id=?)`；`EXPLAIN QUERY PLAN` 实证双分支 SEARCH（`idx_optical_current_ap` / `idx_optical_current_ap_uuid`）。
- `neighbor_matcher.match_neighbor_device` 增加三来源 `UNION` 预过滤，外层原条件复核不变，ambiguous 计数语义不变。
- 结构探测缓存：`device_engineering_read_source` 与光衰历史遗留探测改用 `sqlite_utils.cached_schema_probe`，按 `(数据库文件, PRAGMA schema_version)` 键控——任一 DDL 后自动失效，跨连接复用。

**验证证据**：新增 5 个测试（新库建索引、旧库升级补索引、`_current_side_rows` 跨局点/缺 identity 边界、MAC 三来源预过滤含 ambiguous、探测缓存命中与 DDL 失效）红→绿；消费者集合（database/optical/ac/trackside/neighbor/device/ap_identity/architecture 共 82 文件）修复树 1487 通过 / 51 失败，与基线 `ac380bd` 的 1482 通过 / 51 失败名单逐条一致（+5 为新增测试）；变更文件 Ruff 仅 +1 条与既有 `run_sqlite_with_retry` 同风格的 UP047。

---

## N18 · P1 · 已复现 · 本分支已修复：业务快照计算无人使用的 O(N²) `identity_shadow`

**位置**：`services/trackside_ap_export_service.py:715` 每次生成快照都调用 `TracksideApIdentityShadowService().shadow_rows`；其解析器对每一行线性扫描全部候选（`services/ap_identity/resolver.py:58`、`:224`）。5000 AP 即 2500 万次比较。

**实测**（冷快照加载，对照组把 shadow 换成空结果）：

| AP | 现状 | 去掉 shadow | shadow JSON 大小 |
|----|------|-------------|------------------|
| 500 | 1.05 s | 0.94 s | 0.5 MB |
| 1000 | 1.79 s | 1.62 s | 1.1 MB |
| 2000 | 3.56 s | 2.24 s | 2.2 MB |
| 5000 | **15.05 s** | **6.70 s** | 5.4 MB |

`/rows` 响应中 `identity_shadow` 不分页（2000 AP 时 2.2/2.85 MB；5000 AP 时 5.5/6.1 MB），Renderer 只声明了类型，**从不读取**。任务结束后页面必然触发一次冷加载：5000 AP 经真实接口实测首次 19–20 s、数据变化后约 18 s（缓存命中约 1.3 s），Backend 峰值 RSS 约 700–750 MB；索引对这条路径没有帮助。

**建议**：业务接口不再计算（诊断页按需单独计算）；若必须保留，按 `ap_uuid`/MAC 建字典索引。同时给 `unmatched_online_items`（0.42 MB，不分页）设上限。

**正式修复（本分支）**：

- 快照加载不再计算 shadow：`trackside_ap_export_service` 删除 `shadow_rows` 调用（含其 try/except），改填 `not_collected_trackside_identity_shadow(total)` 轻量标记（`available=False` + 说明 warning，载荷键与原报告一致）。`/rows` 响应随之去掉 5000 AP 时约 5.5 MB 的 unread 载荷，冷加载省去 shadow 的全部计算（调查机实测 5000 AP 约 8.4 s）。
- 解析器字典索引：`ApIdentityResolver` 改为按 9 个策略键空间建索引（ap_uuid、AC 作用域 ap_id/MAC/name、ap_mac、radio_mac、bssid、peer radio），策略顺序、置信度、证据与 ambiguous 语义逐字保留；对同一不可变 candidates 元组用单条目身份缓存复用索引，各 shadow 适配器的逐行循环由 O(N²) 降为 O(N)。本机合成基准（5000×5000）：180.31 s → 0.17 s。
- `unmatched_online_items` 复核：行 DTO 已截断 200 条、OnlineStatusDTO 置空并有专用分页端点、导出工作簿全量属设计内行为，无需再改。

**验证证据**：`test_ap_identity.py` 46 个既有测试原样通过（归一化/作用域/冲突语义不变式）；新增索引缓存切换、Radio 去重/歧义、3000×3000 线性冒烟与「快照加载绝不调用 shadow_rows」共 4 个测试；消费者集合（trackside web/snapshot/statistics/export、AC 身份适配器、光衰 shadow、Mesh shadow、诊断摘要、架构边界共 12 文件）275 通过 / 1 失败，唯一失败为基线同样复现的 Linux 工具平台环境问题；变更文件 Ruff 较基线少 1 条（删除的 BLE001）。

---

## N08 · P2 · 已复现 · 本分支已修复：Raw 归档保存耗时随历史数量线性增长（旧 F01/F03）

`services/raw_capture.py:512` 起，每次 `record_batch` 在跨进程全局锁内先执行 `cleanup()`（`:771`，经 `:671` 逐个 `json.loads` 所有清单），再计算用量签名（`:306`，遍历并 stat 全部局点的全部归档文件）。2000 AP 的单个清单约 3.3 MB（同一批 AP 数据在清单里重复约 3 份），ZIP 约 0.49 MB。

| 已有 2000 AP 归档数 | 单次保存耗时 |
|---------------------|--------------|
| 0 | 0.016 s |
| 10 | 0.27–0.31 s |
| 30 | 0.84–1.0 s |
| 100 | 3.8–4.9 s |

默认保留 30 天 / 50 GB，积累到数百个是正常的。锁是全局的，会同时阻塞其他采集任务的归档。
已合入的 `23c9cd45a`、`49510d958` 消除了批内重复扫描，但没有消除这部分。

**建议**：清理移出保存路径（定时或按阈值触发）；用量用增量索引；清单只保留必要摘要。

**正式修复（本分支）**：

- 自动清理移出每次保存：`record_batch` 在全局锁内先测全局用量，仅当到期（距上次清理 ≥1 小时，以 runtime_cache 标记文件 mtime 判定，跨进程有效）或容量压力（用量+预计写入超过上限，清理结果能改变准入时）才运行完整清理；其余批次只扫本局点 `.zip.tmp`/`*.manifest.json.tmp` 崩溃残留。保留期与容量准入语义不变：删过期仍在阈值窗口内发生，近上限时立即清理后再判准入。清理已测总量经 `_known_global_bytes` 传入，免重复签名扫描（既有签名扫描计数测试 3→2）。
- 清单摘要：manifest 字段重排——`per_ap_integrity`/`context`/`parsed_result_summary` 移到轻量身份字段（capture_id、started_at、ended_at 等）之后；`_cleanup_items` 先读文件头 64 KB 行锚提取三字段，capture_id 与文件名一致才走轻量路径，否则回退全量解析（旧布局、改名文件语义与原实现一致）。
- 批量删除：`cleanup` 删除阶段持全局锁走 `_delete_locked` 无索引更新批量删除，环后重建一次用量索引，替代原逐条删除的每条两次全量签名扫描；公开 `delete()` 语义不变。

**验证证据**：本机合成基准（100 个约 2 MB 清单在场）单次 `record_batch`：基线 1.568 s → 未到期 0.029 s、到期清理（含头解析）0.071 s。`test_raw_capture.py` 29 个全过（含新增到期/容量触发、头解析、两种回退及手动删文件察觉等语义测试）；相关消费者集合（ground unattended raw 生命周期/V2 消费者、replay、raw 注册表审计/迁移、孤儿对账、AC 管理）278 通过 / 1 失败，唯一失败为基线同样复现的 Linux 工具平台环境问题；变更文件 Ruff 与基线一致。

---

## N05 · P2 · 已复现 · 本分支已修复：每个进度事件一次读 + 一次写事务（旧 F05）

每 AP 约 3 个事件（5000 AP 实验运行共 15,277 个）。Backend 读 Worker stdout 时持有 `_service_lock`（`services/job_center/local_process_adapter.py:472`），对每个事件做 `repository.get`（`task_application_service.py:1121` `_persist_event`）再开写事务（`repositories/task_repository.py:428`）；取消请求也要拿同一把锁。单独压测约 1.7 ms、写约 57 KB/事件。连接为 WAL + `synchronous=FULL`（实测 `PRAGMA synchronous`=2，仅初始化时设为 NORMAL），Windows 磁盘上每次提交都要落盘，现场代价可能更高（推断）。5000 AP 运行中 Backend 共写 1.29 GB、用 77 s CPU。

**建议**：按时间窗批量落事件；进度类事件只保留最新值。

**正式修复（本分支）**：

- 进度时间窗合并（`TaskApplicationService._persist_event`）：窗口（1 秒）内首条进度事件立即落库（API 读者 read-your-writes 不变），后续进度只替换内存待合并载荷并立即向实时订阅者广播；窗口到期时下一条事件先冲刷待合并的最新值再落库，任何非进度事件（终态/状态/日志/外部事件）到达前先冲刷。损坏文本事件不参与合并（保持拦截语义）；仓储既有的「相同进度载荷 30 秒采样」继续生效。直播订阅者看到的进度流不变，DB 历史只保留窗口首尾的进度样本，快照滞后 ≤1 秒。
- 任务库连接改 WAL + `synchronous=NORMAL`（`connect_sqlite` 新增默认关闭的 `synchronous_normal` opt-in，仅 `TaskRepository` 启用；既有「默认连接不得全局覆盖同步级别」的诊断测试保持通过）。应用崩溃不丢已提交数据，代价仅操作系统崩溃时可能丢失最后若干事务——与主库既有 WAL+NORMAL 实践一致。

**验证证据**：服务层合成基准（3000 条进度帧喂入同一任务）：9.13 s / 落库 3000 条 → 0.12 s / 落库 2 条，终态快照 `current=3000` 与 COMPLETED 正确。新增 5 个测试（窗口合并 + 首条立即落库 + 实时广播不丢、到期冲刷、外部事件前冲刷、任务库 WAL/NORMAL、opt-in 局部性）全过；消费者集合（task_center 全家桶 14 文件）281 通过 / 45 失败，与基线 `596cb5a` 的 276 通过 / 45 失败名单逐条一致（+5 为新增测试）；AC 管理 + 轨旁 Web 342 全过；变更文件 Ruff 与基线一致。

## N06 · P2 · 已复现：`/ws/tasks` 重复推送（已修复 ✓）

`backend/api/task_router.py:107` 起：实时订阅送出的事件不推进 `last_sequence`，下一轮 DB 轮询会再发一次（`sent_ids` 每轮清空）。实测重复帧从 53（500 AP 慢设备）到 2,120（5000 AP）。Renderer 不按事件 ID 去重，只用事件触发限流刷新，影响主要是带宽与解析开销。

**正式修复（本分支）**：broadcast 的 envelope 不带 DB `sequence`（落库时生成、不回填），故 `/ws/tasks` 改为跨轮按事件 `id` 去重：已发送 id 集合跨轮保留、双路（实时/DB 轮询）发送前统一查记，保留最近 4096 个（订阅队列上限 1000，重复窗口必被覆盖），防内存无界。脚本化协程测试精确复现修复前 `['e1','e2','e2']` 重复帧，修复后各恰一次；`test_task_center.py` + `test_task_socket_snapshot_mode.py` 失败名单与基线逐字一致（5 个既存失败，fixed 多过新测试 1 个），`test_web_host.py` 两边同为 3 失败，Ruff 与基线一致（影响审计 L3）。

## N11 · P2 · 源码确认：组织同步按设备重复加载全站数据（已修复 ✓）

`trackside_optical_collection.py:2072` 每台交换机落库后调用 `AutomaticApOrganizationService.sync`。`auto_ap_organization.py:87` 起，每次都加载全站身份行与车站归属，并在 `BEGIN IMMEDIATE` 内读取整张 `ac_fit_ap_resources`。交换机越多、AP 越多，代价按乘积增长；本次合成数据没有组织主数据，**耗时未量化**。建议任务末尾合并执行一次。

**正式修复（本分支）**：`_persist_result` 不再逐台交换机调用 sync（只落 LLDP 数据）；`collect_trackside_optical` 在任务收尾（写完 session_meta）时若通讯过任一有 LLDP 行的交换机，执行一次全站 `sync(reason="switch_lldp_refresh")`，失败仍只记日志、不影响采集结果（`AUTO_AP_ORGANIZATION_SYNC_FAILED`）。同步每次全站扫描的代价从「交换机数 × 全站」降为「全站 × 1」。新增 3 个编排测试：两台交换机带 LLDP 时只同步一次且为全站范围、无 LLDP 时不触发、同步失败不让任务失败；`test_trackside_ap_web.py` + `test_auto_ap_organization.py` 104 全过、`test_ac_management.py` 252 全过、Ruff 与基线一致。另注：`h3c_collect_service` 的两处单设备 sync（任务外单台调用）不在乘积路径，未改动；`h3c_ac_collect_service` 两处为全站单次调用，亦未改动。

## N14 · P2 · 源码确认 · 本分支已修复：低磁盘时 Raw 归档静默跳过

`raw_capture.py:519` 在剩余空间低于 `min_free_gb`（默认 20 GB）时返回 `{"stored": False, "reason": "minimum_free_space"}`；`h3c_ac_collect_service.py:3059` 丢弃返回值，任务结果和日志都不提示。建议写入任务 warning。

**正式修复（本分支）**：`_persist_fit_ap_raw_capture` 接收 `record_batch` 返回值；当 `stored` 为假且原因为容量类（`minimum_free_space*` / `capacity_limit*`，含写入后复检拒绝）时，映射成用户可见文案（含剩余/已用/上限数值）并双通道提示——任务进度事件（`progress(...)`，6 个调用点全部接线，落入任务日志）与应用日志 `FIT_AP_RAW_CAPTURE_SKIPPED`。`disabled` 为操作者显式关闭，保持静默；未知原因给通用警告而非吞没。

**验证证据**：新增测试覆盖磁盘不足、容量上限、已保存、已禁用四种返回值（warning 仅在前两类出现）；`test_raw_capture.py` 30 全过；消费者集合（AC 管理 + 轨旁 Web + FIT-AP 部分成功 + ground unattended raw 生命周期）358 全过；变更文件 Ruff 与基线一致。

## N17 · P2 · 源码检索确认：单 AP 原始日志无清理（已修复 ✓）

`files/rail_transit/trackside_ap/raw/ac/<run>/` 每次运行为每个 AP 写 `.log` 和 `.jsonl`。自动清理、局点保留期、Raw 归档清理均未引用该目录。5000 AP 每次约 1 万个文件，长期累积。

修复（`h3c_ac_collect_service._cleanup_stale_ac_raw_runs`）：FIT-AP 光衰采集启动时顺带做一次保留期扫描——超过 Raw 归档保留期设置（`diagnostic/raw_capture_retention_days`，默认 30 天）的 run 目录被删除，扫描每小时至多一次（`runtime_cache/diagnostic/ac_raw_last_cleanup` 标记），符号链接与普通文件跳过，清理失败不影响采集（best-effort），删除数记入应用日志 `AC_RAW_RUNS_CLEANED`。正在运行的 run 目录 mtime 为当前时间，不可能落入过期范围。

## N03 · P2 · 源码确认：连接许可持有过久（已修复 ✓）

`h3c_ac_collect_service.py:2847` 获取许可，`:2962` 才释放，期间包含写原始日志和数据库邻居匹配（即 N16 的全表扫描）。这段时间不占设备会话，却占着并发名额。建议断开连接后立即释放。

**正式修复（本分支）**：`_collect_single_fit_ap_optical` 新增幂等 `_release_connection_and_permit()`——命令循环结束后（写原始日志之前）立即断开连接并释放许可；取消/异常路径在写原始日志前同样先释放；`finally` 调同一 helper 兜底。写日志、解析、DB 邻居匹配、结果组装全部在无许可状态下进行，许可持有时间回到「连接建立 + 命令执行」。新增测试用真实信号量验证：写原始日志及两次邻居匹配时许可均已释放（`_value == 1`），且命令在许可下执行、函数返回后许可完好（不超额释放）。消费套件（AC 管理 + FIT-AP 部分成功 + 轨旁 Web）351 全过，Ruff 与基线一致。

## P3 简述

- **N07**：单 AP 日志文件名只含 AP 名（`h3c_ac_collect_service.py:2799`，`write_text`/`"w"`），重试覆盖首轮；归档 ZIP 内仍按 `attempt` 保留。
- **N09**：`h3c_ac_collect_service.py:703` 与 `trackside_ap_update_job.py:85` 各做一次重建（5000 AP 每次约 1.5 s）。末尾那次无异常保护；若届时有其他任务写源表，整个更新任务可能在数据已落库后报失败（与 N15 同机制，**未复现**；该异常路径已随 N15 修复消除，两次重建仍在）。
- **N10**：`_enable_fit_ap_console`（`h3c_ac_collect_service.py:2653`）不占共享许可，命令之间不检查取消（超时可达 30 s）。
- **N12**：`/plan/online-status` 在请求线程内重建快照，频繁变更时可能返回 `TRACKSIDE_AP_SNAPSHOT_UNSTABLE`；UI 测试中耗时 ≤0.24 s（5000 AP 首次），未见问题。
- **N13**：`repositories/device_fact_repository.py:764` 在 `BEGIN IMMEDIATE` 内执行 `DeviceIdentityResolver.resolve_batch`，延长写锁。

---

## 旧清单 F01–F13 在 V1（eba91c7）的状态

仓库中没有定义 F01–F13 的 V1 原始审计；定义取自 `origin/arena/f9e6843e-netconsole` 分支的 `NC-V1-REGRESSION-AUDIT-001.md`（该文件判定的是 V2）。下表是按本次 V1 代码与测试重新判定。

| 旧编号 | 内容 | V1 现状 | 依据 |
|--------|------|---------|------|
| F01 | Raw 捕获 O(N²)/全量扫描 | 部分缓解 | 批内重复扫描已修；历史扫描仍在（N08） |
| F02 | FIT-AP 整批驻留内存 | 部分缓解 | 在途任务已限界；结果行仍整台 AC 驻留内存供任务结果返回，但落库已改为分批增量（N01 已修复） |
| F03 | Raw 重复扫描与校验 | 部分缓解 | 同 F01 |
| F04 | 多层线程池无全局预算 | 部分缓解 | 任务内已有共享许可（500 AP/并发 20 实测同时连接 ≤21）；跨任务无全局预算 |
| F05 | 每 AP 高频事件与写库 | 部分缓解 | 前端已合并刷新；后端仍逐事件事务（N05） |
| F06 | WS 引发 REST 全量刷新 | 基本缓解 | `8ff530dc8` 限流；实测任务期间 REST ≤184 ms |
| F07 | WS 重连传完整结果 | 任务中心已缓解 | `cc36dfc8a` metadata-v1 快照；未带参数的客户端仍全量 |
| F08 | FIT-AP N+1 查询 | **仍存在** | N16/N04 |
| F09 | 取消后不停 | 已修复 | 停止在宽限内收口；超出宽限被强杀时已完成行已分批落库（N01 已修复） |
| F10 | 归档重复压缩校验 | 未复核 | 属地面无人值守，超出 FIT-AP 范围 |
| F11 | Heartbeat/Ping 锁内回调 | 未复核 | 超出范围 |
| F12 | 并发参数语义不一致 | 部分存在 | 页面可选 10–500，实际上限 Windows 64 / 其他 128；交换机、FIT-AP 单独设置键写入但不读取，三者都用设备值 |
| F13 | 任务结果重复解析 | 任务中心已规避 | 列表响应约 1.9 KB，不含结果；详情才返回；旧 `/api/tasks` 未复核（Renderer 不使用） |
