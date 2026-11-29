"""Create and retire a registered task checkout without forcing Git operations."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from scripts.check_workspace_layout import (
    ROOT,
    _git_worktrees,
    _is_reparse_point,
    run_checks,
)


def git(directory: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(directory), *args),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Git command failed")
    return result.stdout.strip()


def manage(repo: Path, options: argparse.Namespace) -> None:
    workspace = repo.parent
    for path in (workspace, repo, repo / ".git"):
        if _is_reparse_point(path):
            raise RuntimeError(f"Reparse point: {path}")
    if (
        workspace.name.casefold() != "netconsole-workspace"
        or repo.name.casefold() != "netconsole"
        or not (repo / ".git").is_dir()
        or Path(git(repo, "rev-parse", "--show-toplevel")) != repo
    ):
        raise RuntimeError("Run from the canonical NetConsole checkout")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", options.task):
        raise RuntimeError("Invalid task ID")
    tree = workspace / "worktrees" / options.task
    reports = workspace / "reports" / "maintenance"
    record = reports / f"worktree-{options.task}.json"
    for path in (tree.parent, tree, reports.parent, reports, record):
        if _is_reparse_point(path):
            raise RuntimeError(f"Reparse point: {path}")
    branch = f"codex-A/{options.task}"
    if options.operation == "create":
        violations = run_checks(repo, workspace)
        if violations:
            raise RuntimeError(f"Workspace layout violation: {violations[0].path}")
        if record.exists() or tree.exists():
            raise RuntimeError("Task ID already has a directory or record")
        base = git(repo, "rev-parse", "--verify", "--end-of-options", f"{options.base}^{{commit}}")
        reports.mkdir(parents=True, exist_ok=True)
        with record.open("x", encoding="utf-8") as handle:
            json.dump({
                "task": options.task, "owner": options.owner, "branch": branch,
                "worktree": str(tree), "base": base, "scope": options.scope,
                "status": "CREATING",
            }, handle, ensure_ascii=False, indent=2)
        git(repo, "worktree", "add", "-b", branch, str(tree), base)
        state = json.loads(record.read_text(encoding="utf-8"))
        state["status"] = "ACTIVE"
        record.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    state = json.loads(record.read_text(encoding="utf-8"))
    trees, errors = _git_worktrees(repo)
    if errors or tree not in trees or state.get("worktree") != str(tree) or state.get("branch") != branch:
        raise RuntimeError("Worktree registration does not match the task record")
    if git(tree, "symbolic-ref", "--short", "HEAD") != branch:
        raise RuntimeError("Unexpected task branch")
    if git(tree, "status", "--short", "--untracked-files=all", "--ignored"):
        raise RuntimeError("Worktree still contains modified, ignored, or untracked files")
    head = git(tree, "rev-parse", "HEAD")
    merged_into = git(repo, "rev-parse", "--verify", "--end-of-options", f"{options.merged_into}^{{commit}}")
    git(repo, "merge-base", "--is-ancestor", head, merged_into)
    git(repo, "merge-base", "--is-ancestor", head, "HEAD")
    git(repo, "worktree", "remove", str(tree))
    git(repo, "branch", "-d", branch)
    state.update(status="RETIRED", head=head, merged_into=merged_into)
    record.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    create = commands.add_parser("create")
    create.add_argument("task")
    create.add_argument("--base", default="github/main")
    create.add_argument("--owner", required=True)
    create.add_argument("--scope", required=True, nargs="+")
    retire = commands.add_parser("retire")
    retire.add_argument("task")
    retire.add_argument("--merged-into", default="main")
    try:
        manage(ROOT, parser.parse_args())
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
