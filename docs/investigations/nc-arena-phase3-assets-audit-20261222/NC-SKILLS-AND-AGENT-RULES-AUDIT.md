# NC-SKILLS-AND-AGENT-RULES-AUDIT — AR-19 Skills/AGENTS 审计（含 AOCI/MCP 专项）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。清单：NC-SKILL-INVENTORY.csv（SKL-01..27）、NC-AGENT-RULE-CONFLICTS.csv（AGC-01..10）、NC-ASSET-DEPENDENCIES.csv（DEP-01/09/10/11）。

## 一、资产与上下文成本（实测）

- AGENTS.md 仅根目录一份（278 行、20,860 字符），**无嵌套 AGENTS → 无文件层级冲突**（E1 结论，与任务书假设相反，特此订正）。
- 27 个 SKILL.md 全在 `.agents/skills/`，合计约 5.9 万字符；其中 4 个为 8 行极简桩（bug-hunt、code-review、frontend-polish、release-notes，各约 230–250 字符——内容合法，是刻意的短提示，非失效）。
- 每任务上下文上界：AGENTS 全文（20,860 字符）+ 路由命中的技能子集。AOCI 章（171–278 行）占 AGENTS 的 39%——单工具流程篇幅为最大单项负担（AGC-01）。Token 数无可靠统计口径，仅给字符数（按任务书标记为估算面）。

## 二、冲突与约束点

| 点 | 证据 | 处置 |
|---|---|---|
| AOCI 章过重 | AGENTS.md:171-278（108/278 行） | CONSOLIDATE：AOCI 流程细节移入技能或独立文档，AGENTS 只留入口与边界（AGC-01） |
| 硬编码 ROG 路径入版本文件 | AGENTS.md:21-24、60（D:\NetConsoleData(-dev) Authority 叙述） | REWRITE：V2 规则引用变量化根名；ROG 本地细节留本地配置（仓外不可见 E4） |
| 双份总规 | AGENTS.md vs docs/DEVELOPMENT_RULES.md（AGC-05） | 逐条裁决单权威 |
| 73 项豁免与严格叙述张力 | ARCHITECTURE_EXCEPTIONS.md + baseline 文件（AGC-06） | 台账化到期（TASK-26） |
| 技能路由未对齐目标最小集 | AGENTS:138-170 路由表 vs 27 技能（AGC-04） | 按调用频次（ROG 数据）裁剪 |

内容层结论：未发现「V1 规则明文禁止 V2 方向」的条文（AGENTS 的 V1 叙述以数据根与发布目录为主，风险在默认锚定而非禁令）；Change Impact L1–L4 命名与测试层级混淆已在二阶段注记（AGC-03，保留+注记）。

## 三、AOCI 与 MCP 专项

**AOCI（仓库内，E1）**：`.aoci/`（config.json 12,886B + baseline.json 1,221,585B）与根 `aoci.code.txt`（1.24MB）为双份生成索引入 Git；`.aoci/README.md` 自述「配置或基线变更应单独审阅，不要为通过门禁而更新基线」——纪律文本存在，但生成物入 Git 的 diff 噪声与每任务强制认知维护（AGENTS:243 任务收尾节）的成本收益未见实测（ROG 侧 E4）。判定：GENERATED/INVESTIGATE（RET-03）——先测频次与命中率，再决定「按需生成不入 Git」；本地运行状态不作结论。

**MCP（仓库内，E1；运行态 E4）**：仅 4 文件——`scripts/dev/nc_dev_mcp.py`、`scripts/dev/nc-dev-mcp-requirements.txt`、`tests/quality/test_nc_dev_mcp.py`、`docs/testing/NC_DEV_MCP.md`。无第二套 MCP 实现（无重复建设）；与 ripgrep/AOCI 检索的职责重叠面需实测裁决（DEP-10）。本审计不判断本地 MCP 是否运行。

## 四、最小必要规范体系（方案，见 TARGET-STRUCTURE）

AGENTS 瘦身为入口+边界+路由（AOCI 细则出走、本地路径变量化）；技能保留通用与桩类，业务技能随 BIZ 域迁移（MIG-02）；MCP/AOCI 二选一为默认检索面，另一降为可选。频次数据（ROG 侧）是裁剪前置，未取得前不删任何技能。
