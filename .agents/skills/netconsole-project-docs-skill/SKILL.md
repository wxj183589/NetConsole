---
name: netconsole-project-docs-skill
description: "NetConsole README、docs、架构说明、REFACTOR_MAP、Job/Export、AP Identity、Online MR、MESH、SNMP、数据目录、UI 规范或 Codex Skills 文档同步任务时使用。只实现代码且无文档影响、纯错别字或用户报告生成不使用本 Skill。"
---

# 目标

NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。 首查 `docs/architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md` 与产品入口。AOCI 仅辅助定位，不控制流程或自动化。

根据当前代码、测试和 diff 同步项目文档，清楚区分已完成、兼容层、shadow、部分迁移、未迁移和规划，不把历史方案写成现实。

# 触发与反例

触发示例：

- “同步本次 Job Center 架构改造文档。”
- “更新 README、docs 索引和 REFACTOR_MAP。”
- “整理项目级 Codex Skills 的路由说明。”

不应触发：

- “只实现一个没有文档影响的内部函数。”
- “生成一次性用户报告或只改一个错别字。”

# 输入与输出

- 输入：当前 diff、生产代码、测试结果、目标文档和已确认的状态边界。
- 输出：最小 Markdown 修改、链接/事实验证和未同步风险。
- 允许修改生产代码：不允许；文档任务默认只改 Markdown/Skill。发现代码问题时报告，不为迁就文档改业务代码。

# 开始前读取

- `README.md`、`AGENTS.md`、`docs/README.md`、目标专题文档。
- `src/netconsole/core/version.py`、`src/netconsole/core/feature_registry.py`、`src/netconsole/core/paths.py`。
- 与任务相关的 `src/netconsole/services/job_center/`、`src/netconsole/services/export/` 和测试。
- 涉及逆向/协议分析时，先检索仓库与 Git 历史中的样本、CSV、脚本和复现记录；缺失证据统一标记 `UNVERIFIED`。

# 工作流程

1. 按“生产代码 > 测试/断言 > 当前 diff > 当前专题文档 > Git 近期提交 > 历史规划”确认事实。
2. 检查 README、docs 索引、架构、开发规则、`docs/architecture/REFACTOR_MAP.md` 和受影响领域专题。
3. 明确标注已完成、保留兼容层、shadow/diagnostics、部分迁移、尚未迁移、规划中或禁止接管。
4. 读取 `src/netconsole/core/version.py`、Feature Registry 和 PathResolver，不手写可能漂移的版本、入口或路径。
5. 使用仓库相对链接，不创建大小写不同的重复文档，不复制整份源码或整套 docs 到 Skill。
6. 审计 `.agents/skills/`：被退役架构或删除模块完全取代、且无活动触发面的 Skill 才删除；仍有现行职责但事实陈旧的原位更新，并同步 `AGENTS.md` 与 `docs/development/CODEX_SKILLS.md`。

# 项目约束

- 不编造命令、路径、测试结果或功能状态；不写开发机绝对路径、真实账号、密码、community、IP 或 MAC。
- RE 文档必须用 `CONFIRMED / SUPPORTED / INFERRED / UNVERIFIED / REJECTED` 区分证据，不把文件名、口头摘要或单一样本当作已确认算法。
- 独立 Windows Go Agent 已退役；不能在当前产品文档中继续描述 Agent 管理、远程执行或发布能力。历史数据库字段只能作为兼容事实说明。
- AP Identity 不得写成已全面接管；`legacy_tasks.py` 存在时不得写成全部任务已迁移。
- Electron/Qt 迁移已关闭：当前架构事实读取 `config/architecture/product_architecture.json`，历史迁移矩阵只在 `docs/archive/**` 追溯；不得新增 migration wave、phase cleanup 或 parity 作为当前开发阶段。
- 长期维护验证入口是 `python -m scripts.quality.local_gate --mode auto`；Consumer Suite 必须引用 `config/architecture/change_impact_matrix.json` 的稳定 suite ID，不在文档中复制第二套命令事实。
- 产品 changelog 只记录实际用户功能变化；纯 Codex Skill 工作不伪装成产品功能。

# 验证与失败报告

- 检查 Markdown 相对链接、文件名、索引覆盖、版本/路径来源和 diff whitespace。
- 未运行测试时只引用已有可核实结果，不写“测试通过”。
- 源码与文档冲突时报告差异并以代码/测试为准；无法确定时标注待确认。
- 输出修改文档、事实来源、Skill 新增/更新/删除理由、链接检查和仍可能过期的内容。

# 相关 Skills

- 项目级评审：`netconsole-change-review-skill`。
- Skill 创建/升级：`skill-creator`。
