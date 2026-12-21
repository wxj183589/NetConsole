# NC-V2-ARENA-AUDIT-INDEX — NetConsole V2 独立技术审计索引

| 项目 | 内容 |
|---|---|
| 审计对象 | `wxj183589/NetConsole` 的 `nc-v2` 分支（V2 主线 1.6.x 目标） |
| 审计基线（nc-v2） | `0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`（2026-12-22） |
| 对照基线（main，V1 维护） | `4d2b03bef19eaa476711da0f7b3634a4dbea523f` |
| 两分支 merge-base | `997037d270301037cef49354e115b9f97dfe5dd4`（nc-v2 独有 722 提交、main 独有 2 提交） |
| 审计分支 | `arena/f9e6843e-netconsole`（本报告仅新增审计文档，不修改生产代码） |
| 访问方式 | 仅 GitHub 仓库；未访问 ROG 本地环境、现场设备或本地业务数据库 |
| 证据固定链接格式 | `https://github.com/wxj183589/NetConsole/blob/<完整SHA>/<路径>#L<起>-L<止>` |

## 交付文件清单（14 项）

| # | 文件 | 内容 |
|---|---|---|
| 1 | `NC-V2-ARENA-AUDIT-INDEX.md` | 本索引：基线、覆盖范围、阅读路径 |
| 2 | `NC-V2-ARCH-AUDIT-001.md` | 总体架构、四库、整数身份、TEST 边界、旧版依赖（NC-AUD-001～008） |
| 3 | `NC-V2-COLLECTION-AUDIT-001.md` | 统一采集、全局并发预算、读写并行、任务生命周期、Syslog（NC-AUD-010～019） |
| 4 | `NC-V2-PERF-AUDIT-001.md` | 算法/内存/SQLite/文件 IO/Electron 前端/启动切站/长期稳定性（NC-AUD-020～031） |
| 5 | `NC-V2-V1-REGRESSION-AUDIT-001.md` | V1 十三项缺陷（F01–F13）在 V2 中的逐项状态判定 |
| 6 | `NC-V2-FUNCTION-GAP-001.md` | 业务接管矩阵：34 模块接管等级 L0–L6 与优先级 P0–P3 |
| 7 | `NC-V2-CODE-SIZE-AUDIT-001.md` | 规模基线、重复实现、精简分类 S1–S5（NC-AUD-070～072） |
| 8 | `NC-V2-HISTORY-AUDIT-001.md` | 千万级历史规模风险与 1M/10M/50M/100M 基准方案（NC-AUD-040/041） |
| 9 | `NC-V2-DATA-SAFETY-AUDIT-001.md` | 数据根、TEST 隔离、轻量包、整站复制、路径穿越、回滚（NC-AUD-050～053） |
| 10 | `NC-V2-RELEASE-AUDIT-001.md` | 构建/测试/交付门禁与 RC1/RC2/RC3 分级（NC-AUD-060～063） |
| 11 | `NC-V2-PROGRESS-AUDIT-001.md` | G1–G7 七项目标的独立进度评估（以接管等级表述，不使用无依据百分比） |
| 12 | `NC-V2-ARENA-FINDINGS.csv` | 全部 43 条发现的结构化主索引（23 个枚举字段） |
| 13 | `NC-V2-ARENA-REMEDIATION-PLAN.md` | 修复排序 R0–R4：责任模块、依赖、并行性、文件冲突、验收与回归风险 |
| 14 | `NC-V2-ARENA-EXECUTIVE-SUMMARY.md` | 执行摘要（16 项汇报口径） |

## 审计覆盖与未覆盖说明

已覆盖（代码级静态审计 + 调用链追踪）：

- 正式入口 `main.py` → `netconsole.entrypoint` → Electron/FastAPI 后端 `create_app`；数据根解析、四库/多库布局、整数身份与 UUID 契约双轨；
- 采集链：`CollectionEngine`、Ground 接线、JobCenter/任务运行时、QuickPing/FleetPing/Heartbeat/Syslog、h3c/AC/FIT-AP 正式链、Raw 落盘与归档；
- 查询链：任务列表双路径、事件/运行列表排序与分页、Mesh 查询、历史三代存储；
- 发布链：Electron 打包身份、RC 身份文件、安装器数据根、CI workflow 与基线豁免；
- 规模统计：工作树文件枚举与行数（Python 生产 895 文件 394,071 行等，见代码规模专项）；
- 沙箱实测：合成 SQLite 库（2 万行）`EXPLAIN QUERY PLAN` 验证排序索引失效；Linux 沙箱运行纯逻辑测试套件（light_pack 11、collection_engine 25、integer_foundation 34、raw_capture 22 全部通过）。**这些仅证明代码逻辑与查询计划形态，不构成 Windows/Electron/现场验收证据。**

未覆盖（按任务书诚信边界登记为覆盖缺口，不做推断）：

- ROG 本地工作区与数据目录的实际合规状态（`scripts/check_workspace_layout.py` 的对象是本地文件系统，GitHub 审计不可见，NC-AUD-063）；
- Windows 下 Electron 真机启动、安装/卸载/升级、NTFS 持久目录句柄行为、真实设备协议互通、断电恢复、低配机长稳——均需研发方在目标环境执行并留证；
- 任何 CPU/内存/磁盘吞吐、P50/P95/FPS/RSS、性能提升倍数——仓内无对应测量证据，本报告不给出此类数字。

## 证据与风险口径（全报告统一）

- 风险等级：P0 数据损坏/丢失、严重身份错误、核心不可用、系统性不稳定；P1 明显性能下降、重要业务缺失、长稳异常、大返工；P2 局部问题；P3 低风险优化。风险等级与是否阻塞交付分别判定（CSV 中独立字段）。
- 证据等级：E1 代码 + 调用链直接证据；E2 代码显示明确风险，取决于配置/规模/运行条件；E3 静态推断，需运行确认；E4 证据不足/不可访问。E2/E3/E4 不表述为已发生故障。
- 接管等级（接管矩阵）：L0 未实现；L1 代码存在但未接线；L2 隔离/TEST 实现可运行；L3 部分接线（可选注入或局部入口）；L4 正式接线但无完整验收；L5 正式接线 + 自动化测试护栏；L6 正式接线 + Windows/现场验收证据。
- 修复优先级：R0 立即；R1 近期（RC1 前）；R2 RC 前关闭；R3 后续性能；R4 长期精简。

## 阅读路径建议

1. 先读 `NC-V2-ARENA-EXECUTIVE-SUMMARY.md`（16 项口径）与 `NC-V2-ARENA-REMEDIATION-PLAN.md`（R0 清单）。
2. 需要证据时按 Finding ID 在 `NC-V2-ARENA-FINDINGS.csv` 定位，再跳对应专项文件。
3. 评估交付门时重点看：NC-AUD-001（产品形态）、NC-AUD-003（主键身份）、NC-AUD-010（全局预算）、NC-AUD-011（统一引擎接线）、NC-AUD-020/021/022（性能三放大器）、NC-AUD-040（规模证据缺位）、NC-AUD-061（CI 覆盖）。
