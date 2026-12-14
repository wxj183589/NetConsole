# D2.0 / D2.1 长期进度

更新时间：2026-12-12

当前状态：`PARTIAL`

## 已完成

- [x] 盘点 HZL10 站点、Ground、AC Mesh-Link、Online-MR 聚合库和缺失来源。
- [x] 确认 `mr_raw_mesh` 在备份中不存在，解释 D1.2 MESH 页面为空的原因。
- [x] 复用旧版 H3C V9 Parser 对 4,393 个真实 Raw Snapshot 全量读取。
- [x] 完成 Raw 与 `vehicle_mr_online.sqlite` 的 Snapshot/时间/Link 数量对账。
- [x] 完成 Online-MR 无索引查询计划和冷读耗时基线。
- [x] 固化独立 immutable 只读 Harness，明确 `PathResolver(data_root=...)` 安全调用方式。
- [x] 完成 Argus 公开仓库和 v0.6/v0.7/v0.8 Release 性能机制研究。
- [x] 形成 Storage V2、Rust、列式存储和公共 UI 复用的阶段决策。

## 当前未完成

- [x] 在隔离候选库验证 Online-MR 索引方案；不得写回备份。
- [x] 建立 AC Mesh-Link `ARCHIVE / READ ONLY` Data Adapter 并接入 V2。
- [ ] 用真实 Ground、Syslog 和 AC Mesh-Link 运行真实 Electron 三种窗口验收。
- [ ] 采集 Renderer/Backend CPU、RSS、首屏、FPS、图表更新和取消响应。
- [ ] 在可控工具链环境中决定是否做 Rust/Arrow PoC。
- [ ] 获得真实 `mr_raw_mesh` Catalog/Session 后再做旧 MESH 分析路径验收。

## 数据影响

当前 Harness 和 Archive Reader 只读访问历史备份及 D2.1.1 新多局点数据根；候选库索引写入仅发生在 `diagnostic/d2.1/backup-copy`，未修改生产数据、开发数据、新多局点数据根、正式备份、Raw 或正式数据库 Schema。备份 `index.sqlite-shm` 的时间变化归因未知，不能宣称备份全程零修改，详见 B-009。

## 下一步

先处理真实 Electron Authority/性能门禁，并单独评估正式索引迁移授权。若候选索引已解决 P95，Rust/列式技术继续保持 DEFER；旧 `mr_raw_mesh` 仍等待真实 Catalog/Session。

## D2.1.1 多局点增量（2026-12-12）

### 已完成

- [x] 盘点新数据根下全部 9 个实际局点，记录文件、目录、SQLite、JSONL/NDJSON、模块、Schema、记录量、时间范围和 WAL/SHM 状态。
- [x] 选择 `hzdt-09`、`宁波地铁12号线`、`hzl10` 为小/中/大 AC 代表数据，并用 `sxl1` 做最小/旧 MESH Schema 对照。
- [x] 发现并修复 Online-MR 被错误当作 AC Mesh-Link 的来源混淆；Reader 现在要求 AC Raw snapshot archive。
- [x] 收口 Active Site、source identity、Schema contract 和文件 revision 的缓存隔离；站点切换取消旧请求并重载。
- [x] 完成真实 SQLite 只读查询基线；确认大局点 Link 分页约 290 ms P95 的共同全表扫描瓶颈。
- [x] 生成 `MULTI_SITE_DATA_INVENTORY.md`、`MULTI_SITE_COMPATIBILITY.md`、`MULTI_SITE_PERFORMANCE_MATRIX.md` 和 `MULTI_SITE_OPTIMIZATION_REPORT.md`。

### 尚未完成

- [ ] 在安全真实 Authority 下执行 Electron 首屏、滚动、图表更新、RSS、FPS、取消和站点切换验收。
- [ ] 仅在隔离 candidate 评估多局点 Link 索引/分页方案，取得维护授权后再考虑正式迁移。
- [ ] 旧 `mr_raw_mesh` 各 Catalog 版本的独立 Adapter 和完整回放仍未完成。

多局点增量当前状态：`PARTIAL`。没有把数据库层基线或模拟/自动化测试升级为真实 Electron 验收结论。

## D2.2 多局点自主优化增量（2026-12-12）

### 已完成

- [x] 对九个真实局点完成资产盘点，并按小/中/大选择 hzdt-09、宁波地铁12号线、hzl10 做真实 AC Reader 冷读和缓存复测。
- [x] AC Reader 增加 Raw 可用性短路、目录 revision 计数缓存、时间范围越界短路、有界 total cache 和 cursor 分页。
- [x] History V2 图表改为关键引用 watch、viewport 增量 dataZoom、单次聚合和单次 metric/unit 分组。
- [x] 修复 Production/readonly_warning 数据根查询触发可写 MESH Catalog backfill 的安全边界；MESH 定向回归 `106 passed`。
- [x] 形成 D2.2 SQLite、Raw/JSONL/NDJSON、Electron、图表/虚拟列表、旧 MESH、Rust、三局点和 Electron 验收文档。

### 未完成

- [ ] 真实 Electron 三局点、三分辨率首屏/FPS/RSS/CPU/取消验收。
- [ ] HZL10/宁波12号线隔离 candidate 的正式查询形状索引和分段读取验证。
- [ ] 非空旧 MESH v1/v2 Session 的独立 Adapter 对账。
- [ ] Rust/Arrow 仍需真实端到端证据，不因 Parser 理论吞吐提前引入。

### 本轮证据

| 局点 | Link 冷读整窗 | 同一 Reader 后续读 | 备注 |
| --- | ---: | ---: | --- |
| hzdt-09 | 约 1.8–2.3 ms | 约 0.1 ms | 2,315 Link |
| 宁波地铁12号线 | 约 33.8–35.9 ms | 约 0.1–0.2 ms | 160,156 Link |
| hzl10 | 约 313.5–318.2 ms | 约 0.08–0.2 ms | 1,999,008 Link |

多局点 D2.2 状态：`PARTIAL`。冷读瓶颈未被缓存命中结果掩盖；正式数据根未修改。

## D2.3 真实运行与 Electron 优化增量（2026-12-12）

### 已完成

- [x] 建立真实数据快照的只读 Electron 启动路径：manifest 只读校验、设备库 `mode=ro`、跳过写入型初始化和采集。
- [x] 修复稳定 Site ID 与物理目录名不一致时的 Active Site、AC、Job Center 作用域比较；保留来源/Schema/文件 revision 缓存隔离。
- [x] 对 `hzdt-09`、宁波12号线、`hzl10` 完成真实 Electron 启动和页面定向验证；三局点 interactive 约 4 秒。
- [x] 采样 1309×780、1600×900、1920×1080 内容视口；小局点 Dashboard 和 HZL10 AC 页面无布局溢出。
- [x] 观察 HZL10 AC、Ground 和宁波12 MESH 的真实 API/页面耗时，形成性能瓶颈记录。
- [x] 保持旧 MESH 独立；不因 AC Raw 存在而触发旧 MESH 写入型扫描。

### 未完成

- [ ] 同一 Electron 进程内 A→B→A 站点切换、旧请求取消、缓存命中和长时 RSS/FPS。
- [ ] 真实长列表滚动、图表增量更新和 History V2 非合成数据验收。
- [ ] 非空旧 MESH v1/v2 Session 的只读字段对账。
- [ ] HZL10/宁波12隔离 candidate 的索引和分段查询验证。

本轮详细证据：`76_D2_3_IMPLEMENTATION_REPORT.md`、`77_D2_3_ELECTRON_PERFORMANCE.md`、`78_D2_3_SITE_SCOPE_CACHE.md`、`79_D2_3_MESH_WORKSPACE.md`、`80_D2_3_ACCEPTANCE.md`。

本轮数据状态：`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0/0`；按用户要求未 Commit、未 Push。

## D2.4 核心数据链路与真实历史数据增量（2026-12-12）

### 已完成

- [x] Heartbeat 已将 MR 身份投影与 Link 明细读取分离；HZL10 真实 API 约 1,152 ms 降至约 101 ms。
- [x] AC APS 列表已使用资源范围上下文；HZL10 真实 API 约 547 ms 降至约 356 ms。
- [x] Link 已使用实际 AP MAC 定向索引和 Site/源文件签名隔离缓存；HZL10 冷读约 939 ms 降至约 470 ms。
- [x] History V2 归档已按活动 Site 从真实数据根只读接入；HZL10 24 小时四指标查询约 1.20 s。
- [x] hzdt-09、宁波12、hzl10 三个真实 Electron 实例完成 AC/Ground/MR/Link API 对照。
- [x] 75 个后端定向测试通过，ruff 和 compileall 通过。

### 未完成

- [ ] 同一 Electron 进程 A→B→A 切换、取消、缓存命中和长时 RSS/FPS。
- [ ] 30 秒真实长列表滚动、图表增量更新和截图级 History V2 验收。
- [ ] 非空旧 MESH v1/v2 Session 回放和字段对账。
- [ ] Link 候选索引实测；正式数据索引迁移仍未授权。

本轮状态：`PARTIAL`。安全状态：`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`；`COMMIT=NOT RUN`、`PUSH=NOT RUN`。

## D2.5 真实数据驱动自主优化增量（2026-12-12）

### 已完成

- [x] 延续九局点盘点结果，按小/中/大使用 `hzdt-09`、`宁波地铁12号线`、`hzl10`，未假设局点模块和 Schema 同构。
- [x] 修复 AC Mesh-Link cursor 分页的 total cache 契约，并缓存 Snapshot 时间边界；真实 HZL10 读取 4,393 Snapshot / 1,999,008 Link。
- [x] 合并 Ground History V2 同一请求内的 Ping RTT/Loss 分组读取；真实 HZL10 24 h 四指标 P50 约 1.005 s。
- [x] 优化 History V2 Renderer 的 metric 分组、游标二分定位和 markLine-only 更新。
- [x] 在单库隔离 candidate 验证复合索引；`snapshot_id` page P50 约 281.8 ms 降至 0.187 ms，正式库未迁移。
- [x] 后端 74 项、Renderer 13 项定向测试通过；Ruff、compileall、vue-tsc 和 Renderer build 通过。

### 尚未完成

- [ ] 真实 Electron FPS、RSS、30 秒滚动、图表增量更新和同进程 A→B→A 站点切换。
- [ ] History V2 完整大时间窗分段查询和取消/逐段对账。
- [ ] 正式 Link 索引迁移授权、备份、回滚和重启验证。
- [ ] 非空旧 MESH v1/v2 Session 回放及字段对账。

本轮详细文档：`D2.5_OPTIMIZATION_PLAN.md`、`D2.5_PERFORMANCE_BASELINE.md`、`D2.5_OPTIMIZATION_RESULTS.md`、`D2.5_STORAGE_OPTIMIZATION.md`、`D2.5_RENDERING_OPTIMIZATION.md`、`D2.5_REAL_DATA_VALIDATION.md`、`D2.5_ISSUES_AND_NEXT_STEPS.md`、`D2.5_ACCEPTANCE.md`。

本轮数据状态：`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`；按 D2.5 要求 `COMMIT=NOT RUN`、`PUSH=NOT RUN`。

## D2.6 真实 Electron 性能闭环与大数据工作区（2026-12-12）

### 已完成

- [x] 在真实只读多局点 DataRoot 上启动旧版 Electron，并修复 real-dev 未传递 Ground archive root 的配置缺口。
- [x] HZL10 History V2 真实归档显示、24h 重复查询缓存命中、1h/24h/7d/30d 时间范围和 1309×780/1600×900/1920×1080 视口检查。
- [x] 增加按 Root/Site/file revision/query 参数隔离的有界归档缓存、缓存深拷贝和空 MESH 时间窗短路。
- [x] 完成 12 项后端归档/AC 定向测试、15 项 Electron shell contract 和 Ruff；补充真实旧 MESH schema/记录盘点、Syslog registry/API 证据。
- [x] 生成 8 份 D2.6 交付文档。

### 未完成

- [ ] 真实只读根的 Site activation 需要显式授权，同进程 A→B→A 仍 BLOCKED。
- [ ] History V2 7d/30d 分段、取消、逐段对账和图表更新仍未完成。
- [ ] 非空旧 MESH 只读 capability reader/字段对账仍未完成；compact v1/v2/v3 样本为空或 schema 不兼容。
- [ ] Syslog 未达到几十万行级，page_size 变化下 total/scan 诊断口径仍需统一。
- [ ] CPU 固定窗口、30 秒长时 RSS/FPS、ECharts 更新/取消证据仍未完成。

本轮状态：`PARTIAL`。安全状态：`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`；D2.6 明确 `COMMIT=NOT RUN`、`PUSH=NOT RUN`。

## D2.7 真实数据访问闭环与兼容性优化（2026-12-12）

### 已完成

- [x] 在真实只读 Electron 中完成 9 局点 Registry 读取和 HZL10→宁波地铁6号线→HZL10 同进程热切换；Registry revision 前后一致。
- [x] 增加显式环境门控的 ephemeral read-only Site switch，不调用持久化激活，不写 Registry、app config 或正式数据根。
- [x] 针对真实宁波地铁6号线非空旧 MESH v1 增加独立只读 Reader；完成 schema、summary、分页、取消和 bounded replay。
- [x] 修复旧 Ground 库缺失可选 Quick Ping reservation 表时阻断 Site runtime 的兼容问题。
- [x] 修复 Syslog 显式时间范围下 page size 造成 total 不一致的问题；真实 50/100/500 页大小均返回 total=478、total_exact=true。
- [x] 完成 D2.7 八份交付文档；后端定向测试 120 passed、2 skipped，compileall、Ruff、Electron typecheck 通过。

### 尚未完成

- [ ] Legacy MESH v1 Reader 接入现有 API/Renderer 页面，完成页面级暂停、继续、时间定位和取消。
- [ ] Site 切换期间浏览器旧请求取消、旧响应覆盖防护的长时真实压力验证。
- [ ] History V2 7d/30d 分段、取消、逐段对账和图表增量更新。
- [ ] Syslog 更大真实 registry、cursor 分页、长时 FPS/RSS/CPU；当前约 17,904 条匹配记录不代表几十万行。
- [ ] WAL/SHM 历史来源归因；在静止窗口或一致性隔离副本前不执行正式维护。

本轮状态：`PARTIAL`。安全状态：`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`；按 D2.7 要求 `COMMIT=NOT RUN`、`PUSH=NOT RUN`。
