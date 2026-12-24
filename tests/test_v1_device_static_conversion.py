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


@pytest.fixture
def fit_ap_source(tmp_path):
    source = tmp_path / "source" / "db" / "devices.db"
    source.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript(
            "CREATE TABLE device_groups(id INTEGER,site_id TEXT,name TEXT);"
            "CREATE TABLE devices(id INTEGER,device_uuid TEXT,name TEXT,device_type TEXT,group_id INTEGER,"
            "primary_address TEXT,backup_address TEXT,password TEXT);"
            "CREATE TABLE ac_fit_ap_resources(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,ap_name TEXT,"
            "ap_mac TEXT,site_key TEXT,ap_ip TEXT,state TEXT);"
            "CREATE TABLE ap_entities(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,ap_name TEXT,"
            "ap_mac TEXT,site_key TEXT,site_id TEXT);"
        )
        db.execute("INSERT INTO device_groups VALUES(4,'source','group')")
        db.executemany("INSERT INTO devices VALUES(?,?,?,?,?,?,?,?)", [
            (7, "ac-a", "Shared AP", "AC", 4, "192.0.2.1", None, "NEVER_EXPORT"),
            (9, "ac-b", "Shared AP", "AC", 4, "192.0.2.1", None, "NEVER_EXPORT"),
        ])
        # Resource order and AP names cannot determine identity or new ID order.
        db.executemany("INSERT INTO ac_fit_ap_resources VALUES(?,?,?,?,?,?,?,?)", [
            (1, "ap-b", "ac-b", "Shared AP", "02aa-bbcc-dd02", "source", "203.0.113.99", "online"),
            (2, "ap-a", "ac-a", "Shared AP", "02aa-bbcc-dd01", "source", "203.0.113.99", "offline"),
        ])
        db.executemany("INSERT INTO ap_entities VALUES(?,?,?,?,?,?,?)", [
            (3, "ap-a", "ac-a", "Shared AP", "02:aa:bb:cc:dd:01", "source", "source"),
            (4, "ap-b", "ac-b", "Shared AP", "02:aa:bb:cc:dd:02", "source", "source"),
        ])
    return source


_FIT_AP_ARGS = dict(source_site="source", target_site=12, display_name="line")


def test_optional_fit_aps_use_single_pinned_read_and_leave_default_conversion_unchanged(fit_ap_source, monkeypatch):
    from scripts.storage import convert_v1_device_static as converter
    before = fit_ap_source.read_bytes()
    calls = []
    queries = []
    original = converter.read_quiescent_sqlite
    def read_once(source, reader):
        calls.append(source)
        def capture(db):
            db.set_trace_callback(queries.append)
            return reader(db)
        return original(source, capture)
    monkeypatch.setattr(converter, "read_quiescent_sqlite", read_once)
    legacy, legacy_report = convert(fit_ap_source, **_FIT_AP_ARGS)
    expected = dict(kind="netconsole-v2-static-snapshot", schema=3, site_id=12, records=dict(
        organizations=[dict(org_id=4, parent_org_id=5, kind="other", name="group"),
                       dict(org_id=5, parent_org_id=None, kind="line", name="line")],
        devices=[dict(device_id=key, name="Shared AP", kind="ac", org_id=4, retired=False) for key in (7, 9)],
        management_addresses=[dict(address_id=key, device_id=device_id, role="PRIMARY", address="192.0.2.1")
                              for key, device_id in ((1, 7), (2, 9))],
        ports=[], fit_ap_ac=[], rail_segments=[], fit_ap_segments=[], vehicles=[],
        site_profile=[dict(site_id=12, display_name="line", line_org_id=5)]))
    assert legacy == json.dumps(expected, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert legacy_report == dict(source_devices=2, source_groups=1, target_devices=2, target_groups=1, addresses=2,
        types_without_exact_target={}, source_sha256=sha256(before).hexdigest(), credentials_exported=False,
        inferred_associations=0, source_modified=False)
    assert len(calls) == 1
    assert not any("ac_fit_ap_resources" in sql or "ap_entities" in sql for sql in queries)
    assert convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=False) == (legacy, legacy_report)
    calls.clear()
    queries.clear()
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert calls == [fit_ap_source]
    assert sum("FROM ac_fit_ap_resources" in sql for sql in queries) == 1
    assert sum("FROM ap_entities" in sql for sql in queries) == 1
    records = json.loads(raw)["records"]
    assert records["devices"] == [*json.loads(legacy)["records"]["devices"],
        dict(device_id=10, name="Shared AP", kind="fit_ap", org_id=None, retired=False),
        dict(device_id=11, name="Shared AP", kind="fit_ap", org_id=None, retired=False)]
    assert records["fit_ap_ac"] == [dict(fit_ap_id=10, ac_id=7), dict(fit_ap_id=11, ac_id=9)]
    assert records["management_addresses"] == json.loads(legacy)["records"]["management_addresses"]
    assert report["fit_aps"] == dict(source_resources=2, source_entities=2, included=2, excluded=0,
                                    excluded_by_reason={}, entities_without_resource=0)
    assert report["source_devices"] == 2 and report["target_devices"] == 4
    assert report["source_sha256"] == sha256(before).hexdigest()
    assert report["inferred_associations"] == 0 and not report["source_modified"]
    for forbidden in (b"203.0.113.99", b"NEVER_EXPORT", b"ap-a", b"ap-b", b"online", b"offline"):
        assert forbidden not in raw
    assert fit_ap_source.read_bytes() == before
    assert convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True) == (raw, report)
    # The option does not affect any pre-existing output record or report field.
    for key, value in json.loads(legacy)["records"].items():
        if key not in {"devices", "fit_ap_ac"}:
            assert records[key] == value
    assert "fit_aps" not in legacy_report


@pytest.mark.parametrize(("change", "reason"), [
    ("UPDATE ac_fit_ap_resources SET site_key='other' WHERE ap_uuid='ap-a'", "site_conflict"),
    ("UPDATE ap_entities SET site_key='other' WHERE ap_uuid='ap-a'", "site_conflict"),
    ("UPDATE ap_entities SET site_id='other' WHERE ap_uuid='ap-a'", "site_conflict"),
    ("UPDATE ac_fit_ap_resources SET site_key=NULL WHERE ap_uuid='ap-a'", "site_conflict"),
    ("UPDATE ac_fit_ap_resources SET ap_uuid='' WHERE ap_uuid='ap-a'", "missing_ap_uuid"),
    ("UPDATE ac_fit_ap_resources SET ap_uuid=' ap-a' WHERE ap_uuid='ap-a'", "missing_ap_uuid"),
    ("DELETE FROM ap_entities WHERE ap_uuid='ap-a'", "missing_entity"),
    ("INSERT INTO ap_entities SELECT * FROM ap_entities WHERE ap_uuid='ap-a'", "duplicate_entity_uuid"),
    ("UPDATE ac_fit_ap_resources SET ac_device_uuid='missing' WHERE ap_uuid='ap-a'", "ac_identity_unconfirmed"),
    ("UPDATE ap_entities SET ac_device_uuid='ac-b' WHERE ap_uuid='ap-a'", "ac_identity_unconfirmed"),
    ("UPDATE devices SET device_type='SW' WHERE device_uuid='ac-a'", "ac_identity_unconfirmed"),
    ("UPDATE ac_fit_ap_resources SET ap_name='other' WHERE ap_uuid='ap-a'", "ap_name_unconfirmed"),
    ("UPDATE ap_entities SET ap_name=NULL WHERE ap_uuid='ap-a'", "ap_name_unconfirmed"),
    ("UPDATE ac_fit_ap_resources SET ap_mac='02aa-bbcc-dd03' WHERE ap_uuid='ap-a'", "physical_mac_unconfirmed"),
    ("UPDATE ap_entities SET ap_mac=NULL WHERE ap_uuid='ap-a'", "physical_mac_unconfirmed"),
    ("UPDATE ac_fit_ap_resources SET ap_uuid='ac-a'; UPDATE ap_entities SET ap_uuid='ac-a'", "duplicate_resource_uuid"),
])
def test_optional_fit_ap_evidence_rejects_conflicts_without_guessing(fit_ap_source, change, reason):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.executescript(change)
    before = fit_ap_source.read_bytes()
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    stats = report["fit_aps"]
    assert stats["excluded_by_reason"][reason] >= 1
    assert stats["included"] + stats["excluded"] == stats["source_resources"]
    assert stats["included"] <= 1
    records = json.loads(raw)["records"]
    assert all(row["ac_id"] == 9 for row in records["fit_ap_ac"])
    assert fit_ap_source.read_bytes() == before


@pytest.mark.parametrize("mac", [None, "", "garbage", "0000-0000-0000", "ffff-ffff-ffff", "0100-5e00-0001"])
def test_optional_fit_aps_require_valid_unicast_physical_mac(fit_ap_source, mac):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("UPDATE ac_fit_ap_resources SET ap_mac=? WHERE ap_uuid='ap-a'", (mac,))
        db.execute("UPDATE ap_entities SET ap_mac=? WHERE ap_uuid='ap-a'", (mac,))
    _, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert report["fit_aps"]["excluded_by_reason"] == {"physical_mac_unconfirmed": 1}


@pytest.mark.parametrize("change", [
    "UPDATE ac_fit_ap_resources SET ap_mac='02aa-bbcc-dd01' WHERE ap_uuid='ap-b'",
    "UPDATE ap_entities SET ap_mac='02aa-bbcc-dd01' WHERE ap_uuid='ap-b'",
    "UPDATE ac_fit_ap_resources SET ap_mac='02aa-bbcc-dd01'; UPDATE ap_entities SET ap_mac='02aa-bbcc-dd01'",
    "INSERT INTO ac_fit_ap_resources SELECT * FROM ac_fit_ap_resources",
])
def test_optional_fit_aps_never_publish_duplicate_physical_or_resource_identity(fit_ap_source, change):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.executescript(change)
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert not json.loads(raw)["records"]["fit_ap_ac"]
    assert report["fit_aps"]["included"] == 0
    assert report["fit_aps"]["excluded"] == report["fit_aps"]["source_resources"]


@pytest.mark.parametrize("same_uuid", [False, True])
def test_optional_fit_aps_do_not_reuse_device_uuid_namespace(fit_ap_source, same_uuid):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("INSERT INTO devices VALUES(20,?,'Shared AP','FIT-AP',4,'203.0.113.99',NULL,'NEVER_EXPORT')",
                   ("ap-a" if same_uuid else "legacy-device-ap",))
    baseline, _ = convert(fit_ap_source, **_FIT_AP_ARGS)
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert raw == baseline
    assert report["fit_aps"]["excluded_by_reason"] == {"existing_fit_ap_identity_ambiguous": 2}


def test_optional_fit_ap_device_uuid_collision_is_excluded(fit_ap_source):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("UPDATE devices SET device_uuid='ap-a' WHERE id=7")
        db.execute("UPDATE ac_fit_ap_resources SET ac_device_uuid='ap-a' WHERE ap_uuid='ap-a'")
        db.execute("UPDATE ap_entities SET ac_device_uuid='ap-a' WHERE ap_uuid='ap-a'")
    _, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert report["fit_aps"]["excluded_by_reason"] == {"device_uuid_namespace_conflict": 1}


def test_optional_fit_aps_import_and_reconcile_without_expanding_device_uuid_authority(fit_ap_source, tmp_path, monkeypatch):
    from netconsole.repositories import v2_integer_foundation as foundation
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    root = tmp_path / "_runs" / "fit-ap" / "fixture"
    root.mkdir(parents=True)
    target = initialize_integer_site_from_snapshot(root, 12, raw)
    with target._open("static") as db:
        assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac ORDER BY fit_ap_id").fetchall() == [(10, 7), (11, 9)]
        assert db.execute("SELECT COUNT(*) FROM management_addresses WHERE device_id IN (10,11)").fetchone()[0] == 0
    snapshot = target.export_static_snapshot(include_site_profile=True)
    arguments = dict(**_FIT_AP_ARGS, expected_source_sha256=report["source_sha256"], target_snapshot=snapshot)
    proof = reconcile_device_identities(fit_ap_source, **arguments, include_fit_aps=True)
    assert dict(proof.device_ids) == {"ac-a": 7, "ac-b": 9}
    with pytest.raises(ValueError, match="UUID is absent"):
        proof.device_id_for_uuid(source_site="source", device_uuid="ap-a")
    with pytest.raises(ValueError, match="Static records differ"):
        reconcile_device_identities(fit_ap_source, **arguments)
    changed = json.loads(snapshot)
    changed["records"]["fit_ap_ac"][0]["ac_id"] = 9
    with pytest.raises(ValueError):
        reconcile_device_identities(fit_ap_source, **{**arguments, "target_snapshot": json.dumps(changed).encode()},
                                    include_fit_aps=True)


def test_optional_fit_ap_orphan_entity_is_counted_without_creating_a_device(fit_ap_source):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("INSERT INTO ap_entities VALUES(5,'orphan','ac-a','orphan AP','02aa-bbcc-dd03','source','source')")
    raw, report = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert report["fit_aps"]["entities_without_resource"] == 1
    assert report["fit_aps"]["included"] == 2
    assert len(json.loads(raw)["records"]["devices"]) == 4


@pytest.mark.parametrize("flag", [None, 1, "true"])
def test_optional_fit_ap_flag_requires_explicit_boolean(fit_ap_source, flag):
    with pytest.raises(ValueError, match="explicit boolean"):
        convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=flag)


def test_optional_fit_ap_source_row_budget_is_checked_before_processing():
    from scripts.storage.convert_v1_device_static import _fit_ap_records
    for resources, entities in (([None] * 50001, []), ([], [None] * 50001)):
        with pytest.raises(ValueError, match="row budget"):
            _fit_ap_records(resources, entities, [], "source")


def test_optional_fit_ap_ids_follow_uuid_order_and_preserve_large_integers(fit_ap_source):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("UPDATE devices SET id=9007199254740993 WHERE id=9")
    first, _ = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("UPDATE ac_fit_ap_resources SET id=-id")
        db.execute("UPDATE ap_entities SET id=-id")
    second, _ = convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)
    assert first == second
    assert json.loads(first)["records"]["fit_ap_ac"] == [
        dict(fit_ap_id="9007199254740994", ac_id=7),
        dict(fit_ap_id="9007199254740995", ac_id="9007199254740993"),
    ]


def test_optional_fit_ap_id_allocation_refuses_integer_overflow(fit_ap_source):
    with closing(sqlite3.connect(fit_ap_source)) as db, db:
        db.execute("UPDATE devices SET id=9223372036854775807 WHERE id=9")
    with pytest.raises(ValueError, match="positive SQLite integer ID"):
        convert(fit_ap_source, **_FIT_AP_ARGS, include_fit_aps=True)


def test_optional_fit_ap_cli_is_explicit_and_read_only(fit_ap_source, monkeypatch, capsys):
    from scripts.storage import convert_v1_device_static as converter
    arguments = ["convert", str(fit_ap_source), "--source-site", "source", "--target-site", "12", "--display-name", "line"]
    monkeypatch.setattr("sys.argv", arguments)
    converter.main()
    assert "fit_aps" not in json.loads(capsys.readouterr().out)
    monkeypatch.setattr("sys.argv", [*arguments, "--include-fit-aps"])
    before = fit_ap_source.read_bytes()
    converter.main()
    assert json.loads(capsys.readouterr().out)["fit_aps"]["included"] == 2
    assert fit_ap_source.read_bytes() == before
