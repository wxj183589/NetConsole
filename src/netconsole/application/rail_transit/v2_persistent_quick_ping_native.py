"""Pinned Windows fping adapters for formal V2 Quick Ping execution."""

from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256
from ipaddress import ip_address
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
from threading import Event, Thread
from time import monotonic

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import TrustedQuickPingDispatchApproval
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import (
    BoundedQuickPingRawRun, QuickPingStopped, QuickPingTimedOut, _BoundedQuickPingOwner,
    _ProvenQuickPingPrelaunchRejection, _QuickPingNativeDeadline,
)
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT, _stop_process, resolve_fping_v5_paths
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.core.test_storage import safe_path
from netconsole.storage.v2_windows_capture_probe import _Win32
from netconsole.services.job_center.process_budget import default_process_budget

_LOOPBACK = "127.0.0.1"
_PACKET_SIZE = 64
_PROBE_COUNT = 3
_INTERVAL_MS = 100
_TIMEOUT_MS = 100
_PINNED_FILES = {
    "fping.exe": "1d9758eb14e99123f5217020cbc19d8ecfd18a5a8afcd727e9b310c6edd53c1e",
    "cygwin1.dll": "d5562774ec1475bd1dab84c5249b273e60cc53e6aa968981414a4d6a3f8e2bfd",
}
_TOOL_DIR = Path(__file__).resolve().parents[4] / "resources" / "tools" / "windows-x64" / "fping"
_EOF = object()


def quick_ping_configuration() -> dict[str, int]:
    return {
        "packet_size": _PACKET_SIZE,
        "probe_count": _PROBE_COUNT,
        "interval_ms": _INTERVAL_MS,
        "timeout_ms": _TIMEOUT_MS,
    }


def _loopback_command(exe: Path, target: str) -> list[str]:
    if target != _LOOPBACK or exe.name != "fping.exe":
        raise ValueError("finite trial is restricted to bundled fping and IPv4 loopback")
    return _fping_command(exe, target)


def _fping_command(exe: Path, target: str) -> list[str]:
    if exe.name != "fping.exe":
        raise ValueError("formal Quick Ping requires the bundled fping executable")
    try:
        address = ip_address(target)
    except ValueError as exc:
        raise ValueError("formal Quick Ping requires a canonical IP target") from exc
    if str(address) != target or address.is_unspecified or address.is_multicast:
        raise ValueError("formal Quick Ping target must be a usable canonical IP")
    return [
        str(exe), "-J", "-b", str(_PACKET_SIZE), "-c", str(_PROBE_COUNT),
        "-p", str(_INTERVAL_MS), "-t", str(_TIMEOUT_MS), target,
    ]


def _tool_directory() -> Path:
    """Select only source resources or the fixed frozen backend tool layout."""
    frozen = getattr(sys, "frozen", False)
    meipass = getattr(sys, "_MEIPASS", None)
    if frozen is False and meipass is None:
        return _TOOL_DIR
    # PyInstaller puts Python modules in _internal, but build_release copies
    # tools alongside that directory under the installed backend, not under
    # source resources. Never fall back to source or a configured tool here.
    executable = Path(sys.executable)
    internal = executable.parent / "_internal"
    if (
        sys.platform != "win32" or frozen is not True
        or not executable.is_absolute() or executable.name.casefold() != "netconsolebackend.exe"
        or meipass is None or Path(meipass) != internal
        or safe_path(executable) != executable or not executable.is_file()
        or safe_path(internal) != internal or not internal.is_dir()
    ):
        raise ValueError("formal Quick Ping frozen backend layout is unavailable")
    return executable.parent / "tools" / "windows-x64" / "fping"


def _pin_tools(stack: ExitStack) -> Path:
    directory = _tool_directory()
    paths = resolve_fping_v5_paths(fping_path=directory / "fping.exe")
    api = _Win32()
    for path in (paths.fping_path, paths.cygwin_dll_path):
        expected = directory / path.name
        if path != expected or safe_path(expected) != expected:
            raise ValueError("bundled fping escaped the pinned distribution")
        handle, _ = api.open_checked(path, stack, directory=False, snapshot_reader=True)
        digest = sha256()
        for part in api.snapshot_chunks(handle, api.snapshot_length(handle, 32 * 1024 * 1024)):
            digest.update(part)
        if digest.hexdigest() != _PINNED_FILES[path.name]:
            raise ValueError("bundled fping resource digest mismatch")
    return paths.fping_path


def verify_bundled_quick_ping_tools() -> None:
    """Read-only operator preflight; execution must re-pin independently."""
    with ExitStack() as tools:
        _pin_tools(tools)


class _FiniteNativeChild:
    def __init__(self, process, tools: ExitStack, deadline: float, budget_lease):
        self._process, self._tools, self._deadline = process, tools, deadline
        self._budget_lease = budget_lease
        self._pending: Queue = Queue(maxsize=1)
        self._stop = Event()
        self._eof = self._registered = False
        self._reader: Thread | None = None
        self._reader_start_attempted = False
        self._status: int | None = None

    def _send(self, value):
        while not self._stop.is_set():
            try:
                self._pending.put(value, timeout=0.05)
                return
            except Full:
                continue

    def _pump(self):
        try:
            stream = self._process.stdout
            if stream is None:
                raise RuntimeError("fping combined output unavailable")
            while not self._stop.is_set():
                data = stream.readline(FPING_OUTPUT_LIMIT + 1)
                if not data:
                    self._send(_EOF)
                    return
                if type(data) is not bytes or len(data) > FPING_OUTPUT_LIMIT:
                    raise ValueError("fping Raw line exceeds approved limit")
                self._send((data, datetime.now().astimezone().isoformat(timespec="milliseconds"), _TIMEOUT_MS))
        except Exception as error:
            self._send(error)

    def records(self):
        shutdown_manager.register_process(self._process, "fping", kind="internal_tool", shutdown_policy="terminate")
        self._registered = True
        self._reader = Thread(target=self._pump, name="fping-finite-raw-reader", daemon=True)
        # A failed factory means no start was attempted. Once start is called,
        # an exception or an invisible ident is not evidence of no bootstrap.
        self._reader_start_attempted = True
        self._reader.start()
        while True:
            left = self._deadline - monotonic()
            if left <= 0:
                raise _QuickPingNativeDeadline("finite fping did not reach EOF by deadline")
            try:
                item = self._pending.get(timeout=left)
            except Empty:
                raise _QuickPingNativeDeadline("finite fping did not reach EOF by deadline") from None
            if item is _EOF:
                self._eof = True
                return
            if isinstance(item, Exception):
                raise item
            yield item

    def request_stop(self) -> None:
        # Stop the owned process, not the output pump. Bytes already accepted
        # by the pipe or bounded queue still need to reach durable Raw.
        _stop_process(self._process)

    def finish(self) -> int | None:
        if self._status is not None:
            return self._status
        natural = self._eof
        try:
            if natural and self._process.poll() is None:
                left = self._deadline - monotonic()
                if left <= 0:
                    natural = False
                else:
                    try:
                        self._process.wait(timeout=left)
                    except subprocess.TimeoutExpired:
                        natural = False
            if not natural:
                self._stop.set()
                _stop_process(self._process)
        except Exception:
            if self._process.poll() is None:
                return None
            natural = False
        status = self._process.poll()
        if status is None:
            return None
        self._stop.set()
        if self._reader_start_attempted:
            reader = self._reader
            if reader is None or reader.ident is None:
                return None
            try:
                reader.join(timeout=0.5)
            except RuntimeError:
                # ident can be visible before the startup latch. The stop
                # flag fences late output, but does not prove thread exit.
                return None
            if reader.is_alive():
                return None
        if self._process.stdout is not None:
            self._process.stdout.close()
        if self._registered:
            shutdown_manager.unregister_process(self._process)
        self._tools.close()
        # Windows termination can itself report exit 1. Do not turn an
        # application shutdown into a successful unreachable-host result.
        self._status = status if natural and not shutdown_manager.is_shutting_down() else -1
        self._budget_lease.release()
        self._budget_lease = None
        return self._status


def _spawn_fping(target: str, count: int, elapsed: float) -> _FiniteNativeChild:
    if not 4 <= count <= 8 or not 0 < elapsed <= 5:
        raise _ProvenQuickPingPrelaunchRejection(
            "formal Quick Ping requires explicit Raw capacity for data and summary",
        )
    tools = ExitStack()
    budget_lease = default_process_budget().reserve()
    try:
        try:
            exe = _pin_tools(tools)
            deadline = monotonic() + elapsed
            command = _fping_command(exe, target)
            env = {k: v for k, v in os.environ.items() if k.upper() != "NETCONSOLE_FPING_HEARTBEAT"}
            # Allocate the queue and events before a process needs their owner.
            child = _FiniteNativeChild(None, tools, deadline, budget_lease)
        except Exception as error:
            # Only this preparation block knows that Popen has not been
            # invoked. Errors from Popen itself must not imply that proof.
            raise _ProvenQuickPingPrelaunchRejection("formal Quick Ping prelaunch rejected") from error
        child._process = subprocess.Popen(
            command, cwd=exe.parent, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=False, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except BaseException:
        try:
            tools.close()
        finally:
            budget_lease.release()
        raise
    return child


def _spawn_loopback(target: str, count: int, elapsed: float) -> _FiniteNativeChild:
    if target != _LOOPBACK or not 4 <= count <= 8 or not 0 < elapsed <= 5:
        raise _ProvenQuickPingPrelaunchRejection(
            "finite native trial requires explicit Raw capacity for data and summary",
        )
    return _spawn_fping(target, count, elapsed)


def _spawn_desktop(target: str, count: int, elapsed: float) -> _FiniteNativeChild:
    return _spawn_fping(target, count, elapsed)


class WindowsDesktopQuickPingAdapter:
    """Production host adapter for one already-approved formal Quick Ping."""

    def __init__(
        self, approval: TrustedQuickPingDispatchApproval, slots: tuple[TrustedQuickPingRawSlot, ...],
    ) -> None:
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise PermissionError("formal Quick Ping execution requires RuntimeMode.DESKTOP")
        self._owner = _BoundedQuickPingOwner(approval, slots)

    def run(self) -> BoundedQuickPingRawRun:
        return self._owner.run(_spawn_desktop, allow_unreachable=True)

    @property
    def raw_records(self) -> int:
        return self._owner.received_count

    def request_stop(self) -> bool:
        return self._owner.request_stop()

    def release_after_confirmed_exit(self) -> bool:
        return self._owner.release_after_confirmed_exit()

    def take_recovered_stop(self) -> QuickPingStopped | None:
        return self._owner.take_recovered_stop()

    def take_recovered_timeout(self) -> QuickPingTimedOut | None:
        return self._owner.take_recovered_timeout()


class WindowsDetachedQuickPingTrial:
    """Host-owned qualification only; detached ROG Workspace/temp, never default."""

    def __init__(
        self, approval: TrustedQuickPingDispatchApproval, slots: tuple[TrustedQuickPingRawSlot, ...],
    ):
        if type(approval) is not TrustedQuickPingDispatchApproval or approval.approved_address != _LOOPBACK:
            raise ValueError("finite native trial requires explicit IPv4 loopback approval")
        root = approval.scope.reservation.enrollment.root
        names = tuple(part.casefold() for part in root.parts)
        if (
            os.name != "nt" or len(names) < 5 or names[1:4] != ("study", "netconsole-workspace", "temp")
            or names[0] != "d:\\"
            or set(names) & {"netconsoledata", "netconsoledata-dev", "netconsoledata-dev-v2"}
            or type(slots) is not tuple or not 4 <= len(slots) <= 8
        ):
            raise ValueError("finite native trial requires detached Workspace/temp and complete slot allocation")
        self._owner = _BoundedQuickPingOwner(approval, slots)

    def run(self) -> BoundedQuickPingRawRun:
        return self._owner.run(_spawn_loopback)

    def release_after_confirmed_exit(self) -> bool:
        return self._owner.release_after_confirmed_exit()
