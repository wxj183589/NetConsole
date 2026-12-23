"""First metadata extension and full snapshot: real SQLite, synthetic native identity."""
from contextlib import closing
from hashlib import sha256
import json

import pytest

from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import _resource_rows
from test_v2_runtime_metadata_write import admitted, _additive_runtime  # noqa: F401


def _set_synthetic_metadata(site,device_id):
    with closing(site._open("static",writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone():
            db.execute(foundation._DEVICE_METADATA_DDL)
        db.execute("INSERT INTO device_metadata VALUES (?,?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET model=excluded.model",
                   (device_id,"Synthetic vendor","Confirmed model",None,"USER_CONFIRMED",1700000000000000000))
    return device_id


@pytest.mark.parametrize("additive",[False,True])
def test_metadata_extension_verified_backup_full_snapshot_and_cold_readback(admitted,monkeypatch,additive):
    f=_additive_runtime(admitted,monkeypatch) if additive else None
    owner=f.owner if f else admitted.owner
    old=owner.static_receipt
    site=foundation.PersistentIntegerSite(old.root,old.site_id)
    marker=f.marker if f else admitted.marker
    control=f.control if f else admitted.control
    receipt=control/"catalog-enrollment.json"
    image=site.directory/"static.sqlite3"
    before=image.read_bytes()
    marker_raw=marker.read_text()
    receipt_raw=receipt.read_text()
    other={p:p.read_bytes() for p in site.directory.glob("*.sqlite3") if p!=image}
    if additive:
        other.update({p:p.read_bytes() for p in (admitted.marker,admitted.receipt_path,*admitted.site.directory.glob("*.sqlite3"))})
    with owner.metadata_writer().open(runtime=owner) as session:
        assert session.mutate(lambda db:_set_synthetic_metadata(db,1),device_metadata=True)==1
    assert owner.static_receipt != old
    backup,=control.glob("device-metadata-before-*.sqlite3")
    proof,=control.glob("device-metadata-before-*.json")
    assert backup.read_bytes()==before
    evidence=json.loads(proof.read_bytes())
    assert evidence["backup_sha256"]==sha256(before).hexdigest() and evidence["backup_bytes"]==len(before)
    assert evidence["marker"]==marker_raw and evidence["receipt"]==receipt_raw
    assert evidence["site_id"]==str(old.site_id)
    # Verify restore against an independent disposable fixture, not live DATA.
    restore_root=old.root.parent/"metadata-before-restore"
    restore_root.mkdir()
    restored=foundation.initialize_integer_site(restore_root,old.site_id)
    (restored.directory/"static.sqlite3").write_bytes(backup.read_bytes())
    with closing(restored._open("static")) as db:
        assert db.execute("PRAGMA quick_check").fetchall()==[("ok",)]
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='device_metadata'").fetchone() is None
        assert db.execute("SELECT device_id FROM devices").fetchall()==[(1,)]

    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda db:_set_synthetic_metadata(db,1),device_metadata=True)
    assert list(control.glob("device-metadata-before-*.sqlite3"))==[backup]
    with owner.hold_site() as (native_site,_,__):
        payload=export_static_catalog(native_site,site_id=old.site_id)
    assert payload==writer._static_snapshot(site)
    assert sha256(payload).hexdigest()==owner.static_receipt.static_snapshot_sha256
    assert json.loads(payload)["schema"]==5
    parsed=preflight_static_snapshot(payload,expected_site_id=old.site_id)
    assert parsed.records["device_metadata"]==({"device_id":1,"vendor":"Synthetic vendor","model":"Confirmed model",
        "serial":None,"source":"USER_CONFIRMED","updated_at_ns":1700000000000000000},)
    for altered in ({"source":"GUESS"},{"device_id":999},{"updated_at_ns":0},{"vendor":" guessed "}):
        invalid=json.loads(payload)
        invalid["records"]["device_metadata"][0].update(altered)
        with pytest.raises(ValueError):
            preflight_static_snapshot(json.dumps(invalid,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode(),
                                      expected_site_id=old.site_id)
    with pytest.raises(ValueError,match="extension"):
        site.export_static_snapshot()
    with pytest.raises(ValueError,match="does not contain"):
        _resource_rows(payload,site_id=old.site_id)
    from netconsole.backend.v2_persistent_catalog_child import _machine_resources
    with pytest.raises(ValueError,match="does not contain"):
        _machine_resources(site)
    # Exact full snapshot import into a clean isolated root, not a history migration.
    target=old.root.parent/"metadata-import"
    target.mkdir()
    imported=foundation.initialize_integer_site_from_snapshot(target,old.site_id,payload)
    assert writer._static_snapshot(imported)==payload
    with closing(imported._open("static")) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
    assert all(p.read_bytes()==raw for p,raw in other.items())


def test_metadata_backup_failure_preserves_ready_and_never_creates_schema(admitted,monkeypatch):
    owner=admitted.owner
    initial=owner.static_receipt
    source=admitted.site.directory/"static.sqlite3"
    before=source.read_bytes()
    original=writer._write_marker_handle
    def fail(path,raw):
        if path.name.startswith("device-metadata-before-"):
            raise OSError("synthetic backup persistence failure")
        original(path,raw)
    monkeypatch.setattr(writer,"_write_marker_handle",fail)
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(OSError,match="backup"):
            session.mutate(lambda site:_set_synthetic_metadata(site,1),device_metadata=True)
    assert owner.static_receipt==initial and source.read_bytes()==before
    assert json.loads(admitted.marker.read_bytes())["state"]=="READY"


def test_metadata_operation_committed_then_raised_stops_exact_generation(admitted):
    owner=admitted.owner
    original=owner.static_receipt
    def uncertain(site):
        _set_synthetic_metadata(site,1)
        raise OSError("unknown after actual commit")
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(writer.PersistentCatalogWriteBlocked,match="uncertain"):
            session.mutate(uncertain,device_metadata=True)
    assert owner.static_receipt==original
    assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
    assert list(admitted.control.glob("device-metadata-before-*.sqlite3"))
