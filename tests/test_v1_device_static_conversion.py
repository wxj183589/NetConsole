import sqlite3
from contextlib import closing

import pytest

from scripts.storage.convert_v1_device_static import convert
from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot


def test_conversion_import_preserves_explicit_ids_and_never_exports_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    from netconsole.repositories import v2_integer_foundation as foundation
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    source = tmp_path / "devices.db"
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("CREATE TABLE device_groups(id INTEGER,site_id TEXT,name TEXT);"
                         "CREATE TABLE devices(id INTEGER,device_uuid TEXT,name TEXT,device_type TEXT,group_id INTEGER,"
                         "primary_address TEXT,backup_address TEXT,password TEXT);")
        db.execute("INSERT INTO device_groups VALUES(4,?,?)", ("source", "group"))
        for key, uid in ((7, "uuid-a"), (9, "uuid-b")):
            db.execute("INSERT INTO devices VALUES(?,?,?,?,?,?,?,?)",
                       (key, uid, "same-name", "SW", 4, "192.0.2.1", None, "NEVER_EXPORT"))
    before = source.read_bytes()
    raw, report = convert(source, source_site="source", target_site=12, display_name="line")
    assert raw == convert(source, source_site="source", target_site=12, display_name="line")[0]
    assert b"NEVER_EXPORT" not in raw and b"password" not in raw
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    root = tmp_path / "_runs" / "import" / "fixture"
    root.mkdir(parents=True)
    target = initialize_integer_site_from_snapshot(root, 12, raw)
    with target._open("static") as db:
        assert db.execute("SELECT device_id,name,org_id FROM devices ORDER BY device_id").fetchall() == [(7,"same-name",4),(9,"same-name",4)]
    snapshot = target.export_static_snapshot(include_site_profile=True)
    with pytest.raises(FileExistsError):
        initialize_integer_site_from_snapshot(root, 12, raw)
    assert target.export_static_snapshot(include_site_profile=True) == snapshot
    assert source.read_bytes() == before
    assert report["source_devices"] == report["target_devices"] == 2
    assert not report["credentials_exported"]
    with pytest.raises(ValueError, match="selected site"):
        convert(source, source_site="wrong", target_site=12, display_name="line")
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE devices SET group_id=999 WHERE id=7")
    with pytest.raises(ValueError, match="missing selected-site group"):
        convert(source, source_site="source", target_site=12, display_name="line")


def test_nonempty_wal_is_refused_without_source_write(tmp_path):
    source = tmp_path / "devices.db"
    source.write_bytes(b"untouched")
    wal = tmp_path / "devices.db-wal"
    wal.write_bytes(b"uncheckpointed")
    with pytest.raises(ValueError, match="sidecars"):
        convert(source, source_site="source", target_site=12, display_name="line")
    assert source.read_bytes() == b"untouched"
    assert wal.read_bytes() == b"uncheckpointed"
