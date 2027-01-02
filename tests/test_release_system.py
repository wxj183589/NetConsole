from pathlib import Path
import inspect
import json
import os
import re
import shutil
import subprocess
import sys

from scripts.build import clean_build_spec
import pytest
from scripts.build import version_info
from scripts.build import build_release
from scripts.build.build_metadata import BUILD_METADATA_ENV, decode_build_metadata
from scripts.build.check_runtime_deps import REQUIRED_TOOLS, check_runtime_deps
from netconsole.build.clean_build_lock import (
    CleanBuildLockError,
    validate_allowed_runtime,
    validate_datas,
    validate_dist_output,
    validate_project_safety,
    validate_pyinstaller_command,
)
from netconsole.core.resources import get_changelog_path
from netconsole.core.version import APP_BYLINE, APP_NAME, APP_VERSION, V2_PRODUCT_VERSION


TEST_COMMIT = "1" * 40
TEST_BUILD_TIME = "2026-07-15T00:00:00Z"


def _build_metadata(
    *, commit: str = TEST_COMMIT, dirty: bool = False, app_version: str = APP_VERSION,
) -> dict[str, object]:
    product_version = app_version.removeprefix("v")
    return {
        "app_version": app_version,
        "product_version": product_version,
        "build_number": 0,
        "file_version": f"{product_version}.0",
        "git_commit_full": commit,
        "git_commit_short": commit[:8],
        "build_time_utc": TEST_BUILD_TIME,
        "build_dirty": dirty,
        "build_source": "git-development" if dirty else "git-release",
        "frontend_commit": commit,
        "backend_commit": commit,
        "published": not dirty,
    }


def _web_metadata(
    *, app_version: str = APP_VERSION, commit: str = TEST_COMMIT
) -> dict[str, object]:
    metadata = _build_metadata(commit=commit, app_version=app_version)
    return {
        **metadata,
        "app_version": app_version,
        "product_version": app_version.removeprefix("v"),
        "file_version": f"{app_version.removeprefix('v')}.0",
        "git_commit": commit,
        "build_time": TEST_BUILD_TIME,
        "navigation_schema_version": 1,
        "build_id": f"{app_version}+{commit}",
    }


def _write_clean_build_tool_files(app_dist: Path) -> None:
    for relative in clean_build_spec.REQUIRED_TOOL_FILES:
        path = app_dist / relative.relative_to("resources")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")


def test_version_file_exposes_only_product_version_metadata():
    assert re.fullmatch(r"v\d+\.\d+\.\d+", APP_VERSION)


def test_release_identity_matches_desktop_manifests_and_changelogs():
    root = Path(__file__).resolve().parents[1]
    package = json.loads(
        (root / "apps" / "desktop_electron" / "package.json").read_text(
            encoding="utf-8"
        )
    )
    version_without_prefix = APP_VERSION.removeprefix("v")
    product_name = f"{APP_NAME} {APP_VERSION} {APP_BYLINE.lower()}"

    assert package["version"] == version_without_prefix

    renderer_index = (
        root / "apps" / "desktop_renderer" / "index.html"
    ).read_text(encoding="utf-8")
    assert f"<title>{product_name}</title>" in renderer_index

    release_changelog = (root / "docs" / "CHANGELOG.md").read_text(
        encoding="utf-8"
    )
    latest_release = re.search(
        r"^## (v\d+\.\d+\.\d+) - ", release_changelog, re.MULTILINE
    )
    assert latest_release is not None
    assert latest_release.group(1) == APP_VERSION

    packaged_changelog = (
        root / "src" / "netconsole" / "docs" / "changelog.md"
    ).read_text(encoding="utf-8")
    assert packaged_changelog.lstrip().startswith(APP_VERSION)


def test_version_info_requires_explicit_semver():
    with pytest.raises(ValueError, match="invalid version"):
        version_info.render_version_info("1.0.9")
    assert "ProductVersion', '9.9.9.0'" in version_info.render_version_info("v9.9.9")


def test_render_version_info_contains_requested_product_version():
    text = version_info.render_version_info("v1.0.7")

    assert "filevers=(1, 0, 7, 0)" in text
    assert "prodvers=(1, 0, 7, 0)" in text
    assert "ProductVersion', '1.0.7.0'" in text


def test_v2_backend_version_info_and_release_directory_use_product_version(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v2-product")
    metadata = _build_metadata(app_version=V2_PRODUCT_VERSION)
    metadata.update(build_number=7, file_version=f"{V2_PRODUCT_VERSION}.7")
    monkeypatch.setattr(clean_build_spec, "_BUILD_METADATA", metadata)
    monkeypatch.setattr(clean_build_spec, "VERSION_INFO_FILE", tmp_path / "version_info.txt")

    text = clean_build_spec.write_version_info_file().read_text(encoding="utf-8")
    numbers = V2_PRODUCT_VERSION.partition("-")[0].replace(".", ", ")
    assert f"filevers=({numbers}, 7)" in text
    assert f"ProductVersion', '{V2_PRODUCT_VERSION}'" in text
    assert f"FileVersion', '{V2_PRODUCT_VERSION}.7'" in text
    assert "OriginalFilename', 'NetConsoleBackend.exe'" in text
    assert build_release.load_config().release_version_dir.name == V2_PRODUCT_VERSION


def test_build_release_script_uses_project_output_and_release_zip():
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "build" / "build_release.bat").read_text(
        encoding="utf-8"
    )

    assert "scripts.build.build_release" in text
    assert "--backend pyinstaller %*" in text
    assert "project\\release.py" not in text
    assert "PROJECT_ROOT=%ROOT%\\project" not in text
    assert "--add-data" not in text
    assert "scripts.build.build_release --backend pyinstaller %*" in text
    assert "--build-editions" not in text
    assert "admin-unlock-password" not in text


def test_changelog_source_is_chinese_for_zh_ui():
    root = Path(__file__).resolve().parents[1]
    text = (root / "src" / "netconsole" / "docs" / "changelog.md").read_text(
        encoding="utf-8"
    )
    forbidden_fragments = [
        "Onboard MR Online Collection",
        "Packaging",
        "Rail Transit",
        "Tests",
        "high-frequency ping",
    ]

    assert all(fragment not in text for fragment in forbidden_fragments)


def test_clean_build_spec_uses_strict_whitelist_and_excludes():
    assert clean_build_spec.CLEAN_BUILD is True
    assert (".", ".") in clean_build_spec.FORBIDDEN_DATA
    assert ("project", "project") in clean_build_spec.FORBIDDEN_DATA
    assert ("tests", "tests") in clean_build_spec.FORBIDDEN_DATA
    assert ("docs", "docs") in clean_build_spec.FORBIDDEN_DATA
    assert ("src/netconsole", "netconsole") in clean_build_spec.ALLOWED_DATA
    assert (
        "src/netconsole/resources/log_policy.json",
        "netconsole/resources",
    ) in clean_build_spec.ALLOWED_DATA
    assert ("data", "data") not in clean_build_spec.ALLOWED_DATA
    assert (
        "resources/tools/windows-x64/fping",
        "tools/windows-x64/fping",
    ) not in clean_build_spec.ALLOWED_DATA
    assert (
        "resources/tools/windows-x64/iperf3",
        "tools/windows-x64/iperf3",
    ) not in clean_build_spec.ALLOWED_DATA
    assert not any(
        source.casefold().startswith("tools/windows-x64/ipop")
        for source, _destination in clean_build_spec.ALLOWED_DATA
    )
    assert ("tools", "tools") not in clean_build_spec.ALLOWED_DATA
    assert all(
        "/ui/" not in source.replace("\\", "/")
        for source, _destination in clean_build_spec.ALLOWED_DATA
    )
    assert ("apps/desktop_renderer/dist", "netconsole/assets/desktop_renderer") in clean_build_spec.ALLOWED_DATA
    assert (
        "resources/device_command_profiles.json",
        "netconsole/assets",
    ) in clean_build_spec.ALLOWED_DATA
    assert (
        "resources/device_compatibility_profiles.json",
        "netconsole/assets",
    ) in clean_build_spec.ALLOWED_DATA
    assert (
        "src/netconsole/docs",
        "netconsole/docs",
    ) not in clean_build_spec.ALLOWED_DATA
    assert (
        "src/netconsole/docs/changelog.md",
        "netconsole/docs/changelog.md",
    ) not in clean_build_spec.ALLOWED_DATA
    assert "tests" in clean_build_spec.EXCLUDE_DIRS
    assert "docs" in clean_build_spec.EXCLUDE_DIRS
    assert "project" in clean_build_spec.EXCLUDE_DIRS
    assert "__pycache__" in clean_build_spec.EXCLUDE_DIRS


def test_release_tools_are_copied_only_from_versioned_local_resources():
    source = inspect.getsource(build_release.copy_release_tools)

    assert "config.tools_dir" in source
    assert 'for tool_name in ("fping", "iperf3")' in source
    assert "http://" not in source
    assert "https://" not in source
    assert "urlopen" not in source
    assert "download" not in source.casefold()


@pytest.mark.parametrize("profile, expected_version, mode_args", [
    ("v1", APP_VERSION, []),
    ("v2-product", V2_PRODUCT_VERSION, ["--mode", "v2-product"]),
])
def test_clean_build_always_rebuilds_and_validates_desktop_renderer(
    tmp_path, monkeypatch, profile, expected_version, mode_args,
):
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", profile)
    renderer_dir = tmp_path / "apps" / "desktop_renderer"
    (renderer_dir / "node_modules").mkdir(parents=True)
    (renderer_dir / "dist").mkdir()
    (renderer_dir / "dist" / "index.html").write_text("stale", encoding="utf-8")
    calls: list[tuple[list[str], Path]] = []
    build_metadata = _build_metadata(app_version=expected_version)

    def fake_run(command, *, cwd, check, env):
        assert check is True
        assert decode_build_metadata(env[BUILD_METADATA_ENV]) == build_metadata
        calls.append((command, cwd))
        (renderer_dir / "dist" / "index.html").write_text("renderer", encoding="utf-8")
        (renderer_dir / "dist" / "desktop-renderer-build-meta.json").write_text(
            json.dumps(_web_metadata(app_version=expected_version)),
            encoding="utf-8",
        )

    monkeypatch.setattr(clean_build_spec, "ROOT", tmp_path)
    monkeypatch.setattr(clean_build_spec, "_BUILD_METADATA", build_metadata)
    monkeypatch.setattr(clean_build_spec.shutil, "which", lambda _name: "pnpm.cmd")
    monkeypatch.setattr(clean_build_spec.subprocess, "run", fake_run)

    clean_build_spec.ensure_desktop_renderer()

    assert calls == [(["pnpm.cmd", "build", *mode_args], renderer_dir)]


def test_clean_build_metadata_is_collected_once_per_process(monkeypatch):
    build_metadata = _build_metadata(dirty=True)
    calls = 0

    def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return build_metadata

    monkeypatch.setattr(clean_build_spec, "_BUILD_METADATA", None)
    monkeypatch.delenv(BUILD_METADATA_ENV, raising=False)
    monkeypatch.setattr(clean_build_spec, "collect_build_metadata", fake_collect)

    assert clean_build_spec.require_build_metadata() == build_metadata
    assert clean_build_spec.require_build_metadata() == build_metadata
    assert calls == 1


def test_packaged_metadata_restores_build_snapshot_for_separate_validation_process(
    tmp_path, monkeypatch
):
    build_metadata = _build_metadata(dirty=True)
    runtime = tmp_path / "_internal" / "netconsole" / "assets" / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "build_info.json").write_text(
        json.dumps({"edition": "customer", "feature_profile": "production"}),
        encoding="utf-8",
    )
    (runtime / "feature_flags.json").write_text(
        json.dumps({"profile": "production", "features": {}}),
        encoding="utf-8",
    )
    (runtime / "build-metadata.json").write_text(
        json.dumps(build_metadata),
        encoding="utf-8",
    )

    def fake_collect(*_args, **kwargs):
        assert kwargs["build_time_utc"] == TEST_BUILD_TIME
        return build_metadata

    monkeypatch.setattr(clean_build_spec, "_BUILD_METADATA", None)
    monkeypatch.delenv(BUILD_METADATA_ENV, raising=False)
    monkeypatch.setattr(clean_build_spec, "collect_build_metadata", fake_collect)

    clean_build_spec.validate_packaged_runtime_feature_policy(tmp_path)

    assert clean_build_spec.require_build_metadata() == build_metadata


def test_web_frontend_metadata_rejects_inconsistent_version_fields(tmp_path):
    from scripts.build.web_frontend_meta import validate_web_frontend_meta

    (tmp_path / "index.html").write_text("web", encoding="utf-8")
    (tmp_path / "desktop-renderer-build-meta.json").write_text(
        json.dumps(_web_metadata(app_version="v0.0.0")),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="构建身份与后端不一致"):
        validate_web_frontend_meta(
            tmp_path,
            expected_version=APP_VERSION,
            expected_commit=TEST_COMMIT,
        )


@pytest.mark.parametrize("profile, expected_version", [
    ("v1", APP_VERSION),
    ("v2-product", V2_PRODUCT_VERSION),
])
def test_packaged_desktop_renderer_metadata_uses_desktop_renderer_path(
    tmp_path, monkeypatch, profile, expected_version,
):
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", profile)
    renderer_dist = (
        tmp_path / "_internal" / "netconsole" / "assets" / "desktop_renderer"
    )
    renderer_dist.mkdir(parents=True)
    (renderer_dist / "index.html").write_text("renderer", encoding="utf-8")
    (renderer_dist / "desktop-renderer-build-meta.json").write_text(
        json.dumps(_web_metadata(app_version=expected_version)),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        clean_build_spec, "_BUILD_METADATA", _build_metadata(app_version=expected_version),
    )

    clean_build_spec.validate_packaged_web_frontend(tmp_path)
    assert clean_build_spec.require_build_metadata()["app_version"] == expected_version
    if profile == "v2-product":
        (renderer_dist / "desktop-renderer-build-meta.json").write_text(
            json.dumps(_web_metadata()), encoding="utf-8",
        )
        with pytest.raises(CleanBuildLockError, match="构建身份与后端不一致"):
            clean_build_spec.validate_packaged_web_frontend(tmp_path)


def test_build_metadata_reads_git_head_and_changes_with_commit(tmp_path: Path) -> None:
    from scripts.build.build_metadata import collect_build_metadata

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "NetConsole Test"], check=True)
    marker = tmp_path / "marker.txt"
    marker.write_text("one", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "marker.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "one"], check=True)
    first = collect_build_metadata(
        tmp_path,
        app_version=APP_VERSION,
        release=True,
        build_time_utc=TEST_BUILD_TIME,
    )
    marker.write_text("two", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "marker.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "two"], check=True)
    second = collect_build_metadata(
        tmp_path,
        app_version=APP_VERSION,
        release=True,
        build_time_utc=TEST_BUILD_TIME,
    )

    assert first["git_commit_full"] != second["git_commit_full"]
    assert second["backend_commit"] == second["frontend_commit"] == second["git_commit_full"]


def test_dirty_release_build_fails_but_development_is_marked_dirty(tmp_path: Path) -> None:
    from scripts.build.build_metadata import BuildMetadataError, collect_build_metadata

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "NetConsole Test"], check=True)
    marker = tmp_path / "marker.txt"
    marker.write_text("clean", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "marker.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "clean"], check=True)
    marker.write_text("dirty", encoding="utf-8")

    with pytest.raises(BuildMetadataError, match="工作区干净"):
        collect_build_metadata(tmp_path, app_version=APP_VERSION, release=True)
    development = collect_build_metadata(
        tmp_path,
        app_version=APP_VERSION,
        release=False,
        build_time_utc=TEST_BUILD_TIME,
    )
    assert development["build_dirty"] is True
    assert development["build_source"] == "git-development"


def test_clean_build_spec_scans_runtime_import_graph(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v1")
    imports = clean_build_spec.scan_import_graph()

    assert {
        "netconsole.backend.api.main",
        "netconsole.backend.electron_runtime",
        "netconsole.launcher.launcher",
        "netconsole.launcher.runtime_supervisor",
        "netconsole.launcher.web_server",
        "uvicorn.lifespan.off",
        "uvicorn.lifespan.on",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.http.httptools_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.protocols.websockets.websockets_impl",
        "uvicorn.protocols.websockets.websockets_sansio_impl",
    } <= set(imports)
    assert not any(
        item == "netconsole.ui" or item.startswith("netconsole.ui.") for item in imports
    )
    assert all(not item.startswith("tests") for item in imports)
    assert all(not item.startswith("project") for item in imports)


def test_v2_product_freeze_graph_does_not_import_ground_history_preview(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v2-product")
    imports = set(clean_build_spec.scan_import_graph())

    assert "netconsole.backend.v2_unattended_history_export" in imports
    assert "netconsole.core.v2_history_index_scope" in imports
    assert "netconsole.services.ground_unattended.history_v2_syslog" not in imports
    assert "netconsole.services.ground_unattended.history_query" not in imports


def test_v2_product_startup_cold_import_leaves_legacy_devices_schema_unloaded():
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", """
import sys
sys.path.insert(0, sys.argv[1])
from netconsole.backend import v2_persistent_product_child, v2_product_first_run
assert "netconsole.core.runtime_environment" in sys.modules
assert {
    "netconsole.core.legacy_device_schema_version",
    "netconsole.core.legacy_startup_environment",
}.isdisjoint(sys.modules)
""", str(clean_build_spec.SRC_ROOT)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_v2_export_cold_import_leaves_old_site_import_authority_unloaded():
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", """
import sys
sys.path.insert(0, sys.argv[1])
from netconsole.backend import v2_product_export_worker, v2_vehicle_quality_exports
assert {
    "netconsole.services.job_center.job_events",
    "netconsole.services.job_center.process_budget",
    "netconsole.services.job_center.windows_process_tree",
} <= sys.modules.keys()
assert {
    "netconsole.services.job_center.job_context",
    "netconsole.services.site_import_scope",
    "netconsole.services.storage_production_authority",
}.isdisjoint(sys.modules)
""", str(clean_build_spec.SRC_ROOT)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_clean_build_spec_keeps_direct_runtime_distributions_reachable():
    imports = set(clean_build_spec.build_direct_runtime_hidden_imports())

    assert {
        "fastapi",
        "httpx",
        "matplotlib",
        "netmiko",
        "numpy",
        "openpyxl",
        "paramiko",
        "pydantic",
        "python_multipart",
        "tzdata",
        "uvicorn",
        "websockets",
        "xlsxwriter",
    } <= imports
    assert "__pycache__" not in imports


def test_clean_build_import_graph_is_entry_file_driven(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "build" / "clean_build_spec.py").read_text(
        encoding="utf-8"
    )

    assert "pending_sources = [backend_entry_file()]" in text
    assert ".rglob(" not in text
    assert '(ROOT / "netconsole").rglob' not in text
    assert "(ROOT / 'netconsole').rglob" not in text

    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v2-product")
    entry = root / "src/netconsole/backend/v2_product_entrypoint.py"
    assert build_release.load_config().entry_file == entry
    imports = clean_build_spec.build_runtime_module_map().keys()
    assert clean_build_spec.V2_REQUIRED_BACKEND_MODULES <= imports
    assert "netconsole.services.interface_discovery_shadow" not in imports
    assert not any(
        name == prefix or name.startswith(prefix + ".")
        for name in imports
        for prefix in clean_build_spec.V2_RETIRED_BACKEND_MODULES
    )


@pytest.mark.parametrize("retired_module", [
    "netconsole.application.rail_transit.v2_imported_wmesh_history",
    "netconsole.backend.api.main",
    "netconsole.backend.electron_runtime",
    "netconsole.services.job_center.job_context",
    "netconsole.services.site_import_scope",
    "netconsole.services.storage_production_authority",
])
def test_v2_backend_archive_rejects_retired_modules_in_both_locations(
    tmp_path, monkeypatch, capsys, retired_module,
):
    pyz = set(clean_build_spec.V2_REQUIRED_BACKEND_MODULES)
    monkeypatch.setattr(
        clean_build_spec, "read_final_archive_names", lambda _path: ({"v2_product_entrypoint"}, pyz)
    )
    monkeypatch.setattr(sys, "argv", [
        "clean_build_spec", "--validate-v2-backend-archive", str(tmp_path),
    ])
    assert clean_build_spec.main() == 0

    pyz.add(retired_module)
    with pytest.raises(clean_build_spec.ArtifactInventoryError, match=re.escape(retired_module)):
        clean_build_spec.validate_v2_backend_archive(tmp_path)
    with pytest.raises(SystemExit) as archive_error:
        clean_build_spec.main()
    assert archive_error.value.code == 1
    assert retired_module in capsys.readouterr().err
    pyz.remove(retired_module)

    source = tmp_path / "_internal" / Path(*retired_module.split(".")).with_suffix(".py")
    source.parent.mkdir(parents=True)
    source.touch()
    with pytest.raises(clean_build_spec.ArtifactInventoryError, match=re.escape(retired_module)):
        clean_build_spec.validate_v2_backend_archive(tmp_path)
    with pytest.raises(SystemExit) as layout_error:
        clean_build_spec.main()
    assert layout_error.value.code == 1
    assert retired_module in capsys.readouterr().err


def test_clean_build_runtime_subset_copies_only_imported_modules_and_assets(
    tmp_path, monkeypatch
):
    runtime_files = clean_build_spec.build_runtime_subset_from_import_graph()
    staged_relative = {
        path.relative_to(clean_build_spec.ROOT) for path in runtime_files
    }
    expected_relative = {
        path.relative_to(clean_build_spec.ROOT)
        for path in clean_build_spec.build_runtime_module_map().values()
    }

    assert staged_relative == expected_relative
    assert all("docs" not in path.parts for path in staged_relative)
    assert all("tests" not in path.parts for path in staged_relative)
    assert all("project" not in path.parts for path in staged_relative)
    datas = clean_build_spec.build_runtime_datas_from_import_graph()
    assert {
        Path(source).name
        for source, destination in datas
        if destination == "netconsole/resources/terminal_rules"
    } == {"highlight_rules.json", "dangerous_command_rules.json"}
    assert all(not destination.startswith("tools/") for _source, destination in datas)
    assert any(
        destination == "netconsole/assets/desktop_renderer" and Path(source).name == "dist"
        for source, destination in datas
    )
    assert any(
        destination == "netconsole/assets"
        and Path(source).name == "device_command_profiles.json"
        for source, destination in datas
    )
    log_policy_source = next(
        Path(source)
        for source, destination in datas
        if destination == "netconsole/resources"
        and Path(source).name == "log_policy.json"
    )
    log_policy = json.loads(log_policy_source.read_text(encoding="utf-8"))
    assert log_policy["electron"]["max_file_bytes"] == 20 * 1024 * 1024
    assert log_policy["backend"]["max_file_bytes"] == 20 * 1024 * 1024
    assert log_policy["backend"]["retention_days"] == 7
    assert log_policy["raw_collection"]["truncate"] is False
    profile_source = next(
        Path(source)
        for source, destination in datas
        if destination == "netconsole/assets"
        and Path(source).name == "device_command_profiles.json"
    )
    profile_payload = json.loads(profile_source.read_text(encoding="utf-8"))
    assert {profile["operation_id"] for profile in profile_payload["profiles"]} == {
        "device.inventory.collect"
    }
    assert {profile["profile_id"] for profile in profile_payload["profiles"]} == {
        "h3c.comware.switch.generic.device-inventory.v1",
        "h3c.comware.wireless_controller.generic.device-inventory.v1",
        "h3c.comware.mobile_router.generic.device-inventory.v1",
        "zte.zxr10.switch.generic.device-inventory.v3",
    }
    compatibility_source = next(
        Path(source)
        for source, destination in datas
        if destination == "netconsole/assets"
        and Path(source).name == "device_compatibility_profiles.json"
    )
    compatibility_payload = json.loads(
        compatibility_source.read_text(encoding="utf-8")
    )
    assert (
        compatibility_payload["schema_version"]
        == "2026.07.device-compatibility-profiles.v1"
    )
    assert compatibility_payload["profiles"]
    assert {
        "PYINSTALLER_COPYING.txt",
        "PYINSTALLER_HOOKS_CONTRIB_LICENSE.txt",
    } <= {
        Path(source).name
        for source, destination in datas
        if destination == "netconsole/assets/licenses"
    }
    assert not any(
        destination == "tools" and Path(source).name == "tools"
        for source, destination in datas
    )
    assert all(destination != "data" for _source, destination in datas)


def test_clean_build_excludes_only_ambient_non_runtime_modules(monkeypatch):
    monkeypatch.setattr(
        clean_build_spec,
        "runtime_dependency_versions",
        lambda _root: {"fastapi": "1", "shared-runtime": "1"},
    )
    monkeypatch.setattr(
        clean_build_spec.metadata,
        "packages_distributions",
        lambda: {
            "fastapi": ["fastapi"],
            "pytest": ["pytest"],
            "shared": ["shared-runtime", "build-helper"],
            "netconsole": ["netconsole-backend"],
        },
    )
    monkeypatch.setattr(clean_build_spec.metadata, "distributions", lambda: ())

    assert clean_build_spec.build_non_runtime_module_excludes() == ["pytest"]


def test_clean_build_spec_does_not_use_directory_copy_or_full_scan():
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "build" / "clean_build_spec.py").read_text(
        encoding="utf-8"
    )

    assert "copytree" not in text
    assert "_copy_runtime_package" not in text
    assert ".rglob(" not in text


def test_clean_build_spec_generated_spec_is_clean(tmp_path, monkeypatch):
    spec_file = tmp_path / "NetConsoleBackend.spec"
    monkeypatch.setattr(clean_build_spec, "SPEC_ROOT", tmp_path)
    monkeypatch.setattr(clean_build_spec, "SPEC_FILE", spec_file)

    clean_build_spec.write_spec()
    text = spec_file.read_text(encoding="utf-8")

    assert "CLEAN_BUILD = True" in text
    assert "RUNTIME_IMPORTS =" in text
    assert "'tzdata'" in text
    assert "RUNTIME_DATAS =" in text
    assert "RUNTIME_EXCLUDES =" in text
    assert "VC_RUNTIME_BINARIES =" in text
    assert "datas=RUNTIME_DATAS" in text
    assert "binaries=VC_RUNTIME_BINARIES" in text
    assert (
        str(clean_build_spec.DIST_ROOT / "NetConsoleBackend" / "_internal") not in text
    )
    assert "hiddenimports=RUNTIME_IMPORTS" in text
    assert "hooksconfig={'matplotlib': {'backends': 'Agg'}}" in text
    assert "PySide" not in text
    assert "qfluent" not in text.casefold()
    assert "*RUNTIME_EXCLUDES" in text
    assert "contents_directory='_internal'" in text
    assert "console=True" in text
    assert "name='NetConsoleBackend'" in text
    assert "tools/windows-x64/fping" not in text
    assert "tools/windows-x64/iperf3" not in text
    assert "tools/windows-x64/ipop" not in text
    assert "tools/windows-x64/ipop/IPOP.EXE" not in text
    assert "main.py" in text
    assert "('.', '.')" not in text
    assert "('project', 'project')" not in text
    assert "('tests', 'tests')" not in text
    assert "('docs', 'docs')" not in text


@pytest.mark.parametrize(
    "datas",
    [
        [("", ".")],
        [(".", ".")],
        [("project", "project")],
        [("docs", "docs")],
        [("tests", "tests")],
        [(Path("docs"), "docs")],
    ],
)
def test_clean_build_lock_rejects_illegal_datas(datas):
    with pytest.raises(CleanBuildLockError, match="Illegal datasource detected"):
        validate_datas(datas)


def test_clean_build_lock_rejects_netconsole_docs_runtime_path():
    with pytest.raises(CleanBuildLockError, match="Runtime data is not whitelisted"):
        validate_allowed_runtime([("netconsole/docs", "netconsole/docs")])


def test_clean_build_lock_rejects_illegal_spec_datas():
    with pytest.raises(
        CleanBuildLockError, match="Illegal PyInstaller spec datasource"
    ):
        validate_project_safety(
            spec_text="a = Analysis(['main.py'], datas=[('.', '.')])"
        )


def test_clean_build_lock_validates_required_pyinstaller_options():
    root = Path(__file__).resolve().parents[1]
    args = [
        "--onedir",
        "--console",
        "--name",
        "NetConsoleBackend",
        "--icon",
        str(root / "resources" / "branding" / "netconsole.ico"),
        "--distpath",
        str(root / "dist" / "_build" / "pyinstaller" / "dist"),
        "--workpath",
        str(root / "dist" / "_build" / "pyinstaller" / "build"),
    ]

    validate_pyinstaller_command(args)

    with pytest.raises(
        CleanBuildLockError, match="Missing required PyInstaller option: --console"
    ):
        validate_pyinstaller_command([arg for arg in args if arg != "--console"])


@pytest.mark.parametrize("forbidden", ["docs", "tests", "project", "build", "spec"])
def test_clean_build_lock_rejects_forbidden_dist_dirs(tmp_path, forbidden):
    app_dist = tmp_path / "NetConsoleBackend"
    (app_dist / "_internal" / "netconsole").mkdir(parents=True)
    (app_dist / "NetConsoleBackend.exe").write_text("", encoding="utf-8")
    (app_dist / forbidden).mkdir()

    with pytest.raises(CleanBuildLockError, match="CleanBuildLock violation"):
        validate_dist_output(app_dist)


def test_clean_build_success_shape_allows_independent_exe_layout(tmp_path):
    app_dist = tmp_path / "NetConsoleBackend"
    (app_dist / "_internal" / "netconsole").mkdir(parents=True)
    (app_dist / "NetConsoleBackend.exe").write_text("", encoding="utf-8")

    validate_dist_output(app_dist)

    assert sorted(path.name for path in app_dist.iterdir()) == [
        "NetConsoleBackend.exe",
        "_internal",
    ]
    assert not (app_dist / "docs").exists()
    assert not (app_dist / "tests").exists()
    assert not (app_dist / "project").exists()
    assert not (app_dist / "netconsole").exists()
    assert (app_dist / "_internal" / "netconsole").exists()


def test_clean_build_packaged_tools_validation(tmp_path):
    app_dist = tmp_path / "NetConsoleBackend"
    _write_clean_build_tool_files(app_dist)

    clean_build_spec.check_packaged_tools(app_dist, run_version_check=False)


def test_engineer_edition_is_selected_by_explicit_request_or_customer_option(
    monkeypatch,
):
    monkeypatch.setattr(build_release, "engineer_package_enabled", lambda: False)
    assert build_release.selected_editions("engineer") == ("engineer",)
    assert build_release.selected_editions("both") == ("internal", "customer")

    monkeypatch.setattr(build_release, "engineer_package_enabled", lambda: True)
    assert build_release.selected_editions("both") == (
        "internal",
        "customer",
        "engineer",
    )


def test_clean_build_packaged_tools_validation_rejects_missing_tool(tmp_path):
    app_dist = tmp_path / "NetConsoleBackend"
    (app_dist / "tools" / "windows-x64" / "fping").mkdir(parents=True)
    (app_dist / "tools" / "windows-x64" / "fping" / "fping.exe").write_text(
        "", encoding="utf-8"
    )
    (app_dist / "tools" / "windows-x64" / "fping" / "cygwin1.dll").write_text(
        "", encoding="utf-8"
    )

    with pytest.raises(CleanBuildLockError, match="packaged runtime tool is missing"):
        clean_build_spec.check_packaged_tools(app_dist, run_version_check=False)


def test_clean_build_lock_rejects_ipop_in_final_dist(tmp_path):
    app_dist = tmp_path / "NetConsoleBackend"
    (app_dist / "_internal" / "netconsole").mkdir(parents=True)
    (app_dist / "tools" / "windows-x64" / "ipop").mkdir(parents=True)
    (app_dist / "NetConsoleBackend.exe").write_bytes(b"MZ")
    (app_dist / "tools" / "windows-x64" / "ipop" / "IPOP.EXE").write_bytes(b"MZ")

    with pytest.raises(CleanBuildLockError, match="检测到未经确认可再分发"):
        validate_dist_output(app_dist)


def _write_test_pe(
    path: Path, machine: int = clean_build_spec.IMAGE_FILE_MACHINE_AMD64
) -> None:
    payload = bytearray(0x88)
    payload[0:2] = b"MZ"
    payload[0x3C:0x40] = (0x80).to_bytes(4, "little")
    payload[0x80:0x84] = b"PE\x00\x00"
    payload[0x84:0x86] = machine.to_bytes(2, "little")
    path.write_bytes(payload)


def test_collect_vc_runtime_dlls_finds_required_files(tmp_path):
    dll_dir = tmp_path / "runtime"
    dll_dir.mkdir()
    for dll_name in clean_build_spec.REQUIRED_VC_RUNTIME_DLLS:
        _write_test_pe(dll_dir / dll_name)

    result = clean_build_spec.collect_vc_runtime_dlls([dll_dir])

    assert {Path(source).name for source, _target in result} == set(
        clean_build_spec.REQUIRED_VC_RUNTIME_DLLS
    )
    assert all(target == "." for _source, target in result)


def test_collect_vc_runtime_dlls_rejects_missing_required_file(tmp_path):
    dll_dir = tmp_path / "runtime"
    dll_dir.mkdir()
    for dll_name in clean_build_spec.REQUIRED_VC_RUNTIME_DLLS:
        if dll_name != "VCRUNTIME140_1.dll":
            _write_test_pe(dll_dir / dll_name)

    with pytest.raises(CleanBuildLockError, match="VCRUNTIME140_1.dll"):
        clean_build_spec.collect_vc_runtime_dlls([dll_dir])


def test_collect_vc_runtime_dlls_rejects_x86_runtime(tmp_path):
    dll_dir = tmp_path / "runtime"
    dll_dir.mkdir()
    for dll_name in clean_build_spec.REQUIRED_VC_RUNTIME_DLLS:
        machine = (
            0x014C
            if dll_name == "MSVCP140.dll"
            else clean_build_spec.IMAGE_FILE_MACHINE_AMD64
        )
        _write_test_pe(dll_dir / dll_name, machine)

    with pytest.raises(CleanBuildLockError, match="MSVCP140.dll"):
        clean_build_spec.collect_vc_runtime_dlls([dll_dir])


def test_default_vc_runtime_roots_never_include_syswow64(monkeypatch, tmp_path):
    system32 = tmp_path / "System32"
    syswow64 = tmp_path / "SysWOW64"
    system32.mkdir()
    syswow64.mkdir()
    monkeypatch.setenv("WINDIR", str(tmp_path))
    monkeypatch.setenv("SystemRoot", str(tmp_path))

    roots = clean_build_spec._default_vc_runtime_search_roots()

    assert system32.resolve() in roots
    assert syswow64.resolve() not in roots


def _make_packaged_runtime(tmp_path: Path) -> Path:
    app_dist = tmp_path / "NetConsoleBackend"
    internal = app_dist / "_internal"
    (internal / "netconsole").mkdir(parents=True)
    (app_dist / "NetConsoleBackend.exe").write_text("", encoding="utf-8")
    (internal / "python310.dll").write_text("", encoding="utf-8")
    for name in (
        "VCRUNTIME140.dll",
        "VCRUNTIME140_1.dll",
        "MSVCP140.dll",
        "CONCRT140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
    ):
        (internal / name).write_text("", encoding="utf-8")
    for relative in REQUIRED_TOOLS:
        path = app_dist / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    return app_dist


def test_runtime_deps_rejects_missing_internal_dir(tmp_path):
    app_dist = tmp_path / "NetConsoleBackend"
    app_dist.mkdir()
    (app_dist / "NetConsoleBackend.exe").write_text("", encoding="utf-8")

    result = check_runtime_deps(app_dist)

    assert not result.ok
    assert any("_internal" in message for message in result.messages)


def test_runtime_deps_rejects_qt_residue(tmp_path):
    app_dist = _make_packaged_runtime(tmp_path)
    residue = app_dist / "_internal" / "legacy" / "Qt6Gui.dll"
    residue.parent.mkdir(parents=True)
    residue.write_text("", encoding="utf-8")

    result = check_runtime_deps(app_dist)

    assert not result.ok
    assert any(
        "Qt runtime residue found" in message and "Qt6Gui.dll" in message
        for message in result.messages
    )


def test_runtime_deps_rejects_writable_data_inside_bundle(tmp_path):
    app_dist = _make_packaged_runtime(tmp_path)
    (app_dist / "data").mkdir()

    result = check_runtime_deps(app_dist)

    assert not result.ok
    assert any(
        "must not contain writable data" in message for message in result.messages
    )


def test_runtime_deps_accepts_complete_packaged_runtime(tmp_path):
    app_dist = _make_packaged_runtime(tmp_path)

    result = check_runtime_deps(app_dist)

    assert result.ok
    assert "[OK] Qt runtime residue not found" in result.messages
    assert "[OK] VCRUNTIME140.dll found" in result.messages
    assert "[OK] MSVCP140.dll found" in result.messages
    assert "[OK] CONCRT140.dll found" in result.messages
    assert "[OK] tools/windows-x64/fping/fping.exe found" in result.messages
    assert "[OK] tools/windows-x64/iperf3/iperf3.exe found" in result.messages
    assert (
        "[OK] no writable data/runtime directory in backend bundle" in result.messages
    )


def test_check_packaged_runtime_script_runs_from_repo_root(tmp_path):
    root = Path(__file__).resolve().parents[1]
    app_dist = _make_packaged_runtime(tmp_path)

    completed = subprocess.run(
        [sys.executable, "-m", "scripts.build.check_packaged_runtime", str(app_dist)],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "[OK] Qt runtime residue not found" in completed.stdout
    assert "[OK] VCRUNTIME140.dll found" in completed.stdout


def test_readme_documents_electron_runtime():
    root = Path(__file__).resolve().parents[1]
    text = (root / "README.md").read_text(encoding="utf-8")

    assert "NetConsole" in text
    assert "Windows" in text
    assert "Electron" in text
    assert "runtime" in text.lower()


def test_clean_build_packaged_tools_version_checks_accept_expected_markers(
    tmp_path, monkeypatch
):
    app_dist = tmp_path / "NetConsoleBackend"
    _write_clean_build_tool_files(app_dist)

    def fake_run(args, **kwargs):
        if str(args[0]).endswith("fping.exe"):
            return subprocess.CompletedProcess(
                args, 2, stdout="Version 5.5\nHost not found: -v error", stderr=""
            )
        return subprocess.CompletedProcess(
            args, 0, stdout="iperf 3.21 (cJSON 1.7.15)", stderr=""
        )

    monkeypatch.setattr(clean_build_spec.subprocess, "run", fake_run)

    clean_build_spec.check_packaged_tools(app_dist)


def test_clean_build_pins_approved_iperf_3_21_dynamic_auth_asset():
    clean_build_spec.validate_tool_sources()

    assert clean_build_spec.IPERF_RELEASE_ASSET == {
        "name": "iperf-3.21-win64-dynamic-auth.zip",
        "sha256": "0d3ac723df5cc7b2ab1851fe9441c14291c6583b6acf8ef81dabee73c145c2eb",
    }
    assert set(path.name for path in clean_build_spec.IPERF_RELEASE_SHA256) == {
        "iperf3.exe",
        "cygwin1.dll",
        "cygcrypto-3.dll",
        "cygz.dll",
    }


@pytest.mark.parametrize(
    "change",
    [
        "duplicate_file",
        "wrong_file_version",
        "extra_root_property",
        "incomplete_upstream_source",
        "boolean_as_number",
        "missing_allowed_file",
    ],
)
def test_clean_build_rejects_inexact_runtime_tool_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
):
    source = Path(__file__).resolve().parents[1] / "resources" / "tools" / "windows-x64"
    target = tmp_path / "resources" / "tools" / "windows-x64"
    shutil.copytree(source, target)
    provenance = target / "iperf3" / "SOURCE_PROVENANCE.json"
    payload = json.loads(provenance.read_text(encoding="utf-8"))

    if change == "duplicate_file":
        payload["files"].insert(0, dict(payload["files"][0]))
    elif change == "wrong_file_version":
        payload["files"][0]["version"] = "999"
    elif change == "extra_root_property":
        payload["unapproved"] = True
    elif change == "incomplete_upstream_source":
        payload["upstream_sources"][2] = {"name": "OpenSSL Cygwin Runtime"}
    elif change == "boolean_as_number":
        fping = target / "fping" / "SOURCE_PROVENANCE.json"
        fping_payload = json.loads(fping.read_text(encoding="utf-8"))
        fping_payload["build"]["network_required_during_product_packaging"] = 0
        fping.write_text(
            json.dumps(fping_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    else:
        (target / "fping" / "README.txt").unlink()

    provenance.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(clean_build_spec, "ROOT", tmp_path)

    with pytest.raises(CleanBuildLockError):
        clean_build_spec.validate_tool_sources()


def test_changelog_path_prefers_packaged_assets_and_keeps_source_fallback(tmp_path):
    base_dir = Path("dist") / "NetConsole" / "_internal"
    fallback = get_changelog_path(base_dir)

    assert fallback == base_dir / "netconsole" / "docs" / "changelog.md"

    source_base = tmp_path / "source"
    source_changelog = source_base / "docs" / "CHANGELOG.md"
    source_changelog.parent.mkdir(parents=True)
    source_changelog.write_text("source changes", encoding="utf-8")

    assert get_changelog_path(source_base) == source_changelog

    packaged_base = tmp_path / "_internal"
    packaged = packaged_base / "netconsole" / "assets" / "changelog.md"
    packaged.parent.mkdir(parents=True)
    packaged.write_text("changes", encoding="utf-8")

    assert get_changelog_path(packaged_base) == packaged


def test_clean_build_pyinstaller_output_is_clean_and_exe_smoke_runs():
    root = Path(__file__).resolve().parents[1]
    dist_root = root / "dist" / "_build" / "pyinstaller" / "dist"
    build_root = root / "dist" / "_build" / "pyinstaller" / "build"
    spec_root = root / "dist" / "_build" / "pyinstaller" / "spec"
    app_dist = dist_root / "NetConsoleBackend"
    build_env = os.environ.copy()
    existing_pythonpath = build_env.get("PYTHONPATH", "")
    build_env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(root / "src"), existing_pythonpath))
    )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.build.clean_build_spec",
            "--prepare",
            "--write-spec",
        ],
        cwd=root,
        env=build_env,
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(dist_root),
            "--workpath",
            str(build_root),
            str(spec_root / "NetConsoleBackend.spec"),
        ],
        cwd=root,
        env=build_env,
        check=True,
    )
    build_release.copy_release_tools(build_release.load_config(), app_dist)
    subprocess.run(
        [sys.executable, "-m", "scripts.build.clean_build_spec", "--validate"],
        cwd=root,
        env=build_env,
        check=True,
    )

    validate_dist_output(app_dist)
    assert not (app_dist / "docs").exists()
    assert not (app_dist / "tests").exists()
    assert not (app_dist / "project").exists()
    assert not (app_dist / "netconsole").exists()
    assert not (app_dist / "data").exists()
    assert not (app_dist / "runtime").exists()
    assert (app_dist / "_internal" / "netconsole").exists()
    assert (app_dist / "tools" / "windows-x64" / "fping" / "fping.exe").exists()
    assert (app_dist / "tools" / "windows-x64" / "iperf3" / "iperf3.exe").exists()
    assert (app_dist / "_internal" / "netconsole" / "assets" / "changelog.md").exists()
    assert not (app_dist / "_internal" / "netconsole" / "docs").exists()

    env = os.environ.copy()
    env["NETCONSOLE_SMOKE_TEST"] = "1"
    subprocess.run(
        [str(app_dist / "NetConsoleBackend.exe")],
        cwd=app_dist,
        env=env,
        check=True,
        timeout=20,
    )


def test_packaged_smokes_use_a_unique_isolated_data_root(tmp_path, monkeypatch) -> None:
    smoke_base = tmp_path / "NetConsoleTestData"
    calls: list[dict[str, str]] = []
    contract_roots: list[Path] = []

    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v1")
    monkeypatch.setattr(build_release, "_smoke_data_root_base", lambda: smoke_base)
    monkeypatch.setattr(
        build_release,
        "run",
        lambda _command, **kwargs: calls.append(dict(kwargs["env"])),
    )
    monkeypatch.setattr(
        build_release,
        "run_packaged_release_contract",
        lambda _exe, _cwd, *, data_root: contract_roots.append(data_root),
    )

    build_release.run_packaged_smoke(tmp_path / "NetConsoleBackend.exe", tmp_path)

    assert len(calls) == 3
    assert len(contract_roots) == 1
    roots = [Path(env["NETCONSOLE_DATA_ROOT"]) for env in calls] + contract_roots
    assert all(root.is_relative_to(smoke_base) and root != smoke_base for root in roots)
    assert all(env["NETCONSOLE_RUNTIME_MODE"] == "test" for env in calls)
    assert all(env["NETCONSOLE_STORAGE_MODE"] == "isolated_test" for env in calls)
    assert all(env["NETCONSOLE_PROJECT_ROOT"] == str(build_release.REPOSITORY_ROOT) for env in calls)
    assert all(not root.exists() for root in roots)


def test_packaged_v2_smoke_uses_the_native_contract(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NETCONSOLE_RENDERER_PROFILE", "v2-product")
    smoke_base = tmp_path / "NetConsoleTestData"
    monkeypatch.setattr(build_release, "_smoke_data_root_base", lambda: smoke_base)
    calls = []
    monkeypatch.setattr(
        build_release, "run_packaged_v2_smoke", lambda *args: calls.append(args)
    )
    exe = tmp_path / "NetConsoleBackend.exe"

    build_release.run_packaged_smoke(exe, tmp_path)

    (called_exe, called_cwd, root), = calls
    assert called_exe == exe
    assert called_cwd == tmp_path
    assert root.is_relative_to(smoke_base) and root != smoke_base
    assert not root.exists()


def test_packaged_release_contract_uses_an_isolated_data_root(tmp_path, monkeypatch) -> None:
    smoke_base = tmp_path / "NetConsoleTestData"
    calls: list[dict[str, str]] = []

    monkeypatch.setattr(build_release, "_smoke_data_root_base", lambda: smoke_base)
    monkeypatch.setattr(
        build_release,
        "run",
        lambda _command, **kwargs: calls.append(dict(kwargs["env"])),
    )

    build_release.run_packaged_release_contract(tmp_path / "NetConsoleBackend.exe", tmp_path)

    assert len(calls) == 1
    environment = calls[0]
    root = Path(environment["NETCONSOLE_DATA_ROOT"])
    assert root.is_relative_to(smoke_base) and root != smoke_base
    assert environment["NETCONSOLE_RUNTIME_MODE"] == "test"
    assert environment["NETCONSOLE_STORAGE_MODE"] == "isolated_test"
    assert environment["NETCONSOLE_RELEASE_CONTRACT_SMOKE_TEST"] == "1"
    assert not root.exists()
