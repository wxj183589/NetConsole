# NetConsole 旧版｜存储架构与启动性能深度审计 Phase A+B

审计状态：`PARTIAL`

本审计只覆盖旧版 `D:\study\NetConsole-Workspace\NetConsole`。未读取、未分析、未修改 NetConsole-Next；未连接设备，未访问正式数据根，未修改产品代码、Schema、数据库或用户工作区。

## 结论先行

1. **启动的首要风险是同步初始化链过长。** Electron 等待 Backend；Backend 在 `application_building` 阶段同步执行升级恢复、活动局点解析、活动 `devices.db` 初始化/兼容检查，并在启用 Ground 时同步构造 Ground Repository、AP Identity 服务和 Supervisor。`Database.initialize()` 可能进入 WAL 初始化、`BEGIN IMMEDIATE`、增量 DDL/backfill、完整性检查和 WAL checkpoint。它们均位于可观测的 Backend ready 之前，当前没有按子阶段拆出实际耗时。
2. **存储注册表门禁当前失败。** `python -m scripts.architecture.check_storage_registry` 报告 15 个未注册点、0 个 waiver。维护脚本中有若干启发式误报，但 `device_lldp_incidents`、`device_lldp_incident_actions`、`store_identity`、`ingested_segment`、`minute_fact` 等运行时表缺少明确注册证据，应优先补齐。
3. **Quick Ping 恢复路径不是严格的 Recent 500 读取。** 构造服务时同步清理 `**/*.part`，恢复 SQLite 中最多 500 条后仍扫描全部 `quick_ping/*/runs/*.json` manifest，再排序、去重、回写中断状态和恢复事件。历史目录增长会把启动 I/O 与业务运行恢复耦合。
4. **Raw、压缩、索引、解析库和投影之间存在有意但未完全量化的空间放大。** 设计上 Raw 是证据源，SQLite 是索引/当前态/结构化事实，解析库和 catalog 是可重建或加速层；但 Ground Raw + GZIP 原件保留、MESH 多级 SQLite、Online MR raw + parsed + metadata、Quick Ping manifest + SQLite 统计均需按来源身份和生命周期做容量核算，不能直接删除任何一层。
5. **首屏查询存在“存储层未分页”的静态风险。** Online MR 列表遍历全部 session metadata 后在 Python 切片；MESH 首次查询会调度 catalog backfill，后台遍历 Profile、aggregate 和 source detail。它们不一定阻塞 Backend ready，但会争用首屏 I/O；TEST 模式下 MESH backfill 还可能同步执行。

## 当前可引用的性能事实

| 证据 | 结果 | 口径 |
| --- | --- | --- |
| 旧版 changelog | HZL9/HZL10 隔离副本暖缓存新进程启动各重复 5 次；HZL10 交互时间 P50 `5.12 s`，Phase 2 为 `16.40 s` | 历史证据，不是本轮复测；空 DataRoot、SQLite 冷缓存、六小时长稳和正式制品仍未验收 |
| Ground SQL 深度画像 | synthetic fixture 60 次迭代；Quick Ping query P95 wall `2.586 ms` | 仅合成隔离库，不等于真实启动 |
| Ground Heartbeat Phase 2.1 | 800 IP 汇总刷新 P50/P95 `145.706/434.091 ms`，最大 `6095.569 ms` | 隔离回环持续负载；不是启动基线 |
| HZL10 Storage V2 样本 | Heartbeat NDJSON `17,121,201,451 B`，Timeline JSONL `8,733,089,038 B`，Ground SQLite `2,453,962,752 B` | 既有用户提供副本的历史盘点；不代表当前正式/开发根总量 |

## Top 5 问题

| 优先级 | 问题 | 证据 | 影响 |
| --- | --- | --- | --- |
| P0 | 存储注册表与运行时存储不闭合 | 注册表架构检查 15 findings | 不能安全证明所有库/表的 authority、保留、备份和回收边界 |
| P1 | 活动局点数据库初始化在 Backend build 前同步执行 | `api/main.py` 活动局点初始化；`database.py` `initialize()` | 冷缓存、Schema 检查、backfill 或锁等待直接延迟 health/ready |
| P1 | Quick Ping 启动扫描全部历史 manifest | `quick_ping.py` `_restore_runs()` | 历史运行数增长会放大启动读取；并可能产生恢复写入 |
| P1 | Ground 构造同时初始化数据库与 AP Identity index | `api/main.py`、`supervisor.py` | Ground 功能开关把额外磁盘 I/O 合并到启动关键路径 |
| P2 | Online MR/MESH 首次列表未完全依赖存储层分页 | `online_mr/query_service.py`、`mesh_catalog_index_service.py` | 首屏或首查询可能扫描大量目录/解析库并争用 I/O |

## 是否需要更换存储引擎

**当前不建议直接更换 SQLite 或引入新的存储引擎。** 现有主要问题首先是 authority/registry 缺口、启动阶段边界、历史扫描和重复投影未量化，而不是已经证明的 SQLite 能力上限。应先完成可复现的 cold/warm、数据规模、磁盘 I/O、锁等待和查询计划基线；只有在单库容量、并发写入或查询模型被实测证明无法满足目标后，再评估专用列式历史层或外部分析引擎。

## 交付与限制

- 新增本目录 11 份只读审计报告；没有产品代码或 Schema 修改。
- 未创建 Git Commit，未 Push，符合本任务明确的审计约束。
- 本轮定向测试：`49 passed in 10.69s`。
- Workspace layout 检查为 `FAIL`，原因是既有未纳管目录/外部 worktree 等历史状态；本轮未清理。
- 实际正式/开发数据根占用、SQLite `dbstat`/`EXPLAIN QUERY PLAN`、当前 cold/warm 五轮启动复测：`NOT RUN / BLOCKED BY DATA-SAFETY-SCOPE`。

