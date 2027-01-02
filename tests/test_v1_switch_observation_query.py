"""Legacy observations stay source-bound and never become native events."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
import sqlite3
import sys

import pytest

from scripts.storage import convert_v1_device_static as conversion
from scripts.storage import query_v1_switch_observations as query


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    monkeypatch.setattr(conversion, "output_base", lambda: tmp_path)
    monkeypatch.setattr(query, "output_base", lambda: tmp_path)
    source = tmp_path / "source" / "db" / "devices.db"
    source.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript(
            "CREATE TABLE device_groups(id INTEGER,site_id TEXT,name TEXT);"
            "CREATE TABLE devices(id INTEGER,device_uuid TEXT,name TEXT,device_type TEXT,group_id INTEGER,"
            "primary_address TEXT,backup_address TEXT,password TEXT);"
            "INSERT INTO device_groups VALUES(1,'source','group');"
            "INSERT INTO devices VALUES(7,'switch-uuid','same-name','SW',1,'192.0.2.1',NULL,'PRIVATE');"
            "INSERT INTO devices VALUES(8,'ac-uuid','same-name','AC',1,'192.0.2.1',NULL,'PRIVATE');"
            "INSERT INTO devices VALUES(9,'other-switch-uuid','same-name','SW',1,'192.0.2.1',NULL,'PRIVATE');"
        )
        for table, fields, basis in query._STREAMS.values():
            selected = (*query._COMMON, *fields, *(("change_kind",) if basis == "legacy_retained_change" else ()))
            db.execute(f"CREATE TABLE {table}({','.join(name + (' INTEGER PRIMARY KEY' if name == 'id' else ' TEXT') for name in selected)},"
                       "device_uuid TEXT,site_id TEXT,raw_log_path TEXT)")
            for key in range(1, 44):
                row = {field: None for field in selected}
                row.update(id=key, collected_at="2026-12-20 01:02:03", source_revision="17")
                if basis == "legacy_retained_change":
                    row["change_kind"] = "missing" if key == 2 else "change"
                if "rx_power" in fields:
                    row.update(interface_name="GE1/0/1", rx_power="0", tx_power="-4.5", status="unknown")
                else:
                    row.update(local_interface="GE1/0/1", neighbor_mac="aa:bb:cc:dd:ee:ff",
                               neighbor_sysname="same-name", neighbor_ip="192.0.2.1")
                uuid = "other-switch-uuid" if key == 43 else "switch-uuid"
                site = "site" if key == 42 else "source"
                db.execute(f"INSERT INTO {table} VALUES({','.join('?' for _ in range(len(selected)+3))})",
                           (*row.values(), uuid, site, "PRIVATE_RAW_PATH"))
    snapshot, report = conversion.convert(source, source_site="source", target_site=12, display_name="line")
    identity = conversion.reconcile_device_identities(source, source_site="source", target_site=12,
        display_name="line", expected_source_sha256=report["source_sha256"], target_snapshot=snapshot)
    return source, identity


def test_cli_default_snapshot_needs_no_fit_ap_tables(legacy, tmp_path, monkeypatch, capsys):
    source, identity = legacy
    snapshot, _ = conversion.convert(source, source_site="source", target_site=12, display_name="line")
    target = tmp_path / "static.json"
    target.write_bytes(snapshot)
    monkeypatch.setattr(sys, "argv", [
        "query_v1_switch_observations", str(source), "--source-site", "source",
        "--target-site", "12", "--display-name", "line",
        "--source-sha256", identity.source_sha256, "--target-snapshot", str(target),
        "--stream", "lldp-current", "--device-id", "7", "--limit", "1",
    ])
    query.main()
    page = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in page["items"]] == [1] and page["next_cursor"] == 1


@pytest.mark.parametrize("stream", tuple(query._STREAMS))
def test_cli_fit_ap_snapshot_requires_opt_in_and_keeps_switch_identity(legacy, tmp_path, monkeypatch, capsys, stream):
    source, original = legacy
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript(
            "CREATE TABLE ac_fit_ap_resources(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,"
            "ap_name TEXT,ap_mac TEXT,site_key TEXT);"
            "CREATE TABLE ap_entities(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,"
            "ap_name TEXT,ap_mac TEXT,site_key TEXT,site_id TEXT);"
            "INSERT INTO ac_fit_ap_resources VALUES"
            "(1,'derived-ap-uuid','ac-uuid','Derived AP','02:11:22:33:44:55','source');"
            "INSERT INTO ap_entities VALUES"
            "(1,'derived-ap-uuid','ac-uuid','Derived AP','02:11:22:33:44:55','source','source');"
        )
    snapshot, report = conversion.convert(
        source, source_site="source", target_site=12, display_name="line", include_fit_aps=True,
    )
    assert report["fit_aps"]["included"] == 1
    records = json.loads(snapshot)["records"]
    assert records["devices"][-1]["device_id"] == 10
    identity = conversion.reconcile_device_identities(
        source, source_site="source", target_site=12, display_name="line",
        expected_source_sha256=report["source_sha256"], target_snapshot=snapshot, include_fit_aps=True,
    )
    assert dict(identity.device_ids) == dict(original.device_ids)
    assert "derived-ap-uuid" not in identity.device_ids
    target = tmp_path / "static.json"
    target.write_bytes(snapshot)
    argv = [
        "query_v1_switch_observations", str(source), "--source-site", "source",
        "--target-site", "12", "--display-name", "line",
        "--source-sha256", report["source_sha256"], "--target-snapshot", str(target),
        "--stream", stream, "--after-id", "40", "--limit", "1", "--device-id", "7",
    ]
    before = source.read_bytes(), target.read_bytes()
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="target Static records differ"):
        query.main()
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(sys, "argv", [*argv, "--include-fit-aps"])
    query.main()
    page = json.loads(capsys.readouterr().out)
    assert page["device_id"] == 7 and [row["id"] for row in page["items"]] == [41]
    assert page["next_cursor"] is None
    assert not page["native_raw_verified"] and not page["event_importable"]
    monkeypatch.setattr(sys, "argv", [*argv[:-1], "10", "--include-fit-aps"])
    with pytest.raises(ValueError, match="target device is absent or ambiguous"):
        query.main()
    assert capsys.readouterr().out == ""
    assert before == (source.read_bytes(), target.read_bytes())


@pytest.mark.parametrize("stream", tuple(query._STREAMS))
def test_exact_switch_pages_keep_scope_conflicts_unknown_without_native_claims(legacy, stream):
    source, identity = legacy
    before = {path.name: path.read_bytes() for path in source.parent.iterdir()}
    first = query.query_switch_observations(source, identity, device_id=7, stream=stream)
    assert first["scope_confirmed_rows"] == 41 and first["scope_unconfirmed_rows"] == 1
    assert len(first["items"]) == 40 and first["next_cursor"] == 40
    second = query.query_switch_observations(source, identity, device_id=7, stream=stream, after_id=40)
    assert [row["id"] for row in second["items"]] == [41] and second["next_cursor"] is None
    assert first["device_id"] == 7 and first["target_site_id"] == 12
    assert not first["native_raw_verified"] and not first["event_importable"]
    row = first["items"][0]
    assert row["raw_reference_present"] and row["collected_at"] == "2026-12-20 01:02:03"
    if stream.endswith("history"):
        assert first["evidence_basis"] == "legacy_retained_change"
        assert first["items"][1]["change_kind"] == "missing"
    else:
        assert first["evidence_basis"] == "legacy_snapshot" and "change_kind" not in row
    if stream.startswith("optical"):
        assert row["rx_power"] == "0" and row["status"] == "unknown"
    encoded = json.dumps(first)
    assert all(secret not in encoded for secret in ("PRIVATE", "switch-uuid", "password", "raw_log_path"))
    other = query.query_switch_observations(source, identity, device_id=9, stream=stream)
    assert [row["id"] for row in other["items"]] == [43]
    assert before == {path.name: path.read_bytes() for path in source.parent.iterdir()}


@pytest.mark.parametrize("options", [
    {"device_id": 8}, {"device_id": 99}, {"device_id": True}, {"limit": 41},
    {"limit": True}, {"after_id": 0}, {"stream": "devices"}, {"stream": []},
])
def test_query_rejects_weak_identity_unbounded_scope_and_arbitrary_tables(legacy, options):
    source, identity = legacy
    with pytest.raises(ValueError):
        query.query_switch_observations(source, identity, **({"device_id": 7, "stream": "lldp-history"} | options))


@pytest.mark.parametrize("stream", tuple(query._STREAMS))
@pytest.mark.parametrize("reference,run,status", [
    (None, "run-1", "MISSING_REFERENCE"),
    ("", "run-1", "MISSING_REFERENCE"),
    ("D:/old-root/sites/source/files/private.log", "run-1", "NON_RELATIVE_REFERENCE"),
    ("D:/old-root/files/record.log".replace("/", chr(92)), "run-1", "NON_RELATIVE_REFERENCE"),
    ("//server/private/record.log", "run-1", "NON_RELATIVE_REFERENCE"),
    ("files/config_center/raw_logs/collect/run-1/other-switch-uuid.log", "run-1", "REFERENCE_MISMATCH"),
    ("files/config_center/raw_logs/collect/run-2/switch-uuid.log", "run-1", "REFERENCE_MISMATCH"),
    ("../other/record.log", "run-1", "REFERENCE_MISMATCH"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log", None, "MISSING_RUN"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log", "", "MISSING_RUN"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log", "../run-1", "INVALID_RUN"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log", "run-1", "EXACT_RELATIVE_CANDIDATE"),
])
def test_page_classifies_raw_references_without_opening_or_resolving_logs(
    legacy, monkeypatch, stream, reference, run, status,
):
    source, identity = legacy
    table = query._STREAMS[stream][0]
    with closing(sqlite3.connect(source)) as db, db:
        db.execute(f"ALTER TABLE {table} ADD COLUMN collect_run_uuid TEXT")
        db.execute(f"UPDATE {table} SET raw_log_path=?,collect_run_uuid=? WHERE id=1", (reference, run))
    identity = replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest())
    before = source.read_bytes()
    checked = query.checked_path
    def check_only_database_roots(path):
        assert path in (source, query.DEV_SITES), "observation classification must not resolve Raw paths"
        return checked(path)
    monkeypatch.setattr(query, "checked_path", check_only_database_roots)
    page = query.query_switch_observations(source, identity, device_id=7, stream=stream, limit=1)
    item = page["items"][0]
    assert item["raw_reference_status"] == status
    assert item["raw_reference_present"] is bool(reference)
    assert not page["native_raw_verified"] and not page["event_importable"]
    assert all(secret not in json.dumps(page) for secret in ("old-root", "server", "switch-uuid", "raw_log_path"))
    assert source.read_bytes() == before
    assert not (source.parent.parent / "files").exists()
    if status != "EXACT_RELATIVE_CANDIDATE":
        with pytest.raises(ValueError, match="exact selected-site"):
            query.read_switch_raw_page(source, identity, device_id=7, stream=stream, observation_id=1)


@pytest.mark.parametrize("reference,run,status", [
    ("files/config_center/raw_logs/collect/123/switch-uuid.log", 123, "INVALID_RUN"),
    (b"files/config_center/raw_logs/collect/123/switch-uuid.log", "123", "INVALID_REFERENCE"),
    ("files/config_center/raw_logs/collect/123/switch-uuid.log\x00extra", "123", "INVALID_REFERENCE"),
    ("files/config_center/raw_logs/collect/123/switch-uuid.log", "123\x00extra", "INVALID_RUN"),
])
def test_page_and_exact_reader_reject_invalid_sqlite_text(legacy, reference, run, status):
    source, identity = legacy
    table = query._STREAMS["lldp-current"][0]
    with closing(sqlite3.connect(source)) as db, db:
        db.execute(f"ALTER TABLE {table} ADD COLUMN collect_run_uuid")
        db.execute(f"UPDATE {table} SET raw_log_path=?,collect_run_uuid=? WHERE id=1", (reference, run))
    identity = replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest())
    page = query.query_switch_observations(source, identity, device_id=7, stream="lldp-current", limit=1)
    assert page["items"][0]["raw_reference_status"] == status
    with pytest.raises(ValueError, match="exact selected-site"):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)


def test_page_keeps_old_schema_queryable_without_raw_run_contract(legacy):
    source, identity = legacy
    page = query.query_switch_observations(source, identity, device_id=7, stream="lldp-current", limit=1)
    assert page["items"][0]["raw_reference_present"]
    assert page["items"][0]["raw_reference_status"] == "MISSING_RUN_CONTRACT"
    with pytest.raises(ValueError, match="explicit raw run contract"):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)


def test_changed_source_cannot_reuse_reconciled_cursor_or_identity(legacy):
    source, identity = legacy
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE devices SET name='different' WHERE id=7")
    with pytest.raises(ValueError, match="digest changed"):
        query.query_switch_observations(source, identity, device_id=7, stream="lldp-history", after_id=40)


def test_explicit_authority_path_cannot_switch_sites_even_with_same_mapping(legacy, monkeypatch):
    source, identity = legacy
    monkeypatch.setattr(query, "DEV_SITES", source.parents[2])
    wrong = replace(identity, source_site="other")
    with pytest.raises(ValueError, match="source path differs"):
        query.query_switch_observations(source, wrong, device_id=7, stream="lldp-history")


def test_active_wal_is_blocked_without_checkpoint_or_database_copy(legacy):
    source, identity = legacy
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("UPDATE devices SET name='active' WHERE id=7")
        writer.commit()
        with pytest.raises(ValueError):
            query.query_switch_observations(source, identity, device_id=7, stream="lldp-history")


def test_oversized_field_refuses_page_without_returning_partial_evidence(legacy):
    source, identity = legacy
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE device_lldp_neighbors_history SET neighbor_sysname=? WHERE id=2", ("x" * 16385,))
    approved = replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="bounded field"):
        query.query_switch_observations(source, approved, device_id=7, stream="lldp-history")


def test_absent_scope_column_cannot_be_replaced_by_path_or_device_name(legacy):
    source, identity = legacy
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("ALTER TABLE device_lldp_neighbors_history DROP COLUMN site_id")
    approved = replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="explicit scope"):
        query.query_switch_observations(source, approved, device_id=7, stream="lldp-history")


@pytest.fixture
def raw_legacy(legacy):
    source, identity = legacy
    reference = "files/config_center/raw_logs/collect/run-1/switch-uuid.log"
    with closing(sqlite3.connect(source)) as db, db:
        for table, *_ in query._STREAMS.values():
            db.execute(f"ALTER TABLE {table} ADD COLUMN collect_run_uuid TEXT")
            db.execute(f"UPDATE {table} SET raw_log_path=?,collect_run_uuid=? WHERE id=1", (reference, "run-1"))
    raw = source.parent.parent / reference
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"display lldp neighbor-information\r\n" + bytes(range(256)) * 100)
    return source, replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest()), raw


@pytest.mark.parametrize("stream", tuple(query._STREAMS))
def test_raw_pages_preserve_bytes_hash_without_native_or_historical_authority(raw_legacy, stream):
    source, identity, raw = raw_legacy
    before = source.read_bytes(), raw.read_bytes()
    first = query.read_switch_raw_page(source, identity, device_id=7, stream=stream, observation_id=1)
    second = query.read_switch_raw_page(source, identity, device_id=7, stream=stream, observation_id=1,
                                      offset=first["next_offset"], expected_raw_sha256=first["raw_sha256"])
    assert first["raw_bytes"] + second["raw_bytes"] == before[1]
    assert first["raw_sha256"] == sha256(before[1]).hexdigest() and second["next_offset"] is None
    assert first["evidence_basis"] == "legacy_local_raw_read"
    assert not any(first[key] for key in ("native_raw_verified", "event_importable", "historical_raw_provenance_verified"))
    assert before == (source.read_bytes(), raw.read_bytes())
    assert not any(key in first for key in ("raw_log_path", "device_uuid", "collect_run_uuid"))


@pytest.mark.parametrize("options", [
    {"offset": -1}, {"offset": True}, {"limit": 16385}, {"limit": False},
    {"offset": 1}, {"expected_raw_sha256": "A" * 64}, {"observation_id": 43}, {"observation_id": 42},
])
def test_raw_refuses_unbounded_reads_missing_cursor_digest_or_foreign_observation(raw_legacy, options):
    source, identity, _ = raw_legacy
    with pytest.raises(ValueError):
        query.read_switch_raw_page(source, identity, **({"device_id": 7, "stream": "lldp-current", "observation_id": 1} | options))


@pytest.mark.parametrize("reference,run", [
    ("D:/NetConsoleData/sites/source/files/raw.log", "run-1"),
    ("../other/files/raw.log", "run-1"),
    ("files/config_center/raw_logs/collect/run-2/switch-uuid.log", "run-1"),
    ("files/config_center/raw_logs/collect/run-1/other-switch-uuid.log", "run-1"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log:secret", "run-1"),
    ("files/config_center/raw_logs/collect/run-1/switch-uuid.log", None),
])
def test_raw_never_follows_external_paths_or_infers_run_and_device(raw_legacy, reference, run):
    source, identity, _ = raw_legacy
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE device_lldp_neighbors SET raw_log_path=?,collect_run_uuid=? WHERE id=1", (reference, run))
    identity = replace(identity, source_sha256=sha256(source.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="exact selected-site"):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)


def test_raw_missing_file_is_unknown_and_never_reconstructed(raw_legacy):
    source, identity, raw = raw_legacy
    raw.unlink()
    with pytest.raises((FileNotFoundError, ValueError)):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)
    assert not raw.exists()


def test_raw_second_page_rejects_changed_file_without_reusing_old_digest(raw_legacy):
    source, identity, raw = raw_legacy
    first = query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)
    raw.write_bytes(b"different")
    with pytest.raises(ValueError, match="digest differs"):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1,
                                  offset=1, expected_raw_sha256=first["raw_sha256"])


@pytest.mark.parametrize("size", [0, 1048577])
def test_raw_size_budget_and_empty_original(raw_legacy, size):
    source, identity, raw = raw_legacy
    raw.write_bytes(b"x" * size)
    if size:
        with pytest.raises(ValueError, match="one MiB"):
            query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)
    else:
        page = query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)
        assert page["raw_bytes"] == b"" and page["next_offset"] is None
        assert not page["historical_raw_provenance_verified"]


def test_raw_rejects_hardlinks_without_reading_an_alias(raw_legacy):
    source, identity, raw = raw_legacy
    os.link(raw, raw.with_suffix(".alias"))
    with pytest.raises(ValueError):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)


@pytest.mark.skipif(os.name != "nt", reason="Windows write/delete sharing pins")
def test_raw_refuses_an_active_windows_writer(raw_legacy):
    source, identity, raw = raw_legacy
    with raw.open("ab"):
        with pytest.raises((ValueError, OSError)):
            query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)


def test_raw_rechecks_source_digest_after_observation_lookup(raw_legacy, monkeypatch):
    source, identity, _ = raw_legacy
    original = query.query_switch_observations
    def lookup(*args, **kwargs):
        page = original(*args, **kwargs)
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("UPDATE devices SET name=? WHERE id=7", ("different",))
        return page
    monkeypatch.setattr(query, "query_switch_observations", lookup)
    with pytest.raises(ValueError, match="source digest changed before raw read"):
        query.read_switch_raw_page(source, identity, device_id=7, stream="lldp-current", observation_id=1)
