# NC-V2-ARENA-PHASE2-INDEX — 第二阶段独立技术研究索引

## 基线固定（本阶段一切结论的分析 SHA）

| 项 | 值 |
|---|---|
| 本阶段固定研究 SHA（nc-v2） | `f0287d829b6588a60ef04892c9faabcdf6bbb6b5` |
| 第一阶段审计基线（nc-v2） | `0e4e5f5f4ebb20ae5d97d5a79cf6dc61e7a19297` |
| 第一阶段审计提交 | `a2d05007c6af695a5b866129085372ff9fa35c9c`（分支 `arena/f9e6843e-netconsole`） |
| main HEAD（研究期间未变） | `4d2b03bef19eaa476711da0f7b3634a4dbea523f` |

基线差异核查（E1）：第一阶段基线至固定 SHA 仅 7 个提交、7 个文件变化（`v2_integer_trackside_switch.py`、`electron_integer_heartbeat.py`、`electron_integer_switch_lldp_read.py`、`v2_integer_switch_lldp_test.py`、`v2_windows_integer_trackside_switch_raw.py` 及 2 个测试文件），第一阶段 43 项发现的关键证据文件**均未被改动**，结论不因主线更新失效；新增 7 提交为 TEST 交换机 LLDP 证据链扩展与 Heartbeat 观察者释放修复，已在对应清单中标注（RES-23、PR-18）。

证据完整性注记：第一阶段报告内嵌的基线 SHA 为 35 字符短前缀形式（可由 GitHub 解析），完整 40 字符 SHA 如上表；第一阶段报告按约束不作修改，特此登记。

## 交付清单（16 报告 + 9 CSV）

| # | 文件 | 专项 |
|---|---|---|
| 1 | NC-V2-ARENA-PHASE2-INDEX.md | 本索引 |
| 2 | NC-V2-ARENA-PHASE2-EXECUTIVE-SUMMARY.md | 回答最终汇报 23 问 |
| 3 | NC-V2-FORMAL-TAKEOVER-DESIGN.md | AR-02 正式产品接管 |
| 4 | NC-V2-GLOBAL-COLLECTION-BUDGET-DESIGN.md | AR-03 全局预算与运行时 |
| 5 | NC-V2-INTEGER-SCHEMA-REVIEW.md | AR-04 四库逐表评审 |
| 6 | NC-V2-HISTORY-SCALE-DESIGN.md | AR-04 历史规模设计 |
| 7 | NC-V2-PERFORMANCE-100X-STUDY.md | AR-05 100× 可行性 |
| 8 | NC-V2-PERFORMANCE-BENCHMARK-PLAN.md | AR-05 基准体系 |
| 9 | NC-V2-PRODUCTION-CODE-50PCT-STUDY.md | AR-06 规模复核与 50% 路径 |
| 10 | NC-V2-PRODUCTION-RETIREMENT-PLAN.md | AR-06 生产退役清单 |
| 11 | NC-V2-TEST-BASELINE-REPORT.md | AR-15 测试资产基线 |
| 12 | NC-V2-TEST-EFFECTIVENESS-AUDIT.md | AR-15 有效性审计 |
| 13 | NC-V2-TEST-RETIREMENT-PLAN.md | AR-15 测试退役 |
| 14 | NC-V2-TEST-ARCHITECTURE-DESIGN.md | AR-15 分层测试体系 |
| 15 | NC-V2-PRODUCTION-TEST-CO-RETIREMENT.md | 生产×测试同步退役机制 |
| 16 | NC-V2-INTEGRATED-IMPLEMENTATION-ROADMAP.md | 六专项统一实施路线 |
| C1–C9 | NC-V2-TAKEOVER-MATRIX.csv / RUNTIME-RESOURCE-INVENTORY.csv / SCHEMA-INVENTORY.csv / PERFORMANCE-OPPORTUNITIES.csv / PRODUCTION-RETIREMENT.csv / TEST-INVENTORY.csv / TEST-RETIREMENT.csv / PRODUCTION-TEST-MAPPING.csv / IMPLEMENTATION-BACKLOG.csv | 结构化证据 |

编号体系：BIZ-（业务）RES-（资源）SCH-（表）PERF-（性能路径）PR-（生产退役）TA-（测试资产）TR-（测试退役）MAP-（映射）TASK-（任务）。

证据等级：E1 源码+调用链直证；E2 沙箱可复现实验；E3 代码推断；E4 需 Windows/真机/现场。每条结论标注等级；理论模型不冒充实测；静态无引用不单独证明可删除。

约束继承：四库+文件分层、紧凑整数身份、禁旧兼容/双写/转换层、Raw 及时落盘、缓存限制、多机仅既定七步流程、Windows 原生——均按任务书 §4 执行，不重提相反方案。
