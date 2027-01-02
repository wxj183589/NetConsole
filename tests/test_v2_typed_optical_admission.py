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



from contextlib import closing
import sqlite3
from threading import Event
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, TrustedV2CatalogEnrollment


@pytest.fixture
def typed_boundary(optical_grant, tmp_path, monkeypatch):
    selection, receipt, record, state = optical_grant
    (tmp_path / "split").mkdir()
    folder = initialize_fit_ap_split_test_site(tmp_path / "split", 12)
    receipt = replace(receipt, root=folder.parent)
    record.update(ac_id=1, fit_ap_id=1, address_id=1, source_id=1, generation_id=1,
                  controller_local_id=1, target_local_id=1, address="192.0.2.11")
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(1,'AC','ac')")
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(2,'ordinary','switch')")
        db.execute("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(1,1,'AP')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES(1,'PRIMARY','192.0.2.10')")
        db.execute("INSERT INTO sources VALUES(1,'source')")
        db.execute("INSERT INTO source_generations VALUES(1,1)")
        db.execute("INSERT INTO source_device_bindings VALUES(1,1,1,1)")
        db.execute("INSERT INTO fit_ap_management_addresses(address_id,fit_ap_id,role,address) VALUES(1,1,'PRIMARY','192.0.2.11')")
        db.execute("INSERT INTO source_fit_ap_bindings(source_id,generation_id,local_fit_ap_id,fit_ap_id) VALUES(1,1,1,1)")
    site = _ReadOnlySite(folder, 12, Event(), domains=('static',), site_schema=4)
    calls = []
    @contextmanager
    def reserve(reservation, *, approved_static_file_id):
        # Isolated TEST substitute for native ownership, not production authorization.
        assert reservation.enrollment.site_id == 12
        assert reservation.enrollment.site_schema == 4
        assert reservation.guard_file_id == record['guard_file_id']
        assert approved_static_file_id == record['static_file_id']
        calls.append(reservation)
        yield site
    monkeypatch.setattr(approval, '_reserve_persistent_v2_collector', reserve)
    before = {str(f.relative_to(folder)): f.read_bytes() for f in folder.rglob('*') if f.is_file()}
    def unchanged():
        assert {str(f.relative_to(folder)): f.read_bytes() for f in folder.rglob('*') if f.is_file()} == before
    # Take the comparison after each test's deliberate fixture preparation.
    state.assert_unchanged = unchanged
    return selection, receipt, record, state, site, calls


def test_exact_typed_check_succeeds_but_product_never_yields_grant(typed_boundary):
    selection, receipt, record, state, site, calls = typed_boundary
    enrollment = TrustedV2CatalogEnrollment(receipt.root,12,receipt.ready_marker_sha256,
        receipt.root_volume_id,receipt.root_file_id,receipt.static_snapshot_sha256,site_schema=4)
    before = (site.directory/'static.sqlite3').read_bytes()
    assert approval._check_split_optical_target(enrollment, record) is None
    with pytest.raises(PermissionError, match='capture authorization unavailable'):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail('v4 grant yielded')
    assert len(calls) == 2
    assert (site.directory/'static.sqlite3').read_bytes() == before
    state.assert_unchanged()


@pytest.mark.parametrize('field,value', [('ac_id',2),('fit_ap_id',2),('address_id',2),
    ('source_id',2),('generation_id',2),('controller_local_id',2),('target_local_id',2),
    ('role','BACKUP'),('address','192.0.2.10'),('session_id',0),('sequence',0),
    ('site_id','13'),('launch_id','b'*32),('static_snapshot_sha256','f'*64)])
def test_wrong_scope_rejects_without_grant_or_capture(typed_boundary, field, value):
    selection, receipt, record, _, site, _ = typed_boundary
    record[field] = value
    before = (site.directory/'static.sqlite3').read_bytes()
    with pytest.raises((PermissionError,ValueError)):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail('wrong scope yielded')
    assert (site.directory/'static.sqlite3').read_bytes() == before


@pytest.mark.parametrize('failure', ['closed','wrong-root','missing-capability','stale','no-binding'])
def test_unavailable_lease_or_binding_rejects(typed_boundary, failure):
    selection, receipt, record, _, site, _ = typed_boundary
    if failure == 'closed': site.closed.set()
    elif failure == 'wrong-root': receipt = replace(receipt, root=receipt.root/'another-runtime')
    else:
        with closing(sqlite3.connect(site.directory/'static.sqlite3')) as db, db:
            if failure == 'missing-capability':
                db.execute('DROP TABLE source_fit_ap_bindings')
                db.execute('DROP TABLE fit_ap_management_addresses')
            elif failure == 'stale': db.execute('INSERT INTO source_generations VALUES(1,2)')
            else: db.execute('DELETE FROM source_fit_ap_bindings')
    with pytest.raises((PermissionError,ValueError,LookupError)):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail('unavailable boundary yielded')


@pytest.mark.parametrize('schema', [3,4])
def test_missing_protected_approval_has_no_reservation(optical_grant, monkeypatch, schema):
    selection, receipt, _, state = optical_grant
    receipt = replace(receipt, site_schema=schema)
    state.missing = True
    monkeypatch.setattr(approval, '_reserve_persistent_v2_collector', lambda *a, **k: pytest.fail('reserved'))
    with pytest.raises(FileNotFoundError):
        with approval._hold_native_grant(selection, receipt, _LAUNCH): pass


def test_v3_keeps_legacy_grant_without_typed_precheck(optical_grant, monkeypatch):
    selection, receipt, _, _ = optical_grant
    receipt = replace(receipt, site_schema=3)
    monkeypatch.setattr(approval,'_check_split_optical_target',lambda *a: pytest.fail('typed v3'))
    with approval._hold_native_grant(selection, receipt, _LAUNCH) as grant:
        assert grant.slot.target.reservation.enrollment.site_schema == 3


def test_real_reservation_is_used_and_rejection_not_replaced(optical_grant, monkeypatch):
    selection, receipt, _, _ = optical_grant
    from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as lease
    from netconsole.core.runtime_environment import runtime_mode
    from netconsole.core.runtime_mode import RuntimeMode
    assert runtime_mode() is RuntimeMode.TEST
    calls = []
    @contextmanager
    def unavailable(root):
        calls.append(root)
        raise PermissionError('native pinned ownership unavailable')
        yield
    monkeypatch.setattr(lease, 'pin_persistent_windows_root', unavailable)
    with pytest.raises(PermissionError, match='native pinned ownership unavailable'):
        with approval._hold_native_grant(selection, receipt, _LAUNCH):
            pytest.fail('native failure was replaced')
    assert calls == [receipt.root]


def test_empty_approval_cannot_reach_target_query(monkeypatch):
    monkeypatch.setattr(approval, '_check_split_optical_target', lambda *a: pytest.fail('queried'))
    with pytest.raises(PermissionError):
        with approval._hold_native_grant(None, None, _LAUNCH): pass


@pytest.mark.parametrize('address', ['0.0.0.0','224.0.0.1','255.255.255.255','2001:0db8::1','fe80::1%3'])
def test_typed_precheck_rejects_unusable_endpoints(typed_boundary, address):
    selection, receipt, record, _, _, calls = typed_boundary
    record['address'] = address
    with pytest.raises(ValueError):
        with approval._hold_native_grant(selection, receipt, _LAUNCH): pass
    assert calls == []


def test_product_owner_v4_cannot_reach_collector_or_raw(typed_boundary, monkeypatch):
    selection, receipt, _, state, _, _ = typed_boundary
    from netconsole.core.v2_collection_resources import ResourceBudget
    monkeypatch.setattr(approval, 'ApprovedH3cFitApOpticalCollector', lambda *a: pytest.fail('collector'))
    monkeypatch.setattr(approval, 'capture_native_fit_ap_optical', lambda *a, **k: pytest.fail('capture'))
    monkeypatch.setattr(approval, '_pin_fit_ap_optical_folder', lambda *a: pytest.fail('raw'))
    with pytest.raises(PermissionError, match='capture authorization unavailable'):
        approval.ProductFitApOpticalOwner(selection, receipt, _LAUNCH, session=object(),
            budget=ResourceBudget(), sample=lambda: pytest.fail('sample'))
    state.assert_unchanged()
