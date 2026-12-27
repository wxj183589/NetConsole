# NetConsole 项目开发规范

## 产品目标与研发阶段

- NetConsole V2 是唯一正式产品和研发目标，正式主线为 `nc-v2`。V1 停止正式运行和独立研发，只作为成熟业务、协议与历史语义的只读参考。不得改动 V1 的 `main`、删除其仓库或数据、把旧 UUID/数据库/运行时带入 V2，也不得未经要求执行历史批量导入。
- 依次推进 P0、P1、P2、P3。P0 完成单机主体业务、四库和成熟业务接管；P1 开展性能/稳定性优化、代码精简、重复实现清理和旧代码退役；P2 只完善现有轻量包支持的有限多机协作；P3 完成 Windows、Electron GUI、真实数据/设备及长稳验收。后续阶段不得挤占前序阶段的主体研发。
- 以当前源码、测试、产品调用链和最新 `nc-v2` 为准。产品模型查 `config/architecture/product_architecture.json`；版本、功能注册和数据路径分别以 `src/netconsole/core/version.py`、`src/netconsole/core/feature_registry.py`、`src/netconsole/core/paths.py` 为准。已存在的原生能力直接复用。测试、计划或历史报告不能单独证明产品接管。

## 核心架构与业务正确性

- 正式桌面产品为 Electron Main/Preload/Vue Renderer + FastAPI/Python Core。按功能适用范围核实 UI、IPC、Service、Owner、统一采集引擎、数据库、Tasks、Raw、History 和导出消费者的生产调用链。共享逻辑留在既有层中，不恢复 Qt/PySide6、独立 Agent、第二套 Renderer/Core 或已退役的 SNMP Center/无线勘测入口。
- Static 管理基础资料和整数身份，Dynamic 保存 Current，Tasks 管理任务和采集会话生命周期，History 保存已确认的历史事实与索引。Raw 保留可追溯的原始证据，Facts 保存从证据解析并核验的结构化事实。新业务关系使用 V2 正整数身份及既有 Owner、Scheduler 契约，不引入 V1 UUID、旧数据库或永久兼容层。详见 docs/architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md。
- 生产切片须核对真实写入者到存储、读取者、页面及导出消费者的适用调用链，覆盖成功、失败、取消、并发、重试和恢复。失败或过期结果不能覆盖仍有效的 Current；原始证据不得因解析失败丢失；资源应在终态释放。按真实缺口最小实现，不为保持并发或任务编号发明功能。
- 设备关联不得用名称或 IP 模糊合并。保留设备、主备地址、角色、任务/会话、来源与 generation 的精确身份边界。未知目标、身份冲突或可能造成错误配置时失败关闭。
- Renderer 负责呈现、输入和轻量校验；Router 负责 DTO、权限、Service 调用和响应映射。网络、磁盘、解析、压缩、批处理及导出不能阻塞 UI；导出遵循 `docs/export/USER_FILE_INTERACTION.md` 和既有 Export Process。

## 并行研发与集成

- 总控负责任务去重、契约协调和唯一主线集成。A–F 各自在固定工作树使用独立任务分支，明确文件所有权和交付范围；新任务分支按 codex-A/A001-task-name 至 codex-F/F001-task-name 命名，并从最新 github/nc-v2 创建，编号按各路历史递增。最多使用 10 路执行容量，包括总控、六路研发及最多三路动态辅助。并发按实际任务决定，不为占满容量造任务。
- 一条工作线确认功能已存在或没有可界定代码缺口时，保持工作树不变，及时从 P0 找另一个有源码证据的独立缺口。未提交内容、未跟踪文件和活动任务必须保护。共享文件、DTO、数据库或契约由总控协调修改次序，不允许无协调并行写入。
- 研发、定向验证和可安全提交不等待分支盘点、Worktree 清理、文档治理、辅助审查或 CI。治理与回收在后台并行推进；辅助任务不得写正式主线。平台不能保持的后台任务不得被描述为常驻运行。
- 每个独立切片完成定向验证后，只暂存归属明确的文件，本地提交并推送自己的正式任务分支，回读两端 SHA；总控从最新远端 `nc-v2` 选择性集成，运行合并后消费者回归，提交、推送主线并回读远端 SHA。成熟切片不等待其他线路完成。禁止强推、重写公共历史、整段合并无关分叉或以未验证提交代替验收。
- 分支/Worktree 回收不作为生产前置门禁。核对独有提交、未提交/未跟踪/忽略文件、活动进程和成果去向；有效成果先安全迁移，符合条件的每个对象随即完成双端回收。只清理明确归属且确认可回收的任务资源。保留用途不明、混合归属、必要证据及未审阅成果。禁止 `git reset --hard`、`git checkout -- .`、`git clean`、`git stash`、`git push --force` 和强制移除 Worktree。

## 仓库、数据与产物边界

- Workspace、数据 Authority、运行目录和产物位置以 docs/development/workspace-layout.md、docs/development/repository-layout.md 及当前路径实现为准。创建任务目录、测试运行或构建输出前检查布局并运行 python -m scripts.check_workspace_layout，适用时复用 python -m scripts.maintenance.task_worktree。不得在仓库根放临时报告或数据，未经授权不得新建顶层目录。
- Production 与长期真实开发数据根不是 fixture、备份或临时副本，不得未经授权覆盖、重建、复制或清理，也不得用于自动化测试。自动化使用显式 `RuntimeMode.TEST`、隔离 fixture 和 Workspace 下按任务标识的运行目录。
- 安装程序目录不得保存用户数据库。正式发布制品只写项目 `release/<version>`，既有目录不覆盖；仓库内 `dist/` 仅保存可再生中间物。真实数据、凭据、密钥、SQLite、日志、抓包和临时导出不得提交。
- 新代码放入既有 `src/netconsole`、`apps/desktop_electron`、`apps/desktop_renderer`、`tests` 或相应规范目录。源码定位不得依赖 `Path.cwd()`。资源归属或历史数据用途不明时先核查并保留。
- Git 写操作前核对仓库根、当前分支、远端、工作状态、HEAD 和关联 Worktree。提交只包含本任务明确文件。不要假定远端叫 `origin`，也不要修改冻结的 `main`。

## 变更影响、测试与交付

- 根据 `docs/development/CHANGE_IMPACT_FRAMEWORK.md` 和 `python -m scripts.quality.check_change_impact --paths ...` 识别风险、共享契约和消费者。Task/Job、Renderer API、Export、身份、数据库、DataRoot、Electron 等变更需检查登记消费者；共享改动合入最终主线后复验。
- 先运行直接相关的定向测试与代码质量检查。Python 改动按需运行 pytest、Ruff、py_compile；Renderer 改动在 `apps/desktop_renderer` 运行相关 Vitest、`pnpm exec vue-tsc -b` 或构建。重大契约风险按基线扩大回归。CI 结果用于记录和诊断，失败时区分基线与新增问题，不得作为停下独立生产研发的前置门禁。
- 明确区分源码、单元/消费者测试、真实数据、Electron/Windows、真实设备和长稳验收。状态只报告 PASS、FAIL、PARTIAL、BLOCKED、NOT RUN 或 NOT VERIFIED。测试通过不等于产品接管，未执行项目不得写成通过。
- 改动涉及导入/导出时复用固定动作注册表、文件选择、Artifact 与保存协调器；取消选择不创建任务或成功提示。UI 采用清楚层级、简洁文案、键盘可用和适当滚动，重要业务状态不得只靠颜色或动画表达。
- 重要架构与状态变化同步对应专题文档或任务账本，不把短期 SHA、测试输出或任务计划写入本规范。交付报告实际分支/提交、文件范围、定向验证、推送和集成状态、数据影响、未验收范围与阻塞。

## Skills

项目 Skills 位于 .agents/skills/，索引为 docs/development/CODEX_SKILLS.md。按任务加载适用领域 Skill：netconsole-user-file-interaction-skill 和 netconsole-export-report-skill 用于用户文件与导出；netconsole-ac-management-skill 用于 AC/FIT-AP；netconsole-device-management-skill 用于设备 CRUD；netconsole-electron-desktop-skill 用于 Electron Main/Preload/IPC；netconsole-trackside-ap-skill 和 netconsole-rail-base-data-skill 用于轨旁 AP/基础资料；netconsole-ground-unattended-skill 用于无人值守；netconsole-online-mr-skill 和 netconsole-mesh-analysis-skill 用于 MR/MESH；netconsole-data-safety-skill 和 netconsole-ap-identity-skill 用于存储/身份；netconsole-change-review-skill 用于共享层变更。

AOCI 仅辅助定位源码，不是研发、验证、提交、发布或门禁的前置条件。
