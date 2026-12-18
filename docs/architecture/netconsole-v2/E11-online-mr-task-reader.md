# E11 · Online MR 最近会话列表：复用一次请求内的只读 Tasks 连接

**结论：推荐小范围合入，保留兼容路径。** 只改 `OnlineMrQueryService.list_sessions` 的 Tasks 读句柄生命周期，不缓存任务状态或会话列表，不改文件元数据读取、排序、分页、持久化、采集/分析或 Rust。验证为 Linux 云端 TEST，不代表现场、原档案、Windows 或大规模磁盘基准。

## 实际入口和原瓶颈

`OnlineMrAnalysisView / stores/onlineMrAnalysis.ts`、`RailHistoryV2View.vue` → `listRecentOnlineMrSessions` → `GET /api/online-mr/sessions/recent` → `OnlineMrApiFacade.recent_sessions` → `OnlineMrQueryService.list_sessions`。该 HTTP 路径默认取 20 条，可请求 100 条；Service 另支持排序、条件、offset。原列表每个可读 session_meta 都构造完整 DTO，并为了补齐 Task 状态、映射、结束原因及耗时，重新打开同一局点的 Tasks SQLite、查询库表、然后查行。会话目录扫描、路径投影和重复时间解析属于先前实验不同方向：`eb89725ce4adf1714f08ae10798ac535845b9917` 在本云 Git 无对应对象，不把历史实验的数字与本次相加。

## 实现边界

- 每次列表懒开一个只读连接（无有效会话不打开）、结束即关闭；同一任务的行仍按原逻辑逐项读取，原优先级、页和排序不变。每条 SQL 完成便关闭游标，**不持有整列表读事务**。无跨请求句柄、进程业务缓存或持久索引，后续新增归档和任务更新照常读取。
- 同请求内每次读前核对文件设备号/inode，再探测轻量 SQLite schema cookie；DDL 后重新枚举库表。结果返回前再次确认仍是该 DB 文件。文件替换、异常、无法取得稳定文件身份、软链接或路径不可用均切回原单次读取/原缺损语义；不会把损坏任务冒充成功。单会话详情等其他调用仍走原路径。
- WAL 文件组不做物理替换测试，也不新增运行时替换流程：在独立合成 WAL fixture 验证读过程中后续提交和建表可见，另用两个合成 DELETE 模式数据库进行文件级替换（包括发生在具体查询语句后）。保留原缺失、坏库、旧 Tasks-only Schema 的返回；没有改 Schema/迁移或试图修复库文件。

## 同一合成隔离源对照

基线 `c4e47e7fce09dc107516c11f2daf1c3cdee33729`。用真实 FastAPI 产品路由，测试消融臂对每个会话调用原单次读取路径，候选臂复用连接；同一组 JSON、同一 Tasks 数据库和模拟时钟，比对完整请求响应体（未排除字段）。720 个有效会话，另有各 1 个坏、缺元数据的会话。并列时间、旧缺时间、MR 名称及过滤、页重叠、错站、任务映射优先级、现场数据禁止读、运行中追加与状态更新均纳入。Service 的 offset/条件对照并不冒充 HTTP 参数。两种模式都保留全部 720 次业务投影；不声称改为分页前只读 N 个会话。

| 默认 20 条接口每次 | 原 | 候选 |
|---|---:|---:|
| session_meta 读取尝试 | 722 | 722 |
| 完整会话 DTO 构造 | 720 | 720 |
| Tasks SQLite 打开 | 720 | 1 |
| sqlite_master 库表枚举 | 720 | 1 |
| 任务映射 SELECT | 720 | 720 |
| 任务状态 SELECT | 361 | 361 |
| SQLite schema_version PRAGMA（不计连接初始化） | 0 | 720 |

因新增轻量 cookie 核对，不能把 SELECT/PRAGMA 总语句数报告成减少；减少的是打开/连接初始化和反复 schema 目录枚举。在共享云机按同一默认页 ABBA 两轮计壁钟/进程 CPU；4+4 次的壁钟中位数 **367.97 → 73.36 ms**、进程 CPU **362.57 → 72.91 ms**；只作合成热读辅助，不能外推 P95/P99 或真实归档。精确计数、完整响应 SHA 和辅助样本见同名 JSON。

## 复现

项目已有依赖、合成临时目录：

```sh
PYTHONPATH="$PWD/src" python -m pytest -s -q tests/test_v2e_online_mr_list_task_reads.py
python scripts/architecture/run_all.py
(cd apps/desktop_renderer && ./node_modules/.bin/vitest run src/api/onlineMr.test.ts src/stores/onlineMrAnalysis.test.ts)
```

新 E11 验证通过，另 Python 回归 42 通过；4 个旧 `test_online_mr_web_status_api.py` 用例均在 `create_app` 阶段因未注入 Linux 平台支持的 iperf3 路径报错，未到响应路径。E11 自己在隔离 TEST 注入空交通服务，实际路由仍正常。架构门禁 12/12、Ruff 通过；Vue/API/store 12 项通过。

## 集成决策：仅保存独立候选

候选 `76cbfff359ed3051f6120ec1b3c62678c833b32c` 独立保留，未改产品默认。Linux 实验的普通替换与 WAL 观测不足以保证 Windows 上会话列表期间保留 SQLite 句柄不会阻塞任务库替换；路径两次 inode 检查不等价于核实已打开句柄的文件身份，不能排除打开附近路径 A→B→A。4 个交错 HTTP 时间样本不构成尾延迟、低配或现场验收。保留实验可供后续真正跑 Windows 更换与恢复协议后复核。
