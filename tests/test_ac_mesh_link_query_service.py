from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.support.ac_mesh_link_web_fixture import build_ac_mesh_link_fixture
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.ap_identity_index import ApIdentityMatch
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.ac.mesh_link_query_service import AcMeshLinkQueryService, _first_nonempty_text


def _fingerprint(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def test_mesh_link_topology_fallback_only_treats_empty_text_as_missing() -> None:
    cases = (
        ("A站", "B站", "A站"),
        (None, "B站", "B站"),
        ("", "B站", "B站"),
        ("   \t\n", "B站", "B站"),
        (None, "", ""),
        (0, 100, "0"),
        (False, "fallback", "False"),
    )
    for primary, fallback, expected in cases:
        assert _first_nonempty_text(primary, fallback) == expected


def test_mesh_link_topology_fields_fallback_independently_without_changing_identity(
    monkeypatch,
    tmp_path: Path,
) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)

    def resolve_peer_mac(_self, _mac, **_kwargs) -> ApIdentityMatch:
        return ApIdentityMatch(
            status="matched",
            matched_entity_id="ap-online",
            effective_ap_name="AP-Online",
            effective_ap_mac="0000-0000-0001",
            station="   ",
            section="Identity 区间",
            mileage=None,  # type: ignore[arg-type]
            direction="Identity 上行",
            match_rule="actual_bbssid_exact",
            matched_alias_type="bbssid",
            radio_id=1,
        )

    monkeypatch.setattr(ApIdentityQueryService, "resolve_peer_mac", resolve_peer_mac)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 0, 10))

    item = next(item for item in service.list_current_links("demo").items if item.mr_name == "列车01-MR-CT")

    assert item.station == "车站A"
    assert item.section == "Identity 区间"
    assert item.mileage == "YDK1+100"
    assert item.line_side == "Identity 上行"
    assert item.peer_ap_id == "ap-online"
    assert item.peer_ap_mac == "0000-0000-0001"
    assert item.peer_ap_name == "AP-Online"
    assert item.match_method == "actual_bbssid_exact"


def test_mesh_link_identity_alias_to_physical_ap_mac_regression(tmp_path: Path) -> None:
    _paths, devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    identity_query = ApIdentityQueryService(Database(devices_db))

    first = identity_query.resolve_peer_mac("0000-0001-0001")
    second = identity_query.resolve_peer_mac("0000-0003-0001")

    assert (first.matched, first.effective_ap_mac, first.match_rule) == (
        True,
        "0000-0000-0001",
        "actual_bbssid_exact",
    )
    assert (second.matched, second.effective_ap_mac, second.match_rule) == (
        True,
        "0000-0000-0003",
        "actual_bbssid_exact",
    )


def test_current_links_use_snapshot_mac_projection_before_full_ap_index(tmp_path: Path, monkeypatch) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 0, 10))

    monkeypatch.setattr(
        service,
        "_ap_indexes",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("current links should use the snapshot MAC projection")
        ),
    )

    page = service.list_current_links("demo")

    assert page.total == 3
    assert next(item for item in page.items if item.mr_name == "列车01-MR-CT").peer_ap_name == "AP-Online"


def test_mesh_link_query_reads_latest_snapshot_and_enriches_exact_matches(tmp_path: Path) -> None:
    paths, devices_db, mesh_db = build_ac_mesh_link_fixture(tmp_path)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 0, 10))
    before = (_fingerprint(devices_db), _fingerprint(mesh_db))

    summary = service.get_summary("demo")
    links = service.list_current_links("demo")
    mrs = service.list_mrs("demo")
    mr_detail = service.get_mr_link_detail("demo", "mr-01-ct")
    raw_tail = service.get_raw_tail("demo")

    assert summary.registered_mrs == 3
    assert summary.active_links == 2
    assert summary.unmatched_links == 2
    assert summary.offline_ap_links == 0
    assert summary.data_status == "fresh"
    by_mr = {item.mr_name: item for item in links.items}
    assert by_mr["列车01-MR-CT"].peer_ap_name == "AP-Online"
    assert by_mr["列车01-MR-CT"].peer_radio == "Mesh Radio 1"
    assert by_mr["列车01-MR-CT"].match_method == "actual_bbssid_exact"
    assert service.current_links_for_fit_ap("demo", controller_id="ac-1", ap_id="ap-online") == [by_mr["列车01-MR-CT"]]
    assert service.current_links_for_fit_ap("demo", controller_id="ac-1", ap_id="ap-offline") == []
    assert service.current_links_for_fit_ap("demo", controller_id="ac-2", ap_id="ap-online") == []
    assert by_mr["列车01-MR-CT"].ap_rx_power == "-10 dBm"
    assert by_mr["列车01-MR-CT"].switch_rx_power == "-40 dBm"
    assert by_mr["列车02-MR-CT"].peer_ap_name == "AP-Offline"
    assert by_mr["列车02-MR-CT"].peer_ap_id == ""
    assert by_mr["列车02-MR-CT"].peer_ap_mac == ""
    assert by_mr["列车02-MR-CT"].station == ""
    assert by_mr["列车02-MR-CT"].match_method == "unmatched"
    assert by_mr["列车99-MR-CT"].match_method == "unmatched"
    assert by_mr["列车99-MR-CT"].peer_ap_name == "AP-Unknown"
    assert by_mr["列车99-MR-CT"].ap_rx_power == ""
    assert by_mr["列车99-MR-CT"].switch_rx_power == ""
    by_device = {item.mr_device_id: item for item in mrs.items if item.mr_device_id}
    assert by_device["mr-01-ct"].online_status == "online"
    assert by_device["mr-01-ct"].ap_rx_power == "-10 dBm"
    assert by_device["mr-01-ct"].switch_rx_power == "-40 dBm"
    assert by_device["mr-02-ct"].online_status == "offline"
    assert by_device["mr-03-ct"].online_status == "offline"
    assert {"link_status", "channel", "bandwidth", "ap_online_status", "optical_status"}.isdisjoint(
        by_mr["列车01-MR-CT"].model_dump()
    )
    assert {"link_status", "ap_online_status", "optical_status"}.isdisjoint(
        by_device["mr-01-ct"].model_dump()
    )
    assert mr_detail is not None
    assert mr_detail.recent_events[0].ap_name == "AP-Online"
    assert raw_tail.available is False
    assert "仅持久化结构化快照" in raw_tail.message
    assert "client" not in str(summary.model_dump()).casefold()
    assert "client" not in str(links.model_dump()).casefold()
    assert (_fingerprint(devices_db), _fingerprint(mesh_db)) == before


def test_latest_snapshots_by_controller_does_not_drop_controller_after_global_page(tmp_path: Path) -> None:
    paths, devices_db, mesh_db = build_ac_mesh_link_fixture(tmp_path)
    now = "2026-07-14 12:00:00"
    with Database(devices_db).connect() as conn:
        conn.execute(
            """
            INSERT INTO devices (
                device_uuid, name, system_name, device_vendor, device_type,
                primary_address, created_at, updated_at
            ) VALUES ('ac-2', '测试 AC 2', 'AC-TEST-2', 'H3C', 'AC', ?, ?, ?)
            """,
            ("10.0.0.2", now, now),
        )
        ac2_id = int(conn.execute("SELECT id FROM devices WHERE device_uuid = 'ac-2'").fetchone()[0])
        conn.commit()
    with Database(mesh_db).connect() as conn:
        conn.execute(
            """
            INSERT INTO vehicle_mr_online_sessions (
                session_id, ac_device_id, ac_name, started_at, status, created_at, updated_at
            ) VALUES (
                'mesh-session-2',
                ?,
                '测试 AC 2', ?, '运行中', ?, ?
            )
            """,
            (ac2_id, now, now, now),
        )
        for index in range(101):
            collected_at = f"2026-07-14 13:{index // 60:02d}:{index % 60:02d}"
            conn.execute(
                """
                INSERT INTO vehicle_mr_online_snapshots (
                    session_id, sample_index, ac_time, local_time, link_count, parse_status, created_at
                ) VALUES ('mesh-session-1', ?, ?, ?, 0, 'ok', ?)
                """,
                (index + 2, collected_at, collected_at, collected_at),
            )
        conn.execute(
            """
            INSERT INTO vehicle_mr_online_snapshots (
                session_id, sample_index, ac_time, local_time, link_count, parse_status, created_at
            ) VALUES ('mesh-session-2', 1, ?, ?, 0, 'ok', ?)
            """,
            ("2026-07-14 11:00:00", "2026-07-14 11:00:00", "2026-07-14 11:00:00"),
        )
        conn.commit()

    snapshots = AcMeshLinkQueryService(paths).list_latest_snapshots_by_controller("demo")

    assert {item.controller_id for item in snapshots} == {"ac-1", "ac-2"}
    assert next(item for item in snapshots if item.controller_id == "ac-2").received_at == "2026-07-14 11:00:00"


def test_latest_snapshot_uses_created_at_when_local_time_is_missing(tmp_path: Path) -> None:
    paths, _devices_db, mesh_db = build_ac_mesh_link_fixture(tmp_path)
    with Database(mesh_db).connect() as conn:
        conn.execute(
            """
            INSERT INTO vehicle_mr_online_snapshots (
                session_id, sample_index, ac_time, local_time, link_count, parse_status, created_at
            ) VALUES ('mesh-session-1', 2, ?, NULL, 0, 'ok', ?)
            """,
            ("2026-07-14 13:00:00", "2026-07-14 13:00:01"),
        )
        conn.commit()

    service = AcMeshLinkQueryService(paths)

    assert service._latest_snapshot("demo").id != 1
    assert service.list_recent_snapshots("demo").items[0].id != 1


def test_mr_identity_projection_does_not_materialize_current_links(tmp_path: Path, monkeypatch) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 0, 10))

    def fail_if_links_are_loaded(*_args, **_kwargs):
        raise AssertionError("identity-only projection must not load MESH links")

    monkeypatch.setattr(service, "_link_rows", fail_if_links_are_loaded)

    result = service.list_mr_identity_projection("demo", ("mr-01-ct", "mr-03-ct"))

    assert set(result) == {"mr-01-ct", "mr-03-ct"}
    assert result["mr-01-ct"].mr_device_id == "mr-01-ct"
    assert result["mr-01-ct"].data_status == "fresh"
    assert result["mr-01-ct"].identity_status == "unresolved"


def test_mesh_link_query_marks_old_snapshot_and_mr_state_as_stale(tmp_path: Path) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 10, 0))

    summary = service.get_summary("demo")
    mrs = service.list_mrs("demo")

    assert summary.data_status == "stale"
    assert summary.active_links == 0
    assert summary.stale_mrs == len(mrs.items)
    assert {item.online_status for item in mrs.items} == {"stale"}


def test_snapshot_freshness_accounts_for_delayed_device_data(tmp_path: Path) -> None:
    paths, _, _ = build_ac_mesh_link_fixture(tmp_path)
    service = AcMeshLinkQueryService(paths, now_provider=lambda: datetime(2026, 7, 14, 12, 10))
    snapshot = service._snapshot_dto("demo", {
        "id": 1, "session_id": "s1", "local_time": "2026-07-14 12:10:00",
        "ac_time": "2026-07-14 12:00:00", "parse_status": "OK",
    }, [])

    assert snapshot.device_time == "2026-07-14 12:00:00"
    assert snapshot.received_at == "2026-07-14 12:10:00"
    assert snapshot.age_seconds == 600
    assert snapshot.data_status == "stale"


def test_mesh_link_query_returns_empty_read_only_result_without_snapshot(tmp_path: Path) -> None:
    paths = PathResolver(tmp_path)
    paths.ensure_site_dirs("demo")
    service = AcMeshLinkQueryService(paths)

    summary = service.get_summary("demo")

    assert summary.link_total == 0
    assert summary.unknown_mrs == 0
    assert "暂无 AC Mesh-Link 快照" in summary.message


@pytest.mark.parametrize("delay,status", [(30, "fresh"), (120, "recent"), (301, "stale")])
def test_device_delay_preserves_existing_freshness_boundaries(tmp_path: Path, delay: int, status: str) -> None:
    now = datetime(2026, 7, 14, 12, 10)
    service = AcMeshLinkQueryService(PathResolver(tmp_path), now_provider=lambda: now)
    device_time = (now - timedelta(seconds=delay)).isoformat(sep=" ")
    snapshot = service._snapshot_dto("demo", {
        "id": 1, "session_id": "missing-controller", "local_time": now.isoformat(sep=" "),
        "ac_time": device_time, "parse_status": "OK",
    }, [])
    assert snapshot.device_time == device_time
    assert snapshot.received_at == now.isoformat(sep=" ")
    assert snapshot.age_seconds == delay
    assert snapshot.data_status == status
