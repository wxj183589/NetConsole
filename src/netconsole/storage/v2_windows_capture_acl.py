"""Windows DACL checks on already-open handles in isolated capture tests."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

# Numeric Windows constants; compare SID values, not localized account names.
_ALLOWED_OS_SIDS = {"S-1-5-18", "S-1-5-32-544"}
_TOKEN_QUERY = 8
_TOKEN_USER = 1
_SE_FILE_OBJECT = 1
_OWNER_AND_DACL = 0x5
_ACL_SIZE_INFORMATION = 2
_DACL_PROTECTED = 0x1000
_ACCESS_ALLOWED_ACE = 0
_HEADER_AND_MASK_BYTES = 8


class _AclSize(ctypes.Structure):
    _fields_ = [("ace_count", wintypes.DWORD), ("used", wintypes.DWORD), ("free", wintypes.DWORD)]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("ace_type", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", wintypes.WORD),
    ]


def _function(dll, name: str, result, *arguments):
    function = getattr(dll, name)
    function.argtypes = list(arguments)
    function.restype = result
    return function


class _PrivateCaptureAcl:
    """Require a caller-owned DACL without access for unrelated identities.

    The caller pins directory identities separately. A passed check is not a
    claim that the same owner, SYSTEM, or an administrator cannot change them.
    """

    def __init__(self) -> None:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._close = _function(kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
        self._free = _function(kernel, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
        self._current_process = _function(kernel, "GetCurrentProcess", wintypes.HANDLE)
        self._open_token = _function(
            adv, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
        )
        self._token_info = _function(
            adv, "GetTokenInformation", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        )
        self._valid_sid = _function(adv, "IsValidSid", wintypes.BOOL, ctypes.c_void_p)
        self._sid_length = _function(adv, "GetLengthSid", wintypes.DWORD, ctypes.c_void_p)
        self._sid_string = _function(
            adv, "ConvertSidToStringSidW", wintypes.BOOL, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_security = _function(
            adv, "GetSecurityInfo", wintypes.DWORD, wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_control = _function(
            adv, "GetSecurityDescriptorControl", wintypes.BOOL, ctypes.c_void_p,
            ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD),
        )
        self._get_acl = _function(
            adv, "GetAclInformation", wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int,
        )
        self._get_ace = _function(
            adv, "GetAce", wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        )
        self._owner = self._current_user()
        self._allowed = _ALLOWED_OS_SIDS | {self._owner}

    def _string(self, sid: int) -> str:
        if not sid or not self._valid_sid(sid):
            raise ValueError("invalid TEST capture security identity")
        buffer = ctypes.c_void_p()
        if not self._sid_string(sid, ctypes.byref(buffer)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(buffer.value)
        finally:
            self._free(buffer)

    def _current_user(self) -> str:
        token = wintypes.HANDLE()
        if not self._open_token(self._current_process(), _TOKEN_QUERY, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            size = wintypes.DWORD()
            self._token_info(token, _TOKEN_USER, None, 0, ctypes.byref(size))
            if not ctypes.sizeof(ctypes.c_void_p) <= size.value <= 65536:
                raise ValueError("invalid Windows identity token size")
            token_user = ctypes.create_string_buffer(size.value)
            if not self._token_info(token, _TOKEN_USER, token_user, size, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            sid = ctypes.c_void_p.from_buffer(token_user).value
            return self._string(sid)
        finally:
            self._close(token)

    def check(self, handle: int, *, protected: bool) -> None:
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        code = self._get_security(
            handle, _SE_FILE_OBJECT, _OWNER_AND_DACL, ctypes.byref(owner), None,
            ctypes.byref(dacl), None, ctypes.byref(descriptor),
        )
        if code:
            raise ctypes.WinError(code)
        try:
            if not owner.value or not dacl.value or self._string(owner.value) != self._owner:
                raise ValueError("TEST capture owner or DACL is not private")
            control, revision = wintypes.WORD(), wintypes.DWORD()
            if not self._get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                raise ctypes.WinError(ctypes.get_last_error())
            if protected and not control.value & _DACL_PROTECTED:
                raise ValueError("TEST run DACL must be protected from inheritance")
            info = _AclSize()
            if not self._get_acl(dacl, ctypes.byref(info), ctypes.sizeof(info), _ACL_SIZE_INFORMATION):
                raise ctypes.WinError(ctypes.get_last_error())
            if not 1 <= info.ace_count <= 64:
                raise ValueError("empty or unsupported TEST capture DACL")
            owner_allowed = False
            for index in range(info.ace_count):
                ace = ctypes.c_void_p()
                if not self._get_ace(dacl, index, ctypes.byref(ace)):
                    raise ctypes.WinError(ctypes.get_last_error())
                header = _AceHeader.from_address(ace.value)
                if header.ace_type != _ACCESS_ALLOWED_ACE or header.size < _HEADER_AND_MASK_BYTES + 8:
                    raise ValueError("unsupported TEST capture ACL entry")
                sid = ace.value + _HEADER_AND_MASK_BYTES
                sid_size = self._sid_length(sid)
                if not 8 <= sid_size <= header.size - _HEADER_AND_MASK_BYTES:
                    raise ValueError("malformed TEST capture ACL identity")
                value = self._string(sid)
                if value not in self._allowed:
                    raise ValueError("TEST capture DACL grants access to an unrelated identity")
                owner_allowed |= value == self._owner
            if not owner_allowed:
                raise ValueError("TEST capture DACL does not grant owner access")
        finally:
            self._free(descriptor)
