from __future__ import annotations

from pathlib import Path

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.online_mr.collection_models import collection_config_from_payload


def test_collection_config_uses_backup_only_device_target(tmp_path: Path) -> None:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    paths.ensure_site_dirs("demo")
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    repository = DeviceRepository(database)
    device = repository.create(
        Device(
            name="列车-MR-CW",
            device_type="MR",
            primary_address="",
            backup_address="192.0.2.42",
            ssh_enabled=True,
            ssh_username="collector",
            ssh_password="secret",
        )
    )

    config = collection_config_from_payload(
        {
            "site": "demo",
            "device_id": device.id,
            "device_name": device.name,
            "mr_name": device.name,
        },
        paths,
    )

    assert config.host == "192.0.2.42"
    assert config.protocol == "SSH"
    assert config.port == 22
    assert config.username == "collector"
    assert config.connection_targets[0].target_role == "backup"
