# NetConsole Workspace 目录规范

本文件是 NetConsole Workspace 的唯一项目级目录权威规则。`AGENTS.md`、`D:\study\AGENTS.md` 和 `D:\study\DEVELOPMENT_STORAGE_POLICY.md` 只引用并执行本文件，不复制另一套完整规则。规则适用于开发、测试、分析、构建、发布以及 Codex Worktree。

## 1. 固定根目录和允许的顶层目录

Workspace 固定为：

```text
D:\study\NetConsole-Workspace
```

允许的顶层目录只有：

```text
NetConsole
NetConsole-DevStatus
worktrees
test-data
outputs
diagnostic
release
reports
temp
archives
branch-archives
backups
```

已有历史例外允许保持原状，但不得作为新目录模板：

```text
.idea
field-validation-recovery-20260920-full
field-validation-recovery-20260920-full-fixed
```

例外是保留登记，不是新建许可。其他既有目录不自动删除；必须先核验用途、依赖、Git 状态和保留批准结果，再登记为明确例外。

`backups` 保存已核验的历史恢复资料，不作为临时输出目录。现有独立项目 `NetConsole-Next` 保留在 Workspace 顶层；检查器仅在其为真实 Git 仓库、仓库根恰好是该目录且本地 `origin` 为 `https://github.com/wxj183589/NetConsole-Next.git` 时识别该登记项目。此登记不允许新增同名副本或其他平级仓库。

`branch-archives` 是已登记的 Git 分支/Stash 恢复归档容器，只保存明确任务的可恢复 bundle、manifest 和校验信息，不作为普通临时目录或测试数据目录。

未经用户明确批准，不得新增 Workspace 顶层目录，也不得创建 `NetConsole-copy`、`NetConsole-new`、`NetConsole-test`、`NetConsole-backup`、`package-worktrees`、`devstatus-worktrees`、`new-release`、`test-data-copy` 或同类副本目录。

## 2. Git Worktree

新工作树按用途归类，不再直接堆在 Workspace 或 `D:\study` 根：

```text
worktrees/development/<task>
worktrees/verification/<task>
worktrees/build/<task>
```

优先复用同任务、同负责人、同文件范围且干净的固定工作树。先独立核对 GitHub `nc-v2` 完整 SHA；新任务使用 detached 工作树，不建立永久分支，不重置已有成果。创建入口核对 Git 注册及祖先目录重解析点，在操作前独占登记，发现已有不匹配工作树、未跟踪内容或错误就保留并停止；不以重复创建替代恢复。历史位置可保留待核验，不作为创建模板；全量布局检查仍单独运行。

```powershell
python -m scripts.maintenance.task_worktree create <task> --category verification --base <verified-nc-v2-full-sha> --owner <agent> --scope <path>
```

恢复时重读 GitHub `nc-v2`、任务登记和实际进程/租约。任务结束立即释放该任务租约、登记证据及交付 SHA，核对真正的 Git common dir、任务所有权和最新正式主线祖先关系，检查 staged、unstaged、untracked、ignored、独有提交、实际进程/租约、测试证据及真实数据。确认全空闲且可再生，才执行原生 `git worktree remove`（不加 `--force`）。迁移仍在用的工作树先停稳该任务、核对新旧归属和 Git 支持性，再用 `git worktree move` 并复验依赖和运行配置。无法核实活动占用或需要触及未授权的 Git 目录时保留。临时中转仅在已回读并核验可恢复后回收；不得整体归档所有残留或按名称删除。回收需要保留源 SHA、去向、原因及实际空间变化。已有历史兼容入口不能作为 ROG 自动回收依据。

旧版 `D:\NetConsoleData-dev` 与 V2 `D:\NetConsoleData-dev-v2` 都是长期业务根，严禁自动化、合成、一次性数据库、故障注入、临时验证、中转或清理触及。V2 正常 Electron 开发运行只有在持久 V2 启动契约通过后才按进程配置选新根，不硬编码安装默认路径。

Electron 测试 Profile 使用隔离运行根。截图和性能证据放在测试报告目录或相应隔离运行根，记录任务、提交和运行 ID。原始归档及迁移保全使用 Workspace 的 `archives/<task-id>`，保留原路径及校验清单。

## 3. 测试数据、构建和报告

| 用途 | 规范路径 |
| --- | --- |
| 共享样本 | `test-data\fixtures\`、`test-data\mesh\`、`test-data\device\`、`test-data\integration\` |
| 自动化测试隔离运行根 | `test-data\NetConsole\_runs\<task-id>\<run-id>\`。主仓库及三类 `worktrees\<category>\<task-id>` 中的受管理 Git worktree 共用此 Workspace 容器，CI 使用检出目录旁的隔离容器 |
| 历史测试证据 | `test-data\historical\` 及既有旧式运行目录，按原位置保留 |
| 仓库内可再生构建输出 | `NetConsole\dist\`；Renderer、Electron、PyInstaller、日志和 smoke 构建链的普通输出固定在这里 |
| Workspace 级构建或测试输出 | `outputs\<task-id>\` |
| 传输与下载缓存 | `temp\transfer\<task-id>\` 或 `temp\downloads\<task-id>\` |
| 正式发布制品 | `release\<version>\` |
| Workspace 级临时构建/暂存 | `temp\build\<task-id>\`；仅用于仓库外 staging 或明确任务隔离，不复制仓库 `dist\` 的普通输出 |
| 安装器验收临时目录 | `temp\installer-test\<task-id>\` |
| 临时分析 | `temp\analysis\<task-id>\` |
| 构建日志 | `reports\build\<task-id>\` |
| 诊断报告 | `reports\diagnostic\<task-id>\` |
| 测试报告 | `reports\tests\<task-id>\` |
| 维护报告 | `reports\maintenance\<task-id>\` |

### NetConsole 测试数据与空间预算

| 容器 | 用途 |
| --- | --- |
| `test-data\NetConsole\fixtures` | 有明确来源、版本和校验值的只读可复用最小样本 |
| `test-data\NetConsole\_active\<task-id>\<run-id>` | 当前任务独占的尝试和暂存 |
| `test-data\NetConsole\_runs\<task-id>\<run-id>` | 可识别独立运行的中间数据 |
| `test-data\NetConsole\_evidence\<task-id>\<run-id>` | 运行结果、清单、保留原因和回收统计 |
| `test-data\NetConsole\_archive\<task-id>\<run-id>` | 经确认需保留的历史运行证据 |

同一任务沿用稳定 task ID，每次独立运行用唯一 run ID。写入前复用已经校验的 fixture 和仍有效的任务候选。SQLite、WAL、可写 fixture 和测试产物均禁止使用可写硬链接。运行入口须在写入前核对目标卷与路径归属，并估算候选、WAL、临时文件及已有保留产物的峰值占用。单个完整候选最多 25 GB，临时数据最多 10 GB，合计最多 35 GB。目标卷剩余不足 80 GB 或容量的 15% 时禁止大型全量创建与演练，可继续运行小型查询和单测。预计超限时，按数据库或阶段分段执行并核对每段预算。

每类运行保留最近两次成功与最近两次失败或部分成功记录，另保留发布候选和最终证据。已保留运行满七天且可复现、来源确认为本任务、无活动引用和唯一证据时，才能进入回收复核。回收前输出逐文件清单，回收后记录文件与字节统计。历史目录、其他 Agent 产物、正式数据和用途不明的内容只进入盘点。pytest 当轮独占、可复现的临时目录在运行结束后清点并清理，结果和统计写入对应的 `_evidence`。

#### 各任务的创建与收尾记录

开始开发、解析、迁移、布点、Electron 验收或发布前，检查已有 SQLite 基线、Golden 原文和验收环境。在任务记录写明实际复用了什么。确需新增隔离数据时，先登记无法复用的原因、来源、预计峰值、保留期限、清理入口。单元测试优先用 Mock 或内存库，集成测试在事务或显式复原后共享隔离库，性能样本按需生成。两档 Electron 分辨率串行复用同一环境。

收尾按扫描、分类、预检、执行、复核进行。扫描记录路径、时间、大小、SHA-256 和任务归属。分别登记长期保留、可复用、可清理、待确认。先关闭任务启动的进程、Electron 和 SQLite 连接，再检查句柄、重解析点、WAL 状态、活动引用和独立回滚职责。数据库、附件和 ZIP 的散列以及 ZIP 成员证据只用于判重。运行中的 WAL/SHM 随所属数据库保护。逐项删除已验收、失效、可再生且属于本任务的临时文件。失败时保留最小复现输入与错误记录，部分完成时保留重做未完成步骤所需的输入。

复核正式库完整性、Golden 原文和基线可读性、验收报告及截图、Git 删除清单和实际释放空间。保留发布制品、正式备份、未确认归属的文件和唯一原始证据。AP 正式区间任务在对账、双分辨率验收和最小回归样本保存后，按同一流程核查当轮及历史产物。

| 每项交付须记录 | 计量口径 |
| --- | --- |
| 新增测试数据、是否复用 | 新建数据的 GB 数、复用的环境或样本 |
| 新建临时数据库 | 数量及字节，内存库与磁盘库分别记录 |
| 清理临时目录、重复文件 | 成功删除的数量，另列保留原因 |
| 实际释放空间 | 已删除文件分配字节与卷可用量变化分别记录，注明并行写入 |
| 长期保留数据 | 本任务留下的证据容量、位置和用途 |
| 正式数据、正式备份修改 | 分别列出数量、范围及收据 |

GB 按十进制换算，GiB 按二进制换算。历史记录缺乏实测时写明未计量，并注明能核验的部分。

已有 `temp\git-pack-quarantine\` 属于历史维护隔离容器，保持现状；新临时任务不得以此作为普通输出目录。

每个临时任务必须带任务 ID、归属、创建时间和用途，并在结束后检查可回收性。未确认安全的内容保留。不得复制完整真实数据根，不得用硬链接共享可写 SQLite，不得通过通配符清空 `temp` 或 `worktrees`。正式安装包、历史恢复资料和真实测试记录不因目录日期或名称自动删除。

## 4. 主仓库顶层

主仓库固定为 `NetConsole`。源码、测试、文档和脚本进入现有 `apps/`、`src/`、`tests/`、`docs/`、`scripts/` 等职责目录；仓库内部详细职责继续见 [`repository-layout.md`](./repository-layout.md)。未经用户明确确认，不得新增主仓库顶层目录，也不得创建 `new_app/`、`test_new/`、`backup_src/`、`temp_code/`、`old_version/` 或 `new_framework/` 等模糊目录。

`.aoci/` 是 AOCI 正式接入后用于仓库认知和治理的开发基础设施目录，已作为仓库顶层受批准目录登记；其正式资产只有 `.aoci/.gitignore` 白名单中的文件可纳入 Git，其余运行时状态不提交。`aoci.txt`、`aoci.meta.txt`、`aoci.code.txt` 以及实际启用的数据库卷 `aoci.database.txt` 属于根目录正式认知文件，已进入仓库根文件白名单。AOCI 目录与文件仅用于开发认知和治理，不属于 NetConsole 产品运行依赖，不得进入正式安装版或免安装版。

## 5. 链接和正式数据边界

目录检查器不解析 Junction、Symlink 或其他 Reparse Point；遇到链接只报告并跳过。任何指向 Workspace 外部、正式运行环境或用途不明的链接都必须人工确认，禁止跟随。

`D:\NetConsoleData` 及其所有别名永远不属于 Workspace 治理范围。本规则、检查脚本和普通开发任务不得访问、扫描、统计、读取或修改该目录，也不得修改正式数据根配置。真实开发 Authority `D:\NetConsoleData-dev` 同样不是测试副本，不能整体复制到 Worktree、test-data、diagnostic 或 temp。

## 6. 自动检查

只读检查入口：

```powershell
python -m scripts.check_workspace_layout
```

脚本检查 Workspace 顶层目录、主仓库顶层目录、Git Worktree 位置、重复仓库入口、Git Common Directory 边界、标准容器边界上的 Reparse Point，以及常见非标准输出目录。违规返回非零状态，并显示路径、规则、期望位置和建议动作；脚本不删除、不移动、不修改权限，也不解析链接目标。

Local Quality Gate 的 FAST/FULL 路径和 `engineering-hardening` CI 会执行仓库内检查。CI checkout 没有本机 D 盘 Workspace 时只执行仓库范围检查；本机在标准路径运行时执行 Workspace + 仓库检查。该机制不能从操作系统层面阻止未接入的程序创建目录，也不引入后台常驻监控服务或 Windows ACL。

已登记并不等于位置合规：从目标 Worktree 自身触发检查时，仍核验该 Worktree 的容器位置；固定主仓库不受工作树容器位置规则约束。正式构建脚本与全部 Workspace 治理是不同检查对象，制品构建成功或 `--repo-only` 的诊断结果不能替代本机 FAST/FULL 所要求的全量布局审计，发现仍须独立记录并按归属处理。

任何开发代理在创建目录、工作树、测试副本或构建输出之前，必须检查本文件。发现规则冲突时停止操作并请求确认，不得自行绕过。
