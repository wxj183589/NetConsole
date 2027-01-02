"""Synthetic provisioning and a separately gated native CREATE_NEW check."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
import os
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_quick_ping_raw_provision as provision
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation,
    TrustedQuickPingApproval,
    TrustedQuickPingDispatchApproval,
)
from netconsole.repositories import v2_persistent_quick_ping_admission as admission
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_windows_capture_probe import _Win32

_VOLUME = 11
_RAW_LAYER_ID = "52" * 16


@pytest.fixture
def allocation(monkeypatch, tmp_path):
    root_path = tmp_path / "fixture"
    directory = root_path / "7"
    raw_layer = directory / "raw"
    raw_layer.mkdir(parents=True)
    enrollment = TrustedV2CatalogEnrollment(
        root_path, 7, "1" * 64, f"{_VOLUME:016x}", "2" * 32, "3" * 64,
    )
    reservation = ApprovedV2CollectorReservation(enrollment, "4" * 32)
    request = admission.QuickPingAdmission(7, 8, 1, 2, 3, 4, "PRIMARY")
    admitted = admission.AdmittedQuickPing(7, 8, 9, 10)
    start = TrustedQuickPingDispatchApproval(
        TrustedQuickPingApproval(reservation, "5" * 32, request), admitted, "192.0.2.1",
    )
    scope = raw_layer / "quick_ping" / "task-9-session-10"

    class Driver:
        checked_pending = True
        leased = False
        failure = None

        def __init__(self):
            self.ids = {raw_layer: bytes.fromhex(_RAW_LAYER_ID)}
            self.pins = set()
            self.created = []
            self.flushed = []

        def identity(self, path):
            before = self.ids.setdefault(path, bytes([120 + len(self.ids)]) * 16)
            return SimpleNamespace(volume=_VOLUME, file_id=before)

        def open_checked(self, path, held, *, directory, read_control, raw_writer, snapshot_reader):
            assert self.leased and read_control and not raw_writer and snapshot_reader is not directory
            assert path.is_dir() if directory else path.is_file()
            if path.is_symlink():
                raise ValueError("not a regular fixture identity")
            assert path not in self.pins
            held.callback(self.pins.remove, path)
            self.pins.add(path)
            value = self.identity(path)
            if self.failure == "reopen" and path == scope / "1.receipt":
                value.file_id = b"e" * 16
            return path, value

        def create_empty_raw_slot(self, path, held):
            assert self.leased and {scope, scope.parent, raw_layer} <= self.pins
            assert self.checked_pending
            if self.failure == "create" and path == scope / "2.receipt":
                raise OSError("interrupted native creation")
            with path.open("xb"):
                pass
            self.created.append(path)
            held.callback(self.pins.remove, path)
            self.pins.add(path)
            value = self.identity(path)
            if self.failure == "alias" and path == scope / "1.receipt":
                value.file_id = self.identity(scope / "1.raw").file_id
            return path, value

        def snapshot_length(self, path, limit):
            assert path in self.pins and limit == 0
            return path.stat().st_size

        def flush(self, path, payload):
            assert path in self.pins and payload == b"" and not path.read_bytes()
            if self.failure == "flush" and path == scope / "1.receipt":
                raise OSError("interrupted native flush")
            self.flushed.append(path)

    driver = Driver()
    root = SimpleNamespace(
        volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id, api=driver,
        acl=SimpleNamespace(check=lambda path, protected: None),
    )

    @contextmanager
    def reserve(approved, *, approved_tasks_file_id):
        assert approved == reservation and approved_tasks_file_id == start.scope.tasks_file_id
        driver.leased = True
        try:
            yield SimpleNamespace(directory=directory)
        finally:
            driver.leased = False

    @contextmanager
    def pin(path):
        assert path == root_path
        yield root

    def require_pending(site, received, target, approved_address):
        assert driver.leased and site.directory == directory
        if not driver.checked_pending or (received, target, approved_address) != (
            admitted, request, start.approved_address,
        ):
            raise ValueError("not the exact pending task")

    monkeypatch.setattr(provision, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(provision, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(provision, "_write_marker_handle", driver.flush)
    monkeypatch.setattr(admission, "_require_pending_raw_scope", require_pending, raising=False)
    return start, driver, scope


@pytest.mark.parametrize("slot_count", [4, 8])
def test_provision_returns_exact_distinct_reopened_ids_and_does_not_reuse(allocation, slot_count):
    start, driver, path = allocation
    slots = provision.provision_persistent_quick_ping_raw(
        start, approved_raw_layer_id=_RAW_LAYER_ID, slot_count=slot_count,
    )
    assert len(slots) == slot_count
    assert len(driver.created) == 2 * slot_count
    assert driver.flushed == driver.created
    assert not driver.pins and not driver.leased
    assert len({identity for item in slots for identity in (item.raw_file_id, item.receipt_file_id)}) == 2 * slot_count
    for i, slot in enumerate(slots, 1):
        assert (slot.start, slot.sequence, slot.directory_id) == (start, i, driver.ids[path].hex())
        assert slot.raw_file_id == driver.ids[path / f"{i}.raw"].hex()
        assert slot.receipt_file_id == driver.ids[path / f"{i}.receipt"].hex()
    with pytest.raises(FileExistsError):
        provision.provision_persistent_quick_ping_raw(start, approved_raw_layer_id=_RAW_LAYER_ID, slot_count=slot_count)
    assert len(driver.created) == 2 * slot_count
    assert all(file.read_bytes() == b"" for file in path.iterdir())


@pytest.mark.parametrize(
    ("failure", "error", "created"),
    [("alias", ValueError, 2), ("create", OSError, 3), ("flush", OSError, 2), ("reopen", ValueError, 8)],
)
def test_interrupted_provision_preserves_partial_files_without_returning_witness(allocation, failure, error, created):
    start, driver, path = allocation
    driver.failure = failure
    with pytest.raises(error):
        provision.provision_persistent_quick_ping_raw(start, approved_raw_layer_id=_RAW_LAYER_ID, slot_count=4)
    assert len(driver.created) == created
    assert not driver.leased and not driver.pins
    assert {item for item in path.iterdir()} == set(driver.created)
    assert all(file.read_bytes() == b"" for file in path.iterdir())
    driver.failure = None
    with pytest.raises(FileExistsError):
        provision.provision_persistent_quick_ping_raw(start, approved_raw_layer_id=_RAW_LAYER_ID, slot_count=4)


@pytest.mark.parametrize("failure", ["pending", "task", "layer", "count"])
def test_denied_scope_writes_no_directories_or_files(allocation, failure):
    start, driver, path = allocation
    driver.checked_pending = failure != "pending"
    if failure == "task":
        start = replace(start, approved_admission=replace(start.approved_admission, task_id=11))
    with pytest.raises(ValueError):
        provision.provision_persistent_quick_ping_raw(
            start, approved_raw_layer_id="a" * 32 if failure == "layer" else _RAW_LAYER_ID,
            slot_count=9 if failure == "count" else 4,
        )
    assert not driver.pins and not driver.created and not path.parent.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows CREATE_NEW and NTFS identity")
def test_native_exclusive_empty_slot_never_replaces_existing_file(tmp_path):
    path = tmp_path / "1.raw"
    api = _Win32()
    with ExitStack() as held:
        handle, expected = api.create_empty_raw_slot(path, held)
        assert api.snapshot_length(handle, 0) == 0
    with ExitStack() as held:
        handle, actual = api.open_checked(path, held, directory=False, snapshot_reader=True)
        assert api.snapshot_length(handle, 0) == 0
        assert (actual.volume, bytes(actual.file_id)) == (expected.volume, bytes(expected.file_id))
    path.write_bytes(b"preserve")
    with pytest.raises(OSError), ExitStack() as held:
        api.create_empty_raw_slot(path, held)
    assert path.read_bytes() == b"preserve"
