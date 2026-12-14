# D2.0 决策记录

## DEC-001｜数据 Authority 分离

- 决策：`ADOPT`。
- AC resident poll 的 `ac_mesh_link`、聚合 `online_mr` 和旧 `mr_raw_mesh` 必须作为不同来源建模。
- 原因：HZL10 备份真实存在前两者，不存在后者；名称相近不能证明语义相同。

## DEC-002｜只读 Archive Reader

- 决策：`ADOPT`。
- 以 immutable SQLite、Raw reference、时间/Snapshot 分段、有界缓存和取消信号组成读取 seam。
- 禁止调用 `VehicleMrOnlineStore.initialize()`、`MeshCatalogRepository` 构造器或 Catalog backfill 访问备份。

## DEC-003｜索引先候选库验证

- 决策：`ADOPT`。
- 备份 Link 表无业务索引且真实查询发生全表扫描；在隔离候选库复测前不改备份、不改正式 Schema。

## DEC-004｜Rust 暂缓

- 决策：`DEFER / NEEDS EVIDENCE`。
- 真实 Parser 已有 15.243 秒全量基线，但尚无端到端 CPU/RSS/FPS 对照；工具链不存在，不安装、不伪测。

## DEC-005｜Arrow/Parquet/DuckDB 暂缓

- 决策：`DEFER`。
- 先解决 Authority、索引、分段读取和 Renderer 更新路径；只有真实基线证明 SQLite/Raw 已成为主要瓶颈时再做列式 PoC。

## DEC-006｜公共 UI 不重写

- 决策：`ADOPT`。
- D1.2 的公共组件继续作为展示层基础设施；各模块保留独立数据生命周期，不创建万能页面或全局业务 Store。

## DEC-007｜AC Mesh-Link 与旧 MR_RAW_MESH 分离

- 决策：`ADOPT`。
- AC resident poll 的 `online_mr` 聚合库可作为 AC Mesh-Link Archive Reader 的数据源，但不能伪装为缺失的 `mr_raw_mesh` Catalog/Session。
- 原因：本轮备份存在 4,393 个 AC Snapshot 和 1,999,008 个 Link，但不存在旧 MESH 目录结构。

## DEC-008｜Archive Reader 只读边界

- 决策：`ADOPT`。
- Reader 只使用 `PathResolver(data_root=...)`、`mode=ro&immutable=1` 和显式查询；不调用 Store 初始化、Catalog backfill 或迁移逻辑。
- 原因：避免把历史备份误当作正式数据 Authority，并为 V2 提供可审计的 source/type/raw reference。

## DEC-009｜索引先在候选库验证

- 决策：`ADOPT`。
- 决策前以独立副本验证五个复合索引，查询 P95 从约 149–337 ms 降至约 0.3 ms；正式库不自动迁移。
- 原因：索引会增加约 271 MB 存储并触发正式数据库写入，必须另行取得维护授权、备份和回滚方案。

## DEC-010｜多局点按来源能力建模

- 决策：`ADOPT`。
- `Online-MR`、AC Mesh-Link Raw Archive 和旧 `mr_raw_mesh` 是三个不同来源。仅存在 `vehicle_mr_online.sqlite` 时，不得把局点报告为 AC Mesh-Link 可用。
- 原因：新数据根 9 个局点中只有 3 个具有 AC Raw 快照；其余局点的 Online-MR 或旧 MESH 结构不同。

## DEC-011｜缓存身份必须包含局点和来源合同

- 决策：`ADOPT`。
- History V2 的查询和 Reader page cache 必须包含 `site_id`、来源类型、Schema/列合同和可观察文件 revision；站点变化必须取消旧请求并重新加载。
- 原因：旧页面存在 HZL10 固定来源身份，且跨局点同名设备/Link ID 不能共享结果。清空全部缓存不能替代正确隔离。

## DEC-012｜多局点性能优化先做 SQLite candidate

- 决策：`ADOPT / FORMAL MIGRATION DEFERRED`。
- 真实小/中/大局点的 Link 分页 P95 约为 1.26/28.52/290.12 ms，查询计划为全表扫描；先在隔离 candidate 验证索引和分页策略，再按正式维护门禁评估迁移。
- 原因：本轮没有正式数据写入授权，也没有完成 Electron CPU/RSS/FPS 证据；Rust/列式存储暂不需要。

## DEC-013｜Raw 可用性和 Raw 统计分离

- 决策：`ADOPT`。
- 先用目录 revision 做存在性短路，只有 Source 摘要请求才统计完整 Raw Snapshot 数量。
- 原因：HZL10 真实目录扫描本身约 115 ms；默认时间窗越界时不应为显示无数据而扫描全部目录。

## DEC-014｜只读生产根不得自动回填 MESH Catalog

- 决策：`ADOPT`。
- `MeshAnalysisQueryService` 在 production 或 `readonly_warning` 数据根跳过 `MeshCatalogIndexService`；环境无法确认时 fail-closed。
- 原因：查询连接可以只读，但索引器构造的 `MeshCatalogRepository` 会执行目录创建、WAL 和 Schema migration。

## DEC-015｜冷读指标和缓存指标分开报告

- 决策：`ADOPT`。
- 小/中/大局点报告 Reader 冷首查与同一 Reader 后续命中，不用缓存 P50 替代正式 SQLite 查询性能。
- 原因：HZL10 冷读仍约 313–318 ms，而缓存后约 0.08–0.2 ms；两者代表不同问题。

## DEC-016｜旧 MESH v1/v2 只读能力探测优先

- 决策：`ADOPT / MIGRATION DEFERRED`。
- 不把空的 v1/v2 数据库升级成兼容成功；先建立 Catalog/Schema/Capability 探测，获得非空 Session 后再做字段对账。
- 原因：真实局点同时存在 v1/v2/v3 和缺失 Catalog 表，强行统一会污染公共模型并可能写入正式数据。

## DEC-017｜真实快照 Electron 采用显式只读启动

- 决策：`ADOPT`。
- 只在明确的 `NETCONSOLE_DEV_REAL_DATA=1`、`NETCONSOLE_SITE_DATA_MODE=read_only` 下读取搬迁快照；manifest 只校验不回写，设备库用 `mode=ro`，禁用采集和写入型启动维护。
- 原因：普通生产启动会校验并更新持久化 manifest、初始化数据库和索引；这些行为不适合真实业务快照的性能观察。

## DEC-018｜稳定 Site ID 与物理目录名使用解析后的同一性

- 决策：`ADOPT`。
- API 的 expected-site 与 payload site-id 只有在 Site Registry 解析到同一个物理根时才视为相同；无法解析则拒绝，不做名称模糊匹配。
- 原因：宁波12的稳定 ID 与物理站点名不同，直接字符串比较会误报切换或掩盖跨局点请求。

## DEC-019｜旧 MESH 页面不自动扫描 AC Raw

- 决策：`ADOPT / MIGRATION DEFERRED`。
- 旧 MESH Catalog/Session 与 AC Mesh-Link Raw 保持独立；没有明确只读非空 Session 和版本 Adapter 前，不触发“扫描本地日志/导入/生成报告”写入型路径。
- 原因：HZL10 有 1,999,008 条 AC Link 但旧 MESH 页面仍为 0 个持久化来源，宁波12也同时存在两套不同语义的计数。

## DEC-020｜Heartbeat 使用轻量身份投影

- 决策：`ADOPT`。
- Heartbeat 只读取 MR、最新 Snapshot 和批量 AP 身份，不为摘要请求物化完整 Link 明细；完整 Link 仍由独立查询负责。
- 原因：HZL10 身份增强阶段约 1,047.64 ms，优化后约 11.91 ms，数据数量和语义未改变。

## DEC-021｜AC APS 列表与详情分离上下文宽度

- 决策：`ADOPT`。
- 列表只查询当前资源范围的交换机上下文，详情继续使用完整上下文。
- 原因：HZL10 APS API 约 547 ms 降至约 356 ms，948 条资源保持不变。

## DEC-022｜History V2 站点路由和范围缓存

- 决策：`ADOPT / LARGE-WINDOW DEFERRED`。
- 归档根解析支持数据根、Sites 根和站点根；Router 按活动 Site；时间范围使用有序边界查询和有界缓存。完整跨多日大窗口不静默截断，后续单独做分段方案。
- 原因：真实 HZL10 24 h 查询约 1.20 s，但完整窗口仍约 29.5 s。

## DEC-023｜cursor 不参与 total 计数

- 决策：`ADOPT`。
- Link page 的 cursor 只约束当前页；total cache 的 key 保持业务筛选身份，不把 `id > cursor` 带入 COUNT。
- 原因：cursor-first 请求如果污染 total，会让同一站点、同一来源的后续第一页显示错误总数；清空全部缓存不能替代正确隔离。

## DEC-024｜Ground Ping 指标共享一次分组查询

- 决策：`ADOPT`。
- 同一 History V2 请求同时选择 RTT/Loss 时，一次读取分组结果，再按 metric 分发和降采样。
- 原因：两个指标来自同一 Ground Ping 记录，重复扫描没有业务收益；保留独立输出数组和既有 metric 语义。

## DEC-025｜Renderer 游标采用增量更新

- 决策：`ADOPT`。
- metric 点集按结果对象缓存，游标读数二分定位，ECharts selectedTime 只更新 markLine。
- 原因：时间指针高频变化不需要重建全部 series；真实 FPS 仍需 Electron 采集后再判定。

## DEC-026｜正式 Link 索引继续延后

- 决策：`FORMAL MIGRATION DEFERRED`。
- 单库 candidate 证明 `(snapshot_id,id)` 对定向 page 有显著收益，但宽时间窗 page 出现临时排序，不能直接推导正式索引方案。
- 原因：正式迁移涉及写入、空间、回滚和生产重启；当前只有隔离 candidate 证据，且无维护授权。

## DEC-027｜Real Electron 必须显式接入只读 Ground archive root

- 决策：`ADOPT`。
- real-dev 启动同时设置 DataRoot 和 Ground archive root；保留 collection disabled、playback enabled、site data read-only。
- 原因：只设置 DataRoot 会让真实页面选择归档后得到 `GROUND_ARCHIVE_NOT_CONFIGURED`，无法形成真实链路证据。

## DEC-028｜History V2 采用有界、身份隔离的服务层缓存

- 决策：`ADOPT`。
- key 必须包含 Root、Site、文件 revision、Schema/source 语义和完整查询参数；缓存返回深拷贝并限制条目和总项目数。
- 原因：同一 Electron 进程重复查询由约 249 ms 降至约 21/14 ms，同时避免同设备 ID、不同 Site/Root 混用结果。

## DEC-029｜旧 MESH 先做 capability reader，不强行升级

- 决策：`ADOPT / MIGRATION DEFERRED`。
- 非空旧 schema 与 compact v1/v2/v3 空库分别处理；只读识别不等于回放兼容，Repository 报 rebuild-required 时保持 BLOCKED。
- 原因：真实 NB6 旧库非空但 schema 不兼容，强行初始化会违反真实数据安全边界并污染公共模型。

## DEC-030｜真实只读 Site 切换使用进程内 ephemeral override

- 决策：`ADOPT / READ-ONLY ONLY`。
- real-dev 同时满足 DataRoot read-only、collection disabled 和显式 `ephemeral_read_only` 时，Site activation 只更新进程内 active-site override，并通过 runtime rebind 重建 site-scoped service。
- 普通持久化激活路径保持原有授权，不由只读 harness 绕过。
- 原因：真实 Electron A→B→A 需要验证 Site root、revision、服务状态和缓存边界，但不能把测试授权解释成正式数据写入授权。

## DEC-031｜旧 MESH v1 保持独立版本 Adapter

- 决策：`ADOPT / UI INTEGRATION DEFERRED`。
- numeric schema v1 使用独立只读 Reader，保留 `metrics_json`/`deltas_json` 语义，不伪装成当前 compact v2/v3。
- 原因：真实 NB6 非空旧库与当前 Repository 的展开列合同不同；独立 Adapter 可以验证真实读取而不污染公共业务模型。

## DEC-032｜显式 Syslog 时间范围必须精确计数

- 决策：`ADOPT`。
- 快速路径仅服务无时间范围的最新页；显式时间窗使用有界候选文件集合并返回稳定 `total_exact`。
- 原因：同一真实时间窗在 page size 50/100/500 曾出现估计 total 与精确 total 混用，导致分页语义不一致。
