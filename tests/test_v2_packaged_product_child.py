"""Frozen product launch contracts without accessing Windows operator or business data."""

from io import StringIO
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from netconsole import entrypoint
from netconsole.backend import v2_persistent_catalog_child as catalog
from netconsole.backend import v2_persistent_product_child as product
from netconsole.backend import v2_product_quick_ping_prepare as prepare
from netconsole.core.version import V2_PRODUCT_VERSION


_BACKEND_COMMIT = "a" * 40
_BACKEND_METADATA = {
    "app_version": V2_PRODUCT_VERSION,
    "product_version": V2_PRODUCT_VERSION,
    "git_commit_full": _BACKEND_COMMIT,
    "git_commit_short": _BACKEND_COMMIT[:8],
    "backend_commit": _BACKEND_COMMIT,
    "frontend_commit": "b" * 40,
    "build_dirty": False,
    "build_source": "git-release",
}


def _metadata_path(assets):
    directory = assets / "runtime"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "build-metadata.json"


@pytest.fixture()
def frozen(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    internal = backend / "_internal"
    renderer = internal / "netconsole" / "assets" / "desktop_renderer"
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("bundled-v2-index", encoding="utf-8")
    (renderer / "assets" / "example.js").write_text("// bundled-v2-js", encoding="utf-8")
    executable = backend / "NetConsoleBackend.exe"
    executable.touch()
    control, output = StringIO(), StringIO()
    runtime = SimpleNamespace(
        platform="win32", argv=[str(executable), "--v2-product-child"], frozen=True, executable=str(executable),
        _MEIPASS=str(internal), stdin=control, stdout=output,
    )
    monkeypatch.setattr(product, "sys", runtime)
    monkeypatch.delenv("NETCONSOLE_RUNTIME_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_STORAGE_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    operator = tmp_path / "KnownFolder" / "NetConsole-V2-Operator"
    monkeypatch.setattr(product, "_windows_operator_directory", lambda: operator)
    return runtime, operator, renderer


@pytest.mark.parametrize("with_metadata", [False, True])
def test_exact_frozen_entry_uses_bundle_and_known_folder(frozen, monkeypatch, with_metadata):
    runtime, operator, renderer = frozen
    if with_metadata:
        _metadata_path(renderer.parent).write_text(json.dumps(_BACKEND_METADATA), encoding="utf-8")

    def serve(control, output, *, fixed_operator_directory, bundled_renderer_root, product_approval_provider,
              allow_private_fit_ap_credential, backend_build):
        assert allow_private_fit_ap_credential is True
        assert control is runtime.stdin and output is runtime.stdout
        assert fixed_operator_directory == operator and bundled_renderer_root == renderer
        assert type(product_approval_provider) is product.ProductCollectorApprovalProvider
        assert product.os.environ["NETCONSOLE_RUNTIME_MODE"] == "desktop-packaged"
        assert backend_build == (
            {"version": V2_PRODUCT_VERSION, "commit": _BACKEND_COMMIT, "dirty": False} if with_metadata else None
        )
        return 9

    monkeypatch.setattr(product, "serve_from_parent", serve)
    monkeypatch.setattr(entrypoint.sys, "argv", runtime.argv)
    assert entrypoint.main() == 9
    assert runtime.stdout.getvalue() == ""


@pytest.mark.parametrize("changes", [
    {"backend_commit": "a" * 39}, {"git_commit_full": "b" * 40}, {"git_commit_short": "b" * 8},
    {"app_version": "1.6.1"}, {"app_version": "1.6.1", "product_version": "1.6.1"},
    {"build_source": "source-worktree"}, {"build_dirty": 0},
])
def test_invalid_packaged_build_metadata_is_not_announced(frozen, changes):
    _, _, renderer = frozen
    _metadata_path(renderer.parent).write_text(json.dumps(_BACKEND_METADATA | changes), encoding="utf-8")
    assert product._embedded_backend_build(renderer.parents[3]) is None


def test_packaged_build_metadata_ignores_invalid_internal_and_adjacent_files(frozen):
    _, _, renderer = frozen
    backend = renderer.parents[3]
    _metadata_path(backend / "netconsole" / "assets").write_text(json.dumps(_BACKEND_METADATA), encoding="utf-8")
    assert product._embedded_backend_build(backend) is None
    internal = _metadata_path(renderer.parent)
    internal.write_text("{bad json", encoding="utf-8")
    assert product._embedded_backend_build(backend) is None
    internal.write_text(json.dumps(_BACKEND_METADATA) + " " * 16_384, encoding="utf-8")
    assert product._embedded_backend_build(backend) is None


def test_source_product_does_not_read_or_announce_backend_build(frozen, monkeypatch):
    runtime, _, renderer = frozen
    runtime.argv = ["source-product"]
    runtime.frozen = False
    _metadata_path(renderer.parent).write_text(json.dumps(_BACKEND_METADATA), encoding="utf-8")

    def serve(_control, _output, **kwargs):
        assert "backend_build" not in kwargs
        return 9

    monkeypatch.setattr(product, "serve_from_parent", serve)
    monkeypatch.setattr(product, "_embedded_backend_build", lambda *_: pytest.fail("source read bundled metadata"))
    assert product.main() == 9


@pytest.mark.parametrize("bad", ["source", "extra-arg", "redirected-bundle", "no-renderer", "test-mode", "test-storage"])
def test_frozen_entry_fails_before_reading_any_authority(frozen, monkeypatch, bad):
    runtime, _, renderer = frozen
    if bad == "source":
        runtime.frozen = False
    elif bad == "extra-arg":
        runtime.argv.append("--allow-production-write")
    elif bad == "redirected-bundle":
        runtime._MEIPASS = str(renderer)
    elif bad == "no-renderer":
        (renderer / "index.html").unlink()
    elif bad == "test-mode":
        monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    elif bad == "test-storage":
        monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setattr(product, "_windows_operator_directory", lambda: pytest.fail("operator profile was accessed"))
    monkeypatch.setattr(product, "serve_from_parent", lambda *_a, **_kw: pytest.fail("child server started"))
    assert product.packaged_main() == 1
    assert json.loads(runtime.stdout.getvalue()) == {"event": "startup-blocked"}


def test_packaged_child_rejects_alternate_control_before_reading_catalog(frozen, monkeypatch):
    runtime, operator, renderer = frozen
    monkeypatch.setattr(
        catalog, "read_fixed_catalog_selection", lambda *_a: pytest.fail("unapproved operator path was read"),
    )
    control = StringIO(json.dumps({
        "schema": 1, "profile": "persistent-readonly", "session_token": "z" * 43, "launch_id": "c" * 32,
        "operator_directory": str(operator.parent.parent / "Alternate" / operator.name),
    }) + "\n")
    assert catalog.serve_from_parent(
        control, runtime.stdout, product_approval_provider=product.ProductCollectorApprovalProvider(),
        fixed_operator_directory=operator, bundled_renderer_root=renderer,
    ) == 1
    assert json.loads(runtime.stdout.getvalue()) == {"event": "startup-blocked"}


def test_frozen_renderer_mount_only_serves_existing_bundle_files(frozen):
    _, _, renderer = frozen
    app = FastAPI()
    catalog._mount_fixed_renderer(app, bundled_root=renderer)
    client = TestClient(app)
    index = client.get("/network/devices")
    assert index.text == "bundled-v2-index" and index.headers["cache-control"] == "no-store"
    assert client.get("/assets/example.js").text == "// bundled-v2-js"


class _InteractiveConsole(StringIO):
    def isatty(self):
        return True


@pytest.fixture()
def frozen_operator(frozen, monkeypatch):
    runtime, operator, _ = frozen
    runtime.argv = [runtime.executable, "--v2-quick-ping-prepare", "--verify-intent"]
    runtime.stdin, runtime.stdout, runtime.stderr = _InteractiveConsole(), _InteractiveConsole(), _InteractiveConsole()
    monkeypatch.setattr(prepare, "sys", runtime)
    monkeypatch.setattr(entrypoint.sys, "argv", runtime.argv)
    for key in (
        "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: operator)
    monkeypatch.setattr(product, "serve_from_parent", lambda *_a, **_kw: pytest.fail("operator command launched product"))
    return runtime, operator


@pytest.mark.parametrize("mode,verify", [("--inspect-intent", False), ("--verify-intent", True)])
def test_frozen_operator_read_only_dispatch_uses_fixed_known_folder(frozen_operator, monkeypatch, capsys, mode, verify):
    runtime, operator = frozen_operator
    runtime.argv[2] = mode
    seen = []

    def check(path, *, verify_data):
        assert prepare.os.environ["NETCONSOLE_RUNTIME_MODE"] == "desktop-packaged"
        seen.append((path, verify_data))
        return ("READY_FOR_EXPLICIT_PREPARE" if verify else "INTENT_INSPECTED_DATA_NOT_VERIFIED"), "Approved scope"

    monkeypatch.setattr(prepare, "_read_only_preparation_status", check)
    monkeypatch.setattr(prepare, "prepare_fixed_product_quick_ping", lambda *_a, **_kw: pytest.fail("issued a grant"))
    monkeypatch.setattr("builtins.input", lambda *_a: pytest.fail("asked for operator confirmation"))
    assert entrypoint.main() == 0
    assert seen == [(operator, verify)]
    assert "No data changed and no collection started" in capsys.readouterr().out


def test_frozen_operator_missing_independent_intent_has_no_prepare(frozen_operator, monkeypatch):
    runtime, operator = frozen_operator

    def missing(path, *, verify_data):
        assert path == operator and verify_data is True
        return "INTENT_ABSENT_OR_UNAVAILABLE", None

    monkeypatch.setattr(prepare, "_read_only_preparation_status", missing)
    monkeypatch.setattr(prepare, "prepare_fixed_product_quick_ping", lambda *_a, **_kw: pytest.fail("missing intent prepared"))
    assert entrypoint.main() == 1
    assert runtime.stderr.getvalue().strip() == "NETCONSOLE_V2_QUICK_PING_INTENT_ABSENT_OR_UNAVAILABLE"


@pytest.mark.parametrize("answer,expected", [("PREPARE", 0), ("prepare", 1), ("yes", 1)])
def test_frozen_operator_requires_exact_explicit_confirmation(frozen_operator, monkeypatch, capsys, answer, expected):
    runtime, operator = frozen_operator
    runtime.argv[2] = "--confirm-prepare"
    seen = []

    def do_prepare(path, *, confirm, review):
        assert path == operator
        review("Independent scope")
        if not confirm(object()):
            raise PermissionError("confirmation denied")
        seen.append("prepare")
        return SimpleNamespace(task_id=1, session_id=2)

    monkeypatch.setattr(prepare, "prepare_fixed_product_quick_ping", do_prepare)
    monkeypatch.setattr("builtins.input", lambda prompt: answer if "Type PREPARE" in prompt else pytest.fail("wrong prompt"))
    assert entrypoint.main() == expected
    assert seen == (["prepare"] if expected == 0 else [])
    assert "Independent scope" in capsys.readouterr().out


@pytest.mark.parametrize("bad", [
    "source", "not-windows", "wrong-command", "missing-mode", "extra-arg", "unknown-mode", "alternate-path",
    "redirected-bundle", "missing-renderer", "no-input", "pipe-input", "pipe-output", "no-output",
    "runtime-test", "storage-test", "real-data", "ambient-write", "data-root", "runtime-root", "project-root", "test-home",
])
def test_frozen_operator_blocks_before_authority_access(frozen_operator, monkeypatch, bad):
    runtime, _ = frozen_operator
    if bad == "source":
        runtime.frozen = False
    elif bad == "not-windows":
        runtime.platform = "linux"
    elif bad == "wrong-command":
        runtime.argv[1] = "--v2-product-child"
    elif bad == "missing-mode":
        runtime.argv.pop()
    elif bad == "extra-arg":
        runtime.argv.append("--allow-production-write")
    elif bad == "unknown-mode":
        runtime.argv[2] = "--start"
    elif bad == "alternate-path":
        runtime.argv.extend(["--operator-directory", "caller-selected"])
    elif bad == "redirected-bundle":
        runtime._MEIPASS = runtime.executable
    elif bad == "missing-renderer":
        from pathlib import Path
        (Path(runtime._MEIPASS) / "netconsole/assets/desktop_renderer/index.html").unlink()
    elif bad == "no-input":
        runtime.stdin = None
    elif bad == "pipe-input":
        runtime.stdin = StringIO()
    elif bad == "pipe-output":
        runtime.stdout = StringIO()
    elif bad == "no-output":
        runtime.stdout = None
    else:
        key, value = {
            "runtime-test": ("NETCONSOLE_RUNTIME_MODE", "test"),
            "storage-test": ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
            "real-data": ("NETCONSOLE_DEV_REAL_DATA", "1"),
            "ambient-write": ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1"),
            "data-root": ("NETCONSOLE_DATA_ROOT", "caller-selected"),
            "runtime-root": ("NETCONSOLE_RUNTIME_ROOT", "caller-selected"),
            "project-root": ("NETCONSOLE_PROJECT_ROOT", "caller-selected"),
            "test-home": ("NETCONSOLE_V2_TEST_HOME", "caller-selected"),
        }[bad]
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(prepare, "_windows_operator_directory", lambda: pytest.fail("operator profile was accessed"))
    monkeypatch.setattr(prepare, "main", lambda *_a: pytest.fail("operator CLI was entered"))
    # Wrong dispatch names should not be handed to this wrapper. All other
    # cases exercise the actual executable dispatch, ahead of legacy flags.
    result = prepare.packaged_main() if bad == "wrong-command" else entrypoint.main()
    assert result == 1
    assert runtime.stderr.getvalue().strip() == "NETCONSOLE_V2_QUICK_PING_PREPARATION_REQUIRES_LOCAL_OPERATOR"
    if bad == "extra-arg":
        assert "NETCONSOLE_ALLOW_PRODUCTION_WRITE" not in prepare.os.environ
