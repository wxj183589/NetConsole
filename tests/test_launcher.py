from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.launcher import launcher
from netconsole.launcher.runtime_supervisor import RuntimeSupervisor


class _FakeRuntime:
    instances: list[_FakeRuntime] = []

    def __init__(self, host_mode, *, paths, host, port):
        self.host_mode = host_mode
        self.paths = paths
        self.host = host
        self.port = port
        self.web_server = object()
        self.started = False
        self.stopped = False
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                frontend_root=Path("missing"),
                frontend_build_mismatch=False,
                frontend_build_id="",
                backend_build_id="test",
            )
        )
        _FakeRuntime.instances.append(self)

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:12345"

    def start(self) -> bool:
        self.started = True
        return True

    def wait(self) -> int:
        return 0

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture(autouse=True)
def _reset_fake_runtime() -> None:
    _FakeRuntime.instances.clear()


def test_parse_launch_options_defaults_to_server_diagnostics() -> None:
    options = launcher.parse_launch_options([])

    assert options.mode == "server"
    assert options.host == "127.0.0.1"
    assert options.port == 8000


@pytest.mark.parametrize("removed_mode", ["auto", "qt", "web"])
def test_parse_launch_options_rejects_removed_product_modes(removed_mode: str) -> None:
    with pytest.raises(SystemExit):
        launcher.parse_launch_options(["--mode", removed_mode])


def test_parse_launch_options_rejects_invalid_port() -> None:
    with pytest.raises(SystemExit):
        launcher.parse_launch_options(["--port", "70000"])


@pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.10", "example.com"])
def test_parse_launch_options_rejects_non_loopback_host(host: str) -> None:
    with pytest.raises(SystemExit):
        launcher.parse_launch_options(["--mode", "server", "--host", host])


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "localhost", "::1"])
def test_parse_launch_options_accepts_loopback_host(host: str) -> None:
    assert launcher.parse_launch_options(["--mode", "server", "--host", host]).host == host


def test_help_exit_is_not_recorded_as_startup_failure(tmp_path: Path, monkeypatch) -> None:
    from netconsole import entrypoint

    monkeypatch.setattr(sys, "argv", ["NetConsole", "--help"])
    monkeypatch.setattr(entrypoint, "_runtime_log_dir", lambda: str(tmp_path))

    with pytest.raises(SystemExit) as raised:
        entrypoint.main()

    assert raised.value.code == 0
    assert not (tmp_path / "startup_error.log").exists()


def test_empty_python_entrypoint_dispatches_electron_desktop(capsys, monkeypatch) -> None:
    from netconsole import entrypoint
    from netconsole.launcher import electron_desktop

    monkeypatch.setattr(sys, "argv", ["NetConsole"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: False)
    calls: list[bool] = []
    monkeypatch.setattr(electron_desktop, "launch_electron_desktop", lambda: calls.append(True) or 0)

    assert entrypoint.main() == 0
    assert calls == [True]
    assert capsys.readouterr().err == ""


def test_empty_frozen_backend_entrypoint_rejects_standalone_launch(capsys, monkeypatch) -> None:
    from netconsole import entrypoint
    from netconsole.core import app_logger
    from netconsole.launcher import electron_desktop

    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    monkeypatch.setattr(
        electron_desktop,
        "launch_electron_desktop",
        lambda: pytest.fail("冻结后端不得启动源码 Electron 开发链"),
    )
    events: list[tuple[str, str]] = []
    monkeypatch.setattr(app_logger, "log_error", lambda event, detail: events.append((event, detail)))
    dialogs: list[bool] = []
    monkeypatch.setattr(entrypoint, "_show_managed_backend_standalone_message", lambda: dialogs.append(True))

    assert entrypoint.main() == entrypoint.MANAGED_BACKEND_STANDALONE_EXIT_CODE
    assert events == [("MANAGED_BACKEND_STANDALONE_LAUNCH", entrypoint.MANAGED_BACKEND_STANDALONE_MESSAGE)]
    assert dialogs == [True]
    assert entrypoint.MANAGED_BACKEND_STANDALONE_MESSAGE in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["NetConsoleBackend.exe", "--mode", "server"],
        ["NetConsoleBackend.exe", "--mode=server"],
        ["NetConsoleBackend.exe", "--host", "127.0.0.1"],
        ["NetConsoleBackend.exe", "--port", "8000"],
    ],
)
def test_packaged_backend_rejects_all_standalone_launcher_arguments(monkeypatch, argv) -> None:
    from netconsole import entrypoint
    from netconsole.launcher import launcher

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    rejections: list[bool] = []
    monkeypatch.setattr(
        entrypoint,
        "_reject_managed_backend_standalone_launch",
        lambda: rejections.append(True) or entrypoint.MANAGED_BACKEND_STANDALONE_EXIT_CODE,
    )
    monkeypatch.setattr(
        launcher,
        "launch",
        lambda _argv: pytest.fail("packaged Backend 不得进入 standalone launcher"),
    )

    assert entrypoint.main() == entrypoint.MANAGED_BACKEND_STANDALONE_EXIT_CODE
    assert rejections == [True]


def test_source_server_entrypoint_still_dispatches_to_launcher(monkeypatch) -> None:
    from netconsole import entrypoint
    from netconsole.launcher import launcher

    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "server", "--port", "8010"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: False)
    calls: list[list[str]] = []
    monkeypatch.setattr(launcher, "launch", lambda argv: calls.append(list(argv)) or 11)

    assert entrypoint.main() == 11
    assert calls == [["--mode", "server", "--port", "8010"]]


def test_packaged_backend_dispatches_installer_helpers_before_standalone_gate(monkeypatch) -> None:
    from netconsole import entrypoint

    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    validate_calls: list[list[str]] = []
    migrate_calls: list[list[str]] = []
    profile_calls: list[list[str]] = []
    mode_calls: list[list[str]] = []
    monkeypatch.setattr(
        entrypoint,
        "_validate_data_root_from_installer",
        lambda argv: validate_calls.append(list(argv)) or 13,
    )
    monkeypatch.setattr(
        entrypoint,
        "_migrate_data_root_from_installer",
        lambda argv: migrate_calls.append(list(argv)) or 17,
    )
    monkeypatch.setattr(
        entrypoint,
        "_collect_host_profile_from_installer",
        lambda argv: profile_calls.append(list(argv)) or 23,
    )
    monkeypatch.setattr(
        entrypoint,
        "_set_runtime_performance_mode_from_installer",
        lambda argv: mode_calls.append(list(argv)) or 29,
    )

    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--validate-data-root", "D:\\Data"])
    assert entrypoint.main() == 13
    monkeypatch.setattr(
        sys,
        "argv",
        ["NetConsoleBackend.exe", "--migrate-data-root", "--source", "D:\\Old", "--target", "E:\\New"],
    )
    assert entrypoint.main() == 17
    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--collect-host-profile", "D:\\Data"])
    assert entrypoint.main() == 23
    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--set-runtime-performance-mode", "D:\\Data", "standard"])
    assert entrypoint.main() == 29

    assert validate_calls == [["D:\\Data"]]
    assert migrate_calls == [["--source", "D:\\Old", "--target", "E:\\New"]]
    assert profile_calls == [["D:\\Data"]]
    assert mode_calls == [["D:\\Data", "standard"]]


@pytest.mark.parametrize(
    ("argv", "module_name", "function_name", "expected"),
    [
        (["NetConsoleBackend.exe", "--export-worker", "--job", "job.json"], "netconsole.export_worker", "main", ["--job", "job.json"]),
        (["NetConsoleBackend.exe", "--export-worker-job", "job.json"], "netconsole.export_worker", "main", ["--job", "job.json"]),
        (["NetConsoleBackend.exe", "--background-worker", "--job", "job.json"], "netconsole.background_worker", "main", ["--job", "job.json"]),
    ],
)
def test_packaged_backend_dispatches_worker_helpers_before_standalone_gate(
    monkeypatch,
    argv,
    module_name,
    function_name,
    expected,
) -> None:
    from importlib import import_module
    from netconsole import entrypoint

    module = import_module(module_name)
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    calls: list[list[str]] = []
    monkeypatch.setattr(module, function_name, lambda args: calls.append(list(args)) or 19)
    monkeypatch.setattr(sys, "argv", argv)

    assert entrypoint.main() == 19
    assert calls == [expected]


def test_frozen_backend_smoke_environment_still_exits_successfully(monkeypatch) -> None:
    from netconsole import entrypoint

    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    monkeypatch.setenv("NETCONSOLE_SMOKE_TEST", "1")
    monkeypatch.setattr(
        entrypoint,
        "_reject_managed_backend_standalone_launch",
        lambda: pytest.fail("smoke 模式不得进入后端单独启动提示"),
    )

    assert entrypoint.main() == 0


def test_electron_desktop_plan_uses_project_runtime_without_global_pnpm(tmp_path: Path) -> None:
    from netconsole.launcher.electron_desktop import build_electron_desktop_launch_plan

    desktop = tmp_path / "apps" / "desktop_electron"
    renderer = tmp_path / "apps" / "desktop_renderer"
    electron = desktop / "node_modules" / "electron" / "dist" / "electron.exe"
    for path in (
        desktop / "scripts" / "dev.mjs",
        electron,
        desktop / "node_modules" / "typescript" / "bin" / "tsc",
        renderer / "node_modules" / "vite" / "bin" / "vite.js",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    python = tmp_path / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")

    plan = build_electron_desktop_launch_plan(
        project_root=tmp_path,
        python_executable=python,
        environment={},
    )

    assert plan.executable == electron.resolve()
    assert plan.arguments == (str((desktop / "scripts" / "dev.mjs").resolve()),)
    assert plan.environment["ELECTRON_RUN_AS_NODE"] == "1"
    assert plan.environment["NETCONSOLE_PROJECT_ROOT"] == str(tmp_path.resolve())
    assert plan.environment["NETCONSOLE_PYTHON"] == str(python.resolve())


def test_electron_desktop_plan_accepts_explicit_node_override(tmp_path: Path) -> None:
    from netconsole.launcher.electron_desktop import build_electron_desktop_launch_plan

    desktop = tmp_path / "apps" / "desktop_electron"
    renderer = tmp_path / "apps" / "desktop_renderer"
    for path in (
        desktop / "scripts" / "dev.mjs",
        desktop / "node_modules" / "electron" / "dist" / "electron.exe",
        desktop / "node_modules" / "typescript" / "bin" / "tsc",
        renderer / "node_modules" / "vite" / "bin" / "vite.js",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    node = tmp_path / "node.exe"
    node.write_text("", encoding="utf-8")

    plan = build_electron_desktop_launch_plan(
        project_root=tmp_path,
        python_executable=python,
        environment={"NETCONSOLE_NODE": str(node), "ELECTRON_RUN_AS_NODE": "1"},
    )

    assert plan.executable == node.resolve()
    assert "ELECTRON_RUN_AS_NODE" not in plan.environment


def test_electron_desktop_plan_reports_missing_locked_dependencies(tmp_path: Path) -> None:
    from netconsole.launcher.electron_desktop import (
        ElectronDesktopLaunchError,
        build_electron_desktop_launch_plan,
    )

    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")

    with pytest.raises(ElectronDesktopLaunchError, match="pnpm install --frozen-lockfile"):
        build_electron_desktop_launch_plan(
            project_root=tmp_path,
            python_executable=python,
            environment={},
        )


def test_electron_desktop_launch_returns_process_exit_code(tmp_path: Path, monkeypatch) -> None:
    from netconsole.launcher import electron_desktop

    executable = tmp_path / "electron.exe"
    executable.write_text("", encoding="utf-8")
    plan = electron_desktop.ElectronDesktopLaunchPlan(
        executable=executable,
        arguments=("dev.mjs",),
        working_directory=tmp_path,
        environment={},
    )

    class FakeProcess:
        def wait(self, timeout=None):
            assert timeout is None
            return 17

    monkeypatch.setattr(electron_desktop, "build_electron_desktop_launch_plan", lambda: plan)
    monkeypatch.setattr(electron_desktop.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    assert electron_desktop.launch_electron_desktop() == 17


def test_electron_desktop_launch_reports_process_creation_failure(tmp_path: Path, monkeypatch, capsys) -> None:
    from netconsole.launcher import electron_desktop

    executable = tmp_path / "electron.exe"
    executable.write_text("", encoding="utf-8")
    plan = electron_desktop.ElectronDesktopLaunchPlan(
        executable=executable,
        arguments=("dev.mjs",),
        working_directory=tmp_path,
        environment={},
    )
    monkeypatch.setattr(electron_desktop, "build_electron_desktop_launch_plan", lambda: plan)

    def fail_to_start(*_args, **_kwargs):
        raise OSError("process unavailable")

    monkeypatch.setattr(electron_desktop.subprocess, "Popen", fail_to_start)

    assert electron_desktop.launch_electron_desktop() == 2
    assert "Electron 启动失败" in capsys.readouterr().err


def test_entrypoint_dispatches_packaged_electron_backend(monkeypatch) -> None:
    from netconsole import entrypoint
    from netconsole.backend import electron_runtime

    calls: list[list[str]] = []
    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--electron-backend", "--host", "127.0.0.1", "--port", "0"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    monkeypatch.setattr(electron_runtime, "main", lambda argv: calls.append(argv) or 7)

    assert entrypoint.main() == 7
    assert calls == [["--host", "127.0.0.1", "--port", "0"]]


@pytest.mark.parametrize("tail", [
    ["--confirm-register", "--source-name", "synthetic", "--device-id", "12", "--local-device-id", "13"],
    ["--allow-production-write"], [],
])
def test_entrypoint_collector_source_prepare_dispatches_before_legacy_flags(monkeypatch, tail) -> None:
    from netconsole import entrypoint

    expected = ["NetConsoleBackend.exe", "--v2-collector-source-prepare", *tail]
    calls = []
    monkeypatch.setattr(sys, "argv", expected)
    monkeypatch.delenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", raising=False)
    monkeypatch.setenv("NETCONSOLE_SMOKE_TEST", "1")

    def packaged_main():
        assert sys.argv == expected
        assert "NETCONSOLE_ALLOW_PRODUCTION_WRITE" not in os.environ
        calls.append(tail)
        return 9

    monkeypatch.setitem(sys.modules, "netconsole.backend.v2_product_collector_source_prepare", SimpleNamespace(
        packaged_main=packaged_main,
    ))
    assert entrypoint.main() == 9
    assert calls == [tail]


@pytest.mark.parametrize("tail", [["--confirm-prepare"], ["--confirm-prepare", "--allow-production-write"], []])
def test_entrypoint_native_launch_prepare_dispatches_before_legacy_flags(monkeypatch, tail) -> None:
    from netconsole import entrypoint

    # The operator CLI owns its strict frozen/interactive validation. Dispatch
    # every use of the exact command to it unchanged, before legacy flag handling.
    expected = ["NetConsoleBackend.exe", "--v2-native-launch-prepare", *tail]
    calls = []
    monkeypatch.setattr(sys, "argv", expected)
    monkeypatch.delenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", raising=False)
    monkeypatch.setenv("NETCONSOLE_SMOKE_TEST", "1")

    def packaged_main():
        assert sys.argv == expected
        assert "NETCONSOLE_ALLOW_PRODUCTION_WRITE" not in os.environ
        calls.append(tail)
        return 9

    monkeypatch.setitem(sys.modules, "netconsole.backend.v2_product_native_launch_prepare", SimpleNamespace(
        packaged_main=packaged_main,
    ))
    assert entrypoint.main() == 9
    assert calls == [tail]


def test_entrypoint_dispatches_only_packaged_v2_product_child(monkeypatch) -> None:
    from netconsole import entrypoint
    from netconsole.backend import v2_persistent_product_child

    calls = []
    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--v2-product-child"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: True)
    monkeypatch.setattr(
        v2_persistent_product_child,
        "packaged_main",
        lambda: calls.append((sys.stdin, sys.stdout)) or 9,
    )

    assert entrypoint.main() == 9
    assert calls == [(sys.stdin, sys.stdout)]


def test_entrypoint_rejects_v2_product_child_from_source_runtime(monkeypatch) -> None:
    from netconsole import entrypoint

    monkeypatch.setattr(sys, "argv", ["python.exe", "--v2-product-child"])
    monkeypatch.setattr(entrypoint, "is_packaged_runtime", lambda: False)

    assert entrypoint.main() == 1


def test_server_mode_uses_requested_loopback_bind(tmp_path: Path, monkeypatch) -> None:
    import netconsole.launcher.runtime_supervisor as supervisor_module

    monkeypatch.setattr(supervisor_module, "RuntimeSupervisor", _FakeRuntime)
    monkeypatch.setattr(launcher, "_log_frontend_status", lambda runtime: None)

    result = launcher._launch_once(launcher.LaunchOptions("server", "127.0.0.2", 9000), PathResolver(tmp_path))

    runtime = _FakeRuntime.instances[0]
    assert result == 0
    assert runtime.host_mode is RuntimeMode.SERVER
    assert runtime.host == "127.0.0.2"
    assert runtime.port == 9000
    assert runtime.stopped is True


def test_single_instance_guard_rejects_second_owner(tmp_path: Path) -> None:
    first = launcher.SingleInstanceGuard(tmp_path / "launcher.lock")
    second = launcher.SingleInstanceGuard(tmp_path / "launcher.lock")
    try:
        assert first.acquire() is True
        assert second.acquire() is False
    finally:
        first.release()
        second.release()


def test_launcher_and_api_factory_import_without_pyside6(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    code = """
import builtins
import sys
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'PySide6' or name.startswith('PySide6.'):
        raise AssertionError(name)
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
import netconsole.backend.api.main as api_main
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.launcher.launcher import parse_launch_options
from netconsole.launcher.runtime_supervisor import RuntimeSupervisor
assert parse_launch_options(['--mode', 'server']).mode == 'server'
RuntimeSupervisor(RuntimeMode.SERVER, paths=PathResolver(), port=None)
RuntimeSupervisor(RuntimeMode.DESKTOP, paths=PathResolver(), port=None)
assert not hasattr(api_main, 'app')
assert not any(name == 'PySide6' or name.startswith('PySide6.') for name in sys.modules)
print('qt_imported=false')
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root / "src")
    env["NETCONSOLE_DATA_ROOT"] = str(tmp_path / "data")

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "qt_imported=false" in result.stdout


def test_runtime_supervisor_starts_health_endpoint_and_stops(tmp_path: Path) -> None:
    runtime = RuntimeSupervisor(RuntimeMode.SERVER, paths=PathResolver(tmp_path), port=None)
    try:
        assert runtime.start() is True
        with urllib.request.urlopen(f"{runtime.base_url}/api/health", timeout=5) as response:
            assert response.status == 200
        assert runtime.web_server.thread_alive is True
    finally:
        runtime.stop()

    assert runtime.web_server.thread_alive is False

@pytest.mark.parametrize("command,module,tail", [
    ("--v2-quick-ping-completion-stage", "v2_product_quick_ping_completion_stage", ["--stage-completion"]),
    ("--v2-quick-ping-history-approve", "v2_product_quick_ping_history_approve", ["--stage-history"]),
    ("--v2-heartbeat-history-prepare", "v2_product_heartbeat_history_prepare", ["--confirm-history"]),
    ("--v2-catalog-write-prepare", "v2_product_catalog_write_prepare", ["--confirm-prepare"]),
    ("--v2-catalog-write-prepare", "v2_product_catalog_write_prepare", ["--allow-production-write"]),
    ("--v2-heartbeat-prepare", "v2_product_heartbeat_prepare", ["--confirm-run"]),
    ("--v2-syslog-settings-prepare", "v2_product_syslog_settings_prepare", ["--confirm-save"]),
    ("--v2-syslog-prepare", "v2_product_syslog_prepare", ["--prepare-evidence"]),
    ("--v2-syslog-prepare", "v2_product_syslog_prepare", ["--allow-production-write"]),
    ("--v2-syslog-projection", "v2_product_syslog_projection", ["--confirm-projection"]),
    ("--v2-syslog-projection", "v2_product_syslog_projection", []),
])
def test_entrypoint_syslog_operator_commands_precede_legacy(monkeypatch, command, module, tail):
    from netconsole import entrypoint

    expected = ["NetConsoleBackend.exe", command, *tail]
    calls = []
    monkeypatch.setattr(sys, "argv", expected)
    monkeypatch.delenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", raising=False)
    monkeypatch.setenv("NETCONSOLE_SMOKE_TEST", "1")

    def packaged_main():
        assert sys.argv == expected
        assert "NETCONSOLE_ALLOW_PRODUCTION_WRITE" not in os.environ
        calls.append(command)
        return 9

    monkeypatch.setitem(sys.modules, f"netconsole.backend.{module}", SimpleNamespace(packaged_main=packaged_main))
    assert entrypoint.main() == 9
    assert calls == [command]
