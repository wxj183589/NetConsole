"""Legacy observations stay source-bound and never become native events."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
import sqlite3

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
