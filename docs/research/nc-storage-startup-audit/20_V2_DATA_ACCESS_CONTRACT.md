# Phase D0｜20 V2 数据访问契约

状态：`PASS`（只读契约、隔离适配器和取消/缓存测试）；真实旧数据适配：`NOT VERIFIED`

## 统一查询

类型定义：`apps/desktop_renderer/src/types/historyV2.ts`

```text
source_id, site_id, mr_id, session_id
metric[], start_time, end_time, resolution
cursor, limit
```

`resolution` 当前为 `raw | 1m | 5m | 1h`。时间范围先在适配器/存储层裁剪；`limit` 是返回上限，不是把全量记录读入 Renderer 后再分页。

## 统一点结果

```text
timestamp
metric
value
unit
source_id
data_quality
aggregation_type
raw_ref?
```

事件使用独立 `HistoryV2Event`，包含 `event_id`、`timestamp`、`event_type`、`severity`、`time_semantic`、`source_id`、`raw_ref` 和结构化详情。

## 四个独立适配器

| Adapter | 当前实现 | 后续真实绑定 |
| --- | --- | --- |
| `GroundDataAdapter` | 隔离 Ground fixture | Ground Repository/History Query 的范围读取 |
| `MeshDataAdapter` | 隔离 MESH fixture | MESH 查询服务与 Raw source 定位 |
| `OnlineMrDataAdapter` | 隔离实时 fixture | Online MR query service / bounded realtime snapshot |
| `MrArchiveDataAdapter` | 隔离归档 fixture | archive/session reader + raw segments |

代码位于 `apps/desktop_renderer/src/adapters/historyV2.ts`。业务页面只消费 Adapter 结果，不直接知道 SQLite、Raw 或未来 Parquet 的实现。

## 访问约束

1. 适配器是只读的；当前实现没有写入 API、Schema 或文件。
2. `AbortSignal` 在缓存命中前后均检查，已取消查询返回 `AbortError`。
3. 缓存最多 12 个查询、最多 50,000 个点，并对返回对象做拷贝，避免调用方修改缓存事实。
4. 分辨率降采样保留桶首、最小值、最大值；不插值、不把缺口当作 0。
5. Raw 与结构化点通过 `raw_ref` 关联，派生/聚合结果不成为原始权威。
6. 真实适配器需要复用现有 Service/Repository 的范围查询，而不是先全量读取。

## 调用链

```text
V2 View
  → HistoryV2Adapter.query(query, AbortSignal)
    → storage-layer range query / segmented Raw reader（后续真实绑定）
      → HistoryV2Result(points + independent events + quality + raw_ref)
        → HistoryV2Chart / event detail
```

当前 D0 的调用链在存储层之前由合成隔离 Adapter 终止，真实来源连接和旧查询对账仍为后续门禁。
