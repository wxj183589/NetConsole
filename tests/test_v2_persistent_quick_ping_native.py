"""Finite opt-in fping adapter tests use an injected binary child, never a network."""

from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from time import monotonic

import pytest

from netconsole.application.rail_transit import v2_persistent_quick_ping_native as native
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.job_center.local_process_adapter import ProcessBudget, ProcessBudgetExceeded


class _Child:
    def __init__(self, raw: bytes, natural_status: int = 0):
        self.stdout = BytesIO(raw)
        self.status = None
        self.natural_status = natural_status
        self.stopped = False
        self.waits = []

    def poll(self):
        return self.status

    def wait(self, timeout):
        assert timeout > 0
        self.waits.append(timeout)
        self.status = self.natural_status
        return self.status

    def terminate(self):
        self.stopped = True
        self.natural_status = -1


@pytest.fixture
def registry(monkeypatch):
    active = set()
    monkeypatch.setattr(native.shutdown_manager, "register_process", lambda process, *_a, **_k: active.add(process))
    monkeypatch.setattr(native.shutdown_manager, "unregister_process", active.remove)
    return active


def test_pinned_one_shot_uses_count_and_preserves_every_combined_record(monkeypatch, registry):
    lines = (
        b'{"type":"resp","seq":0}\n', b'{"type":"resp","seq":1}\n',
        b'diagnostic opaque \xff\r\n',
        b'{"type":"resp","seq":2}\n', b'{"type":"summary","xmt":3,"rcv":3}\n',
    )
    exe = Path("/isolated/package/fping.exe")
    child = _Child(b"".join(lines))
    released = []
    budget = ProcessBudget(limit=1)
    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setenv("NETCONSOLE_FPING_HEARTBEAT", "1")

    def pin_tools(stack):
        stack.callback(released.append, True)
        return exe

    def popen(command, **kwargs):
        assert command == [str(exe), "-J", "-b", "64", "-c", "3", "-p", "100", "-t", "100", "127.0.0.1"]
        assert kwargs["stderr"] == native.subprocess.STDOUT
        assert kwargs["stdout"] == native.subprocess.PIPE and not kwargs["text"]
        assert "NETCONSOLE_FPING_HEARTBEAT" not in kwargs["env"]
        return child

    monkeypatch.setattr(native, "_pin_tools", pin_tools)
    monkeypatch.setattr(native.subprocess, "Popen", popen)
    owner = native._spawn_loopback("127.0.0.1", 5, 5.0)
    assert tuple(raw for raw, _stamp, timeout in owner.records() if timeout == 100) == lines
    assert registry == {child} and not released and child.poll() is None
    assert owner.finish() == 0 and not child.stopped and child.waits
    assert not registry and released == [True] and child.stdout.closed
    assert budget.snapshot().active == 0


def test_native_child_rejects_when_global_process_budget_is_full(monkeypatch):
    budget = ProcessBudget(limit=1)
    lease = budget.reserve()
    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native, "_pin_tools", lambda *_: pytest.fail("budget admission must precede tool pinning"))
    try:
        with pytest.raises(ProcessBudgetExceeded, match="全局 Worker 进程预算已满"):
            native._spawn_loopback("127.0.0.1", 4, 5.0)
    finally:
        lease.release()
    assert budget.snapshot().rejected == 1 and budget.snapshot().active == 0


def test_desktop_fping_adapter_preserves_an_approved_real_target(monkeypatch, registry):
    child = _Child(b'{"type":"resp","seq":0}\n')
    exe = Path("C:/Program Files/NetConsole/fping/fping.exe")
    budget = ProcessBudget(limit=1)
    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native, "_pin_tools", lambda _stack: exe)
    commands = []

    def popen(command, **kwargs):
        commands.append(command)
        return child

    monkeypatch.setattr(native.subprocess, "Popen", popen)
    owner = native._spawn_desktop("192.0.2.10", 4, 5.0)
    records = tuple(owner.records())
    assert len(records) == 1 and records[0][0] == b'{"type":"resp","seq":0}\n' and records[0][2] == 100
    assert owner.finish() == 0
    assert commands == [[str(exe), "-J", "-b", "64", "-c", "3", "-p", "100", "-t", "100", "192.0.2.10"]]
    assert not registry and budget.snapshot().active == 0


def test_desktop_adapter_rejects_non_desktop_runtime(monkeypatch):
    monkeypatch.setattr(native, "runtime_mode", lambda: RuntimeMode.TEST)
    with pytest.raises(PermissionError, match="RuntimeMode.DESKTOP"):
        native.WindowsDesktopQuickPingAdapter(object(), ())


@pytest.mark.parametrize("target,slots", [("192.0.2.1", 4), ("127.0.0.1", 3)])
def test_unapproved_target_or_capacity_never_reaches_process(monkeypatch, target, slots):
    monkeypatch.setattr(native, "_pin_tools", lambda *_: pytest.fail("path/preflight called before rejection"))
    with pytest.raises(ValueError, match="requires explicit"):
        native._spawn_loopback(target, slots, 5.0)


@pytest.mark.parametrize("reason", ["too-large", "timeout", "nonzero"])
def test_abnormal_finite_child_never_reports_wait0(monkeypatch, registry, reason):
    raw = b"x" * (native.FPING_OUTPUT_LIMIT + 2) if reason == "too-large" else b"line\n"
    child = _Child(raw, 1 if reason == "nonzero" else 0)
    deadline = monotonic() + (0 if reason == "timeout" else 2)
    tools = ExitStack()
    adapter = native._FiniteNativeChild(child, tools, deadline, ProcessBudget(limit=1).reserve())
    if reason == "nonzero":
        assert [item[0] for item in adapter.records()] == [b"line\n"]
        assert adapter.finish() == 1 and not child.stopped
    else:
        with pytest.raises(ValueError if reason == "too-large" else TimeoutError):
            list(adapter.records())
        assert adapter.finish() == -1 and child.stopped
    assert not registry and child.stdout.closed


def test_shutdown_exit_one_is_not_natural_fping_loss(monkeypatch, registry):
    child = _Child(b"captured line\n", natural_status=1)
    budget = ProcessBudget(limit=1)
    adapter = native._FiniteNativeChild(child, ExitStack(), monotonic() + 2, budget.reserve())
    assert [record[0] for record in adapter.records()] == [b"captured line\n"]
    child.status = 1
    monkeypatch.setattr(native.shutdown_manager, "is_shutting_down", lambda: True)
    assert adapter.finish() == -1
    assert not registry and child.stdout.closed and budget.snapshot().active == 0
