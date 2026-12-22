from contextlib import closing
import json
from pathlib import Path

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import (
    ZERO_DIGEST,
    build_static_resource_pack,
    decode_static_resource_pack,
    encode_static_resource_pack,
    export_static_resource_pack,
)


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    run = tmp_path / "_runs" / "integer" / "resource-pack"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    return run


def _snapshot(site: foundation.IntegerSite) -> bytes:
    class Scope:
        site_id = site.site_id

        def active(self):
            return True

        def _open(self, store):
            assert store == "static"
            return site._open(store)

    return export_static_catalog(Scope(), site_id=site.site_id)


def _seed(site: foundation.IntegerSite) -> tuple[int, int]:
    org = site.register_organization("Line", "line")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("INSERT INTO site_profile VALUES (?,?,?)", (site.site_id, "Test site", org))
    ac = site.register_device("AC-1", kind="ac", org_id=org)
    ap = site.register_device("AP-1", kind="fit_ap", org_id=org)
    site.enroll_fit_ap(ap, ac)
    return ac, ap


def test_host_builds_integer_full_pack_and_roundtrips_canonically(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    ac, ap = _seed(site)
    snapshot = _snapshot(site)

    data = build_static_resource_pack(
        snapshot, site_id=1, source_id=7, generation_id=3,
        base_revision=0, base_snapshot=None,
    )
    pack = decode_static_resource_pack(data)
    assert pack.base_revision == 0 and pack.revision == 1
    assert pack.base_digest == ZERO_DIGEST
    assert {(change.entity, change.local_id, change.operation) for change in pack.changes} == {
        ("device", ac, "upsert"), ("fit_ap", ap, "upsert"),
    }
    assert all(isinstance(change.local_id, int) for change in pack.changes)
    assert b"uuid" not in data.lower()
    assert encode_static_resource_pack(pack) == data


def test_authorized_catalog_caller_exports_current_host_resources(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    _seed(site)

    class Scope:
        site_id = site.site_id

        def active(self):
            return True

        def _open(self, store):
            assert store == "static"
            return site._open(store)

    data = export_static_resource_pack(
        Scope(), site_id=1, source_id=7, generation_id=3,
        base_revision=0, base_snapshot=None,
    )
    assert decode_static_resource_pack(data).revision == 1


def test_host_delta_contains_update_addition_and_tombstone_and_is_idempotent(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    ac, ap = _seed(site)
    first = _snapshot(site)

    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE devices SET name='AC-renamed' WHERE device_id=?", (ac,))
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (ap,))
        new_ap = db.execute(
            "INSERT INTO devices(name,kind,org_id) VALUES (?,?,?)", ("AP-2", "fit_ap", 1),
        ).lastrowid
        db.execute("INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?,?)", (new_ap, ac))
    second = _snapshot(site)

    data = build_static_resource_pack(
        second, site_id=1, source_id=7, generation_id=3,
        base_revision=1, base_snapshot=first,
    )
    again = build_static_resource_pack(
        second, site_id=1, source_id=7, generation_id=3,
        base_revision=1, base_snapshot=first,
    )
    assert data == again
    pack = decode_static_resource_pack(data)
    changes = {(change.entity, change.local_id): change for change in pack.changes}
    assert changes[("device", ac)].operation == "upsert"
    assert changes[("fit_ap", ap)].operation == "upsert"
    assert changes[("fit_ap", new_ap)].operation == "upsert"
    assert changes[("device", ac)].expected_revision == 1
    assert changes[("fit_ap", ap)].fields["retired"] is True


def test_host_delta_emits_delete_tombstone_for_removed_resource(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    ac, ap = _seed(site)
    first = _snapshot(site)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("DELETE FROM fit_ap_ac WHERE fit_ap_id=?", (ap,))
        db.execute("DELETE FROM devices WHERE device_id=?", (ap,))
    second = _snapshot(site)
    pack = decode_static_resource_pack(build_static_resource_pack(
        second, site_id=1, source_id=7, generation_id=3,
        base_revision=1, base_snapshot=first,
    ))
    tombstone = next(change for change in pack.changes if change.entity == "fit_ap" and change.local_id == ap)
    assert tombstone.operation == "delete"
    assert tombstone.expected_revision == 1 and tombstone.fields == {}
    assert all(change.local_id != ac for change in pack.changes)


@pytest.mark.parametrize("bad", [
    {"base_revision": 1, "base_snapshot": None},
    {"base_revision": 0, "base_snapshot": b"not-a-snapshot"},
])
def test_host_pack_rejects_invalid_version_baseline(isolated, bad):
    site = foundation.initialize_integer_site(isolated, 1)
    _seed(site)
    snapshot = _snapshot(site)
    with pytest.raises(ValueError):
        build_static_resource_pack(snapshot, site_id=1, source_id=1, generation_id=1, **bad)


def test_pack_decoder_rejects_noncanonical_or_duplicate_changes(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    _seed(site)
    data = build_static_resource_pack(_snapshot(site), site_id=1, source_id=1, generation_id=1,
                                     base_revision=0, base_snapshot=None)
    body = json.loads(data)
    body["changes"] = []
    altered = json.dumps(body, ensure_ascii=False).encode()
    with pytest.raises(ValueError, match="canonical"):
        decode_static_resource_pack(altered)
