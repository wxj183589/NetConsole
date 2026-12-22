"""Explicit renderer-only profile keeps legacy backend provenance untouched."""

import json

import pytest

from netconsole.core.version import APP_VERSION, V2_PRODUCT_VERSION
from scripts.build.build_metadata import encode_build_metadata, decode_build_metadata
from scripts.build.web_frontend_meta import (
    RENDERER_PROFILE_ENV, renderer_build_command, renderer_build_version, validate_web_frontend_meta,
)


@pytest.mark.parametrize("profile, version, args", [
    (None, APP_VERSION, []),
    ("v1", APP_VERSION, []),
    ("v2-product", V2_PRODUCT_VERSION, ["--mode", "v2-product"]),
])
def test_renderer_profile_selects_version_without_changing_native_metadata(monkeypatch, profile, version, args, tmp_path):
    if profile is None:
        monkeypatch.delenv(RENDERER_PROFILE_ENV, raising=False)
    else:
        monkeypatch.setenv(RENDERER_PROFILE_ENV, profile)
    assert renderer_build_command("pnpm") == ["pnpm", "build", *args]
    assert renderer_build_version(APP_VERSION) == version
    commit = "a"*40
    backend = {
        "app_version": APP_VERSION, "product_version": APP_VERSION.removeprefix("v"),
        "build_number": 0, "file_version": f"{APP_VERSION.removeprefix('v')}.0",
        "git_commit_full": commit, "git_commit_short": commit[:8],
        "frontend_commit": commit, "backend_commit": commit,
        "build_time_utc": "2026-12-22T00:00:00Z",
        "build_dirty": False, "build_source": "git-release", "published": False,
    }
    original = encode_build_metadata(backend)
    renderer = {
        **backend, "app_version": version, "product_version": version.removeprefix("v"),
        "file_version": f"{version.removeprefix('v')}.0", "git_commit": commit,
        "build_time": backend["build_time_utc"], "build_id": f"{version}+{commit}",
        "navigation_schema_version": 1,
    }
    (tmp_path / "index.html").write_text("Renderer", encoding="utf-8")
    path = tmp_path / "desktop-renderer-build-meta.json"
    path.write_text(json.dumps(renderer), encoding="utf-8")
    validate_web_frontend_meta(tmp_path, expected_version=version, expected_commit=commit,
                               expected_build_time=backend["build_time_utc"], expected_dirty=False)
    assert decode_build_metadata(original) == backend and backend["app_version"] == APP_VERSION
    path.write_text(json.dumps({**renderer, "backend_commit": "b"*40}), encoding="utf-8")
    with pytest.raises(ValueError, match="构建身份与后端不一致"):
        validate_web_frontend_meta(tmp_path, expected_version=version, expected_commit=commit)


def test_renderer_profile_rejects_unknown_value(monkeypatch):
    monkeypatch.setenv(RENDERER_PROFILE_ENV, "unexpected-version-override")
    with pytest.raises(ValueError, match="Unknown Desktop Renderer"):
        renderer_build_command("pnpm")
