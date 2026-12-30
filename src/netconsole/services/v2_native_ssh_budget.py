"""Outbound SSH slots shared by fixed Product children of one Windows operator."""

import ctypes
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from ctypes import wintypes
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock

from netconsole.core.v2_collection_resources import ResourceBudget
from netconsole.storage.v2_persistent_bootstrap import (
    HeldPrivateWindowsDirectory,
    pin_operator_private_windows_profile,
)


_CAPACITY = ResourceBudget().max_connections
_LOCK_FILE = "ssh-connection-budget.lock"
_WAIT_SECONDS = 0.05
_GENERIC_READ_WITH_CONTROL = 0x80020000
_FILE_SHARE_READ = 1
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_OPEN_REPARSE_POINT = 0x00200000
_ERROR_LOCK_VIOLATION = 33
_slots = BoundedSemaphore(_CAPACITY)
_binding_lock = Lock()
_operator_budget = None


class _NativeSshBudgetUnavailable(RuntimeError):
    pass


@dataclass(slots=True)
class _DispatchLease:
    release: Callable[[], None] | None


_dispatch_lease: ContextVar[_DispatchLease | None] = ContextVar("native_ssh_dispatch_lease", default=None)


class _OperatorSshBudget:
    def __init__(self, operator: HeldPrivateWindowsDirectory, held: ExitStack) -> None:
        self.operator = operator
        self.path = operator.canonical_root / _LOCK_FILE
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.lock_byte, self.unlock_byte = kernel.LockFile, kernel.UnlockFile
        region = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        for routine in (self.lock_byte, self.unlock_byte):
            routine.argtypes = region
            routine.restype = wintypes.BOOL
        # One empty file is complete as soon as it exists. The fixed offsets
        # can be locked beyond EOF. Every handle denies writes and deletion.
        _, self.file_id = self._open(held, create=True)
        self.closed = Event()

    def _open(self, held: ExitStack, *, create: bool = False) -> tuple[int, bytes]:
        operator = self.operator
        api = operator.api
        handle = api.create(
            str(self.path), _GENERIC_READ_WITH_CONTROL, _FILE_SHARE_READ,
            None, _OPEN_ALWAYS if create else _OPEN_EXISTING, _OPEN_REPARSE_POINT, None,
        )
        handle, identity = api._checked_identity(handle, held, directory=False)
        operator.acl.check(handle, protected=False)
        if f"{identity.volume:016x}" != operator.volume_id or api.snapshot_length(handle, 0) != 0:
            raise ValueError("operator SSH budget file is not empty on the approved volume")
        return handle, bytes(identity.file_id)

    def try_reserve(self) -> Callable[[], None] | None:
        with ExitStack() as held:
            handle, file_id = self._open(held)
            if file_id != self.file_id:
                raise ValueError("operator SSH budget file identity changed")
            for offset in range(_CAPACITY):
                if self.lock_byte(handle, offset, 0, 1, 0):
                    lease = held.pop_all()

                    def release() -> None:
                        try:
                            if not self.unlock_byte(handle, offset, 0, 1, 0):
                                raise ctypes.WinError(ctypes.get_last_error())
                        finally:
                            lease.close()

                    return release
                error = ctypes.get_last_error()
                if error != _ERROR_LOCK_VIOLATION:
                    raise ctypes.WinError(error)
        return None


@contextmanager
def bind_operator_native_ssh_budget(operator: Path) -> Iterator[None]:
    """Bind the process before serving a trusted fixed Product launch."""
    global _operator_budget
    with ExitStack() as held:
        authority = held.enter_context(pin_operator_private_windows_profile(operator))
        budget = _OperatorSshBudget(authority, held)
        with _binding_lock:
            if _operator_budget is not None:
                raise RuntimeError("operator SSH budget is already bound in this process")
            _operator_budget = budget
        try:
            yield
        finally:
            budget.closed.set()
            with _binding_lock:
                _operator_budget = None


def reserve_native_ssh_slot(stop: Event, *, wait: bool) -> Callable[[], None]:
    """Reserve before dialing and return an idempotent release for proven close."""
    with _binding_lock:
        budget = _operator_budget
    slots = _slots
    while not stop.is_set() and (budget is None or not budget.closed.is_set()):
        if budget is not None:
            with _binding_lock:
                if budget.closed.is_set():
                    break
                release_slot = budget.try_reserve()
        else:
            release_slot = slots.release if slots.acquire(timeout=_WAIT_SECONDS if wait else 0) else None
        if release_slot is not None:
            if stop.is_set() or (budget is not None and budget.closed.is_set()):
                release_slot()
                break
            released = False
            lock = Lock()

            def release():
                nonlocal released
                with lock:
                    if not released:
                        released = True
                        release_slot()

            return release
        if not wait:
            raise _NativeSshBudgetUnavailable("native SSH connection budget unavailable")
        if budget is not None:
            stop.wait(_WAIT_SECONDS)
    raise InterruptedError("native SSH connection wait cancelled")


@contextmanager
def _hold_dispatch_lease(lease: _DispatchLease) -> Iterator[None]:
    token = _dispatch_lease.set(lease)
    try:
        yield
    finally:
        _dispatch_lease.reset(token)
        if lease.release is not None:
            lease.release()


def try_reserve_native_ssh_dispatch(stop: Event) -> AbstractContextManager[None] | None:
    """Acquire before using a finite worker. Return None while the shared budget is full."""
    try:
        release = reserve_native_ssh_slot(stop, wait=False)
    except _NativeSshBudgetUnavailable:
        return None
    return _hold_dispatch_lease(_DispatchLease(release))


def take_native_ssh_dispatch_slot(stop: Event) -> Callable[[], None] | None:
    """Transfer the scheduled lease to the exact transport that proves its close."""
    lease = _dispatch_lease.get()
    if lease is None:
        return None
    if stop.is_set():
        raise InterruptedError("native SSH dispatch cancelled")
    release = lease.release
    if release is None:
        raise RuntimeError("native SSH dispatch lease already consumed")
    lease.release = None
    return release
