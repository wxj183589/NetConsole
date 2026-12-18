from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from scripts.maintenance.task_worktree import manage


def _write(path: Path, text: str = "fixture\n") -> None:
    path.write_text(text, encoding="utf-8")


def _make_repo(tmp_path: Path) -> tuple[Path, Path]:
    workspace = tmp_path / "NetConsole-Workspace"
    repo = workspace / "NetConsole"
    repo.mkdir(parents=True)
    subprocess.run(("git", "init", "-q", "-b", "main", str(repo)), check=True)
    subprocess.run(("git", "-C", str(repo), "config", "user.name", "Test"), check=True)
    subprocess.run(
        ("git", "-C", str(repo), "config", "user.email", "test@example.com"), check=True
    )
    _write(repo / "AGENTS.md")
    subprocess.run(("git", "-C", str(repo), "add", "AGENTS.md"), check=True)
    subprocess.run(
        ("git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-qm", "fixture"),
        check=True,
    )
    return workspace, repo


def _args(repo: Path, **overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "operation": "create",
        "task": "demo-task",
        "base": "main",
        "owner": "test",
        "scope": ["src"],
        "repo_root": repo,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_worktree_create_is_not_blocked_by_unrelated_historical_layout_findings(
    tmp_path: Path,
) -> None:
    workspace, repo = _make_repo(tmp_path)
    # These are deliberately legacy violations outside the new target. The full
    # workspace checker still reports them; the target-scoped creation preflight
    # must not turn them into a blocker for a compliant worktree location.
    (repo / "historical-repo-directory").mkdir()
    (workspace / "historical-workspace-directory").mkdir()

    manage(repo, _args(repo))

    tree = workspace / "worktrees" / "demo-task"
    record = workspace / "reports" / "maintenance" / "worktree-demo-task.json"
    assert (tree / "AGENTS.md").is_file()
    state = json.loads(record.read_text(encoding="utf-8"))
    assert state["status"] == "ACTIVE"
    assert state["branch_mode"] == "created"
    assert state["worktree"] == str(tree)


def test_worktree_create_reuses_existing_branch_only_at_requested_base(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    subprocess.run(
        ("git", "-C", str(repo), "branch", "codex-A/demo-task", "main"), check=True
    )

    manage(repo, _args(repo))

    tree = workspace / "worktrees" / "demo-task"
    record = workspace / "reports" / "maintenance" / "worktree-demo-task.json"
    assert tree.is_dir()
    assert json.loads(record.read_text(encoding="utf-8"))["branch_mode"] == "reused"
