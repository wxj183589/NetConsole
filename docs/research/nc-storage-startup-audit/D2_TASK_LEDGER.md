# D2.0 任务台账

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2-A | 真实数据盘点 | `PASS` | 58、Harness JSON；HZL10 24,352 文件 | 补充缺失数据来源确认 |
| D2-A2 | 旧 MESH 架构审计 | `PASS` | 59；代码链路和写入风险已定位 | 设计 Archive Reader |
| D2-B | AC Mesh-Link 真实验证 | `PASS` | 60；4,393 Snapshot、1,999,008 Link 对账 | 接入 V2 Adapter |
| D2-B2 | 旧 `mr_raw_mesh` 验证 | `NOT VERIFIED` | 备份无目录/Catalog | 等待授权数据或标记不可用 |
| D2-C | Rust 可行性 | `DEFER` | 62；rustc/cargo 不存在，Python Parser 已有基线 | 先完成 P0/P1 基线 |
| D2-D | 存储性能 | `PARTIAL` | 61；无索引全扫描 275–315 ms | 候选库索引复测 |
| D2-E | Argus 流畅度 | `PARTIAL` | 63；公开机制研究完成 | 真实 Electron 性能采集 |
| D2-F | 真实 Ground/Syslog 工作区 | `PARTIAL` | D1.0 Ground 证据可复用；本轮未重新跑 UI | 真实 Electron 定向验收 |
| D2-G | 归档 Session 回放 | `BLOCKED` | 备份未发现 MR Session 目录 | 需要真实归档数据 |
| D2-H | Electron 全分辨率 | `NOT RUN` | 本轮未改 UI，真实 MESH 入口尚未建立 | Adapter 接入后执行 |

## 规则

每次继续前先阅读本台账、`D2_PROGRESS.md`、`D2_BLOCKERS.md`；已 PASS 项不重复从头执行，新增测量必须保存命令、输入、输出位置和数据影响。

## D2.1 增量

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.1-A | 候选库索引 | `PASS` | `66_D2_1_IMPLEMENTATION_REPORT.md`；隔离副本、30 次查询、integrity/FK 检查 | 取得授权后再评估正式库迁移 |
| D2.1-B | AC Mesh-Link Archive Reader | `PASS` | `src/netconsole/services/ac/mesh_link_archive_reader.py`；真实 4,393 Snapshot/1,999,008 Link 读取 | 增加真实 Electron 证据 |
| D2.1-C | Archive API / History V2 | `PASS` | Archive API、`historyV2.ts`、定向 Renderer 测试 | 真实三分辨率 UI 验收 |
| D2.1-D | 数据安全 | `PARTIAL` | 源库未写入；备份 SHM 历史时间归因未知，见 B-009 | 由用户/运行进程所有者确认来源 |
| D2.1-E | 性能与取消 | `NOT RUN` | 尚无 Electron CPU/RSS/FPS/首屏/取消采集 | 在安全 Authority 下定向采集 |

## D2.1.1 多局点增量

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.1.1-A | 全部局点资产盘点 | `PASS` | `MULTI_SITE_DATA_INVENTORY.md`；9 个局点、文件/SQLite/Schema/模块矩阵 | 随新增 Authority 重新增量盘点 |
| D2.1.1-B | 代表性真实数据 | `PASS` | `hzdt-09`、`宁波地铁12号线`、`hzl10`，另有 `sxl1` Schema 对照 | 继续按真实规模分层回归 |
| D2.1.1-C | 多局点兼容性 | `PARTIAL` | `MULTI_SITE_COMPATIBILITY.md`；来源门禁、可选模块、列合同和 site cache | 完成 Electron 站点切换与页面验证 |
| D2.1.1-D | 多局点查询/缓存 | `PARTIAL` | Reader cache identity 回归、9 局点只读交叉验证 | 采集真实 Electron 缓存命中/取消证据 |
| D2.1.1-E | 性能矩阵 | `PARTIAL` | `MULTI_SITE_PERFORMANCE_MATRIX.md`；真实 SQLite P50/P95 | candidate 索引验证和 Electron 指标 |
| D2.1.1-F | 公共组件跨局点 | `NOT VERIFIED` | Adapter/View 定向测试通过；真实滚动/FPS/RSS 未测 | 真实 Electron 三类数据规模验收 |
| D2.1.1-G | 优化交付 | `PARTIAL` | `MULTI_SITE_OPTIMIZATION_REPORT.md`；不改正式数据 | 在授权后完成索引/分页决策 |

## D2.2 自主优化增量

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.2-A | 多局点真实冷读 | `PASS` | `74_D2_2_THREE_SITE_COMPARISON.md`；三局点、冷读与缓存读 | 持续按真实规模回归 |
| D2.2-B | SQLite/分页/缓存 | `PARTIAL` | `68_D2_2_SQLITE_QUERY_OPTIMIZATION.md`；时间短路、cursor、total cache | candidate 索引和正式授权 |
| D2.2-C | Raw/JSONL/NDJSON | `PARTIAL` | `69_D2_2_RAW_JSONL_OPTIMIZATION.md`；流式盘点与 Raw revision cache | 需要时再做内容级分段索引 |
| D2.2-D | Electron/Vue/ECharts | `PARTIAL` | `70_D2_2_ELECTRON_PERFORMANCE_OPTIMIZATION.md`；定向 Renderer PASS | 真实 Electron 三分辨率采集 |
| D2.2-E | 图表/虚拟列表 | `PARTIAL` | `71_D2_2_CHART_VIRTUAL_LIST_OPTIMIZATION.md` | 真实长列表滚动/FPS/RSS |
| D2.2-F | 旧 MR_RAW_MESH | `PARTIAL` | `72_D2_2_MR_RAW_MESH_ARCHITECTURE.md`；7 局点目录、v1/v2/v3 差异 | 等待非空旧版本 Session |
| D2.2-G | Rust/新技术 | `DEFER` | `73_D2_2_RUST_EVALUATION.md` | 先完成端到端证据 |
| D2.2-H | Electron 实际验收 | `NOT VERIFIED` | `75_D2_2_ELECTRON_ACCEPTANCE.md`；Authority 门禁未满足 | 明确安全 Authority 后再跑 |
| D2.2-I | 总结交付 | `PARTIAL` | `67_D2_2_IMPLEMENTATION_REPORT.md`、`D2.2_ISSUES_AND_NEXT_STEPS.md` | 处理 D22-01/D22-05 |

## D2.3 真实运行与 Electron 优化增量

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.3-A | 只读真实快照启动 | `PASS` | `76_D2_3_IMPLEMENTATION_REPORT.md`；三局点 manifest/DB 只读启动 | 正式 Authority 另做可写启动基线 |
| D2.3-B | 多局点作用域与缓存 | `PASS` / `PARTIAL` | `78_D2_3_SITE_SCOPE_CACHE.md`；稳定 ID/物理目录回归和三局点运行 | 同进程 A→B→A 长时切换 |
| D2.3-C | 三局点真实 Electron | `PASS` | `77_D2_3_ELECTRON_PERFORMANCE.md`；三局点 interactive 约 4 s | 长时 FPS/RSS/滚动/图表 |
| D2.3-D | Ground/Syslog/MESH 页面 | `PARTIAL` | `76`、`79`；Ground/宁波12 MESH 实际显示，缺失模块明确无数据 | 补非空旧 MESH v1/v2 对账 |
| D2.3-E | 三分辨率交互 | `PARTIAL` | `77`；三内容视口无布局溢出 | 30 秒滚动和图表更新 |
| D2.3-F | 旧 MESH 工作区 | `BLOCKED` / `NOT VERIFIED` | `79_D2_3_MESH_WORKSPACE.md`；不执行写入型扫描 | 提供非空只读 Session，建立版本 Adapter |
| D2.3-G | 性能瓶颈和新技术 | `PARTIAL` / `DEFER` | HZL10 APS 约 560 ms、Link 冷读约 313–318 ms；Rust 继续暂缓 | candidate 索引/分段验证 |
| D2.3-H | 最终交付 | `PARTIAL` | `80_D2_3_ACCEPTANCE.md`、`D2.3_ISSUES_AND_NEXT_STEPS.md` | 在授权边界内完成下一轮 |

## D2.4 核心链路与真实历史数据

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.4-A | Heartbeat 读取 | `PASS` | `82_D2_4_HEARTBEAT_OPTIMIZATION.md`；HZL10 约 1152 ms→101 ms | 继续观察详情路径和多进程稳定性 |
| D2.4-B | AC APS | `PASS` | `83_D2_4_AC_APS_OPTIMIZATION.md`；约 547 ms→356 ms | 继续优化资源/DTO 剩余阶段 |
| D2.4-C | AC Mesh-Link | `PARTIAL` | `84_D2_4_LINK_OPTIMIZATION.md`；定向 AP 索引冷读约 470 ms | candidate 索引和 query plan |
| D2.4-D | History V2 | `PASS` / `PARTIAL` | `87_D2_4_HISTORY_V2_REAL_DATA.md`；24 h 约 1.20 s，完整时间窗约 29.5 s | 分段/有界历史查询 |
| D2.4-E | 三局点 Electron API | `PASS` | `90_D2_4_THREE_SITE_PERFORMANCE.md`；hzdt-09/NB12/HZL10 | 同进程切换和长时交互 |
| D2.4-F | 同进程切换 | `BLOCKED` / `NOT VERIFIED` | `85_D2_4_ELECTRON_SITE_SWITCHING.md`；真实只读启动不允许持久化激活 | 只读切换 harness |
| D2.4-G | 列表/FPS/图表 | `NOT RUN` / `NOT VERIFIED` | `86_D2_4_LIST_SCROLL_PERFORMANCE.md` | 固定真实页面采集 |
| D2.4-H | 旧 MESH Session | `BLOCKED` / `NOT VERIFIED` | `88_D2_4_OLD_MESH_SESSION_REPLAY.md` | 非空只读 Session 和 Adapter |
| D2.4-I | Rust | `DEFER` | `89_D2_4_RUST_EVALUATION.md` | 端到端瓶颈仍存在时再 PoC |
| D2.4-J | 最终交付 | `PARTIAL` | `81_D2_4_IMPLEMENTATION_REPORT.md`、`91_D2_4_ACCEPTANCE.md` | 处理 D24-01 至 D24-05 |

## D2.5 真实数据驱动自主优化

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.5-A | 多局点选择与基线 | `PASS` | `D2.5_PERFORMANCE_BASELINE.md`；9 局点盘点、三类代表样本 | 继续增量盘点新 Authority |
| D2.5-B | AC Mesh-Link 读取契约 | `PASS` | Reader 修改、cursor-total 回归、HZL10 4,393/1,999,008 真实读取 | 做真实 Electron page/取消验证 |
| D2.5-C | Ground History V2 | `PASS` / `PARTIAL` | 74 后端测试；HZL10 24 h 四指标 P50 1.005 s | 分段大时间窗和逐段对账 |
| D2.5-D | 存储 candidate | `PARTIAL` | `D2.5_STORAGE_OPTIMIZATION.md`；snapshot 定向查询约 0.187 ms | 完整查询形状矩阵和维护授权 |
| D2.5-E | Renderer 优化 | `PASS` / `NOT VERIFIED` | 13 Renderer 测试、build、vue-tsc；真实 FPS/RSS 未测 | 固定真实页面采集长时指标 |
| D2.5-F | 多局点 GUI/切换 | `NOT VERIFIED` | 真实服务层已验证，Electron A→B→A 未采集 | 建立只读切换 harness |
| D2.5-G | 旧 MESH | `BLOCKED` | 仍缺非空 v1/v2 Session | 取得授权的非空只读样本 |
| D2.5-H | 最终交付 | `PARTIAL` | `D2.5_ACCEPTANCE.md` | 处理 D2.5 未完成项 |

## D2.6 真实 Electron 性能闭环与大数据工作区

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.6-A | Real Electron 只读链路 | `PASS` / `PARTIAL` | `D2.6_ELECTRON_PERFORMANCE.md`；真实归档页面、API 和 RuntimeRoot | 固定长时采样和 chart update |
| D2.6-B | History V2 缓存/范围 | `PASS` / `PARTIAL` | `D2.6_OPTIMIZATION_RESULTS.md`；cache 249→21→14 ms，1h/24h/7d/30d | 分段、取消和逐段对账 |
| D2.6-C | 三视口与滚动 | `PARTIAL` | `D2.6_ELECTRON_PERFORMANCE.md`；三视口无溢出，短时约 144.6 FPS | 30 秒长时 FPS/RSS/CPU |
| D2.6-D | Site A→B→A | `BLOCKED` | `D2.6_SITE_SWITCH_VALIDATION.md`；真实 activation 授权门禁 | 只读切换 harness/隔离 Registry |
| D2.6-E | 旧 MESH v1/v2/v3 | `BLOCKED` | `D2.6_LEGACY_MESH_REPLAY.md`；NB6 非空旧 schema 不兼容，compact 样本为空 | capability reader 和字段对账 |
| D2.6-F | Syslog 大列表 | `PARTIAL` | `D2.6_SYSLOG_PERFORMANCE.md`；662 文件、约 17,904 匹配记录 | 更大真实样本、total/cursor 统一 |
| D2.6-G | 数据安全与交付 | `PARTIAL` | `D2.6_ACCEPTANCE.md`；无正式数据修改，sidecar 来源 UNKNOWN | 保留现场并取得所有者确认 |

## D2.7 真实数据访问闭环与兼容性优化

| ID | 子阶段 | 状态 | 实际证据 | 下一步 |
| --- | --- | --- | --- | --- |
| D2.7-A | 真实 Site 访问与 A→B→A | `PASS` | `D2.7_SITE_ACCESS_AND_SWITCH.md`；同一 Electron 完成 HZL10/宁波6号线/HZL10，只读 revision 不变 | 真实页面级旧请求取消压力 |
| D2.7-B | 旧 MESH v1 Schema | `PASS` | `D2.7_LEGACY_MESH_COMPATIBILITY.md`；真实 137 库、2,691 Session、81,193 Link、2,329 Event | 接入 capability factory/API |
| D2.7-C | 旧 MESH Session replay | `PARTIAL` | 独立 Reader 真实 bounded replay；尚无 Renderer 页面接入 | 页面暂停、继续、时间定位、取消 |
| D2.7-D | Syslog 查询契约 | `PASS` / `PARTIAL` | `D2.7_SYSLOG_PERFORMANCE.md`；50/100/500 page size 均 total=478 exact | 更大样本、cursor、长时滚动 |
| D2.7-E | History V2 大范围 | `PARTIAL` | `D2.7_HISTORY_V2_LARGE_RANGE.md`；真实 1h/24h/7d/30d | 分段、取消、逐段对账 |
| D2.7-F | 源数据安全 | `PARTIAL` | `D2.7_SOURCE_DATA_SAFETY.md`；无业务写入证据，sidecar 来源 UNKNOWN | 静止窗口或一致性隔离副本 |
| D2.7-G | 定向回归与交付 | `PASS` / `PARTIAL` | `D2.7_ACCEPTANCE.md`；120 passed、2 skipped、typecheck/Ruff/compileall 通过 | 完成页面级和长时验证 |
