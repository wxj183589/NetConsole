# E10 · Heartbeat 丢包明细按结果页读取

**结论：在保持全局统计和响应不变的情况下，仅为返回页读取已有丢包明细。** 本阶段未改 SQLite Schema、索引、数据迁移、硬件执行、缓存或 Rust。云端验证使用合成数据，未接现场或 Windows。

## 实际入口和改动

- `HeartbeatPage.vue`（实时表）和 `OverviewPage.vue`（无显式分页时）；`GroundHistoryPlayback.vue`（归档运行，显式第 1 页、200 项）。`getGroundHeartbeat` → `GET /api/rail-transit/ground-unattended/heartbeat` → `GroundUnattendedApplicationService.heartbeat`。
- 原实现先取全部 MR 的最近丢包区间并转成 Python 字典，再按列车组筛选、排序、分页。计数、统计、筛选和排序只依赖已投影的心跳/IP/列车状态，不读 `loss_events`；唯有最终 DTO 展示需要。
- 改动只移动现有批量 Repository 调用到列车分页后。仍查询所选列车的全部行（按 CW 选中列车时依然返回 CT）、去重 MR 身份、同局点和同运行、清理时间严格大于、每 MR 200 条、按开始时间后以行 ID 降序打破并列。空页不发这条 SQL。全局 IP/丢包计数、状态计数和筛选语义仍在原处；未将统计改成当前页统计。
- 已知并列两个角色、单个 MR 的两个地址、UNKNOWN、历史载荷中的显式 GAP、旧档案无聚合状态和旧客户端连同未知运行的数据语义均不补造；此变更不改 Heartbeat 时间校准或 History V2 的 GAP 规则。相关清理/筛选规则未迁移或重写。

## 同一合成归档对照

起点 `006753f3cd43f5b0cc7564d9dfdc4067c22ac02f`。同一物理 TEST DataRoot，按顺序从原、候选两棵工作树读取。两个模式各一份合成库，54 列车、108 唯一 MR，另外制造一条旧 JSON 存储键不同但逻辑 MR 相同的记录。历史路径首车两 MR 各有 206 条同时间事件，后续 MR 各 7；另外种入清理前、清理恰相等、错站、错运行对照片。两组之间和每组前后核对运行记录、未清理的原事件/快照和清理界线的输入 SHA-256。固定工程投影时钟，**不删减任何响应字段**；包括工程关系修订、状态/统计、时间、序号和全量丢包事件的 HTTP JSON 按字段 canonical SHA-256 比较。

| 真正调用 | 原 SQLite 返回/解码 | 本次 SQLite 返回/解码 | 丢包明细 SQL 原→现 |
|---|---:|---:|---:|
| 历史默认页（50 车） | 1142 | 1086 | 1→1 |
| 第 1 页（1 车，两个身份三个返回行） | 1142 | 400 | 1→1 |
| 第 2 页（1 车） | 1142 | 14 | 1→1 |
| CW + 字面搜索 + UNKNOWN + 仅异常 | 1142 | 400 | 1→1 |
| 旧模式推断（未传 data_mode，第 1 页） | 1142 | 400 | 1→1 |
| 越尾／过滤无结果（分别） | 1142 | 0 | 1→0 |
| 显式上限 200，返回全部 54 车 | 1142 | 1142 | 1→1 |
| 居民实时默认页，无已归档损失 | 0 | 0 | 1→1（限定 MR 108→100） |

上述行数是从指定 SQLite 查询交付、经产品 Repository 解码的行数；不是执行器扫描行数、磁盘物理读、RSS 或耗时。SQL 索引及查询计划未变更；按页缩小 SQL 的 MR 参数集合，不断言同等比例实际加速。日志性能分段将全局统计与分页丢包读取分别计时。

## 复现

使用同一 Python 及已安装依赖。把本变更的测试文件复制入独立的基线工作树（只复制 `tests/test_v2e_heartbeat_page_loss.py`，不复制产品源码）。在两个环境均为 TEST 的条件下串行：

```sh
export NETCONSOLE_E10_SHARED_FIXTURE="$(mktemp -d /tmp/netconsole-e10.XXXXXX)"
printf %s disposable-e10-test > "$NETCONSOLE_E10_SHARED_FIXTURE/.fixture-owner"
(cd "$BASELINE_CHECKOUT" && NETCONSOLE_E10_BASELINE=1 PYTHONPATH="$PWD/src" python -m pytest -s -q tests/test_v2e_heartbeat_page_loss.py)
(cd "$CANDIDATE_CHECKOUT" && PYTHONPATH="$PWD/src" python -m pytest -s -q tests/test_v2e_heartbeat_page_loss.py)
```

比较两端 `E10` 输出（`input_digest` 与每条 `digest`），计数及哈希同时留存在同名 JSON。该临时根仅存合成数据，不复用产品数据根。单独跑候选 pytest 不需要共享路径。其他定向回归为 Heartbeat 状态、归档读取、丢包 tracker、Heartbeat history、V2 产品 Heartbeat（52 项通过），并执行 `HeartbeatPage.test.ts` 和 `GroundHistoryPlayback.test.ts`（26 项通过）。架构门禁 12/12；Ruff 通过。
