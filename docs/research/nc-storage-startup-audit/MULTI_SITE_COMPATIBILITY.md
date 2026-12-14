# D2.1.1｜多局点数据兼容性与隔离结论

更新时间：2026-12-12

状态：`PARTIAL`。资产盘点和服务层兼容修复已完成；真实 Electron 的所有页面、站点切换、滚动和长时运行尚未完成。

## 1. 结论先行

新数据根实际有 9 个局点，但只有 `hzdt-09`、`hzl10`、`宁波地铁12号线` 同时具备可识别的 AC Mesh-Link Raw 快照和 Online-MR SQLite。其余局点虽然也有 `vehicle_mr_online.sqlite`，但没有 AC Mesh-Link Raw 快照；其中 7 个局点另有旧 `mr_raw_mesh` Catalog/SQLite，不能把 Online-MR 聚合结果冒充 AC Mesh-Link。

本轮已完成三项公共边界修复：

1. Archive Reader 只在 AC Mesh-Link Raw 快照存在时报告 `available=true`；缺失时明确返回 `SOURCE DATA UNAVAILABLE`，并提示 Online-MR 不作为 AC Mesh-Link。
2. History V2 的 Archive `site_id`、`source_id` 和 Reader 页面缓存身份不再硬编码 HZL10；缓存身份包含局点、来源合同、Schema 合同和数据库文件 revision。
3. Site Context 改变时主动取消旧请求、清空旧结果并重新加载；默认时间窗口使用当前时间，不再固定为历史测试日期。

## 2. 兼容性矩阵

| 检查项 | 真实证据 | 结论 | 处理 |
| --- | --- | --- | --- |
| 局点是否相同 Schema | devices 表 72–94；Ground 27/44/45/缺失；MESH Catalog 1/4/7 表 | 不成立 | Adapter 按来源和列合同处理；缺失模块返回无数据 |
| 局点是否都有设备数据 | `devices` 0–122 行；H4 A/B 仅 1–2 行 | 不成立 | 页面不能把空库当加载失败，也不能填充设备 |
| Online-MR 是否等于 AC Mesh-Link | 9 个局点有 Online-MR 文件，只有 3 个有 AC Raw | 不成立 | Reader 加 Raw 来源门禁，旧 MESH 保持独立 |
| 设备 ID 是否全局唯一 | 数据按站点目录隔离，站点字段/UUID 结构有差异 | 不可假设 | 查询、缓存、展示身份均带 `site_id`；跨站点不做模糊合并 |
| 时间格式是否一致 | `YYYY-MM-DD HH:MM:SS`、ISO `+08:00`、毫秒时间戳字符串并存 | 不成立 | 按字段解析；不跨局点继承时间范围；空范围显示无数据 |
| 可选采集模块是否都启用 | Heartbeat 仅 3 个局点路径命中，Quick Ping 仅 2 个，Syslog 仅 2 个 | 不成立 | 模块能力矩阵驱动状态，`NOT AVAILABLE` 不伪造 0 |
| 数据源切换是否保持身份 | 前端原 Archive `source_id` 固定含 HZL10 | 曾有缺陷 | 已绑定 Active Site；新增布局回归测试 |
| Reader 缓存是否隔离 | 原页面/Reader 组合没有完整的站点来源合同；A/B 回归测试验证同 ID 不串数据 | 风险已收口；实机未验证 | Key 加 site/source/schema/file revision；不清空全局缓存掩盖问题 |
| Schema 版本是否污染缓存 | 当前 Online-MR 业务索引合同显式版本化 | 风险已收口；实机未验证 | `_SCHEMA_CONTRACT` 纳入 Reader cache identity |

## 3. 代码层变更

### 3.1 AC Mesh-Link 来源门禁

`AcMeshLinkArchiveReader` 现在同时检查：

- `parsed/vehicle_mr_online.sqlite` 存在、非符号链接；
- `ac_mesh_link/snapshots/<session>/raw/mesh_link_raw.log` 至少有一个可识别快照目录。

仅有 Online-MR SQLite 而无 Raw 归档时：

- `source.available = false`；
- `snapshot_count/link_count = 0`，不泄露其他来源的计数；
- `legacy_mr_raw_mesh_available` 仍单独报告，便于 UI/诊断区分旧 MESH；
- `list_snapshots`、`list_links`、`get_link` 抛出同一来源不可用错误。

这修复了 `宁波地铁1号线`、`宁波地铁6号线`、`宁波地铁10号线` 和 H4 A/B 等局点被错误报告为 AC Mesh-Link 的问题。`宁波地铁12号线` 仍可用，但 `raw_snapshot_count=755` 与 Online-MR Snapshot 5,694 不相等，前端必须保留“归档不完整/缺口”语义。

### 3.2 缓存和站点身份

Reader Link page cache 的身份现在为：

```text
(site_id, AC_MESH_LINK_ARCHIVE, schema_contract, database_size, database_mtime_ns,
 snapshot_id, time_range, peer, AP, status, query, page, page_size, cursor)
```

这不是内容哈希，也不是数据库快照；文件 revision 只用于避免同一进程内读到不同文件版本的旧页。正式运行仍应在数据 Authority 上遵循应用的 revision/一致性协议。

History V2 的 Archive 查询使用 Active Site Context 生成 `site_id/source_id`，并监听站点变化取消旧请求。站点切换时不复用旧局点结果。

### 3.3 公共组件边界

`V2PageHeader`、`V2QueryToolbar`、`V2StatusStrip`、`V2VirtualDataList`、`ContextPanel`、`HistoryV2Track` 和 `HistoryV2TimeNavigator` 仍只承担展示/交互。局点能力、来源语义、缺失模块和 Raw reference 由 Adapter/Reader 提供；没有把 Ground、旧 MESH、AC Mesh-Link 和 Online-MR 强行合并为一个业务 Adapter。

## 4. 自动化验证

已通过：

- `tests/test_ac_mesh_link_archive_reader.py`：4 passed；包含同设备/同 Link ID 在两个局点下的缓存身份隔离和无 Raw 来源门禁。
- Renderer 定向 Vitest：13 passed，覆盖 History V2 Adapter、Archive source identity 和页面布局/Active Site 绑定。
- `pnpm exec vue-tsc --noEmit`：PASS。
- 变更 Python 文件 Ruff：PASS。
- 9 个真实局点 immutable Reader 交叉验证：3 个 `available=true`，6 个明确 `SOURCE DATA UNAVAILABLE`；未写入源库。

未完成：

- 真实 Electron 站点切换与三窗口尺寸验收：`NOT VERIFIED`；
- 真实 Renderer RSS/CPU/FPS/滚动/图表更新：`NOT RUN`；
- 正式 Online-MR 索引迁移：`NOT AUTHORIZED / NOT RUN`；
- 旧 `mr_raw_mesh` 的完整回放：`BLOCKED`，各局点 Catalog 结构不一致且本轮没有把它接入 AC 页面。

## 5. 兼容性实施准则

后续适配应遵守：

1. 先用 `site_id + source_type` 解析能力，不通过文件名猜模块。
2. 先检查表/列合同，再做分页和聚合；缺少可选表只报告该模块不可用。
3. 站点、来源、Schema、查询时间和过滤条件共同组成缓存身份。
4. 空数据、源缺失、Schema 不支持、真实读取失败必须使用不同状态，不把它们都转成空数组。
5. 没有 AC Raw 时不显示 AC Mesh-Link 数量；有旧 MESH 时单独标为 `MR_RAW_MESH`。
6. 不把一个局点的时间范围、设备身份、缓存结果或默认过滤条件带到另一个局点。
