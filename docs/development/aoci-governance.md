# AOCI 仓库治理、Worktree 隔离与按需使用规范

本文件是 NetConsole 对 AOCI v0.2.0 的使用约定。AOCI 仅属于开发认知与治理基础设施，
不得成为 NetConsole 产品的运行时依赖。索引状态和预算状态必须区分：
`aoci verify` / `aoci check` / Guide 决定治理是否对齐；`budget_status` 决定预算是否超限，
后者不能替代前者，也不能用“加大预算”掩盖使用方式问题。

## 2026-12-18 治理事实

- 治理前：AOCI v0.2.0；Code 条目 3205；受管代码对象 3284；按设计跳过 79；
  `aoci verify`、`aoci check` 通过；`governance_aligned=true`；完整索引
  414,547 tokens 超过 `max_tokens=400000`，`budget_status=exceeded`。
- 用户批准方案 A 后：把 `docs/reports/**` 从 index 改为 observe（文件保留，仅降认知
  覆盖）；退役 390 条 orphan（389 份历史报告 + 已删除的 `SyslogWorkspaceView.vue`），
  并处理同一合并周期内 50 个缺失或陈旧的代码、文档认知候选。
- 治理后：`aoci verify` / `aoci check` 通过，`governance_aligned=true`；Code 条目
  2821，受管代码对象 2833；完整索引约 37.2 万 tokens，`budget_status=warning`
  （低于 400,000 上限，仍高于 300,000 warning 与 200,000 target）。
- 上述数字是日期快照；后续通过 `aoci verify --json`、`aoci check --json`、
  `aoci scope status --json` 重新核对，不要在文档中手工维护或据旧数字修改索引。

## 一、AOCI 实际上不做什么

v0.2.0 的正式资产和 `.aoci/baseline.json` 记录文件路径、大小、SHA-256、
归一化后 SHA-256 和受管范围，**没有 Git HEAD、提交号或分支绑定**。索引根使用
`/<repository>` 中性的目录段坐标，`aoci index relocate --dry-run` 对该索引返回
`unchanged`；`.aoci/config.json` 与 `aoci.txt` 也没有绝对仓库路径。

MCP 服务通过启动参数 `--repo <路径>` 绑定到一个具体仓库根。服务器不会根据
Agent 的会话、当前工作目录或 Git 分支自动切换仓库。一个 Session 记住的旧索引、
另一个 Worktree 的索引，都不能当作当前 Worktree 的源码认知。

AOCI 的增量性来自 Baseline 对文件快照的比较，不是 Git commit 比较。它可以在
克隆/搬移后的 checkout 中读取同一份索引，但必须把这份索引与该 checkout 的
实际文件对齐。

### 经验验证：不要跨 Worktree 复用主工作树 Baseline

2026-12-18 在一个独立治理 Worktree 中仅复制主工作树的正式 AOCI 资产后运行
`aoci verify --json`：`structure_valid=true`，但 `governance_aligned=false`，
出现 `missing=4`、`orphan=10`、`stale=32`、`unbaselined=4`、
`observed_changed=17`、`observed_removed=32`。因此即使文本格式合法，
也不能声称复制到另一个 Worktree 的索引可用。该试验的副本已经清理，
没有把结论写入正式索引。

## 二、Worktree 最小隔离方案

1. **一个 Worktree 一份独立 AOCI 材料。** 每个需要 AOCI 的 Worktree 必须有自己
   工作树中的 `aoci.txt`、`aoci.meta.txt`、`aoci.code.txt`（以及启用的数据库卷）
   和 `.aoci/baseline.json`、`.aoci/config.json`、curation 等正式资产。
   运行时 ledger、drafts、transactions、verify_history、fingerprints 等留在该
   Worktree 的 `.aoci/`，不共享、不提交。
2. **不要指向主工作树。** Worktree 的 Codex 项目配置必须把 AOCI MCP 的
   `--repo` 指向该 Worktree 自己的绝对路径；DSH 会话同理。主工作树的
   `--repo D:/study/NetConsole-Workspace/NetConsole` 不能用于其他分支。
3. **一个 Worktree 一个写入者。** 不要同时让多个 Agent 的 MCP 写同一个 Worktree
   的 `.aoci` 与认知卷；AOCI 的锁和 CAS 保护的是同一仓库的材料，不是跨
   Worktree 的分布式合并。
4. **先验证，再使用。** 签出分支、切换分支、复制索引或合并后，先在该 Worktree
   运行 `aoci verify --json` 与 `aoci check --json`。若 stale/missing 非零，
   在该 Worktree 通过 `aoci_maintain` / `aoci_update_entry` 对齐；不可用主工作树的
   对齐结果替代。
5. **合并不手工拼接。** 两个分支都维护 AOCI 时，按 AOCI 官方排错文档从同一侧
   取 Root、Meta、全部 Volume 与 Baseline，再运行 `aoci_maintain` 重新签发差异；
   不手改 `aoci.code.txt` 或 `.aoci/baseline.json`。
6. **无索引时不连接。** 尚未建立或未对齐 AOCI 的 Worktree，不配置指向主工作树
   的 MCP；可以正常开发源码，但不要声称具备该 Worktree 的完整 AOCI 认知。

当前 `D:/study/NetConsole-Workspace/worktrees/nc-core-collection-performance-20261218`
已按规范创建并复用现有 `codex-A/nc-core-collection-performance-20261218` 分支，
创建时 HEAD 为 `c8c6b7e0`（之后 Codex 已继续使用该 Worktree 推进分支）。该
Worktree 没有主工作树的 AOCI 材料，也没有项目 Codex MCP 配置；从它执行
`codex mcp get aoci` 返回“不存在”，因此不会错误读取主工作树索引。启用它的
AOCI 前需按本节建立并验证该 Worktree 自己的材料。

## 三、容量与按需检索

v0.2.0 的九工具能力边界（已核对工具 schema 和实测返回）：

- `aoci_rules`：返回当前会话规则；实测 4,703 字符 / 8,787 UTF-8 字节。
- `aoci_header`：返回 Root/Meta 身份与字典；实测 1,692 字符 / 2,502 字节。
- `aoci_search`：按关键词和/或标签找 Entry；本次 `task_worktree`、`scope=code`
  返回 4 条，1,705 字符 / 2,307 字节。
- `aoci_get_entries`：按对象引用或目录取条目；三条路径一次为 1,084 字符 /
  1,462 字节。
- `aoci_overview`：`check_only` 约 2,901 字符 / 3,121 字节；普通调用交付所选
  scope 的完整正文，实测完整交付计划为 **1,244,709 字节、60 个 chunk
  （chunk_tokens=7000）**、治理前估计 414,547 tokens。没有“只返回项目精简语义总览”
  的独立模式；`check_only` 只给事实和状态，不是项目总览。
- 没有按函数/类的符号索引、调用图、自动依赖遍历或“加载少量索引后继续”的
  状态化检索。`R:` 和 F/A/S 里的 `code:<path>` 是文件级语义关系，可以读取
  目标 Entry 后人工沿引用走一步，但不是编译器调用链或依赖图。

因此本项目采用的使用路径是：

1. 每个新 Agent Run 先取一次 `aoci_rules`（会话规则）。
2. 用 `aoci_header` 确认版本、字典和服务身份；不调用普通全量 `aoci_overview`。
3. 以任务模块、文件名、稳定关键词或标签调用 `aoci_search`，再以对象引用调用
   `aoci_get_entries`；需要关系时读取 `R:` 指向的目标 Entry，直到证据足够。
4. 修改完成后只做一次收尾：`aoci_maintain` → 按机器批次作者并
   `aoci_update_entry` → `aoci verify` / `aoci check`。

这是 source-bound 的按需工作方式，不宣称已建立 `current_system_cognition_reliable`。
`aoci_overview check_only` 此时的 `state=invalid` / `refresh_status=refresh_ready_for_overview`
不是治理失败；不要把 `budget_status=exceeded/warning`、容量停止或 `check_only` 误报为
`governance_aligned=false`。如果任务确实需要正式完整认知，按 AOCI 当前合同调用
完整 `aoci_overview` 并跟完 cursor；若返回 `capacity_stop`，停止该次完整加载并按
source-bound 继续，不重试、不调小 chunk_tokens。

2026-12-18 已按用户批准的方案 A 把 `docs/reports/**` 从 index 降为 observe；
当前仍处于 warning（约 37.2 万 > warning 300,000），若未来要继续压到 warning/target
以下，应另行评审非代码历史文档范围；必须保留软件代码、配置、测试和运行契约认知，
不删除代码 Entry，也不直接提高 max_tokens 上限。

## 四、AOCI 文件 Git 管理清单

| 类别 | 路径 | Git 规则 |
| --- | --- | --- |
| 正式认知卷 | `aoci.txt`、`aoci.meta.txt`、`aoci.code.txt`（以及启用的 `aoci.database.txt`） | 与源码版本一起管理的正式资产；只在索引与当前 checkout 对齐后提交 |
| AOCI 项目治理 | `.aoci/.gitignore`、`.aoci/config.json`、`.aoci/baseline.json`、`.aoci/curation.json`（存在时）、启用的 database-baseline | 版本化；必须作为同一快照提交，不能只提交卷或只提交 Baseline |
| 运行状态 | `.aoci/drafts/`、`transactions/`、`ledger.jsonl`、`fingerprints.json`、`verify_history/`、`backups/`、`baseline.json.bak`、`governance/` | 本地运行/恢复状态，不提交；由 `.aoci/.gitignore` 默认忽略 |
| AOCI 规则 | `AGENTS.md` 的 `<!-- aoci:begin -->`…`<!-- aoci:end -->` 区块与本文件 | 版本化；不改写托管区块文本，不手改卷 |
| Host 本地配置 | `.codex/config.toml`（及 `.mcp.json` 等） | 机器绑定的绝对路径，使用根 `.gitignore` 忽略，不提交；每个 Worktree 单独生成本地配置 |
| DSH 插件目录 | `D:/study/tools/dsh-aoci-netconsole` | 仓库外的本机接入配置；不属于 NetConsole Git 和发布包 |
| 临时运行物 | AOCI UI 的本地日志/token、临时探针、验证历史 | 不进入仓库、文档、提交和汇报；访问令牌不输出 |

`.aoci/` 在本机实测约 144.8 MB（其中 `transactions` 约 139 MB），绝不能
`git add .aoci` 整目录提交。若只提交正式资产，diff 仍可能因完整卷和 Baseline
较大；AOCI 的合并应以官方恢复流程重新对齐，不手工解冲突。

## 五、打包与 Host 接入边界

- Release 构建使用显式 `BACKEND_ALLOWED_RELEASE_ITEMS`（仅
  `NetConsoleBackend.exe`、`_internal`、`tools`）；`scripts/build` 没有 AOCI
  引用。根文件白名单只是开发布局门禁，不能被当作打包复制清单。AOCI 文件不得
  进入正式安装版或免安装版。
- Codex 通过项目 `.codex/config.toml` 的 `[mcp_servers.aoci]` 绑定 `--repo`。
  该文件是本机路径配置，不提交；新 Worktree 未单独配置前不会继承主工作树的
  索引。
- DSH 的当前 `@local/aoci-netconsole` bundle 是 profile 级静态 MCP 行，参数固定
  指向 `D:/study/NetConsole-Workspace/NetConsole`。因此它只适用于主工作树；
  在 Worktree 会话中不得使用该全局连接，否则会读到另一个 checkout 的认知。
  可按进程用 `--patch` 覆盖该行的 `--repo` 指向目标 Worktree；尚未实现按
  Session 自动选择仓库的 Host 插件。DSH 新会话若走 CLI headless，需要独立的
  API key 或可用的账户 provider；桌面端登录态不会被 headless 自动继承。
- AOCI UI 页面是 loopback-only 的只读页面；旧面板令牌已在历史汇报中出现，
  已执行 `aoci ui --stop` 使面板停止，不再在后续报告中输出任何访问令牌。
