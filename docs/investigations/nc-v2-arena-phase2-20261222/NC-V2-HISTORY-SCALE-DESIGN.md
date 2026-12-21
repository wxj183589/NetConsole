# NC-V2-HISTORY-SCALE-DESIGN — 历史规模与存储成本设计（AR-04）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。参考规模（历史存量，非沙箱实测）：Heartbeat 约 1,127.98 万、Timeline 约 1,148.58 万、Syslog 约 59.23 万、MESH 约 29.74 万，业务数据约 23.45 GB。沙箱实验（E2，Linux 合成库 20 万行紧凑载荷）结果在 §3。

## 一、存储形态决策（不推倒既有正确形态）

- **单表 + 时间序复合索引为基线**：`(entity_id, ts DESC, id DESC)` 或 `(site 内 session, ts DESC, id DESC)` 形态覆盖单设备时序页与会话回放；不预分表。分表/分段仅在单表 >5,000 万行且 VACUUM/索引维护窗口不可接受时按月分段（届时以追加文件 + 统一游标接口隔离，查询层无感）。
- **Raw 与 Facts 分离**：原始报文落 Raw 文件分段（既有 _SegmentWriter 形态）+ SHA 回执；History 表只存事实行（整数实体键 + 紧凑载荷 + provenance 引用），大载荷走 blob 引用并设上限（SCH-24 处置）。
- **降采样为读时策略**：分钟级聚合在查询层按窗计算（D12 丢包上下文口径不变），不另建预聚合表（避免双写与口径漂移）；1,000 万档实测后再评估物化。

## 二、索引与查询形态

| 查询 | 索引形态 | 分页 |
|---|---|---|
| 单设备时序页 | `(device_id, ts DESC, id DESC)` | keyset `(ts,id)` 游标（行值比较） |
| 会话回放（多设备同窗） | `(session_id, ts DESC, id DESC)` | keyset |
| 主备双地址页 | `(device_id, addr_role, ts DESC, id DESC)` | keyset |
| 事件类型过滤 | `(event_type, ts DESC, id DESC)` 按类型单建择一 | keyset |
| 丢包事件定位 | `(device_id, ts)` 窗口 + 事件列 | 有界窗 ±N 分钟（既有上下文口径） |

禁止：`ORDER BY julianday(...)`（NC-AUD-029）；无界 `fetchall`（PERF-17 残留点）；OFFSET 深页（NC-AUD-030）。写入放大控制：每表索引 ≤3（时间序主索引 + 类型索引 + 唯一约束），payload 不入索引。

## 三、沙箱实验结果（E2，可复现）

环境：Linux 沙箱 Python sqlite3，合成表（site/run/ts/event_type/device_uuid/payload 120B），WAL，单事务批量插入 20 万行：**1.99s（约 10.0 万行/秒）**，数据库文件 45.27 MB（含索引）。查询计划：

| 查询形态 | EXPLAIN | 首页面中位（3 次） |
|---|---|---|
| `ORDER BY julianday(ts) DESC` | SEARCH + `USE TEMP B-TREE FOR ORDER BY` | 42.45 ms |
| `ORDER BY ts DESC` | SEARCH 全覆盖索引，无临时 B-TREE | 0.02 ms |
| `ORDER BY ts DESC, id DESC` | `USE TEMP B-TREE FOR RIGHT PART OF ORDER BY` | — |
| OFFSET 199,980 深页（ts 直排） | 索引扫描丢弃前序行 | 12.49 ms（页深 1 万 × 20 行） |
| keyset 页（OR 条件式） |  predicates 展开 | 21.77 ms（本实验写法非最优，行值 `(ts,id)<(?,?)` 为推荐形态，待 S1 复测） |

读法（严格限定）：首页面 42ms→0.02ms 是**合成 20 万行下排序全量 vs 索引序的量级差**，随行数增长发散（排序项 O(N log N) vs 索引 O(log N)）；不得外推为生产倍数。OFFSET 成本随偏移线性增长（页 1 约 0.02ms → 页 10,000 为 12.49ms），keyset 为恒定页成本——结论用复杂度，不用单点倍数。

批量事务参照：单事务 10 万行/秒为量级参照；逐条事务（每事件一事务，NC-AUD-021 形态）在同一机器上通常低 2–3 个数量级（未在本实验直接测逐条值，标记为待测，禁引用具体倍数）。

## 四、WAL 与检查点策略

- 正式库统一 WAL + `wal_autocheckpoint` 按库规模分档（小表默认、事件大表加大阈值并由归档任务显式 checkpoint）；禁止与 shadow 强制 DELETE 的策略混存于同一正式库（策略多轨见 NC-AUD-012 证据面，正式形态须单轨：WAL）。
- 复制/导出前 checkpoint(TRUNCATE) + 删 wal/shm（site_storage 既有实践保留）。
- 磁盘紧张时：暂停压缩（既定约束允许），不暂停 Raw 落盘；以台账水位触发清理（TASK-04）。

## 五、冷热分层与归档

热数据（近 90 天或当前局点活跃窗）在主 History 库；冷数据经归档任务封存为只读段文件 + 索引清单（清单与打包一遍扫描，PERF-21 台账化后），回放接口以统一游标跨冷热两段输出。归档失败禁止标记 READY（既有终态回执纪律保留）。删除策略：保留期清理按窄列分批（NC-AUD-025），禁整表载入。

## 六、规模档设计（与 BENCHMARK-PLAN 共用 harness）

10 万（形态）→100 万（S1：排序/分页/搜索计划断言）→1,000 万（S2：深页与聚合）→5,000 万（S3：写入吞吐与镇定）→1 亿（S4：仅当 S3 证伪单表时验证分段）。每档真值可对账（丢包分母、主备地址、GAP/UNKNOWN 计数）。Windows 低配为 S2 起必选环境。结论纪律：档位通过前不使用任何时延倍数表述。
