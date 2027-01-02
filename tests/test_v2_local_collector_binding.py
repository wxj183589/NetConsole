"""Native integer source-binding transaction behavior, on isolated real SQLite."""

from contextlib import closing

import pytest

from netconsole.core.runtime_environment import test_data_root_base as isolated_base
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_persistent_collector_source import (
    ensure_local_collector_binding, initialize_local_collector_binding,
)


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    root = isolated_base() / "_runs" / "source-binding" / "one"
    root.mkdir(parents=True)
    return initialize_integer_site(root, 91)


def _target(site, name, address):
    device = site.register_device(name)
    return device, site.register_management_address(device, "PRIMARY", address)


def test_exact_existing_source_binding_is_stable_across_addresses_and_cold_read(site):
    one, primary = _target(site, "one", "192.0.2.1")
    backup = site.register_management_address(one, "BACKUP", "192.0.2.2")
    two, second = _target(site, "two", "192.0.2.3")
    src = site.register_source("proven local source")
    gen = site.enroll_source_generation(src)
    peer = site.register_source("peer")
    peer_gen = site.enroll_source_generation(peer)
    site.bind_source_device(SourceDeviceKey(peer, peer_gen, 1), two)
    site.bind_source_device(SourceDeviceKey(src, gen, 8), one)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        first = ensure_local_collector_binding(db, 91, source_id=src, generation_id=gen, device_id=one, address_id=primary)
        alternate = ensure_local_collector_binding(db, 91, source_id=src, generation_id=gen, device_id=one, address_id=backup)
        new = ensure_local_collector_binding(db, 91, source_id=src, generation_id=gen, device_id=two, address_id=second)
        assert first.local_device_id == alternate.local_device_id == 8
        assert alternate.role == "BACKUP" and alternate.address == "192.0.2.2"
        assert new.local_device_id == 9 and new.source_id == src
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        assert ensure_local_collector_binding(db, 91, source_id=src, generation_id=gen, device_id=two, address_id=second) == new
    assert site.resolve_source_device(SourceDeviceKey(src, gen, 9)) == two
    assert site.resolve_source_device(SourceDeviceKey(peer, peer_gen, 1)) == two


def test_stale_wrong_ambiguous_and_rolled_back_target_never_leaves_binding(site):
    one, first = _target(site, "one", "192.0.2.1")
    two, second = _target(site, "two", "192.0.2.2")
    src = site.register_source("local")
    old = site.enroll_source_generation(src)
    site.bind_source_device(SourceDeviceKey(src, old, 99), one)
    current = site.enroll_source_generation(src)
    with closing(site._open("static", writable=True)) as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(PermissionError, match="generation"):
            ensure_local_collector_binding(db, 91, source_id=src, generation_id=old, device_id=one, address_id=first)
        with pytest.raises(LookupError, match="pair"):
            ensure_local_collector_binding(db, 91, source_id=src, generation_id=current, device_id=one, address_id=second)
        prospective = ensure_local_collector_binding(db, 91, source_id=src, generation_id=current, device_id=one, address_id=first)
        assert prospective.local_device_id == 100
        db.rollback()
    assert site.resolve_source_device(SourceDeviceKey(src, current, 100)) is None
    site.bind_source_device(SourceDeviceKey(src, current, 100), one)
    site.bind_source_device(SourceDeviceKey(src, current, 101), one)
    site.retire_device(two)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="ambiguous"):
            ensure_local_collector_binding(db, 91, source_id=src, generation_id=current, device_id=one, address_id=first)
        with pytest.raises(LookupError, match="pair"):
            ensure_local_collector_binding(db, 91, source_id=src, generation_id=current, device_id=two, address_id=second)
    assert site.resolve_source_device(SourceDeviceKey(src, current, 102)) is None


def test_unused_source_init_requires_explicit_empty_site_and_rolls_back(site):
    one, first = _target(site, "one", "192.0.2.1")
    two, second = _target(site, "two", "192.0.2.2")
    with closing(site._open("static", writable=True)) as db:
        with pytest.raises(ValueError, match="transaction"):
            initialize_local_collector_binding(db, 91, trusted_source_name="local", device_id=one, address_id=first)
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(LookupError):
            initialize_local_collector_binding(db, 91, trusted_source_name="local", device_id=one, address_id=second)
        assert db.execute("SELECT count(*) FROM sources").fetchone() == (0,)
        initial = initialize_local_collector_binding(db, 91, trusted_source_name="local", device_id=one, address_id=first)
        assert (initial.source_id, initial.generation_id, initial.local_device_id) == (1, 1, 1)
        db.rollback()
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        initial = initialize_local_collector_binding(db, 91, trusted_source_name="local", device_id=one, address_id=first)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="unused site"):
            initialize_local_collector_binding(db, 91, trusted_source_name="local", device_id=two, address_id=second)
        assert ensure_local_collector_binding(db, 91, source_id=initial.source_id, generation_id=initial.generation_id,
                                              device_id=two, address_id=second).local_device_id == 2


def test_deleted_previously_allocated_source_is_not_fresh(site):
    one, address = _target(site, "one", "192.0.2.1")
    source = site.register_source("old")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("DELETE FROM sources WHERE source_id=?", (source,))
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="allocated identities"):
            initialize_local_collector_binding(db, 91, trusted_source_name="new", device_id=one, address_id=address)
