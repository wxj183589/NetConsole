from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.core.database import Database
from netconsole.core.sources.ap_source import compute_ap_status, project_current_ap_optical_row
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import h3c_ac_collect_service
from netconsole.services.h3c_ac_collect_service import collect_h3c_ac_resources
from netconsole.parsers.h3c.interface_parser import parse_interfaces
from netconsole.services import command_guard
from netconsole.services.trackside_ap_business import (
    TRACKSIDE_AP_BUSINESS_COLUMNS,
    TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS,
    build_trackside_ap_business_rows,
    enrich_trackside_export_rows,
    filter_station_switch_devices,
    format_trackside_display_value,
    is_trackside_ap_interface,
    merge_fit_ap_rows_by_identity,
    trackside_row_status,
)
from netconsole.core.paths import PathResolver


def make_database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "devices.db")
    database.initialize()
    return database


def test_station_switch_filter_excludes_non_station_groups(tmp_path):
    database = make_database(tmp_path)
    group_repo = DeviceGroupRepository(database, "demo")
    station = group_repo.create("车站")
    other = group_repo.create("控制中心")
    device_repo = DeviceRepository(database)
    station_switch = device_repo.create(Device(name="ST-SW", device_uuid=Device.new_uuid(), group_id=station.id, device_type="SW"))
    device_repo.create(Device(name="COCC-SW", device_uuid=Device.new_uuid(), group_id=other.id, device_type="SW"))
    device_repo.create(Device(name="ST-AC", device_uuid=Device.new_uuid(), group_id=station.id, device_type="AC"))

    filtered = filter_station_switch_devices(device_repo.list(), database, "demo")

    assert [device.name for device in filtered] == [station_switch.name]


def test_station_switch_filter_accepts_organization_station_without_legacy_group(
    tmp_path, monkeypatch
):
    database = make_database(tmp_path)
    device = Device(
        name="SW-A",
        device_uuid=Device.new_uuid(),
        device_type="SW",
    )
    affiliation = SimpleNamespace(
        status="matched",
        station_id="station-a",
        station_name="车站A",
    )
    monkeypatch.setattr(
        "netconsole.repositories.rail_infrastructure_repository."
        "RailInfrastructureRepository.station_device_affiliations",
        lambda _self: {str(device.device_uuid): affiliation},
    )

    filtered = filter_station_switch_devices([device], database, "demo")

    assert len(filtered) == 1
    assert filtered[0].station_id == "station-a"
    assert filtered[0].station == "车站A"


def test_trackside_interface_requires_layer2_port_before_description_or_pvid_match():
    device = Device(name="SW1", station="Station A")
    plan = {"all_vlans": {921}, "station_vlans": {}}

    assert not is_trackside_ap_interface(device, {"interface_name": "Vlan-interface921", "description": "To AP", "pvid": "921"})[0]
    assert not is_trackside_ap_interface(device, {"interface_name": "GigabitEthernet1/0/1", "interface_type": "三层", "description": "To AP", "pvid": "921"})[0]
    assert is_trackside_ap_interface(device, {"interface_name": "GigabitEthernet1/0/2", "port_status": "access", "description": "To AP"}) == (True, "description")
    assert is_trackside_ap_interface(device, {"interface_name": "Bridge-Aggregation1", "port_status": "trunk", "pvid": "921"}, plan) == (True, "pvid")


def test_export_columns_exclude_ui_only_fields_and_optical_change_fields():
    fields = [field for _key, field in TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS]

    assert "port_type" not in fields
    assert "description" not in fields
    assert "pvid" not in fields
    assert "vlan" not in fields
    assert "recognition_status" not in fields
    assert "primary_reason_code" not in fields
    assert "switch_optical_change" not in fields
    assert "ap_optical_change" not in fields
    for field in (
        "ap_port_change",
        "ap_port_change_reason",
        "previous_switch",
        "previous_interface",
        "current_switch",
        "current_interface",
        "history_compared_at",
    ):
        assert field not in fields


def test_trackside_export_columns_keep_fixed_business_order():
    assert [field for _key, field in TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS] == [
        "site",
        "device_name",
        "switch_vendor",
        "interface_name",
        "link_status",
        "ap_mac",
        "ap_name",
        "switch_rx_power",
        "switch_optical_status",
        "ap_rx_power",
        "ap_optical_status",
        "updated_at",
    ]


def test_trackside_page_columns_keep_existing_order():
    assert [field for _key, field in TRACKSIDE_AP_BUSINESS_COLUMNS] == [
        "site",
        "device_name",
        "interface_name",
        "link_status",
        "port_type",
        "description",
        "pvid",
        "planned_management_vlan",
        "pvid_plan_status",
        "vlan_group_name",
        "vlan",
        "switch_rx_power",
        "switch_optical_status",
        "ap_mac",
        "ap_name",
        "ap_rx_power",
        "ap_device_optical_status",
        "ap_optical_status",
        "ap_business_threshold_dbm",
        "ap_business_reason",
        "updated_at",
    ]


def test_display_interface_brief_parses_bridge_and_route_modes():
    rows = parse_interfaces(
        """
Brief information on interfaces in route mode:
Interface            Link Protocol Primary IP      Description
Vlan101              UP   UP       10.0.0.1/24     station gateway

Brief information on interfaces in bridge mode:
Interface            Link Speed   Duplex Type PVID Description
GE1/0/1              UP   1G(a)   F(a)   A    921  To AP-01
BAGG1                DOWN auto    A      T    1    Uplink
"""
    )

    by_name = {row["interface_name"]: row for row in rows}
    assert by_name["Vlan-interface101"]["interface_type"] == "三层"
    assert by_name["Vlan-interface101"]["port_status"] == "route"
    assert by_name["GigabitEthernet1/0/1"]["interface_type"] == "二层"
    assert by_name["GigabitEthernet1/0/1"]["port_status"] == "access"
    assert by_name["GigabitEthernet1/0/1"]["pvid"] == "921"
    assert by_name["Bridge-Aggregation1"]["port_status"] == "trunk"


def test_new_trackside_commands_are_whitelisted():
    assert command_guard.is_command_allowed("display interface brief", "optical_refresh")
    assert command_guard.is_command_allowed("display interface brief", "fit_ap_collect")


def test_multi_ac_rows_without_mac_are_not_merged_by_name_or_serial():
    rows = merge_fit_ap_rows_by_identity(
        [
            {"ac_device_uuid": "standby", "serial_number": "SN-1", "ap_name": "AP1", "state": "Idle", "updated_at": "2026-06-29T10:00:00"},
            {"ac_device_uuid": "active", "serial_number": "SN-1", "ap_name": "AP1", "state": "R/M", "ap_ip": "10.0.0.10", "updated_at": "2026-06-29T09:00:00"},
        ]
    )

    assert len(rows) == 2
    assert {row["ac_device_uuid"] for row in rows} == {"standby", "active"}


def test_trackside_business_merges_same_ap_by_identity():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-8", "rx_low_warning": "-20"}]},
        [
            {"ac_device_uuid": "standby", "serial_number": "SN-1", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "state": "Idle", "neighbor_device_name": "SW1", "neighbor_interface": "GigabitEthernet1/0/1"},
            {"ac_device_uuid": "active", "serial_number": "SN-1", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "state": "R/M", "ap_ip": "10.0.0.10", "neighbor_device_name": "SW1", "neighbor_interface": "GigabitEthernet1/0/1"},
        ],
        fit_ap_resource_rows=[
            {"ac_device_uuid": "standby", "serial_number": "SN-1", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "state": "Idle"},
            {"ac_device_uuid": "active", "serial_number": "SN-1", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "state": "R/M", "ap_ip": "10.0.0.10"},
        ],
    )

    assert len(rows) == 1
    assert rows[0]["ac_device_uuid"] == "active"
    assert rows[0]["ap_ip"] == "10.0.0.10"
    assert rows[0]["source_ac_device_uuids"] == ["active", "standby"]


def test_fit_ap_identity_merge_preserves_nonempty_fields_from_lower_priority_row():
    rows = merge_fit_ap_rows_by_identity(
        [
            {
                "ap_uuid": "ap-1",
                "ap_name": "AP1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "ap_ip": "10.0.0.1",
                "rx_power": "-7.00",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
                "updated_at": "2026-10-14T09:00:00",
            },
            {
                "ap_uuid": "ap-1",
                "ap_name": "AP1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "ap_ip": "10.0.0.2",
                "tx_power": "-2.00",
                "updated_at": "2026-10-14T10:00:00",
            },
        ]
    )

    assert len(rows) == 1
    assert rows[0]["ap_ip"] == "10.0.0.2"
    assert rows[0]["rx_power"] == "-7.00"
    assert rows[0]["tx_power"] == "-2.00"
    assert rows[0]["neighbor_device_name"] == "SW1"
    assert rows[0]["neighbor_interface"] == "GigabitEthernet1/0/1"


def test_fit_ap_identity_merge_preserves_zero_false_and_alternating_fields():
    rows = merge_fit_ap_rows_by_identity(
        [
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "rx_power": "-7.00",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
                "lldp_confidence": 85,
                "is_online": True,
                "updated_at": "2026-10-14T09:00:00",
            },
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "ap_ip": "10.0.0.2",
                "rx_power": None,
                "neighbor_device_name": "",
                "lldp_confidence": 0,
                "is_online": False,
                "updated_at": "2026-10-14T10:00:00",
            },
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "ap_ip": "10.0.0.2",
                "tx_power": "-2.00",
                "updated_at": "2026-10-14T11:00:00",
            },
        ]
    )

    assert len(rows) == 1
    assert rows[0]["ap_ip"] == "10.0.0.2"
    assert rows[0]["rx_power"] == "-7.00"
    assert rows[0]["tx_power"] == "-2.00"
    assert rows[0]["neighbor_device_name"] == "SW1"
    assert rows[0]["neighbor_interface"] == "GigabitEthernet1/0/1"
    assert rows[0]["lldp_confidence"] == 0
    assert rows[0]["is_online"] is False


def test_fit_ap_identity_merge_does_not_resurrect_runtime_facts_after_current_offline():
    rows = merge_fit_ap_rows_by_identity(
        [
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_mac": "0011-2233-4455",
                "ap_name": "AP1",
                "state": "R/M",
                "ap_ip": "10.0.0.1",
                "rx_power": "-7.00",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
                "updated_at": "2026-10-14T09:00:00",
            },
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_mac": "0011-2233-4455",
                "ap_name": "AP1",
                "state": "I",
                "ap_ip": None,
                "rx_power": None,
                "neighbor_device_name": "",
                "neighbor_interface": "",
                "updated_at": "2026-10-14T10:00:00",
            },
        ]
    )

    assert len(rows) == 1
    assert rows[0]["state"] == "I"
    assert rows[0]["ap_ip"] is None
    assert rows[0]["rx_power"] is None
    assert rows[0]["neighbor_device_name"] == ""
    assert rows[0]["neighbor_interface"] == ""


def test_trackside_business_does_not_promote_historical_optical_to_current_offline_ap():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": []},
        [],
        {"sw-1": []},
        fit_ap_resource_rows=[
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_name": "AP1",
                "ap_mac": "0011-2233-4455",
                "state": "I",
                "ap_ip": None,
            }
        ],
        historical_lldp_rows=[
            {
                "ap_mac": "0011-2233-4455",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
                "ap_rx_power": "-7.00",
            }
        ],
    )

    assert len(rows) == 1
    assert rows[0]["is_ap_offline"] is True
    assert rows[0]["data_source"] == "historical_lldp"
    assert rows[0]["ap_rx_power"] is None


def test_fit_ap_identity_merge_keeps_identity_scope_and_ambiguity_boundaries():
    rows = merge_fit_ap_rows_by_identity(
        [
            {"ac_device_uuid": "ac-a", "ap_name": "AP1", "ap_mac": "001122334455", "rx_power": "-7"},
            {"ac_device_uuid": "ac-a", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "tx_power": "-2"},
            {"ac_device_uuid": "ac-b", "ap_name": "AP1", "ap_mac": "0011-2233-4455", "rx_power": "-8"},
            {"ac_device_uuid": "ac-a", "ap_name": "AP1", "ap_mac": "00aa-bbcc-ddee", "rx_power": "-9"},
            {"ac_device_uuid": "ac-a", "ap_name": "AP-UNKNOWN", "rx_power": "-10"},
            {"ac_device_uuid": "ac-a", "ap_name": "AP-UNKNOWN", "rx_power": "-11"},
        ]
    )

    assert len(rows) == 5
    merged = next(row for row in rows if row.get("ap_mac") == "0011-2233-4455")
    assert merged["rx_power"] == "-7"
    assert merged["tx_power"] == "-2"
    assert sum(row.get("ac_device_uuid") == "ac-b" for row in rows) == 1
    assert sum(row.get("ap_mac") == "00aa-bbcc-ddee" for row in rows) == 1
    assert sum(row.get("ap_name") == "AP-UNKNOWN" for row in rows) == 2


def test_trackside_business_uses_latest_current_fact_for_same_interface():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {
            "sw-1": [
                {
                    "id": 1,
                    "interface_name": "GigabitEthernet1/0/1",
                    "description": "To AP",
                    "port_status": "access",
                    "updated_at": "2026-06-29T10:00:00",
                }
            ]
        },
        {
            "sw-1": [
                {
                    "id": 1,
                    "interface_name": "GigabitEthernet1/0/1",
                    "rx_power": "-28",
                    "rx_low_warning": "-20",
                    "status": "warning",
                    "updated_at": "2026-06-29T09:00:00",
                },
                {
                    "id": 2,
                    "interface_name": "GE1/0/1",
                    "rx_power": "-8",
                    "rx_low_warning": "-20",
                    "status": "normal",
                    "updated_at": "2026-06-29T10:00:00",
                },
            ]
        },
        [
            {
                "id": 1,
                "ap_name": "AP1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "rx_power": "-30",
                "rx_low_warning": "-20",
                "updated_at": "2026-06-29T09:00:00",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
            },
            {
                "id": 2,
                "ap_name": "AP1",
                "ap_mac": "0011-2233-4455",
                "state": "R/M",
                "rx_power": "-7",
                "rx_low_warning": "-20",
                "updated_at": "2026-06-29T10:00:00",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GE1/0/1",
            },
        ],
    )

    assert rows[0]["switch_rx_power"] == "-8"
    assert rows[0]["switch_optical_status"] == "normal"
    assert rows[0]["ap_rx_power"] == "-7"
    assert rows[0]["ap_optical_status"] == "normal"


def test_trackside_business_uses_fit_ap_optical_by_exact_switch_mac_and_port():
    sample_time = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    switch = Device(
        device_uuid="sw-1",
        name="02-黄龙体育中心",
        mac_address="083a-389a-7200",
        station="Station A",
        device_type="SW",
    )
    rows = build_trackside_ap_business_rows(
        [switch],
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "description": "To AP",
                    "port_status": "access",
                    "collect_run_uuid": "switch-run-1",
                    "updated_at": sample_time,
                }
            ]
        },
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "rx_power": "-7.03",
                    "tx_power": "-5.94",
                    "status": "normal",
                    "collect_run_uuid": "switch-run-1",
                    "updated_at": sample_time,
                }
            ]
        },
        [
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_name": "AP runtime alias",
                "ap_mac": None,
                "rx_power": "-8.35",
                "tx_power": "-5.98",
                "rx_low_alarm": "-19.00",
                "tx_low_alarm": "-11.00",
                "model": "WA5620X",
                "status": "success",
                "data_freshness": "fresh",
                "neighbor_mac": "083a-389a-7200",
                "neighbor_interface": "GE1/0/1",
                "neighbor_device_name": "AC learned switch name",
                "collected_at": sample_time,
                "updated_at": sample_time,
            }
        ],
        {"sw-1": [{"local_interface": "GE1/0/1", "neighbor_mac": "74d6-cbff-a460"}]},
        fit_ap_resource_rows=[
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_name": "YGL-AP1",
                "ap_mac": None,
                "model": "WA5620X",
                "state": "R/M",
                "serial_number": "SN-1",
            }
        ],
    )

    assert len(rows) == 1
    assert rows[0]["ap_uuid"] == "ap-1"
    assert rows[0]["ap_mac"] == "74d6-cbff-a460"
    assert rows[0]["ap_rx_power"] == "-8.35"
    assert rows[0]["ap_tx_power"] == "-5.98"
    assert rows[0]["ap_optical_status"] == "normal"
    assert rows[0]["ap_business_optical_status"] == "normal"
    assert rows[0]["ap_match_source"] == "LLDP_SWITCH_INTERFACE"
    assert rows[0]["lldp_match_status"] == "MATCHED"


def test_trackside_business_keeps_conflicting_multi_ac_switch_port_unresolved():
    switch = Device(
        device_uuid="sw-1",
        name="SW1",
        mac_address="083a-389a-7200",
        station="Station A",
        device_type="SW",
    )
    optical_rows = [
        {
            "ac_device_uuid": ac_uuid,
            "ap_uuid": ap_uuid,
            "ap_name": ap_name,
            "rx_power": rx_power,
            "tx_power": "-5.98",
            "status": "success",
            "data_freshness": "fresh",
            "neighbor_mac": "083a-389a-7200",
            "neighbor_interface": "GigabitEthernet1/0/1",
        }
        for ac_uuid, ap_uuid, ap_name, rx_power in (
            ("ac-a", "ap-a", "AP-A", "-8.35"),
            ("ac-b", "ap-b", "AP-B", "-10.51"),
        )
    ]
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": []},
        optical_rows,
        {"sw-1": [{"local_interface": "GigabitEthernet1/0/1", "neighbor_mac": "74d6-cbff-a460"}]},
    )

    assert len(rows) == 1
    assert rows[0]["ap_rx_power"] is None
    assert rows[0]["ap_tx_power"] is None
    assert rows[0]["lldp_match_status"] == "UNRESOLVED"


def test_trackside_business_marks_combined_link_down_before_module_state():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "link_status": "DOWN", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-7.77", "rx_low_warning": "-20", "rx_low_alarm": "-25"}]},
        [],
    )

    assert rows[0]["switch_optical_status"] == "link_down"
    assert format_trackside_display_value("switch_optical_status", rows[0]) == "端口 DOWN"
    assert trackside_row_status(rows[0]) == "link_down"
    assert rows[0]["optical_severity"] == "link_down"


def test_trackside_business_keeps_link_up_with_light_normal():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "link_status": "UP", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-7.77", "rx_low_warning": "-20", "rx_low_alarm": "-25"}]},
        [],
    )

    assert rows[0]["switch_optical_status"] == "normal"


def test_trackside_business_does_not_reuse_historical_optical_values_after_failed_collection():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access", "collect_run_uuid": "old-run"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-8.00", "tx_power": "-3.00", "collect_run_uuid": "old-run", "collected_at": "2026-08-30T10:00:00+08:00"}]},
        [],
        latest_switch_collect_runs={"sw-1": "failed-run"},
        latest_switch_collection_attempts={"sw-1": {"status": "failed", "error_message": "SSH 认证失败"}},
    )

    assert rows[0]["switch_rx_power"] is None
    assert rows[0]["switch_tx_power"] is None
    assert rows[0]["switch_last_known_rx_power"] == "-8.00"
    assert rows[0]["switch_last_known_tx_power"] == "-3.00"
    assert rows[0]["switch_last_known_optical_updated_at"] == "2026-08-30T10:00:00+08:00"
    assert rows[0]["switch_optical_valid"] is False
    assert rows[0]["switch_optical_updated_at"] == ""
    assert rows[0]["switch_optical_data_status"] == "stale"
    assert rows[0]["switch_optical_status"] == "collection_failed"
    assert rows[0]["switch_optical_collection_error"] == "SSH 认证失败"
    assert rows[0]["optical_severity"] == "collection_failed"


def test_trackside_business_exposes_last_known_from_history_when_current_optical_is_empty():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "link_status": "DOWN",
                    "description": "To AP",
                    "port_status": "access",
                    "collect_run_uuid": "current-run",
                    "collected_at": "2026-09-15T10:00:00+08:00",
                }
            ]
        },
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "status": "no_module",
                    "collect_run_uuid": "current-run",
                    "collected_at": "2026-09-15T10:00:00+08:00",
                }
            ]
        },
        [],
        latest_switch_collect_runs={"sw-1": "current-run"},
        switch_optical_history_rows=[
            {
                "device_uuid": "sw-1",
                "interface_name": "GigabitEthernet1/0/1",
                "rx_power": "-36.96",
                "tx_power": "-6.00",
                "collected_at": "2026-09-14T16:18:26+08:00",
            }
        ],
    )

    assert rows[0]["link_status"] == "DOWN"
    assert rows[0]["switch_rx_power"] is None
    assert rows[0]["switch_optical_valid"] is False
    assert rows[0]["switch_last_known_rx_power"] == "-36.96"
    assert rows[0]["switch_last_known_tx_power"] == "-6.00"
    assert rows[0]["switch_last_known_optical_updated_at"] == "2026-09-14T16:18:26+08:00"
    assert rows[0]["switch_optical_status"] == "link_down"
    assert rows[0]["optical_severity"] == "link_down"


def test_trackside_business_never_collected_is_not_no_light():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": []},
        [],
    )

    assert rows[0]["switch_rx_power"] is None
    assert rows[0]["switch_tx_power"] is None
    assert rows[0]["switch_optical_status"] in {"not_collected", "unknown"}
    assert rows[0]["switch_optical_status"] not in {"no_light", "no_module"}


@pytest.mark.parametrize(
    "optical",
    [
        {"rx_power": None, "rx_low_warning": "-20", "rx_low_alarm": "-25"},
        {"rx_power": "-36.00", "rx_low_warning": "-20", "rx_low_alarm": "-25"},
        {"rx_power": "-7.77", "status": "no_module"},
    ],
)
def test_trackside_business_prioritizes_link_down_over_optical_status(optical):
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "link_status": "DOWN", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", **optical}]},
        [],
    )

    assert rows[0]["switch_optical_status"] == "link_down"
    assert rows[0]["optical_severity"] == "link_down"


def test_trackside_business_prioritizes_link_down_over_switch_offline():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "description": "To AP",
                    "link_status": "DOWN",
                    "port_status": "access",
                    "switch_collection_status": "switch_offline",
                }
            ]
        },
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-7.77", "rx_low_warning": "-20", "rx_low_alarm": "-25"}]},
        [],
    )

    assert rows[0]["switch_optical_status"] == "link_down"


def test_trackside_business_keeps_ap_identity_when_ap_optical_missing():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-8", "rx_low_warning": "-20"}]},
        [
            {
                "ap_name": "AP-MISSING-OPTICAL",
                "ap_mac": "083b.e9ec.da40",
                "serial_number": "SN-MISSING-OPTICAL",
                "state": "R/M",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
            }
        ],
    )

    assert rows[0]["ap_name"] == "AP-MISSING-OPTICAL"
    assert rows[0]["ap_mac"] == "083b-e9ec-da40"
    assert rows[0]["serial_number"] == "SN-MISSING-OPTICAL"
    assert rows[0]["ap_rx_power"] is None


def test_trackside_business_enriches_interface_unique_ap_from_same_ac_identity():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {
            "sw-1": [
                {
                    "interface_name": "GigabitEthernet1/0/1",
                    "description": "To AP",
                    "port_status": "access",
                }
            ]
        },
        {"sw-1": []},
        [
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_name": "74ad-cba8-d560",
                "ap_mac": "74ad-cba8-d560",
                "neighbor_device_name": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
                "status": "success",
                "rx_power": "-8.35",
                "tx_power": "-5.98",
            }
        ],
        fit_ap_resource_rows=[
            {
                "ac_device_uuid": "ac-1",
                "ap_uuid": "ap-1",
                "ap_name": "15.WYCLD-4-33-",
                "ap_mac": "74ad-cba8-d560",
                "state": "I",
                "state_display": "Idle",
                "serial_number": "SN-1",
            }
        ],
    )

    assert len(rows) == 1
    assert rows[0]["ap_name"] == "15.WYCLD-4-33-"
    assert rows[0]["ap_state"] == "I"
    assert rows[0]["ap_state_display"] == "Idle"
    assert rows[0]["serial_number"] == "SN-1"
    assert rows[0]["has_fit_ap_resource"] is True
    assert rows[0]["ap_match_source"] == "INTERFACE_UNIQUE"
    assert rows[0]["lldp_match_status"] == "INFERRED_INTERFACE"


def test_failed_fit_ap_optical_projection_does_not_expose_retained_values():
    row = project_current_ap_optical_row(
        {
            "status": "failed",
            "rx_power": "-8.17",
            "tx_power": "-5.69",
            "temperature": "31",
            "collected_at": "2026-10-24T10:00:00+08:00",
            "error_message": "WinError 10054",
        }
    )

    assert row is not None
    assert row["rx_power"] is None
    assert row["tx_power"] is None
    assert row["temperature"] is None
    assert row["data_freshness"] == "unknown"
    assert compute_ap_status(row) == "unknown"


def test_trackside_business_does_not_cross_ac_scope_for_duplicate_lldp_mac():
    switch = Device(device_uuid="sw-1", name="SW1", station="Station A", device_type="SW")
    rows = build_trackside_ap_business_rows(
        [switch],
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "description": "To AP", "port_status": "access"}]},
        {"sw-1": [{"interface_name": "GigabitEthernet1/0/1", "rx_power": "-8"}]},
        [
            {"ac_device_uuid": "ac-a", "ap_name": "AP-A", "ap_mac": "0011-2233-4455", "rx_power": "-7"},
            {"ac_device_uuid": "ac-b", "ap_name": "AP-B", "ap_mac": "0011-2233-4455", "rx_power": "-12"},
        ],
        {"sw-1": [{"local_interface": "GigabitEthernet1/0/1", "neighbor_mac": "0011-2233-4455"}]},
        fit_ap_resource_rows=[
            {"ac_device_uuid": "ac-a", "ap_name": "AP-A", "ap_mac": "0011-2233-4455"},
            {"ac_device_uuid": "ac-b", "ap_name": "AP-B", "ap_mac": "0011-2233-4455"},
        ],
    )

    assert len(rows) == 1
    assert rows[0]["lldp_match_status"] == "AMBIGUOUS"
    assert rows[0]["ap_rx_power"] is None
    assert rows[0]["ap_tx_power"] is None


def test_ac_resource_collect_failure_keeps_existing_resources(monkeypatch, tmp_path):
    database = make_database(tmp_path)
    repository = AcRepository(database)
    ac = Device(device_uuid="22222222-2222-4222-8222-222222222222", name="AC1", device_type="AC", device_vendor="H3C", primary_address="10.0.0.1", ssh_enabled=1, ssh_username="u", ssh_password="p")
    repository.replace_fit_ap_resources(str(ac.device_uuid), [{"ap_name": "old-ap", "ap_mac": "0011-2233-4455", "serial_number": "SN-OLD"}])

    monkeypatch.setattr(h3c_ac_collect_service.netmiko_connection, "ConnectHandler", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("connection failed")))

    result = collect_h3c_ac_resources(ac, "demo", repository=repository, paths=PathResolver(tmp_path), refresh_ac_overview=False)

    assert result.success is False
    assert [row["ap_name"] for row in repository.list_fit_ap_resources(str(ac.device_uuid))] == ["old-ap"]


def test_trackside_export_does_not_consume_retired_optical_change_history():
    rows = [{
        "device_uuid": "sw-1",
        "interface_name": "GE1/0/1",
        "switch_rx_power": None,
        "switch_optical_status": "alarm",
        "ap_rx_power": None,
        "ap_optical_status": "normal",
        "updated_at": "2026-01-04",
    }]
    history = [{
        "device_uuid": "sw-1",
        "interface_name": "GE1/0/1",
        "alarm_status": "normal",
        "collected_at": "2026-01-01",
    }]

    enriched = enrich_trackside_export_rows(
        rows,
        switch_optical_history_rows=history,
        ap_optical_history_rows=history,
    )

    assert enriched == rows
    assert "switch_optical_change" not in enriched[0]
    assert "ap_optical_change" not in enriched[0]


def test_trackside_export_no_longer_calculates_ap_port_change_from_lldp_history():
    rows = [
        {
            "ap_uuid": "ap-1",
            "ap_name": "AP1",
            "device_name": "SW-B",
            "interface_name": "GigabitEthernet1/0/2",
            "updated_at": "2026-01-05",
        }
    ]
    history = [
        {"ap_uuid": "ap-1", "ap_name": "AP1", "neighbor_device_name": "SW-A", "neighbor_interface": "GigabitEthernet1/0/1", "collected_at": "2026-01-01", "id": 1},
        {"ap_uuid": "ap-1", "ap_name": "AP1", "neighbor_device_name": "SW-A", "neighbor_interface": "GE1/0/1", "collected_at": "2026-01-02", "id": 2},
        {"ap_uuid": "ap-1", "ap_name": "AP1", "neighbor_device_name": "SW-B", "neighbor_interface": "GE1/0/2", "collected_at": "2026-01-03", "id": 3},
        {"ap_uuid": "ap-1", "ap_name": "AP1", "neighbor_device_name": "SW-B", "neighbor_interface": "GigabitEthernet1/0/2", "collected_at": "2026-01-04", "id": 4},
    ]

    enriched = enrich_trackside_export_rows(rows, ap_lldp_history_rows=history)

    assert "ap_port_change" not in enriched[0]
    assert "ap_port_change_reason" not in enriched[0]
    assert "previous_switch" not in enriched[0]
    assert "previous_interface" not in enriched[0]
    assert "current_switch" not in enriched[0]
    assert "current_interface" not in enriched[0]
