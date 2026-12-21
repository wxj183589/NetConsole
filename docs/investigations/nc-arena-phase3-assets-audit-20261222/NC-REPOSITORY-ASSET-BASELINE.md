# NC-REPOSITORY-ASSET-BASELINE — AR-17 全仓辅助资产基线

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。方法：`git ls-files` 全量枚举 + 文件体积/行数实测（E1）。总量 4,804 个受管文件。

## 一、按目录规模（文件/行数/体积）

| 目录 | 文件 | 行数 | 体积 | 性质 |
|---|---|---|---|---|
| docs/ | 1,748 | 569,489 | 26.11MB | 文档（含历史报告主体） |
| tests/ | 750 | 255,825 | 10.34MB | 测试代码+数据 |
| src/ | 975 | 401,299 | 17.11MB | 生产（对照，非本阶段对象） |
| apps/ | 973 | 209,704 | 10.00MB | 前端/Electron（含其测试） |
| scripts/ | 221 | 70,663 | 2.94MB | 研发脚本 |
| resources/ | 39 | 152,514* | 11.04MB | 工具二进制+文本（*文本行含工具附带文件） |
| config/ | 19 | 7,834 | 0.48MB | 配置/基线 |
| artifacts/ | 13 | 307 | 0.02MB | 近空 |
| .agents/ | 34 | 1,556 | 0.11MB | Skills |
| .aoci/ | 4 | 25,600 | 1.24MB | 生成基线（baseline.json 占绝大部分） |
| tools/ | 6 | 2,166 | 0.10MB | 小工具 |
| .github/ | 3 | 370 | 0.01MB | 单 workflow + 2 README 桩 |

扩展名分布：.md 1,803、.py 1,761、.ts 624、.vue 206、.json 120、.png 79、.mjs 43、.ps1 7、.bat 2、.dll 4。根目录散落生成物：`aoci.code.txt`（1.24MB）、`.aoci/baseline.json`（1.22MB）、运行时证据 JSON 副本于 docs/reports（1.21MB）。

## 二、脚本区结构（scripts/ 221 文件）

maintenance 85 文件 39,318 行（55%）——一次性数据维护/回填/诊断脚本沉积区，是全仓最大的非生产代码池；dev 56/13,053；build 23/8,188；storage 14/3,366；architecture 18/2,293；quality 11/2,117；root 4/1,655；ui 7/371；testing 3/302。命名引用面：209 个脚本基名中 124 个在 docs/CI/skills 文本中被引用，85 个零引用（候选，非结论——动态/手工调用不可见，SCR-12/RET-04）。

## 三、文档结构（docs/ 1,748 文件）

reports 460 文件 442,885 行（77.8%，历史研发/验收报告+截图，二进制证据集中于此）；investigations 202/51,317；architecture 130/18,793（netconsole-v2 子集 114 文件为 V2 权威）；research 192/9,478；archive 163/9,676；autonomous-development 161/10,947；development+dev 101 文件群。README 全仓 267 个，含 `.github` 两份 3 行桩——门禁驱动的结果，信噪比问题见 DOC-10。

## 四、最近实质更新（git log -1 日期，E1）

tests 2026-12-22、scripts 12-21、docs 12-21、.aoci 12-20、.agents 12-18、.github 12-11、tools 2026-11-14。活跃面健康；tools/ 与 .github 为低频维护区。

## 五、基线结论

辅助资产不是「太多」而是「三分」：①核心面（tests/scripts-quality/.agents/docs-architecture）活跃有效；②历史证据面（docs/reports 等约 110 万行/163+192+161 文件群）体积大但性质正当，问题在索引与默认可见性；③沉积面（scripts/maintenance 一次性脚本、零引用候选、双份 AOCI 生成物、README 桩群）是精简主战场。后续专项按此三分推进，精简量与生产代码 50% 目标分账（RET 表）。
