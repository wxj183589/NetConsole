"""Bounded stdout evidence for the private Windows TEST loopback capture."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Event
from time import monotonic

from netconsole.core.ping.fping_v5_runner import (
    FpingProcessExitUnconfirmed, _stop_process, resolve_fping_v5_paths,
)
from netconsole.core.shutdown_manager import shutdown_manager

LOOPBACK = "127.0.0.1"
_LOOPBACK_COUNT = 3
_TIMEOUT_MS = 100
_MAX_FRAME = 4096


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate finite fping JSON field")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("non-finite finite fping JSON number")


def _check_frame(line: bytes, sequence: int) -> None:
    if len(line) > _MAX_FRAME or not line.endswith(b"\n"):
        raise ValueError("finite fping requires one bounded LF record")
    payload = json.loads(
        line.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant,
    )
    kind = "resp" if sequence < _LOOPBACK_COUNT else "summary"
    if type(payload) is not dict or set(payload) != {kind}:
        raise ValueError("unexpected finite fping record")
    body = payload[kind]
    if type(body) is not dict or body.get("host") != LOOPBACK:
        raise ValueError("wrong finite fping target")
    if kind == "summary":
        if any(type(body.get(key)) is not int or body[key] != value for key, value in (
            ("xmt", _LOOPBACK_COUNT), ("rcv", _LOOPBACK_COUNT), ("loss", 0),
        )):
            raise ValueError("finite fping summary does not match the capture")
    else:
        rtt = body.get("rtt")
        if (
            type(body.get("seq")) is not int or body["seq"] != sequence
            or type(body.get("size")) is not int or not 1 <= body["size"] <= 65_507
            or set(body) != {"host", "seq", "size", "rtt"}
            or type(rtt) not in (int, float) or not 0 <= rtt <= _TIMEOUT_MS
        ):
            raise ValueError("invalid finite fping response")


def _capture(
    read_available: Callable[[], bytes | None],
    returncode: Callable[[], int | None],
    persist: Callable[[bytes, str, int], None],
    stop: Event,
    deadline: float,
) -> int:
    pending = bytearray()
    count = 0
    eof = False
    while not (eof and (code := returncode()) is not None):
        if stop.is_set() or monotonic() >= deadline:
            raise TimeoutError("finite fping did not complete in scope")
        chunk = b"" if eof else read_available()
        if chunk is None:
            eof = True
            continue
        if not chunk:
            stop.wait(0.01)
            continue
        if len(chunk) > _MAX_FRAME:
            raise ValueError("finite fping read exceeded its bound")
        pending.extend(chunk)
        while (end := pending.find(b"\n")) >= 0:
            if stop.is_set() or monotonic() >= deadline:
                raise TimeoutError("finite fping did not complete in scope")
            line = bytes(pending[:end + 1])
            del pending[:end + 1]
            if count > _LOOPBACK_COUNT or len(line) > _MAX_FRAME:
                raise ValueError("finite fping output exceeded its configured count or size")
            persist(line, datetime.now().astimezone().isoformat(timespec="milliseconds"), _TIMEOUT_MS)
            _check_frame(line, count)
            count += 1
        if len(pending) >= _MAX_FRAME:
            raise ValueError("finite fping record exceeded its byte limit")
    if stop.is_set() or monotonic() >= deadline:
        raise TimeoutError("finite fping did not complete in scope")
    if pending or count != _LOOPBACK_COUNT + 1 or code != 0:
        raise ValueError("finite fping output was not a complete successful capture")
    return count


def _windows_pipe_reader(fd: int) -> Callable[[], bytes | None]:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel.PeekNamedPipe
    peek.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    peek.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(fd)

    def read_available():
        available = wintypes.DWORD()
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            error = ctypes.get_last_error()
            if error == 109:  # ERROR_BROKEN_PIPE: all writers closed
                return None
            raise ctypes.WinError(error)
        if not available.value:
            return b""
        chunk = os.read(fd, min(available.value, _MAX_FRAME))
        return chunk or None

    return read_available


def _run_windows_finite_loopback(
    bundled_executable: Path,
    persist: Callable[[bytes, str, int], None],
    stop: Event,
) -> int:
    """Run only the fixed finite loopback command after the TEST owner admits it."""
    if os.name != "nt" or stop.is_set():
        raise ValueError("finite fping requires a live Windows TEST capture")
    paths = resolve_fping_v5_paths(fping_path=bundled_executable)
    env = dict(os.environ)
    env.pop("NETCONSOLE_FPING_HEARTBEAT", None)
    child = subprocess.Popen(
        [str(paths.fping_path), "-J", "-c", str(_LOOPBACK_COUNT), "-b", "64",
         "-p", "100", "-t", str(_TIMEOUT_MS), LOOPBACK],
        cwd=paths.fping_path.parent, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    registered = None
    try:
        registered = shutdown_manager.register_process(child, "fping-test-finite")
        if registered is None or child.stdout is None:
            raise RuntimeError("finite fping did not receive owned process and output")
        return _capture(
            _windows_pipe_reader(child.stdout.fileno()), child.poll,
            persist, stop, monotonic() + 5,
        )
    finally:
        try:
            if child.poll() is None:
                try:
                    _stop_process(child)
                except Exception as error:
                    if child.poll() is None:
                        raise FpingProcessExitUnconfirmed("finite fping exit unconfirmed") from error
            if child.poll() is None:
                raise FpingProcessExitUnconfirmed("finite fping exit unconfirmed")
            if registered is not None:
                shutdown_manager.unregister_process(child)
        finally:
            if child.stdout is not None:
                child.stdout.close()
