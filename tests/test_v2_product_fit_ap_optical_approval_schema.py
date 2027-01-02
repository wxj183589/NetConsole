"""FIT-AP optical protected-grant schema propagation; synthetic CONTROL, no writer or device."""
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_fit_ap_optical_approval as approval
from netconsole.storage import v2_host_operator_approval as storage
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)

_LAUNCH = "a" * 32


@pytest.fixture
def optical_grant(tmp_path, monkeypatch):
    # Synthetic CONTROL handles only; production continues rejecting TEST roots.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    location = TrustedCatalogReceiptLocation(tmp_path / "control", "1" * 16, "1" * 32)
    selection = ApprovedCatalogSelection(location, 12)
    receipt = ApprovedCatalogReceipt(tmp_path / "data", "1" * 16, "2" * 32,
                                     12, 4, "a" * 64, "b" * 64)
    record = dict(kind=approval._KIND, schema=1, site_id="12",
                  root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
                  ready_marker_sha256=receipt.ready_marker_sha256,
                  static_snapshot_sha256=receipt.static_snapshot_sha256, launch_id=_LAUNCH,
                  source_id=21, generation_id=22, controller_local_id=26, target_local_id=27,
                  ac_id=23, fit_ap_id=28, address_id=24, sequence=29,
                  role="PRIMARY", address="192.0.2.1", session_id=25,
                  guard_file_id="3" * 32, static_file_id="4" * 32,
                  dynamic_file_id="5" * 32, raw_directory_id="6" * 32,
                  raw_file_id="7" * 32, receipt_file_id="8" * 32,
                  evidence_volume_id=receipt.root_volume_id, evidence_file_id="9" * 32)
    state = SimpleNamespace(missing=False, volume=int(receipt.root_volume_id, 16),
                            control_id=location.file_id, acl_calls=[])

    def open_checked(path, held, **options):
        assert path == location.directory / approval._FILENAME
        assert options == dict(directory=False, read_control=True, snapshot_reader=True)
        if state.missing:
            raise FileNotFoundError(path)
        return path, SimpleNamespace(volume=state.volume)

    def raw():
        return approval._canonical(record)

    @contextmanager
    def protected(path):
        assert path == location.directory
        yield SimpleNamespace(volume_id=location.volume_id, file_id=state.control_id,
                              api=SimpleNamespace(open_checked=open_checked,
                                  snapshot_length=lambda handle, limit: len(raw()),
                                  read_snapshot=lambda handle, size: raw()),
                              acl=SimpleNamespace(check=lambda *a, **kw: state.acl_calls.append(kw)))

    monkeypatch.setattr(storage, "_protected_profile", protected)
    return selection, receipt, record, state


@pytest.mark.parametrize("schema", [3, 4])
def test_optical_approval_preserves_verified_receipt_schema_and_exact_runtime(optical_grant, schema):
    selection, receipt, record, state = optical_grant
    receipt = replace(receipt, site_schema=schema)
    with approval._hold_native_grant(selection, receipt, _LAUNCH) as grant:
        enrollment = grant.slot.target.reservation.enrollment
        assert enrollment.site_schema == schema
        assert (enrollment.site_id, enrollment.approved_root_file_id) == (12, receipt.root_file_id)
        request = grant.slot.target.request
        assert (request.ac_id, request.fit_ap_id, request.address_id, request.role) == (23, 28, 24, "PRIMARY")
        assert (request.controller.local_device_id, request.target.local_device_id) == (26, 27)
        assert grant.slot.target.reservation.guard_file_id == record["guard_file_id"]
        owner = object.__new__(approval.ProductFitApOpticalOwner)
        owner._grant = grant
        assert owner.matches(enrollment, _LAUNCH)
        assert not owner.matches(replace(enrollment, site_id=13), _LAUNCH)
        assert not owner.matches(enrollment, "b" * 32)
        assert not owner.matches(replace(enrollment, site_schema=7-schema), _LAUNCH)
    assert state.acl_calls == [{"protected": False}]


@pytest.mark.parametrize("field,value", [
    ("site_id", "13"), ("root_file_id", "f" * 32),
    ("ready_marker_sha256", "f" * 64), ("static_snapshot_sha256", "f" * 64),
    ("launch_id", "b" * 32), ("schema", 4),
])
def test_split_optical_approval_rejects_changed_protected_scope(optical_grant, field, value):
    selection, receipt, record, state = optical_grant
    record[field] = value
    with pytest.raises((PermissionError, ValueError)):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail("changed protected grant was accepted")


@pytest.mark.parametrize("failure", ["missing", "volume", "control"])
def test_split_optical_approval_has_no_unapproved_fallback(optical_grant, failure):
    selection, receipt, record, state = optical_grant
    if failure == "missing":
        state.missing = True
    elif failure == "volume":
        state.volume += 1
    else:
        state.control_id = "f" * 32
    with pytest.raises((FileNotFoundError, PermissionError)):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail("unapproved grant was accepted")


@pytest.mark.parametrize("field,value", [
    ("fit_ap_id", 23), ("target_local_id", 26),
    ("guard_file_id", "4" * 32), ("role", "UNKNOWN"),
])
def test_schema_propagation_does_not_bypass_legacy_target_guards(optical_grant, field, value):
    selection, receipt, record, _ = optical_grant
    record[field] = value
    with pytest.raises((PermissionError, ValueError)):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail("invalid target or aliased reservation was accepted")
