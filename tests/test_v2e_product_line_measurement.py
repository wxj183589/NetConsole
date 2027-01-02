"""Check the source-only comparison on two committed toy trees; no checkout needed."""
import importlib.util
import subprocess
from pathlib import Path

from pytest import fixture


@fixture
def measurement():
    path = Path(__file__).resolve().parents[1] / "scripts/quality/measure_v2_product_lines.py"
    spec = importlib.util.spec_from_file_location("e03_measure", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scope_keeps_runtime_guards_and_excludes_tests_and_builds(measurement):
    assert measurement.include("src/netconsole/core/test_storage.py")
    assert measurement.include("apps/desktop_electron/native/elevated-launcher/main_windows.go")
    assert not measurement.include("apps/desktop_electron/native/elevated-launcher/main_windows_test.go")
    assert not measurement.include("apps/desktop_renderer/src/components/Foo.test.ts")
    assert not measurement.include("apps/desktop_renderer/src/node_modules/foo.ts")
    assert not measurement.include("apps/desktop_renderer/src/foo.generated.ts")
    assert not measurement.include("src/netconsole/tools/v2_h3c_response_pilot.py")


def test_count_committed_blobs_only_handles_nonterminated_lines_and_empty_files(tmp_path, monkeypatch, measurement):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    git("init", "-q")
    p = tmp_path / "main.py"
    p.write_bytes(b"")
    git("add", "main.py")
    git("commit", "-qm", "empty")
    p.write_bytes(b"# comment\n\npass")
    git("add", "main.py")
    git("commit", "-qm", "three lines")
    p.write_bytes(b"not the committed content\n")
    assert measurement.count("HEAD^")["lines"] == 0
    assert measurement.count("HEAD")["by_extension"] == {".py": {"files": 1, "lines": 3}}
