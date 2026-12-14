from __future__ import annotations

import sqlite3
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.services.rail_transit.legacy_mesh_v1_application_service import (
    LegacyMeshV1ApplicationService,
)


def _create_v1_database(path: Path, session_id: str = "same-session") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO schema_meta VALUES ('schema_version', '1');
            CREATE TABLE samples (id INTEGER PRIMARY KEY);
            CREATE TABLE mesh_sessions (
                session_id TEXT PRIMARY KEY, radio INTEGER,
                peer_mac_normalized TEXT, peer_mac_raw TEXT, establish_time TEXT,
                first_sample_time TEXT, last_sample_time TEXT, sample_count INTEGER,
                active_sample_count INTEGER, standby_sample_count INTEGER
            );
            CREATE TABLE mesh_links (
                id INTEGER PRIMARY KEY, session_id TEXT, sample_time TEXT, metrics_json TEXT
            );
            CREATE TABLE mesh_events (
                id INTEGER PRIMARY KEY, event_type TEXT, event_time TEXT
            );
            """
        )
        connection.execute(
            "INSERT INTO mesh_sessions VALUES (?, 1, 'peer', 'peer', '', ?, ?, 1, 1, 0)",
            (session_id, "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )


def test_catalog_discovers_current_and_historical_site_layouts(tmp_path: Path) -> None:
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    _create_v1_database(
        paths.site_mesh_root("site-a") / "train-current" / "mesh.sqlite"
    )
    _create_v1_database(
        paths.get_site_root("site-a") / "rail_transit" / "mesh" / "train-legacy" / "mesh.sqlite"
    )

    summary = LegacyMeshV1ApplicationService(paths).summary("site-a")

    assert summary.available is True
    assert summary.database_count == 2
    assert summary.readable_database_count == 2
    assert summary.session_count == 2


def test_missing_requested_site_never_falls_back_to_active_site(tmp_path: Path) -> None:
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    _create_v1_database(
        paths.get_site_root("active-site")
        / "rail_transit"
        / "mesh"
        / "train"
        / "mesh.sqlite"
    )

    summary = LegacyMeshV1ApplicationService(paths).summary("missing-site")

    assert summary.available is False
    assert summary.database_count == 0
    assert summary.session_count == 0


def test_source_reference_is_isolated_between_sites(tmp_path: Path) -> None:
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    for site_id in ("site-a", "site-b"):
        _create_v1_database(
            paths.get_site_root(site_id)
            / "rail_transit"
            / "mesh"
            / "train"
            / "mesh.sqlite"
        )
    service = LegacyMeshV1ApplicationService(paths)

    sessions_a = service.list_sessions("site-a").items
    sessions_b = service.list_sessions("site-b").items

    assert len(sessions_a) == len(sessions_b) == 1
    assert sessions_a[0].raw_session_id == sessions_b[0].raw_session_id
    assert sessions_a[0].source_id != sessions_b[0].source_id
    assert sessions_a[0].session_ref != sessions_b[0].session_ref
