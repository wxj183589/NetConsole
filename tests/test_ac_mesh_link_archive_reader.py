from __future__ import annotations

import sqlite3

import pytest

from netconsole.core.paths import PathResolver
from netconsole.services.ac.mesh_link_archive_reader import (
    AC_MESH_LINK_ARCHIVE,
    AcMeshLinkArchiveCancelled,
    AcMeshLinkArchiveReader,
)


def _build_archive(tmp_path, site_id="hzl10", peer_name="MR-1", seed=None):
    paths = PathResolver(data_root=tmp_path)
    db = paths.online_mr_root(site_id) / "parsed" / "vehicle_mr_online.sqlite"
    db.parent.mkdir(parents=True)
    raw = paths.ac_mesh_link_snapshot_dir(site_id, "session-1") / "raw"
    raw.mkdir(parents=True)
    (raw / "mesh_link_raw.log").write_text("display wlan mesh-link ap\n", encoding="utf-8")
    with sqlite3.connect(db) as connection:
        connection.executescript(
            """
            CREATE TABLE vehicle_mr_online_sessions (session_id TEXT PRIMARY KEY, ac_device_id INTEGER, ac_name TEXT);
            CREATE TABLE vehicle_mr_online_snapshots (
                id INTEGER PRIMARY KEY, session_id TEXT, sample_index INTEGER, ac_time TEXT,
                local_time TEXT, link_count INTEGER, parse_status TEXT
            );
            CREATE TABLE vehicle_mr_online_links (
                id INTEGER PRIMARY KEY, session_id TEXT, snapshot_id INTEGER, ac_time TEXT,
                peer_name TEXT, peer_mac TEXT, local_ap_name TEXT, local_mac TEXT, status TEXT,
                rssi INTEGER, rx_packets INTEGER, tx_packets INTEGER, train_id TEXT,
                train_display_name TEXT, train_no TEXT, car_end TEXT, car_end_label TEXT,
                matched_station TEXT, matched_ap_name TEXT, match_method TEXT
            );
            INSERT INTO vehicle_mr_online_sessions VALUES ('session-1', 1, 'AC-1');
            INSERT INTO vehicle_mr_online_snapshots VALUES
                (1, 'session-1', 1, '2026-11-20 17:14:43', '2026-11-20 17:14:32', 1, 'OK');
            INSERT INTO vehicle_mr_online_links VALUES
                (1, 'session-1', 1, '2026-11-20 17:14:43', '{peer_name}', 'aa', 'AP-1', 'bb',
                 'Forwarding', 26, 1, 2, 'train-1', '1车', '1', 'CW', 'TC2', 'HZL10',
                 'AP-1', 'exact');
            """.format(peer_name=peer_name)
        )
        if seed:
            seed(connection)
    return paths


def test_reader_is_strict_read_only_and_separates_source(tmp_path) -> None:
    reader = AcMeshLinkArchiveReader(_build_archive(tmp_path), site_id="hzl10")
    source = reader.source()
    assert source.source_type == AC_MESH_LINK_ARCHIVE
    assert source.available is True
    assert source.read_only is True
    assert source.snapshot_count == 1
    assert source.link_count == 1
    assert source.raw_snapshot_count == 1
    assert source.legacy_mr_raw_mesh_available is False
    page = reader.list_links(snapshot_id=1, page_size=10)
    assert page.total == 1
    assert page.items[0].peer_name == "MR-1"
    assert page.items[0].raw_reference.endswith("session-1/raw/mesh_link_raw.log")
    assert reader.get_link(1).id == 1
    with pytest.raises(sqlite3.OperationalError):
        with reader._connect() as connection:
            connection.execute("CREATE TABLE should_not_exist (id INTEGER)")


def test_reader_checks_cancellation_before_query(tmp_path) -> None:
    reader = AcMeshLinkArchiveReader(_build_archive(tmp_path), site_id="hzl10")
    with pytest.raises(AcMeshLinkArchiveCancelled):
        reader.list_snapshots(cancel=lambda: True)


def test_reader_cache_identity_is_site_and_file_revision_scoped(tmp_path) -> None:
    reader_a = AcMeshLinkArchiveReader(_build_archive(tmp_path, "site-a", "MR-A"), site_id="site-a")
    reader_b = AcMeshLinkArchiveReader(_build_archive(tmp_path, "site-b", "MR-B"), site_id="site-b")

    assert reader_a._cache_identity()[0] == "site-a"
    assert reader_b._cache_identity()[0] == "site-b"
    assert reader_a._cache_identity() != reader_b._cache_identity()
    assert reader_a.list_links(page_size=1).items[0].peer_name == "MR-A"
    assert reader_b.list_links(page_size=1).items[0].peer_name == "MR-B"


def test_reader_does_not_treat_online_mr_as_ac_mesh_without_raw_archive(tmp_path) -> None:
    paths = _build_archive(tmp_path)
    raw_file = paths.ac_mesh_link_snapshot_dir("hzl10", "session-1") / "raw" / "mesh_link_raw.log"
    raw_file.unlink()
    raw_file.parent.rmdir()
    raw_file.parent.parent.rmdir()

    reader = AcMeshLinkArchiveReader(paths, site_id="hzl10")
    source = reader.source()
    assert source.available is False
    assert "Online-MR is not treated as AC Mesh-Link" in source.message
    with pytest.raises(ValueError, match="Online-MR is not treated as AC Mesh-Link"):
        reader.list_links()


def test_reader_caches_totals_and_uses_cursor_without_offset(tmp_path) -> None:
    reader = AcMeshLinkArchiveReader(_build_archive(tmp_path), site_id="hzl10")

    first = reader.list_links(page=1, page_size=1)
    second = reader.list_links(page=2, page_size=1, cursor=first.next_cursor or "")

    assert first.total == 1
    assert first.next_cursor == "1"
    assert second.total == 1
    assert second.items == ()
    assert len(reader._total_cache) == 1


def test_reader_total_cache_is_not_polluted_when_cursor_page_is_first(tmp_path) -> None:
    reader = AcMeshLinkArchiveReader(_build_archive(tmp_path), site_id="hzl10")

    cursor_page = reader.list_links(page=2, page_size=1, cursor="1")
    first_page = reader.list_links(page=1, page_size=1)

    assert cursor_page.total == 1
    assert cursor_page.items == ()
    assert first_page.total == 1
    assert first_page.items[0].id == 1


def test_reader_short_circuits_time_window_outside_archive(tmp_path) -> None:
    reader = AcMeshLinkArchiveReader(_build_archive(tmp_path), site_id="hzl10")

    result = reader.list_links(
        start_time="2027-01-01 00:00:00",
        end_time="2027-01-02 00:00:00",
    )

    assert result.total == 0
    assert result.items == ()


def test_product_record_ap_evidence_is_exact_and_read_only(tmp_path):
    from fastapi.testclient import TestClient
    from netconsole.backend.api.main import create_app
    from netconsole.core.runtime_mode import RuntimeMode

    def seed(connection):
        for field in ("identity_entity_id TEXT", "identity_revision INTEGER", "identity_source TEXT",
                      "identity_status TEXT", "matched_ap_mac TEXT", "matched_section TEXT", "identity_reason TEXT"):
            connection.execute(f"ALTER TABLE vehicle_mr_online_links ADD COLUMN {field}")
        connection.execute("UPDATE vehicle_mr_online_links SET identity_entity_id='stable-ap', identity_revision=3,"
                           "identity_status='matched', matched_ap_mac='02:00:00:00:00:01', matched_section='S1/S2',"
                           "identity_source='exact_inventory'")
        for i, conditions in enumerate((
            "identity_status='ambiguous'", "identity_source=NULL", "identity_revision=NULL", "identity_entity_id=NULL",
            "matched_ap_mac='invalid'", "matched_section=NULL,train_id=NULL,car_end='CT'",
            "identity_reason='contradiction'", "identity_status='unresolved'", "identity_status='invalid'",
        ), start=2):
            connection.execute("CREATE TEMP TABLE sample AS SELECT * FROM vehicle_mr_online_links WHERE id=1")
            connection.execute(f"UPDATE sample SET id=?, {conditions}", (i,))
            connection.execute("INSERT INTO vehicle_mr_online_links SELECT * FROM sample")
            connection.execute("DROP TABLE sample")

    paths = _build_archive(tmp_path, site_id="sim", seed=seed)
    legacy_paths = _build_archive(tmp_path, site_id="other")
    from netconsole.services.site_manager import SiteManager
    site = "sim"
    SiteManager(paths).switch_site(site)
    app = create_app(RuntimeMode.TEST, paths=paths)
    def digest():
        import hashlib
        return [hashlib.sha256(AcMeshLinkArchiveReader(p, site_id=s).database_path.read_bytes()).digest()
                for p, s in ((paths, "sim"), (legacy_paths, "other"))]
    before = digest()
    root = "/api/ac-management/mesh-links/archive/links"
    with TestClient(app) as client:
        def inspect(row=1, **scope):
            params = {"expected_site_id": site, "snapshot_id": 1, "session_id": "session-1"} | scope
            return client.get(f"{root}/{row}/ap-evidence", params=params)
        page = client.get(root, params={"snapshot_id": 1}).json()
        assert page["site_id"] == site and len({r["ac_time"] for r in page["items"]}) == 1
        assert inspect().json() == {
            "site_id": "sim", "link_id": 1, "session_id": "session-1", "snapshot_id": 1,
            "train_id": "train-1", "car_end_label": "TC2", "ac_time": "2026-11-20 17:14:43",
            "entity_id": "stable-ap", "section": "S1/S2", "resolution": "matched",
            "identity_source": "exact_inventory", "identity_revision": 3,
        }
        for i in (2, 3, 4, 5, 6, 8, 9, 10):
            data = inspect(i).json()
            assert data["resolution"] in {"ambiguous", "incomplete", "unresolved", "invalid"}
            assert data["entity_id"] is data["section"] is None
        partial = inspect(7).json()
        assert partial["resolution"] == "matched" and partial["entity_id"] == "stable-ap"
        assert partial["train_id"] is partial["car_end_label"] is partial["section"] is None
        assert inspect(snapshot_id=3).status_code == inspect(session_id="wrong").status_code == 404
        site = "other"
        SiteManager(paths).switch_site(site)
        assert inspect(expected_site_id="sim").status_code == 409
        assert inspect().json()["resolution"] == "not_recorded"
        assert inspect().json()["entity_id"] is None
    assert digest() == before
