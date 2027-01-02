from contextlib import closing

import pytest

from netconsole.core.database import Database
from netconsole.repositories.device_fact_repository import DeviceFactRepository


def make_repository(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    return DeviceFactRepository(database)


def test_upsert_device_fact_creates_and_replaces_old_data(tmp_path):
    repository = make_repository(tmp_path)

    repository.upsert_device_fact(
        {
            "device_uuid": "device-1",
            "sysname": "OLD",
            "model": "Old Model",
            "collected_at": "2026-06-13T10:00:00",
            "updated_at": "2026-06-13T10:00:00",
        }
    )
    repository.upsert_device_fact(
        {
            "device_uuid": "device-1",
            "sysname": "NEW",
            "model": "New Model",
            "collected_at": "2026-06-13T10:01:00",
            "updated_at": "2026-06-13T10:01:00",
        }
    )

    fact = repository.get_device_fact("device-1")
    assert fact["sysname"] == "NEW"
    assert fact["model"] == "New Model"
    assert len(repository.list_device_facts()) == 1
    assert [item["sysname"] for item in repository.list_fact_history("device-1")] == ["NEW", "OLD"]


def test_uptime_growth_does_not_create_a_change_event(tmp_path):
    repository = make_repository(tmp_path)
    repository.upsert_device_fact(
        {
            "device_uuid": "device-1",
            "sysname": "SW1",
            "model": "S6520",
            "uptime": 100,
            "collected_at": "2026-06-13T10:00:00",
        }
    )
    repository.upsert_device_fact(
        {
            "device_uuid": "device-1",
            "sysname": "SW1",
            "model": "S6520",
            "uptime": 400,
            "collected_at": "2026-06-13T10:05:00",
        }
    )
    with repository.database.connect() as conn:
        recent = conn.execute(
            "SELECT COUNT(*) FROM device_fact_recent WHERE device_uuid='device-1'"
        ).fetchone()[0]
    assert recent == 1


def test_get_latest_raw_log_path_reads_device_fact_path(tmp_path):
    repository = make_repository(tmp_path)
    repository.upsert_device_fact(
        {
            "device_uuid": "device-1",
            "sysname": "SW1",
            "raw_log_path": str(tmp_path / "raw.log"),
            "collected_at": "2026-06-13T10:00:00",
            "updated_at": "2026-06-13T10:00:00",
        }
    )

    assert repository.get_latest_raw_log_path("device-1") == str(tmp_path / "raw.log")
    assert repository.get_latest_raw_log_path("missing") is None


def test_replace_device_interfaces_replaces_only_target_device(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces("device-1", [{"interface_name": "GE1/0/1"}, {"interface_name": "GE1/0/2"}])
    repository.replace_device_interfaces("device-2", [{"interface_name": "GE1/0/9"}])

    repository.replace_device_interfaces(
        "device-1",
        [{"interface_name": "GE1/0/3", "link_status": "up", "interface_type": "L3", "port_status": "route", "pvid": "1"}],
    )

    device_1_interfaces = repository.list_device_interfaces("device-1")
    assert [item["interface_name"] for item in device_1_interfaces] == ["GE1/0/3"]
    assert device_1_interfaces[0]["link_status"] == "up"
    assert device_1_interfaces[0]["interface_type"] == "L3"
    assert device_1_interfaces[0]["port_status"] == "route"
    assert device_1_interfaces[0]["pvid"] == "1"
    assert [item["interface_name"] for item in repository.list_device_interfaces("device-2")] == ["GE1/0/9"]


def test_bulk_current_fact_reads_match_per_device_reads(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces(
        "device-1",
        [{"interface_name": "GE1/0/10"}, {"interface_name": "GE1/0/2"}],
    )
    repository.replace_device_interfaces(
        "device-2", [{"interface_name": "GE1/0/9"}]
    )
    repository.replace_optical_modules(
        "device-1", [{"interface_name": "GE1/0/2", "rx_power": "-3.2 dBm"}]
    )
    repository.replace_optical_modules(
        "device-2", [{"interface_name": "GE1/0/9", "rx_power": "-9.9 dBm"}]
    )
    repository.replace_lldp_neighbors(
        "device-1",
        [{"local_interface": "GE1/0/2", "neighbor_sysname": "AP-2"}],
    )
    repository.replace_lldp_neighbors(
        "device-2",
        [{"local_interface": "GE1/0/9", "neighbor_sysname": "AP-9"}],
    )

    device_ids = ["device-1", "device-2", "missing"]
    assert repository.list_device_interfaces_for_uuids(device_ids) == {
        device_id: repository.list_device_interfaces(device_id)
        for device_id in device_ids
    }
    assert repository.list_optical_modules_for_uuids(device_ids) == {
        device_id: repository.list_optical_modules(device_id)
        for device_id in device_ids
    }
    assert repository.list_lldp_neighbors_for_uuids(device_ids) == {
        device_id: repository.list_lldp_neighbors(device_id)
        for device_id in device_ids
    }


def test_zte_interface_semantics_are_persisted_to_current_without_initial_history(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces(
        "device-1",
        [
            {
                "interface_name": "gei-0/3/0/6",
                "link_status": "PHYSICAL_DOWN",
                "admin_status": "up",
                "physical_status": "down",
                "protocol_status": "down",
                "media_attribute": "optical",
                "media_type": "optical",
                "category": "physical",
                "interface_type": None,
                "port_status": "hybrid",
                "port_mode": "hybrid",
                "pvid": "71",
                "native_vlan": "71",
                "tagged_vlans": ["201"],
                "untagged_vlans": [],
                "pvid_source": "show_running_config_switchvlan",
                "pvid_verified": True,
                "vlan_config_status": "current",
                "vlan_config_collected_at": "2026-07-28T00:00:00Z",
                "vlan_warnings": [],
            }
        ],
    )

    current = repository.list_device_interfaces("device-1")[0]
    assert repository.list_interface_history("device-1", "gei-0/3/0/6") == []
    for row in (current,):
        assert row["admin_status"] == "up"
        assert row["physical_status"] == "down"
        assert row["protocol_status"] == "down"
        assert row["media_attribute"] == "optical"
        assert row["media_type"] == "optical"
        assert row["category"] == "physical"
        assert row["port_status"] == "hybrid"
        assert row["port_mode"] == "hybrid"
        assert row["pvid"] == "71"
        assert row["native_vlan"] == "71"
        assert row["tagged_vlans"] == '["201"]'
        assert row["untagged_vlans"] == "[]"
        assert row["pvid_source"] == "show_running_config_switchvlan"
        assert row["pvid_verified"] == 1


def test_empty_or_failed_interface_snapshot_preserves_previous_rows(
    tmp_path,
    monkeypatch,
):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces(
        "device-1",
        [{"interface_name": "gei-0/3/0/2", "link_status": "UP"}],
    )

    with pytest.raises(ValueError, match="接口快照为空"):
        repository.replace_device_interfaces("device-1", [])
    assert repository.list_device_interfaces("device-1")[0]["link_status"] == "UP"

    def fail_insert(*_args, **_kwargs):
        raise RuntimeError("simulated insert failure")

    monkeypatch.setattr(
        "netconsole.repositories.device_fact_repository.upsert_interface_current_and_history",
        fail_insert,
    )
    with pytest.raises(RuntimeError, match="simulated insert failure"):
        repository.replace_device_interfaces(
            "device-1",
            [{"interface_name": "gei-0/3/0/6", "link_status": "PHYSICAL_DOWN"}],
        )
    assert repository.list_device_interfaces("device-1")[0]["interface_name"] == "gei-0/3/0/2"


def test_device_interfaces_use_logical_interface_sort(tmp_path):
    repository = make_repository(tmp_path)

    repository.replace_device_interfaces(
        "device-1",
        [
            {"interface_name": "GigabitEthernet1/0/10"},
            {"interface_name": "GigabitEthernet1/0/2"},
            {"interface_name": "GigabitEthernet1/0/1"},
        ],
    )

    assert [item["interface_name"] for item in repository.list_device_interfaces("device-1")] == [
        "GigabitEthernet1/0/1",
        "GigabitEthernet1/0/2",
        "GigabitEthernet1/0/10",
    ]


def test_device_interface_paging_sorts_complete_filtered_result_before_slicing(
    tmp_path,
):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces(
        "device-1",
        [
            {"interface_name": f"gei-0/3/0/{index}", "media_type": "optical"}
            for index in range(100, 0, -1)
        ],
    )

    first_page, first_total = repository.list_device_interfaces_page(
        "device-1", media_type="optical", limit=50, offset=0
    )
    second_page, second_total = repository.list_device_interfaces_page(
        "device-1", media_type="optical", limit=50, offset=50
    )

    assert first_total == second_total == 100
    assert [item["interface_name"] for item in [*first_page, *second_page]] == [
        f"gei-0/3/0/{index}" for index in range(1, 101)
    ]


def test_list_interface_history_orders_by_collected_at_desc(tmp_path):
    repository = make_repository(tmp_path)
    repository.append_interface_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T09:00:00", "link_status": "OLD"})
    repository.append_interface_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T10:00:00", "link_status": "MIDDLE"})
    repository.append_interface_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T11:00:00", "link_status": "NEW"})

    assert [item["link_status"] for item in repository.list_interface_history("device-1", "GE1/0/1")] == ["NEW", "MIDDLE"]


def test_interface_history_records_only_up_down_changes_and_keeps_ten(tmp_path):
    repository = make_repository(tmp_path)
    for sequence in range(20):
        repository.replace_device_interfaces(
            "device-1",
            [
                {
                    "interface_name": "GE1/0/1",
                    "link_status": "UP" if sequence % 2 == 0 else "DOWN",
                    "collected_at": f"2026-08-01T10:{sequence:02d}:00",
                }
            ],
        )

    history = repository.list_interface_history("device-1", "GE1/0/1")
    assert len(history) == 10
    assert history[0]["link_status"] == "DOWN"
    with repository.database.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM device_interfaces_history"
        ).fetchone()[0] == 10


def test_replace_and_list_optical_modules(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_optical_modules("device-1", [{"interface_name": "GE1/0/2", "rx_power": "-3.2 dBm"}])
    repository.replace_optical_modules("device-2", [{"interface_name": "GE1/0/9", "rx_power": "-9.9 dBm"}])

    repository.replace_optical_modules(
        "device-1",
        [
            {
                "interface_name": "GE1/0/1",
                "rx_power": "-3.1 dBm",
                "tx_power": "-2.8 dBm",
                "temperature": "38 C",
                "voltage": "3.3 V",
                "bias_current": "6.1 mA",
                "module_model": "SFP-GE-LX-SM1310",
                "module_serial_number": "OPT-1",
                "module_vendor": "H3C",
                "wavelength": "1310 nm",
                "transmission_distance": "10 km",
                "connector_type": "LC",
                "status": "normal",
            }
        ],
    )

    modules = repository.list_optical_modules("device-1")
    assert len(modules) == 2
    latest = next(item for item in modules if item["interface_name"] == "GE1/0/1")
    assert latest["rx_power"] == "-3.1 dBm"
    assert latest["module_serial_number"] == "OPT-1"
    assert repository.list_optical_modules("device-2")[0]["interface_name"] == "GE1/0/9"


def test_optical_modules_use_logical_interface_sort(tmp_path):
    repository = make_repository(tmp_path)

    repository.replace_optical_modules(
        "device-1",
        [{"interface_name": "GigabitEthernet1/0/10"}, {"interface_name": "GigabitEthernet1/0/2"}],
    )

    assert [item["interface_name"] for item in repository.list_optical_modules("device-1")] == [
        "GigabitEthernet1/0/2",
        "GigabitEthernet1/0/10",
    ]


def test_optical_module_paging_uses_natural_order_before_slicing(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_optical_modules(
        "device-1",
        [
            {
                "interface_name": f"gei-0/3/0/{index}",
                "status": "normal" if index % 2 else "no_light",
            }
            for index in range(20, 0, -1)
        ],
    )

    first_page, first_total = repository.list_optical_modules_page(
        "device-1", limit=9, offset=0
    )
    second_page, second_total = repository.list_optical_modules_page(
        "device-1", limit=11, offset=9
    )
    bounded, bounded_total, truncated = repository.list_optical_modules_bounded(
        "device-1", limit=20
    )

    expected = [f"gei-0/3/0/{index}" for index in range(1, 21)]
    assert first_total == second_total == bounded_total == 20
    assert [item["interface_name"] for item in [*first_page, *second_page]] == expected
    assert [item["interface_name"] for item in bounded] == expected
    assert truncated is False


def test_list_optical_history_orders_by_collected_at_desc(tmp_path):
    repository = make_repository(tmp_path)
    repository.append_optical_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T09:00:00", "rx_power": "-3.45 dBm"})
    repository.append_optical_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T10:00:00", "rx_power": "-3.30 dBm"})
    repository.append_optical_history({"device_uuid": "device-1", "interface_name": "GE1/0/1", "collected_at": "2026-06-13T11:00:00", "rx_power": "-3.21 dBm"})

    assert [item["rx_power"] for item in repository.list_optical_history("device-1", "GE1/0/1")] == ["-3.21 dBm", "-3.30 dBm", "-3.45 dBm"]


def test_list_optical_history_for_uuids_reads_multiple_devices(tmp_path):
    repository = make_repository(tmp_path)
    repository.append_optical_history(
        {
            "device_uuid": "device-1",
            "interface_name": "GE1/0/1",
            "collected_at": "2026-06-13T10:00:00",
            "rx_power": "-3.30 dBm",
        }
    )
    repository.append_optical_history(
        {
            "device_uuid": "device-1",
            "interface_name": "GE1/0/1",
            "collected_at": "2026-06-13T10:01:00",
            "rx_power": "-3.31 dBm",
        }
    )
    repository.append_optical_history(
        {
            "device_uuid": "device-2",
            "interface_name": "GE1/0/2",
            "collected_at": "2026-06-13T11:00:00",
            "rx_power": "-4.40 dBm",
        }
    )
    repository.append_optical_history(
        {
            "device_uuid": "device-2",
            "interface_name": "GE1/0/2",
            "collected_at": "2026-06-13T11:01:00",
            "rx_power": "-4.41 dBm",
        }
    )

    rows = repository.list_optical_history_for_uuids(["device-2", "device-1"])

    assert rows["device-1"][0]["rx_power"] == "-3.31 dBm"
    assert rows["device-2"][0]["rx_power"] == "-4.41 dBm"


def test_collected_optical_module_keeps_current_and_previous_state_without_sample_history(tmp_path):
    repository = make_repository(tmp_path)

    def save(**values):
        repository.replace_optical_modules(
            "device-1",
            [{"interface_name": "GE1/0/1", **values}],
        )

    save(
        rx_power="-10.00 dBm",
        tx_power="-4.00 dBm",
        module_serial_number="S1",
        status="normal",
        collected_at="2026-08-01T10:00:00",
    )
    save(
        rx_power="-10.19 dBm",
        tx_power="-4.19 dBm",
        module_serial_number="S1",
        status="normal",
        collected_at="2026-08-01T10:01:00",
    )
    save(
        rx_power="-10.20 dBm",
        tx_power="-4.20 dBm",
        module_serial_number="S1",
        status="normal",
        collected_at="2026-08-01T10:02:00",
    )
    save(
        rx_power="-10.20 dBm",
        tx_power="-4.20 dBm",
        module_serial_number="S2",
        status="normal",
        collected_at="2026-08-01T10:03:00",
    )
    save(
        module_serial_number=None,
        status="no_module",
        collected_at="2026-08-01T10:04:00",
    )
    save(
        module_serial_number="S3",
        status="normal",
        collected_at="2026-08-01T10:05:00",
    )

    assert repository.list_optical_history("device-1", "GE1/0/1") == []
    current = repository.get_optical_module("device-1", "GE1/0/1")
    assert current["module_serial_number"] == "S3"
    assert current["previous_collected_at"] == "2026-08-01T10:03:00"
    assert '"module_serial_number":"S3"' in current["state_json"]
    assert current["last_seen_at"] == "2026-08-01T10:05:00"


def test_repeated_optical_samples_do_not_create_history_and_out_of_order_is_ignored(tmp_path):
    repository = make_repository(tmp_path)

    for index in range(14):
        repository.replace_optical_modules(
            "device-1",
            [{
                "interface_name": "GE1/0/1",
                "rx_power": "-8.00 dBm" if index < 13 else "-7.00 dBm",
                "status": "normal",
                "collected_at": f"2026-08-01T10:{index:02d}:00",
            }],
        )

    history = repository.list_object_history_page(
        "optical", "device-1", "GE1/0/1", limit=20
    )
    assert history == []
    assert repository.count_object_history("optical", "device-1", "GE1/0/1") == 0
    current = repository.get_optical_module("device-1", "GE1/0/1")
    assert current["rx_power"] == "-7.00 dBm"
    assert current["previous_collected_at"] == "2026-08-01T10:12:00"

    reopened = make_repository(tmp_path)
    persisted = reopened.list_object_history_page(
        "optical", "device-1", "GE1/0/1", limit=20
    )
    assert persisted == []
    assert reopened.get_optical_module("device-1", "GE1/0/1")["rx_power"] == "-7.00 dBm"


def test_optical_module_absence_preserves_last_measurement_and_rejects_late_samples(tmp_path):
    repository = make_repository(tmp_path)
    sample = {
        "interface_name": "GE1/0/1",
        "rx_power": "-10.00 dBm",
        "tx_power": "-4.00 dBm",
        "status": "normal",
        "collected_at": "2026-08-01T10:00:00",
    }
    repository.replace_optical_modules("device-1", [sample])
    repository.replace_optical_modules("device-1", [{
        "interface_name": "GE1/0/1",
        "status": "no_module",
        "collected_at": "2026-08-01T10:02:00",
    }])
    repository.replace_optical_modules(
        "device-1", [{**sample, "collected_at": "2026-08-01T10:01:00"}]
    )
    [current] = repository.list_optical_modules("device-1")
    assert current["status"] == "no_module"
    assert current["rx_power"] == sample["rx_power"]
    assert current["tx_power"] == sample["tx_power"]
    assert current["collected_at"] == sample["collected_at"]
    assert current["last_seen_at"] == "2026-08-01T10:02:00"


def test_replace_lldp_neighbors_replaces_only_target_device(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_lldp_neighbors("device-1", [{"local_interface": "GE1/0/1", "neighbor_sysname": "OLD"}])
    repository.replace_lldp_neighbors("device-2", [{"local_interface": "GE1/0/9", "neighbor_sysname": "OTHER"}])

    repository.replace_lldp_neighbors("device-1", [{"local_interface": "GE1/0/2", "neighbor_sysname": "NEW"}])

    neighbors = repository.list_lldp_neighbors("device-1")
    assert [(item["local_interface"], item["neighbor_sysname"]) for item in neighbors] == [("GE1/0/1", "OLD"), ("GE1/0/2", "NEW")]
    assert repository.list_lldp_neighbors("device-2")[0]["neighbor_sysname"] == "OTHER"


def test_lldp_neighbor_change_and_empty_partial_snapshot_preserve_last_neighbor(tmp_path, monkeypatch):
    repository = make_repository(tmp_path)
    monkeypatch.setattr(repository, "_now", lambda: "2026-08-01T10:02:00")
    repository.replace_lldp_neighbors(
        "device-1",
        [{
            "local_interface": "GE1/0/1",
            "neighbor_sysname": "SW-B",
            "collected_at": "2026-08-01T10:00:00",
        }],
        preserve_existing=False,
    )
    repository.replace_lldp_neighbors(
        "device-1",
        [{
            "local_interface": "GE1/0/1",
            "neighbor_sysname": "SW-C",
            "collected_at": "2026-08-01T10:01:00",
        }],
        preserve_existing=False,
    )
    repository.replace_lldp_neighbors(
        "device-1",
        [],
        preserve_existing=False,
    )
    repository.replace_lldp_neighbors(
        "device-1",
        [{
            "local_interface": "GE1/0/1",
            "neighbor_sysname": "SW-B",
            "collected_at": "2026-08-01T10:03:00",
        }],
        preserve_existing=False,
    )

    history = repository.list_lldp_history("device-1", "GE1/0/1")
    assert len(history) == 2
    assert [row["neighbor_sysname"] for row in history] == ["SW-B", "SW-C"]
    current = repository.list_lldp_neighbors("device-1")[0]
    assert current["neighbor_sysname"] == "SW-B"
    assert current["neighbor_present"] == 1


def test_replace_lldp_neighbors_preserves_ports_missing_from_partial_collect(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_lldp_neighbors(
        "device-1",
        [
            {"local_interface": "GigabitEthernet1/0/1", "neighbor_mac": "0000-0000-0001"},
            {"local_interface": "GigabitEthernet1/0/2", "neighbor_mac": "0000-0000-0002"},
            {"local_interface": "GigabitEthernet1/0/3", "neighbor_mac": "0000-0000-0003"},
        ],
    )

    repository.replace_lldp_neighbors(
        "device-1",
        [
            {"local_interface": "GE1/0/1", "neighbor_mac": "0000-0000-0011"},
            {"local_interface": "GE1/0/2", "neighbor_mac": "0000-0000-0022"},
        ],
    )

    neighbors = repository.list_lldp_neighbors("device-1")
    assert [item["neighbor_mac"] for item in neighbors] == ["0000-0000-0011", "0000-0000-0022", "0000-0000-0003"]
    assert len(repository.list_lldp_history("device-1", "GE1/0/1")) == 1


def test_complete_lldp_snapshot_records_missing_and_recovery_without_erasing_last_neighbor(tmp_path, monkeypatch):
    repository = make_repository(tmp_path)
    clock = {"now": "2026-08-01T10:01:00"}
    monkeypatch.setattr(repository, "_now", lambda: clock["now"])
    neighbor = {
        "local_interface": "GE1/0/1",
        "chassis_type": "mac",
        "chassis_id": "00:11:22:33:44:55",
        "neighbor_mac": "00:11:22:33:44:55",
        "neighbor_sysname": "SW-B",
        "neighbor_interface": "GE1/0/8",
        "collected_at": "2026-08-01T10:00:00",
    }
    repository.replace_lldp_neighbors("device-1", [neighbor])

    clock["now"] = "2026-08-01T10:02:00"
    repository.replace_lldp_neighbors("device-1", [], complete_snapshot=False)
    assert repository.list_lldp_neighbors("device-1")[0]["neighbor_present"] == 1

    repository.replace_lldp_neighbors("device-1", [], complete_snapshot=True)
    missing = repository.list_lldp_neighbors("device-1")[0]
    assert missing["neighbor_present"] == 0
    assert missing["neighbor_sysname"] == "SW-B"
    assert missing["neighbor_interface"] == "GE1/0/8"
    assert missing["last_seen_at"] == "2026-08-01T10:00:00"
    assert missing["first_missing_at"] == "2026-08-01T10:02:00"

    clock["now"] = "2026-08-01T10:03:00"
    repository.replace_lldp_neighbors("device-1", [], complete_snapshot=True)
    assert len(repository.list_lldp_history("device-1", "GE1/0/1")) == 1

    clock["now"] = "2026-08-01T10:04:00"
    repository.replace_lldp_neighbors(
        "device-1", [{**neighbor, "collected_at": clock["now"]}], complete_snapshot=True
    )
    recovered = make_repository(tmp_path).list_lldp_neighbors("device-1")[0]
    assert recovered["neighbor_present"] == 1
    assert recovered["neighbor_sysname"] == "SW-B"
    assert recovered["recovered_at"] == "2026-08-01T10:04:00"
    assert recovered["first_missing_at"] == ""
    assert [item["change_kind"] for item in repository.list_lldp_history("device-1", "GE1/0/1")] == [
        "recovered", "missing"
    ]

    clock["now"] = "2026-08-01T10:05:00"
    repository.replace_lldp_neighbors("device-1", [], complete_snapshot=True)
    assert [item["change_kind"] for item in repository.list_lldp_history("device-1", "GE1/0/1")] == [
        "missing", "recovered", "missing"
    ]


def test_replace_lldp_neighbors_matches_spaced_interface_name(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_lldp_neighbors(
        "device-1",
        [
            {
                "local_interface": "GigabitEthernet2/0/16",
                "neighbor_mac": "0000-0000-0001",
            }
        ],
    )

    repository.replace_lldp_neighbors(
        "device-1",
        [
            {
                "local_interface": "GigabitEthernet 2/0/16",
                "neighbor_mac": "0000-0000-0016",
            }
        ],
    )

    neighbors = repository.list_lldp_neighbors("device-1")
    assert len(neighbors) == 1
    assert neighbors[0]["neighbor_mac"] == "0000-0000-0016"


def test_lldp_neighbors_use_logical_local_interface_sort(tmp_path):
    repository = make_repository(tmp_path)

    repository.replace_lldp_neighbors(
        "device-1",
        [{"local_interface": "GE1/0/10", "neighbor_sysname": "B"}, {"local_interface": "GE1/0/2", "neighbor_sysname": "A"}],
    )

    assert [item["local_interface"] for item in repository.list_lldp_neighbors("device-1")] == ["GE1/0/2", "GE1/0/10"]


def test_lldp_paging_uses_compound_natural_order_and_stable_id(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_lldp_neighbors(
        "device-1",
        [
            {
                "local_interface": "gei-0/3/0/10",
                "neighbor_sysname": "SW1",
                "neighbor_interface": "GigabitEthernet1/0/1",
            },
            {
                "local_interface": "gei-0/3/0/2",
                "neighbor_sysname": "AP10",
                "neighbor_interface": "GigabitEthernet1/0/1",
            },
            {
                "local_interface": "gei-0/3/0/2",
                "neighbor_sysname": "AP2",
                "neighbor_interface": "GigabitEthernet1/0/10",
            },
            {
                "local_interface": "gei-0/3/0/2",
                "neighbor_sysname": "AP2",
                "neighbor_interface": "GigabitEthernet1/0/2",
            },
            {
                "local_interface": "",
                "neighbor_sysname": "unknown",
                "neighbor_interface": "GigabitEthernet1/0/1",
            },
        ],
        preserve_existing=False,
    )

    first_page, total = repository.list_lldp_neighbors_page(
        "device-1", limit=2, offset=0
    )
    second_page, _ = repository.list_lldp_neighbors_page(
        "device-1", limit=3, offset=2
    )
    ordered = [*first_page, *second_page]

    assert total == 5
    assert [
        (row["local_interface"], row["neighbor_sysname"], row["neighbor_interface"])
        for row in ordered
    ] == [
        ("gei-0/3/0/2", "AP2", "GigabitEthernet1/0/2"),
        ("gei-0/3/0/2", "AP2", "GigabitEthernet1/0/10"),
        ("gei-0/3/0/2", "AP10", "GigabitEthernet1/0/1"),
        ("gei-0/3/0/10", "SW1", "GigabitEthernet1/0/1"),
        ("", "unknown", "GigabitEthernet1/0/1"),
    ]
    assert [row["id"] for row in ordered] == [
        row["id"]
        for row in repository.list_lldp_neighbors_page(
            "device-1", limit=5, offset=0
        )[0]
    ]


def test_device_detail_custom_sort_is_global_and_cancel_can_restore_default(tmp_path):
    repository = make_repository(tmp_path)
    repository.replace_device_interfaces(
        "device-1",
        [
            {"interface_name": "GE1/0/10", "description": "A"},
            {"interface_name": "GE1/0/2", "description": "C"},
            {"interface_name": "GE1/0/1", "description": "B"},
        ],
    )

    custom, _ = repository.list_device_interfaces_page(
        "device-1",
        sort_by="description",
        sort_order="desc",
        limit=2,
        offset=0,
    )
    default, _ = repository.list_device_interfaces_page(
        "device-1",
        sort_by="interface_name",
        sort_order="asc",
        limit=3,
        offset=0,
    )

    assert [row["interface_name"] for row in custom] == ["GE1/0/2", "GE1/0/1"]
    assert [row["interface_name"] for row in default] == [
        "GE1/0/1",
        "GE1/0/2",
        "GE1/0/10",
    ]


def test_list_lldp_history_orders_by_collected_at_desc(tmp_path):
    repository = make_repository(tmp_path)
    repository.append_lldp_history({"device_uuid": "device-1", "local_interface": "GE1/0/1", "collected_at": "2026-06-13T09:00:00", "neighbor_sysname": "OLD"})
    repository.append_lldp_history({"device_uuid": "device-1", "local_interface": "GE1/0/1", "collected_at": "2026-06-13T10:00:00", "neighbor_sysname": "MIDDLE"})
    repository.append_lldp_history({"device_uuid": "device-1", "local_interface": "GE1/0/1", "collected_at": "2026-06-13T11:00:00", "neighbor_sysname": "NEW"})

    assert [item["neighbor_sysname"] for item in repository.list_lldp_history("device-1", "GE1/0/1")] == ["NEW", "MIDDLE"]


def test_create_collect_run_can_be_read(tmp_path):
    repository = make_repository(tmp_path)

    created = repository.create_collect_run({"collect_type": "device_facts", "status": "success"})

    fetched = repository.get_collect_run(created["collect_run_uuid"])
    assert fetched["collect_type"] == "device_facts"
    assert fetched["status"] == "success"


def test_get_collect_runs_reads_multiple_attempts(tmp_path):
    repository = make_repository(tmp_path)
    first = repository.create_collect_run({"collect_type": "trackside_switch_optical", "status": "failed"})
    second = repository.create_collect_run({"collect_type": "trackside_switch_optical", "status": "success"})

    attempts = repository.get_collect_runs([
        first["collect_run_uuid"],
        second["collect_run_uuid"],
        "missing",
    ])

    assert attempts[first["collect_run_uuid"]]["status"] == "failed"
    assert attempts[second["collect_run_uuid"]]["status"] == "success"
    assert "missing" not in attempts


def test_recover_orphaned_collect_runs_only_terminalizes_stale_running_rows(tmp_path):
    repository = make_repository(tmp_path)
    stale = repository.create_collect_run(
        {
            "collect_type": "device_details",
            "status": "running",
            "started_at": "2026-09-20T09:00:00",
        }
    )
    recent = repository.create_collect_run(
        {
            "collect_type": "device_details",
            "status": "running",
            "started_at": "2026-09-20T10:59:00",
        }
    )
    successful = repository.create_collect_run(
        {
            "collect_type": "device_details",
            "status": "success",
            "started_at": "2026-09-20T09:00:00",
        }
    )
    terminal_runs = {
        status: repository.create_collect_run(
            {
                "collect_type": "device_details",
                "status": status,
                "started_at": "2026-09-20T09:00:00",
                "ended_at": "2026-09-20T09:30:00",
                "error_message": f"existing-{status}",
            }
        )
        for status in ("failed", "partial_success", "cancelled")
    }
    before_runs = {
        run["collect_run_uuid"]: run
        for run in [stale, recent, successful, *terminal_runs.values()]
    }

    recovered = repository.recover_orphaned_collect_runs(
        stale_before="2026-09-20T10:00:00",
    )

    assert [item["collect_run_uuid"] for item in recovered] == [stale["collect_run_uuid"]]
    assert repository.get_collect_run(stale["collect_run_uuid"])["status"] == "failed"
    assert repository.get_collect_run(recent["collect_run_uuid"])["status"] == "running"
    assert repository.get_collect_run(successful["collect_run_uuid"])["status"] == "success"
    for status, run in terminal_runs.items():
        assert repository.get_collect_run(run["collect_run_uuid"]) == run

    after_runs = {
        run_uuid: repository.get_collect_run(run_uuid)
        for run_uuid in before_runs
    }
    for run_uuid, before in before_runs.items():
        after = after_runs[run_uuid]
        if run_uuid != stale["collect_run_uuid"]:
            assert after == before
            continue
        assert {
            key: after[key]
            for key in before
            if key not in {"status", "ended_at", "error_message"}
        } == {
            key: before[key]
            for key in before
            if key not in {"status", "ended_at", "error_message"}
        }
        assert after["status"] == "failed"
        assert after["ended_at"]
        assert after["error_message"] == "启动恢复：采集运行超过宽限期且未完成"

    assert repository.recover_orphaned_collect_runs(
        stale_before="2026-09-20T10:00:00",
    ) == []


def test_recover_orphaned_collect_runs_does_not_overwrite_a_concurrent_terminal_update(
    tmp_path, monkeypatch
):
    repository = make_repository(tmp_path)
    run = repository.create_collect_run(
        {
            "collect_type": "device_details",
            "status": "running",
            "started_at": "2026-09-20T09:00:00",
        }
    )
    original_connect = repository.database.connect
    raced = False
    owned_connections = []

    class RacingConnection:
        def __init__(self, connection):
            self._connection = connection

        def __enter__(self):
            self._connection.__enter__()
            return self

        def __exit__(self, *args):
            return self._connection.__exit__(*args)

        def execute(self, sql, parameters=()):
            nonlocal raced
            if sql.lstrip().startswith("UPDATE collect_runs") and not raced:
                raced = True
                with closing(original_connect()) as competing:
                    competing.execute(
                        """
                        UPDATE collect_runs
                        SET status = 'success', ended_at = ?, error_message = ?
                        WHERE collect_run_uuid = ? AND status = 'running'
                        """,
                        ("2026-09-20T11:00:00", "worker-completed", run["collect_run_uuid"]),
                    )
                    competing.commit()
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def racing_connect():
        connection = original_connect()
        owned_connections.append(connection)
        return RacingConnection(connection)

    monkeypatch.setattr(repository.database, "connect", racing_connect)

    try:
        assert repository.recover_orphaned_collect_runs(
            stale_before="2026-09-20T10:00:00",
        ) == []
        assert raced
        assert repository.get_collect_run(run["collect_run_uuid"]) == {
            **run,
            "status": "success",
            "ended_at": "2026-09-20T11:00:00",
            "error_message": "worker-completed",
        }
    finally:
        for connection in owned_connections:
            connection.close()
