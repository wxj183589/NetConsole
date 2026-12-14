# NETCONSOLE D2.2｜多局点真实数据驱动自主优化实施报告

更新时间：2026-12-12

状态：`PARTIAL`

## 范围与安全边界

本轮只处理旧版 NetConsole。工作范围覆盖九个真实局点的数据资产、AC Mesh-Link 只读 Archive、旧 `mr_raw_mesh` 读取边界、SQLite/Raw/JSONL/NDJSON 读取、Electron/Vue/ECharts 公共组件和多局点缓存隔离。

真实数据根均以只读方式访问：

- `D:\NetConsoleData.pre-1.5.24-20261209\sites`
- 历史对照 `D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10`

未访问 NetConsole-Next；未修改 Production、Dev Authority、D2.2 新数据根、Raw 文件、正式 SQLite Schema、采集配置；未 Commit、未 Push。

## 本轮实际优化

1. `AcMeshLinkArchiveReader`：
   - 将 Raw 可用性判断与完整 Raw Snapshot 数量统计拆开；先做目录级存在性短路，`source()` 才统计完整数量。
   - Raw 数量按目录 revision 缓存，避免每次请求重复扫描 Snapshot 目录。
   - 对明显落在 Snapshot 最小/最大时间之外的 Link 查询直接返回空页，避免 HZL10 默认时间窗触发 199 万行全表扫描。
   - Link 总数缓存纳入 site、source contract、数据库 revision 和全部查询参数；游标分页使用 `id > cursor LIMIT`，不使用 OFFSET。
2. `HistoryV2Chart`：
   - 由深层结果 watch 改为引用/关键查询字段 watch；viewport 变化通过 ECharts `dataZoom` action 更新，不重建全部 option。
   - 图表汇总、按 metric/unit 分组和轴范围计算改为单次遍历，避免大数组 spread 与重复 filter。
   - 保留公共组件展示职责，业务字段仍由 Adapter 提供。
3. `MeshAnalysisQueryService`：
   - Production 或 `readonly_warning` 数据根不再自动调度可写 Catalog backfill。
   - 环境无法确认时 fail-closed，跳过回填并记录日志。
   - 该修复防止“查询连接只读但后台索引器可写”的跨局点数据安全漏洞。
4. 旧 MESH 读取：
   - `MeshMrRepository(read_only=True)` 允许历史 v1/v2/v3 紧凑库只读打开；可写构造器仍拒绝非当前 v3，避免读取路径升级旧库。
   - 已在真实杭州4号线 v1/v2 空库和 sxl1 v3 库上做摘要探测。

## 定向验证

| 检查 | 结果 |
| --- | --- |
| MESH 查询服务及只读门禁 | `106 passed` |
| AC Mesh-Link Reader | `6 passed` |
| Renderer History/Chart/Archive 定向测试 | `4 files, 13 tests passed` |
| `vue-tsc --noEmit` | `PASS` |
| Ruff 目标 Python 文件 | `PASS` |
| `git diff --check` | `PASS`，仅保留既有脚本换行告警 |
| Workspace layout 检查 | `FAIL`，仅发现既有 diagnostic/test-data、非标准报告/临时目录和既有 Worktree，未清理 |

## 状态结论

代码层和真实 immutable Reader 层优化已落地；真实多局点 SQLite 冷读、缓存隔离和旧 MESH Schema 已有证据。真实 Electron 首屏、滚动 FPS、CPU、RSS、图表更新和完整站点切换仍为 `NOT VERIFIED`，正式 Online-MR 索引迁移仍为 `DEFERRED`，因此本轮总体为 `PARTIAL`。

`PRODUCTION_DATA_MODIFIED=0`

`DEV_REAL_DATA_MODIFIED=0`

`D2_2_DATA_ROOT_MODIFIED=0`

`DATABASES_REMOVED=0`

