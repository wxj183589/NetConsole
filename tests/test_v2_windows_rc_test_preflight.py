"""No commands run; only a disposable RC TEST directory fixture is inspected."""
import ctypes
from ctypes import wintypes
import os
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from netconsole.storage import v2_windows_rc_test_preflight as rc

_RUN = "probe-1"
_NATIVE = pytest.mark.skipif(os.name != "nt", reason="requires Windows local NTFS")


def _configure_test_env(monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"),
        ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_DEV_REAL_DATA"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def test_env(monkeypatch):
    _configure_test_env(monkeypatch)


def test_rejects_wrong_mode_role_run_and_overrides_before_native(test_env, monkeypatch):
    def unexpected():
        pytest.fail("invalid fixture reached a native handle")

    monkeypatch.setattr(rc, "_IS_WINDOWS", True)
    monkeypatch.setattr(rc, "_Win32", unexpected)
    for bad in ("../run", "foo:ads", "run.", "C:\\x", "CON", "LPT9", "x" * 49):
        with pytest.raises(ValueError, match="role and safe run"), rc.pin_windows_rc_test_directories(rc.RcTestRole.INSTALLED, bad):
            pytest.fail("unsafe run accepted")
    with pytest.raises(ValueError, match="role and safe run"), rc.pin_windows_rc_test_directories("installed", _RUN):
        pytest.fail("untyped role accepted")
    for key, value in (
        ("NETCONSOLE_DATA_ROOT", ""),
        ("NETCONSOLE_RUNTIME_ROOT", "opaque"),
        ("NETCONSOLE_DEV_REAL_DATA", "1"),
        ("NETCONSOLE_RUNTIME_MODE", "desktop-packaged"),
        ("NETCONSOLE_STORAGE_MODE", "persistent"),
        ("NETCONSOLE_COLLECTION_MODE", "enabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1"),
    ):
        with monkeypatch.context() as isolated:
            isolated.setenv(key, value)
            with pytest.raises(ValueError, match="isolated TEST"), rc.pin_windows_rc_test_directories(rc.RcTestRole.INSTALLED, _RUN):
                pytest.fail("unsafe flags accepted")


def test_native_composition_holds_both_distinct_roles_and_unwinds(test_env, monkeypatch):
    monkeypatch.setattr(rc, "_IS_WINDOWS", True)
    monkeypatch.setattr(rc, "repository_workspace_root", lambda: PureWindowsPath("X:/owned"))
    opened, held, checked = [], [], []
    problem = ""

    class FakeNative:
        def open_checked(self, path, stack, *, directory, read_control=False):
            assert directory
            assert path.parent == path or path.parent in held
            if problem == f"unsafe-{path.name}":
                raise ValueError("native no-follow denied")
            opened.append(path)
            held.append(path)
            stack.callback(lambda: held.remove(path))
            index = opened.index(path)
            if path.name == "profile-portable" and problem == "duplicate":
                index -= 1
            volume = 9 if path.name == "profile-portable" and problem == "volume" else 3
            return path, SimpleNamespace(volume=volume, file_id=index.to_bytes(16, "little"))

        def _require_local_ntfs(self, drive, handle):
            assert drive == "X:\\"
            assert handle == opened[0]

    class FakeAcl:
        def check(self, path, *, protected):
            assert protected and path in held
            checked.append(path.name)

    monkeypatch.setattr(rc, "_Win32", FakeNative)
    monkeypatch.setattr(rc, "_PrivateCaptureAcl", FakeAcl)
    for role in rc.RcTestRole:
        opened.clear()
        checked.clear()
        with pytest.raises(RuntimeError, match="fixture stop"):
            with rc.pin_windows_rc_test_directories(role, _RUN) as result:
                assert result is None
                assert tuple(path.name for path in held[-3:]) == (_RUN, f"active-{role.value}", f"profile-{role.value}")
                assert checked == [_RUN, f"active-{role.value}", f"profile-{role.value}"]
                raise RuntimeError("fixture stop")
        assert not held
    for problem, error in (
        ("unsafe-rc-owner", "no-follow"), ("unsafe-active-portable", "no-follow"),
        ("unsafe-profile-portable", "no-follow"), ("duplicate", "distinct"), ("volume", "volume boundary"),
    ):
        opened.clear()
        with pytest.raises(ValueError, match=error), rc.pin_windows_rc_test_directories(rc.RcTestRole.PORTABLE, _RUN):
            pytest.fail("native negative case accepted")
        assert not held


def _set_fixture_acl(root, path, *, protected=True):
    # The fixture owns this new object; never pass in a host/environment path.
    assert path.is_relative_to(root) and path.is_dir() and not path.is_symlink() and not path.is_junction()
    assert path.resolve(strict=True) == path
    native = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    owner = rc._PrivateCaptureAcl()._owner
    convert = native.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = wintypes.BOOL
    apply_acl = native.SetFileSecurityW
    apply_acl.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    apply_acl.restype = wintypes.BOOL
    free = kernel.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    if not convert(f"D:{'P' if protected else ''}(A;OICI;FA;;;{owner})", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = 4 | (0x80000000 if protected else 0x20000000)
        if not apply_acl(str(path), flags, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if free(descriptor):
            raise ctypes.WinError(ctypes.get_last_error())


@pytest.fixture
def native_run(tmp_path, test_env, monkeypatch):
    workspace = tmp_path.resolve(strict=True)
    assert workspace == tmp_path and workspace.is_dir()
    monkeypatch.setattr(rc, "repository_workspace_root", lambda: workspace)
    run = workspace / "test-data" / "NetConsole" / "_runs" / "rc-owner" / _RUN
    run.mkdir(parents=True)
    _set_fixture_acl(workspace, run)
    for role in rc.RcTestRole:
        for kind in ("active", "profile"):
            path = run / f"{kind}-{role.value}"
            path.mkdir()
            _set_fixture_acl(workspace, path)
    return workspace, run


@_NATIVE
@pytest.mark.parametrize("role", tuple(rc.RcTestRole))
def test_run_and_each_selected_sibling_resist_rename_until_scope_exits(native_run, role):
    _, run = native_run
    directories = (run, run / f"active-{role.value}", run / f"profile-{role.value}")
    with pytest.raises(RuntimeError, match="done"):
        with rc.pin_windows_rc_test_directories(role, _RUN) as result:
            assert result is None
            for path in directories:
                with pytest.raises(OSError) as caught:
                    path.rename(path.with_name(f"moved-{path.name}"))
                assert caught.value.winerror == 32
            raise RuntimeError("done")
    for path in reversed(directories):
        other = path.rename(path.with_name(f"moved-{path.name}"))
        other.rename(path)


@_NATIVE
@pytest.mark.parametrize("kind", ("active", "profile"))
def test_requires_each_leaf_acl_to_be_protected(native_run, kind):
    workspace, run = native_run
    path = run / f"{kind}-installed"
    _set_fixture_acl(workspace, path, protected=False)
    try:
        with pytest.raises(ValueError, match="protected from inheritance"):
            with rc.pin_windows_rc_test_directories(rc.RcTestRole.INSTALLED, _RUN):
                pytest.fail("unprotected leaf accepted")
    finally:
        _set_fixture_acl(workspace, path)
    with rc.pin_windows_rc_test_directories(rc.RcTestRole.INSTALLED, _RUN):
        pass


@_NATIVE
@pytest.mark.parametrize("kind", ("active", "profile"))
def test_each_leaf_reparse_point_is_rejected(native_run, kind):
    _, run = native_run
    path = run / f"{kind}-portable"
    separate = path.rename(run / f"separate-{kind}")
    try:
        try:
            path.symlink_to(separate, target_is_directory=True)
        except OSError as exc:
            if exc.winerror == 1314:
                pytest.skip("existing Windows account cannot create a disposable symlink without elevation")
            raise
        try:
            with pytest.raises(ValueError, match="alias"):
                with rc.pin_windows_rc_test_directories(rc.RcTestRole.PORTABLE, _RUN):
                    pytest.fail("reparse leaf accepted")
        finally:
            path.unlink()
    finally:
        separate.rename(path)
