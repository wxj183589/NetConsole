# Phase C｜14 Startup Root Cause

状态：`PARTIAL`：合成路径已实测并完成相对归因；真实 Electron/Authority 数据归因仍 `NOT VERIFIED`

## 观测事实

在相同进程、相同合成 fixture、每项 5 轮的结果中，large 规模 P95 为：

1. MESH catalog backfill：`78.212 ms`；
2. Online MR session list：`50.001 ms`；
3. Quick Ping manifest restore：`34.447 ms`；
4. Ground repository initialize：`7.237 ms`；
5. devices.db initialize：`8.031 ms`；
6. raw NDJSON sequential scan：`1.466 ms`。

small MESH 的 `241.688 ms` 是固定创建/初始化成本主导的异常点，不能外推为规模线性增长。

## 根因解释（按证据强度）

### P1：MESH 首次目录回填跨 profile/source DB

`MeshCatalogIndexService._rebuild` 需要枚举 profile、打开每个 profile 的 index DB、读取 `source_files`，再更新 catalog。合成数据中它始终是最重操作；这与 Phase A+B 的静态调用图一致。当前已增加 profile/source/detail 计数，但还没有将首次页面与 Renderer ready 做完整链路分离验收。

### P1：Online MR 列表是目录全扫描 + metadata 读取 + Python 排序

`OnlineMrQueryService.list_sessions` 仍枚举所有 session directory、读取每个 `session_meta.json`，排序后再分页。10→50→200 sessions 时 P95 从约 3→12→50 ms，说明增长来自目录/metadata 工作集，而不是 limit=25 本身。新增的 `session_dir_count`、`metadata_reads`、`metadata_bytes` 和 sort duration 可直接验证这一点。

### P1：Quick Ping 恢复仍扫描全部 manifest

`QuickPingService._restore_runs` 先读取有限 SQLite run，再扫描 `quick_ping/*/runs/*.json`。10→50→200 manifests 时 large P95 上升到 `34.447 ms`。本 fixture 的 manifest 都是已完成态，因此没有产生 interrupted recovery write；真实活动 run 的回写和锁等待仍未测量。

### P2：devices/Ground schema 初始化不是本 fixture 的主瓶颈

已有数据库上的 `Database.initialize` 和 Ground repository initialize 在本轮约 7–10 ms P95。profile 已拆出 additive updates、backfill、integrity、commit 等阶段，但这不能外推到真实旧 schema、WAL 状态、锁竞争或多局点数据。Phase A+B 所述的真实风险仍需独立授权数据验证。

## 不应作出的结论

- 不能把 MESH/Online MR/Quick Ping 的合成耗时直接写成正式启动 SLA；
- 不能据此删除 manifest、raw、parsed DB 或任何 UNKNOWN 数据；
- 不能据此替换 SQLite 或引入新的运行时存储依赖；
- 不能把“构造服务成功”当成 Electron、Renderer、安装态功能验收通过。

## 当前最小根因模型

```text
Backend ready 前：devices/Ground schema + recovery/index work
首查询附近：MESH catalog backfill + Online MR directory scan
随历史目录增长：Quick Ping manifest scan + recovery write
```

下一阶段应验证边界：把 MESH backfill 完全移出首屏、给 Online MR 建立受控 session catalog、把 Quick Ping 恢复限定到 active/incomplete 集合，并分别测量真实授权隔离根的 cold/warm/Electron 端到端数据。
