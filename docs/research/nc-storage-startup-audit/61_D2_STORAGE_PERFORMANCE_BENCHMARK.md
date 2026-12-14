# 61｜D2 存储与读取性能基线

状态：`PARTIAL`

## 测量条件

对象是 HZL10 备份中的 immutable SQLite 和 AC Mesh-Link Raw；未创建索引、WAL、候选库或副本。查询在同一台开发机执行多次，以中位数作为 P50。该基线只表示当前备份文件和本机条件，不是发布性能承诺。

## 实测结果

| 操作 | 数据量 | 计划/结果 | P50 |
| --- | ---: | --- | ---: |
| H3C Parser 全量读取 | 4,393 Raw / 1,999,008 Link | 所有文件解析 OK | 15.243 s |
| Online-MR 按 Session 取 100 行 | 1,999,008 Link | `SCAN vehicle_mr_online_links` + 临时 B-Tree 排序 | 约 315.9 ms |
| Online-MR 按时间窗口 | 1,999,008 Link | 同上，未命中时间索引 | 约 315.1 ms |
| Online-MR 按末尾 Snapshot 取页 | 1,999,008 Link | 全表扫描，耗时随 Snapshot 位置增加 | 约 275.5 ms |
| Online-MR 按首个 Snapshot 取页 | 1,999,008 Link | 同一全表扫描但早期结果更快返回 | 约 0.05 ms |

`vehicle_mr_online.sqlite` 备份中的业务 Link 索引为空；仅存在 Pass Event 相关索引和唯一约束。源码 `VehicleMrOnlineStore.initialize()` 声明过 `idx_vehicle_mr_links_snapshot`，但该备份没有，不能通过应用启动自动补建，因为初始化器会写库。

Ground `index.sqlite` 具备若干 `(site_id, ...)` 索引，但本轮查询形状只使用了首列 `site_id`，并对时间/排序使用临时 B-Tree，说明“存在索引”不等于“查询命中完整过滤排序路径”。下一步应先用候选库复核真实查询 SQL，再决定是否调整索引，不触碰备份。

## 结论

当前首要瓶颈不是必须引入 Rust，而是 Online-MR 聚合库缺少与实际查询形状匹配的只读索引、全量 Raw 解析没有分段缓存，以及旧 MESH Catalog 与 AC Mesh-Link Authority 没有统一的 archive adapter。短期建议：

1. 新建只读 Archive Reader，禁止调用写入型 Store/Catalog 初始化；
2. 在独立候选库中验证 Snapshot、`session_id+ac_time`、设备时间窗口索引；
3. 按 Snapshot/时间段加载，并复用有界缓存；
4. 保留 Raw 作为证据，Link/聚合结果作为可重建派生；
5. 先做 SQL/IO/Renderer 分层基线，再决定 Rust 或列式存储。

## 未完成基线

真实 Electron 首屏、Renderer/Backend RSS、CPU、滚动 FPS、ECharts 更新耗时、查询取消释放、并发查询、7/30 天长历史尚未完成；Rust、Arrow、Parquet、DuckDB 工具链不在当前环境中，不能用设计估计替代实测。
