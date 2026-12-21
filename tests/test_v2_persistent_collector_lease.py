"""A real synthetic Static DB; Windows native ownership is emulated here."""

from contextlib import ExitStack, contextmanager
import os
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment


@pytest.fixture
def enrolled(monkeypatch, tmp_path):
    root = tmp_path / "synthetic-catalog"
    leaf = root / "8"
    leaf.mkdir(parents=True)
    _build_integer_site(leaf, 8)
    guard = leaf / collector._GUARD
    guard.touch()
    volume = 7
    pins = {
        "root_file_id": "a" * 32, "static_snapshot_sha256": "f" * 64,
        "root_volume_id": f"{volume:016x}",
    }
    marker = {
        **pins, "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2",
        "state": "READY", "site_id": 8, "site_schema": 3,
    }
    marker_bytes = json.dumps(marker).encode()
    (root / collector._ROOT_MARKER).write_bytes(marker_bytes)
    enrollment = TrustedV2CatalogEnrollment(
        root, 8, hashlib.sha256(marker_bytes).hexdigest(), pins["root_volume_id"],
        pins["root_file_id"], pins["static_snapshot_sha256"],
    )
    guard_id = b"g" * 16
    opened, exclusive = [], set()

    class Driver:
        def open_checked(self, path, stack, *, directory, read_control, raw_writer=False, snapshot_reader=False, pinned_index=False):
            assert read_control
            if not path.exists():
                raise FileNotFoundError(path)
            assert directory is path.is_dir()
            assert not path.is_symlink()
            assert raw_writer is (path == guard)
            assert pinned_index is (path == leaf / "tasks.sqlite3")
            assert snapshot_reader is (not directory and not raw_writer and not pinned_index)
            opened.append(path)
            if raw_writer:
                if path in exclusive:
                    raise PermissionError("synthetic native sharing violation")
                exclusive.add(path)
                stack.callback(exclusive.remove, path)
            native_id = guard_id if path == guard else b"t" * 16 if pinned_index else b"o" * 16
            return path, SimpleNamespace(volume=volume, file_id=native_id)

        def snapshot_length(self, handle, limit):
            size = handle.stat().st_size
            if size > limit:
                raise ValueError("file exceeded snapshot bound")
            return size

        def read_snapshot(self, handle, size):
            return handle.read_bytes()[:size]

        def snapshot_chunks(self, handle, length):
            yield self.read_snapshot(handle, min(length, 1024))

    @contextmanager
    def pin(path):
        assert path == root
        yield SimpleNamespace(
            api=Driver(), acl=SimpleNamespace(check=lambda path, protected: None),
            volume_id=pins["root_volume_id"], file_id=pins["root_file_id"],
        )

    monkeypatch.setattr(collector, "pin_persistent_windows_root", pin)
    approval = collector.ApprovedV2CollectorReservation(enrollment, guard_id.hex())
    return approval, leaf, guard, opened, exclusive


def _snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_reserves_exactly_one_existing_guard_and_never_mutates(enrolled):
    approval, leaf, guard, opened, exclusive = enrolled
    before = _snapshot(approval.enrollment.root)
    with collector.reserve_persistent_v2_collector(approval) as catalog:
        assert exclusive == {guard}
        assert not catalog.list_devices().items
        with pytest.raises(PermissionError, match="sharing violation"), collector.reserve_persistent_v2_collector(approval):
            pytest.fail("second writer entered")
        assert exclusive == {guard}
        assert leaf / "static.sqlite3" in opened
        assert leaf / "tasks.sqlite3" not in opened
        assert leaf / "history.sqlite3" not in opened
    assert not exclusive
    with pytest.raises(ValueError, match="lease .* not active"):
        catalog.list_devices()
    with collector.reserve_persistent_v2_collector(approval):
        assert exclusive == {guard}
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.parametrize("drift", ["wrong-root", "wrong-site", "wrong-guard", "nonempty-guard", "live-static"])
def test_collector_reservation_denies_drift_and_releases(enrolled, drift):
    approval, leaf, guard, _opened, exclusive = enrolled
    if drift == "wrong-root":
        approval = replace(approval, enrollment=replace(approval.enrollment, approved_root_file_id="e" * 32))
    elif drift == "wrong-site":
        approval = replace(approval, enrollment=replace(approval.enrollment, site_id=9))
    elif drift == "wrong-guard":
        approval = replace(approval, guard_file_id="b" * 32)
    elif drift == "nonempty-guard":
        guard.write_bytes(b"x")
    else:
        (leaf / "static.sqlite3-wal").touch()
    before = _snapshot(approval.enrollment.root)
    with pytest.raises(ValueError), collector.reserve_persistent_v2_collector(approval):
        pytest.fail("drifted reservation entered")
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows file sharing")
def test_native_guard_share_refuses_competing_writer_and_reopens(tmp_path):
    from netconsole.storage.v2_windows_capture_probe import _Win32

    guard = tmp_path / collector._GUARD
    guard.touch()
    api = _Win32()
    with ExitStack() as held:
        handle, identity = api.open_checked(guard, held, directory=False, raw_writer=True)
        assert api.snapshot_length(handle, 1) == 0
        with ExitStack() as contender, pytest.raises(OSError) as raised:
            api.open_checked(guard, contender, directory=False, raw_writer=True)
        assert raised.value.winerror == 32
    with ExitStack() as reopened:
        _, actual = api.open_checked(guard, reopened, directory=False, raw_writer=True)
        assert actual.volume == identity.volume and bytes(actual.file_id) == bytes(identity.file_id)
    assert guard.read_bytes() == b""


def test_optional_tasks_identity_pin_does_not_modify_or_export_a_writer(enrolled):
    approval, leaf, guard, opened, exclusive = enrolled
    before = _snapshot(approval.enrollment.root)
    with collector.reserve_persistent_v2_collector(approval, approved_tasks_file_id=(b"t" * 16).hex()) as catalog:
        assert exclusive == {guard}
        assert not catalog.list_devices().items
        assert leaf / "tasks.sqlite3" in opened
        assert leaf / "dynamic.sqlite3" not in opened
        assert leaf / "history.sqlite3" not in opened
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.parametrize("drift", ["wrong-file", "wrong-domain", "pending-journal", "missing"])
def test_tasks_preflight_fails_closed_and_releases_guard(enrolled, drift):
    approval, leaf, _guard, _opened, exclusive = enrolled
    tasks = leaf / "tasks.sqlite3"
    expected_id = (b"t" * 16).hex()
    if drift == "wrong-file":
        expected_id = (b"o" * 16).hex()
    elif drift == "wrong-domain":
        tasks.write_bytes((leaf / "dynamic.sqlite3").read_bytes())
    elif drift == "pending-journal":
        (leaf / "tasks.sqlite3-journal").write_bytes(b"pending")
    else:
        tasks.rename(leaf / "not-the-approved-tasks")
    before = _snapshot(approval.enrollment.root)
    with pytest.raises((ValueError, FileNotFoundError)), collector.reserve_persistent_v2_collector(
        approval, approved_tasks_file_id=expected_id,
    ):
        pytest.fail("invalid Tasks file admitted")
    assert not exclusive
    assert _snapshot(approval.enrollment.root) == before


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows file sharing")
def test_native_tasks_pin_allows_sqlite_open_but_prevents_replacement(tmp_path):
    import sqlite3
    from netconsole.storage.v2_windows_capture_probe import _Win32

    tasks = tmp_path / "tasks.sqlite3"
    with sqlite3.connect(tasks) as db:
        db.execute("CREATE TABLE synthetic (id INTEGER PRIMARY KEY)")
    db.close()
    api = _Win32()
    with ExitStack() as held:
        api.open_checked(tasks, held, directory=False, pinned_index=True)
        with sqlite3.connect(tasks.as_uri() + "?mode=rw", uri=True) as db:
            db.execute("INSERT INTO synthetic VALUES (1)")
        db.close()
        with pytest.raises(OSError):
            tasks.rename(tmp_path / "moved")
    tasks.rename(tmp_path / "moved")
