"""Typed independent target binding under isolated TEST Static leases."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import sqlite3
import json
from threading import Event

import pytest

from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site, verify_fit_ap_split_test_site, export_fit_ap_split_test_snapshot
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_typed_fit_ap_target import TypedFitApTargetRequest, read_typed_fit_ap_target


@pytest.fixture
def target(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / 'static.sqlite3')) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(1,'AC','ac')")
        db.execute("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(1,1,'AP')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES(1,'PRIMARY','192.0.2.10')")
        db.execute("INSERT INTO sources VALUES(1,'source')")
        db.execute("INSERT INTO source_generations VALUES(1,1)")
        db.execute("INSERT INTO source_device_bindings VALUES(1,1,1,1)")
        db.execute("INSERT INTO fit_ap_management_addresses(address_id,fit_ap_id,role,address) VALUES(1,1,'PRIMARY','192.0.2.11')")
        db.execute("INSERT INTO source_fit_ap_bindings(source_id,generation_id,local_fit_ap_id,fit_ap_id) VALUES(1,1,1,1)")
    # Same protected read-only view as catalog tests; not a writable/native grant.
    site = _ReadOnlySite(folder, 1, Event(), domains=('static',), site_schema=4)
    request = TypedFitApTargetRequest(1, SourceDeviceKey(1,1,1), SourceDeviceKey(1,1,1), 1,1,1,'PRIMARY')
    return folder, site, request


def test_same_numeric_ids_do_not_read_ac_address(target):
    folder, site, request = target
    before = sha256((folder/'static.sqlite3').read_bytes()).hexdigest()
    assert read_typed_fit_ap_target(site, request) == '192.0.2.11'
    assert sha256((folder/'static.sqlite3').read_bytes()).hexdigest() == before


@pytest.mark.parametrize('changes', [dict(ac_id=2),dict(fit_ap_id=2),dict(address_id=2),dict(role='BACKUP'),
    dict(target=SourceDeviceKey(1,1,2)),dict(controller=SourceDeviceKey(1,1,2))])
def test_exact_scope_has_no_fallback(target, changes):
    _, site, request = target
    assert read_typed_fit_ap_target(site, replace(request, **changes)) is None


@pytest.mark.parametrize('sql', ["INSERT INTO source_generations VALUES(1,2)",
    "UPDATE fit_ap_devices SET retired=1",
    "DELETE FROM source_fit_ap_bindings", "DELETE FROM source_device_bindings"])
def test_retired_or_stale_binding_cannot_resolve(target, sql):
    folder, site, request = target
    with closing(sqlite3.connect(folder/'static.sqlite3')) as db, db:
        db.execute(sql)
    assert read_typed_fit_ap_target(site, request) is None


def test_wrong_site_and_ended_lease_reject(target):
    _, site, request = target
    with pytest.raises(PermissionError):
        read_typed_fit_ap_target(site, replace(request,site_id=2))
    site.closed.set()
    with pytest.raises(PermissionError):
        read_typed_fit_ap_target(site, request)


def test_legacy_v4_missing_extension_stays_readable(target):
    folder, site, request = target
    with closing(sqlite3.connect(folder/'static.sqlite3')) as db, db:
        db.execute('DROP TABLE source_fit_ap_bindings')
        db.execute('DROP TABLE fit_ap_management_addresses')
    before = (folder/'static.sqlite3').read_bytes()
    verify_fit_ap_split_test_site(folder.parent,1)
    with pytest.raises(LookupError, match='unavailable'):
        read_typed_fit_ap_target(site,request)
    assert (folder/'static.sqlite3').read_bytes() == before


@pytest.mark.parametrize("sql", [
    "INSERT INTO fit_ap_management_addresses(fit_ap_id,role,address) VALUES(99,'PRIMARY','192.0.2.99')",
    "INSERT INTO fit_ap_management_addresses(fit_ap_id,role,address) VALUES(1,'PRIMARY','192.0.2.99')",
    "UPDATE fit_ap_management_addresses SET entity_kind='DEVICE'",
    "UPDATE source_fit_ap_bindings SET generation_id=99",
    "UPDATE source_fit_ap_bindings SET entity_kind='DEVICE'",
    "UPDATE devices SET retired=1",
])
def test_binding_constraints_and_active_owner_are_enforced(target, sql):
    folder, _, _ = target
    with closing(sqlite3.connect(folder/'static.sqlite3')) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)


@pytest.mark.parametrize("sql", ["DROP TABLE source_fit_ap_bindings",
    "ALTER TABLE source_fit_ap_bindings ADD COLUMN unexpected TEXT"])
def test_partial_or_incompatible_capability_fails_without_writes(target, sql):
    folder, site, request = target
    with closing(sqlite3.connect(folder/'static.sqlite3')) as db, db:
        db.execute(sql)
    before = (folder/'static.sqlite3').read_bytes()
    with pytest.raises(ValueError, match="incomplete or incompatible"):
        read_typed_fit_ap_target(site, request)
    with pytest.raises(ValueError):
        verify_fit_ap_split_test_site(folder.parent, 1)
    assert (folder/'static.sqlite3').read_bytes() == before


@pytest.mark.parametrize("address", ["not-an-ip", "2001:0db8::1"])
def test_invalid_or_noncanonical_address_is_not_returned(target, address):
    folder, site, request = target
    with closing(sqlite3.connect(folder/'static.sqlite3')) as db, db:
        db.execute("UPDATE fit_ap_management_addresses SET address=?", (address,))
    with pytest.raises(ValueError):
        read_typed_fit_ap_target(site, request)


@pytest.mark.parametrize("legacy", [False, True])
def test_bound_snapshot_round_trip_or_explicit_empty_legacy(target, tmp_path, legacy):
    folder, _, request = target
    raw = export_fit_ap_split_test_snapshot(folder.parent, 1)
    if legacy:
        value = json.loads(raw)
        for table in ("fit_ap_management_addresses", "source_fit_ap_bindings"):
            del value["records"][table]
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    root = tmp_path/"restored"
    root.mkdir()
    restored = initialize_fit_ap_split_test_site(root, 1, static_snapshot=raw)
    site = _ReadOnlySite(restored, 1, Event(), domains=("static",), site_schema=4)
    assert read_typed_fit_ap_target(site, request) == (None if legacy else "192.0.2.11")
    if not legacy:
        assert export_fit_ap_split_test_snapshot(root, 1) == raw


def test_mixed_source_generation_request_rejects(target):
    _, _, request = target
    with pytest.raises(ValueError):
        replace(request, target=SourceDeviceKey(1,2,1))
