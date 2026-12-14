# D2.1.1｜多局点真实数据驱动优化报告

更新时间：2026-12-12

任务状态：`PARTIAL`

本报告是 D2.1.1 的多局点补充，不替代原 D2.1.1。目标是让旧版 NetConsole 的数据读取、历史分析、实时采集和公共交互组件面对不同局点、不同 Schema 和不同数据规模时保持来源清晰、缺失可解释、缓存不串用。

## 1. 本轮交付

新增文档：

- `MULTI_SITE_DATA_INVENTORY.md`：9 个局点的文件、目录、SQLite、模块、Schema、记录、时间范围和 WAL/SHM 盘点；
- `MULTI_SITE_COMPATIBILITY.md`：来源边界、Schema 差异、可选模块、站点作用域和缓存隔离结论；
- `MULTI_SITE_PERFORMANCE_MATRIX.md`：小/中/大真实数据局点的 SQLite 查询基线和未完成 Electron 指标；
- 本报告：优化、验证、风险和下一阶段建议。

代码改动集中在：

- `src/netconsole/services/ac/mesh_link_archive_reader.py`：AC Raw 来源门禁、无数据状态、站点/来源/Schema/文件 revision 缓存身份；
- `src/netconsole/backend/api/ac_mesh_link_router.py`：归档查询异常统一为可解释的 API 错误；
- `apps/desktop_renderer/src/adapters/historyV2.ts`：Archive source identity 使用当前查询局点；
- `apps/desktop_renderer/src/views/rail-transit/RailHistoryV2View.vue`：绑定 Active Site、站点切换取消旧请求并重载、默认时间不固定到历史日期；
- 对应 Python/Renderer 定向回归测试。

## 2. 最重要的真实发现

### 2.1 9 个局点并不等于 9 个 AC Mesh-Link 数据集

9 个局点目录均实际存在且可读。只有以下 3 个局点同时满足 AC Mesh-Link Reader 的来源合同：

| 局点 | Online-MR Snapshot | Online-MR Link | AC Raw Snapshot | 结论 |
| --- | ---: | ---: | ---: | --- |
| `hzdt-09` | 74 | 2,315 | 74 | AC Archive 可读 |
| `hzl10` | 4,393 | 1,999,008 | 4,393 | AC Archive 可读 |
| `宁波地铁12号线` | 5,694 | 160,156 | 755 | AC Archive 可读但 Raw 不完整 |

`sxl1`、`宁波地铁1号线`、`宁波地铁6号线`、`宁波地铁10号线`、杭州地铁 4 号线 A/B 虽有 Online-MR SQLite 或旧 MESH 文件，但没有 AC Raw 快照。Reader 已不再把这些 Online-MR 数字冒充 AC Mesh-Link。

### 2.2 以前的 HZL10 假设确实泄露到了 UI 身份

History V2 Archive 查询原来在页面中固定生成 HZL10 的 `site_id/source_id`。这会在切换局点时造成来源身份错误，甚至让结果与当前局点不匹配。本轮改为 Active Site Context，并增加页面源码契约测试和 Adapter source identity 测试。

### 2.3 真实数据库瓶颈是 Link 全表扫描

代表性局点的 Link 查询计划都为全表扫描。最近 Snapshot 首页 100 条的只读 P95：

- `hzdt-09`：约 1.26 ms；
- `宁波地铁12号线`：约 28.52 ms；
- `hzl10`：约 290.12 ms。

候选库索引方案已经在 D2.1 隔离副本得到约 0.3 ms P95，但正式真实数据根没有执行索引迁移。本轮只把公共查询和缓存边界准备好，没有越过数据维护授权。

## 3. 优化决策

### P0：公共来源适配层

已完成：

- 以 `site_id` 和实际 Raw/SQLite 来源判定能力；
- 缺少 AC Raw 时返回明确无数据状态；
- `mr_raw_mesh` 与 AC Mesh-Link 保持独立；
- 查询错误、来源缺失、空库和真实读取异常不再混为成功空数组。

适用于所有局点，不会因 `hzl10` 的完整数据而污染空数据局点。

### P0：缓存隔离和站点切换

已完成：

- Reader cache identity 包含站点、来源合同、Schema 合同和文件 revision；
- Archive source identity 不再使用固定 HZL10；
- Site Context 变化时取消旧请求，清空结果并重新加载；
- 页面默认查询结束时间使用当前时间，避免把新数据根固定到历史测试窗口。

这不是通过清空全局缓存解决问题，而是使缓存键与数据身份一致。自动化 A/B 站点回归已经证明同一 Link ID 不会从 Reader page cache 串到另一个局点；真实 Electron 站点切换仍待验收。

### P1：Link 索引与分页

建议下一步在明确维护授权下对 candidate 进行：

1. `snapshot_id` 分页索引；
2. `ac_time + id` 时间范围索引；
3. Peer/AP 过滤索引；
4. Integrity/FK/唯一约束检查；
5. 应用停止、WAL/SHM 处理、重启读回和回滚验证。

不能直接对 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 或本次新数据根执行正式索引迁移。

### P1：Schema/模块能力矩阵

建议把本轮资产盘点沉淀为 Adapter capability contract：

- `GROUND`：目录/数据库/表集合/时间范围；
- `HEARTBEAT`、`QUICK_PING`、`SYSLOG`：按实际目录和表检查；
- `AC_MESH_LINK_ARCHIVE`：必须有 Raw snapshot + Online-MR 合同；
- `MR_RAW_MESH`：必须单独检查 Catalog 版本和 Session 文件；
- `DEVICES/LLDP/OPTICAL`：按列名合同读取可选扩展字段。

公共组件只消费 capability 和标准化 Adapter 输出，不通过 `if site == ...` 写局点特例。

## 4. 验证结果

| 验证项 | 结果 | 证据 |
| --- | --- | --- |
| 9 局点存在性/文件元数据 | `PASS` | `MULTI_SITE_DATA_INVENTORY.md` |
| 9 局点 SQLite immutable 读取 | `PASS` | 站点 Reader 交叉验证、Schema 盘点 |
| AC 来源门禁 | `PASS` | 3 个可用、6 个明确不可用；无来源冒充 |
| Reader 缓存站点隔离 | `PASS` | `test_reader_cache_identity_is_site_and_file_revision_scoped` |
| 无 Raw 时不冒充 AC | `PASS` | `test_reader_does_not_treat_online_mr_as_ac_mesh_without_raw_archive` |
| Renderer Adapter/View 定向测试 | `PASS` | 13 tests passed |
| `vue-tsc` | `PASS` | `pnpm exec vue-tsc --noEmit` |
| Ruff | `PASS` | 变更 Python 文件 |
| Electron 首屏/滚动/FPS/RSS | `NOT RUN` | 尚未注册安全真实数据 Authority |
| 正式索引迁移 | `NOT RUN` | 未获维护授权，正式数据只读 |
| 旧 MESH 完整回放 | `BLOCKED` | Catalog 结构多样且未接入 AC 页面 |

## 5. 对最终问题的回答

1. **有效局点数据集**：9 个实际存在且可读；其中 3 个满足 AC Mesh-Link Archive 来源合同。
2. **Ground/MESH/Syslog/Heartbeat/MR**：Ground 目录 7 个存在；旧 `mr_raw_mesh` Catalog 7 个局点存在；Syslog 路径文件在 `hzl10` 和 `宁波地铁12号线`；Heartbeat 路径在 `hzdt-09`、`hzl10`、`宁波地铁12号线`；Online-MR SQLite 9 个存在且 6 个有数据，但这不等同 AC Mesh-Link。
3. **规模最大**：`hzl10`，23.447 GiB、1,999,008 Link；第二为 `宁波地铁12号线`，14.858 GiB。
4. **Schema 差异**：存在。devices 72–94 表；Ground 27/44/45/缺失；旧 MESH Catalog 1/4/7 表；Online-MR 可选 identity 字段不同。
5. **适用于所有局点的优化**：站点/来源/Schema 缓存隔离、按列合同读取、模块 capability、显式无数据/不支持状态、站点切换取消旧请求。
6. **跨局点缓存污染**：此前存在硬编码 HZL10 的来源身份风险；本轮 Reader A/B 自动化验证未发现残留串用，真实 Electron 仍 `NOT VERIFIED`。
7. **公共组件能否处理不同规模**：接口和定向测试支持不同规模；真实组件滚动、图表、RSS/FPS 尚未现场验证，最终状态 `PARTIAL`。
8. **仍有性能瓶颈的局点**：按数据库层 Link 分页，`hzl10` 最明显（P95 约 290 ms），`宁波地铁12号线` 次之（约 29 ms）；瓶颈是无索引全表扫描。
9. **是否需要 Rust 或新技术**：当前不需要。先完成 SQLite 索引 candidate/维护授权和 Electron 证据；没有 CPU/RSS 证据前保持 Rust/列式方案 `DEFER`。
10. **下一阶段最值得优化**：在隔离 candidate 完成 Link 查询索引和分页策略验证，然后在安全 Authority 做真实 Electron 站点切换/首屏/滚动/取消验收。

## 6. 数据安全与交付边界

本轮没有修改任何正式数据根，没有删除文件，没有执行 SQLite Schema/索引迁移，没有同步 Production/Dev，也没有把历史 HZL10 备份与新 HZL10 混用。历史 `index.sqlite-shm` 来源未知问题继续保留，不宣称备份全程零修改。

按用户明确要求：本轮 **不 Commit、不 Push**，保留现有 dirty/untracked 状态；代码和文档只作为当前工作树交付，后续由用户决定集成时机。
