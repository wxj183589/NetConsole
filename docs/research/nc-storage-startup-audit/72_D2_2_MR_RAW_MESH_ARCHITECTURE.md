# D2.2｜旧 MR_RAW_MESH 独立 Reader 架构

状态：`PARTIAL`

## 目录与来源

旧 MESH 仍使用：

```text
sites/<site>/files/rail_transit/mr_raw_mesh/
  catalog.sqlite
  <safe-mr>/mesh.sqlite
  <safe-mr>/raw/
  <safe-mr>/parsed/
```

它与 `ac_mesh_link`、`online_mr` 是三个不同来源。AC Mesh-Link Reader 不能把 Online-MR 聚合库或 AC Raw 快照伪装成旧 MESH Catalog/Session。

## 真实 Schema 证据

- sxl1、宁波1/6/10/12号线和杭州4号线 A/B 网均发现旧 MESH 目录结构，数量和 Catalog 表结构不同。
- 多数有效结构化库为当前 `meshlog_compact_v3_tagged_samples`；部分旧库为 `meshlog_compact_v2_single_log` 或 `meshlog_compact_v1`。
- 杭州4号线 A/B 的 v1/v2 库本轮检查记录数为 0，因此没有把空库升级为“有可回放业务数据”。
- 旧 Catalog 可能只有 `mr_profiles`，不一定有 `mesh_session_index`、`schema_meta` 或完整索引状态表。

## 代码边界

`MeshAnalysisQueryService` 使用只读 SQLite 连接并按实际表/列能力返回 `available_capabilities` 与 `missing_capabilities`。本轮将 `MeshMrRepository(read_only=True)` 的可读版本扩展为 v1/v2/v3；可写构造器仍只接受当前 v3，因此旧库不会因读取而触发迁移、WAL 或 Schema 写入。

真实只读探测已打开杭州4号线 A/B 的 v2/v1 `mesh.sqlite` 并读取摘要，均为 0 条 Link；sxl1 当前 v3 样本摘要为 12,408 条 Link。该结果证明版本门禁可区分“可读空库”和“有业务数据”，但不等于非空 v1/v2 的全部查询能力已完成回放对账。

本轮增加了一个关键安全门：Production 或 `readonly_warning` 数据根不自动调度 `MeshCatalogIndexService`。Catalog indexer 会构造可写 Repository，必须只用于明确的开发 Authority 或隔离 candidate。

## 后续 Adapter 设计

旧 MESH Reader 应分三层：

1. `CatalogProbe`：只读识别 Catalog 表、Schema 版本、Profile 数量和 Session 索引能力；
2. `LegacyMeshProfileReader`：在站点和 Profile 作用域内解析 `mesh.sqlite`，按列能力生成统一的只读行；
3. `CapabilityAdapter`：将 v1/v2/v3 的字段差异映射为可选 capability，缺少字段返回明确状态，不写回、不重建、不删除。

只有在有非空真实 v1/v2 Session、字段对账和独立回放样本后，才增加针对旧版本的查询适配；当前证据不足以授权 Schema 迁移或“完全兼容”结论。

