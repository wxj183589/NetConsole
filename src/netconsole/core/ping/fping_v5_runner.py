from __future__ import annotations

import json
import os
import subprocess
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.core.ping.fping_v5_models import FpingV5CheckResult, FpingV5Paths, FpingV5Sample
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.paths import PathResolver
from netconsole.core.tool_path_resolver import resolve_network_tool


def resolve_fping_v5_paths(project_root: Path | None = None, fping_path: Path | None = None) -> FpingV5Paths:
    if fping_path is not None:
        exe = Path(fping_path).resolve()
    elif project_root is not None:
        paths = PathResolver(Path(project_root).resolve())
        resolution = resolve_network_tool("fping", paths, project_root=Path(project_root))
        if resolution.effective_path is None:
            raise FileNotFoundError(resolution.validation_message)
        exe = resolution.effective_path
    else:
        paths = PathResolver()
        resolution = resolve_network_tool("fping", paths)
        if resolution.effective_path is None:
            raise FileNotFoundError(resolution.validation_message)
        exe = resolution.effective_path
    exe = exe.resolve()
    dll = exe.parent / "cygwin1.dll"
    if not exe.exists():
        raise FileNotFoundError(f"fping v5 executable was not found: {exe}")
    if not dll.exists():
        raise FileNotFoundError(f"fping v5 Cygwin runtime was not found: {dll}")
    return FpingV5Paths(exe, dll)


def check_fping_v5_available(project_root: Path | None = None, fping_path: Path | None = None) -> FpingV5CheckResult:
    try:
        paths = resolve_fping_v5_paths(project_root, fping_path)
        version = subprocess.run([str(paths.fping_path), "-v"], cwd=paths.fping_path.parent, capture_output=True, text=True, timeout=5)
        help_result = subprocess.run([str(paths.fping_path), "-h"], cwd=paths.fping_path.parent, capture_output=True, text=True, timeout=5)
    except Exception as exc:
        return FpingV5CheckResult(False, str(fping_path or ""), error=str(exc))
    version_output = _combined_output(version)
    help_output = _combined_output(help_result)
    json_supported = "-J" in help_output or "--json" in help_output
    available = bool(version_output.strip()) and json_supported
    error = "" if available else "fping v5 version/help check failed"
    return FpingV5CheckResult(available, str(paths.fping_path), version_output.strip(), json_supported, error)


def build_fping_v5_args(
    fping_path: Path,
    target: str,
    period_ms: int,
    timeout_ms: int,
    packet_size: int = 64,
    *,
    targets: list[str] | tuple[str, ...] | None = None,
    interval_ms: int | None = None,
    native_timestamps: bool = False,
) -> list[str]:
    normalized_targets = list(
        dict.fromkeys(
            value.strip()
            for value in (targets or ([target] if target else []))
            if value.strip()
        )
    )
    if not normalized_targets:
        raise ValueError("fping target list cannot be empty")
    args = [
        str(fping_path),
        "-J",
        "-b",
        str(max(1, min(65_507, int(packet_size)))),
    ]
    if native_timestamps:
        args.append("-D")
    if interval_ms is not None:
        args.extend(["-i", str(max(1, int(interval_ms)))])
    args.extend([
        "-l",
        "-p",
        str(max(1, int(period_ms))),
        "-t",
        str(max(1, int(timeout_ms))),
        *normalized_targets,
    ])
    return args


FPING_OUTPUT_LIMIT = 64 * 1024


class FpingOutputError(RuntimeError):
    """An acquired subprocess output record could not be durably accepted."""



class FpingProcessExitUnconfirmed(RuntimeError):
    """A launched child has not been confirmed exited and stays registered."""

    def __init__(self, message: str, *, stop_watcher: threading.Thread | None = None):
        super().__init__(message)
        self.stop_watcher = stop_watcher


class FpingLaunchScope:
    """One host run's stop/claim linearization; no OS work under this lock.

    If stop wins before claim, the runner never calls Popen. After claim the
    launch is pending, even before Popen is entered. An exception without an
    original child is not a no-spawn proof.
    """

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._claimed = False
        self._child: subprocess.Popen[str] | None = None

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def request_stop(self) -> None:
        with self._lock:
            self._stop_event.set()

    def try_claim(self) -> bool:
        with self._lock:
            if self._claimed:
                raise RuntimeError("fping launch scope is one-use")
            if self._stop_event.is_set():
                return False
            self._claimed = True
            return True

    def record_child(self, child: subprocess.Popen[str]) -> None:
        with self._lock:
            if not self._claimed or self._child is not None:
                raise RuntimeError("fping launch scope has no pending handoff")
            self._child = child

    def launch_observation(self) -> tuple[bool, subprocess.Popen[str] | None]:
        with self._lock:
            return self._claimed, self._child


def run_fping_v5_json(
    target: str = "",
    period_ms: int = 100,
    timeout_ms: int = 100,
    packet_size: int = 64,
    count_json: int | None = 20,
    output_jsonl_path: Path | None = None,
    output_raw_log_path: Path | None = None,
    stop_event: threading.Event | None = None,
    project_root: Path | None = None,
    fping_path: Path | None = None,
    targets: list[str] | tuple[str, ...] | None = None,
    process_started_event: threading.Event | None = None,
    interval_ms: int | None = None,
    process_observer: Callable[[subprocess.Popen[str]], None] | None = None,
    native_timestamps: bool = False,
    persist_output: Callable[[bytes], None] | None = None,
    parse_output: bool = True,
    persist_timed_output: Callable[[bytes, str, int], None] | None = None,
    *,
    launch_scope: FpingLaunchScope | None = None,
) -> Iterator[FpingV5Sample]:
    if launch_scope is not None and (
        type(launch_scope) is not FpingLaunchScope or stop_event is not launch_scope.stop_event
    ):
        raise ValueError("fping launch scope must own the exact stop event")
    if persist_output is not None and persist_timed_output is not None:
        raise ValueError("choose one fping output capture contract")
    binary = persist_output is not None or persist_timed_output is not None
    if not parse_output and (not binary or count_json is not None or output_jsonl_path or output_raw_log_path):
        raise ValueError("raw-only fping requires a sink and no analysis outputs or parsed limit")
    if stop_event is not None and stop_event.is_set():
        return
    paths = resolve_fping_v5_paths(project_root, fping_path)
    args = build_fping_v5_args(
        paths.fping_path,
        target,
        period_ms,
        timeout_ms,
        packet_size,
        targets=targets,
        interval_ms=interval_ms,
        native_timestamps=native_timestamps,
    )
    raw_file = _open_text(output_raw_log_path)
    jsonl_file = None
    try:
        jsonl_file = _open_text(output_jsonl_path)
        parsed_count = 0
        stop_event = stop_event or threading.Event()
        with _owned_fping_v5_process(
            args, cwd=paths.fping_path.parent, binary=binary, native_timestamps=native_timestamps,
            stop_event=stop_event, process_started_event=process_started_event, process_observer=process_observer,
            launch_scope=launch_scope,
        ) as process:
            if process is None:
                return
            if process.stdout is None:
                if binary:
                    raise FpingOutputError("fping output stream unavailable; capture incomplete")
                return
            # Only the opted-in adapter sees exact combined stdout/stderr bytes.
            # Legacy callers retain text mode, decoding and iteration unchanged.
            lines = process.stdout if not binary else iter(
                lambda: process.stdout.readline(FPING_OUTPUT_LIMIT + 1), b"",
            )
            for line in lines:
                received_ts = datetime.now().astimezone().isoformat(timespec="milliseconds") if parse_output or persist_timed_output is not None else ""
                if binary:
                    if type(line) is not bytes or len(line) > FPING_OUTPUT_LIMIT:
                        raise FpingOutputError("fping output record exceeds the byte limit; capture incomplete")
                    try:
                        if persist_timed_output is not None:
                            persist_timed_output(line, received_ts, int(timeout_ms))
                        elif persist_output is not None:
                            persist_output(line)
                    except Exception as exc:
                        raise FpingOutputError(f"fping output durability unconfirmed: {type(exc).__name__}") from exc
                if stop_event.is_set():
                    break
                if not parse_output:
                    continue
                if isinstance(line, bytes):
                    line = line.decode("utf-8", errors="replace")
                if raw_file is not None:
                    raw_file.write(f"{received_ts} {line}")
                    raw_file.flush()
                sample = parse_fping_v5_json_line(line, received_ts, int(timeout_ms))
                if sample is not None:
                    parsed_count += 1
                    if jsonl_file is not None:
                        jsonl_file.write(json.dumps(sample.as_dict(), ensure_ascii=False) + "\n")
                        jsonl_file.flush()
                    yield sample
                    if count_json is not None and parsed_count >= int(count_json):
                        break
            if count_json is None and not stop_event.is_set():
                return_code = process.poll()
                if return_code is None:
                    try:
                        return_code = process.wait(timeout=0.2)
                    except subprocess.TimeoutExpired:
                        raise RuntimeError(
                            "fping stdout closed unexpectedly while the process was still running"
                        ) from None
                raise RuntimeError(
                    f"fping process exited unexpectedly with code {return_code}"
                )
    finally:
        if raw_file is not None:
            raw_file.close()
        if jsonl_file is not None:
            jsonl_file.close()


@contextmanager
def _owned_fping_v5_process(
    args: list[str], *, cwd: Path, binary: bool, native_timestamps: bool, stop_event: threading.Event,
    process_started_event: threading.Event | None, process_observer: Callable[[subprocess.Popen[str]], None] | None,
    launch_scope: FpingLaunchScope | None,
) -> Iterator[subprocess.Popen[str] | None]:
    """Keep the original child through registration, output use and native drain.

    This is a cooperative ownership handoff, not a short atomic commit. Popen
    and registration are not time-certified and must not run under a Deep MR
    owner lock. A Popen exception propagates, not a positive no-spawn receipt.
    """
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process: subprocess.Popen[str] | None = None
    process_done = threading.Event()
    stop_watcher: threading.Thread | None = None
    try:
        # Only the opted-in owner orders stop with the launch claim. Popen
        # always runs outside the claim lock and carries no OS deadline proof.
        admitted = launch_scope.try_claim() if launch_scope is not None else not stop_event.is_set()
        if not admitted:
            yield None
            return
        process = subprocess.Popen(
            args,
            **({"env": {**os.environ, "NETCONSOLE_FPING_HEARTBEAT": "1"}} if native_timestamps else {}),
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            **({"text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1}
               if not binary else {"text": False, "bufsize": -1}),
            creationflags=creationflags,
        )
        if launch_scope is not None:
            launch_scope.record_child(process)
        if process_started_event is not None:
            process_started_event.set()
        shutdown_manager.register_process(process, "fping", kind="internal_tool", shutdown_policy="terminate")
        if process_observer is not None:
            process_observer(process)
        stop_watcher = threading.Thread(
            target=_watch_stop_event,
            args=(process, stop_event, process_done),
            name="fping-stop-watcher",
            daemon=True,
        )
        stop_watcher.start()
        yield process
    finally:
        process_done.set()
        try:
            if stop_watcher is not None and stop_watcher.ident is not None:
                stop_watcher.join(timeout=4.5)
            if process is not None:
                if stop_watcher is not None and stop_watcher.is_alive():
                    raise FpingProcessExitUnconfirmed("fping stop is still in progress", stop_watcher=stop_watcher)
                try:
                    _stop_process(process)
                except Exception as exc:
                    if process.poll() is None:
                        raise FpingProcessExitUnconfirmed("fping exit was not confirmed") from exc
                if process.poll() is None:
                    raise FpingProcessExitUnconfirmed("fping exit was not confirmed")
                shutdown_manager.unregister_process(process)
        finally:
            if process is not None and process.stdout is not None:
                process.stdout.close()


def _combined_output(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout or ''}\n{result.stderr or ''}"


def _open_text(path: Path | None):
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("w", encoding="utf-8", errors="replace")


def _stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def _watch_stop_event(
    process: subprocess.Popen[str],
    stop_event: threading.Event,
    process_done: threading.Event,
) -> None:
    while not process_done.wait(0.05):
        if stop_event.is_set():
            try:
                _stop_process(process)
            except Exception:
                # The owning runner retries/validates synchronously before
                # deregistration; a watcher exception is not exit evidence.
                pass
            return
