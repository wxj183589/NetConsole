# NetConsole 项目开发规范

## 1. 产品目标与阶段

- NetConsole V2 是唯一正式产品和研发目标，正式研发、集成与交付主线为 `main`。`nc-v2` 保留为迁移观察分支，`nc-v1` 冻结保留为 V1 的只读历史备份分支。
- V1 已按产品决策退出研发和生产使用范围。原始代码、历史提交、数据库、日志和必要配置按只读历史资产保全。V1 历史数据批量导入暂缓。
- P0 优先完成 V2 单机主体、四库和成熟业务接管。P1 聚焦性能、稳定性、代码精简和旧实现退役。P2 只完善原有轻量包所需的有限多机协作。P3 对应第六阶段正式验收。多机扩展、分支治理、文档整理和重复审计不得阻塞 P0 生产缺口。

### 六阶段执行顺序

按下列顺序确定研发优先级与集成依赖。相互独立且无共享契约冲突的切片可以并行，优先解决最早未完成阶段的生产缺口。各阶段按实际业务链及验收证据核对，进度不得以提交数或测试数替代。

1. **基础体系与设备管理。** 完成组织、线路、局点、站点、区间、设备、AC/FIT-AP 和交换机端口基础管理。统一资源、任务和业务接口，落实 Static/Dynamic、正整数身份、IP 变更、主备地址及角色和批量维护。
2. **核心业务采集与统一引擎。** 接管 AC/FIT-AP 和轨旁 AP 光衰、交换机、LLDP 和端口历史。统一 Collection Engine、Owner、Scheduler、Tasks、派发、并发和连接管理，统一启动、停止、取消、超时、重试和恢复生命周期。
3. **MESH、MR 与无线事件。** 接通 MESH/MR 在线及周期采集、原始日志、大文件流式解析、断点恢复、离线分析、历史查询回放和导出。接管 AC connection-record、FIT-AP 接入、离线和切换事件，保留事件时间、AC 归属和管理地址，按精确身份关联 AP、车辆、站点和区间。
4. **四库一致性与无人值守。** 贯通 Static、Dynamic、Tasks、History 及 Raw → Facts → Current / History，核验任务、身份和历史连续性。全来源统一启动、停止、取消、排空和归档，具备异常冷启、幂等和资源释放证据。
5. **完整产品业务。** 完成正式导航、任务中心、历史中心、Syslog、Quick Ping、Heartbeat、Timeline、车辆质量指标、覆盖率与异常统计、全时间窗报表和多来源回放导出，以及配置采集、诊断、软件版本和 SSH/Telnet。
6. **正式产品验收。** 验证 Windows、Electron GUI、Portable/NSIS、安装升级卸载、数据保护、真实设备和数据、全站采集、故障恢复、性能及 72 小时和必要的更长长稳。核实 V2 在无 V1 软件、旧库和旧运行时的环境中可独立运行，全部必需验收完成后交付 RC1。

## 2. 原生架构和业务边界

- 正式桌面产品由 Electron Main/Preload、Vue Renderer 和 FastAPI/Python Core 组成。产品架构以 `config/architecture/product_architecture.json` 为准，版本、功能注册和数据根分别以 `src/netconsole/core/version.py`、`src/netconsole/core/feature_registry.py` 和 `src/netconsole/core/paths.py` 为准。
- 新业务必须使用 V2 原生架构、正整数身份和现有 Owner、Scheduler、Task、Raw、Facts、Current、History 契约。不得引入 V1 UUID、旧数据库或第二套运行时。
- Static 管理基础资料和稳定身份。Dynamic 保存当前状态和最近有效观测。Tasks 管理任务、采集会话、父子关系、取消、停止、恢复和归档。History 保存已确认的历史事实及索引。Raw 保存可追溯的原始证据。Facts 保存从 Raw 解析并核验的结构化事实。
- 每项生产功能都要核对实际调用链，按适用范围覆盖 UI、IPC、Router、Service、Owner、统一采集引擎、数据库、查询、回放和导出消费者。不能仅凭页面、接口或测试覆盖认定功能完成。
- 失败、过期、取消或未知结果不得覆盖仍然有效的 Current。解析失败仍须保留 Raw。任务、设备、地址、会话、批次、来源和 generation 必须使用精确身份，禁止按名称或 IP 模糊合并。并发、幂等、重试、恢复和资源释放必须有明确行为。

## 3. 并行研发与集成

- A-F 可以并行研发，每条线路使用独立 Worktree、任务分支、文件范围和测试范围。新任务分支从最新远端 `github/main` 创建，并使用对应的 `codex-A/` 至 `codex-F/` 命名和递增编号。
- 总并发不超过 10 路，包含一路总控、A-F 六路研发和最多三路按需辅助任务。辅助任务按实际容量启用，不抢占有效生产研发，也不为占满并发制造任务。
- 总控统一协调共享文件、DTO、数据库结构和公共契约，并串行写入 `main`。不得无协调地并行修改同一生产文件或核心契约。
- 未提交、未跟踪和活动任务必须保护。分支、Worktree、临时文件、文档和辅助审查属于可并行推进的后台工作，不是生产研发前置门禁。每完成一个分支的成果核验和安全迁移，即处理该分支双端回收；不能因为治理或 CI 等待而停止其他独立任务。
- 每个独立切片完成后，先检查修改归属并运行定向验证，再本地提交、推送任务分支、回读本地与远端 SHA。总控基于最新 `main` 选择性集成，执行合并后消费者回归，提交、推送并回读主线 SHA。禁止强推、重写公共历史或整段合并无关分叉。
- 已完成且确认无独有成果的任务分支和 Worktree 才能回收。先核对独有提交、dirty 文件、未跟踪文件、活动使用和成果去向。禁止使用 `git reset --hard`、`git checkout -- .`、`git clean`、`git stash`、`git push --force` 或强制移除 Worktree。

## 4. 数据、文件与资源

- 正式仓库是 D:/study/NetConsole-Workspace/NetConsole，任务交接仓库是 D:/study/NetConsole-Workspace/NetConsole-DevStatus。固定 A-F Worktree 位于 D:/study/NetConsole-Workspace/worktrees/A 至 /F，禁止跨线路修改工作树。
- V2 开发数据根是 D:/NetConsoleData-dev-v2。V1 开发数据仅作只读参考，未经授权不得覆盖、重建、复制、迁移或清理。
- 源码放在现有 `src/netconsole`、`apps/desktop_electron`、`apps/desktop_renderer`、`tests`、`docs`、`scripts` 或相应规范目录。不得为普通业务创建新的顶层目录，不得依赖 `Path.cwd()` 定位源码或运行数据。
- Production、开发真实数据、Test、Fixture、Candidate、Backup 和 Release 必须分开。遵循 `docs/development/workspace-layout.md`、`docs/development/repository-layout.md` 和项目路径实现。未经授权不得覆盖、重建、复制、迁移或清理真实数据，不得执行真实历史批量导入。
- 测试使用隔离 Fixture、`RuntimeMode.TEST` 和项目规定的任务运行目录。数据库、日志、抓包、凭据、密钥、临时导出和构建制品不得提交。创建临时资源时明确任务归属，完成后只清理能够确认归属且不再需要的内容。
- 新增根目录文件或目录前，先检查仓库布局和 `.gitignore`。适用时运行 `python -m scripts.check_workspace_layout` 或项目质量检查。不要把短期 SHA、临时报告、测试输出和任务计划写入本文件。

## 5. 测试与验收

- 新增根目录文件或目录前检查仓库布局和 .gitignore。适用时运行 python -m scripts.check_workspace_layout，共享契约变更运行 python -m scripts.quality.check_change_impact --paths ...。
- 先执行与修改直接相关的定向测试、类型检查、静态检查和构建检查。重大公共契约、数据库、任务、身份、导出或 Electron 改动按影响范围扩大消费者回归。
- 测试结果必须区分 PASS、FAIL、PARTIAL、BLOCKED、NOT RUN 和 NOT VERIFIED，并说明范围、命令、环境、失败项和未验证范围。不得把历史结果、CI-only 结果、模拟数据或局部测试冒充当前产品验收。
- 必须区分源码实现、自动化测试、真实数据、Electron/Windows、真实设备和长时间稳定性验收。RC1 只有在必要的实际环境和现场验收完成后才能宣称通过。
- 导入、导出和用户文件操作遵循 `docs/export/USER_FILE_INTERACTION.md`，并复用既有动作注册、文件选择、Artifact 和保存协调器。取消选择不得创建任务或成功提示。Renderer 负责呈现、输入和轻量校验，网络、磁盘、解析、批处理和导出不能阻塞 UI。

## 6. 变更、退役与交付

- 修改共享契约前检查 `docs/development/CHANGE_IMPACT_FRAMEWORK.md`，识别调用者、消费者、数据影响和回归范围。优先复用已有 Service、Repository、Parser、Owner、组件和测试，保持最小修改，避免无关重构和重复实现。
- 重要架构和状态变化同步到对应专题文档或任务账本。交付记录应包含实际分支、提交、文件范围、测试、推送和集成状态、数据影响及未验收范围。
- Git 写操作前确认仓库根目录、分支、远端、HEAD、工作树和关联 Worktree。只暂存本任务明确文件，不覆盖其他线路成果，不在冻结的 `main` 上开发。

### V1 隔离与退役

在 `main` 清除全部 V1 旧服务、程序入口、后端、Router、采集引擎、Scheduler、数据库层、UUID 身份、旧页面、发行链、兼容层，以及只服务旧体系的无用脚本、测试和依赖。成熟业务、协议和现场经验可作为 V2 原生实现的依据。`nc-v1` 保持冻结，`nc-v2` 仅作迁移观察分支，V1 原始资产继续只读保全，禁止修改、删除或破坏归档资产。

每项退役切片依次完成以下检查和操作。

1. 核验 `nc-v1` 的冻结源码、版本与提交，以及相关备份清单、校验值和隔离恢复证据，遵循 [V1 数据保全计划](docs/development/V1-Data-Preservation-Plan.md)。
2. 盘点真实调用关系，覆盖入口、调用者、数据库读写、测试、构建和发行消费者。
3. 完成 V2 原生替代并核验其正式入口、完整业务链和相应回归证据。
4. 迁移调用者，解除旧运行时和数据依赖，核实原始数据及历史证据受保护。
5. 按依赖证据精确删除已无调用或数据依赖的旧实现。不能仅凭文件名或 `V1`、`Legacy` 关键词删除代码。
6. 对删除后的来源提交验证 V2 构建、启动、发行制品和受影响的业务回归，记录替代路径与证据位置。

现场 V1 停用、末次采集和末次持久化须核验现场部署回执。退役与保全证据见 [V1 退役路线图](docs/development/V1-Retirement-Roadmap.md)。

## 7. 领域 Skills

按任务加载 `.agents/skills/` 中适用的项目 Skill。用户文件和导出遵循 `netconsole-user-file-interaction-skill` 与 `netconsole-export-report-skill`。AC/FIT-AP、设备管理、Electron、轨旁 AP、无人值守、MR/MESH、数据安全、身份和变更审查使用对应 Skill。AOCI 只辅助源码定位，不能替代研发、验证、提交或发布门禁。
