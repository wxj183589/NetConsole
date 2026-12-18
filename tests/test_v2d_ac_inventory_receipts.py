"""Task Center worker + real repositories; only the transport is synthetic."""

from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import h3c_ac_collect_service as collector
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_runner import run_job


@pytest.fixture
def inventory_refresh(tmp_path, monkeypatch):
    paths = PathResolver(app_root=Path(__file__).resolve().parents[1], data_root=tmp_path)
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    device = DeviceRepository(database).create(Device(
        device_uuid="00000000-0000-4000-8000-000000000017", name="TEST-AC",
        primary_address="192.0.2.17", device_type="AC", device_vendor="H3C",
        ssh_enabled=1, ssh_username="test", ssh_password="fixture",
    ))
    repository = AcRepository(database)
    for ac_id in (device.device_uuid, "another-ac"):
        repository.replace_fit_ap_resources(ac_id, [
            {"ap_uuid": f"old-{ac_id}", "ap_name": "OLD", "serial_number": f"old-{ac_id}"}
        ])
    command = collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS
    outputs = {
        "display version": "H3C Comware Software, Version 7.1.070, Release 6607P20",
        command[0]: "Total number of APs: 1\nAP-Invalid-Command 1 R WA TEST-0001 GROUP 1d\n",
        command[1]: "", command[2]: "",
        "display wlan ap unauthenticated": "format not recognized",
    }

    class Session:
        def send_command_timing(self, command, **kwargs):
            return outputs.get(command, "")

        def disconnect(self):
            pass

    monkeypatch.setattr(collector.netmiko_connection, "ConnectHandler", lambda **kwargs: Session())
    job = BackgroundJob(job_id="d17", task_type="ac_fit_ap_resources_refresh", params={
        "mode": "collect", "device_uuid": device.device_uuid, "site_name": "demo",
        "db_path": str(database.path), "data_root": str(tmp_path), "app_root": str(paths.app_root),
    })
    return outputs, lambda **options: run_job(job, **options), lambda ac=device.device_uuid: [
        r["ap_name"] for r in repository.list_fit_ap_resources(ac)
    ]


@pytest.mark.parametrize("index", [0, 1, 2])
def test_required_cli_rejection_does_not_replace_inventory(inventory_refresh, index, tmp_path):
    outputs, run, current = inventory_refresh
    commands = collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS
    if index == 0:
        outputs[commands[1]] = "AP address\nREJECTED-PEER 192.0.2.13 1234-5678-9abc\n"
    outputs[commands[index]] = " <test>\n       ^\n % Unrecognized command found at '^' position.\n"
    result = run()
    assert current() == ["OLD"]
    assert current("another-ac") == ["OLD"]
    assert not result.ok
    assert commands[index] in result.error
    log, = tmp_path.rglob("00000000-0000-4000-8000-000000000017.log")
    assert "% Unrecognized command found" in log.read_text(encoding="utf-8")


def test_failed_inventory_only_reports_successful_auxiliary_snapshot(inventory_refresh):
    outputs, run, current = inventory_refresh
    outputs[collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS[2]] = "% Incomplete command."
    outputs["display wlan ap unauthenticated"] = "Total number of connected auto APs: 0\n"
    result = run()
    assert current() == ["OLD"]
    assert result.ok, result.error
    assert result.result["business_outcome"] == "PARTIAL_SUCCESS"
    assert result.result["persisted_components"] == ["FIT_AP_UNAUTHENTICATED"]
    assert result.result["failed_components"] == ["FIT_AP"]
    assert result.result["fit_ap_snapshot_status"] == "FAILED"


def test_valid_inventory_and_explicit_empty_are_durable_not_failed(inventory_refresh):
    outputs, run, current = inventory_refresh
    result = run()
    assert result.ok, result.error
    assert current() == ["AP-Invalid-Command"]
    assert result.result["persisted_components"] == ["FIT_AP"]
    outputs[collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS[0]] = "Total number of APs: 0\n"
    result = run()
    assert result.ok and result.result["fit_ap_snapshot_status"] == "SUCCESS_EMPTY"
    assert result.result["persisted_components"] == ["FIT_AP"]
    assert current() == [] and current("another-ac") == ["OLD"]


def test_required_command_omission_is_not_a_durable_snapshot(inventory_refresh, monkeypatch):
    _outputs, run, current = inventory_refresh
    profile = collector.H3cAcCommandProfile
    original = profile.fit_ap_resource_commands
    omitted = collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS[2]
    monkeypatch.setattr(profile, "fit_ap_resource_commands", property(
        lambda self: tuple(cmd for cmd in original.fget(self) if cmd != omitted)
    ))
    result = run()
    assert not result.ok and omitted in result.error
    assert current() == ["OLD"]


def test_cancel_before_second_required_response_does_not_publish_partial_inventory(inventory_refresh):
    _outputs, run, current = inventory_refresh
    cancelled = False

    def on_progress(_stage, _done, _total, message):
        nonlocal cancelled
        if collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS[0] + "..." in str(message):
            cancelled = True

    result = run(progress_callback=on_progress, should_cancel=lambda: cancelled)
    assert result.cancelled
    assert current() == ["OLD"] and current("another-ac") == ["OLD"]


def test_optional_connection_records_keep_their_own_receipt(inventory_refresh):
    outputs, run, current = inventory_refresh
    outputs[collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS[1]] = "% Ambiguous command."
    outputs["display wlan ap all connection-record"] = (
        "AP name  IP address  State  Time\nOLD  192.0.2.22  Run  01-17 09:10:00\n"
    )
    result = run()
    assert current() == ["OLD"]
    assert result.ok and result.result["persisted_components"] == ["FIT_AP_CONNECTION_RECORDS"]
    assert result.result["failed_components"] == ["FIT_AP"]
