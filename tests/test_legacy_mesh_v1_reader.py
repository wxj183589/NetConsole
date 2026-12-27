from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from netconsole.repositories.legacy_mesh_v1_reader import LegacyMeshV1Reader


def _create_v1_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE samples (
                id INTEGER PRIMARY KEY, source_file_id INTEGER, radio INTEGER,
                sample_time TEXT, sample_time_epoch_ms INTEGER, timestamp_tag TEXT
            );
            CREATE TABLE mesh_sessions (
                session_id TEXT PRIMARY KEY, radio INTEGER,
                peer_mac_normalized TEXT, peer_mac_raw TEXT,
                establish_time TEXT, first_sample_time TEXT,
                last_sample_time TEXT, sample_count INTEGER,
                active_sample_count INTEGER, standby_sample_count INTEGER
            );
            CREATE TABLE mesh_links (
                id INTEGER PRIMARY KEY, sample_id INTEGER, source_file_id INTEGER,
                source_file_order INTEGER, record_seq INTEGER,
                source_line_number INTEGER, raw_line TEXT, radio INTEGER,
                sample_time TEXT, link_state_raw TEXT, link_state TEXT,
                peer_mac_raw TEXT, peer_mac_normalized TEXT, peer_mac TEXT,
                peer_ap_name TEXT, peer_ap_mac TEXT, peer_site TEXT,
                peer_radio_id INTEGER, peer_radio TEXT, peer_radio_label TEXT,
                peer_radio_mac TEXT, peer_match_rule TEXT, peer_resolve_source TEXT,
                establish_time TEXT, duration_text TEXT, duration_seconds REAL,
                expected_duration_seconds REAL, duration_deviation_seconds REAL,
                link_count INTEGER, session_id TEXT, metrics_json TEXT,
                deltas_json TEXT, local_noise_dbm REAL, peer_noise_dbm REAL,
                local_signal_dbm REAL, peer_signal_dbm REAL,
                record_fingerprint TEXT
            );
            CREATE TABLE mesh_events (
                id INTEGER PRIMARY KEY, event_type TEXT, event_time TEXT,
                radio INTEGER, previous_sample_time TEXT,
                current_sample_time TEXT, observed_window_ms INTEGER,
                from_peer_mac TEXT, to_peer_mac TEXT, details_json TEXT,
                source_file_id INTEGER, source_line_number INTEGER
            );
            """
        )
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '1')"
        )
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('derived_analysis_version', '4')"
        )
        connection.execute(
            "INSERT INTO samples VALUES (1, 2, 1, '2026-12-01T00:00:00', 0, 't0')"
        )
        connection.execute(
            "INSERT INTO mesh_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "session-1",
                1,
                "peer",
                "peer-raw",
                "2026-12-01T00:00:00",
                "2026-12-01T00:00:00",
                "2026-12-01T00:00:01",
                2,
                2,
                0,
            ),
        )
        for row_id, sample_time in ((1, "2026-12-01T00:00:00"), (2, "2026-12-01T00:00:01")):
            connection.execute(
                """INSERT INTO mesh_links(
                    id, sample_id, source_file_id, source_file_order, record_seq,
                    source_line_number, raw_line, radio, sample_time,
                    link_state_raw, link_state, peer_mac_raw, peer_mac_normalized,
                    peer_mac, peer_ap_name, peer_ap_mac, peer_site, peer_radio_id,
                    peer_radio, peer_radio_label, peer_radio_mac, peer_match_rule,
                    peer_resolve_source, establish_time, duration_text,
                    duration_seconds, expected_duration_seconds,
                    duration_deviation_seconds, link_count, session_id,
                    metrics_json, deltas_json, local_noise_dbm, peer_noise_dbm,
                    local_signal_dbm, peer_signal_dbm, record_fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    row_id, 1, 2, 0, row_id, row_id, "", 1, sample_time,
                    "ACTIVE", "ACTIVE", "peer-raw", "peer", "peer", "", "", "",
                    None, "", "", "", "", "", "", "", None, None, None, 1,
                    "session-1", json.dumps({"local_tx_rate": 10}),
                    json.dumps({"local_tx_rate": 1}), None, None, -50, -51,
                    f"fingerprint-{row_id}",
                ),
            )
        connection.execute(
            "INSERT INTO mesh_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                "ACTIVE_SWITCH",
                "2026-12-01T00:00:01",
                1,
                "2026-12-01T00:00:00",
                "2026-12-01T00:00:01",
                1000,
                "peer",
                "peer",
                json.dumps({"reason": "test"}),
                2,
                2,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def test_legacy_mesh_v1_is_bounded_and_read_only(tmp_path: Path) -> None:
    path = tmp_path / "mesh.sqlite"
    _create_v1_database(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    reader = LegacyMeshV1Reader(path)
    assert reader.schema_report()["schema_version"] == "1"
    assert reader.summary()["counts"]["mesh_links"] == 2
    sessions = reader.list_sessions(page_size=1)
    assert sessions.total == 1
    assert sessions.items[0]["session_id"] == "session-1"
    links = reader.query_session_links("session-1", page_size=1)
    assert links.total == 2
    assert links.items[0]["metrics"]["local_tx_rate"] == 10
    events = reader.query_session_events("session-1")
    assert events.total == 1
    chunks = list(reader.replay_session("session-1", chunk_size=1))
    assert len(chunks) == 2
    assert sum(len(chunk["links"]) for chunk in chunks) == 2
    assert sum(len(chunk["events"]) for chunk in chunks) == 1
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_session_events_are_bound_to_the_selected_raw_source(tmp_path: Path) -> None:
    path = tmp_path / "mesh.sqlite"
    _create_v1_database(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO mesh_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                2,
                "UNRELATED_SOURCE_SWITCH",
                "2026-12-01T00:00:01",
                1,
                "2026-12-01T00:00:00",
                "2026-12-01T00:00:01",
                1000,
                "other-before",
                "other-after",
                "{}",
                99,
                2,
            ),
        )

    events = LegacyMeshV1Reader(path).query_session_events("session-1")

    assert [item["id"] for item in events.items] == [1]


def test_legacy_mesh_v1_replay_can_be_cancelled_between_chunks(tmp_path: Path) -> None:
    path = tmp_path / "mesh.sqlite"
    _create_v1_database(path)
    calls = 0

    def cancel() -> bool:
        nonlocal calls
        calls += 1
        return calls > 1

    chunks = list(LegacyMeshV1Reader(path).replay_session("session-1", chunk_size=1, should_cancel=cancel))
    assert len(chunks) <= 1
