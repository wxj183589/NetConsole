"""F01 / T11: legacy product package compatibility, TEST data only."""
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.job_center.job_models import JobSpec
from netconsole.services.job_center.job_runner import run_job
from netconsole.services.site_storage import SiteApplicationService, SitePackageService


def _worker(paths, kind, **params):
    job = JobSpec(uuid4().hex, kind, {
        "app_root": str(paths.app_root), "data_root": str(paths.data_root), **params,
    })
    progress = []
    result = run_job(job, lambda stage, *_: progress.append(stage))
    assert result.ok, result.traceback or result.error
    assert progress[-1] == "publish"
    return result.result


def _seed(paths, site, device):
    device_uuid, name, primary_address = device
    DeviceRepository(Database(paths.site_db_path(site))).create(
        Device(device_uuid=device_uuid, name=name, primary_address=primary_address)
    )


def _inventory(paths, site):
    with closing(Database(paths.site_db_path(site)).connect_readonly()) as db:
        return [
            tuple(row) for row in db.execute(
                "SELECT device_uuid,name,primary_address FROM devices ORDER BY device_uuid"
            )
        ]

def _sha(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def test_initial_import_then_ten_identical_reimports_preserve_site_inventory(tmp_path: Path):
    sender, receiver = [PathResolver(app_root=tmp_path / host / "app", data_root=tmp_path / host / "data")
                        for host in ("sender", "receiver")]
    for host in (sender, receiver):
        host.app_root.mkdir(parents=True)
    site_a, site_b = "f01-alpha", "f01-beta"
    sender_sites = SiteApplicationService(sender)
    receiver_sites = SiteApplicationService(receiver)
    sender_sites.create_site(site_a, site_a)
    receiver_sites.create_site(site_b, site_b)
    exported = ("00000000-0000-4000-8000-000000000001", "sender-device", "192.0.2.17")
    other = ("00000000-0000-4000-8000-000000000002", "other-site-device", exported[2])
    discovered = ("00000000-0000-4000-8000-000000000003", "receiver-only", "192.0.2.18")
    _seed(sender, site_a, exported)
    _seed(receiver, site_b, other)

    package = tmp_path / "transfer.zip"
    exported_meta = _worker(sender, "site_export", site_id=site_a, destination_path=str(package),
                            package_type="lightweight")
    assert exported_meta["package_type"] == "lightweight"
    pin = _sha(package)
    assert not receiver.site_dir(site_a).exists()
    packages = SitePackageService(receiver, receiver_sites)
    wrong = packages.inspect_package(package, target_site_id=site_b)
    assert wrong["can_import"] is False and wrong["conflict_count"] == 1
    expected = [exported]
    for index in range(1 + 10):
        preview = packages.inspect_package(package, target_site_id=site_a)
        assert preview["can_import"] and preview["package_type"] == "lightweight"
        if index:
            merge = preview["engineering_merge"]
            assert (merge["inserts"], merge["updates"], merge["new_files"], merge["conflicts"]) == (0, 0, 0, [])
        result = _worker(receiver, "site_import", package_path=str(package), site_id=site_a)
        assert result["site_id"] == site_a and result["site_switchable"] and not result["backup_created"]
        assert receiver_sites.manager.load_site_metadata(site_a)["site_uuid"] == preview["site_uuid"]
        assert _inventory(receiver, site_a) == sorted(expected)
        assert _inventory(receiver, site_b) == [other]
        if index == 0:
            # 新发现不在输入包中，不代表删除；后续重放须保留该设备。
            _seed(receiver, site_a, discovered)
            expected.append(discovered)
    assert _inventory(sender, site_a) == [exported]
    assert _sha(package) == pin
