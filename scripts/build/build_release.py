from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from netconsole.core.feature_flags import (
    PACKAGED_CORE_FEATURE_IDS,
    PACKAGED_ENABLED_ONLY_FEATURE_IDS,
    PACKAGED_FULL_REQUIRED_FEATURE_IDS,
    FeatureGate,
    engineer_package_enabled,
    install_runtime_feature_files,
    load_profile,
    profiles_dir,
    resolve_customer_unlock_password,
)
from netconsole.core.feature_registry import FeatureStatus, list_features
from netconsole.core.runtime_environment import test_data_root_base
from netconsole.services.tool_smoke_test import run_tool_smoke_tests
from scripts.build import clean_build_spec
from scripts.build.build_metadata import (
    BUILD_METADATA_ENV,
    BuildMetadataError,
    collect_build_metadata,
    encode_build_metadata,
)
from scripts.build.build_config import BuildConfig, backend_build_version, load_config
from scripts.build.check_runtime_deps import check_locked_environment
from scripts.build.web_frontend_meta import (
    RENDERER_PROFILE_ENV,
    renderer_build_command,
    renderer_build_mode,
    renderer_build_version,
    validate_web_frontend_meta,
)


BACKENDS = ("pyinstaller",)
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BUILD_EDITIONS = ("internal", "customer", "engineer", "both", "all")
BACKEND_ALLOWED_RELEASE_ITEMS = frozenset(
    {"NetConsoleBackend.exe", "_internal", "tools"}
)
EDITION_STAGING_ALLOWED_ITEMS = BACKEND_ALLOWED_RELEASE_ITEMS | {"runtime"}
FORBIDDEN_RELEASE_DIR_NAMES = frozenset({"docs", "tests", "project", "netconsole"})


class BuildError(RuntimeError):
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Build NetConsole release artifacts")
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument(
        "--skip-install", action="store_true", help="do not install build dependencies"
    )
    parser.add_argument(
        "--no-smoke-test",
        action="store_true",
        help="skip source and packaged smoke tests",
    )
    parser.add_argument(
        "--no-zip", action="store_true", help="do not create release zip"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print command plan without compiling"
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help="require a clean Git worktree and embed release build metadata",
    )
    args = parser.parse_args()

    try:
        config = load_config()
        validate_config(config)
        build_metadata = collect_build_metadata(
            config.root,
            app_version=config.app_version,
            release=args.release,
            published=os.environ.get("NETCONSOLE_PUBLISHED") == "1",
        )
        clean_build_spec.set_build_metadata(build_metadata)
        print(f"APP_NAME={config.app_name}")
        print(f"APP_VERSION={config.app_version}")
        print(f"BACKEND={args.backend}")
        print(f"SOURCE_GIT_HEAD={build_metadata['git_commit_full']}")
        print(f"BUILD_TIME_UTC={build_metadata['build_time_utc']}")
        print(f"BUILD_DIRTY={str(build_metadata['build_dirty']).lower()}")
        print(f"BUILD_NUMBER={build_metadata['build_number']}")
        print(f"PUBLISHED={str(build_metadata['published']).lower()}")
        if args.dry_run:
            print_command_plan(config)
            return 0
        if not args.skip_install:
            install_dependencies(args.backend)
        preflight(
            config,
            smoke_test=not args.no_smoke_test,
            build_metadata=build_metadata,
        )
        build_pyinstaller(
            config,
            smoke_test=not args.no_smoke_test,
            make_zip=not args.no_zip,
        )
        assert_root_clean(config.root)
        validate_release_version_tree(config.release_version_dir)
        return 0
    except (BuildError, BuildMetadataError) as exc:
        print("BUILD FAILED")
        print(str(exc))
        return 1


def validate_config(config: BuildConfig, *, editions: tuple[str, ...] = ()) -> None:
    missing = [
        path
        for path in (
            config.entry_file,
            config.icon_file,
            config.changelog_file,
            config.tools_dir,
            config.root / "src" / "netconsole" / "assets" / "open_source_notices.json",
            config.root / "src" / "netconsole" / "assets" / "THIRD_PARTY_COMPONENTS.md",
            config.root / "src" / "netconsole" / "assets" / "IPOP_v4.1_notice.md",
            config.root / "resources" / "device_compatibility_profiles.json",
            *config.required_tool_files,
        )
        if not path.exists()
    ]
    if missing:
        raise BuildError(
            "Missing required build input:\n" + "\n".join(str(path) for path in missing)
        )
    if config.app_version != backend_build_version():
        raise BuildError(f"Backend version does not match the build profile: {config.app_version}")


def install_dependencies(backend: str) -> None:
    if backend != "pyinstaller":
        raise BuildError(f"Unsupported Python backend builder: {backend}")
    run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            "requirements.txt",
            "-c",
            "constraints.txt",
        ]
    )


def preflight(
    config: BuildConfig,
    *,
    smoke_test: bool,
    build_metadata: dict[str, object] | None = None,
) -> None:
    locked_environment = check_locked_environment(
        config.root / "requirements-build.txt",
        config.root / "constraints.txt",
    )
    for message in locked_environment.messages:
        print(message)
    if not locked_environment.ok:
        raise BuildError("构建环境与 constraints.txt 不一致")
    clean_build_spec.validate_tool_sources()
    build_desktop_renderer(config, build_metadata=build_metadata)
    if smoke_test:
        print("[check] source external tools")
        for result in run_tool_smoke_tests():
            first_line = next(
                (line.strip() for line in result.output.splitlines() if line.strip()),
                "OK",
            )
            print(f"[OK] {result.name}: {first_line}")


def build_desktop_renderer(
    config: BuildConfig,
    *,
    build_metadata: dict[str, object] | None = None,
) -> None:
    pnpm = shutil.which("pnpm.cmd") or shutil.which("pnpm")
    if pnpm is None:
        raise BuildError(
            "未找到 pnpm，无法构建 Desktop Renderer；请先安装 Node.js/pnpm 并执行 pnpm install。"
        )
    if not (config.renderer_dir / "node_modules").is_dir():
        raise BuildError(
            "apps/desktop_renderer/node_modules 不存在；请先在 apps/desktop_renderer 执行 pnpm install --frozen-lockfile。"
        )
    env = os.environ.copy()
    metadata = build_metadata or collect_build_metadata(
        config.root,
        app_version=config.app_version,
        release=False,
    )
    env[BUILD_METADATA_ENV] = encode_build_metadata(metadata)
    renderer_profile = env.get(RENDERER_PROFILE_ENV)
    run(
        renderer_build_command(pnpm, profile=renderer_profile),
        cwd=config.renderer_dir,
        env=env,
    )
    try:
        validate_web_frontend_meta(
            config.renderer_dir / "dist",
            expected_version=renderer_build_version(
                config.app_version, profile=renderer_profile
            ),
            expected_commit=str(metadata["git_commit_full"]),
            expected_build_time=str(metadata["build_time_utc"]),
            expected_dirty=bool(metadata["build_dirty"]),
        )
    except ValueError as exc:
        raise BuildError(str(exc)) from exc


def build_pyinstaller(config: BuildConfig, *, smoke_test: bool, make_zip: bool) -> Path:
    build_root = config.backend_build_dir("pyinstaller")
    release_root = config.backend_release_dir("pyinstaller")
    dist_root = build_root / "dist"
    app_dist = dist_root / "NetConsoleBackend"
    clean_backend_dirs(build_root, release_root)

    clean_build_spec.write_spec()
    command = pyinstaller_command(config)
    env = os.environ.copy()
    env[BUILD_METADATA_ENV] = encode_build_metadata(clean_build_spec.require_build_metadata())
    run(command, env=env)
    copy_release_tools(config, app_dist)
    clean_build_spec.validate_dist()
    final_app = release_root / "NetConsoleBackend"
    validate_payload_source(app_dist, BACKEND_ALLOWED_RELEASE_ITEMS)
    copy_tree(app_dist, final_app)
    validate_release_app_dir(final_app, BACKEND_ALLOWED_RELEASE_ITEMS)
    if smoke_test:
        run_packaged_smoke(final_app / "NetConsoleBackend.exe", final_app)
    if make_zip:
        zip_directory(
            final_app,
            config.zip_path("pyinstaller"),
            release_root,
            BACKEND_ALLOWED_RELEASE_ITEMS,
        )
        validate_zip_file(config.zip_path("pyinstaller"))
    validate_release_app_dir(final_app, BACKEND_ALLOWED_RELEASE_ITEMS)
    print("PyInstaller output:", final_app / "NetConsoleBackend.exe")
    return final_app


def create_edition_releases(
    config: BuildConfig,
    payload: Path,
    build_editions: str,
    *,
    feature_profile: str | None,
    make_zip: bool,
    admin_unlock_password: str | None = None,
) -> None:
    resolved_customer_password = (
        resolve_customer_unlock_password(admin_unlock_password).value
        if "customer" in selected_editions(build_editions)
        else None
    )
    for edition in selected_editions(build_editions):
        profile = feature_profile or (
            "full" if edition in {"internal", "engineer"} else "customer"
        )
        destination = config.release_version_dir / edition
        remove_tree(destination)
        copy_tree(payload, destination)
        remove_copied_zip_files(destination)
        unlock_password = resolved_customer_password if edition == "customer" else None
        install_runtime_feature_files(
            destination,
            edition=edition,
            profile=profile,
            admin_unlock_password=unlock_password,
        )
        validate_embedded_feature_gate(destination, edition=edition, profile=profile)
        validate_release_app_dir(destination, EDITION_STAGING_ALLOWED_ITEMS)
        validate_release_fping(destination)
        validate_no_ipop_artifacts(destination)
        run_packaged_release_contract(
            destination / "NetConsoleBackend.exe", destination
        )
        if make_zip:
            zip_path = (
                config.release_version_dir
                / f"{config.app_name}_{config.app_version}_{edition}.zip"
            )
            zip_directory(
                destination,
                zip_path,
                destination,
                EDITION_STAGING_ALLOWED_ITEMS,
            )
            validate_zip_file(zip_path)
        validate_release_app_dir(destination, EDITION_STAGING_ALLOWED_ITEMS)
        print(f"{edition.title()} output:", destination / "NetConsoleBackend.exe")


def selected_editions(value: str) -> tuple[str, ...]:
    if value == "all":
        return ("internal", "customer", "engineer")
    if value == "both":
        editions = ["internal", "customer"]
        if engineer_package_enabled():
            editions.append("engineer")
        return tuple(editions)
    return (value,)


def remove_copied_zip_files(destination: Path) -> None:
    for zip_path in destination.glob("*.zip"):
        zip_path.unlink()


def validate_embedded_feature_gate(
    destination: Path, *, edition: str, profile: str
) -> None:
    gate = FeatureGate(destination, packaged_runtime=True)
    if (
        gate.build_info.get("edition") != edition
        or gate.build_info.get("feature_profile") != profile
    ):
        raise BuildError(
            f"FeatureGate build info mismatch for {destination}: {gate.build_info}"
        )
    runtime = destination / "runtime"
    hidden_runtime = destination / ".runtime_feature_gate_validation"
    if hidden_runtime.exists():
        shutil.rmtree(hidden_runtime)
    if runtime.exists():
        runtime.rename(hidden_runtime)
    try:
        embedded_gate = FeatureGate(destination, packaged_runtime=True)
        if (
            embedded_gate.build_info.get("edition") != edition
            or embedded_gate.build_info.get("feature_profile") != profile
        ):
            raise BuildError(
                f"Embedded FeatureGate fallback mismatch for {destination}: {embedded_gate.build_info}"
            )
        if profile == "customer":
            validate_customer_feature_gate(embedded_gate)
        validate_packaged_core_features(embedded_gate)
        embedded_flags = (
            destination
            / "_internal"
            / "netconsole"
            / "assets"
            / "runtime"
            / "feature_flags.json"
        )
        hidden_flags = embedded_flags.with_suffix(".json.validation")
        embedded_flags.rename(hidden_flags)
        try:
            fallback_gate = FeatureGate(destination, packaged_runtime=True)
            validate_packaged_core_features(fallback_gate)
        finally:
            hidden_flags.rename(embedded_flags)
    finally:
        if hidden_runtime.exists():
            if runtime.exists():
                shutil.rmtree(runtime)
            hidden_runtime.rename(runtime)


def validate_customer_feature_gate(gate: FeatureGate) -> None:
    for feature_id in ("internal.feature_switch",):
        if gate.is_visible(feature_id) or gate.is_enabled(feature_id):
            raise BuildError(f"Customer build exposes {feature_id}")
    expected = load_profile(profiles_dir() / "customer.json", "customer")
    for feature_id, state in expected.items():
        if gate.is_visible(feature_id) is not state["visible"]:
            raise BuildError(f"Customer build visibility mismatch: {feature_id}")
        if gate.is_enabled(feature_id) is not state["enabled"]:
            raise BuildError(f"Customer build enabled state mismatch: {feature_id}")
        if gate.is_in_client_package(feature_id) is not state["client_package"]:
            raise BuildError(f"Customer build delivery state mismatch: {feature_id}")
    for item in list_features():
        if item.internal_only and (
            gate.is_visible(item.feature_id) or gate.is_enabled(item.feature_id)
        ):
            raise BuildError(
                f"Customer build exposes internal-only feature: {item.feature_id}"
            )


def validate_packaged_core_features(gate: FeatureGate) -> None:
    required_visible = (
        PACKAGED_CORE_FEATURE_IDS
        if gate.profile == "customer"
        else PACKAGED_FULL_REQUIRED_FEATURE_IDS
    )
    for feature_id in required_visible:
        if not gate.is_visible(feature_id) or not gate.is_enabled(feature_id):
            raise BuildError(f"Packaged build disables production feature: {feature_id}")
    if gate.profile != "customer":
        for feature_id in PACKAGED_ENABLED_ONLY_FEATURE_IDS:
            if not gate.is_enabled(feature_id):
                raise BuildError(f"Packaged build disables hidden production capability: {feature_id}")
    for item in list_features():
        if item.internal_only or item.status in {
            FeatureStatus.DISABLED,
            FeatureStatus.HIDDEN,
            FeatureStatus.DEVELOPMENT,
        }:
            if gate.is_visible(item.feature_id) or gate.is_enabled(item.feature_id):
                raise BuildError(f"Packaged build exposes restricted feature: {item.feature_id}")


def pyinstaller_command(config: BuildConfig) -> list[str]:
    return [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(config.backend_build_dir("pyinstaller") / "dist"),
        "--workpath",
        str(config.backend_build_dir("pyinstaller") / "build"),
        str(
            config.backend_build_dir("pyinstaller") / "spec" / "NetConsoleBackend.spec"
        ),
    ]


def print_command_plan(config: BuildConfig) -> None:
    print(subprocess.list2cmdline(pyinstaller_command(config)))


def clean_backend_dirs(build_root: Path, release_root: Path) -> None:
    remove_tree(build_root)
    remove_tree(release_root)
    build_root.mkdir(parents=True, exist_ok=True)
    release_root.mkdir(parents=True, exist_ok=True)


def remove_tree(path: Path) -> None:
    if not path.exists():
        return
    root = load_config().root.resolve()
    resolved = path.resolve()
    if root not in resolved.parents:
        raise BuildError(f"Refusing to remove path outside project root: {path}")
    shutil.rmtree(resolved)


def copy_tree(source: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)


def copy_release_tools(config: BuildConfig, release_root: Path) -> None:
    destination = release_root / "tools" / "windows-x64"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for tool_name in ("fping", "iperf3"):
        shutil.copytree(
            config.tools_dir / "windows-x64" / tool_name,
            destination / tool_name,
            ignore=shutil.ignore_patterns("__pycache__", "*.py", "*.pyc", "*.pyo"),
        )
    validate_no_ipop_artifacts(release_root)


def validate_no_ipop_artifacts(root: Path) -> None:
    if not root.exists():
        return
    forbidden: list[Path] = []
    for directory, dir_names, file_names in os.walk(root):
        base = Path(directory)
        for name in (*dir_names, *file_names):
            path = base / name
            relative_parts = {part.casefold() for part in path.relative_to(root).parts}
            if path.name.casefold() == "ipop.exe" or "ipop" in relative_parts:
                forbidden.append(path)
    if forbidden:
        detail = "\n".join(str(path) for path in forbidden[:20])
        raise BuildError(
            f"检测到未经确认可再分发的第三方工具 IPOP.EXE，已停止构建发布包。\n{detail}"
        )


def validate_release_fping(release_root: Path) -> None:
    fping_dir = release_root / "tools" / "windows-x64" / "fping"
    exe = fping_dir / "fping.exe"
    dlls = list(fping_dir.glob("*.dll"))
    if not exe.is_file():
        raise BuildError(f"Release is missing fping.exe: {exe}")
    if not dlls:
        raise BuildError(f"Release is missing fping runtime DLLs: {fping_dir}")


def run_packaged_smoke(exe: Path, cwd: Path) -> None:
    with _temporary_smoke_data_root("netconsole-backend-smoke-") as data_root:
        if renderer_build_mode() == "v2-product":
            run_packaged_v2_smoke(exe, cwd, Path(data_root))
            return
        for marker in (
            "NETCONSOLE_SMOKE_TEST",
            "NETCONSOLE_RUNTIME_SMOKE_TEST",
            "NETCONSOLE_TOOL_SMOKE_TEST",
        ):
            env = _smoke_environment(Path(data_root))
            env[marker] = "1"
            run([str(exe)], cwd=cwd, env=env, timeout=30)
        run_packaged_release_contract(exe, cwd, data_root=Path(data_root))


def run_packaged_v2_smoke(exe: Path, cwd: Path, data_root: Path) -> None:
    env = _smoke_environment(data_root)
    native_env = env | {
        "NETCONSOLE_RUNTIME_MODE": "desktop-packaged",
        "NETCONSOLE_STORAGE_MODE": "persistent",
        "NETCONSOLE_DEV_REAL_DATA": "0",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }

    def probe(
        command: str, status: int, marker: bytes = b"", *, native_pipe: bool = False
    ) -> None:
        try:
            result = subprocess.run(
                [str(exe), command],
                cwd=cwd,
                env=native_env if native_pipe else env,
                # An empty object fails both managed protocols before reading any enrollment.
                input=b"{}\n" if native_pipe else b"",
                capture_output=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BuildError(f"V2 Backend smoke could not run {command}") from exc
        if result.returncode != status or marker not in result.stdout + result.stderr:
            raise BuildError(
                f"V2 Backend smoke failed for {command}: exit={result.returncode}, "
                f"stdout={result.stdout!r}, stderr={result.stderr!r}"
            )

    probe("--v2-product-child", 1, b'"event":"startup-blocked"', native_pipe=True)
    probe("--v2-product-first-run", 1, b'"event":"failed"', native_pipe=True)
    probe(
        "--v2-quick-ping-prepare", 1,
        b"NETCONSOLE_V2_QUICK_PING_PREPARATION_REQUIRES_LOCAL_OPERATOR",
    )
    probe("--v2-syslog-prepare", 1)
    probe(
        "--v2-syslog-settings-prepare", 1,
        b"NETCONSOLE_V2_SYSLOG_SETTINGS_REQUIRES_LOCAL_OPERATOR",
    )
    probe(
        "--v2-static-import-prepare", 1,
        b"NETCONSOLE_V2_STATIC_IMPORT_PREPARE_REQUIRES_LOCAL_OPERATOR",
    )
    probe("--export-worker", 2, b"required: --job")
    for command in (
        "--electron-backend", "--migrate-data-root", "--background-worker", "--export-worker-job",
    ):
        probe(command, 2, b"NETCONSOLE_V2_BACKEND_REQUIRES_PRODUCT_COMMAND")
    print("[OK] Frozen V2 Product and Setup admission, operator commands, and Export Worker dispatch")


def run_packaged_release_contract(
    exe: Path, cwd: Path, *, data_root: Path | None = None
) -> None:
    if data_root is None:
        with _temporary_smoke_data_root("netconsole-backend-contract-") as temporary_data_root:
            run_packaged_release_contract(exe, cwd, data_root=Path(temporary_data_root))
        return
    env = _smoke_environment(data_root)
    env["NETCONSOLE_RELEASE_CONTRACT_SMOKE_TEST"] = "1"
    run([str(exe)], cwd=cwd, env=env, timeout=30)


def _temporary_smoke_data_root(prefix: str) -> tempfile.TemporaryDirectory[str]:
    """Create release smoke storage without consulting or touching real data."""

    if os.name == "nt":
        base = _smoke_data_root_base()
        base.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix=prefix, dir=base)
    return tempfile.TemporaryDirectory(prefix=prefix)


def _smoke_data_root_base() -> Path:
    return test_data_root_base(repository_root=REPOSITORY_ROOT)


def _smoke_environment(data_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["NETCONSOLE_PROJECT_ROOT"] = str(REPOSITORY_ROOT)
    env["NETCONSOLE_DATA_ROOT"] = str(data_root)
    env["NETCONSOLE_RUNTIME_MODE"] = "test"
    env["NETCONSOLE_STORAGE_MODE"] = "isolated_test"
    return env


def validate_payload_source(source: Path, allowed_items: frozenset[str]) -> None:
    if not source.exists():
        raise BuildError(f"Release payload source does not exist: {source}")
    config = load_config()
    resolved = source.resolve()
    forbidden_sources = {config.root.resolve(), (config.root / "project").resolve()}
    if resolved in forbidden_sources:
        raise BuildError(
            f"Refusing to package source tree as release payload: {source}"
        )
    validate_release_app_dir(source, allowed_items)


def zip_directory(
    source: Path, destination: Path, base_dir: Path, allowed_items: frozenset[str]
) -> None:
    if destination.exists():
        destination.unlink()
    validate_payload_source(source, allowed_items)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in iter_allowed_payload_paths(source, allowed_items):
            if path == destination:
                continue
            arcname = path.relative_to(base_dir).as_posix()
            if path.is_dir():
                archive.write(path, arcname.rstrip("/") + "/")
            else:
                archive.write(path, arcname)


def iter_allowed_payload_paths(
    source: Path, allowed_items: frozenset[str]
) -> list[Path]:
    paths: list[Path] = []
    for name in sorted(allowed_items):
        path = source / name
        if not path.exists():
            continue
        paths.extend(iter_payload_path(path))
    return paths


def iter_payload_path(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    children = sorted(path.iterdir(), key=lambda item: item.as_posix().lower())
    paths = [path]
    for child in children:
        paths.extend(iter_payload_path(child))
    return paths


def validate_release_app_dir(app_dir: Path, allowed_items: frozenset[str]) -> None:
    if not app_dir.exists():
        raise BuildError(f"Release app directory does not exist: {app_dir}")
    unexpected = sorted(
        path.name
        for path in app_dir.iterdir()
        if path.name not in allowed_items and not path.name.endswith(".zip")
    )
    if unexpected:
        raise BuildError(f"Unexpected release items in {app_dir}: {unexpected}")
    validate_no_ipop_artifacts(app_dir)
    forbidden = find_forbidden_release_dirs(app_dir)
    if forbidden:
        raise BuildError(
            "Forbidden release directories found:\n"
            + "\n".join(str(path) for path in forbidden)
        )


def validate_release_version_tree(version_dir: Path) -> None:
    if not version_dir.exists():
        return
    validate_no_ipop_artifacts(version_dir)
    forbidden = find_forbidden_release_dirs(version_dir)
    if forbidden:
        raise BuildError(
            "Forbidden release directories found under release version directory:\n"
            + "\n".join(str(path) for path in forbidden)
        )


def find_forbidden_release_dirs(root: Path) -> list[Path]:
    forbidden: list[Path] = []
    for path in iter_directories(root):
        if path.name not in FORBIDDEN_RELEASE_DIR_NAMES:
            continue
        relative = path.relative_to(root).parts
        if path.name == "netconsole" and _is_internal_netconsole_dir(
            tuple(part.lower() for part in relative)
        ):
            continue
        forbidden.append(path)
    return forbidden


def iter_directories(root: Path) -> list[Path]:
    if not root.exists():
        return []
    directories: list[Path] = []
    for child in sorted(root.iterdir(), key=lambda item: item.as_posix().lower()):
        if not child.is_dir():
            continue
        directories.append(child)
        directories.extend(iter_directories(child))
    return directories


def validate_zip_file(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "r") as archive:
        forbidden = []
        for name in archive.namelist():
            parts = tuple(part for part in Path(name).parts if part not in {"", "."})
            lowered = tuple(part.lower() for part in parts)
            if "ipop" in lowered or (lowered and lowered[-1] == "ipop.exe"):
                raise BuildError(
                    "检测到未经确认可再分发的第三方工具 IPOP.EXE，已停止构建发布包。"
                )
            effective = _strip_zip_app_root(lowered)
            if any(part in FORBIDDEN_RELEASE_DIR_NAMES for part in effective):
                if _is_under_internal_netconsole(effective) and not any(
                    part in {"docs", "tests", "project"} for part in effective
                ):
                    continue
                forbidden.append(name)
        if forbidden:
            raise BuildError(
                "Forbidden release zip entries found:\n" + "\n".join(forbidden)
            )


def _strip_zip_app_root(parts: tuple[str, ...]) -> tuple[str, ...]:
    if (
        len(parts) >= 2
        and parts[0] in {"netconsole", "netconsolebackend"}
        and parts[1]
        in {
            "netconsolebackend.exe",
            "_internal",
            "runtime",
            "tools",
        }
    ):
        return parts[1:]
    return parts


def _is_internal_netconsole_dir(parts: tuple[str, ...]) -> bool:
    return bool(len(parts) >= 2 and parts[-2:] == ("_internal", "netconsole"))


def _is_under_internal_netconsole(parts: tuple[str, ...]) -> bool:
    return any(
        parts[index : index + 2] == ("_internal", "netconsole")
        for index in range(max(0, len(parts) - 1))
    )


def assert_root_clean(root: Path) -> None:
    forbidden = [
        root / "build",
        root / "release",
        *root.glob("*.spec"),
        *root.glob("*.exe"),
        *root.glob("*.zip"),
        root / "build_meta.env",
    ]
    dirty = [path for path in forbidden if path.exists()]
    if dirty:
        raise BuildError(
            "Forbidden build artifact exists in project root:\n"
            + "\n".join(str(path) for path in dirty)
        )


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> None:
    print(subprocess.list2cmdline(cmd))
    try:
        subprocess.run(
            cmd,
            cwd=cwd or Path(__file__).resolve().parents[2],
            env=env,
            check=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as exc:
        raise BuildError(
            f"Command failed with exit code {exc.returncode}: {subprocess.list2cmdline(cmd)}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BuildError(f"Command timed out: {subprocess.list2cmdline(cmd)}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
