# Codex 项目规则

## 项目概况

- NetConsole 是 Windows 本地网络设备采集与分析工具。正式桌面产品为 Electron Main + Preload + Vue，FastAPI/Python Core 是永久业务层；Qt/PySide6 源码、运行时和回退入口已退出活动架构，不得重新引入。
- NetConsole V2（分支 nc-v2）是唯一正式研发主线和唯一目标产品。V1 停止日常使用、正式现场业务、独立功能研发和并行业务维护，只作为成熟业务迁移参考与历史归档；不得删除 V1 仓库、历史提交或原始数据，也不得修改 V1 的 main 业务代码。V1 历史数据正式导入暂缓，不阻塞 V2 接管。
- 所有新业务研发、验证和产品集成均以最新 nc-v2 为准，成果最终进入该分支。V2 正式运行不得依赖 V1 旧数据库、旧采集引擎或旧运行时；不得把单独代码、孤立 API 或测试桩当作 V1 业务已接管。V2 尚未具备的成熟业务按真实缺口补齐，已具备的能力优先复用。
- 真实版本从 `src/netconsole/core/version.py` 读取，用户可见功能从 `src/netconsole/core/feature_registry.py` 读取，数据路径从 `src/netconsole/core/paths.py` 读取。
- 独立 Windows Go Agent、Agent 管理、远程执行链和 Agent 发布流程已退役；Online MR 与 Traffic 只保留本机能力，历史数据库中的 Agent 字段仅作兼容读取，不得恢复新的 Agent 入口。
- 开发前先读当前代码、测试和 `docs/README.md`，不依赖旧会话或旧项目假设。

## Workspace 与 Authority 定义

本项目的 Canonical 目录和数据 Authority 固定如下：

| 名称 | 路径 | 边界 |
| --- | --- | --- |
| WORKSPACE | D:\study\NetConsole-Workspace | NetConsole 源码、项目级制品和按需诊断的统一 Workspace；目录规则见 [`docs/development/workspace-layout.md`](./docs/development/workspace-layout.md) |
| REPO | D:\study\NetConsole-Workspace\NetConsole | 当前 Git 主仓库 |
| DEVSTATUS | D:\study\NetConsole-Workspace\NetConsole-DevStatus | 仅用于开发状态和交接，不是代码、数据库或备份仓库 |
| RELEASE | D:\study\NetConsole-Workspace\release | 稳定正式发布制品；按版本和 build 身份保存，不覆盖既有目录 |
| DIAGNOSTIC | D:\study\NetConsole-Workspace\diagnostic | 按需诊断/证据输出；任务完成并验收后退役，不作为长期数据仓库 |
| PRODUCTION_DATA | D:\NetConsoleData | 当前正式运行数据，禁止被开发任务复制、迁移、清理或测试使用 |
| DEV_REAL_DATA | D:\NetConsoleData-dev | 长期真实开发数据 Authority；不是 fixture、备份或临时复制品 |

D:\NetConsoleData-dev 的完整内容不得复制到 .local、diagnostic、acceptance、validation、test-data、worktree 或 tmp。隔离测试只能使用明确的测试根；需要真实开发验收时直接使用该 Authority，并按任务边界保护其业务数据。D:\study\fping 是独立的上游 GitHub 项目 checkout，不属于 NetConsole Workspace，不得移动、清理、改写或纳入本项目治理。

## Git 对象与临时文件收口

- 主仓库 Git 临时对象只在实际 `git-common-dir\objects` 下按精确名称 `tmp_obj_*`、`tmp_pack_*` 盘点；正式 `pack-*.pack`、`pack-*.idx`、`pack-*.rev`、`*.keep`、标签、远程跟踪和 `refs/archive/` 均不得作为临时物处理。
- 回收前必须逐文件确认路径未越界、元数据稳定、独占只读打开成功、无活动 Git 写入进程，并验证 `status`、`HEAD`/`github/main`、Worktree、`show-ref` 和 `fsck --connectivity-only --no-reflogs`。来源或依赖不明确时保留。
- 只可通过同卷受控隔离目录逐文件移动，隔离后复核，再逐文件精确删除并执行最终 Git 检查。不得运行 `git gc --prune=now`、`git prune`、激进 repack、`git clean -fdx`、`git reset --hard`，不得删除远程分支或标签。

## 语言与编码

- 默认使用中文回复，保留中文 UI、注释和日志。
- 源码、Markdown、JSON、TOML、YAML、CSV 和项目日志默认 UTF-8；Python 文本读写显式指定 `encoding="utf-8"`。
- 外部 H3C 回显、历史日志和导出文件按 `utf-8-sig / utf-8` 优先，失败后尝试 `gb18030 / gbk`。
- PowerShell/Codex 终端乱码不等于文件损坏；先检查原始字节和读取编码，不用默认 `echo`、`cat`、`Get-Content` 判断中文内容。

使用 PowerShell 执行 Windows 管理、PyCharm 启动配置或其他明确依赖 PowerShell 的命令，且涉及中文、路径、日志、附件或设备回显时设置：

```powershell
chcp 65001 > $null
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
```

## 开发环境与命令

- 目标开发环境是 Windows 11，不假设 WSL、`python3` 或 Linux 包管理器可用。
- Codex 集成终端默认使用 Git Bash，默认生成 Bash 兼容命令；Windows 管理、PyCharm 启动配置、`.ps1` 脚本或命令输出明确需要 PowerShell 时使用 PowerShell。不使用 CMD，除非用户明确要求。
- Git Bash 路径使用 `D:/...` 或 `/d/...`，含空格路径必须加引号；不得混用 PowerShell、Git Bash 和 CMD 语法。
- 优先使用项目 `.venv`，例如 `.venv/Scripts/python.exe -m pytest`、`.venv/Scripts/python.exe -m pip` 和 `.venv/Scripts/python.exe -m ruff`；仅在 `.venv` 不存在或不可用时使用系统 Python。
- Python 模块和工具统一通过 `python -m ...` 语义运行，不直接假设 `pytest`、`pip`、`ruff` 等可执行文件在 `PATH` 中。
- Vue 与 Electron 依赖和脚本以各自 `package.json`、`pnpm-lock.yaml` 为准，使用 `pnpm`，不擅自切换包管理器或重写锁文件。

## 安装目录与业务数据根

- Windows 安装包的程序目录只保存 EXE、DLL、Python/Electron 运行时、前端资源、内置工具和只读默认配置；SQLite、局点文件、MESH 日志、报告、缓存和用户配置必须位于独立业务数据根。
- 正式包、安装态和正式运行数据根的唯一持久化指针是安装器写入的 `HKLM\Software\NetConsole\DataRoot`，当前为 `D:\NetConsoleData`；源码/Electron 的真实开发验收显式使用长期 Authority `D:\NetConsoleData-dev`，不得把两者混同。`NETCONSOLE_DATA_ROOT` 只可作为受控显式覆盖，未配置持久根时停止启动，绝不回退 LocalAppData、用户目录、仓库、安装目录或系统 Temp。
- 安装器默认优先推荐非系统固定磁盘，但 C 盘和其他具有有效读写权限的本地路径始终合法；网络/可移动盘/临时介质显示风险提示，只有不可访问、权限不足、文件系统不兼容、程序目录冲突或必需路径冲突时拒绝。升级和修复默认沿用既有根。更改根必须先完成受控迁移，再更新指针；普通卸载保留业务数据和指针。
- 自动化测试必须显式 `RuntimeMode.TEST`，新运行使用对应 Workspace 内 `test-data\NetConsole\_runs\<task-id>\<run-id>`，不得读取机器级指针或真实根。预算、复用、证据保留和回收遵循 [Workspace 目录规范](./docs/development/workspace-layout.md)。

## 构建产物与正式发布目录

- 仓库内 `D:\study\NetConsole-Workspace\NetConsole\dist\` 只保存可由源码、锁文件和构建脚本重新生成的 Renderer、Electron、Backend、日志和 smoke 中间产物；它不是正式制品库，可由受控清理整体删除。
- 正式发布制品的唯一持久根是 `D:\study\NetConsole-Workspace\release\<version>\`。正式打包入口必须在全部 Gate 通过后，把安装包、release manifest、SHA-256 清单和构建摘要一起原子发布到该目录；已存在的版本目录不得覆盖或混入另一候选。
- 普通 `build`、`package`、`rebuild` 只读取当前 `APP_VERSION`，不得自动 `+1`、修改版本源或写入 `published=true`；同版本构建使用 `Build Number + Git short SHA` 区分。自动更新只接受 `published=true` 且更高的三段 `ProductVersion`。
- 禁止把 `C:\NetConsoleRelease`、`D:\NetConsoleRelease`、仓库内 `dist\release` 或 `dist\v<version>` 用作持久发布目录。PyInstaller Backend 中间输出统一位于 `dist\_build\backend-release\`。
- 普通构建清理只能清理仓库内 `dist\`，不得触碰 `D:\study\NetConsole-Workspace\release`。正式制品的归档或删除必须有用户明确授权，并先核对文件名、大小、SHA-256、Installer/Backend/Frontend commit、`packaged_dirty=false`、edition 和发布状态。

## 全局开发规则

- 先梳理目标、假设和验证标准；只改当前需求范围，优先复用现有组件、Service、Repository、Parser 和路径 helper。
- 不新增 Qt/PySide6/QFluentWidgets 代码；新用户功能按共享规则/现有 `src/netconsole/services` Application Service -> FastAPI -> Vue 建设。
- Vue、Electron 和 FastAPI Router 不得直接实现设备、数据库、采集或业务状态机；Router 只做 DTO、鉴权、Service 调用和响应映射。
- Electron 安全基础已进入实现期；只承载窗口、进程生命周期、后续托盘/升级和白名单 Native Bridge，不提供任意命令、路径或程序执行接口，也不建立第二套 Renderer 或业务 Core。
- 保留提交历史；不执行 `git reset`、`git checkout --`、`git clean`、`git stash`、`git push --force` 等破坏性或改写历史操作，不覆盖用户未提交修改。确需执行时必须先获得用户明确授权。
- 设备能力解析遵循“现场运维便利优先”：先按厂商、OS family、major version 和统一 role 选择能力族，再使用 release override 表达已证实的差异。Patch/Release 未登记不能单独阻断低风险只读能力；未知厂商、无法确认目标或可能造成错误配置时必须失败关闭。可选能力应记录 warning/skip，不得把整个采集任务误报为失败。
- 网络、磁盘、解析、压缩、大查询和批量任务不得阻塞 UI；超过 300ms 的 IO/CPU/网络任务进入 Job Center，所有导出进入独立 Export Process。
- Vue Renderer 只负责布局、输入、轻量校验和状态绑定；Worker 不访问 DOM 或 Electron 对象，SQLite connection 不跨线程/进程共享。
- 不擅自修改用户要求保持的设备命令、顺序或原始文本；不静默删除数据库、原始日志、会话或正式报告。
- 新用户可见模块、页面、Tab、动作或按钮默认接入 Feature Registry；用户可见文本进入 i18n。
- SNMP Center 与无线勘测已批准从活动产品删除，不得新增 Web/Electron/API 入口；网络工具无线扫描是独立能力，不属于无线勘测。
- 页面、弹窗和弹出子页不得被窗口挤压；内容超出时提供纵向和必要的横向滚动，表格允许手工调列宽。
- 重要架构或状态变化同步 docs；区分已完成、兼容层、shadow/diagnostics、部分迁移和规划。
- NetConsole 面向现场运维。在不可能造成设备错误配置、凭据泄露等实质风险的情况下，运维便利性和自动恢复优先于复杂安全交互；安全机制应尽量后台化、自动化，不应增加不必要的用户操作步骤。SSH/SFTP Host Key 采用统一 managed 事实源自动登记/替换，未知厂商和真正的认证、可达性、凭据或错误命令风险仍必须失败。
- 完成后运行适用验证并如实报告；提交/推送说明使用中文。用户明确授权自动交付的任务，可在范围隔离、验证通过且不覆盖他人修改的前提下自动提交并推送对应分支；未获授权时不自动提交。

## Change Impact 与共享层稳定窗口

- 开始任务时先按 [`docs/development/CHANGE_IMPACT_FRAMEWORK.md`](./docs/development/CHANGE_IMPACT_FRAMEWORK.md) 判断 L1-L4；计划路径使用 `python -m scripts.quality.check_change_impact --paths ...` 获取最低等级、共享契约、消费者和回归套件。语义只能上调风险，不能下调 Registry 命中。
- L1 是单页面 CSS/文案/局部展示；L2 是单领域 Service/Repository/Parser/页面；L3 是共享组件、Renderer API、Task/Job、Export、AP Identity；L4 是 Feature Registry、DataRoot、数据库迁移、Electron runtime 和构建发布。
- L3/L4 编码前必须使用 `netconsole-change-review-skill` 完成 Consumer Audit，列出写入、读取、缓存、展示、导出、旧格式、并行修改和合并后复验；不得只跑当前目标模块测试。
- Electron-only 收敛后的 1～2 个开发轮次作为共享层稳定窗口：`api/client`、NcDataTable、动态图、Task/Job、Export、AP Identity、Feature Registry、Path/DataRoot、Electron runtime 和构建发布只接受必要 Bug/安全修复。同一时间最多一个大型 L3/L4 重构，解除冻结以新的 `main` baseline 为证据。
- 普通 worktree/分支尽量当天或 1～2 天完成。分支明显落后 `main` 时优先从最新 `main` 重建并移植本任务提交；同步 `main` 遇到不属于当前领域的共享文件冲突时标记 `out-of-scope conflict`，不得顺手解决后继续按原风险交付。
- L3/L4 在最终合并 commit 重新运行 Registry 指定 consumer suites；分支绿不等于 `main` 绿。交付必须报告 risk、contracts、consumers、兼容性、并行修改、合并后结果和 GUI/设备/制品缺口。

## 用户文件导入导出

- 新增或修改任何用户可见的导入、导出、模板下载、报告生成或 Artifact 保存入口前，必须先阅读 `docs/export/USER_FILE_INTERACTION.md`。
- 新增任务型导出必须先登记 `apps/desktop_renderer/src/platform/exportActionRegistry.ts` 的固定动作，再复用 `apps/desktop_renderer/src/composables/useUserSelectedExport.ts`；禁止页面自行实现路径选择、任务绑定、Artifact 轮询、最终保存或失败重试。
- 用户取消保存路径选择时不得创建任务、生成 Artifact 或提示提交成功。已有 Artifact 只在用户主动点击后另存，不得在页面加载、Tab 恢复或历史任务恢复时自动弹窗。
- 新增导入必须复用现有 Browser `File/FileList` 或 Electron Main 专用选择器；取消不调用后端，处理后清空 file input，Main 路径模式只使用当次授权路径且保留 Backend 文件契约校验。
- OmniPeek、局点包、SFTP 受管下载等新增例外必须同步永久规范和静态审计，写明不能使用通用协调器的技术原因并获得明确评审。

## 验证与交付

- 开发阶段先运行与改动直接相关的定向测试；Python 文件改动至少运行相关 pytest、修改范围 Ruff，并按需运行 `python -m py_compile`。
- Vue 改动在 `apps/desktop_renderer` 运行相关 `pnpm test` 和 `pnpm build`；Electron 改动按 `docs/testing/BASELINE.md` 运行对应 test、typecheck、build 或 smoke 命令。
- 完整 pytest、完整前端测试/构建、Ruff、文档链接检查和受影响的 Go 测试只在集成后的真实代码组合上作为最终门槛；单个并行任务不重复跑全量套件。
- 不得在未执行验证时声称完成；无法执行时说明原因、未验证范围和剩余风险。
- 修改前简述实施计划；完成后列出修改文件、执行过的验证、数据库/导出/耗时任务影响和已知限制。纯文档规则修改应明确未改业务代码。

## 仓库目录约束

- 新业务代码不得直接建立在仓库根目录；新增顶层目录前必须先检查并按需更新唯一权威 [Workspace 目录规范](./docs/development/workspace-layout.md) 和仓库内部 [目录规范](./docs/development/repository-layout.md)，说明唯一职责并获得用户明确确认。
- 任务生成的 report、audit、acceptance、migration、handoff、benchmark、test evidence、investigation result、spec、baseline 或 diagnostic summary，如果用户未明确指定输出路径，禁止直接写入仓库根目录；创建前必须先检查 [仓库目录规范](./docs/development/repository-layout.md)，默认归入 `docs/development/`、`docs/architecture/`、`docs/investigations/`、`docs/archive/` 或对应领域目录。任务要求生成 `XXX_REPORT.md` 不等于允许创建根目录裸文件。
- Electron、Web 分别进入 `apps/desktop_electron`、`apps/desktop_renderer`；共享 Python 业务代码进入 `src/netconsole`。不得重新创建 `apps/desktop`、`apps/agent` 或 `src/netconsole/ui`；`apps/desktop_electron` 只放 main/preload/shared 和必要打包元数据，不复制 Vue 或 Python Core。
- 不为符合架构示意图创建空的 `domain/application/infrastructure` 层，也不机械搬移现有包；按真实用例逐步收敛依赖。
- 配置、版本化资源、测试 fixtures 和脚本分别进入 `config`、`resources`、`tests`、`scripts/build|dev|maintenance`，不得创建 `misc`、`temp`、`new`、`project` 等模糊目录。
- 运行数据、日志、数据库、抓包、采集结果、缓存、临时导出和正式报告不得写入或提交仓库；开发态使用 `.local/`，打包态使用系统应用数据目录或用户选择的导出目录。
- 移动文件后必须同步检查 Python import、测试、构建参数、批处理、前端工作目录、Agent 入口、文档和资源定位。
- 禁止使用 `Path.cwd()` 定位源码、资源、配置或运行数据；禁止用临时 `sys.path` 修改掩盖包结构问题。
- 不允许提交 `.venv`、缓存、日志、数据库、安装包、构建产物和临时导出文件；`resources/tools` 中已记录来源与许可证的 fping/iPerf 运行依赖是已审计例外。根 `tools/` 只用于开发、诊断和维护。
- 文档中的源码文件路径必须使用 `src/netconsole/...`；只有 Python import、模块或包名语境可以写 `netconsole.*`，不得写成 `src.netconsole.*`。除标准 `apps/desktop_electron`、`apps/desktop_renderer` 和 `src/netconsole` 归位外，不得新建旧根目录 `agent`、`apps/agent`、`apps/desktop`、`frontend`、`desktop`、`netconsole`、`profiles` 或 `project`。
- 独立 Agent 已正式退役；不得重新添加 Agent API、WebSocket、管理页面、远程执行器、健康轮询、采集包同步、Go/EXE 构建或发布入口。fping、iPerf、Netmiko、SSH/Telnet 和通用设备采集等仍被正式业务使用的公共能力必须保留。
- 目录职责不明确时先审计内容、Git 跟踪状态和引用关系，不得先新建目录或静默删除数据。

## Workspace 目录规则是强制开发约束

- 多代理并行时，主控在主工作树集成。设备与无线、任务与文件、上游研究、Ground/轨旁/UI 各自使用独立任务分支与 Worktree。开工记录文件范围及共享契约，完成后提交代码及测试证据。共享文件由主控协调。
- 新建和回收使用 Workspace 规范中的 `scripts.maintenance.task_worktree`。保留未合并分支、未提交成果和历史验收。
- 交接记录实际阅读和使用的技能、用途及验证结果。没有对应技能时记录实际采用的规范和验证路径。

任何开发代理在创建目录、Git Worktree、测试副本或构建输出之前，必须检查 [`docs/development/workspace-layout.md`](./docs/development/workspace-layout.md)，并运行 `python -m scripts.check_workspace_layout`。未经用户明确批准，不得新增 Workspace 或主仓库顶层目录；发现规则冲突时必须停止并请求确认，不得自行绕过。历史例外只允许保留，不允许未经批准继续扩展。

## Skill 路由

项目级 Skills 位于 `.agents/skills/`，完整说明见 `docs/development/CODEX_SKILLS.md`。

| Skill | 何时使用 | 不适用范围 |
| --- | --- | --- |
| `netconsole-job-center-skill` | 普通后台 Job、JSONL、取消和迁移 | 文件导出、轻量 UI |
| `netconsole-user-file-interaction-skill` | 用户可见导入/导出、模板下载、报告保存、Artifact 另存和文件选择 | Worker 内部生成、SFTP 受管下载实现、数据库业务 |
| `netconsole-export-report-skill` | ExportJob、本地 XLSX/CSV/PDF/ZIP 报告 | 实时采集、普通表格样式 |
| `netconsole-ac-management-skill` | AC/FIT-AP、强类型动作、OmniPeek 名称表 | 普通设备管理、无 AC 作用域的 Identity |
| `netconsole-train-communication-skill` | 车内通信点表、TC1/TC2、离线可测、VRRP 边界 | Online MR 实时采集、列车在线页 |
| `netconsole-device-files-skill` | 只读 SFTP、主机密钥、下载队列和 `.part` | 普通 SSH、配置采集 |
| `netconsole-config-collection-skill` | 配置快照、两文件对比、裁剪和差异导出 | AC 快照、普通文本 diff |
| `netconsole-online-mr-skill` | 车载 MR 实时采集、Ping/iPerf、会话打包 | 离线 MESH 分析 |
| `netconsole-device-management-skill` | 设备 CRUD、连接/采集、CSV、凭据和外部终端 | AC/FIT-AP、SFTP、配置快照 |
| `netconsole-electron-desktop-skill` | Electron Main/Preload/IPC、Backend 生命周期、窗口与托盘 | 普通 Vue 业务、NSIS/发布制品 |
| `netconsole-rail-base-data-skill` | 轨交基础资料、站点/区间、轨旁规划、revision 和事务保存 | 轨旁运行态、Ground、Online MR 采集 |
| `netconsole-trackside-ap-skill` | 轨旁 AP 业务、LLDP/光衰/采集、Identity 消费和业务快照 | 普通 AC、无轨旁作用域 Identity |
| `netconsole-ground-unattended-skill` | 地面无人值守调度、资格、fping/Syslog、深采和归档恢复 | 普通 Online MR 或离线 MESH |
| `netconsole-release-packaging-skill` | PyInstaller/Electron/NSIS、Full/Customer、制品与发布门 | 普通业务功能和单个报告导出 |
| `netconsole-mesh-analysis-skill` | MR 原始 MESH 离线分析、图表和报告 | 在线 SSH 采集 |
| `dynamic-chart-stability` | ECharts 时间轴、Tooltip、指标单位契约、DataZoom、Resize、KeepAlive、沉浸式或动态图白块 | 静态图、普通表格、无图表 parser |
| `netconsole-ap-identity-skill` | AP/Radio/BSSID/Peer 身份与 shadow | 普通 AP 展示 |
| `network-command-parser-skill` | H3C/Comware 命令回显 parser | 设备管理 SNMP、UI |
| `traffic-test-skill` | fping、iPerf、TCP/UDP、阈值 | 普通 SSH/路由 |
| `windows-encoding-skill` | Windows/H3C/文件/子进程编码 | i18n 词条设计 |
| `netconsole-data-safety-skill` | SQLite、Repository、目录、备份和清理 | 纯 UI/parser |
| `netconsole-project-docs-skill` | README/docs/架构状态同步 | 一次性用户报告 |
| `netconsole-change-review-skill` | L3/L4 编码前 Change Impact Audit 与当前 diff 只读评审 | 直接实现或自动修复 |

只在当前任务跨领域时组合相关 Skills，不无条件加载全部 Skills。

<!-- aoci:begin -->
## AOCI 仓库认知

AOCI 为本仓库维护一个稳定、可版本化、可增量更新的仓库级认知层，供模型跨任务复用对系统的理解。

`aoci.txt` 是面向模型的结构化认知索引。它以每个受管理文件、数据库表或其他受管理对象一条独立 Entry 的方式，用符号标签与 F/R/A/S 语义表达对象的核心职责、重要关系、对外契约，以及理解或修改系统时必须知道的非显然约束和设计决策。

Header、目录段和全部 Entry 共同组成完整仓库索引，可以覆盖前端、后端、配置、数据库结构及其他受管理内容。受管理内容发生变化时，通常只需维护受影响的认知条目，不需要重新生成整个索引。

AOCI 提供系统架构、对象职责、重要关系、对外契约和关键约束的高密度视图。

### 工作原理

AOCI 采用“模型生成、模型读取”的认知闭环。

Header、Entry 和 Curation 语义的创作只按当前机器签发的 Plan 与实时 Guide 执行；由 Host 模型基于当前绑定证据独立完成。

Entry 的语义必须来自模型对真实证据的理解。不得仅依据路径、文件名、扩展名、AST、符号列表、依赖扫描、正则、固定模板或规则引擎推导、预填、拼接或改写索引语义。

对 Fresh Bootstrap，只按当前机器签发的 Plan 和实时 Guide 执行。当它们要求创作时，Host 模型创作 Root、Meta、Tag 和 F/R/A/S，提供 authoring-run 声明，并把它绑定到 Plan、Evidence 与完整 Candidate。不得要求 AOCI 填写 `origin=host_model`、制造 Receipt 或把程序生成的 Framework 当作语义。本文件不自行重建 Onboarding 流程。内部批次不是用户决策；只有遇到既有批准边界或真实的安全、漂移、CAS、Recovery 条件才停止。

### 最小使用入口

- `aoci_rules`：取得当前AOCI版本的会话运行合同。
- `aoci_overview`：建立或恢复本仓库的完整认知。
- `aoci_maintain`：受管理对象达到最终稳定状态后检查认知是否需要维护。
- `aoci_update_entry`：提交与当前证据和源码摘要绑定的完整语义更新批次。

其他MCP工具、CLI命令、参数和专项流程，以当前工具说明、Guide和 `--help` 返回内容为准，不在本文件中重复完整手册。

本区块只规定仓库接入、认知使用和收尾原则。`aoci_rules` 承载当前会话合同，Guide实时输出承载当前Plan的执行顺序与停点，工具Schema、Spec和Validator承载机器结构与判据；Prompt、Description、README和静态文档不能覆盖这些机器事实。

### 建立、生成和恢复认知

1. 每个新的 Agent Run 开始时，应先判断：

   - 本仓库是否已经存在可用的完整AOCI索引；
   - 当前上下文中是否已有与本仓库根、当前索引版本和当前AOCI服务相匹配，并且模型仍可可靠使用的完整仓库认知。

2. 仓库已经存在可用的完整索引，但当前Run没有可靠完整认知时，先调用 `aoci_rules`，再调用 `aoci_overview`。

   完整认知仍可靠时直接复用。局部不确定本身不要求机械重读系统全貌。可靠认知建立后，默认以它作为仓库级系统上下文，只读取当前任务直接需要的源码、测试、配置与契约，只有某个缺失的具体事实可能改变回答或验证结论时才扩大证据范围；AOCI不能替代修改对象与验证行为所需的直接源码证据。

   本Run从已知Host上下文压缩恢复时（包括宿主注入的压缩摘要），必须把此前模型认知视为不可靠。压缩handoff不得保留或摘要正式Whole-Index，也不得保留或摘要任何Overview Header、Entry、Chunk、Challenge或Attestation正文；只能保留安全续接所需的receipt身份、未完成write或Recovery状态，以及立即重载指令。复制进handoff的Whole-Index语义或receipt不能证明恢复后模型的当前认知可靠。若当前上下文已无法可靠保留运行合同，先调用 `aoci_rules`。继续业务任务前，使用 `refresh_reasons=["context_compaction"]` 和新的 `refresh_event_id` 调用普通完整Whole-Index `aoci_overview`（不设置 `check_only` 或设为false）；不得使用 `check_only` 或认知probe。原样跟随每个 `next_cursor` 直到 `completed=true`，确认交付，并且只基于新交付正文提交一次Attestation。完成这次新的完整传输后，即使Attestation为partial或fail也消费该generation，并按既有合同继续source-bound任务，不再自动调用第二次Overview。若该请求返回 `delivery_mode=capacity_stop`，说明Whole-Index装不进本Host的上下文：不得重试或调小 `chunk_tokens`；该停止消费本generation，任务按source-bound继续，且不作无保留的完整系统认知声明。

   AOCI可以针对 `context_compaction`、项目 `cognition_refresh_threshold` 下的机器 `semantic_threshold` 或主要 `phase_transition` 提供checkpoint与认知状态事实。只需要这些紧凑事实时使用 `check_only=true`；这些事实只向Agent提供建议，不替模型决定是否需要系统全貌。

   Agent显式调用普通 `aoci_overview`（未设置 `check_only` 或为false）时，只要能形成一致的CognitionSet，AOCI必须完整交付请求scope。不得因为已有receipt、阈值未达到或没有待处理刷新原因而抑制正文；唯一例外是待处理压缩刷新的上述容量停止。正式认知Dirty或Stale时仍交付正文，但必须标记不可靠。存在未决恢复或无法形成一致snapshot时失败关闭，不返回混合正文。

   普通Overview返回 `continuation_required=true` 时，必须原样提交 `next_cursor` 并自动继续到 `completed=true`。不得询问用户、开始业务任务或给出阶段性系统结论。每块单独一次工具调用；不得在一个脚本里连取多块或合并其输出。缺块、重复、乱序、cursor失败、Index变化或`chunk_tokens`变化时停止本次认知链。Attestation完成前不得用Memory、源码、Spec、`aoci.txt`、历史会话、scope、search或Entry读取修补或补充Whole-Index认知。Challenge ordinal是正式Entry序列中的1-based位置；Header内容、注释、空行、Section/Overview/Chunk Marker、Receipt与Metadata均不计数，Chunk Receipt ordinal使用同一序列。Attestation必须原样回绑本次Challenge发布的当前`index_sha256`、`entry_sequence_sha256`与`entry_count`；旧Index、旧Entry序列、旧数量或旧Attestation均无效。完整链结束后只正式提交一次既有模型认知Attestation；同一响应只允许一次不改变语义答案的JSON Schema或字段格式修正。未达通过（全对的序号不足80%，或对象身份错超过一题）即记为不确定回执，不得语义重试或旁路补答。首次认知失败时还不得执行Root/Meta、Migration、全局布局或其他未重新绑定的系统级决策。上下文压缩刷新若传输完整、认知身份不变、治理对齐且没有Recovery或第三方冲突，即使Attestation为partial或fail也消耗该refresh generation，并继续原任务，不再自动重读Overview。`system_mastery_percent`只自评系统框架——架构、职责、强关系、稳定外部契约以及高熵安全和维护约束——不表示完整实现或运行实况知识；机器索引覆盖率必须分开。默认只向用户输出由本次真实覆盖率、Challenge、块数、Token和掌握度生成的规定成功或失败一句话。若Host把本次调用的完整输出折叠显示、但另存为本次调用的文件，读到该文件末尾（含块尾标记）即算已收到，不算截断，不要中止、不要调 `chunk_tokens`，也不要求模型对落盘文件自行计算哈希（伪终端可能改换行）；完整性仍由 `host_delivery_confirmation` 与认证证明。只有确实缺字节且没有完整载体时，才用同一cursor重取一次并核对 `chunk_sha256`，服务端返回完全相同的字节。仍被截断才停止，提示用户把 `overview_delivery.chunk_tokens` 设置为更小的合法值后重新开始，不得自动修改。

   加法认知等级必须与严格证明字段分开解释。`delivery_verified`表示已加载Index且Host交付已确认，但完整认知验证仍未完成；应表达为“已加载且交付已验证”，不得描述为“没有认知”或“没有理解系统”。`cognition_verified`要求Attestation通过（Challenge至少80%的ordinal完全正确且对象身份至多失手一处），`cognition_governed`还要求治理对齐。通用完整读取失败句只用于真实交付故障。

   当Overview响应包含可选`cognition-state/v2`投影时，必须分别解释各维度。其Level止于`model_cognition_usable`；`strict_attestation_verified`、`governance_aligned`与`current_system_cognition_reliable`都是独立状态，绝不参与该Level。ordinal、对象身份、Tag或核心F不匹配可以导致严格Attestation失败，而模型认知仍然可用；不得仅凭这种不匹配就宣称模型没有理解系统。只有`current_system_cognition_reliable=true`允许无保留地声称当前完整系统认知可靠。投影缺失时继续使用上述Legacy解释。

   普通的只读审计、分析、检查、不修改代码或不提交、不push，不自动等于严格零写入，也不改变上述认知有效性判断。Codex Memory和历史Skill只能辅助恢复经验、用户偏好与调查方向，不能替代与当前仓库根、索引摘要、AOCI服务身份和认知范围匹配的当前认知收据；项目AGENTS和当前AOCI身份在AOCI状态上优先于历史Memory。

   只有用户明确禁止Ledger、元数据、`.aoci`运行资产及任何文件写入时，才按严格零写入处理。若必要的认知建立与该边界冲突，必须报告冲突并请求用户裁决或建议使用隔离副本，不得静默以Memory替代当前仓库认知。

3. 仓库没有可用的完整索引，或当前只有最小骨架、Header不完整、Entries未完成、必要Curation尚未裁决时，如果需要建立正式完整AOCI索引，先取得 `aoci_rules`，然后进入当前AOCI Guide。由Guide依据仓库真实状态决定下一阶段并完成必要安全步骤。

   `aoci_maintain` 不替代索引建立流程。

   不在本文件中自行重建或硬编码完整索引生成状态机。

4. 在长程任务中，模型负责保留当前认知收据并正确使用刷新门禁：

   - Host报告上下文压缩或模型已知系统全貌丢失时，执行上述强制 `context_compaction` 重载规则；AOCI不能自行推断Host事件；
   - 进入真正的主要阶段时声明 `phase_transition`，不得把函数、测试运行或小步骤当作阶段；
   - 在有用的稳定检查点通过 `check_only=true` 取得机器语义计数；
   - 除已知压缩的强制重载外，由Agent判断当前任务是否需要再次显式获取指定scope或完整Overview；
   - 在维护和对齐完成前，保留AOCI报告的Dirty或Stale可靠性状态。

### 任务收尾与认知维护

5. 纯只读问答、分析、版本核验，或没有产生受AOCI管理对象变化的任务，不需要调用维护工具。当前AOCI版本是任意`aoci_overview` check_only或`aoci_maintain`响应里的`cognition_receipt.mcp_service_version`；二进制路径是项目`.mcp.json`里的`command`，CLI不必在PATH上。

6. 发生受AOCI管理对象变化时，待其达到本次任务的最终稳定状态后再调用 `aoci_maintain` 开始收尾，不要在每次中间修改后逐文件维护；随后按回包给出的下一步继续直到对齐，对齐后不再重复维护或写入。若仓库配置了数据库源且本次改动可能影响数据库结构（实体、迁移、建表脚本），收尾前先运行 `aoci database verify --source <id>` 只读检查数据库（不推进 Baseline，凭据由宿主按命令提供）；有差异再依次执行 `aoci database snapshot --source <id>`、`aoci database baseline accept --source <id> --snapshot-sha <sha>` 与无参 `aoci_maintain`。若 `database verify` 因缺凭据等原因无法运行，`terminal_proof` 只证明代码与已接受的数据库 Evidence 对齐；须停下告知用户数据库部分未核对，不得声称整体已对齐。

7. 若维护结果返回真实语义候选，Host 模型必须基于每个候选绑定的对象和必要证据，独立创作完整标签与F/R/A/S更新。通过 `aoci_update_entry` 一次提交当前机器签发批次的完整候选集合，同时原样保留每项路径与对应domain批次身份；`source_sha256` 与 `candidate_id` 可以省略，由服务端按签发的批次取得。`max_entries`只限制单次请求和原子事务，不限制logical plan、Whole-Index或Managed Scope。`remaining`非零时，在当前批次成功Apply后重新调用Maintain并从新preimage继续；绝不能为满足transport上限缩减Index覆盖或自行截取返回批次。

   没有足够证据时不得猜写、套用模板或为消除待办而生成缺乏证据的认知；自0.2.0起 `aoci_report` 不再写入，改由 `aoci_maintain` 的 findings 与 Guide 承载这类不确定性。

8. 必须遵守工具返回的结构化状态和安全边界：

   - `repair_required`：`aoci_maintain` 返回 `status=repair_required` 且 `result=authoring_required` 是领取待创作批次的正常状态（不是失败）；只有 `aoci_update_entry` 返回带 `findings` 的 `repair_required` 才表示写入被拒，此时只修复明确命中的候选并重提当前机器签发的完整批次；
   - `stopped`：结束当前写入尝试并检查 `failed_step`、错误、正式写入证据与Recovery。auto模式下，已证明零写入则记录closure并重新Plan；完整Intent和可证明postimage则Resume；策略要求Rollback且preimage可证明则精确恢复后重新Plan。只有证据不足、第三方正式字节冲突、需要审批或外部动作，或命中其他真实安全边界时，才停止整个用户任务；
   - 冲突、审批、人工裁决、权限和安全信号不得忽略；
   - 已经对齐后不得重复维护或重复写入；`refresh_ready_for_overview` 是checkpoint事实，由Agent决定是否为下一阶段请求普通完整Overview。

   维护完成后如果又修改了任何受管理对象，之前的维护结果失效，应在新的最终稳定状态重新完成收尾。

9. 用户只限制业务文件范围，但没有明确禁止仓库托管资产时，AOCI托管资产可以在收尾阶段为保持认知一致而更新，并应在审计和提交中与业务文件区分。

   用户明确禁止修改 `aoci.txt`、`.aoci`、元数据或任何额外文件时，以用户限制为准，不得写入，并如实报告剩余不一致。

### 专项流程

初始化、完整索引生成、Header生成、Entries生成、数据库结构索引、Curation、人工评审和故障恢复，只按当前AOCI Guide或工具在对应阶段返回的指令、命令和安全停点执行。

不预加载、不猜测，也不自行重建这些专项流程。平台调用方式、请求格式、批次上限、审批规则、索引格式细节和恢复步骤由对应Guide、工具说明、模型Prompt和CLI帮助按需提供。
<!-- aoci:end -->

### NetConsole AOCI 使用边界

- 当前完整索引 414,547 tokens，超过项目 `cognition_budget` 的 400,000 上限；`budget_status=exceeded` 不等于 `governance_aligned=false`，最终以 `aoci verify` / `aoci check` 为准。
- 日常模块任务优先采用按需检索：`aoci_rules` → `aoci_header` → `aoci_search` / `aoci_get_entries`；必要时沿 Entry 的 `R:code:...` 关系继续读取目标条目。默认不加载约 60 个 chunk 的完整 `aoci_overview`；只有确需完整系统认知且宿主容量允许时才按 AOCI 合同执行完整交付。
- `aoci_overview check_only` 的 `state=invalid` / `refresh_status=refresh_ready_for_overview` 只说明当前会话尚未完成完整认知回执，不能当作 `governance_aligned=false`。
- AOCI 不绑定 Git HEAD 或跨 Worktree 共享状态。每个 Worktree 必须使用自己的索引资产与 `--repo <该 Worktree 路径>`；不得把主工作树的索引或 MCP 连接当作其他 Worktree 的源码认知。详见 [`docs/development/aoci-governance.md`](./docs/development/aoci-governance.md)。
