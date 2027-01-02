"""Atomic creation of one new owner-protected native CONTROL child."""

import ctypes
from ctypes import wintypes
import re
import sys

from netconsole.storage.v2_catalog_operator_receipt import _protected_profile


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wintypes.BOOL)]


def _create_native_directory(path, owner: str):
    """Create with a protected DACL in the same syscall, never chmod an existing object."""
    if sys.platform != "win32" or not re.fullmatch(r"S-1-[0-9]+(?:-[0-9]+)+", owner):
        raise PermissionError("local Windows owner identity required")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                        ctypes.POINTER(wintypes.DWORD))
    convert.restype = wintypes.BOOL
    create = kernel.CreateDirectoryW
    create.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes))
    create.restype = wintypes.BOOL
    free = kernel.LocalFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    # Protected DACL, current exact owner, SYSTEM and Administrators only.
    # Child files inherit these ACEs; no broad user or inherited parent ACL.
    sddl = f"O:{owner}D:P(A;OICI;FA;;;{owner})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    if not convert(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        if not create(str(path), ctypes.byref(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        free(descriptor)


def _create_evidence_profile(control, *, name: str, forbidden: set[str]) -> tuple[str, str]:
    """Exact child of a caller-held independent protected Catalog CONTROL."""
    if control.canonical_root.name != "catalog-control" or name not in {"syslog-evidence", "heartbeat-evidence"}:
        raise PermissionError("fixed Catalog CONTROL directory required")
    path = control.canonical_root / name
    # CREATE_NEW equivalent for directories. A pre-existing or partial path
    # fails, never changes permissions and is never automatically adopted.
    _create_native_directory(path, control.acl._owner)
    with _protected_profile(path) as child:
        if (
            child.canonical_root != path or child.volume_id != control.volume_id
            or child.file_id in forbidden | {control.file_id}
        ):
            raise PermissionError("new native evidence directory identity unconfirmed")
        if next(path.iterdir(), None) is not None:
            raise PermissionError("new native evidence directory is not empty")
        return child.volume_id, child.file_id


def create_syslog_evidence_profile(control, *, forbidden: set[str]) -> tuple[str, str]:
    return _create_evidence_profile(control, name="syslog-evidence", forbidden=forbidden)


def create_heartbeat_evidence_profile(control, *, forbidden: set[str]) -> tuple[str, str]:
    return _create_evidence_profile(control, name="heartbeat-evidence", forbidden=forbidden)
