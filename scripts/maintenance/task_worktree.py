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
    _inside,
    _git_worktrees,
    _is_reparse_point,
)


def git(directory: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(directory), *args),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        command = "git -C {} {}".format(directory, " ".join(args))
        detail = result.stderr.strip() or result.stdout.strip() or "Git command failed"
        raise RuntimeError(f"{command}: {detail}")
    return result.stdout.strip()


def _worktree_records(repo: Path) -> dict[Path, bool]:
    """Return registered worktree paths and their explicit Git lock state."""

    records: dict[Path, bool] = {}
    current: Path | None = None
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            current = Path(os.path.abspath(line.removeprefix("worktree ")))
            records[current] = False
        elif current is not None and line.startswith("locked"):
            records[current] = True
    return records


def checked_out_branches(repo: Path) -> set[str]:
    """Return local branch names currently attached to any Git worktree."""

    branches: set[str] = set()
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("branch refs/heads/"):
            branches.add(line.removeprefix("branch refs/heads/"))
    return branches


def _patch_id(repo: Path, commit: str) -> str:
    shown = subprocess.run(
        ("git", "-C", str(repo), "show", "--format=", "--binary", "--no-ext-diff", commit),
        check=False, capture_output=True,
    )
    if shown.returncode:
        detail = shown.stderr.decode(errors="replace").strip() or "Git show failed"
        raise RuntimeError(f"git show {commit}: {detail}")
    identified = subprocess.run(
        ("git", "patch-id", "--stable"), input=shown.stdout,
        check=False, capture_output=True,
    )
    if identified.returncode:
        detail = identified.stderr.decode(errors="replace").strip() or "Git patch-id failed"
        raise RuntimeError(f"git patch-id {commit}: {detail}")
    value = identified.stdout.decode(errors="replace").split()
    if not value:
        raise RuntimeError(f"git patch-id {commit}: empty patch identity")
    return value[0]


def _takeover_commits(repo: Path, state: dict, head: str) -> list[str]:
    base = state.get("base")
    if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40}", base):
        raise RuntimeError("Task record has no verified full base SHA")
    ancestor = subprocess.run(
        ("git", "-C", str(repo), "merge-base", "--is-ancestor", base, head),
        check=False, capture_output=True,
    )
    if ancestor.returncode != 0:
        detail = ancestor.stderr.decode(errors="replace").strip() or "source branch is not based on the recorded task base"
        raise RuntimeError(detail)
    commits = git(repo, "rev-list", "--reverse", "--no-merges", f"{base}..{head}").splitlines()
    merges = git(repo, "rev-list", "--merges", f"{base}..{head}")
    if merges:
        raise RuntimeError("Patch-equivalent takeover refuses merge commits in the source branch")
    if not commits:
        raise RuntimeError("No source commits are available for patch-equivalent takeover")
    return commits


def _validate_takeover_evidence(
    repo: Path, state: dict, head: str, merged_into_ref: str, merged_into_sha: str, evidence_path: Path,
) -> None:
    try:
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read takeover evidence: {exc}") from exc
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        raise RuntimeError("Takeover evidence schema_version must be 1")
    if evidence.get("task") != state.get("task") or evidence.get("source_head") != head:
        raise RuntimeError("Takeover evidence does not match the task head")
    if evidence.get("target_ref") != merged_into_ref or evidence.get("target_head") != merged_into_sha:
        raise RuntimeError("Takeover evidence does not match the target ref")
    scope = evidence.get("semantic_scope")
    if not isinstance(scope, list) or not scope or any(not isinstance(item, str) or not item.strip() for item in scope):
        raise RuntimeError("Takeover evidence needs a non-empty semantic_scope")
    mappings = evidence.get("commit_map")
    if not isinstance(mappings, list) or not mappings:
        raise RuntimeError("Takeover evidence needs commit_map")
    source_commits = _takeover_commits(repo, state, head)
    if {item.get("source") for item in mappings if isinstance(item, dict)} != set(source_commits):
        raise RuntimeError("Takeover evidence does not cover every source commit")
    target_commits = set(git(repo, "rev-list", merged_into_sha).splitlines())
    used_targets: set[str] = set()
    for item in mappings:
        if not isinstance(item, dict):
            raise RuntimeError("Takeover evidence contains an invalid commit mapping")
        source = item.get("source")
        target = item.get("target")
        if not isinstance(source, str) or not isinstance(target, str) or not re.fullmatch(r"[0-9a-f]{40}", source) or not re.fullmatch(r"[0-9a-f]{40}", target):
            raise RuntimeError("Takeover evidence commit mappings need full SHAs")
        if target not in target_commits or target in used_targets or _patch_id(repo, source) != _patch_id(repo, target):
            raise RuntimeError(f"Commit is not safely patch-equivalent: {source} -> {target}")
        if not isinstance(item.get("reason"), str) or not item["reason"].strip():
            raise RuntimeError(f"Commit mapping has no semantic reason: {source}")
        used_targets.add(target)


def _create_recovery_bundle(repo: Path, workspace: Path, task: str, branch: str, head: str) -> Path:
    archive_dir = workspace / "branch-archives" / task
    archive_dir.mkdir(parents=True, exist_ok=True)
    _require_plain_components(archive_dir)
    archive = archive_dir / f"{task}-{head[:12]}.bundle"
    if not archive.exists():
        # Bundle the named branch ref. Passing only a raw SHA is treated as an
        # already-known prerequisite by the Git version on the development PC.
        git(repo, "bundle", "create", str(archive), branch)
    if not archive.is_file() or archive.stat().st_size == 0:
        raise RuntimeError("Recovery bundle was not created")
    git(repo, "bundle", "verify", str(archive))
    return archive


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
    candidate = getattr(options, "candidate", None)
    head = base
    if candidate is not None:
        if not re.fullmatch(r"[a-f0-9]{40}", candidate):
            raise RuntimeError("Candidate must be a full commit SHA")
        if git(repo, "rev-parse", "--verify", f"{candidate}^{{commit}}") != candidate:
            raise RuntimeError("Requested candidate is not the verified commit")
        git(repo, "merge-base", "--is-ancestor", base, candidate)
        expected["candidate"] = candidate
        head = candidate
    if record.exists() or tree.exists():
        state = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        trees, errors = _git_worktrees(repo)
        if (
            state != {**expected, "status": "ACTIVE"}
            or errors or tree not in trees
            or git(tree, "rev-parse", "HEAD") != head
            or (candidate is not None and git(tree, "rev-parse", "--abbrev-ref", "HEAD") != "HEAD")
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
    git(repo, "worktree", "add", "--detach", str(tree), head)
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
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,79}", options.task):
        raise RuntimeError("Invalid task ID")
    if options.task.casefold() in {"con", "prn", "aux", "nul", *(f"{name}{i}" for name in ("com", "lpt") for i in range(1, 10))}:
        raise RuntimeError("Reserved worktree task ID")
    category = getattr(options, "category", None)
    if getattr(options, "candidate", None) is not None and (
        category != "verification" or options.operation != "create"
    ):
        raise RuntimeError("--candidate is only valid for verification create")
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
    if category and options.operation == "create":
        _create_typed(repo, tree, record, options)
        return
    branch = getattr(options, "branch", None) or f"codex-A/{options.task}"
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
    if category:
        recorded_branch = state.get("branch")
        if not isinstance(recorded_branch, str) or not recorded_branch:
            raise RuntimeError("Categorized worktree record has no branch identity")
        if getattr(options, "branch", None) and options.branch != recorded_branch:
            raise RuntimeError("Requested branch does not match the task record")
        branch = recorded_branch
    task_end_confirmation = getattr(options, "task_end_confirmation", None)
    if task_end_confirmation is not None and task_end_confirmation != state.get("owner"):
        raise RuntimeError("Task-end confirmation does not match the recorded owner")
    try:
        records = _worktree_records(repo)
    except RuntimeError as exc:
        raise RuntimeError(f"Cannot read Git worktree registry safely: {exc}") from exc
    if tree not in records or state.get("worktree") != str(tree) or state.get("branch") != branch:
        raise RuntimeError("Worktree registration does not match the task record")
    if records[tree]:
        raise RuntimeError("Worktree is explicitly locked/in use; release it before retirement")
    if git(tree, "symbolic-ref", "--short", "HEAD") != branch:
        raise RuntimeError("Unexpected task branch")
    if git(tree, "status", "--short", "--untracked-files=all", "--ignored"):
        raise RuntimeError("Worktree still contains modified, ignored, or untracked files")
    head = git(tree, "rev-parse", "HEAD")
    merged_into = git(repo, "rev-parse", "--verify", "--end-of-options", f"{options.merged_into}^{{commit}}")
    ancestor = subprocess.run(
        ("git", "-C", str(repo), "merge-base", "--is-ancestor", head, merged_into),
        check=False, capture_output=True,
    )
    if ancestor.returncode not in {0, 1}:
        detail = ancestor.stderr.decode(errors="replace").strip() or "Git ancestry check failed"
        raise RuntimeError(f"Cannot verify takeover ancestry: {detail}")
    takeover_evidence = getattr(options, "takeover_evidence", None)
    if ancestor.returncode == 1:
        if not takeover_evidence:
            raise RuntimeError(
                "Source head is not an ancestor of the target; provide verified --takeover-evidence"
            )
        evidence_path = Path(takeover_evidence).absolute()
        if not _inside(evidence_path, workspace):
            raise RuntimeError("Takeover evidence must be inside the NetConsole Workspace")
        _validate_takeover_evidence(repo, state, head, options.merged_into, merged_into, evidence_path)
    elif takeover_evidence:
        raise RuntimeError("Takeover evidence is only valid for a non-ancestor cherry-pick takeover")
    archive = _create_recovery_bundle(repo, workspace, options.task, branch, head)
    git(repo, "worktree", "remove", str(tree))
    if ancestor.returncode == 0:
        git(repo, "branch", "-d", branch)
    else:
        # `branch -d` correctly refuses a cherry-picked branch. After the
        # validated evidence and recovery bundle, delete only the exact ref we
        # inspected; this is conditional ref deletion, never force deletion.
        git(repo, "update-ref", "-d", f"refs/heads/{branch}", head)
    state.update(
        status="RETIRED", head=head, merged_into=merged_into,
        takeover_mode="ancestor" if ancestor.returncode == 0 else "patch-equivalent",
        recovery_bundle=str(archive),
        restore_command=f"git clone {archive} <repo>; git -C <repo> branch {branch} {head}",
    )
    record.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    create = commands.add_parser("create")
    create.add_argument("task")
    create.add_argument("--base", required=True)
    create.add_argument("--candidate", help="full descendant commit SHA; verification only")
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
    retire.add_argument("--category", choices=sorted(WORKTREE_CATEGORIES))
    retire.add_argument("--branch", help="existing recorded branch for a categorized worktree")
    retire.add_argument(
        "--takeover-evidence",
        type=Path,
        help="Workspace-contained JSON proving patch-equivalent cherry-pick takeover",
    )
    retire.add_argument(
        "--task-end-confirmation",
        help="Explicit owner confirmation that the task has ended",
    )
    retire.add_argument("--repo-root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        repo = args.repo_root.absolute()
        if os.name == "nt" and repo != Path(r"D:\study\NetConsole-Workspace\NetConsole"):
            raise RuntimeError("Use the authorized ROG canonical main checkout")
        manage(repo, args)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
