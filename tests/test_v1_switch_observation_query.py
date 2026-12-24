"""Legacy observations stay source-bound and never become native events."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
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
