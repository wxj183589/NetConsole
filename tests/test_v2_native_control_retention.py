"""Synthetic retention policy only; never starts a native process."""
from types import SimpleNamespace

import pytest

import test_v2_product_quick_ping_native_control as native
from test_v2_product_quick_ping_native_control import _ControlRetention


@pytest.mark.parametrize("outcomes,exitcode,retain", [
    (("passed", "passed", "passed"), 0, False),
    (("passed", "failed", "passed"), 0, True),
    (("passed", "passed", "failed"), 0, True),
    (("failed", "passed"), 0, True),
    (("passed", "skipped", "passed"), 0, True),
    (("passed", "passed", "passed"), None, True),
    (("passed", "passed", "passed"), 1, True),
])
def test_control_retention_requires_complete_success_and_owned_exit(tmp_path, outcomes, exitcode, retain):
    root = tmp_path / "control"
    root.mkdir()
    evidence = root / "stderr.log"
    evidence.write_text("synthetic evidence", encoding="utf-8")
    monitor = _ControlRetention(root, "synthetic")
    monitor.watch_process(SimpleNamespace(pid=123, poll=lambda: exitcode))
    phases = ("setup", "call", "teardown") if len(outcomes) == 3 else ("setup", "teardown")
    for phase, outcome in zip(phases, outcomes):
        monitor.pytest_runtest_logreport(SimpleNamespace(nodeid="synthetic", when=phase, outcome=outcome))
    assert evidence.exists() is retain


@pytest.mark.parametrize("outcome,retain", [("passed", False), ("failed", True)])
def test_fixture_waits_for_final_report_and_keeps_failed_evidence(tmp_path, monkeypatch, outcome, retain):
    workspace = tmp_path.resolve()
    (workspace / "temp").mkdir()
    root = workspace / "temp" / "nc-v2-native-control-synthetic"
    plugins = []
    request = SimpleNamespace(
        node=SimpleNamespace(nodeid="synthetic"),
        config=SimpleNamespace(pluginmanager=SimpleNamespace(register=plugins.append)),
    )
    monkeypatch.setattr(native, "repository_workspace_root", lambda: workspace)
    monkeypatch.setenv("NETCONSOLE_TEST_WINDOWS_CONTROL", "1")
    monkeypatch.setenv("NETCONSOLE_TEST_WINDOWS_CONTROL_DIR", str(root))
    fixture = native.control_temp.__wrapped__(request)
    allocated = next(fixture)
    assert allocated.parent == root.parent and allocated != root
    evidence = allocated / "stderr.log"
    evidence.write_text("failed child evidence", encoding="utf-8")
    plugins[0].watch_process(SimpleNamespace(pid=123, poll=lambda: 0))
    with pytest.raises(StopIteration):
        next(fixture)
    # Teardown finalizers have not all reported yet: never delete early.
    assert evidence.is_file()
    for phase in ("setup", "call", "teardown"):
        plugins[0].pytest_runtest_logreport(SimpleNamespace(
            nodeid="synthetic", when=phase, outcome=outcome if phase == "call" else "passed",
        ))
    assert evidence.exists() is retain


def test_consecutive_nodes_keep_first_evidence_and_setup_second(tmp_path, monkeypatch):
    workspace = tmp_path.resolve()
    (workspace / "temp").mkdir()
    configured = workspace / "temp" / "nc-v2-native-control-batch"
    monkeypatch.setattr(native, "repository_workspace_root", lambda: workspace)
    monkeypatch.setenv("NETCONSOLE_TEST_WINDOWS_CONTROL", "1")
    monkeypatch.setenv("NETCONSOLE_TEST_WINDOWS_CONTROL_DIR", str(configured))
    roots = []
    for nodeid in ("synthetic[first]", "synthetic[second]"):
        plugins = []
        request = SimpleNamespace(node=SimpleNamespace(nodeid=nodeid), config=SimpleNamespace(
            pluginmanager=SimpleNamespace(register=plugins.append)))
        fixture = native.control_temp.__wrapped__(request)
        root = next(fixture)
        roots.append(root)
        (root / "stdout.log").write_text(nodeid, encoding="utf-8")
        with pytest.raises(StopIteration):
            next(fixture)
        for phase in ("setup", "call", "teardown"):
            plugins[0].pytest_runtest_logreport(SimpleNamespace(nodeid=nodeid, when=phase, outcome="passed"))
        assert (roots[0] / "stdout.log").read_text(encoding="utf-8") == "synthetic[first]"
    assert roots[0] != roots[1]
    assert all(root.parent == configured.parent for root in roots)
    assert (roots[1] / "stdout.log").read_text(encoding="utf-8") == "synthetic[second]"


def test_control_without_process_witness_is_preserved(tmp_path):
    monitor = _ControlRetention(tmp_path, "synthetic")
    for phase in ("setup", "call", "teardown"):
        monitor.pytest_runtest_logreport(SimpleNamespace(nodeid="synthetic", when=phase, outcome="passed"))
    assert tmp_path.is_dir()


def test_control_unknown_phase_and_other_node_do_not_delete(tmp_path):
    monitor = _ControlRetention(tmp_path, "synthetic")
    monitor.watch_process(SimpleNamespace(pid=123, poll=lambda: 0))
    monitor.pytest_runtest_logreport(SimpleNamespace(nodeid="other", when="teardown", outcome="passed"))
    assert tmp_path.is_dir()


def test_control_changed_identity_is_preserved(tmp_path, monkeypatch):
    root = tmp_path / "control"
    root.mkdir()
    monitor = _ControlRetention(root, "synthetic")
    monitor.watch_process(SimpleNamespace(pid=123, poll=lambda: 0))
    monkeypatch.setattr(monitor, "identity", (-1, -1))
    for phase in ("setup", "call", "teardown"):
        monitor.pytest_runtest_logreport(SimpleNamespace(nodeid="synthetic", when=phase, outcome="passed"))
    assert root.is_dir()
