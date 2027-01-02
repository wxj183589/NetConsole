from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.maintenance.task_worktree as task_worktree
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


def _commit(directory: Path, filename: str, text: str, message: str) -> str:
    _write(directory / filename, text)
    subprocess.run(("git", "-C", str(directory), "add", filename), check=True)
    subprocess.run(
        ("git", "-C", str(directory), "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-qm", message),
        check=True,
    )
    return subprocess.check_output(("git", "-C", str(directory), "rev-parse", "HEAD"), text=True).strip()


def _retire_args(repo: Path, **overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "operation": "retire",
        "task": "demo-task",
        "merged_into": "main",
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


def test_worktree_task_id_accepts_existing_mixed_case_name(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo, task="external-D-task"))
    assert (workspace / "worktrees" / "external-D-task").is_dir()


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


def test_typed_worktree_has_fixed_detached_checkout_and_guarded_reuse(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    sha = subprocess.check_output(("git", "-C", str(repo), "rev-parse", "HEAD"), text=True).strip()
    args = _args(repo, category="verification", base=sha)
    manage(repo, args)
    tree = workspace / "worktrees" / "verification" / args.task
    assert (tree / "AGENTS.md").is_file()
    assert subprocess.check_output(("git", "-C", str(tree), "rev-parse", "--abbrev-ref", "HEAD"),
                                   text=True).strip() == "HEAD"
    manage(repo, args)
    _write(tree / "local-evidence")
    import pytest
    with pytest.raises(RuntimeError, match="preserve it"):
        manage(repo, args)
    assert (tree / "local-evidence").is_file()


@pytest.mark.parametrize("category", ["development", "verification", "build"])
def test_typed_without_candidate_preserves_record_bytes(tmp_path: Path, category: str) -> None:
    workspace, repo = _make_repo(tmp_path)
    base = task_worktree.git(repo, "rev-parse", "HEAD")
    args = _args(repo, category=category, base=base)
    manage(repo, args)
    tree = workspace / "worktrees" / category / args.task
    record = workspace / "reports" / "maintenance" / f"worktree-{args.task}.json"
    expected = {"task": args.task, "owner": args.owner, "scope": args.scope,
                "worktree": str(tree), "category": category, "base": base, "status": "ACTIVE"}
    expected_bytes = json.dumps(expected, ensure_ascii=False, indent=2).replace("\n", os.linesep).encode("utf-8")
    assert record.read_bytes() == expected_bytes
    manage(repo, args)
    assert record.read_bytes() == expected_bytes
    assert task_worktree.git(tree, "rev-parse", "HEAD") == base


def test_verification_candidate_checkout_and_exact_reuse(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    base = task_worktree.git(repo, "rev-parse", "HEAD")
    candidate = _commit(repo, "candidate.txt", "candidate\n", "candidate")
    args = _args(repo, category="verification", base=base, candidate=candidate)
    manage(repo, args)
    tree = workspace / "worktrees" / "verification" / args.task
    record = workspace / "reports" / "maintenance" / f"worktree-{args.task}.json"
    state = json.loads(record.read_text(encoding="utf-8"))
    assert state["base"] == base
    assert state["candidate"] == candidate
    assert task_worktree.git(tree, "rev-parse", "HEAD") == candidate
    assert task_worktree.git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    before = record.read_bytes()
    manage(repo, args)
    assert record.read_bytes() == before


@pytest.mark.parametrize("problem", ["owner", "scope", "base", "candidate", "status",
                                     "extra", "head", "attached", "dirty", "ignored"])
def test_verification_candidate_reuse_preserves_mismatches(tmp_path: Path, problem: str) -> None:
    workspace, repo = _make_repo(tmp_path)
    base = task_worktree.git(repo, "rev-parse", "HEAD")
    candidate = _commit(repo, "candidate.txt", "candidate\n", "candidate")
    args = _args(repo, category="verification", base=base, candidate=candidate)
    manage(repo, args)
    tree = workspace / "worktrees" / "verification" / args.task
    record = workspace / "reports" / "maintenance" / f"worktree-{args.task}.json"
    if problem in {"owner", "scope", "base", "candidate", "status", "extra"}:
        state = json.loads(record.read_text(encoding="utf-8"))
        state[problem] = "different"
        _write(record, json.dumps(state))
    elif problem == "head":
        task_worktree.git(tree, "checkout", "--detach", base)
    elif problem == "attached":
        task_worktree.git(tree, "checkout", "-b", "unexpected")
    elif problem == "ignored":
        _write(repo / ".git" / "info" / "exclude", "ignored-evidence\n")
        _write(tree / "ignored-evidence")
    else:
        _write(tree / "untracked-evidence")
    before = record.read_bytes()
    head = task_worktree.git(tree, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="preserve it"):
        manage(repo, args)
    assert record.read_bytes() == before
    assert task_worktree.git(tree, "rev-parse", "HEAD") == head
    assert tree.is_dir()


@pytest.mark.parametrize("problem", ["short", "ref", "missing", "tree", "tag", "unrelated",
                                     "base-short", "base-missing", "development", "build", "legacy"])
def test_candidate_validation_happens_before_reservation(tmp_path: Path, problem: str) -> None:
    workspace, repo = _make_repo(tmp_path)
    base = task_worktree.git(repo, "rev-parse", "HEAD")
    candidate = _commit(repo, "candidate.txt", "candidate\n", "candidate")
    category = "verification"
    if problem == "short":
        candidate = candidate[:12]
    elif problem == "ref":
        candidate = "main"
    elif problem == "missing":
        candidate = "0" * 40
    elif problem == "tree":
        candidate = task_worktree.git(repo, "rev-parse", "HEAD^{tree}")
    elif problem == "tag":
        task_worktree.git(repo, "tag", "-a", "candidate-tag", "-m", "tag")
        candidate = task_worktree.git(repo, "rev-parse", "candidate-tag")
    elif problem == "unrelated":
        task_worktree.git(repo, "checkout", "--orphan", "unrelated")
        candidate = _commit(repo, "unrelated.txt", "other\n", "other root")
    elif problem == "base-short":
        base = base[:12]
    elif problem == "base-missing":
        base = "0" * 40
    else:
        category = None if problem == "legacy" else problem
    with pytest.raises(RuntimeError):
        manage(repo, _args(repo, category=category, base=base, candidate=candidate))
    assert not (workspace / "worktrees").exists()
    assert not (workspace / "reports").exists()


def test_candidate_refuses_unregistered_checkout(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    base = task_worktree.git(repo, "rev-parse", "HEAD")
    tree = workspace / "worktrees" / "verification" / "demo-task"
    tree.parent.mkdir(parents=True)
    task_worktree.git(repo, "worktree", "add", "--detach", str(tree), base)
    with pytest.raises(RuntimeError, match="preserve it"):
        manage(repo, _args(repo, category="verification", base=base, candidate=base))
    assert not (workspace / "reports").exists()
    assert tree.is_dir()


def test_typed_worktree_rejects_moved_base_and_aliased_category(tmp_path: Path) -> None:
    import pytest
    workspace, repo = _make_repo(tmp_path)
    with pytest.raises(RuntimeError, match="full commit"):
        manage(repo, _args(repo, category="build"))
    sha = subprocess.check_output(("git", "-C", str(repo), "rev-parse", "HEAD"), text=True).strip()
    (workspace / "worktrees").mkdir()
    elsewhere = tmp_path / "outside"
    elsewhere.mkdir()
    try:
        (workspace / "worktrees" / "build").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlink creation is not available")
    with pytest.raises(RuntimeError, match="Reparse point"):
        manage(repo, _args(repo, category="build", base=sha))
    assert not (elsewhere / "demo-task").exists()


def test_retire_allows_direct_merge_and_records_recovery_bundle(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    head = _commit(tree, "feature.txt", "merged\n", "feature")
    subprocess.run(("git", "-C", str(repo), "merge", "--ff-only", "codex-A/demo-task", "-q"), check=True)

    manage(repo, _retire_args(repo))

    record = workspace / "reports" / "maintenance" / "worktree-demo-task.json"
    state = json.loads(record.read_text(encoding="utf-8"))
    assert state["status"] == "RETIRED"
    assert state["head"] == head
    assert state["takeover_mode"] == "ancestor"
    bundle = Path(state["recovery_bundle"])
    assert bundle.is_file()
    assert not tree.exists()
    assert subprocess.run(("git", "-C", str(repo), "show-ref", "--verify", "--quiet", "refs/heads/codex-A/demo-task")).returncode != 0


def test_retire_supports_registered_categorized_branch_worktree(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    tree = workspace / "worktrees" / "development" / "demo-task"
    branch = "external-D/demo-task"
    subprocess.run(("git", "-C", str(repo), "branch", branch, "main"), check=True)
    tree.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(("git", "-C", str(repo), "worktree", "add", str(tree), branch, "-q"), check=True)
    record = workspace / "reports" / "maintenance" / "worktree-demo-task.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({
        "task": "demo-task", "owner": "external-D", "branch": branch,
        "worktree": str(tree), "base": subprocess.check_output(
            ("git", "-C", str(repo), "rev-parse", "main"), text=True,
        ).strip(), "scope": ["src"], "category": "development", "status": "ACTIVE",
    }), encoding="utf-8")
    head = _commit(tree, "feature.txt", "categorized\n", "feature")
    subprocess.run(("git", "-C", str(repo), "merge", "--ff-only", branch, "-q"), check=True)

    manage(repo, _retire_args(
        repo, category="development", branch=branch, task_end_confirmation="external-D",
    ))

    state = json.loads(record.read_text(encoding="utf-8"))
    assert state["status"] == "RETIRED"
    assert state["head"] == head
    assert not tree.exists()


def test_retire_allows_verified_patch_equivalent_takeover(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    source = _commit(tree, "feature.txt", "equivalent\n", "source feature")
    target = _commit(repo, "feature.txt", "equivalent\n", "integrated feature")
    evidence = workspace / "reports" / "maintenance" / "demo-takeover.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    _write(evidence, json.dumps({
        "schema_version": 1,
        "task": "demo-task",
        "source_head": source,
        "target_ref": "main",
        "target_head": target,
        "semantic_scope": ["feature.txt formal product entry"],
        "reviewed_by": "test",
        "commit_map": [{"source": source, "target": target, "reason": "same verified patch and product scope"}],
    }))

    manage(repo, _retire_args(repo, takeover_evidence=evidence))

    state = json.loads((evidence.parent / "worktree-demo-task.json").read_text(encoding="utf-8"))
    assert state["takeover_mode"] == "patch-equivalent"
    assert not tree.exists()


def test_retire_rejects_unintegrated_source_commit(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    first = _commit(tree, "first.txt", "first\n", "first")
    _commit(tree, "second.txt", "second\n", "second")
    target = _commit(repo, "first.txt", "first\n", "integrated first")
    evidence = workspace / "reports" / "maintenance" / "demo-takeover.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    _write(evidence, json.dumps({
        "schema_version": 1, "task": "demo-task", "source_head": subprocess.check_output(
            ("git", "-C", str(tree), "rev-parse", "HEAD"), text=True,
        ).strip(), "target_ref": "main", "target_head": target,
        "semantic_scope": ["first only"], "commit_map": [{
            "source": first, "target": target, "reason": "only first commit was integrated",
        }],
    }))

    with pytest.raises(RuntimeError, match="every source commit"):
        manage(repo, _retire_args(repo, takeover_evidence=evidence))
    assert tree.is_dir()


def test_retire_rejects_uncommitted_worktree(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    _write(tree / "uncommitted.txt", "keep\n")

    with pytest.raises(RuntimeError, match="modified, ignored, or untracked"):
        manage(repo, _retire_args(repo))
    assert tree.is_dir()


def test_retire_rejects_locked_worktree(tmp_path: Path) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    _commit(tree, "feature.txt", "locked\n", "feature")
    subprocess.run(("git", "-C", str(repo), "worktree", "lock", "--reason", "active test", str(tree)), check=True)

    with pytest.raises(RuntimeError, match="locked/in use"):
        manage(repo, _retire_args(repo))
    assert tree.is_dir()


def test_retire_rejects_unrecoverable_archive(tmp_path: Path, monkeypatch) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    _commit(tree, "feature.txt", "archive\n", "feature")
    subprocess.run(("git", "-C", str(repo), "merge", "--ff-only", "codex-A/demo-task", "-q"), check=True)
    original_git = task_worktree.git

    def fail_verify(directory: Path, *args: str) -> str:
        if args[:2] == ("bundle", "verify"):
            raise RuntimeError("simulated bundle verification failure")
        return original_git(directory, *args)

    monkeypatch.setattr(task_worktree, "git", fail_verify)
    with pytest.raises(RuntimeError, match="bundle verification failure"):
        manage(repo, _retire_args(repo))
    assert tree.is_dir()


def test_retire_exits_safely_when_git_worktree_registry_fails(tmp_path: Path, monkeypatch) -> None:
    workspace, repo = _make_repo(tmp_path)
    manage(repo, _args(repo))
    tree = workspace / "worktrees" / "demo-task"
    original_git = task_worktree.git

    def fail_registry(directory: Path, *args: str) -> str:
        if args[:3] == ("worktree", "list", "--porcelain"):
            raise RuntimeError("simulated worktree registry failure")
        return original_git(directory, *args)

    monkeypatch.setattr(task_worktree, "git", fail_registry)
    with pytest.raises(RuntimeError, match="Cannot read Git worktree registry safely"):
        manage(repo, _retire_args(repo))
    assert tree.is_dir()
