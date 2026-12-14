# 64｜D2 V2 架构决策

状态：`PARTIAL`（方向已确定，真实 MESH V2 接入和 Electron 性能门禁待后续阶段）

## 决策表

| 项目 | 决策 | 理由 |
| --- | --- | --- |
| AC Mesh-Link Raw | `ADOPT` 作为真实证据 Authority | 4,393 Snapshot、Raw 引用完整，Parser 全量对账通过 |
| `vehicle_mr_online.sqlite` | `ADOPT` 作为可重建聚合读取源 | 已有 1,999,008 Link，但必须通过只读 Archive Reader 访问 |
| 旧 `mr_raw_mesh/catalog.sqlite` | `DEFER` | HZL10 备份不存在，不能伪造 Catalog 或 backfill |
| 只读 Archive Adapter | `ADOPT` | 隔离写入型 Store/Catalog，修复真实备份接入风险 |
| SQLite 元数据/Manifest | `ADOPT` | 适合任务、Snapshot、文件和轻量关系索引 |
| Raw NDJSON/日志 | `ADOPT` | 保留不可变原始证据，按需读取 |
| Parquet/Arrow | `DEFER / NEEDS EVIDENCE` | 当前无工具链，先以 SQLite/Raw 基线验证实际瓶颈 |
| DuckDB | `DEFER` | 适合离线/跨文件分析，但不应直接替换业务 SQLite |
| Rust | `DEFER / NEEDS EVIDENCE` | Python 真实 Parser 已有可用吞吐，暂无端到端瓶颈证据 |
| 公共 V2 UI 组件 | `ADOPT` | 保留 D1.2 的组件体系，数据生命周期仍按模块隔离 |
| 全局万能 Store | `REJECT` | 会把 Ground、MESH、Syslog 和归档生命周期耦合 |
| 直接覆盖备份补索引 | `REJECT` | 违反 immutable 研究对象约束；索引只在隔离候选库验证 |

## 推荐 Storage V2 形态

```text
Immutable Raw / archive files
        │  文件 Manifest + 时间分段
        ▼
Read-only Archive Reader（取消、有界缓存、按时间/Snapshot）
        ├── 轻量 SQLite metadata/index
        ├── 可重建 link/metric projection
        └── Raw evidence locator
        ▼
Typed Data Adapter / HistoryV2Result
        ▼
共享时间轴、HistoryV2Track、VirtualDataList、EventPanel
```

派生数据可重建，原始数据不可覆盖；查询范围、缓存和 Renderer payload 均有界。真实接入应新增 `ARCHIVE / READ ONLY` 数据模式，不能将 AC resident poll 伪装成 `LIVE`。

## 实施顺序

1. 修复 `PathResolver` 命名参数和只读连接约束；
2. 在隔离候选库测试 Online-MR 查询索引和分页 SQL；
3. 增加 AC Mesh-Link Archive Adapter，先接入现有 V2 Track/Raw evidence；
4. 做真实 Electron Ground/Syslog/AC Mesh-Link 定向验收；
5. 再做 Renderer 性能基线；
6. 仅在基线仍显示 CPU/内存瓶颈时做 Rust/Arrow/Parquet/DuckDB PoC。
