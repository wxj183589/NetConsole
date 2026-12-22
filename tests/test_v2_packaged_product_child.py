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


def test_exact_frozen_entry_uses_bundle_and_known_folder(frozen, monkeypatch):
    runtime, operator, renderer = frozen

    def serve(control, output, *, fixed_operator_directory, bundled_renderer_root, product_approval_provider):
        assert control is runtime.stdin and output is runtime.stdout
        assert fixed_operator_directory == operator and bundled_renderer_root == renderer
        assert type(product_approval_provider) is product.ProductCollectorApprovalProvider
        assert product.os.environ["NETCONSOLE_RUNTIME_MODE"] == "desktop-packaged"
        return 9

    monkeypatch.setattr(product, "serve_from_parent", serve)
    monkeypatch.setattr(entrypoint.sys, "argv", runtime.argv)
    assert entrypoint.main() == 9
    assert runtime.stdout.getvalue() == ""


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
