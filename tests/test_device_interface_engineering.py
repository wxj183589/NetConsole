from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_interface_engineering_repository import (
    DeviceInterfaceEngineeringRepository,
)
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.rail_device_engineering_repository import save_device_engineering
from netconsole.services.interface_engineering_scope import resolve_interface_engineering_scope
from netconsole.services.trackside_ap_business import is_trackside_ap_interface


def test_interface_scope_is_field_level_and_inherits_device_changes():
    inherited = resolve_interface_engineering_scope(
        device_project_phase="phase_1",
        device_debugging_status="included",
        device_collect_enabled=True,
    )
    assert inherited["project_phase"] == "phase_1"
    assert inherited["collect_enabled"] is True
    assert inherited["project_phase_source"] == "inherited"

    overridden = resolve_interface_engineering_scope(
        device_project_phase="phase_1",
        device_debugging_status="included",
        device_collect_enabled=True,
        override={"project_phase_override": "phase_2", "collect_enabled_override": 0},
    )
    assert overridden["project_phase"] == "phase_2"
    assert overridden["collect_enabled"] is False
    assert overridden["debugging_status"] == "included"
    assert overridden["debugging_status_source"] == "inherited"

    changed_device = resolve_interface_engineering_scope(
        device_project_phase="phase_3",
        device_debugging_status="excluded",
        device_collect_enabled=False,
        override={"project_phase_override": "phase_2", "collect_enabled_override": 0},
    )
    assert changed_device["project_phase"] == "phase_2"
    assert changed_device["debugging_status"] == "excluded"
    assert changed_device["collect_enabled"] is False


def test_interface_override_is_persisted_without_mutating_collected_snapshot(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    devices = DeviceRepository(database)
    device = devices.create(
        Device(
            name="SW-01",
            primary_address="192.0.2.10",
            project_phase="phase_1",
            work_scope_status="included",
        )
    )
    facts = DeviceFactRepository(database)
    facts.replace_device_interfaces(
        str(device.device_uuid),
        [{"interface_name": "GigabitEthernet1/0/1", "description": "AP"}],
    )
    repository = DeviceInterfaceEngineeringRepository(database)
    repository.save_override(
        device_uuid=str(device.device_uuid),
        interface_name="GE1/0/1",
        project_phase_override="phase_2",
        collect_enabled_override=False,
        reason="一期交换机端口不纳入二期采集",
    )

    row = facts.list_device_interfaces(str(device.device_uuid))[0]
    scope = row["engineering_scope"]
    assert row["description"] == "AP"
    assert scope["project_phase"] == "phase_2"
    assert scope["collect_enabled"] is False
    assert scope["project_phase_source"] == "custom"
    assert scope["collect_enabled_source"] == "custom"

    with database.connect() as conn:
        save_device_engineering(conn, str(device.device_uuid), "demo", project_phase="phase_3")
        conn.commit()
    inherited_row = facts.list_device_interfaces(str(device.device_uuid))[0]
    assert inherited_row["engineering_scope"]["project_phase"] == "phase_2"
    assert inherited_row["engineering_scope"]["collect_enabled"] is False


def test_trackside_ap_scope_excludes_interface_when_collection_override_is_disabled():
    interface = {
        "interface_name": "GigabitEthernet1/0/1",
        "interface_type": "L2",
        "pvid": "100",
        "engineering_scope": {
            "collect_enabled": False,
            "debugging_status": "included",
        },
    }
    device = Device(name="SW-01", primary_address="192.0.2.10", station="站点")
    assert is_trackside_ap_interface(device, interface)[0] is False
