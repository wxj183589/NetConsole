from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from netconsole.core.update_policy import should_offer_update
from scripts.build.build_metadata import (
    BuildMetadataError,
    collect_build_metadata,
    verify_package_source,
)
from netconsole.core.version import APP_VERSION, V2_PRODUCT_VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_release_version_matches_desktop_metadata() -> None:
    package = json.loads((ROOT / "apps/desktop_electron/package.json").read_text(encoding="utf-8"))
    renderer = (ROOT / "apps/desktop_renderer/index.html").read_text(encoding="utf-8")

    assert APP_VERSION == "v1.5.29"
    assert package["version"] == APP_VERSION.removeprefix("v")
    assert package["build"]["productName"] == f"NetConsole {APP_VERSION} by wxj"
    assert f"<title>NetConsole {APP_VERSION} by wxj</title>" in renderer


def test_update_policy_ignores_build_and_hash_changes() -> None:
    major, minor, patch = (int(part) for part in APP_VERSION.removeprefix("v").split("."))
    assert not should_offer_update(APP_VERSION, {"version": "v1.5.1", "published": True, "build_number": 2})
    assert not should_offer_update(APP_VERSION, {"version": "v1.5.2", "published": False, "build_number": 1})
    assert not should_offer_update(
        APP_VERSION,
        {"version": APP_VERSION, "published": True, "git_sha": "e91d47b", "build_number": 99},
    )
    assert should_offer_update(
        APP_VERSION,
        {"version": f"v{major}.{minor}.{patch + 1}", "published": True},
    )


def test_build_number_is_explicit_and_does_not_change_product_version(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "scripts.build.build_metadata._git",
        lambda _root, *args: "1" * 40 if args == ("rev-parse", "HEAD") else "",
    )
    monkeypatch.setenv("NETCONSOLE_BUILD_NUMBER", "7")
    result = collect_build_metadata(
        tmp_path,
        app_version=APP_VERSION,
        release=False,
        build_time_utc="2026-08-19T00:00:00Z",
    )

    assert result["product_version"] == APP_VERSION.removeprefix("v")
    assert result["build_number"] == 7
    assert result["file_version"] == f"{APP_VERSION.removeprefix('v')}.7"
    assert result["published"] is False


def test_invalid_build_number_is_rejected(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "scripts.build.build_metadata._git",
        lambda _root, *args: "1" * 40 if args == ("rev-parse", "HEAD") else "",
    )
    monkeypatch.setenv("NETCONSOLE_BUILD_NUMBER", "not-a-number")
    with pytest.raises(BuildMetadataError, match="NETCONSOLE_BUILD_NUMBER"):
        collect_build_metadata(
            tmp_path,
            app_version=APP_VERSION,
            release=False,
            build_time_utc="2026-08-19T00:00:00Z",
        )


def test_v2_package_source_requires_clean_synced_checkout_at_backend_version(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()

    git("init", "--initial-branch=nc-v2")
    git("config", "user.name", "NetConsole test")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.hooksPath", str(tmp_path / "disabled-hooks"))
    git("commit", "--allow-empty", "-m", "source")
    version = V2_PRODUCT_VERSION

    with pytest.raises(BuildMetadataError, match="已设置远端 upstream"):
        verify_package_source(tmp_path, package_version=version)

    git("remote", "add", "github", str(tmp_path / "unused-remote"))
    git("update-ref", "refs/remotes/github/nc-v2", git("rev-parse", "HEAD"))
    git("branch", "--set-upstream-to=github/nc-v2")
    verify_package_source(tmp_path, package_version=version)

    with pytest.raises(BuildMetadataError, match="Backend V2_PRODUCT_VERSION 不一致"):
        verify_package_source(tmp_path, package_version=APP_VERSION.removeprefix("v"))

    untracked = tmp_path / "untracked.txt"
    untracked.touch()
    with pytest.raises(BuildMetadataError, match="Git 工作区干净"):
        verify_package_source(tmp_path, package_version=version)
    untracked.unlink()

    git("commit", "--allow-empty", "-m", "local change")
    with pytest.raises(BuildMetadataError, match="HEAD 与 upstream 一致"):
        verify_package_source(tmp_path, package_version=version)
