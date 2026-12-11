# NetConsole 本地分支合并与 Worktree 回收报告

更新时间：2026-12-11
仓库：`D:\study\NetConsole-Workspace\NetConsole`

## 1. 分支合并记录

合并前本地 `main`：`be137b9de6e526e7f9fd50900587cb8940d4dde5`

| 分支 | 原始 HEAD | 合并结果 | Merge Commit | 是否进入 main |
| --- | --- | --- | --- | --- |
| `codex-A/phase4-closeout-20261211` | `c8558e55a04373b4190a36f91035f438c0e3ea43` | 普通 `--no-ff` 合并；Task DB 报告冲突已按 Phase6.1 最终版本解决 | `18b4380a886edc8112e077e585488943e4658a4f` | YES |
| `codex-A/phase6-1-pr139-main-sync` | `b3cd6cb49ac3cb3ff5860efa7fa7f84b9d7114a8` | 普通 `--no-ff` 合并，无源码冲突 | `8673504f` | YES |
| `codex-A/task-db-audit-20261210` | `1cfc8ca0d97c8c31652df6b7da6ffa4d37297e5d` | 普通 `--no-ff` 合并，无冲突 | `a307b451` | YES |

三个原始 HEAD 均通过：

```text
git merge-base --is-ancestor <original-head> main -> 0
```

合并顺序为：Phase6.1 PR139 → Task DB → Phase4/Phase6 文档。三个分支共同以合并前 main 为 merge-base，未重复应用已进入 main 的提交。

## 2. 最终 main

- 合并结果 HEAD：`18b4380a886edc8112e077e585488943e4658a4f`
- 相对合并前 main 的变更：21 个文件，`2220 insertions(+), 46 deletions(-)`。
- #139 AP 自动归属代码、805/67 审计报告和测试均保留。
- Task DB 查询/索引代码、审计报告、隔离验证测试和最终维护报告均保留。
- Phase4、Phase5、Phase6/6.1 文档和维护基线均保留。
- `git diff --check`：PASS。

## 3. 定向测试

- `.venv\Scripts\python.exe -m pytest tests/test_auto_ap_organization.py tests/test_task_storage_optimization.py -q`：`21 passed in 3.60s`。
- `.venv\Scripts\python.exe -m pytest tests/test_project_docs_layout.py tests/quality/test_directory_readmes.py -q`：`21 passed, 1 failed`。
- 唯一失败是 `docs/research/nc-storage-startup-audit/02_DATABASE_SCHEMA_AND_INDEX_AUDIT.md` 被既有文档治理测试识别为 transient filename。该路径在合并前已作为未跟踪 `docs/research/` 存在，本次未修改、未删除、未纳入合并。
- 未重复执行 6347 项 Python 全量回归或 Renderer 全量回归。

## 4. Worktree 回收记录

| Worktree | 实际路径 | 回收状态 |
| --- | --- | --- |
| Phase4 closeout | `D:\study\NetConsole-Workspace\worktrees\phase4-closeout-20261211` | PASS；普通 `git worktree remove` |
| Phase6.1 PR139 | `D:\study\NetConsole-Workspace\worktrees\phase4-pr139` | PASS；普通 `git worktree remove` |
| Task DB | `D:\study\NetConsole-Workspace\worktrees\phase4-pr140` | PARTIAL；普通 `git worktree remove` 已移除 Git 注册和文件，磁盘仅残留空目录层级；未执行绕过策略的目录删除 |

以上三个 Worktree 在回收前均无已跟踪修改、无未跟踪文件，且不是当前 main Worktree。其他 detached Worktree `20261208-恢复-integration-1-5-21` 保留，未触碰。

回收后 `git worktree list --porcelain` 已不再列出三个目标 Worktree。Task DB 路径仍存在但递归文件数为 0，仅有 `apps\desktop_renderer` 空目录及其父目录；尝试删除空目录的命令被当前执行策略拒绝，因此未绕过策略，也未触碰其他目录。

## 5. 分支回收记录

- `codex-A/phase6-1-pr139-main-sync`：已由普通 `git branch -d` 删除。
- `codex-A/task-db-audit-20261210`：已由普通 `git branch -d` 删除。
- `codex-A/phase4-closeout-20261211`：保留。普通 `git branch -d` 拒绝删除，因为其上游 `github/main` 尚未包含该提交；但该分支原始 HEAD 已确认是本地 main 的祖先。按安全要求未使用 `-D`，也未删除远端分支。

## 6. 最终安全检查

```ini
LOCAL_MAIN_MERGE=PASS
PHASE4_COMMITS_INCLUDED=YES
PHASE6_1_COMMITS_INCLUDED=YES
TASK_DB_COMMITS_INCLUDED=YES
MERGE_CONFLICTS=1_RESOLVED
LOCAL_BRANCH_CLEANUP=PARTIAL
WORKTREE_CLEANUP=PARTIAL
REMOTE_MAIN_PUSHED=0
REMOTE_BRANCH_DELETED=0
GITHUB_PR_MERGED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
UNCOMMITTED_DATA_LOST=0
UNRELATED_WORKTREES_MODIFIED=0
```

本次没有执行 GitHub PR 合并、main 推送、远端分支删除、Force Push、数据库/WAL/SHM 操作或生产数据操作。PR #139/#140 的 GitHub 合并仍由用户单独决定。
