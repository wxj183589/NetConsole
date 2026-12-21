# NC-ASSET-RETIREMENT-ROADMAP — AR-22 统一资产迁移与退役路线

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。统一退役清单见 NC-ASSET-RETIREMENT.csv（RET-01..12），继承二阶段 PR/TR 编号不重复统计。

## 一、四波路线（含量化潜力，分账）

**波次 0（立即，证据充分）**
- RET-01/02：PR-01/03 + TR-01/02 同批退役（TASK-20）；
- RET-12：实验模拟脚本标注归档；
- CI 三件套设计（TASK-26，研发侧执行时计）；
- 证据索引化（DOC-01/02/06/07 状态标注，不删文件，仅降默认可见性）。

**波次 1（V2 接管中）**
- TASK-11 制品线收敛（SCR-01/02/14、CI-06）；AGENTS 瘦身+路径变量化（AGC-01/02，待 ROG 频次）；文档单权威裁决（DOC-04/05/12）；质量门台账化（MIG-01）。

**波次 2（各域接管后，RU 单元触发）**
- RET-08/09 域级群：PR-11/13/14/20 + TR-05/13/14/16/18 按 CO-RETIREMENT 流程逐单元退役；
- 业务技能随域迁移（MIG-02）；发布规范迁移（MIG-04）。

**波次 3（V1 维护结束后清理）**
- RET-07 maintenance 一次性脚本区定性清退（KEEP-V1 期满后）；TCA-11 旧兼容测试面移除；workspace 本地检查类转 V1 档案。

## 二、分类去向总表

| 去向 | 代表项 |
|---|---|
| KEEP | 质量门脚本、ta-L0/L1 核心测试、tools/、resources 发行件、conftest |
| KEEP-V1 | maintenance 数据脚本、旧兼容测试、workspace 布局检查、change 历史证据链 |
| KEEP-EVIDENCE | docs/reports、investigations 历史、autonomous-development、archive/research、phase582/584、截图证据 |
| MIGRATE-V2 | MIG-01..10（质量门/技能/发布/安装器/探针契约） |
| CONSOLIDATE | 双总规、README 桩群、视觉夹具分账、样本库集中、构建脚本族 |
| REWRITE | AGENTS（瘦身+变量化）、CI workflow（触发/分片）、构建脚本（V2 制品线） |
| RETIRE-NOW | RET-01/02 |
| RETIRE-AFTER-TAKEOVER | RET-08/09 |
| GENERATED | RET-03 双 AOCI 索引（候选不入 Git） |
| EXPERIMENTAL | RET-12、SCR-10/11、E 系列不可复现记录 |
| INVESTIGATE | RET-04（零引用 85 面）、AGC-10（MCP 裁决）、DCC-02/08（路径核查） |

## 三、量化潜力（分账汇总，防重复统计）

- 测试代码行数：按二阶段口径全接管后 15–30%（RET-09 承接 RU 单元）；
- 测试脚本行数：待 TSA 逐项定性（当前仅 TSA-04 一例标记）；
- 夹具体积：生成索引 −2.45MB（RET-03）；截图证据不删（账面转移至索引按需）；
- Skills：27 → 目标约 18–20（业务 7 项迁移后按频次裁剪，桩类保留）；AGENTS 瘦身目标字符降幅待频次实测；
- Docs：可合并主题 6 组（DCC-06）、可归档状态标注 5 目录群（不删）；
- 研发脚本：零引用候选 85 文件待核出真冗余子集（未定量）；
- CI：workflow 1 个不增（分片改造）；默认回归耗时优化潜力待分片实测；
- 磁盘（云侧）：不可见面（E4），仅给仓内可控项（生成物、证据分账）。

## 四、纪律

本阶段不执行任何退役/迁移/重写；每单元须满足其 CSV 前置条件（频次实测、七面核查、接管验收、ROG 确认）后方可由 Codex 实施。V1 维护能力不因本路线受损（KEEP-V1 全程保留至声明期满）。
