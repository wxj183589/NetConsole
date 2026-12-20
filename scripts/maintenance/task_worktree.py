"""Create and retire a registered task checkout without forcing Git operations."""

from __future__ import annotations

import argparse
import json
import re
import os
import stat
import subprocess
from pathlib import Path

from scripts.check_workspace_layout import (
    ROOT,
    WORKTREE_CATEGORIES,
    _git_worktrees,
    _is_reparse_point,
)


def git(directory: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(directory), *args),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Git command failed")
    return result.stdout.strip()


def checked_out_branches(repo: Path) -> set[str]:
    """Return local branch names currently attached to any Git worktree."""

    branches: set[str] = set()
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("branch refs/heads/"):
            branches.add(line.removeprefix("branch refs/heads/"))
    return branches


def _require_plain_components(path: Path) -> None:
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise RuntimeError(f"Reparse point: {component}")
        if component != path and not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(f"Expected a directory: {component}")


def _write_reservation(record: Path, state: dict) -> None:
    with record.open("x", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)


def _create_typed(repo: Path, tree: Path, record: Path, options: argparse.Namespace) -> None:
    base = options.base
    if not base or re.fullmatch(r"[a-f0-9]{40}", base) is None:
        raise RuntimeError("Use the independently verified nc-v2 full commit SHA")
    if git(repo, "rev-parse", "--verify", f"{base}^{{commit}}") != base:
        raise RuntimeError("Requested commit is not the verified base")
    expected = {"task": options.task, "owner": options.owner, "scope": options.scope,
                "worktree": str(tree), "category": options.category, "base": base}
    if record.exists() or tree.exists():
        state = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        trees, errors = _git_worktrees(repo)
        if (
            state != {**expected, "status": "ACTIVE"}
            or errors or tree not in trees
            or git(tree, "rev-parse", "HEAD") != base
            or git(tree, "status", "--short", "--untracked-files=all", "--ignored")
        ):
            raise RuntimeError("Existing worktree differs or is not clean; preserve it for review")
        return
    for path in (tree, record):
        _require_plain_components(path)
    tree.parent.mkdir(parents=True, exist_ok=True)
    record.parent.mkdir(parents=True, exist_ok=True)
    _require_plain_components(record)
    _write_reservation(record, {**expected, "status": "CREATING"})
    _require_plain_components(tree)
    git(repo, "worktree", "add", "--detach", str(tree), base)
    record.write_text(json.dumps({**expected, "status": "ACTIVE"}, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def manage(repo: Path, options: argparse.Namespace) -> None:
    workspace = repo.parent
    _require_plain_components(repo / ".git")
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
    if options.task in {"con", "prn", "aux", "nul", *(f"{name}{i}" for name in ("com", "lpt") for i in range(1, 10))}:
        raise RuntimeError("Reserved worktree task ID")
    category = getattr(options, "category", None)
    if category and category not in WORKTREE_CATEGORIES:
        raise RuntimeError("Unrecognized worktree category")
    tree = workspace / "worktrees"
    tree = (tree / category if category else tree) / options.task
    reports = workspace / "reports" / "maintenance"
    record = reports / f"worktree-{options.task}.json"
    for path in (tree.parent, tree, reports.parent, reports, record):
        if _is_reparse_point(path):
            raise RuntimeError(f"Reparse point: {path}")
    for path in (tree, record):
        _require_plain_components(path)
    if category:
        if options.operation != "create":
            raise RuntimeError("Retirement needs a separate task-end ownership and process check")
        _create_typed(repo, tree, record, options)
        return
    branch = f"codex-A/{options.task}"
    if options.operation == "create":
        if record.exists() or tree.exists():
            raise RuntimeError("Task ID already has a directory or record")
        if branch in checked_out_branches(repo):
            raise RuntimeError(f"Branch is already checked out in a worktree: {branch}")
        base = git(
            repo,
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{options.base}^{{commit}}",
        )
        branch_exists = (
            subprocess.run(
                ("git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"),
                check=False,
            ).returncode
            == 0
        )
        if branch_exists:
            branch_head = git(
                repo, "rev-parse", "--verify", "--end-of-options", f"{branch}^{{commit}}"
            )
            if branch_head != base:
                raise RuntimeError(
                    f"Existing branch is not at the requested base: {branch}; "
                    f"expected {base}, found {branch_head}"
                )
        reports.mkdir(parents=True, exist_ok=True)
        with record.open("x", encoding="utf-8") as handle:
            json.dump({
                "task": options.task, "owner": options.owner, "branch": branch,
                "worktree": str(tree), "base": base, "scope": options.scope,
                "branch_mode": "reused" if branch_exists else "created",
                "status": "CREATING",
            }, handle, ensure_ascii=False, indent=2)
        if branch_exists:
            git(repo, "worktree", "add", str(tree), branch)
        else:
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
    create.add_argument("--base", required=True)
    create.add_argument("--category", choices=sorted(WORKTREE_CATEGORIES), default="development")
    create.add_argument("--owner", required=True)
    create.add_argument("--scope", required=True, nargs="+")
    create.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="canonical main checkout; useful when invoking from a linked governance worktree",
    )
    retire = commands.add_parser("retire")
    retire.add_argument("task")
    retire.add_argument("--merged-into", default="main")
    retire.add_argument("--repo-root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        repo = args.repo_root.absolute()
        if os.name == "nt":
            if repo != Path(r"D:\study\NetConsole-Workspace\NetConsole"):
                raise RuntimeError("Use the authorized ROG canonical main checkout")
            if args.operation != "create":
                raise RuntimeError("ROG retirement requires separate task-end ownership and process checks")
        manage(repo, args)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
