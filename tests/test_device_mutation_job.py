from __future__ import annotations

import pytest

from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.job_center.job_models import JobSpec
from netconsole.services.job_center.job_runner import run_job
from netconsole.services.device_mutation_job import run_device_mutation


def _database(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    return database


def test_native_device_mutation_preserves_integer_identity_for_create_and_update(tmp_path):
    database = _database(tmp_path)

    created = run_device_mutation(
        {
            "db_path": str(database.path),
            "action": "create",
            "device": {"name": "AC-1", "primary_address": "192.0.2.10", "device_type": "AC"},
        }
    )
    device_id = created["device"]["id"]
    assert isinstance(device_id, int)

    updated = run_device_mutation(
        {
            "db_path": str(database.path),
            "action": "update",
            "device": {"id": device_id, "name": "AC-1-renamed", "primary_address": "192.0.2.11", "device_type": "AC"},
        }
    )
    assert updated["device"]["id"] == device_id
    assert updated["device"]["name"] == "AC-1-renamed"
    assert DeviceRepository(database).get(device_id).primary_address == "192.0.2.11"


def test_native_device_mutation_retains_repository_deletion_safety(tmp_path):
    database = _database(tmp_path)
    device = DeviceRepository(database).create(Device(name="SW-1", primary_address="192.0.2.20"))

    result = run_device_mutation(
        {"db_path": str(database.path), "action": "delete", "device_ids": [device.id, "bad-id"]}
    )

    assert result["deleted"] == 0
    assert result["failed"] == 2
    assert DeviceRepository(database).get(device.id).id == device.id


def test_native_device_mutation_honors_cancellation_before_write(tmp_path):
    database = _database(tmp_path)

    with pytest.raises(BackgroundTaskCancelled):
        run_device_mutation(
            {
                "db_path": str(database.path),
                "action": "create",
                "device": {"name": "cancelled", "primary_address": "192.0.2.30"},
            },
            should_cancel=lambda: True,
        )
    assert DeviceRepository(database).list() == []


def test_registered_device_mutation_uses_native_handler(tmp_path, monkeypatch):
    from netconsole.services.job_center.handlers import device_jobs

    database = _database(tmp_path)
    monkeypatch.setattr(
        device_jobs,
        "run_device_mutation",
        lambda *_args: {"action": "create", "device": {"id": 7}},
    )
    result = run_job(
        JobSpec(
            job_id="device-native",
            task_type="device_mutation",
            params={"db_path": str(database.path), "action": "create", "device": {}},
        )
    )

    assert result.ok is True
    assert result.result["device"]["id"] == 7
