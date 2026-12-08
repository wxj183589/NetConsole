from __future__ import annotations

import inspect
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from netconsole.backend.api import device_management_router
from netconsole.backend.api.main import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware, create_app
from netconsole.core.database import Database, DatabaseMaintenanceRequiredError
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.device import Device
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.job_center.task_application_service import TaskApplicationService


class _CapturingAdapter:
    def __init__(self, tasks: TaskApplicationService) -> None:
        self.tasks = tasks
        self.jobs = []

    def start_job(self, job, **_kwargs) -> str:
        self.jobs.append(job)
        return self.tasks.prepare(job).job.job_id


def _client(
    tmp_path: Path,
    *,
    device_type: str = "SW",
    device_name: str = "SW-API",
    device_vendor: str = "H3C",
):
    project_root = Path(__file__).parents[1]
    paths = PathResolver(app_root=project_root, data_root=tmp_path / "runtime")
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    device = DeviceRepository(database).create(
        Device(
            name=device_name,
            primary_address="192.0.2.50",
            device_vendor=device_vendor,
            device_type=device_type,
            ssh_password="api-secret",
        )
    )
    facts = DeviceFactRepository(database)
    facts.upsert_device_fact(
        {
            "device_uuid": str(device.device_uuid),
            "sysname": "SW-API",
            "software_version": "H3C Comware Software, Version 7.1.070",
            "vendor": "H3C",
            "raw_log_path": "C:\\private\\device.log",
            "collected_at": "2026-07-19T10:00:00",
            "updated_at": "2026-07-19T10:00:00",
        }
    )
    facts.replace_device_interfaces(
        str(device.device_uuid),
        [
            {
                "interface_name": "GE1/0/1",
                "link_status": "UP",
                "admin_status": "up",
                "physical_status": "up",
                "protocol_status": "up",
                "media_type": "optical",
                "category": "physical",
                "port_status": "hybrid",
                "port_mode": "hybrid",
                "pvid": "71",
                "native_vlan": "71",
                "tagged_vlans": ["201"],
                "untagged_vlans": [],
                "pvid_source": "show_running_config_switchvlan",
                "pvid_verified": True,
                "vlan_config_status": "current",
                "vlan_warnings": [],
                "last_change": "2026-07-19T09:59:00",
                "input_rate": 100.0,
                "output_rate": 200.0,
                "input_errors": 1,
                "output_errors": 2,
                "crc_errors": 3,
            },
            {"interface_name": "GE1/0/2", "link_status": "DOWN"},
        ],
    )
    facts.replace_lldp_neighbors(
        str(device.device_uuid),
        [
            {
                "local_interface": "GE1/0/1",
                "neighbor_sysname": "AP-API",
                "chassis_id": "02aa.bbcc.0001",
                "ttl": 120,
                "pvid": 71,
                "port_description": "Test AP uplink",
                "capabilities": "bridge router",
                "model": "legacy-private-model",
            }
        ],
    )
    facts.replace_optical_modules(
        str(device.device_uuid),
        [{"interface_name": "GE1/0/1", "status": "no_light"}],
    )
    tasks = TaskApplicationService(
        paths=paths, site_name="demo", reconcile_on_start=False
    )
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=tasks,
        frontend_dist=tmp_path / "missing-web-dist",
    )
    for feature_id in ("module.devices", "capability.devices.collect"):
        current = dict(app.state.feature_gate.features[feature_id])
        app.state.feature_gate.features[feature_id] = {
            **current,
            "enabled": True,
            "client_package": True,
        }
    adapter = _CapturingAdapter(tasks)
    app.state.device_detail_application_service.operation_service.process_adapter = adapter
    return TestClient(app), app, adapter, device


def test_lldp_incident_lifecycle_persists_manual_actions(tmp_path: Path) -> None:
    client, _app, _adapter, device = _client(tmp_path)
    device_uuid = str(device.device_uuid)
    prefix = f"/api/device-management/devices/{device_uuid}/lldp/incidents"
    paths = PathResolver(app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime")
    database = Database(paths.site_db_path("demo"))
    facts = DeviceFactRepository(database)
    neighbor = facts.list_lldp_neighbors(device_uuid)[0]

    facts.replace_lldp_neighbors(device_uuid, [], complete_snapshot=False)
    assert client.get(prefix).json()["items"] == []
    for _ in range(2):
        facts.replace_lldp_neighbors(device_uuid, [], complete_snapshot=True)
    [incident] = client.get(prefix).json()["items"]
    assert incident["status"] == "open"
    assert incident["neighbor_sysname"] == "AP-API"
    assert incident["actions"] == []
    incident_id = incident["id"]
    action_url = f"{prefix}/{incident_id}/actions"
    assert client.post(action_url, json={"action": "close", "note": " "}).status_code == 422
    wrong_device = DeviceRepository(database).create(
        Device(name="SW-OTHER", primary_address="192.0.2.51", device_vendor="H3C", device_type="SW")
    )
    wrong_prefix = f"/api/device-management/devices/{wrong_device.device_uuid}/lldp/incidents"
    assert client.post(f"{wrong_prefix}/{incident_id}/actions", json={
        "action": "processing", "note": "wrong device"
    }).status_code == 404
    processing = client.post(action_url, json={"action": "processing", "note": "检查接线"})
    assert processing.status_code == 200
    assert processing.json()["status"] == "processing"
    assert processing.json()["actions"][0]["actor_source"] == "unavailable"
    measure = client.post(action_url, json={"action": "measure", "note": "重新连接"})
    assert measure.status_code == 200

    # Reopen the same database and verify the collection-driven transition.
    database.initialize()
    facts = DeviceFactRepository(database)
    facts.replace_lldp_neighbors(device_uuid, [{**neighbor, "collected_at": None}], complete_snapshot=True)
    [recovered] = client.get(prefix).json()["items"]
    assert recovered["status"] == "recovered"
    assert recovered["recovered_at"]
    closed = client.post(action_url, json={"action": "close", "note": "已确认恢复"})
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert [action["note"] for action in closed.json()["actions"]] == ["检查接线", "重新连接", "已确认恢复"]
    assert client.post(action_url, json={"action": "close", "note": "重复关闭"}).status_code == 409
    facts.replace_lldp_neighbors(device_uuid, [], complete_snapshot=True)
    current, previous = client.get(prefix).json()["items"]
    assert current["id"] != incident_id
    assert current["status"] == "open"
    assert previous == closed.json()


def test_lldp_incident_replacement_does_not_recover_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, app, _adapter, device = _client(tmp_path)
    app.state.runtime_mode = RuntimeMode.DESKTOP
    app.add_middleware(DesktopSessionMiddleware, token="test-local-session")
    client.headers[DESKTOP_SESSION_HEADER] = "test-local-session"
    monkeypatch.setattr(device_management_router.os, "getlogin", lambda: "test-operator")
    device_uuid = str(device.device_uuid)
    prefix = f"/api/device-management/devices/{device_uuid}/lldp/incidents"
    paths = PathResolver(app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime")
    facts = DeviceFactRepository(Database(paths.site_db_path("demo")))
    original = facts.list_lldp_neighbors(device_uuid)[0]
    facts.replace_lldp_neighbors(device_uuid, [], complete_snapshot=True)
    [original_incident] = client.get(prefix).json()["items"]

    facts.replace_lldp_neighbors(
        device_uuid,
        [{**original, "chassis_id": "02aa.bbcc.0100", "collected_at": None}],
        complete_snapshot=True,
    )
    assert client.get(prefix).json()["items"] == [original_incident]
    assert not facts.list_lldp_neighbors(device_uuid)[0]["first_missing_at"]
    action_url = f"{prefix}/{original_incident['id']}/actions"
    assert client.post(action_url, json={"action": "close", "note": "临时改接"}).status_code == 200
    facts.replace_lldp_neighbors(device_uuid, [{**original, "collected_at": None}], complete_snapshot=True)
    [closed] = client.get(prefix).json()["items"]
    assert closed["status"] == "closed"
    assert closed["recovered_at"]
    assert closed["actions"][0]["actor"] == "test-operator"
    assert closed["actions"][0]["actor_source"] == "local_desktop_account"


def test_lldp_incident_upgrade_backfills_confirmed_missing_neighbor(tmp_path: Path) -> None:
    client, _app, _adapter, device = _client(tmp_path)
    device_uuid = str(device.device_uuid)
    prefix = f"/api/device-management/devices/{device_uuid}/lldp/incidents"
    paths = PathResolver(app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime")
    database = Database(paths.site_db_path("demo"))
    facts = DeviceFactRepository(database)
    facts.replace_lldp_neighbors(device_uuid, [], complete_snapshot=True)
    opened_at = facts.list_lldp_neighbors(device_uuid)[0]["first_missing_at"]

    with database.connect() as conn:
        conn.execute("DROP TABLE device_lldp_incident_actions")
        conn.execute("DROP TABLE device_lldp_incidents")
        conn.execute(
            "UPDATE schema_metadata SET value=? WHERE key='schema_version'",
            ("2026.12.08.optical_lldp_snapshots_v1",),
        )
    with pytest.raises(DatabaseMaintenanceRequiredError):
        database.initialize(startup_policy="production_safe")
    database.initialize()
    database.initialize(startup_policy="production_safe")
    [incident] = client.get(prefix).json()["items"]
    assert incident["opened_at"] == opened_at
    assert incident["status"] == "open"


def test_lldp_api_does_not_link_conflicting_verified_chassis(tmp_path: Path) -> None:
    client, _app, _adapter, device = _client(tmp_path)
    paths = PathResolver(app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime")
    database = Database(paths.site_db_path("demo"))
    devices = DeviceRepository(database)
    for index in (1, 2):
        devices.create(Device(
            name=f"PEER-{index}", primary_address=f"192.0.2.{index}",
            mac_address=f"0011-2233-510{index}", device_type="SW", device_vendor="H3C",
        ))
    facts = DeviceFactRepository(database)
    device_uuid = str(device.device_uuid)
    neighbor = {"local_interface": "GE1/0/1", "chassis_type": "local", "chassis_id": "peer"}
    facts.replace_lldp_neighbors(device_uuid, [{**neighbor, "neighbor_mac": "0011-2233-5101"}])
    facts = DeviceFactRepository(Database(database.path))
    facts.replace_lldp_neighbors(device_uuid, [{**neighbor, "neighbor_mac": "0011-2233-5102"}])
    url = f"/api/device-management/devices/{device_uuid}/lldp"
    [item] = client.get(url).json()["items"]
    assert item["neighbor_device_uuid"] is None
    assert item["association_source"] == "ambiguous"
    assert client.get(url, params={"linked_only": True}).json()["total"] == 0


def test_device_detail_lazy_api_contract_and_refresh(tmp_path: Path) -> None:
    client, _app, adapter, device = _client(tmp_path)
    prefix = f"/api/device-management/devices/{device.device_uuid}"

    overview = client.get(f"{prefix}/overview")
    interfaces = client.get(
        f"{prefix}/interfaces", params={"page": 1, "page_size": 1}
    )
    filtered_interfaces = client.get(
        f"{prefix}/interfaces",
        params={
            "status": "UP",
            "admin_status": "up",
            "physical_status": "up",
            "protocol_status": "up",
            "media_type": "optical",
        },
    )
    detail = client.get(
        f"{prefix}/interfaces/GE1%2F0%2F1"
    )
    transceivers = client.get(f"{prefix}/transceivers")
    lldp = client.get(f"{prefix}/lldp")
    tasks = client.get(f"{prefix}/tasks", params={"page_size": 1})
    config = client.get(f"{prefix}/config-snapshots")
    business = client.get(f"{prefix}/business-associations")
    refreshed = client.post(
        f"{prefix}/refresh",
        json={
            "operation_id": "device.inventory.collect",
            "idempotency_key": "api-request-0001",
        },
    )
    repeated = client.post(
        f"{prefix}/refresh",
        json={
            "operation_id": "device.inventory.collect",
            "idempotency_key": "api-request-0001",
        },
    )

    assert overview.status_code == 200
    assert overview.json()["platform_facts"]["role"] == "switch"
    assert overview.json()["visible_sections"] == [
        "overview",
        "interfaces",
        "optical",
        "lldp",
        "configuration",
        "tasks",
        "business",
    ]
    assert all(
        item["capability_id"] != "device.health.read"
        for item in overview.json()["capabilities"]
    )
    assert overview.json()["command_profile"]["risk"] == "read_only"
    assert overview.json()["task_facts"]["latest_failed_task"] is None
    assert interfaces.status_code == 200
    assert interfaces.json()["total"] == 2
    assert interfaces.json()["total_pages"] == 2
    assert interfaces.json()["items"][0]["admin_status"] == "up"
    assert interfaces.json()["items"][0]["physical_status"] == "up"
    assert interfaces.json()["items"][0]["protocol_status"] == "up"
    assert interfaces.json()["items"][0]["media_type"] == "optical"
    assert interfaces.json()["items"][0]["port_mode"] == "hybrid"
    assert interfaces.json()["items"][0]["port_status"] == "hybrid"
    assert interfaces.json()["items"][0]["pvid"] == "71"
    assert interfaces.json()["items"][0]["native_vlan"] == "71"
    assert interfaces.json()["items"][0]["tagged_vlans"] == ["201"]
    assert (
        interfaces.json()["items"][0]["pvid_source"]
        == "show_running_config_switchvlan"
    )
    assert interfaces.json()["items"][0]["pvid_verified"] is True
    assert filtered_interfaces.status_code == 200
    assert filtered_interfaces.json()["total"] == 1
    for removed_field in (
        "input_rate",
        "output_rate",
        "input_errors",
        "output_errors",
        "crc_errors",
        "last_change",
    ):
        assert removed_field not in interfaces.json()["items"][0]
    assert detail.status_code == 200
    assert transceivers.status_code == 200
    assert "status" not in transceivers.json()["items"][0]
    assert "threshold_source" not in transceivers.json()["items"][0]
    assert transceivers.json()["items"][0]["severity"] == "no_module"
    assert transceivers.json()["items"][0]["severity_reason"] == "未检测到光模块"
    assert lldp.status_code == 200
    assert lldp.json()["items"][0]["ttl"] == 120
    assert lldp.json()["items"][0]["pvid"] == 71
    assert lldp.json()["items"][0]["port_description"] == "Test AP uplink"
    assert "capabilities" not in lldp.json()["items"][0]
    assert "model" not in lldp.json()["items"][0]
    assert tasks.status_code == 200
    assert config.status_code == 200
    assert business.status_code == 200
    assert refreshed.status_code == 202, refreshed.text
    assert repeated.status_code == 202
    assert repeated.json()["task_id"] == refreshed.json()["task_id"]
    assert repeated.json()["reused"] is True
    assert len(adapter.jobs) == 1
    combined = " ".join(
        response.text
        for response in (
            overview,
            interfaces,
            filtered_interfaces,
            detail,
            transceivers,
            lldp,
            tasks,
            config,
            business,
        )
    )
    assert "api-secret" not in combined
    assert "C:\\private" not in combined


def test_device_archive_reads_nonempty_saved_interface_history(tmp_path: Path) -> None:
    client, _app, _adapter, device = _client(tmp_path)
    paths = PathResolver(app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime")
    repository = DeviceFactRepository(Database(paths.site_db_path("demo")))
    timestamp = "2026-07-19T09:00:00"
    repository.append_interface_history({
        "device_uuid": str(device.device_uuid), "interface_name": "GE1/0/1",
        "collected_at": timestamp, "link_status": "DOWN",
    })
    response = client.get(
        f"/api/device-management/devices/{device.device_uuid}/history",
        params={"kind": "interface", "object_name": "GE1/0/1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] >= 1
    assert timestamp in response.text


def test_unsupported_vendor_refresh_is_skipped_without_submitting_a_job(
    tmp_path: Path,
) -> None:
    client, _app, adapter, device = _client(
        tmp_path,
        device_vendor="华为",
        device_name="Huawei-SW",
    )
    prefix = f"/api/device-management/devices/{device.device_uuid}"

    overview = client.get(f"{prefix}/overview")
    refreshed = client.post(
        f"{prefix}/refresh",
        json={"operation_id": "device.inventory.collect"},
    )

    assert overview.status_code == 200
    assert overview.json()["command_profile"]["executable"] is False
    assert "暂未适配采集命令" in overview.json()["command_profile"]["reason"]
    assert refreshed.status_code == 202, refreshed.text
    assert refreshed.json()["status"] == "SKIPPED"
    assert refreshed.json()["reason_code"] == "UNSUPPORTED_VENDOR"
    assert refreshed.json()["task_id"] == ""
    assert len(adapter.jobs) == 0


def test_wireless_controller_overview_and_refresh_api_use_comware_profile(
    tmp_path: Path,
) -> None:
    client, _app, adapter, device = _client(
        tmp_path,
        device_type="AC",
        device_name="251-无线控制器-主",
    )
    prefix = f"/api/device-management/devices/{device.device_uuid}"

    overview = client.get(f"{prefix}/overview")
    refreshed = client.post(
        f"{prefix}/refresh",
        json={"operation_id": "device.inventory.collect"},
    )

    assert overview.status_code == 200
    assert overview.json()["platform_facts"]["role"] == "wireless_controller"
    assert overview.json()["command_profile"]["executable"] is True
    assert overview.json()["command_profile"]["profile_id"] == (
        "h3c.comware.wireless_controller.generic.device-inventory.v1"
    )
    assert refreshed.status_code == 202, refreshed.text
    assert len(adapter.jobs) == 1
    assert adapter.jobs[0].params["device_uuids"] == [str(device.device_uuid)]
    assert adapter.jobs[0].params["platform_role"] == "wireless_controller"
    assert device.device_type == "AC"


def test_device_detail_routes_declare_contract_metadata_and_router_boundary(
    tmp_path: Path,
) -> None:
    _client_instance, app, _adapter, _device = _client(tmp_path)
    schema = app.openapi()
    routes = {
        "/api/device-management/devices/{device_uuid}/overview": "get",
        "/api/device-management/devices/{device_uuid}/interfaces": "get",
        "/api/device-management/devices/{device_uuid}/interfaces/{interface_name}": "get",
        "/api/device-management/devices/{device_uuid}/transceivers": "get",
        "/api/device-management/devices/{device_uuid}/lldp": "get",
        "/api/device-management/devices/{device_uuid}/config-snapshots": "get",
        "/api/device-management/devices/{device_uuid}/tasks": "get",
        "/api/device-management/devices/{device_uuid}/business-associations": "get",
        "/api/device-management/devices/{device_uuid}/history": "get",
        "/api/device-management/devices/{device_uuid}/refresh": "post",
    }
    for path, method in routes.items():
        operation = schema["paths"][path][method]
        assert operation["summary"]
        assert "device-management" in operation["tags"]
        assert {"404", "422", "503"}.issubset(operation["responses"])

    assert "/api/device-management/devices/{device_uuid}/health" not in schema["paths"]
    lldp_properties = schema["components"]["schemas"]["DeviceLldpNeighborDTO"][
        "properties"
    ]
    assert "capabilities" not in lldp_properties
    assert "model" not in lldp_properties
    interface_properties = schema["components"]["schemas"]["DeviceInterfaceDTO"][
        "properties"
    ]
    for removed_field in (
        "input_rate",
        "output_rate",
        "input_errors",
        "output_errors",
        "crc_errors",
        "last_change",
    ):
        assert removed_field not in interface_properties
    transceiver_properties = schema["components"]["schemas"][
        "DeviceTransceiverDTO"
    ]["properties"]
    assert "status" not in transceiver_properties
    assert {
        "severity",
        "severity_reason",
        "threshold_source",
        "device_reported_status",
        "vendor_part_number",
        "vendor_revision",
        "vendor_serial_number",
    }.issubset(transceiver_properties)
    ac_ap_properties = schema["components"]["schemas"][
        "DeviceAcApAssociationFactsDTO"
    ]["properties"]
    assert {
        "ac_id",
        "ac_name",
        "ip_address",
        "model",
        "state_display",
        "switch_name",
        "switch_interface",
        "optical_severity",
    }.isdisjoint(ac_ap_properties)
    mr_session_properties = schema["components"]["schemas"][
        "DeviceMrSessionAssociationFactsDTO"
    ]["properties"]
    assert {
        "mr_name",
        "phase",
        "duration_seconds",
        "task_id",
    }.isdisjoint(mr_session_properties)

    source = inspect.getsource(device_management_router)
    for forbidden in (
        "import sqlite3",
        "ConnectHandler",
        "subprocess",
        "send_command",
        "safe_send_command",
    ):
        assert forbidden not in source


def test_zte_transceiver_api_returns_native_thresholds_and_vendor_identity(
    tmp_path: Path,
) -> None:
    client, _app, _adapter, device = _client(tmp_path)
    paths = PathResolver(
        app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime"
    )
    facts = DeviceFactRepository(Database(paths.site_db_path("demo")))
    facts.replace_optical_modules(
        str(device.device_uuid),
        [
            {
                "interface_name": "gei-0/3/0/6",
                "device_vendor": "ZTE",
                "device_reported_status": "Normal",
                "threshold_source": "zte_detail",
                "rx_power": -15.2,
                "rx_low_alarm": -28.2,
                "rx_high_alarm": 0.0,
                "tx_power": -5.5,
                "tx_low_alarm": -10.0,
                "tx_high_alarm": -0.5,
                "module_vendor": "ZTRS",
                "vendor_part_number": "SFP-GE",
                "vendor_revision": "A",
                "vendor_serial_number": "UHD507000163",
            }
        ],
    )

    response = client.get(
        f"/api/device-management/devices/{device.device_uuid}/transceivers"
    )

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["severity"] == "normal"
    assert item["severity_reason"] is None
    assert item["rx_low_alarm"] == -28.2
    assert item["rx_high_alarm"] == 0.0
    assert item["tx_low_alarm"] == -10.0
    assert item["tx_high_alarm"] == -0.5
    assert item["module_vendor"] == "ZTRS"
    assert item["vendor_part_number"] == "SFP-GE"
    assert item["vendor_revision"] == "A"
    assert item["vendor_serial_number"] == "UHD507000163"
    assert item["device_reported_status"] == "Normal"
    assert item["threshold_source"] == "zte_detail"
