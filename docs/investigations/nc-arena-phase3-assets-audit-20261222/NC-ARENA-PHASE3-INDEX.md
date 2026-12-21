# NC-ARENA-PHASE3-INDEX — 第三阶段：测试/脚本/Skills/研发工具/文档资产审计索引

## 基线固定

| 项 | 值 |
|---|---|
| 本阶段固定研究 SHA（nc-v2） | `f0287d829b6588a60ef04892c9faabcdf6bbb6b5` |
| main HEAD（研究期间） | `cc36dfc8a7dd15ea07f35fdc872efc43ff7ba7b5`（第一阶段后推进 11 提交：V1 侧任务快照/取消有界等维护修复，未进入 nc-v2 基线，构成两线分岔注记） |
| 第二阶段最终审计提交 | `aaa3d637d08d2a95ec6c089d7fc1cfe7e47def7f` |
| 审计范围 | Git 受管文件全量普查（4,804 文件）+ 代码/配置/引用静态分析；ROG 本地状态、全局 Skills、MCP 实际运行一律标 E4 不可见 |

## 交付清单（11 报告 + 13 CSV）

| 文件 | 专项 |
|---|---|
| NC-ARENA-PHASE3-INDEX.md | 本索引 |
| NC-ARENA-PHASE3-EXECUTIVE-SUMMARY.md | 27 问回答 |
| NC-REPOSITORY-ASSET-BASELINE.md | AR-17 全仓资产基线 |
| NC-TEST-ECOSYSTEM-AUDIT.md | AR-18 测试代码深度审计（继承二阶段 TR 编号） |
| NC-TEST-SCRIPT-FIXTURE-AUDIT.md | AR-18 运行器与夹具审计 |
| NC-SKILLS-AND-AGENT-RULES-AUDIT.md | AR-19 Skills/AGENTS + AR-19 附 AOCI/MCP（合并） |
| NC-DOCS-AUTHORITY-AUDIT.md | AR-20 文档权威性审计 |
| NC-DEV-SCRIPTS-TOOLS-AUDIT.md | AR-21 研发脚本（含资源成本节） |
| NC-CI-BUILD-RELEASE-AUDIT.md | AR-21 CI/构建/发布 |
| NC-V2-ASSET-TARGET-STRUCTURE.md | AR-22 V2 最小研发资产体系 |
| NC-ASSET-RETIREMENT-ROADMAP.md | AR-22 统一迁移与退役路线 |
| NC-ASSET-INVENTORY.csv | 全仓辅助资产总清单（AST-01..24） |
| NC-TEST-CODE-AUDIT.csv | 测试代码审计（TCA-01..12） |
| NC-TEST-SCRIPT-AUDIT.csv | 测试脚本/运行器（TSA-01..10） |
| NC-TEST-FIXTURE-AUDIT.csv | 夹具审计（TFX-01..08） |
| NC-SKILL-INVENTORY.csv | Skills 清单（SKL-01..27） |
| NC-AGENT-RULE-CONFLICTS.csv | 规范冲突（AGC-01..10） |
| NC-DOCS-INVENTORY.csv | 文档清单（DOC-01..14） |
| NC-DOCS-CONFLICTS.csv | 文档冲突/失效引用（DCC-01..08） |
| NC-DEV-SCRIPT-INVENTORY.csv | 研发脚本（SCR-01..14） |
| NC-CI-BUILD-AUDIT.csv | CI/构建审计（CI-01..12） |
| NC-ASSET-DEPENDENCIES.csv | 资产依赖（DEP-01..12） |
| NC-V2-ASSET-MIGRATION.csv | V2 迁移清单（MIG-01..10） |
| NC-ASSET-RETIREMENT.csv | 统一退役清单（RET-01..12，继承 PR/TR 不重编号） |

证据等级 E1（源码/配置/引用）/E2（沙箱实验）/E3（推断）/E4（需 ROG/Windows/现场）。静态无引用仅作候选证据，敏感信息不复制原文。

前两阶段继承：测试退役沿用 TR-01..18、生产退役沿用 PR-01..22、任务沿用 TASK-01..28；本阶段新增编号仅用于资产层（AST/SKL/AGC/DOC/DCC/SCR/CI/DEP/MIG/RET/TCA/TSA/TFX）。
