# D2.1.1｜多局点性能基线矩阵

更新时间：2026-12-12

状态：`PARTIAL`。已完成真实 SQLite 只读查询基线；Electron 首屏、滚动、FPS、RSS、图表更新和长时间站点切换尚未采集。

## 1. 测量方法

本轮对新数据根中的真实 Online-MR SQLite 做直接只读测量，不使用合成记录、不复制完整 Site、不执行索引迁移。每个查询用 `mode=ro&immutable=1` 重新连接，重复 7 次，报告中位数 P50 和线性插值 P95。SQLite 执行前设置 `PRAGMA query_only=ON`。

查询场景对应当前 Reader 的关键路径：

1. 最近 30 个 Snapshot；
2. 最近 Snapshot 的 Link `COUNT(*)`；
3. 最近 Snapshot 的首屏 100 条 Link。

这些结果是数据库层基线，不等同于 Electron 首屏或最终用户感知延迟。源库中的 `EXPLAIN QUERY PLAN` 记录用于判断是否发生全表扫描。

## 2. 真实数据规模分层

| 层级 | 局点 | 数据规模/模块特征 | 选择理由 |
| --- | --- | --- | --- |
| 小 | `hzdt-09` | 2,315 Link、74 Snapshot；AC Raw 74；Ground/Heartbeat/Quick Ping 有数据 | 小型但来源完整的有效 AC 数据 |
| 中 | `宁波地铁12号线` | 160,156 Link、5,694 Snapshot；AC Raw 755；同时有旧 MESH | 中型、混合来源和 Raw 不完整 |
| 大 | `hzl10` | 1,999,008 Link、4,393 Snapshot；AC Raw 4,393；23.447 GiB | 最大且 AC 归档完整的对照 |

补充：`宁波地铁6号线` 有 72,912 Online-MR Link 但没有 AC Raw，因此只用于“来源缺失”检查；不能纳入 AC 页面性能 PASS。

## 3. SQLite 查询性能

单位：毫秒；每项为 7 次 immutable 只读执行的 `P50 / P95`。

| 维度 | 小：`hzdt-09` | 中：`宁波地铁12号线` | 大：`hzl10` | 观察 |
| --- | ---: | ---: | ---: | --- |
| Snapshot 最近 30 条 | 0.24 / 0.39 | 1.77 / 1.88 | 1.54 / 1.75 | Snapshot 数量不是当前主要瓶颈 |
| 最近 Snapshot `COUNT(*)` | 0.57 / 0.66 | 28.76 / 29.17 | 281.84 / 283.78 | Link 全表扫描随 Link 数量明显增长 |
| 最近 Snapshot 首屏 100 条 | 0.61 / 1.26 | 28.27 / 28.52 | 282.60 / 290.12 | 当前分页路径包含 count 与过滤扫描 |

三个局点的以下查询计划均确认 `SCAN vehicle_mr_online_links`：

```sql
SELECT COUNT(*) FROM vehicle_mr_online_links WHERE snapshot_id = ?;
SELECT ... FROM vehicle_mr_online_links WHERE snapshot_id = ? ORDER BY id LIMIT 100;
```

这与此前独立候选库的 D2.1 结果一致：在隔离副本建立复合索引后，HZL10 相关查询 P95 降到约 0.3 ms；正式数据根本轮没有写入，不能把候选库结果宣称为正式迁移结果。

## 4. 按用户要求的性能矩阵

| 维度 | 小数据局点 | 中等数据局点 | 大数据局点 | 状态/证据 |
| --- | --- | --- | --- | --- |
| 首屏加载 | 数据库层 0.61 ms；Electron 未测 | 数据库层 28.27 ms；Electron 未测 | 数据库层 282.60 ms；Electron 未测 | `PARTIAL` |
| 查询 P50/P95 | 0.57/0.66 ms（count） | 28.76/29.17 ms | 281.84/283.78 ms | `PASS`（SQLite 只读基线） |
| 分页 | 首页 0.61/1.26 ms | 28.27/28.52 ms | 282.60/290.12 ms | `PASS`（Reader 关键路径） |
| 滚动 | 未执行 | 未执行 | 未执行 | `NOT RUN` |
| 图表更新 | 未执行 | 未执行 | 未执行 | `NOT RUN` |
| RSS | 未执行 | 未执行 | 未执行 | `NOT RUN` |
| Site 切换 | 自动化请求取消/重载契约已覆盖；Electron 未执行 | 同左 | 同左 | `PARTIAL` |

## 5. 性能判断

### 已确认的共同瓶颈

- Link 列表分页先做 `COUNT(*)`，再按 `snapshot_id` 查询；真实源库没有对应业务索引，导致大局点约 283–290 ms 的全表扫描。
- Snapshot 查询本身低于 2 ms，优先级低于 Link 过滤/计数。
- 站点切换的旧结果风险来自身份和取消边界，不是简单“清空所有缓存”可以解决的性能问题；已在 Reader key 和 View watcher 收口。

### 适用范围

- Query/caching 的 `site_id + source + schema + file revision` 隔离适用于所有局点。
- Link 复合索引只适用于存在对应表/列合同的 Online-MR 数据；不能对缺失 AC Raw 的局点自动创建 AC 归档。
- `mr_raw_mesh` 仍需独立 Adapter 和独立性能矩阵，不能把 AC Link 的索引结论外推到旧 MESH SQLite。

### 暂不引入 Rust 或列式存储

当前最大已确认瓶颈是 SQLite Link 查询路径缺少索引，而不是 Parser/Renderer 计算。先完成维护授权、隔离迁移、完整性检查、回滚和重启验证；在没有 Electron CPU/RSS/FPS 证据之前，不引入 Rust、Arrow、Parquet 或 DuckDB 作为猜测性解决方案。

## 6. 下一次实测入口

在明确的安全 Authority 下，使用同一组小/中/大局点执行：

1. Electron 首屏到结果可见；
2. 30 秒滚动和虚拟列表帧率；
3. 1m/5m/15m 三分辨率图表更新；
4. Site A → Site B → Site A 切换，核验结果和缓存身份；
5. Backend/Rendere RSS、CPU、取消响应；
6. 只对隔离 candidate 评估索引迁移，不把正式数据根作为实验场。
