"""Shared native lease checkpoints; Win32 calls emulated, paths synthetic."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as writer
from netconsole.core import runtime_environment
from netconsole.storage import v2_persistent_bootstrap as shared


@pytest.fixture
def native(monkeypatch, tmp_path):
    # pytest owns this directory. Only remove the lexical TEST policy in this
    # fixture to exercise downstream ACL/ancestry logic; separate tests assert
    # that production entry points reject TEST paths without touching Win32.
    monkeypatch.setattr(shared, "_TEST_OR_OLD_ROOT", set())
    monkeypatch.setattr(runtime_environment, "_V2_PERSISTENT_FORBIDDEN_ROOT_NAMES", frozenset())
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "server")
    monkeypatch.setattr(shared, "_windows_available", lambda: True)
    opened, released, checks = [], [], []
    changed_volume = set()
    acl_rejected = set()

    class Driver:
        def open_checked(self, path, stack, *, directory, read_control):
            assert directory
            opened.append((path, read_control))
            stack.callback(released.append, path)
            volume = 8 if path in changed_volume else 7
            return path, SimpleNamespace(volume=volume, file_id=b"X" * 16)

        def _require_local_ntfs(self, anchor, handle):
            assert anchor == tmp_path.anchor and handle == Path(anchor)

    class Acl:
        def check(self, handle, *, protected):
            checks.append((handle, protected))
            if handle in acl_rejected:
                raise ValueError("synthetic root ACL denied")

    monkeypatch.setattr(shared, "_Win32", Driver)
    monkeypatch.setattr(shared, "_PrivateCaptureAcl", Acl)
    return tmp_path, opened, released, checks, changed_volume, acl_rejected


def test_roles_pin_every_ancestor_with_shared_actual_reader_shape(native):
    leaf, opened, released, checks, _, _ = native
    for lease in (shared.pin_persistent_windows_root, shared.pin_operator_private_windows_profile):
        opened.clear()
        released.clear()
        checks.clear()
        with lease(leaf) as held:
            chain = [*reversed(leaf.parents), leaf]
            assert opened == [(path, path == leaf) for path in chain]
            assert checks == [(leaf, True)] and not released
            assert held.canonical_root == leaf and held.volume_id == "0000000000000007"
            assert held.file_id == (b"X" * 16).hex()
        assert released == list(reversed(chain))


def test_cross_volume_and_wrong_acl_fail_and_release_all_open_handles(native):
    leaf, opened, released, checks, crossed, acl_rejected = native
    crossed.add(leaf)
    with pytest.raises(ValueError, match="crossed a volume"), shared.pin_persistent_windows_root(leaf):
        pytest.fail("cross-volume ancestry cannot be admitted")
    assert released == [path for path, _ in reversed(opened)] and not checks
    crossed.clear()
    opened.clear()
    released.clear()
    acl_rejected.add(leaf)
    with pytest.raises(ValueError, match="ACL denied"), shared.pin_operator_private_windows_profile(leaf):
        pytest.fail("unprotected receipt folder cannot be admitted")
    assert checks == [(leaf, True)]
    assert released == [path for path, _ in reversed(opened)]


def test_control_rejects_marked_data_ancestor_but_data_reads_existing_scope(native):
    leaf, opened, released, _, _, _ = native
    parent = leaf / "test-enrolled-data"
    parent.mkdir()
    (parent / ".netconsole-v2-persistent").touch()
    child = parent / "not-a-control-profile"
    child.mkdir()
    with pytest.raises(ValueError, match="cannot be in a V2 data root"), shared.pin_operator_private_windows_profile(child):
        pytest.fail("operator receipts cannot be read from a marked data-root descendant")
    assert released == [path for path, _ in reversed(opened)]
    with shared.pin_persistent_windows_root(parent) as held:
        assert held.canonical_root == parent


def test_reject_reserved_test_and_old_roots_before_native_call(monkeypatch):
    monkeypatch.setattr(shared, "_windows_available", lambda: pytest.fail("reserved path reached Win32"))
    drive = Path(Path.cwd().anchor)
    for role in (shared.pin_persistent_windows_root, shared.pin_operator_private_windows_profile):
        for name in ("test-data", "_runs", "NetConsoleData-dev"):
            with pytest.raises(ValueError, match="cannot overlap"), role(drive / name / "placeholder"):
                pytest.fail("reserved profile")
    with pytest.raises(ValueError, match="cannot overlap"), shared.pin_operator_private_windows_profile(
        drive / "NetConsoleData-dev-v2" / "placeholder",
    ):
        pytest.fail("operational root masquerading as control")


def test_data_root_rejects_test_runtime_before_native_call(monkeypatch, tmp_path):
    monkeypatch.setattr(shared, "_TEST_OR_OLD_ROOT", set())
    monkeypatch.setattr(runtime_environment, "_V2_PERSISTENT_FORBIDDEN_ROOT_NAMES", frozenset())
    monkeypatch.setattr(shared, "_windows_available", lambda: pytest.fail("TEST root reached Win32"))
    with pytest.raises(ValueError, match="TEST runtime"), shared.pin_persistent_windows_root(tmp_path):
        pytest.fail("TEST root must be rejected before native admission")


def test_reparse_and_nonwindows_fail_without_opening_native_handles(monkeypatch, tmp_path):
    monkeypatch.setattr(shared, "_TEST_OR_OLD_ROOT", set())
    monkeypatch.setattr(runtime_environment, "_V2_PERSISTENT_FORBIDDEN_ROOT_NAMES", frozenset())
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "server")
    monkeypatch.setattr(shared, "_Win32", lambda: pytest.fail("unsafe path reached native open"))
    monkeypatch.setattr(shared, "_windows_available", lambda: False)
    with pytest.raises(ValueError, match="requires Windows"), shared.pin_persistent_windows_root(tmp_path):
        pytest.fail("non-Windows data root")
    monkeypatch.setattr(shared, "_windows_available", lambda: True)
    destination = tmp_path / "target"
    destination.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(destination, target_is_directory=True)
    except OSError:
        pytest.skip("synthetic junction/symlink fixture requires link permission")
    with pytest.raises(ValueError, match="free of reparse"), shared.pin_operator_private_windows_profile(link):
        pytest.fail("linked profile")


def test_writer_still_compares_independent_pin_and_releases_shared_lease(monkeypatch, tmp_path):
    releases = []

    @contextmanager
    def lease(root):
        assert root == tmp_path
        try:
            yield SimpleNamespace(volume_id="1" * 16, file_id="2" * 32)
        finally:
            releases.append(root)

    monkeypatch.setattr(writer, "pin_persistent_windows_root", lease)
    pin = writer.IntegerPersistentBootstrapPin("1" * 16, "3" * 32, 1, "4" * 64)
    with pytest.raises(ValueError, match="independent pin"), writer._open_persistent_root(tmp_path, pin):
        pytest.fail("writer must independently approve the actual held native identity")
    assert releases == [tmp_path]
