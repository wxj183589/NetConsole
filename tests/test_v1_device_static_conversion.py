import sqlite3
import json
from hashlib import sha256
from contextlib import closing
from pathlib import Path

import pytest

from scripts.storage.convert_v1_device_static import (
    convert, write_output, checked_path, reconcile_device_identities,
)
from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot


def test_conversion_import_preserves_explicit_ids_and_never_exports_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    from netconsole.repositories import v2_integer_foundation as foundation
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    source = tmp_path / "source" / "db" / "devices.db"
    source.parent.mkdir(parents=True)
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
    reconcile_args = dict(source_site="source", target_site=12, display_name="line",
                          expected_source_sha256=report["source_sha256"], target_snapshot=snapshot)
    proof = reconcile_device_identities(source, **reconcile_args)
    assert proof.source_sha256 == sha256(before).hexdigest()
    assert proof.target_static_sha256 == sha256(snapshot).hexdigest()
    assert proof.source_site == "source" and proof.target_site == 12
    # Both names and IPs are identical, yet UUID and original integer IDs stay distinct.
    assert dict(proof.device_ids) == {"uuid-a": 7, "uuid-b": 9}
    assert proof.device_id_for_uuid(source_site="source", device_uuid="uuid-b") == 9
    assert "uuid-a" not in repr(proof)
    with pytest.raises(TypeError):
        proof.device_ids["uuid-a"] = 9
    with pytest.raises(AttributeError):
        proof.target_site = 13
    with pytest.raises(ValueError, match="source site differs"):
        proof.device_id_for_uuid(source_site="other", device_uuid="uuid-a")
    with pytest.raises(ValueError, match="UUID is absent"):
        proof.device_id_for_uuid(source_site="source", device_uuid="missing")
    with pytest.raises(ValueError, match="digest differs"):
        reconcile_device_identities(source, **{**reconcile_args, "expected_source_sha256": "0" * 64})
    with pytest.raises(ValueError, match="explicit lowercase digest"):
        reconcile_device_identities(source, **{**reconcile_args, "expected_source_sha256": ""})
    with pytest.raises(ValueError, match="site"):
        reconcile_device_identities(source, **{**reconcile_args, "target_site": 13})
    for table, field, value in (("devices", "name", "changed"),
                                ("devices", "device_id", "8"),
                                ("management_addresses", "address", "192.0.2.2"),
                                ("organizations", "name", "changed")):
        changed = json.loads(snapshot)
        changed["records"][table][0][field] = value
        with pytest.raises(ValueError):
            reconcile_device_identities(source, **{**reconcile_args, "target_snapshot": json.dumps(changed).encode()})
    with pytest.raises(FileExistsError):
        initialize_integer_site_from_snapshot(root, 12, raw)
    assert target.export_static_snapshot(include_site_profile=True) == snapshot
    assert source.read_bytes() == before
    assert report["source_devices"] == report["target_devices"] == 2
    assert not report["credentials_exported"]
    for blocked in ("D:/NetConsoleData/sites/other/out.json", "D:/NetConsoleData-dev/sites/other/out.json",
                    "D:/NetConsoleData-dev-v2/123/out.json", "D:/study/out.json"):
        with pytest.raises(ValueError, match="output must belong"):
            write_output(Path(blocked), raw)
    with pytest.raises(ValueError, match="selected site"):
        convert(source, source_site="wrong", target_site=12, display_name="line")
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE devices SET group_id=999 WHERE id=7")
    with pytest.raises(ValueError, match="missing selected-site group"):
        convert(source, source_site="source", target_site=12, display_name="line")
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("DELETE FROM device_groups")
    with pytest.raises(ValueError, match="empty groups"):
        convert(source, source_site="source", target_site=12, display_name="line")
    metadata = source.parent.parent / "site_meta.json"
    metadata.write_text('{"site_id":"wrong"}', encoding="utf-8")
    with pytest.raises(ValueError, match="metadata site differs"):
        convert(source, source_site="source", target_site=12, display_name="line")
    metadata.write_text('{"site_id":"source"}', encoding="utf-8")
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE devices SET group_id=NULL")
    _, empty_report = convert(source, source_site="source", target_site=12, display_name="line")
    assert empty_report["source_groups"] == empty_report["target_groups"] == 0
    with pytest.raises(ValueError, match="digest differs"):
        reconcile_device_identities(source, **reconcile_args)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE devices SET device_uuid='uuid-a' WHERE id=9")
    with pytest.raises(ValueError, match="duplicate source device UUID"):
        reconcile_device_identities(source, **reconcile_args)
    for invalid in (" ", "uuid-b ", "\tuuid-b", b"uuid-b"):
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("UPDATE devices SET device_uuid=? WHERE id=9", (invalid,))
        with pytest.raises(ValueError, match="source device UUID"):
            convert(source, source_site="source", target_site=12, display_name="line")
    for blocked in ("D:/NetConsoleData/sites/source/db/devices.db",
                    "D:/NetConsoleData-dev-v2/sites/source/db/devices.db"):
        with pytest.raises(ValueError, match="source must belong"):
            convert(Path(blocked), source_site="source", target_site=12, display_name="line")


def test_real_source_requires_exact_selected_site_directory(tmp_path, monkeypatch):
    from scripts.storage import convert_v1_device_static as converter
    monkeypatch.setattr(converter, "DEV_SITES", tmp_path)
    for directory, selected in (("other", "source"), ("source/backup", "source"),
                                ("other/source", "source"), ("source", " ")):
        with pytest.raises(ValueError, match="selected site"):
            convert(tmp_path / directory / "db" / "devices.db", source_site=selected,
                    target_site=12, display_name="line")


def test_nonempty_wal_is_refused_without_source_write(tmp_path):
    source = tmp_path / "source" / "db" / "devices.db"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"untouched")
    wal = source.with_name("devices.db-wal")
    wal.write_bytes(b"uncheckpointed")
    with pytest.raises(ValueError, match="sidecar"):
        convert(source, source_site="source", target_site=12, display_name="line")
    assert source.read_bytes() == b"untouched"
    assert wal.read_bytes() == b"uncheckpointed"


def test_linked_path_is_rejected_before_resolution(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        import subprocess
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f'New-Item -ItemType Junction -Path "{link}" -Target "{real}" | Out-Null'], check=True)
    with pytest.raises(ValueError, match="linked or reparse"):
        checked_path(link / "db" / "devices.db")


def test_metadata_is_bounded_and_requires_an_object(tmp_path):
    from scripts.storage.convert_v1_device_static import metadata_site_id
    path = tmp_path / "site_meta.json"
    assert metadata_site_id(path) is None
    path.write_text('{"site_id":"selected"}', encoding="utf-8")
    assert metadata_site_id(path) == "selected"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object"):
        metadata_site_id(path)
    path.write_bytes(b" " * 65537)
    with pytest.raises(ValueError, match="oversized"):
        metadata_site_id(path)


def test_output_is_exclusive_and_requires_existing_task_run(tmp_path, monkeypatch):
    from scripts.storage import convert_v1_device_static as converter
    monkeypatch.setattr(converter, "output_base", lambda: tmp_path)
    with pytest.raises(ValueError, match="must already exist"):
        write_output(tmp_path / "task" / "run" / "out.json", b"snapshot")
    path = tmp_path / "task" / "run" / "out.json"
    path.parent.mkdir(parents=True)
    write_output(path, b"snapshot")
    with pytest.raises(FileExistsError):
        write_output(path, b"changed")
    assert path.read_bytes() == b"snapshot"
