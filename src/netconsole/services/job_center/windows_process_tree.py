"""Own and drain a Windows worker process tree with a Job Object."""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes
from typing import Callable


_PROCESS_TREE_CLOSE_QUERY_TIMEOUT_SECONDS = 0.5
_PROCESS_TREE_QUERY_INTERVAL_SECONDS = 0.01


class _JobObjectBasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _JobObjectExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobObjectBasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _JobObjectBasicAccountingInformation(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_longlong),
        ("TotalKernelTime", ctypes.c_longlong),
        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


class _WindowsJobObject:
    """持有启用 KILL_ON_JOB_CLOSE 的 Windows Job Object。"""

    # A close-only test double must explicitly set this to False. Real Job
    # Objects own a process tree and require terminate/query/close ordering.
    owns_process_tree = True

    _EXTENDED_LIMIT_INFORMATION = 9
    _BASIC_ACCOUNTING_INFORMATION = 1
    _LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

    def __init__(self, handle: int, kernel32: object) -> None:
        self._handle = handle
        self._kernel32 = kernel32
        self._lock = threading.RLock()

    @classmethod
    def bind(cls, process_handle: int, kernel32: object) -> _WindowsJobObject:
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(ctypes.get_last_error(), "创建 Windows Job Object 失败")
        try:
            information = _JobObjectExtendedLimitInformation()
            information.BasicLimitInformation.LimitFlags = cls._LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                handle,
                cls._EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(information),
                ctypes.sizeof(information),
            ):
                raise OSError(ctypes.get_last_error(), "设置 Windows Job Object 失败")
            if not kernel32.AssignProcessToJobObject(handle, process_handle):
                raise OSError(ctypes.get_last_error(), "绑定 Worker 到 Windows Job Object 失败")
            return cls(handle, kernel32)
        except Exception:
            kernel32.CloseHandle(handle)
            raise

    def close(self) -> None:
        with self._lock:
            handle = self._handle
            if not handle:
                return
            if not self._kernel32.TerminateJobObject(handle, 1):
                raise OSError(ctypes.get_last_error(), "终止 Windows Job Object 进程树失败")
            deadline = time.monotonic() + _PROCESS_TREE_CLOSE_QUERY_TIMEOUT_SECONDS
            while True:
                if self._is_empty_locked():
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Windows Job Object 进程树收口超时")
                time.sleep(min(_PROCESS_TREE_QUERY_INTERVAL_SECONDS, remaining))
            if not self._kernel32.CloseHandle(handle):
                raise OSError(ctypes.get_last_error(), "关闭 Windows Job Object 失败")
            self._handle = 0

    def is_empty(self) -> bool:
        with self._lock:
            return self._is_empty_locked()

    def _is_empty_locked(self) -> bool:
        if not self._handle:
            return True
        information = _JobObjectBasicAccountingInformation()
        returned = wintypes.DWORD()
        if not self._kernel32.QueryInformationJobObject(
            self._handle,
            self._BASIC_ACCOUNTING_INFORMATION,
            ctypes.byref(information),
            ctypes.sizeof(information),
            ctypes.byref(returned),
        ):
            raise OSError(ctypes.get_last_error(), "查询 Windows Job Object 进程树失败")
        return information.ActiveProcesses == 0

    def terminate(self) -> None:
        with self._lock:
            handle = self._handle
            if not handle:
                return
            if not self._kernel32.TerminateJobObject(handle, 1):
                raise OSError(ctypes.get_last_error(), "终止 Windows Job Object 进程树失败")


ProcessTreeGuard = _WindowsJobObject
ProcessTreeFactory = Callable[[subprocess.Popen[bytes]], ProcessTreeGuard | None]
_process_lifetime_job: ProcessTreeGuard | None = None


def _windows_job_api():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, wintypes.INT, wintypes.LPVOID, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        wintypes.INT,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def bind_windows_process_lifetime() -> None:
    """Contain managed backend descendants from creation until process exit."""
    global _process_lifetime_job
    if os.name != "nt" or _process_lifetime_job is not None:
        return
    kernel32 = _windows_job_api()
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    # The kernel owns this non-inheritable handle until process exit. Closing it
    # from Python would terminate the backend itself before normal drain finishes.
    _process_lifetime_job = _WindowsJobObject.bind(kernel32.GetCurrentProcess(), kernel32)


def windows_process_tree_factory(process: subprocess.Popen[bytes]) -> ProcessTreeGuard | None:
    if os.name != "nt":
        return None
    process_handle = getattr(process, "_handle", None)
    if not process_handle:
        raise OSError("Worker 进程句柄不可用")
    return _WindowsJobObject.bind(process_handle, _windows_job_api())
