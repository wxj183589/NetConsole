# NC-ARENA-PHASE3-EXECUTIVE-SUMMARY — 第三阶段执行摘要（27 问）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`（nc-v2），main=`cc36dfc8a…`。

**1. 辅助资产总规模**：Git 受管 4,804 文件。辅助面：tests/ 750 文件 255,825 行（10.34MB）；scripts/ 221 文件 70,663 行（其中 maintenance 一次性脚本区 85 文件 39,318 行）；docs/ 1,748 文件 569,489 行（26.11MB，其中 reports 历史报告占 78%）；.agents 34 文件 1,556 行；AOCI 生成索引 2 个文件约 2.46MB。

**2. 测试代码与脚本**：代码 `tests/` Python 251,200 行（6,578 函数）+ Renderer 测试 60,631 行；脚本侧运行器/门禁脚本数十个（scripts/quality 11 文件、testing 3 文件、基线感知 pytest 等）。

**3. 夹具体积**：仓内无跟踪的 .sqlite/.zip 夹具（0 个，优）；体积大项为证据截图（单图 ≤0.46MB）与运行证据 JSON（1.21MB）；resources/tools 第三方二进制约 10MB 为发行件。

**4. 已失效测试资产**：已废止目标者 TR-01/TR-02；锁定旧慢路径行为 TR-08；保卫 TEST 夹具常量 TR-16；与 V2 约束冲突的旧轻量包/旧库兼容兼容断言面（TCA-11，留 V1 体系）。

**5. 重复测试**：TR-04（shadow↔foundation）、TR-10（任务双路径双断言）、TR-14（History 三代同契约）三组合并对象明确。

**6. 脚本资源/安全风险**：rmtree 16 文件、DROP TABLE 2、DELETE FROM 5、硬编码盘符 9、Remove-Item 3（均为静态检出，SCR 表逐项风险分级；构建区 rmtree 风险中高、维护区数据脚本高）。

**7. Skills 数量**：27 个 SKILL.md（`.agents/skills/`），共 34 文件 1,556 行。

**8. 过时 Skills**：4 个 8 行极简桩（bug-hunt/code-review/frontend-polish/release-notes）不算过时但价值待频次验证；业务技能 7 项锚 V1 模型需随域迁移（SKL 表）。

**9. 重复/冲突**：技能路由与目标最小集未对齐；与 nc_dev_mcp/AOCI 检索能力边界未裁决（AGC-04/10）。

**10. AGENTS 层级冲突**：文件层无冲突（仅根目录一份，无嵌套）；内容层有双源（DEVELOPMENT_RULES 并行）、本地硬编码路径与 V2 根叙述并行（AGC-02/05）。

**11. 错误约束 V2 的旧规范**：AGENTS 数据根 Authority（D:\NetConsoleData/-dev 叙述）与 V2 dev-v2 根并行；73 项基线豁免与严格门禁叙述张力（AGC-06）；旧轻量包兼容相关测试面（TCA-11）。

**12. AOCI 重复工作**：双份生成索引入 Git（baseline.json 1.22MB + aoci.code.txt 1.24MB），AGENTS 中 AOCI 章占 39% 篇幅（AGC-01/07/08）。

**13. MCP 重复建设**：仓内仅 4 文件（实现+需求+测试+文档），仓库侧自洽；与 ripgrep/AOCI 的重叠面待 ROG 实测裁决（E4）。

**14. Docs 总规模**：1,748 文件 569,489 行；md 全仓 1,803 文件；README 267 个。

**15. 当前权威规范**：`docs/architecture/netconsole-v2/`（114 文件）为 V2 权威集合；根级 ARCHITECTURE 等为混合源待裁决。

**16. 仅历史证据**：docs/reports（460 文件）、autonomous-development（161）、archive（163）、research（192）、investigations 历史部分、phase582/584。

**17. 错误/冲突/失效引用**：DCC-01 数据根双叙述、DCC-02 豁免条目路径待核、DCC-03 版本账缺 V2 线、DCC-06 多份总体架构并行；路径存在性全量核查未做（E3，抽样设计在报告内）。

**18. 可合并研发脚本**：零引用候选 85 面待逐个核（SCR-12）；构建脚本族收敛单入口（SCR-01/02）；质量门脚本保留。

**19. 过时 CI/构建**：唯一 workflow 仅 main 触发（CI-01）、75 分钟回归上限（CI-02）、RC 恒拒桩（CI-07）；V1 制品线待 TASK-11 迁移。

**20. 立即退役**：RET-01/02（PR/TR-01/02 同批）；RET-03 双生成索引候选（待 ROG 频次确认后）。

**21. 等待接管**：RET-08/09 域级群（PR-11/13/14/20 + TR-05/13/14/16/18）。

**22. 留 V1 体系**：KEEP-V1 类——维护脚本区、旧兼容测试面、workspace 本地检查、V1 发布证据链。

**23. 需迁移 V2**：MIG-01..10（质量门、业务技能、发布规范、安装器根、F01–F13 探针契约等）。

**24. V2 最小研发资产体系**：见 NC-V2-ASSET-TARGET-STRUCTURE.md（单 AGENTS 约束集、≤12 技能、统一测试/构建/诊断入口、证据索引、生成物不入 Git）。

**25. 可信精简潜力（分账）**：测试代码 15–30%（随生产退役，phase2 口径）；脚本行数须逐个定性后估（零引用面未定量前不给数）；生成索引 −2.45MB；README 桩群可减约半数低信息文件；默认回归耗时待实测。禁止跨账相加。

**26. 需 ROG 补充验证**：MCP/AOCI 实际运行与频次、本地布局合规、展开用例计数与套件耗时、Windows 测试运行器遗留进程、技能调用频次。

**27. 最终提交 SHA**：分支 `arena/f9e6843e-netconsole`，以推送后 HEAD 为准（交付汇报给出完整值）。
