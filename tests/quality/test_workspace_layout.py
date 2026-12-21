from __future__ import annotations

from pathlib import Path
import subprocess

from scripts.check_workspace_layout import (
    WORKSPACE_TOP_LEVEL,
    check_repository_root,
    check_worktree_locations,
    check_workspace_root,
    run_checks,
)
import scripts.check_workspace_layout as workspace_layout


def _make_dirs(root: Path, names: set[str]) -> None:
    for name in names:
        (root / name).mkdir(parents=True)


def test_linked_checkout_infers_workspace_scope(tmp_path: Path) -> None:
    root = tmp_path / "NetConsole-Workspace"
    linked = root / "worktrees" / "task"
    linked.mkdir(parents=True)
    subprocess.run(("git", "init", "-q", str(linked)), check=True)
    unexpected = root / "unexpected"
    unexpected.mkdir()

    assert any(item.path == str(unexpected) for item in run_checks(linked))
    assert not any(item.path == str(unexpected) for item in run_checks(linked, repo_only=True))


def test_workspace_top_level_allows_standard_directories_and_registered_exceptions(tmp_path: Path) -> None:
    _make_dirs(tmp_path, set(WORKSPACE_TOP_LEVEL))

    assert check_workspace_root(tmp_path) == []


def test_workspace_top_level_reports_unknown_directory_without_deleting_it(tmp_path: Path) -> None:
    _make_dirs(tmp_path, {"NetConsole", "worktrees", "reports"})
    unknown = tmp_path / "NetConsole-copy"
    unknown.mkdir()

    violations = check_workspace_root(tmp_path)

    assert any(item.kind == "PROHIBITED_WORKSPACE_TOP_LEVEL" for item in violations)
    assert unknown.is_dir()


def test_workspace_top_level_reports_duplicate_repository(tmp_path: Path) -> None:
    _make_dirs(tmp_path, {"NetConsole", "NetConsole-DevStatus", "worktrees"})
    duplicate = tmp_path / "NetConsole-copy"
    duplicate.mkdir()
    (duplicate / ".git").mkdir()

    violations = check_workspace_root(tmp_path)

    assert any(item.kind == "DUPLICATE_WORKSPACE_REPOSITORY" for item in violations)


def test_registered_independent_repository_is_accepted_only_with_expected_identity(tmp_path: Path) -> None:
    independent = tmp_path / "NetConsole-Next"
    independent.mkdir()
    subprocess.run(("git", "init", "-q", str(independent)), check=True)
    subprocess.run(
        ("git", "-C", str(independent), "remote", "add", "origin", "https://github.com/wxj183589/NetConsole-Next.git"),
        check=True,
    )

    assert check_workspace_root(tmp_path) == []

    subprocess.run(
        ("git", "-C", str(independent), "remote", "set-url", "origin", "https://github.com/example/other.git"),
        check=True,
    )
    kinds = {item.kind for item in check_workspace_root(tmp_path)}
    assert kinds == {"UNAPPROVED_WORKSPACE_TOP_LEVEL", "DUPLICATE_WORKSPACE_REPOSITORY"}


def test_registered_independent_repository_worktrees_are_managed(tmp_path: Path) -> None:
    main = tmp_path / "NetConsole"
    main.mkdir()
    subprocess.run(("git", "init", "-q", str(main)), check=True)
    independent = tmp_path / "NetConsole-Next"
    independent.mkdir()
    subprocess.run(("git", "init", "-q", str(independent)), check=True)
    subprocess.run(
        ("git", "-C", str(independent), "remote", "add", "origin", "https://github.com/wxj183589/NetConsole-Next.git"),
        check=True,
    )
    (independent / "README.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run(("git", "-C", str(independent), "add", "README.md"), check=True)
    subprocess.run(("git", "-C", str(independent), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture"), check=True)
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir()
    subprocess.run(("git", "-C", str(independent), "worktree", "add", "--detach", "-q", str(worktrees / "next")), check=True)

    violations = run_checks(main, tmp_path)

    assert not any(item.kind == "UNMANAGED_WORKTREE_DIRECTORY" for item in violations)


def test_devstatus_repository_worktrees_are_managed_without_allowing_unknown_directories(
    tmp_path: Path,
) -> None:
    main = tmp_path / "NetConsole"
    main.mkdir()
    subprocess.run(("git", "init", "-q", str(main)), check=True)
    devstatus = tmp_path / "NetConsole-DevStatus"
    devstatus.mkdir()
    subprocess.run(("git", "init", "-q", str(devstatus)), check=True)
    (devstatus / "current-status.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run(("git", "-C", str(devstatus), "add", "current-status.md"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(devstatus),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "fixture",
        ),
        check=True,
    )
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir()
    managed = worktrees / "devstatus-task"
    unmanaged = worktrees / "ordinary-copy"
    subprocess.run(
        ("git", "-C", str(devstatus), "worktree", "add", "--detach", "-q", str(managed)),
        check=True,
    )
    unmanaged.mkdir()

    violations = run_checks(main, tmp_path)

    unmanaged_paths = {
        Path(item.path).name
        for item in violations
        if item.kind == "UNMANAGED_WORKTREE_DIRECTORY"
    }
    assert unmanaged_paths == {"ordinary-copy"}


def test_invalid_workspace_boundary_skips_independent_repository_probe(
    tmp_path: Path, monkeypatch
) -> None:
    main = tmp_path / "NetConsole"
    main.mkdir()
    workspace = tmp_path / "workspace-link"
    workspace.mkdir()

    monkeypatch.setattr(workspace_layout, "_git_worktrees", lambda _repo: ((), []))
    monkeypatch.setattr(workspace_layout, "_is_reparse_point", lambda path: path == workspace)
    monkeypatch.setattr(
        workspace_layout,
        "_registered_independent_worktrees",
        lambda _root: (_ for _ in ()).throw(AssertionError("must not probe an invalid Workspace root")),
    )

    violations = run_checks(main, workspace)

    assert any(item.kind == "WORKSPACE_ROOT_REPARSE" for item in violations)


def test_backup_container_is_allowed_but_unknown_repository_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "backups").mkdir()
    assert check_workspace_root(tmp_path) == []

    unknown = tmp_path / "another-project"
    unknown.mkdir()
    (unknown / ".git").mkdir()
    kinds = {item.kind for item in check_workspace_root(tmp_path)}
    assert kinds == {"UNAPPROVED_WORKSPACE_TOP_LEVEL", "DUPLICATE_WORKSPACE_REPOSITORY"}


def test_workspace_reports_nonstandard_output_container(tmp_path: Path) -> None:
    _make_dirs(tmp_path, {"NetConsole", "worktrees", "reports", "temp"})
    (tmp_path / "temp" / "temp-build-new").mkdir()

    violations = check_workspace_root(tmp_path)

    assert any(item.kind == "NONSTANDARD_OUTPUT_CONTAINER" for item in violations)


def test_worktree_must_be_direct_child_of_worktrees(tmp_path: Path) -> None:
    workspace = tmp_path / "NetConsole-Workspace"
    repo = workspace / "NetConsole"
    repo.mkdir(parents=True)

    violations = check_worktree_locations(repo, workspace, (repo, workspace / "package-worktrees" / "task"))

    assert [item.kind for item in violations] == ["WORKTREE_OUTSIDE_CONTAINER"]


def test_repository_top_level_reports_new_directory(tmp_path: Path) -> None:
    for name in ("apps", "src", "tests", "docs"):
        (tmp_path / name).mkdir()
    (tmp_path / "new_app").mkdir()

    violations = check_repository_root(tmp_path)

    assert any(item.kind == "UNAPPROVED_REPOSITORY_TOP_LEVEL" for item in violations)


def test_retained_artifacts_directory_is_allowed_without_allowing_unknown_roots(tmp_path: Path) -> None:
    (tmp_path / "artifacts").mkdir()
    assert check_repository_root(tmp_path) == []

    (tmp_path / "new_output").mkdir()
    assert any(item.kind == "UNAPPROVED_REPOSITORY_TOP_LEVEL" for item in check_repository_root(tmp_path))


def test_aoci_governance_directory_is_allowed_without_allowing_aoci_like_names(tmp_path: Path) -> None:
    (tmp_path / ".aoci").mkdir()
    assert check_repository_root(tmp_path) == []

    (tmp_path / ".aoci-cache").mkdir()
    assert any(
        item.kind == "UNAPPROVED_REPOSITORY_TOP_LEVEL"
        for item in check_repository_root(tmp_path)
    )


def test_canonical_main_checkout_is_not_reported_as_worktree_outside_container(tmp_path: Path) -> None:
    workspace = tmp_path / "NetConsole-Workspace"
    repo = workspace / "NetConsole"
    task = workspace / "worktrees" / "task"
    repo.mkdir(parents=True)
    task.mkdir(parents=True)

    violations = check_worktree_locations(
        task,
        workspace,
        (repo, task),
    )

    assert violations == []


def test_worktree_category_distinguishes_registered_from_unknown(tmp_path: Path) -> None:
    root = tmp_path / "NetConsole-Workspace"
    checkout = root / "worktrees" / "verification" / "verified"
    checkout.mkdir(parents=True)
    unknown = checkout.with_name("unknown")
    unknown.mkdir()
    problems = check_workspace_root(root, [checkout])
    assert any(item.path == str(unknown) and item.kind == "UNMANAGED_WORKTREE_DIRECTORY" for item in problems)
    assert not any(item.path in {str(checkout), str(checkout.parent)} for item in problems)
    assert not check_worktree_locations(root / "NetConsole", root, [checkout])


def test_worktree_checker_protects_both_long_lived_development_data_roots(tmp_path: Path) -> None:
    repo = tmp_path / "NetConsole-Workspace" / "NetConsole"
    for name in ("NetConsoleData-dev", "NetConsoleData-dev-v2"):
        findings = check_worktree_locations(repo, repo.parent, [tmp_path / name / "artifacts"])
        assert findings[0].kind == "WORKTREE_PROTECTED_DATA_PATH"


def test_selected_outside_checkout_is_reported_with_real_git(tmp_path: Path, capsys) -> None:
    workspace = tmp_path / "NetConsole-Workspace"
    repo = workspace / "NetConsole"
    task = workspace / "temp" / "build" / "misplaced-checkout"
    repo.mkdir(parents=True)
    task.parent.mkdir(parents=True)
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    subprocess.run(
        ("git", "-C", str(repo), "-c", "user.name=Layout Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-qm", "fixture", "--allow-empty"),
        check=True,
    )
    subprocess.run(("git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(task)), check=True)

    assert workspace_layout.main(("--repo-root", str(task), "--workspace-root", str(workspace))) == 1
    output = capsys.readouterr().out
    assert "KIND: WORKTREE_OUTSIDE_CONTAINER" in output
    assert str(task) in output


def test_full_audit_keeps_unrelated_findings_for_valid_selected_checkout(
    tmp_path: Path, capsys,
) -> None:
    workspace = tmp_path / "NetConsole-Workspace"
    task = workspace / "worktrees" / "verification" / "classified"
    historical = workspace / "temp" / "historical-unclassified"
    task.mkdir(parents=True)
    historical.mkdir(parents=True)
    subprocess.run(("git", "init", "-q", str(task)), check=True)

    status = workspace_layout.main(("--repo-root", str(task), "--workspace-root", str(workspace)))

    output = capsys.readouterr().out
    assert status == 1
    assert "WORKSPACE_SCOPE=WORKSPACE_AND_REPOSITORY" in output
    assert "KIND: NONSTANDARD_OUTPUT_CONTAINER" in output
    assert str(historical) in output
    assert str(task) not in output
