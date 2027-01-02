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


def test_reader_rechecks_nested_raw_file_after_initially_missing(tmp_path) -> None:
    paths = _build_archive(tmp_path)
    raw_file = paths.ac_mesh_link_snapshot_dir("hzl10", "session-1") / "raw" / "mesh_link_raw.log"
    raw_file.unlink()

    reader = AcMeshLinkArchiveReader(paths, site_id="hzl10")
    assert reader.source().available is False

    raw_file.write_text("display wlan mesh-link ap\n", encoding="utf-8")

    source = reader.source()
    assert source.available is True
    assert source.raw_snapshot_count == 1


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


def test_product_vehicle_context_uses_same_source_clock_train_and_mapping(tmp_path):
    import hashlib

    from fastapi.testclient import TestClient
    from netconsole.backend.api.main import create_app
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.services.site_manager import SiteManager

    def seed(connection):
        for field in ("identity_entity_id TEXT", "identity_revision INTEGER", "identity_source TEXT",
                      "identity_status TEXT", "matched_ap_mac TEXT", "matched_section TEXT", "identity_reason TEXT"):
            connection.execute(f"ALTER TABLE vehicle_mr_online_links ADD COLUMN {field}")
        connection.execute("UPDATE vehicle_mr_online_links SET identity_entity_id='stable-ap', identity_revision=3,"
                           "identity_status='matched', matched_ap_mac='02:00:00:00:00:01', matched_section='S1/S2',"
                           "identity_source='exact_inventory', rssi=0")
        connection.execute("""INSERT INTO vehicle_mr_online_snapshots VALUES
            (2, 'session-1', 2, '2026-11-20 17:14:43', '2026-11-20 17:14:32', 1, 'OK'),
            (3, 'session-2', 1, '2026-11-20 17:14:43', '2026-11-20 17:14:32', 1, 'OK')""")
        for row_id, changes in [
            (2, "matched_ap_mac='0200-0000-0001',car_end='CT',car_end_label='TC1',rssi=NULL"),
            (3, "identity_status='unresolved',car_end='CT',car_end_label='TC2'"),
            (4, "identity_revision=4"),
            (5, "matched_ap_mac='02:00:00:00:00:02'"),
            (6, "matched_section=NULL"),
            (7, "identity_source='other_mirror'"),
            (8, "matched_section='A/B'"),
            (9, "ac_time='2026-11-20 17:14:44'"),  # Nearby clock does not qualify.
            (10, "snapshot_id=2"),  # Same clock and same session is still another snapshot.
            (11, "snapshot_id=3,session_id='session-2'"),
            (12, "train_id='train-other'"),  # Deliberately same train_no, name, AP and clock.
            (13, "train_id='Train-1'"),  # No identity comparison by case-folded name.
            (14, "identity_reason='contradictory evidence'"),
            *[(row_id, "rssi=-38") for row_id in range(15, 140)],
        ]:
            connection.execute("CREATE TEMP TABLE sample AS SELECT * FROM vehicle_mr_online_links WHERE id=1")
            connection.execute(f"UPDATE sample SET id=?, {changes}", (row_id,))
            connection.execute("INSERT INTO vehicle_mr_online_links SELECT * FROM sample")
            connection.execute("DROP TABLE sample")

    paths = _build_archive(tmp_path, site_id="sim", seed=seed)
    _build_archive(tmp_path, site_id="legacy")
    watched = [AcMeshLinkArchiveReader(paths, site_id=site).database_path for site in ("sim", "legacy")]
    watched.append(paths.ac_mesh_link_snapshot_dir("sim", "session-1") / "raw" / "mesh_link_raw.log")
    before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in watched]
    SiteManager(paths).switch_site("sim")
    with TestClient(create_app(RuntimeMode.TEST, paths=paths)) as client:
        def inspect(link=1, **scope):
            params = {"expected_site_id": "sim", "snapshot_id": 1, "session_id": "session-1"} | scope
            return client.get(f"/api/ac-management/mesh-links/archive/links/{link}/vehicle-ap-context", params=params)

        response = inspect()
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["source_type"] == AC_MESH_LINK_ARCHIVE
        assert (page["site_id"], page["session_id"], page["snapshot_id"]) == ("sim", "session-1", 1)
        assert (page["train_id"], page["section"], page["identity_revision"]) == ("train-1", "S1/S2", 3)
        assert page["ac_time"] == "2026-11-20 17:14:43"
        assert page["truncated"] and len(page["items"]) == 100
        items = {row["link_id"]: row for row in page["items"]}
        assert not {9, 10, 11, 12, 13} & items.keys()
        assert page["section_label_status"] == "archive_labels_disagree"
        assert "section_uid" not in page
        assert items[1] == {
            "link_id": 1, "car_end_label": "TC2", "link_status": "Forwarding", "rssi": 0,
            "scope_status": "same_mapping", "section_label": "S1/S2",
            "section_label_status": "archive_labels_disagree",
        }
        assert items[2]["scope_status"] == "same_mapping"
        assert items[2]["car_end_label"] == "TC1" and items[2]["rssi"] is None
        assert items[3]["car_end_label"] is None
        assert all(items[i]["scope_status"] == "unlocated" for i in (3, 6, 14))
        assert all(items[i]["scope_status"] == "other_mapping" for i in (4, 5, 7, 8))
        # Different AP or mapping revision is not an internal label discrepancy.
        assert items[4]["section_label_status"] == items[5]["section_label_status"] == "archive_label_only"
        # The same AP/revision is still the same evidence key using another verified alias source.
        assert items[7]["section_label_status"] == items[8]["section_label_status"] == "archive_labels_disagree"
        assert items[8]["section_label"] == "A/B"
        assert all(items[i]["section_label"] is None for i in (3, 6, 14))
        assert items[6]["ap_identity_status"] == "archive_match_without_label"
        assert all("ap_identity_status" not in items[i] for i in (1, 3, 8, 14))
        assert all(items[i]["section_label_status"] == "archive_label_missing" for i in (3, 6, 14))
        assert inspect(9).status_code == 422  # Anchor clock contradicts its snapshot.
        assert inspect(6).status_code == 422  # Anchor has no recorded section.
        assert inspect(snapshot_id=2).status_code == inspect(session_id="session-2").status_code == 404
        SiteManager(paths).switch_site("legacy")
        assert inspect().status_code == 409
        assert inspect(expected_site_id="legacy").status_code == 422
    assert [hashlib.sha256(path.read_bytes()).hexdigest() for path in watched] == before


def test_vehicle_label_evidence_scope_is_visible_batch_not_an_engineering_lookup(tmp_path):
    import json
    from contextlib import closing

    from fastapi.testclient import TestClient

    from netconsole.backend.api.main import create_app
    from netconsole.core.database import Database
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.services.site_manager import SiteManager

    def seed(connection, *, variant):
        for field in ("identity_entity_id TEXT", "identity_revision INTEGER", "identity_source TEXT",
                      "identity_status TEXT", "matched_ap_mac TEXT", "matched_section TEXT", "identity_reason TEXT"):
            connection.execute(f"ALTER TABLE vehicle_mr_online_links ADD COLUMN {field}")
        connection.execute(
            """UPDATE vehicle_mr_online_links SET identity_entity_id='stable-ap', identity_revision=3,
                       identity_status='matched', matched_ap_mac='02:00:00:00:00:01',
                       matched_section='同名区间', identity_source='exact_inventory'"""
        )
        for row_id in range(2, 103 if variant == "limited" else 4):
            changes = ""
            if row_id == 102:
                changes = ", matched_section='未显示候选的其他标签'"
            if variant == "same-id-other-site" and row_id == 2:
                changes = ", matched_section='另一局点当时的标签'"
            if row_id == 3 and variant == "limited":
                changes = ", ac_time='2026-11-20 17:14:44', matched_section='相邻时刻不应比较'"
            connection.execute("CREATE TEMP TABLE sample AS SELECT * FROM vehicle_mr_online_links WHERE id=1")
            connection.execute(f"UPDATE sample SET id=?{changes}", (row_id,))
            connection.execute("INSERT INTO vehicle_mr_online_links SELECT * FROM sample")
            connection.execute("DROP TABLE sample")

    paths = _build_archive(tmp_path, site_id="sim", seed=lambda conn: seed(conn, variant="limited"))
    _build_archive(tmp_path, site_id="other", seed=lambda conn: seed(conn, variant="same-id-other-site"))
    engineering_db = Database(paths.site_db_path("sim"))
    engineering_db.path.parent.mkdir(parents=True, exist_ok=True)
    engineering_db.initialize()
    # A plausible exact AP ID, nearby authored time and current stable IDs
    # still do not supply an archived observation-to-assignment reference.
    assignment = {
        "ap_identity_entity_id": "stable-ap",
        "station_uid": "fixture-engineering-station",
        "section_uid": "fixture-engineering-section",
        "section_name": "同名区间",
        "area_type": "section",
        "direction": "up",
        "updated_at": "2026-11-20T17:14:40+00:00",
    }
    with closing(engineering_db.connect()) as conn, conn:
        conn.execute(
            """INSERT INTO rail_infra_node(node_uid, node_type, code, official_name)
               VALUES('fixture-engineering-station','station','synthetic','同名车站')"""
        )
        conn.execute(
            """INSERT INTO rail_infra_ap_assignment(
                   ap_identity_entity_id, station_uid, section_uid, area_type, direction, updated_at
               ) VALUES('stable-ap','fixture-engineering-station','fixture-engineering-section',
                        'section','up','2026-11-20T17:14:40+00:00')"""
        )
        conn.execute(
            """INSERT INTO rail_infra_relation_history(
                   event_id, relation_type, relation_id, action, source_uid, target_uid, after_json, changed_at
               ) VALUES('fixture-audit','ap_engineering_assignment','fixture-relation','create','stable-ap',
                        'fixture-engineering-station',?,'2026-11-20T17:14:40+00:00')""",
            (json.dumps(assignment, ensure_ascii=False),),
        )
    with closing(engineering_db.connect_readonly()) as conn:
        audit_before = tuple(conn.iterdump(filter="rail_infra_relation_history"))
    watched = [
        file
        for site in ("sim", "other")
        for file in (
            AcMeshLinkArchiveReader(paths, site_id=site).database_path,
            paths.ac_mesh_link_snapshot_dir(site, "session-1") / "raw" / "mesh_link_raw.log",
        )
    ]
    before = [file.read_bytes() for file in watched]
    manager = SiteManager(paths)
    manager.switch_site("sim")
    with TestClient(create_app(RuntimeMode.TEST, paths=paths)) as client:
        def inspect(site, row_id=1):
            return client.get(f"/api/ac-management/mesh-links/archive/links/{row_id}/vehicle-ap-context", params={
                "expected_site_id": site, "snapshot_id": 1, "session_id": "session-1",
            })

        page = inspect("sim").json()
        assert "fixture-engineering" not in json.dumps(page)
        assert "fixture-audit" not in json.dumps(page)
        assert page["truncated"] and page["section_label_status"] == "archive_label_only"
        assert not {3, 102} & {row["link_id"] for row in page["items"]}
        assert all(row["section_label"] == "同名区间" for row in page["items"])
        # An anchor beyond the cap is itself still positive evidence for its own label.
        later_anchor = inspect("sim", 102).json()
        assert later_anchor["section"] == "未显示候选的其他标签"
        assert later_anchor["section_label_status"] == "archive_labels_disagree"
        manager.switch_site("other")
        assert inspect("sim").status_code == 409
        other = inspect("other").json()
        assert other["site_id"] == "other" and other["section_label_status"] == "archive_labels_disagree"
        assert [row["section_label"] for row in other["items"]] == ["同名区间", "另一局点当时的标签", "同名区间"]
    assert [file.read_bytes() for file in watched] == before
    with closing(engineering_db.connect_readonly()) as conn:
        assert tuple(conn.iterdump(filter="rail_infra_relation_history")) == audit_before
