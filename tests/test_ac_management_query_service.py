from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import pytest

from tests.support.ac_management_web_fixture import (
    build_ac_management_fixture,
    sync_ac_management_optical_current,
)
from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.models.api.ac_management import AcApDTO, AcLldpDTO, AcOpticalDTO
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.ac.query_service import AcManagementQueryService, _row_value
from netconsole.services.config_lifecycle_service import extract_h3c_configuration_body


def _fingerprint(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def test_summary_reads_rebuilt_device_engineering(tmp_path: Path) -> None:
    paths, source, _ = build_ac_management_fixture(tmp_path)
    with Database(source).connect() as conn:
        assert "station" not in {row[1] for row in conn.execute("PRAGMA table_info(devices)")}

    summary = AcManagementQueryService(paths).get_summary("demo")
    assert summary.ap_total == 3
    assert [ac.management_ip for ac in summary.acs] == ["10.0.0.1"]


def test_current_site_id_honors_read_only_snapshot_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, _, _ = build_ac_management_fixture(tmp_path)
    selected = paths.sites_dir / "snapshot-site"
    selected.mkdir()
    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    monkeypatch.setenv("NETCONSOLE_SITE_DATA_MODE", "read_only")
    monkeypatch.setenv("NETCONSOLE_ACTIVE_SITE_ID", "snapshot-site")

    assert AcManagementQueryService(paths).current_site_id() == "snapshot-site"


def test_row_value_supports_sqlite_rows_dicts_and_missing_fields(tmp_path: Path) -> None:
    connection = Database(tmp_path / "row-value.db").connect()
    row = connection.execute("SELECT 'H3C' AS device_vendor").fetchone()
    assert row is not None

    assert _row_value(row, "device_vendor") == "H3C"
    assert _row_value(row, "device_type") is None
    assert _row_value({"device_type": "AC"}, "device_type") == "AC"
    assert _row_value({}, "device_vendor", "unknown") == "unknown"
    connection.close()


def test_controller_directory_does_not_read_ap_detail_tables(tmp_path, monkeypatch):
    paths, _, _ = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    statements = []
    connect = service._connect

    def traced(path):
        connection = connect(path)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(service, "_connect", traced)
    rows = service.list_controllers("demo")
    assert [(row.name, row.management_ip) for row in rows] == [("测试 AC", "10.0.0.1")]
    assert rows[0].id and rows[0].updated_at
    assert rows[0].group_id is None
    database = Database(paths.site_db_path("demo"))
    groups = DeviceGroupRepository(database, "demo")
    group = groups.create("车站 / AC")
    devices = DeviceRepository(database)
    device = devices.get_by_uuid(rows[0].id)
    device.group_id = group.id
    devices.update(device)
    controller = service.list_controllers("demo")[0]
    assert (controller.group_id, controller.group_name) == (group.id, "车站 / AC")
    assert all("ac_fit_ap_" not in sql.lower() for sql in statements)
    assert service.list_controllers("empty-site") == []


def test_ac_query_service_reads_summary_filters_and_details_without_writes(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    before = _fingerprint(db_path)

    summary = service.get_summary("demo")
    online = service.list_aps("demo", status="online")
    offline = service.list_aps("demo", status="offline")
    unauthenticated = service.list_aps("demo", status="unauthenticated")
    section = service.list_aps("demo", section="A-B")
    detail = service.get_ap_detail("demo", "ap-offline")
    page_details = service.list_ap_details_for_macs(
        "demo",
        ["0000-0000-0001"],
    )

    assert summary.ap_total == 3
    assert summary.online_aps == 2
    assert summary.offline_aps == 1
    assert summary.unauthenticated_aps == 1
    assert summary.acs[0].web_url == "https://10.0.0.1:443"
    assert online.total == 1
    assert offline.total == 1
    assert unauthenticated.total == 1
    assert online.filter_options.stations == ["车站A", "车站B"]
    assert online.filter_options.sections == ["A-B 区间", "B-C 区间"]
    assert online.filter_options.models == ["WA-Test"]
    assert online.filter_options.switches == ["接入交换机"]
    assert unauthenticated.items[0].station == "车站A"
    assert unauthenticated.items[0].station_source == "resource"
    assert section.items[0].id == "ap-online"
    assert detail is not None
    assert [item.ap.id for item in page_details] == ["ap-online"]
    assert page_details[0].radios == []
    assert [radio.radio_id for radio in detail.radios] == [1, 2]
    assert all(radio.radio_id != 3 for radio in detail.radios)
    assert [radio.clients for radio in detail.radios] == [3, 1]
    assert detail.ap.station == "车站B"
    assert detail.ap.station_source == "resource"
    assert "serial" not in str(detail.model_dump()).casefold()
    assert "SECRET-SN" not in str(detail.model_dump())
    assert _fingerprint(db_path) == before


def test_ac_fit_ap_multi_filters_preserve_page_and_export_scope(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    before = _fingerprint(db_path)
    online_ids = {item.id for item in service.list_aps("demo", status="online").items}
    offline_ids = {item.id for item in service.list_aps("demo", status="offline").items}
    combined = service.list_aps(
        "demo", statuses=["online", "offline"], page=1, page_size=1,
    )
    assert combined.total == len(online_ids | offline_ids)
    all_pages = [
        item.id
        for page in range(1, combined.total + 1)
        for item in service.list_aps(
            "demo", statuses=["online", "offline"], page=page, page_size=1,
        ).items
    ]
    assert set(all_pages) == online_ids | offline_ids
    assert len(all_pages) == len(set(all_pages))
    assert combined.filter_options.stations == ["车站A", "车站B"]
    exported = service.list_ap_details_for_export(
        "demo", ac_id="ac-1", filters={"statuses": ["online", "offline"]},
    )
    assert {item.ap.id for item in exported} == set(all_pages)

    station_exact = service.list_aps("demo", stations=["车站A"])
    assert station_exact.total > 0
    assert all(item.station == "车站A" for item in station_exact.items)
    assert service.list_aps("demo", stations=["车站"]).total == 0
    assert service.list_aps("demo", status="offline").total == len(offline_ids)
    with pytest.raises(ValueError, match="100"):
        service.list_aps("demo", stations=["车站A"] * 101)
    assert _fingerprint(db_path) == before


def test_ac_query_does_not_expose_retained_failed_fit_ap_optical_values(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            """
            UPDATE ac_fit_ap_optical
            SET status = 'failed', rx_power = '-8.17', tx_power = '-5.69',
                error_message = 'WinError 10054'
            WHERE ap_uuid = 'ap-online'
            """
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    optical = AcManagementQueryService(paths).get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.rx_power == ""
    assert optical.tx_power == ""
    assert optical.ap_rx_status == "unknown"
    # The switch-side sample may still be current; AP-side status and values
    # must nevertheless remain unknown/empty after the failed AP collection.
    assert optical.data_freshness == "fresh"
    assert optical.error_summary == "WinError 10054"
    assert optical.ap_optical.collection_status == "failed"
    assert optical.ap_optical.error == "WinError 10054"
    assert optical.ap_optical.rx_power == ""
    assert optical.ap_optical.collected_at == ""
    assert optical.ap_optical.last_known_rx_power == "-10"
    assert optical.ap_optical.last_known_collected_at
    assert optical.ap_optical.last_known_status == "normal"
    assert optical.switch_optical.freshness == "fresh"
    assert optical.switch_optical.error == ""


def test_ac_query_service_never_exposes_unknown_snapshot_as_current_unauthenticated(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    repository = AcRepository(Database(paths.site_db_path("demo")))
    repository.replace_fit_ap_unauthenticated(
        "ac-1",
        {"connected_auto_aps": 2, "snapshot_status": "UNKNOWN"},
        [{"ap_name": "AP-Unauth", "inferred_ap_mac": "0000-0000-0003"}],
    )
    service = AcManagementQueryService(paths)

    summary = service.get_summary("demo")
    unauthenticated = service.list_aps("demo", status="unauthenticated")

    assert summary.unauthenticated_aps == 0
    assert summary.unauthenticated_status == "UNKNOWN"
    assert summary.online_aps == 2
    assert summary.offline_aps == 1
    assert unauthenticated.total == 0


def test_fit_ap_optical_filter_uses_current_ap_rx_not_raw_alarm_level(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    items = [
        AcApDTO(
            id="ap-low",
            ac_id="ac-1",
            name="AP-low",
            optical_status="minor",
            optical_data_freshness="fresh",
            optical_rx_power="-14.00",
        ),
        AcApDTO(
            id="ap-boundary",
            ac_id="ac-1",
            name="AP-boundary",
            optical_status="critical",
            optical_data_freshness="fresh",
            optical_rx_power="-13.99",
        ),
        AcApDTO(
            id="ap-normal",
            ac_id="ac-1",
            name="AP-normal",
            optical_status="warning",
            optical_data_freshness="fresh",
            optical_rx_power="-13.89",
        ),
        AcApDTO(
            id="ap-stale",
            ac_id="ac-1",
            name="AP-stale",
            optical_status="abnormal",
            optical_data_freshness="stale",
            optical_rx_power="-20.00",
        ),
        AcApDTO(
            id="ap-no-module",
            ac_id="ac-1",
            name="AP-no-module",
            optical_status="no_module",
            optical_data_freshness="fresh",
            optical_rx_power="-20.00",
        ),
    ]

    abnormal = service._filter_ap_items(items, optical_statuses={"abnormal"})
    normal = service._filter_ap_items(items, optical_statuses={"normal"})
    no_data = service._filter_ap_items(items, optical_statuses={"no_data"})

    assert [item.id for item in abnormal] == ["ap-low"]
    assert [item.id for item in normal] == ["ap-boundary", "ap-normal"]
    assert [item.id for item in no_data] == ["ap-no-module", "ap-stale"]


def test_ac_query_service_excludes_nonparticipating_ac_from_selector_and_ap_page(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    database = Database(db_path)
    excluded = DeviceRepository(database).create(
        Device(
            name="暂不参与 AC",
            primary_address="10.0.0.9",
            device_type="AC",
            work_scope_status="excluded",
        )
    )
    ac_repository = AcRepository(database)
    ac_repository.upsert_ac_ap_summary(
        {"ac_device_uuid": str(excluded.device_uuid), "total_aps": 1}
    )
    ac_repository.upsert_fit_ap_resource(
        str(excluded.device_uuid),
        {"ap_name": "暂不参与 AP", "ap_ip": "10.0.9.1", "ap_mac": "0000-0000-0001"},
    )

    service = AcManagementQueryService(paths)
    summary = service.get_summary("demo")
    page = service.list_aps("demo", page_size=20)
    details = service.list_ap_details_for_macs("demo", ["0000-0000-0001"])

    assert [item.name for item in summary.acs] == ["测试 AC"]
    assert all(item.name != "暂不参与 AP" for item in page.items)
    assert all(item.ap.name != "暂不参与 AP" for item in details)


def test_fit_ap_list_loads_detail_projection_for_current_page_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    AcRepository(Database(db_path)).upsert_fit_ap_detail(
        {
            "ap_uuid": "ap-online",
            "ac_device_uuid": "ac-1",
            "ap_name": "AP-Online",
            "software_version": "V7.1",
        }
    )
    requested_keys: list[list[tuple[str, str]]] = []
    original = AcRepository.list_fit_ap_details_for_keys

    def tracked(self: AcRepository, keys):
        requested_keys.append(list(keys))
        return original(self, keys)

    monkeypatch.setattr(AcRepository, "list_fit_ap_details_for_keys", tracked)

    service = AcManagementQueryService(paths)
    params = dict(page=1, page_size=1, status="online", sort_by="name")
    page = service.list_aps("demo", **params)
    assert service.list_aps("demo", **params) == page

    assert len(page.items) == 1
    assert requested_keys == [[(page.items[0].ac_id, page.items[0].id)]]
    assert page.items[0].detail_available is True
    assert page.items[0].software_version == "V7.1"


def test_fit_ap_detail_reads_batch_radio_rows_for_page_and_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    calls: list[list[tuple[str, str]]] = []
    original = AcRepository.list_fit_ap_radio_details_for_keys

    def tracked(self: AcRepository, keys: list[tuple[str, str]]):
        calls.append(list(keys))
        return original(self, keys)

    monkeypatch.setattr(AcRepository, "list_fit_ap_radio_details_for_keys", tracked)
    service = AcManagementQueryService(paths)

    page = service.list_ap_details_for_macs(
        "demo", ["0000-0000-0001", "0000-0000-0002"]
    )
    exported = service.list_ap_details_for_export(
        "demo", ac_id="ac-1", filters={"statuses": ["online", "offline"]}
    )

    assert {item.ap.id for item in page} == {"ap-online", "ap-offline"}
    assert {item.ap.id for item in exported} >= {"ap-online", "ap-offline"}
    assert len(calls) == 2
    assert set(calls[0]) == {("ac-1", "ap-online"), ("ac-1", "ap-offline")}


def test_fit_ap_batch_read_connection_count_does_not_scale_with_ap_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    calls = 0
    original = AcManagementQueryService._connect

    def tracked(path: Path):
        nonlocal calls
        calls += 1
        return original(path)

    monkeypatch.setattr(AcManagementQueryService, "_connect", staticmethod(tracked))
    service = AcManagementQueryService(paths)
    service.list_ap_details_for_macs(
        "demo", ["0000-0000-0001", "0000-0000-0002", "0000-0000-0003"]
    )

    assert calls <= 8


def test_ac_query_service_coalesces_unmatched_unauthenticated_duplicate_by_serial(
    tmp_path: Path,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            """
            INSERT INTO ac_fit_ap_unauthenticated (
                ac_device_uuid, ap_name, apid, state, state_display, model,
                serial_number, collected_at, updated_at
            ) VALUES (
                'ac-1', 'AP-Online', '1', 'R/M', '运行(主)', 'WA-Test',
                'SECRET-SN-1', '2026-07-29T00:42:15+08:00',
                '2026-07-29T00:42:15+08:00'
            )
            """
        )
        conn.commit()

    page = AcManagementQueryService(paths).list_aps(
        "demo",
        ac_id="ac-1",
        query="AP-Online",
        page_size=20,
    )

    assert page.total == 1
    assert page.items[0].id == "ap-online"
    assert page.items[0].mac == "0000-0000-0001"


def test_ac_query_service_filters_any_radio_before_pagination(tmp_path: Path) -> None:
    paths, db_path, _ = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_fit_ap_resources SET rid3_status = 'Down' WHERE ap_uuid = 'ap-offline'")
        conn.commit()

    service = AcManagementQueryService(paths)
    page = service.list_aps("demo", radio_status="down", page_size=1)
    assert page.total == 1
    assert [item.id for item in page.items] == ["ap-offline"]
    export = service.list_ap_details_for_export("demo", ac_id="ac-1", filters={"radio_status": "down"})
    assert [item.ap.id for item in export] == ["ap-offline"]


def test_ac_query_service_searches_actual_radio_mac_via_identity_index(
    tmp_path: Path,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    database = Database(db_path)
    ApIdentityQueryService(database).rebuild_index("test_fixture_ready")

    service = AcManagementQueryService(paths)
    page = service.list_aps(
        "demo",
        query="00:00:00:01:00:01",
    )

    assert page.total == 1
    assert page.items[0].id == "ap-online"
    assert page.items[0].name == "AP-Online"
    same_name_other_controller = page.items[0].model_copy(update={"id": "other", "ac_id": "ac-2", "mac": "0000-0000-00ff"})
    matches = service._apply_identity_query("demo", [page.items[0], same_name_other_controller], "00:00:00:01:00:01")
    assert [item.id for item in matches] == ["ap-online"]


def test_ac_query_service_suggests_station_from_unique_lldp_switch_without_writes(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    database = Database(db_path)
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO rail_device_engineering(device_uuid, station_name, updated_at) "
            "VALUES ('switch-1', '车辆段A', '2026-07-14T12:00:00')"
        )
        conn.execute(
            "UPDATE ac_fit_ap_resources SET site = NULL, lldp_neighbor_name = 'SW-TEST' WHERE ap_uuid = 'ap-unauth'"
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = _fingerprint(db_path)

    detail = AcManagementQueryService(paths).get_ap_detail("demo", "ap-unauth")

    assert detail is not None
    assert detail.ap.station == "车辆段A"
    assert detail.ap.station_source == "lldp_switch_suggestion"
    assert detail.lldp.switch_device_uuid == "switch-1"
    assert _fingerprint(db_path) == before


def test_ac_query_service_does_not_suggest_station_when_switch_station_is_empty(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_fit_ap_resources SET site = NULL WHERE ap_uuid = 'ap-unauth'")
        conn.commit()

    detail = AcManagementQueryService(paths).get_ap_detail("demo", "ap-unauth")

    assert detail is not None
    assert detail.ap.station == ""
    assert detail.ap.station_source == "empty"


def test_ac_query_service_does_not_guess_station_for_ambiguous_switch_name(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "INSERT INTO rail_device_engineering(device_uuid, station_name, updated_at) "
            "VALUES ('switch-1', '车辆段A', '2026-07-14T12:00:00')"
        )
        conn.execute("UPDATE ac_fit_ap_resources SET site = NULL WHERE ap_uuid = 'ap-unauth'")
        conn.execute(
            """
            INSERT INTO devices (
                device_uuid, name, system_name, device_vendor, device_type,
                primary_address, created_at, updated_at
            ) VALUES (
                'switch-2', '接入交换机', 'SW-OTHER', 'H3C', 'SW',
                '10.0.0.3', '2026-07-14T12:00:00', '2026-07-14T12:00:00'
            )
            """
        )
        conn.commit()

    detail = AcManagementQueryService(paths).get_ap_detail("demo", "ap-unauth")

    assert detail is not None
    assert detail.ap.station == ""
    assert detail.ap.station_source == "empty"
    assert detail.lldp.switch_device_uuid == ""


def test_ac_query_service_returns_allowlisted_radio_history_without_raw_paths(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    repository = AcRepository(Database(paths.site_db_path("demo")))
    ap = repository.get_fit_ap_resource_by_uuid("ac-1", "ap-online")
    assert ap is not None
    repository.upsert_fit_ap_resource("ac-1", ap)
    changed = dict(ap)
    changed["rid1_clients"] = int(changed.get("rid1_clients") or 0) + 1
    changed["rid2_clients"] = int(changed.get("rid2_clients") or 0) + 1
    changed["collected_at"] = "2026-08-01T00:01:00+00:00"
    repository.upsert_fit_ap_resource("ac-1", changed)
    service = AcManagementQueryService(paths)

    history = service.get_ap_history("demo", "ap-online", "radio")

    assert history is not None
    assert history.total == 2
    assert {int(row["rid"]): int(row["clients"] or 0) for row in history.items} == {1: 4, 2: 2}
    assert all("ap_name" in row and "status" in row and "usage" in row for row in history.items)
    assert all("raw_log_path" not in row for row in history.items)
    windowed = service.get_ap_history(
        "demo", "ap-online", "radio", page=2, page_size=1,
        start_time=datetime.fromisoformat("2026-08-01T08:00:30+08:00"),
        end_time=datetime.fromisoformat("2026-08-01T08:01:00+08:00"),
    )
    assert windowed is not None
    assert windowed.site_id == "demo"
    assert windowed.total == 2
    assert windowed.page == 2
    assert len(windowed.items) == 1
    with pytest.raises(ValueError, match="不支持"):
        service.get_ap_history("demo", "ap-online", "unknown")


def test_ac_optical_anomaly_is_independent_from_ap_online_state(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)

    online = service.get_ap_optical("demo", "ap-online")
    offline = service.get_ap_optical("demo", "ap-offline")
    anomalies = service.list_optical_anomalies("demo")

    assert online is not None
    assert online.raw_status == "abnormal"
    assert online.optical_status == "critical"
    assert online.ap_rx_status == "normal"
    assert online.switch_rx_status == "abnormal"
    assert online.tx_power_status == "unknown"
    assert online.ap_offline_related is False
    assert online.ap_online_status == "online"
    assert online.is_current_anomaly is True
    assert "当前 AP 在线" in online.anomaly_reason
    assert offline is not None
    assert offline.optical_status == "critical"
    assert offline.ap_rx_status == "abnormal"
    assert offline.switch_rx_status == "abnormal"
    assert offline.ap_offline_related is True
    assert offline.ap_online_status == "offline"
    assert offline.is_current_anomaly is True
    assert [item.id for item in anomalies.items] == ["ap-online", "ap-offline"]


def test_ac_optical_reports_switch_side_alarm_without_coloring_ap_rx(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            """
            UPDATE ac_fit_ap_optical
            SET rx_power = '-8.63', tx_power = '-6.13', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm'
            WHERE ap_uuid = 'ap-online'
            """
        )
        conn.execute(
            """
            UPDATE device_optical_modules
            SET rx_power = '-19.75', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm'
            WHERE interface_name = 'GigabitEthernet1/0/1'
            """
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    optical = AcManagementQueryService(paths).get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "normal"
    assert optical.rx_power == "-8.63"
    assert optical.switch_rx_power == "-19.75"
    assert optical.switch_optical.rx_power == "-19.75"
    assert optical.switch_optical.status == "abnormal"
    assert optical.switch_optical.collected_at == optical.switch_collected_at
    assert optical.ap_optical.rx_power == "-8.63"
    assert optical.ap_optical.status == "normal"
    assert optical.ap_optical.collected_at == optical.ap_collected_at
    assert optical.switch_rx_source == "device_optical_modules"
    assert optical.switch_rx_status == "abnormal"
    assert optical.tx_power_status == "unknown"
    assert optical.raw_status == "abnormal"
    assert optical.threshold_status == "光衰大"
    assert optical.is_current_anomaly is True
    assert "交换机侧收光光衰大：-19.75 dBm（低于 -13.99 dBm）" in optical.anomaly_reason
    assert "AP 侧收光正常：-8.63 dBm" in optical.anomaly_reason


def test_ac_optical_reports_ap_side_alarm_without_switch_alarm(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            """
            UPDATE ac_fit_ap_optical
            SET rx_power = '-19.75', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm'
            WHERE ap_uuid = 'ap-online'
            """
        )
        conn.execute(
            """
            UPDATE device_optical_modules
            SET rx_power = '-8.63', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm'
            WHERE interface_name = 'GigabitEthernet1/0/1'
            """
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    optical = AcManagementQueryService(paths).get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "abnormal"
    assert optical.switch_rx_status == "normal"
    assert optical.raw_status == "abnormal"
    assert "AP 侧收光光衰大：-19.75 dBm" in optical.anomaly_reason
    assert "交换机侧收光正常：-8.63 dBm" in optical.anomaly_reason


def test_ac_optical_reports_both_sides_normal_and_no_data_status(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-8.63', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = '-8.64', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    service = AcManagementQueryService(paths)
    normal = service.get_ap_optical("demo", "ap-online")
    no_data = service.get_ap_optical("demo", "ap-unauth")

    assert normal is not None
    assert normal.ap_rx_status == "normal"
    assert normal.switch_rx_status == "normal"
    assert normal.raw_status == "normal"
    assert normal.is_current_anomaly is False
    assert no_data is not None
    assert no_data.optical_status == "no_data"
    assert no_data.ap_rx_status == "unknown"
    assert no_data.switch_rx_status == "unknown"


def test_ac_optical_fixed_threshold_overrides_backend_normal_status(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-17.80', optical_alarm_status = 'normal' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = '-8.63', rx_low_alarm = '-19', rx_low_warning = '-17' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    service = AcManagementQueryService(paths)
    optical = service.get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "abnormal"
    assert optical.raw_status == "abnormal"
    assert optical.optical_status == "critical"
    assert optical.threshold_status == "光衰大"
    assert optical.is_current_anomaly is True
    assert service.list_optical_anomalies("demo").items[0].id == "ap-online"


def test_ac_optical_anomaly_uses_saved_threshold(tmp_path: Path) -> None:
    from netconsole.core.settings import OPTICAL_RX_THRESHOLD_KEY, SettingsStore

    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-14.50', optical_alarm_status = 'abnormal' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = '-8.63' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
    sync_ac_management_optical_current(db_path)
    service = AcManagementQueryService(paths)
    for threshold, status in [(-13.99, "abnormal"), (-15.0, "normal"), (-14.0, "abnormal")]:
        SettingsStore(paths).update_explicit({OPTICAL_RX_THRESHOLD_KEY: threshold})
        optical = service.get_ap_optical("demo", "ap-online")
        assert optical is not None
        assert optical.optical_rx_threshold_dbm == threshold
        assert optical.ap_rx_status == status
        assert ("ap-online" in {item.id for item in service.list_optical_anomalies("demo").items}) == (status == "abnormal")


def test_ac_optical_switch_fixed_threshold_drives_combined_critical_status(
    tmp_path: Path,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-7.72', optical_alarm_status = 'normal' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = '-19.10', rx_low_alarm = '-25', rx_low_warning = '-23', status = 'normal' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    service = AcManagementQueryService(paths)
    optical = service.get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "normal"
    assert optical.switch_rx_status == "abnormal"
    assert optical.raw_status == "abnormal"
    assert optical.optical_status == "critical"
    assert optical.threshold_status == "光衰大"
    assert optical.is_current_anomaly is True
    assert "交换机侧收光光衰大：-19.10 dBm（低于 -13.99 dBm）" in optical.anomaly_reason
    assert "AP 侧收光正常：-7.72 dBm" in optical.anomaly_reason


def test_ac_optical_one_normal_side_and_one_missing_side_is_no_data(
    tmp_path: Path,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-7.72', optical_alarm_status = 'normal' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = NULL, status = 'success' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    optical = AcManagementQueryService(paths).get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "normal"
    assert optical.switch_rx_status == "unknown"
    assert optical.raw_status == "unknown"
    assert optical.optical_status == "no_data"
    assert optical.is_current_anomaly is False


def test_ac_optical_wa6522_is_not_applicable_or_anomalous(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_resources SET model = ' wa6522 ' WHERE ap_uuid = 'ap-online'"
        )
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-30', optical_alarm_status = 'no_light' WHERE ap_uuid = 'ap-online'"
        )
        conn.commit()

    service = AcManagementQueryService(paths)
    optical = service.get_ap_optical("demo", "ap-online")
    item = next(ap for ap in service.list_aps("demo", page_size=10).items if ap.id == "ap-online")
    anomaly_ids = {ap.id for ap in service.list_optical_anomalies("demo", page_size=10).items}

    assert optical is not None
    assert optical.optical_applicable is False
    assert optical.optical_status == "not_applicable"
    assert optical.is_current_anomaly is False
    assert optical.anomaly_reason == "该型号使用网口接入，不适用 AP 光模块光衰检测。"
    assert item.optical_applicable is False
    assert item.optical_status == "not_applicable"
    assert item.optical_rx_power == ""
    assert "ap-online" not in anomaly_ids


@pytest.mark.parametrize("rx_power", [None, "", "--", "invalid"])
def test_ac_optical_missing_or_invalid_ap_rx_is_not_collected(
    tmp_path: Path,
    rx_power: object,
) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = ?, optical_alarm_status = 'normal', neighbor_rx_power = NULL WHERE ap_uuid = 'ap-online'",
            (rx_power,),
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = NULL, status = 'success' WHERE interface_name = 'GigabitEthernet1/0/1'"
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    optical = AcManagementQueryService(paths).get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_rx_status == "unknown"
    assert optical.optical_status == "no_data"
    assert optical.is_current_anomaly is False


def test_ac_optical_online_general_alarm_is_current_anomaly_and_stale_data_is_not(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            """
            UPDATE ac_fit_ap_optical
            SET rx_power = '-23.57 dBm', rx_low_alarm = '-23 dBm', rx_low_warning = '-20 dBm'
            WHERE ap_uuid = 'ap-online'
            """
        )
        conn.execute(
            """
            UPDATE device_optical_modules
            SET rx_power = '-21.61 dBm', rx_low_alarm = '-23 dBm', rx_low_warning = '-20 dBm'
            WHERE interface_name = 'GigabitEthernet1/0/1'
            """
        )
        conn.commit()
    sync_ac_management_optical_current(db_path)

    service = AcManagementQueryService(paths)
    optical = service.get_ap_optical("demo", "ap-online")

    assert optical is not None
    assert optical.ap_online_status == "online"
    assert optical.raw_status == "abnormal"
    assert optical.ap_rx_status == "abnormal"
    assert optical.switch_rx_status == "abnormal"
    assert optical.threshold_status == "光衰大"
    assert optical.optical_status == "critical"
    assert optical.is_current_anomaly is True
    assert "已计入严重光衰异常；当前 AP 在线" in optical.anomaly_reason

    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_fit_ap_optical SET collected_at = '2020-01-01T00:00:00+00:00', updated_at = '2020-01-01T00:00:00+00:00' WHERE ap_uuid = 'ap-online'")
        conn.execute("UPDATE device_optical_modules SET collected_at = '2020-01-01T00:00:00+00:00', updated_at = '2020-01-01T00:00:00+00:00' WHERE interface_name = 'GigabitEthernet1/0/1'")
        conn.commit()
    sync_ac_management_optical_current(db_path)

    stale = service.get_ap_optical("demo", "ap-online")
    assert stale is not None
    assert stale.data_freshness == "stale"
    assert stale.is_current_anomaly is False
    assert stale.ap_rx_status == "abnormal"
    assert stale.switch_rx_status == "abnormal"
    assert stale.optical_status == "critical"
    assert "不作为当前实时状态统计" in stale.anomaly_reason
    assert "ap-online" not in {item.id for item in service.list_optical_anomalies("demo").items}


def test_ac_optical_offline_with_normal_power_and_explicit_no_module_are_not_anomalies(tmp_path: Path) -> None:
    paths, db_path, _files = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute(
            "UPDATE ac_fit_ap_optical SET rx_power = '-10 dBm', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm' WHERE ap_uuid = 'ap-offline'"
        )
        conn.execute(
            "UPDATE device_optical_modules SET rx_power = '-10 dBm', rx_low_alarm = '-19 dBm', rx_low_warning = '-17 dBm' WHERE interface_name = 'GigabitEthernet1/0/2'"
        )
        conn.execute("UPDATE ac_fit_ap_optical SET optical_alarm_status = 'no_module', rx_power = NULL WHERE ap_uuid = 'ap-online'")
        conn.execute("UPDATE device_optical_modules SET status = 'no_module', rx_power = NULL WHERE interface_name = 'GigabitEthernet1/0/1'")
        conn.commit()
    sync_ac_management_optical_current(db_path)

    service = AcManagementQueryService(paths)
    offline = service.get_ap_optical("demo", "ap-offline")
    no_module = service.get_ap_optical("demo", "ap-online")

    assert offline is not None
    assert offline.ap_online_status == "offline"
    assert offline.optical_status == "normal"
    assert offline.ap_offline_related is False
    assert offline.is_current_anomaly is False
    assert no_module is not None
    assert no_module.optical_status == "no_data"
    assert no_module.is_current_anomaly is False


def test_ac_query_service_defaults_to_natural_topology_order_for_resources_and_optical(
    tmp_path: Path,
) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    items = [
        AcApDTO(
            id="ap-missing-switch",
            ac_id="ac-1",
            name="AP-00",
            switch_interface="GE2/0/1",
            optical_status="warning",
            optical_is_current_anomaly=True,
        ),
        AcApDTO(
            id="ap-port-10",
            ac_id="ac-1",
            name="AP-10",
            switch_name="交换机2",
            switch_interface="GE2/0/10",
            optical_status="critical",
            optical_is_current_anomaly=True,
        ),
        AcApDTO(
            id="ap-switch-10",
            ac_id="ac-1",
            name="AP-01",
            switch_name="交换机10",
            switch_interface="GE1/0/1",
            optical_status="warning",
            optical_is_current_anomaly=True,
        ),
        AcApDTO(
            id="ap-missing-port",
            ac_id="ac-1",
            name="AP-20",
            switch_name="交换机2",
            optical_status="critical",
            optical_is_current_anomaly=True,
        ),
        AcApDTO(
            id="ap-port-9",
            ac_id="ac-1",
            name="AP-50",
            switch_name="交换机2",
            switch_interface="GigabitEthernet2/0/9",
            optical_status="warning",
            optical_is_current_anomaly=True,
        ),
    ]
    service._ap_records = lambda _site_id, **_kwargs: [
        (item, {}, AcOpticalDTO(), AcLldpDTO()) for item in items
    ]

    resources = service.list_aps("demo", page_size=20)
    optical = service.list_optical_anomalies("demo", page_size=20)

    expected = ["ap-port-9", "ap-port-10", "ap-missing-port", "ap-switch-10", "ap-missing-switch"]
    assert [item.id for item in resources.items] == expected
    assert [item.id for item in optical.items] == expected
    assert [item.id for item in service.list_aps("demo", page_size=20, sort_by="name").items] == [
        "ap-missing-switch",
        "ap-switch-10",
        "ap-port-10",
        "ap-missing-port",
        "ap-port-9",
    ]


def test_ac_config_snapshot_content_diff_and_path_isolation(tmp_path: Path) -> None:
    paths, db_path, files = build_ac_management_fixture(tmp_path)
    service = AcManagementQueryService(paths)
    running_before = _fingerprint(files["running"])
    db_before = _fingerprint(db_path)
    page = service.list_config_snapshots("demo")
    running = next(item for item in page.items if item.type == "running")

    content = service.get_config_snapshot("demo", running.id)
    diff = service.get_config_diff("demo", running.id)

    assert content is not None
    assert content.content == extract_h3c_configuration_body(files["running"].read_text(encoding="utf-8"))
    assert "header" not in content.content
    assert "<AC-TEST>" not in content.content
    assert diff is not None
    assert "10.0.0.1" in diff.raw_diff
    assert "10.0.0.9" in diff.raw_diff
    missing_id = max(item.id for item in page.items) + 1
    assert service.get_config_diff("demo", running.id, other_snapshot_id=missing_id) is None
    assert _fingerprint(files["running"]) == running_before
    assert _fingerprint(db_path) == db_before

    with pytest.raises(ValueError, match="路径越界"):
        service._snapshot_path("demo", {"file_path": "../outside.txt"})
def test_ac_deployment_conflicts_preserve_current_record(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from netconsole.models.api.ac_management import AcDeploymentDTO, AcDeploymentsDTO
    from netconsole.services.ac.controller_deployments import ControllerDeployments, DeploymentConflict, DeploymentCorrupt

    paths, _, _ = build_ac_management_fixture(tmp_path)
    store = ControllerDeployments(paths, "demo")
    update = AcDeploymentsDTO(
        site_id="demo", groups=[AcDeploymentDTO(name="AC", mode="standalone", members=["controller"])],
    )
    with pytest.raises(DeploymentConflict):
        store.save(update, {"controller"}, lambda: "other")
    assert not store.path.exists()

    def save():
        try:
            return store.save(update, {"controller"}).revision
        except DeploymentConflict:
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: save(), range(2))) == [0, 1]
    bad_bytes = b'{"site_id":"other","revision":1}'
    store.path.write_bytes(bad_bytes)
    with pytest.raises(DeploymentCorrupt):
        store.save(update, {"controller"})
    assert store.path.read_bytes() == bad_bytes
