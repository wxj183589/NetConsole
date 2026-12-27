# NetConsole 项目规范

## 产品与研发阶段

- NetConsole V2 是唯一正式产品和研发目标，主线为 `nc-v2`。`main` 保持冻结。V1 仓库、提交和原始数据只读保留，供成熟业务、协议及历史语义参考。V1 历史数据批量导入暂缓。
- 依次推进 P0 单机主体、四库及成熟业务接管，P1 性能与稳定性优化、代码精简、重复实现清理和旧代码退役，P2 现有轻量包所需的有限多机协作，P3 Windows 实机、Electron GUI、真实数据和设备、性能及长稳验收。P2 限于既有轻量包需求。
- 以最新 `nc-v2` 的源码和实际产品调用链识别真实缺口，优先复用已有 V2 原生能力。产品架构见 [产品模型](config/architecture/product_architecture.json)，版本、功能注册和数据路径分别以 `src/netconsole/core/version.py`、`src/netconsole/core/feature_registry.py` 和 `src/netconsole/core/paths.py` 为准。旧实现退役前核实 V2 正式入口、调用者、数据依赖和回归证据。

## 原生架构与业务正确性

- 正式桌面产品采用 Electron Main/Preload、Vue Renderer 和 FastAPI/Python Core。按功能适用范围验证 UI、IPC、Service、Owner、统一采集引擎、四库及查询、回放、导出消费者的实际调用链。共享逻辑留在既有层，退役入口与运行时保持退役。
- Static 管理基础资料与整数身份，Dynamic 保存 Current，Tasks 管理任务和采集会话的生命周期，History 保存历史事实及索引。Raw 保存可追溯的原始证据，Facts 保存从 Raw 解析并核验的结构化事实。新增业务使用 V2 正整数身份和既有 Owner、Scheduler 契约，禁止引入 V1 UUID、旧数据库、旧运行时或永久兼容层。详见[整数身份与四库契约](docs/architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)。
- 保护有效 Current 和可追溯 Raw。失败或过期结果禁止覆盖有效 Current，解析失败仍须保留原始证据。按调用链验证并发、幂等、失败、取消、重试、恢复及终态资源释放。设备、主备地址、角色、任务/会话、来源与 generation 使用精确身份。禁止按名称或 IP 模糊合并，未知目标或身份冲突时拒绝操作。
- Renderer 负责呈现、输入和轻量校验，Router 负责 DTO、权限、Service 调用与响应映射。网络、磁盘、解析和批处理须保持 UI 可响应。导入导出遵循[用户文件交互](docs/export/USER_FILE_INTERACTION.md)与现有 Export Process，复用动作注册、文件选择和 Artifact 保存，取消选择时不得创建任务或报告成功。界面保持简洁、键盘可用，重要状态须有颜色和动画之外的表达。

## 并行研发与 Git 集成

- A–F 使用固定工作树和独立任务分支，明确任务边界、文件所有权与交付范围。总控协调共享文件、API/DTO 和数据契约的修改顺序。新任务从最新 `github/nc-v2` 创建 `codex-A/A001-task-name` 至 `codex-F/F001-task-name` 格式的分支，按对应线路历史递增编号。并发最多 10 路，包含一名总控、六路研发和最多三路按需辅助。当前任务完成或确认功能已具备时，从活动研发阶段选择下一个有源码证据的独立缺口。
- 各线定向验证后按任务范围暂存、提交、推送并核对本地与远端 SHA。总控基于最新 `nc-v2` 逐项选择性集成，运行消费者回归，提交、推送并独立回读主线 SHA。主线只由总控串行写入。禁止强推、重写公共历史及整段合入无关分叉。
- 保护现有修改、未跟踪文件与活动任务。分支、Worktree、临时文件及文档治理作为后台工作并行推进，不得成为生产研发、验证或安全提交的前置门禁；未提交内容由所属线路保护，不因其回收延期其他线路。CI 结果用于验证和诊断，遵守实际仓库保护规则。
- Git 写操作前核对仓库、分支、远端、HEAD、工作状态和关联 Worktree。仅处理授权且归属明确的资源。禁止 `git reset --hard`、`git clean`、`git stash`、`git push --force` 和强制移除 Worktree。回收前核对本地与远端独有成果、未提交/未跟踪/忽略文件和活动使用。有效成果先迁移并验证，满足条件的分支随即完成双端回收。仍有价值的历史资料、交付证据和归属不明的资源应保留。

## 数据与文件管理

- 遵循 [Workspace 布局](docs/development/workspace-layout.md)与[仓库布局](docs/development/repository-layout.md)。创建任务目录或安排测试与构建输出时，按适用范围使用 `python -m scripts.check_workspace_layout`，优先复用现有目录与工具。临时报告、缓存和测试数据存放于对应 Workspace 目录，勿放在仓库根。
- 明确区分 Production、长期真实开发数据与 Test/Fixture。真实数据根独立于程序安装目录，发布制品存入 Workspace 的 `release/<version>` 并保留已有制品。未经明确授权，禁止覆盖、重建、复制或清理 Production 和长期真实开发数据，也不得将它们用于自动化测试。自动化使用 `RuntimeMode.TEST` 与隔离 fixture。
- 新源码和资源放入现有规范目录，不新增未经授权的顶层目录。源码及资源定位不得依赖 `Path.cwd()`。按任务范围提交相关源码、必要测试或文档。保持 `.gitignore` 与项目生成物布局一致，不忽略源码、fixture 或必要验收证据。凭据、密钥、真实数据、运行数据库、日志、抓包和临时导出禁止提交。

## 验证与文档

- 依据 [Change Impact](docs/development/CHANGE_IMPACT_FRAMEWORK.md)和 `python -m scripts.quality.check_change_impact --paths ...` 检查共享契约及消费者。优先运行与业务行为相关的定向测试，重大改动扩大相关回归范围，共享契约合入主线后复验。失败时对比基线与新增问题。
- 分别记录源码调用链、自动化测试、Windows/Electron 实机、真实数据与设备及长稳的证据和状态。接口、页面或测试覆盖单独不足以证明业务正式接管，未执行的验收不得标记为通过。
- 架构变化维护对应专题文档，开发进展写入既有任务账本。AGENTS.md 只记录长期项目约束。按 [Codex Skills 索引](docs/development/CODEX_SKILLS.md)加载 `.agents/skills/` 下适用的领域规范，用户文件交互和导出分别遵循 `netconsole-user-file-interaction-skill` 与 `netconsole-export-report-skill`。AOCI 仅辅助源码定位。
