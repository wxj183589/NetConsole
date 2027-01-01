"""Finite opt-in fping adapter tests use an injected binary child, never a network."""

from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
import shutil
from time import monotonic
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_quick_ping_native as native
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.job_center.local_process_adapter import ProcessBudget, ProcessBudgetExceeded
from test_v2_persistent_collector_lease import (
    bounded_owner as bounded_owner,
    enrolled as enrolled,
    pending_dispatch as pending_dispatch,
    quick_ping as quick_ping,
)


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


@pytest.fixture
def frozen_tools(tmp_path, monkeypatch):
    backend = tmp_path / "resources" / "backend"
    internal = backend / "_internal"
    internal.mkdir(parents=True)
    exe = backend / "NetConsoleBackend.exe"
    exe.touch()
    tools = backend / "tools" / "windows-x64" / "fping"
    tools.mkdir(parents=True)
    for name in native._PINNED_FILES:
        shutil.copyfile(native._TOOL_DIR / name, tools / name)
    runtime = SimpleNamespace(platform="win32", frozen=True, executable=str(exe), _MEIPASS=str(internal))
    monkeypatch.setattr(native, "sys", runtime)
    monkeypatch.chdir(tmp_path)
    # A valid source bundle is still accessible and on PATH. Neither this nor
    # CWD or external settings may become a replacement installed tool.
    monkeypatch.setenv("PATH", str(native._TOOL_DIR))
    opened = []

    class Reader:
        @staticmethod
        def open_checked(path, stack, *, directory, snapshot_reader):
            assert path.parent == tools and directory is False and snapshot_reader is True
            opened.append(path)
            stack.callback(opened.remove, path)
            return path, object()

        @staticmethod
        def snapshot_length(path, limit):
            size = path.stat().st_size
            assert size <= limit
            return size

        @staticmethod
        def snapshot_chunks(path, length):
            assert path in opened
            data = path.read_bytes()
            assert len(data) == length
            yield data

    monkeypatch.setattr(native, "_Win32", Reader)
    return runtime, backend, tools, opened


def test_source_runtime_uses_only_source_bundle(monkeypatch):
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="win32", executable="python.exe"))
    assert native._tool_directory() == native._TOOL_DIR


def test_frozen_product_pins_exact_installed_tool_pair_through_child_exit(frozen_tools, monkeypatch, registry):
    _, _, tools, opened = frozen_tools
    child = _Child(b"opaque synthetic record\n")
    budget = ProcessBudget(limit=1)
    monkeypatch.setattr(native, "default_process_budget", lambda: budget)

    def popen(command, **kwargs):
        assert opened == [tools / "fping.exe", tools / "cygwin1.dll"]
        assert command == [str(tools / "fping.exe"), "-J", "-b", "64", "-c", "3", "-p", "100", "-t", "100", "127.0.0.1"]
        assert kwargs["cwd"] == tools and not kwargs.get("shell", False)
        return child

    monkeypatch.setattr(native.subprocess, "Popen", popen)
    owner = native._spawn_desktop("127.0.0.1", 4, 5.0)
    assert [record[0] for record in owner.records()] == [b"opaque synthetic record\n"]
    assert len(opened) == 2 and child.poll() is None
    assert owner.finish() == 0
    assert not opened and not registry and budget.snapshot().active == 0


@pytest.mark.parametrize("failure", [None, "missing-dll", "changed-exe", "changed-dll"])
def test_read_only_tool_verifier_pins_exact_frozen_bytes_without_collection(frozen_tools, monkeypatch, failure):
    _, _, tools, opened = frozen_tools
    monkeypatch.setattr(native.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("preflight launched a process"))
    monkeypatch.setattr(native, "default_process_budget", lambda: pytest.fail("preflight reserved a process"))
    if failure == "missing-dll":
        (tools / "cygwin1.dll").unlink()
        with pytest.raises(FileNotFoundError):
            native.verify_bundled_quick_ping_tools()
    elif failure:
        (tools / ("fping.exe" if failure == "changed-exe" else "cygwin1.dll")).write_bytes(b"wrong bundle")
        with pytest.raises(ValueError, match="digest mismatch"):
            native.verify_bundled_quick_ping_tools()
    else:
        native.verify_bundled_quick_ping_tools()
    assert not opened


@pytest.mark.parametrize("failure", ["wrong-meipass", "wrong-executable", "wrong-layout", "missing-dll",
                                     "changed-exe", "changed-dll"])
def test_frozen_tool_failure_is_prelaunch_and_never_falls_back(frozen_tools, monkeypatch, failure):
    runtime, backend, tools, opened = frozen_tools
    if failure == "wrong-meipass":
        runtime._MEIPASS = str(backend)
    elif failure == "wrong-executable":
        other = backend / "other.exe"
        other.touch()
        runtime.executable = str(other)
    elif failure == "wrong-layout":
        # A source-shaped nested resources directory was the old incorrect
        # frozen lookup. A fully valid copy there is still not the bundle.
        nested = backend / "resources" / "tools" / "windows-x64" / "fping"
        nested.mkdir(parents=True)
        for name in native._PINNED_FILES:
            shutil.copyfile(tools / name, nested / name)
            (tools / name).unlink()
    elif failure == "missing-dll":
        (tools / "cygwin1.dll").unlink()
    else:
        (tools / ("fping.exe" if failure == "changed-exe" else "cygwin1.dll")).write_bytes(b"wrong bundle")

    budget = ProcessBudget(limit=1)
    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("untrusted tool executed"))
    with pytest.raises(native._ProvenQuickPingPrelaunchRejection) as rejected:
        native._spawn_desktop("127.0.0.1", 4, 5.0)
    if failure.startswith("changed"):
        assert "resource digest mismatch" in str(rejected.value.__cause__)
    elif failure in {"wrong-meipass", "wrong-executable"}:
        assert "frozen backend layout" in str(rejected.value.__cause__)
    else:
        assert isinstance(rejected.value.__cause__, FileNotFoundError)
    assert not opened and budget.snapshot().active == 0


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


def test_product_batch_releases_prelaunch_native_owner_allocation_failure(monkeypatch, tmp_path, enrolled):
    import sqlite3

    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as facts,
        v2_persistent_quick_ping_raw as raw,
        v2_persistent_quick_ping_raw_provision as provision,
        v2_persistent_quick_ping_runner as runner,
    )
    from netconsole.backend import electron_integer_quick_ping as desktop, v2_persistent_catalog as catalog
    from test_v2_product_runtime_heartbeat import runtime_site_fixture

    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    budget = ProcessBudget(limit=1)
    released, allocations, spawned = [], [], []

    def pin_tools(stack):
        stack.callback(released.append, True)
        return tmp_path / "fping.exe"

    def fail_queue(**_kwargs):
        allocations.append(True)
        raise MemoryError("injected native output queue allocation failure")

    def popen(*_args, **_kwargs):
        child = _Child(b"")
        spawned.append(child)
        return child

    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native, "_pin_tools", pin_tools)
    monkeypatch.setattr(native, "Queue", fail_queue)
    monkeypatch.setattr(native.subprocess, "Popen", popen)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        for task_id in (1, 2):
            result = client.post(base + "quick-ping/batch/start", params=params, headers=headers, json={"targets": [chosen]})
            assert result.status_code == 200, result.text
            payload = result.json()
            assert payload["status"] == "partial" and not payload["drain_unconfirmed"], payload
            row, = payload["items"]
            assert row["task_id"] == task_id and row["persisted_state"] == "DISPATCH_CLAIMED"
            assert row["facts"] is None and row["raw_records"] == 0
            assert budget.snapshot().active == 0 and owned.collector_guard_drained
        for _ in range(2):
            stopped = client.post(base + "unattended/stop", params=params, headers=headers)
            assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
    assert allocations == released == [True, True]
    assert spawned == []
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == [("DISPATCH_CLAIMED",)] * 2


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


def test_native_child_retries_stdout_close_without_releasing_ownership_early(registry):
    class CloseOnceStream(BytesIO):
        close_attempts = 0

        def close(self):
            self.close_attempts += 1
            if self.close_attempts == 1:
                raise OSError("transient stdout close failure")
            super().close()

    child = _Child(b"captured line\n")
    child.stdout = CloseOnceStream(b"captured line\n")
    budget = ProcessBudget(limit=1)
    released = []
    tools = ExitStack()
    tools.callback(released.append, True)
    adapter = native._FiniteNativeChild(child, tools, monotonic() + 2, budget.reserve())
    assert [record[0] for record in adapter.records()] == [b"captured line\n"]

    with pytest.raises(OSError, match="transient stdout close failure"):
        adapter.finish()

    assert registry == {child}
    assert budget.snapshot().active == 1 and released == []
    assert adapter.finish() == 0
    assert not registry and child.stdout.closed
    assert budget.snapshot().active == 0 and released == [True]


def test_stop_drains_already_received_native_pipe_and_releases_budget(registry):
    lines = (b'first\n', b'accepted before stop\r\n', b'last buffered\n')
    child = _Child(b''.join(lines))
    budget = ProcessBudget(limit=1)
    adapter = native._FiniteNativeChild(child, ExitStack(), monotonic() + 2, budget.reserve())
    records = iter(adapter.records())
    assert next(records)[0] == lines[0]
    adapter.request_stop()
    assert child.stopped
    assert tuple(record[0] for record in records) == lines[1:]
    assert adapter.finish() == -1
    assert not registry and child.stdout.closed and budget.snapshot().active == 0


@pytest.mark.parametrize("bounded_owner", [4], indirect=True)
@pytest.mark.parametrize("late_exit", [False, True])
def test_stop_during_native_launch_keeps_buffered_raw_after_stop_error(bounded_owner, monkeypatch, registry, late_exit):
    owner, tasks, paths, writes, exclusive = bounded_owner
    line = b"already buffered before the first stop attempt\r\n"
    budget = ProcessBudget(limit=1)
    released, stop_attempts = [], []

    class Child(_Child):
        def terminate(self):
            stop_attempts.append(True)
            raise OSError("native stop failed")

        def wait(self, timeout):
            if late_exit:
                raise native.subprocess.TimeoutExpired("fping", timeout)
            return super().wait(timeout)

    child = Child(line, natural_status=1)

    def pin_tools(stack):
        stack.callback(released.append, True)
        return tasks.parent / "fping.exe"

    def popen(*_args, **_kwargs):
        assert owner.request_stop() and not stop_attempts
        return child

    monkeypatch.setattr(native, "default_process_budget", lambda: budget)
    monkeypatch.setattr(native, "_pin_tools", pin_tools)
    monkeypatch.setattr(native.subprocess, "Popen", popen)

    if late_exit:
        with pytest.raises(RuntimeError, match="exit unconfirmed") as pending:
            owner.run(native._spawn_desktop, allow_unreachable=True)
        assert isinstance(pending.value.__cause__, OSError)
        assert exclusive and registry == {child} and budget.snapshot().active == 1 and not released
        assert not owner.release_after_confirmed_exit()
        assert exclusive and registry == {child} and budget.snapshot().active == 1 and not released
        child.status = 1
    else:
        with pytest.raises(OSError, match="native stop failed"):
            owner.run(native._spawn_desktop, allow_unreachable=True)
        assert not exclusive and len(stop_attempts) == 1

    assert stop_attempts and owner.received_count == 1
    assert writes == paths[1:3] and paths[1].read_bytes() == line and paths[2].read_bytes()
    assert owner.release_after_confirmed_exit()
    assert not exclusive and not registry and child.stdout.closed
    assert budget.snapshot().active == 0 and released == [True]


@pytest.mark.parametrize("phase", ["factory", "start"])
def test_reader_start_uncertainty_keeps_original_pipe_pins_and_budget(monkeypatch, registry, phase):
    failure = KeyboardInterrupt(f"fixture reader {phase} interrupted")
    budget = ProcessBudget(limit=1)
    pins_released = []
    reads = []

    class Pipe(BytesIO):
        def readline(self, *args):
            reads.append(True)
            return super().readline(*args)

    class Reader:
        ident = None
        ready = False
        alive = False

        def __init__(self, *, target, **_):
            if phase == "factory":
                raise failure
            self.target = target

        def start(self):
            # OS bootstrap was scheduled, but has not published ident.
            raise failure

        def join(self, **_):
            assert self.ident is not None
            if not self.ready:
                raise RuntimeError("fixture bootstrap latch is not ready")

        def is_alive(self):
            return self.alive

    monkeypatch.setattr(native, "Thread", Reader)
    process = _Child(b"must not be read by a late reader\n")
    with process.stdout as original:
        process.stdout = Pipe(original.getvalue())
    tools = ExitStack()
    tools.callback(pins_released.append, True)
    adapter = native._FiniteNativeChild(process, tools, monotonic() + 2, budget.reserve())

    with pytest.raises(KeyboardInterrupt) as raised:
        next(adapter.records())
    assert raised.value is failure
    if phase == "start":
        assert adapter.finish() is None, "reader start uncertainty cannot prove drain"
        assert process.stopped and process.poll() is not None
        assert not process.stdout.closed and registry == {process}
        assert budget.snapshot().active == 1 and not pins_released
        reader = adapter._reader
        reader.ident = 1
        assert adapter.finish() is None
        reader.ready = reader.alive = True
        assert adapter.finish() is None
        assert not process.stdout.closed and budget.snapshot().active == 1
        reader.target()
        assert not reads  # the original aborted reader must not read or publish
        reader.alive = False
    assert adapter.finish() == -1
    assert process.stdout.closed and not registry
    assert budget.snapshot().active == 0 and pins_released == [True]
