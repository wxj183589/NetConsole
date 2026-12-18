"""T10 evidence from original Git exporters; no rewritten archive headers or real data."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from netconsole.core.database import Database
from netconsole.services.job_center.job_models import JobSpec
from netconsole.services.site_import_scope import freeze_site_import_scope
from netconsole.services.site_storage import SiteApplicationService
from tests.test_site_storage_api import _client
from tests.test_v2d_lightweight_roundtrip import _call, _device, _group, _inventory, _make_site, _switch, _wait
from tests.test_v2f_lightweight_ten_imports import _sha

_V1 = "74fd53d372d1b3c9eabb425525d189960f34a374"
_V4 = "6f2b69afe89216cb48adfb1400ff757c0bc21b81"
_ROOT = Path(__file__).resolve().parents[1]
_SITE = "f20-original"
_HOST_SENTINEL = "f20-local-only"
_DEVICE = "9f200000-0000-4000-8000-000000000001"
_DEVICE_NAME = "F20 historical TEST AC"
_DEVICE_IP = "192.0.2.201"
_AP = "9f200000-0000-4000-8000-000000000002"
_AP_NAME = "F20 historical TEST FIT-AP"
_AP_IP = "198.51.100.201"
_GROUP = "F20 historical TEST group"
_API = "/api/v1/sites"

_HISTORICAL_DO_EXPORT = """
import json
import sys
from pathlib import Path

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import site_storage
from netconsole.services.site_storage import SiteApplicationService, SitePackageService, SiteStorageError

checkout, data_root, package = map(Path, sys.argv[1:4])
case = json.loads(sys.argv[4])
assert Path(site_storage.__file__).resolve().is_relative_to(checkout), site_storage.__file__
paths = PathResolver(app_root=checkout, data_root=data_root)
sites = SiteApplicationService(paths)
sites.create_site(case["site"], "F20 historical fixture")
database = Database(paths.site_db_path(case["site"]))
group = DeviceGroupRepository(database, site_id=case["site"]).create(case["group"])
DeviceRepository(database).create(Device(
    name=case["device_name"], device_uuid=case["device"], primary_address=case["device_ip"],
    device_vendor="H3C", device_type="AC", group_id=group.id,
    ssh_enabled=0, telnet_enabled=0, snmp_enabled=0,
))
AcRepository(database).replace_fit_ap_resources(case["device"], [{
    "ap_uuid": case["ap"], "ap_name": case["ap_name"], "ap_ip": case["ap_ip"],
    "ap_mac": "0200-0000-201a", "serial_number": "F20-AP-SYNTHETIC", "model": "WA6624X",
}])
service = SitePackageService(paths, sites)
receipt = service.export_site(case["site"], package, package_type="lightweight")
preview = service.inspect_package(package)
old_import_denial = ""
if not preview["can_import"]:
    try:
        service.import_site(package, site_id="old-preview-only")
    except SiteStorageError as exc:
        old_import_denial = exc.code
    else:
        raise AssertionError("old preview-only profile unexpectedly imported")
print(json.dumps({"old_import_denial": old_import_denial, "preview": preview,
                  "source_site_uuid": receipt["site_uuid"], "exporter": str(site_storage.__file__)}))
"""

_FAIL_CURRENT_REGISTRY = """
import runpy
import sys
from pathlib import Path

from netconsole.services.site_storage import SiteRegistryRepository

target = sys.argv[1]
witness = Path(sys.argv[3])
original = SiteRegistryRepository.register

def fail_before_commit(self, record):
    if record.site_id == target:
        assert (record.root_path / "db" / "devices.db").is_file(), "fault expected after real staged publication"
        witness.write_text(target, encoding="utf-8")
        raise RuntimeError("F20 synthetic registry commit failure")
    return original(self, record)

SiteRegistryRepository.register = fail_before_commit
sys.argv = ["netconsole.background_worker", "--job", sys.argv[2]]
runpy.run_module("netconsole.background_worker", run_name="__main__")
"""


@pytest.fixture
def gated_environment(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("Historical CLI and isolated TEST worker acceptance are cloud POSIX only")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    inherited = tmp_path / "unrelated"
    inherited.mkdir()
    (inherited / "unchanged").write_text("independent fixture", encoding="utf-8")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(inherited))
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_RUNTIME_ROOT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    return inherited


def _original(tmp_path, commit):
    identity = subprocess.run(["git", "rev-parse", "--verify", f"{commit}^{{commit}}"], cwd=_ROOT,
                              capture_output=True, check=False, text=True, timeout=10)
    if identity.returncode != 0 or identity.stdout.strip() != commit:
        pytest.skip(f"original local source object not installed: {commit}")
    subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=_ROOT, check=True, timeout=10)
    # Limit this to original Python/product resources, no fixtures, site DBs,
    # snapshots, tools/binaries, docs or data roots from the historic tree.
    archive = subprocess.check_output(
        ["git", "archive", "--format=tar", commit, "pyproject.toml", "src/netconsole"],
        cwd=_ROOT, timeout=20,
    )
    assert len(archive) < 32 * 1024 * 1024
    old = tmp_path / "source-code"
    old.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        tar.extractall(old, filter="data")
    module = old / "src/netconsole/services/site_storage.py"
    authentic = subprocess.check_output(
        ["git", "show", f"{commit}:src/netconsole/services/site_storage.py"], cwd=_ROOT, timeout=10,
    )
    assert module.read_bytes() == authentic
    isolated = tmp_path / "private-synthetic-source"
    home, scratch = (tmp_path / item for item in ("historical-home", "historical-tmp"))
    home.mkdir()
    scratch.mkdir()
    package = tmp_path / "original.zip"
    seed = dict(site=_SITE, device=_DEVICE, device_name=_DEVICE_NAME, device_ip=_DEVICE_IP,
                group=_GROUP, ap=_AP, ap_name=_AP_NAME, ap_ip=_AP_IP)
    env = {
        "PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(scratch), "PYTHONPATH": str(old / "src"),
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_DATA_ROOT": str(isolated), "NETCONSOLE_STORAGE_MODE": "persistent", "NETCONSOLE_COLLECTION_MODE": "disabled",
    }
    child = subprocess.run(
        [sys.executable, "-P", "-B", "-c", _HISTORICAL_DO_EXPORT, str(old), str(isolated), str(package), json.dumps(seed)],
        cwd=old, env=env, capture_output=True, check=False, text=True, timeout=45,
    )
    assert child.returncode == 0, child.stderr[-3000:]
    old_result = json.loads(child.stdout.splitlines()[-1])
    assert old_result["exporter"] == str(module)
    assert package.stat().st_size < 5 * 1024 * 1024
    with zipfile.ZipFile(package) as zipped:
        manifest = json.loads(zipped.read("manifest.json"))
        assert zipped.testzip() is None
    assert manifest["site_uuid"] == old_result["source_site_uuid"] == old_result["preview"]["site_uuid"]
    return package, manifest, old_result


def _worker(work, paths, package, target, *, fault=False):
    job = JobSpec(
        uuid4().hex, "site_import", {
            "app_root": str(paths.app_root), "data_root": str(paths.data_root),
            "site_import_scope": freeze_site_import_scope(paths),
            "package_path": str(package), "site_id": target,
        },
    )
    spec = work / f"{job.job_id}.json"
    spec.write_text(json.dumps(job.to_dict()), encoding="utf-8")
    env = {**os.environ, "NETCONSOLE_DATA_ROOT": str(paths.data_root), "PYTHONPATH": str(_ROOT / "src")}
    # The implicit runtime under DataRoot must not be passed as an explicit
    # runtime override. The product rejects such an override by design.
    env.pop("NETCONSOLE_RUNTIME_ROOT", None)
    if paths.runtime_dir != paths.data_root / "runtime":
        env["NETCONSOLE_RUNTIME_ROOT"] = str(paths.runtime_dir)
    witness = work / f"{target}.registry-fault-reached"
    program = ([sys.executable, "-c", _FAIL_CURRENT_REGISTRY, target, str(spec), str(witness)] if fault else
               [sys.executable, "-m", "netconsole.background_worker", "--job", str(spec)])
    terminal = subprocess.run(
        program, cwd=_ROOT, env=env, capture_output=True, text=True, check=False, timeout=30,
    )
    assert terminal.stdout.strip(), terminal.stderr[-3500:]
    if fault:
        assert witness.exists() and witness.read_text(encoding="utf-8") == target, terminal.stderr[-3500:]
    return terminal.returncode, [json.loads(line) for line in terminal.stdout.splitlines()]


@pytest.mark.usefixtures("gated_environment")
def test_original_lightweight_v1_only_preview_then_current_http_and_worker_reject_without_publish(tmp_path):
    package, manifest, old = _original(tmp_path, _V1)
    checksum = _sha(package)
    assert (manifest["format"], manifest["format_version"], manifest["package_type"]) == (
        "netconsole-lightweight-package", 1, "lightweight",
    )
    assert manifest["app_version"] == "1.5.2"
    assert manifest["can_import"] is old["preview"]["can_import"] is False
    assert old["old_import_denial"] == "SITE_IMPORT_UNSUPPORTED"
    with zipfile.ZipFile(package) as frozen:
        names = set(frozen.namelist())
        assert set(manifest["checksums"]) | {"manifest.json"} == names
        assert {name.split("/")[0] for name in names} == {
            "manifest.json", "device-management", "ac-management", "trackside-ap-business", "rail-transit-base-data",
        }
        assert _DEVICE_NAME.encode() in frozen.read("device-management/devices.csv")
        assert _DEVICE_IP.encode() in frozen.read("device-management/devices.csv")
        assert _AP_NAME.encode() in frozen.read("ac-management/fit-ap-resources.csv")

    with _client(tmp_path / "current-reader") as receiver:
        paths = receiver.app.state.paths
        _make_site(receiver, _SITE)
        _switch(receiver, _SITE)
        # Test setup only: bind the existing receiver to the independently
        # issued stable identity. Never change the archive or its manifest.
        sites = SiteApplicationService(paths)
        sites.manager.save_site_metadata(_SITE, {"site_uuid": manifest["site_uuid"]})
        assert sites.manager.load_site_metadata(_SITE)["site_uuid"] == manifest["site_uuid"]
        _device(receiver, "Recipient's AP controller placeholder", _DEVICE_IP, _group(receiver, "Local only"))
        before = _fingerprint(paths, _SITE)
        registry = sites.registry.raw_record(_SITE)
        for target in (_SITE, "f20-no-empty-site"):
            inspect = _call(receiver, "POST", _API + "/import/inspect", 422, json={
                "package_path": str(package), "target_site_id": target,
            })
            assert inspect["detail"]["code"] == "SITE_IMPORT_VERSION_UNSUPPORTED"
            rejected = _call(receiver, "POST", _API + "/import", 422, json={
                "package_path": str(package), "site_id": target,
            })
            assert rejected["detail"]["code"] == "SITE_IMPORT_VERSION_UNSUPPORTED"
            rc, events = _worker(tmp_path, paths, package, target)
            assert rc == 1 and events[-1]["type"] == "error"
            assert "旧版轻量包已退役" in events[-1]["error"]
            assert all(event.get("stage") != "publish" for event in events)
            assert _fingerprint(paths, _SITE) == before and sites.registry.raw_record(_SITE) == registry
            assert not (paths.sites_dir / "f20-no-empty-site").exists()
            assert not list((paths.temp_dir / "site-import-staging").glob("*"))
        assert _sha(package) == checksum


@pytest.mark.usefixtures("gated_environment")
def test_original_unified_v4_current_v4_restores_payload_and_current_publish_fault_rolls_back(tmp_path):
    package, manifest, old = _original(tmp_path, _V4)
    checksum = _sha(package)
    assert (manifest["format"], manifest["format_version"], manifest["package_type"]) == (
        "netconsole-site-package", 4, "lightweight",
    )
    assert manifest["app_version"] == "1.5.28" and old["preview"]["can_import"] is True
    assert manifest["ap_design_engineering"]["schema_version"] == 3
    assert manifest["trackside_snapshot"]["schema_version"] == 1

    with _client(tmp_path / "current-reader") as receiver:
        paths = receiver.app.state.paths
        sites = SiteApplicationService(paths)
        _make_site(receiver, _HOST_SENTINEL)
        _switch(receiver, _HOST_SENTINEL)
        _device(receiver, "Sentinel preserved", "203.0.113.40", _group(receiver, "Unrelated"))
        untouched = _fingerprint(paths, _HOST_SENTINEL)
        fault_site = "f20-registry-fault"
        rc, events = _worker(tmp_path, paths, package, fault_site, fault=True)
        assert rc == 1 and events[-1]["type"] == "error"
        assert "局点导入失败，已保留原数据" in events[-1]["error"]
        assert all(event.get("stage") != "publish" for event in events)
        assert not paths.site_dir(fault_site).exists() and sites.registry.raw_record(fault_site) is None
        assert not list((paths.temp_dir / "site-import-replacement-journal").glob("*.json"))
        assert _fingerprint(paths, _HOST_SENTINEL) == untouched

        def _inspect(package_path):
            return _call(receiver, "POST", _API + "/import/inspect", json={
                "package_path": str(package_path), "target_site_id": _SITE,
            })

        def restore():
            task = _call(receiver, "POST", _API + "/import", 202, json={
                "package_path": str(package), "site_id": _SITE,
            })
            return _wait(receiver, task)["result"]

        inspect = _inspect(package)
        assert inspect["can_import"] and inspect["site_uuid"] == manifest["site_uuid"]
        assert inspect["trackside_snapshot"]["schema_version"] == 1
        first = restore()
        assert first["site_switchable"] and not first["backup_created"]
        _switch(receiver, _SITE)
        assert sites.manager.load_site_metadata(_SITE)["site_uuid"] == manifest["site_uuid"]
        [device] = _inventory(paths, _SITE)
        assert (device["device_uuid"], device["name"], device["primary_address"]) == (_DEVICE, _DEVICE_NAME, _DEVICE_IP)
        assert device["group_name"] == _GROUP and device["group_site"] == _SITE
        [ap] = _call(receiver, "GET", "/api/ac-management/aps", params={"expected_site_id": _SITE})["items"]
        assert (ap["id"], ap["ac_id"], ap["name"], ap["ip"], ap["model"]) == (_AP, _DEVICE, _AP_NAME, _AP_IP, "WA6624X")

        _device(receiver, "Only on current host", "198.51.100.203", device["group_id"])
        amended = _logical_fingerprint(paths, _SITE)
        reused = _inspect(package)["engineering_merge"]
        assert reused["inserts"] == reused["updates"] == 0
        assert not restore()["backup_created"]
        assert _logical_fingerprint(paths, _SITE) == amended and _fingerprint(paths, _HOST_SENTINEL) == untouched

        new_v4 = tmp_path / "current-v4.zip"
        task = _call(receiver, "POST", f"{_API}/{_SITE}/export", 202, json={
            "package_type": "lightweight", "destination_path": str(new_v4),
        })
        assert _wait(receiver, task)["result"]["package_type"] == "lightweight"
        with zipfile.ZipFile(new_v4) as zipped:
            current = json.loads(zipped.read("manifest.json"))
        assert (current["format_version"], current["ap_design_engineering"]["schema_version"]) == (4, 3)
        assert current["trackside_snapshot"]["schema_version"] == 2
        assert current["site_uuid"] == manifest["site_uuid"] and current["package_id"] != manifest["package_id"]
        assert _sha(package) == checksum and _logical_fingerprint(paths, _SITE) == amended


def _fingerprint(paths, site):
    return _inventory(paths, site), _sha(paths.site_db_path(site)), _sha(paths.site_dir(site) / "site_meta.json")


def _logical_fingerprint(paths, site):
    # The current DB can be checkpointed from its WAL. Compare a canonical
    # independently reopened logical database, not the main file's physical layout.
    digest = sha256()
    with closing(Database(paths.site_db_path(site)).connect_readonly()) as connection:
        connection.execute("BEGIN")
        for statement in connection.iterdump():
            digest.update(statement.encode("utf-8") + b"\n")
    return _inventory(paths, site), digest.hexdigest(), _sha(paths.site_dir(site) / "site_meta.json")
