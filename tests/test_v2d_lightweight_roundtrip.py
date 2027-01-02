"""T12 cut: actual Desktop HTTP/Worker lightweight re-export on separate TEST roots."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import DataEnvironmentMode
from netconsole.services.job_center.job_models import JobSpec
from netconsole.services.site_import_scope import freeze_site_import_scope
from netconsole.services.site_storage import SiteApplicationService, SitePackageService
from tests.test_site_storage_api import _client
from tests.test_v2f_lightweight_ten_imports import _sha

SITE = "d26-shared"
OTHER = "d26-independent"
SITES = "/api/v1/sites"
DEVICES = "/api/device-management"


def _call(client, method, path, code=200, **options):
    response = client.request(method, path, **options)
    assert response.status_code == code, response.text
    return response.json()


def _make_site(client, name):
    return _call(client, "POST", SITES, 201, json={
        "site_id": name, "display_name": name, "activate": False,
    })


def _switch(client, name):
    _call(client, "POST", f"{SITES}/{name}/activate/preflight")
    result = _call(client, "POST", f"{SITES}/{name}/activate", json={"confirmed": True})
    assert result["site_id"] == name and result["restart_required"] is False


def _device(client, name, address, group_id, *, update_uuid=""):
    return _call(
        client,
        "PUT" if update_uuid else "POST",
        f"{DEVICES}/devices" + (f"/{update_uuid}" if update_uuid else ""),
        200 if update_uuid else 201,
        json={
            "name": name, "primary_address": address, "group_id": group_id,
            "device_type": "SW", "device_vendor": "H3C",
            "ssh_enabled": True, "telnet_enabled": False, "snmp_enabled": False,
        },
    )["device"]


def _group(client, name):
    response = client.post(f"{DEVICES}/groups", json={"name": name})
    assert response.status_code in {200, 201}, response.text
    return int(response.json()["id"])


def _inventory(paths, site=SITE) -> list[dict]:
    # Read after publish and close the connection; writes above must always go
    # through the actual product device API and storage worker.
    with closing(Database(paths.site_db_path(site)).connect_readonly()) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row) for row in db.execute("""
                SELECT d.id AS local_id, d.device_uuid, d.name, d.primary_address,
                       d.group_id, g.name AS group_name, g.site_id AS group_site
                FROM devices d LEFT JOIN device_groups g ON d.group_id=g.id
                ORDER BY d.device_uuid
            """)
        ]


def _asset(rows, uuid):
    return next(row for row in rows if row["device_uuid"] == uuid)


def _inspect(client, package, site=SITE):
    return _call(client, "POST", SITES + "/import/inspect", json={
        "package_path": str(package), "target_site_id": site,
    })


def _wait(client, task, expected="COMPLETED"):
    task_id = task["task_id"]
    started_at = monotonic()
    # Wait for actual process/pipe/on-complete teardown, then independently
    # verify the task result the product serves rather than trusting a file.
    settled = client.app.state.site_process_adapter.wait(task_id, timeout=90)
    elapsed = monotonic() - started_at
    current = _call(client, "GET", f"/api/tasks/{task_id}")
    assert current["id"] == task_id and current["owner"] == "site-storage"
    assert current["type"] == task["task_type"]
    assert settled, (
        f"local product worker completion timed out after {elapsed:.2f}s: "
        f"task={task_id} type={current['type']} status={current['status']} "
        f"stage={current['stage']!r} progress={current['progress']} "
        f"started={bool(current['started_time'])} finished={bool(current['finished_time'])}"
    )
    assert current["status"] == expected, current
    return current


def _export(client, output):
    submit = _call(client, "POST", f"{SITES}/{SITE}/export", 202, json={
        "package_type": "lightweight", "destination_path": str(output),
    })
    assert submit["task_type"] == "site_export"
    result = _wait(client, submit)["result"]
    assert result["package_type"] == "lightweight" and output.is_file()
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        payload = json.loads(archive.read("manifest.json"))
        manifest = {key: payload[key] for key in ("site_id", "site_uuid", "package_id", "base_revision")}
        assert not any("tombstone" in member.casefold() for member in archive.namelist())
    return manifest, _sha(output)


def _receive(client, package, *, first=False, token="", expected="COMPLETED"):
    options = {"site_id" if first else "replace_site_id": SITE}
    submit = _call(client, "POST", SITES + "/import", 202, json={
        "package_path": str(package), **options, "engineering_preview_token": token,
    })
    assert submit["task_type"] == "site_import"
    return _wait(client, submit, expected=expected)


def _deliver(package, receiver_inbox: Path):
    receiver_inbox.mkdir(exist_ok=True)
    receipt = receiver_inbox / package.name
    shutil.copyfile(package, receipt)
    assert _sha(package) == _sha(receipt)
    return receipt


@pytest.mark.skipif(os.name != "posix", reason="cloud Desktop fixture uses local Linux worker processes")
def test_roundtrip_lightweight_reexport_keeps_authority_and_blocks_ambiguous_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    # Only the unrelated Windows tooling lookup is stubbed. The actual
    # Desktop API, Auth, storage adapter, task store and processes are used.
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    roots = [tmp_path / "sender", tmp_path / "receiver"]
    third = _untouched_root(tmp_path)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(third))
    third_before = _tree_signature(third)
    worker_processes = []

    with _client(roots[0]) as sender, _client(roots[1]) as receiver:
        hosts = [sender.app.state.paths, receiver.app.state.paths]
        assert hosts[0].data_root != hosts[1].data_root
        assert all(path.data_environment.mode is DataEnvironmentMode.TEST for path in hosts)
        assert _tree_signature(third) == third_before, "application startup drifted to the inherited root"
        for host, owner in zip((sender, receiver), hosts, strict=True):
            adapter = host.app.state.site_process_adapter
            popen = adapter._popen_factory

            def audit(*args, _popen=popen, _owner=owner, **kwargs):
                program = tuple(args[0])
                assert "netconsole.background_worker" in program
                job = json.loads(Path(program[program.index("--job") + 1]).read_text(encoding="utf-8"))
                assert job["params"]["data_root"] == str(_owner.data_root)
                assert job["params"]["app_root"] == str(_owner.app_root)
                assert kwargs["env"]["NETCONSOLE_DATA_ROOT"] == str(_owner.data_root)
                if job["task_type"] == "site_import":
                    pin = job["params"]["site_import_scope"]
                    assert pin["runtime_root"] == str(_owner.runtime_dir)
                    verify = freeze_site_import_scope(_owner)
                    assert pin == verify and pin["storage_authority"]
                process = _popen(*args, **kwargs)
                worker_processes.append((_owner.data_root, process))
                return process

            monkeypatch.setattr(adapter, "_popen_factory", audit)

        _make_site(sender, SITE)
        _switch(sender, SITE)
        shared_group = _group(sender, "Shared TEST group")
        original = _device(sender, "Original TEST switch", "198.51.100.73", shared_group)
        original_uuid = original["device_uuid"]
        _make_site(receiver, OTHER)
        _switch(receiver, OTHER)
        other_group = _group(receiver, "Isolated TEST group")
        outside = _device(receiver, "Different TEST site", "198.51.100.73", other_group)
        assert outside["device_uuid"] != original_uuid
        independent = _inventory(hosts[1], OTHER)

        source_package = roots[0] / "first-forward.zip"
        workers_before = len(worker_processes)
        exported, source_sha = _export(sender, source_package)
        [(export_root, export_worker)] = worker_processes[workers_before:]
        assert export_root == hosts[0].data_root
        assert export_worker.pid != os.getpid() and export_worker.poll() == 0
        assert _tree_signature(third) == third_before, "export drifted to the inherited root"
        delivered = _deliver(source_package, roots[1] / "inbox")
        # A mismatched service assembly is blocked before even reading or
        # staging the package. Normal route tests below use the real B assembly.
        # Starlette State attributes live behind __getattr__; restore the
        # original service explicitly after exercising the invalid assembly.
        original_packages = receiver.app.state.site_package_service
        try:
            receiver.app.state.site_package_service = SitePackageService(hosts[0])
            for endpoint, payload in (
                (SITES + "/import/inspect", {"target_site_id": SITE}),
                (SITES + "/import", {"site_id": SITE}),
            ):
                rejected = _call(receiver, "POST", endpoint, 409, json={
                    "package_path": str(delivered), **payload,
                })
                assert rejected["detail"]["code"] == "SITE_IMPORT_SCOPE_CONFLICT"
        finally:
            receiver.app.state.site_package_service = original_packages
        assert not _inspect(receiver, delivered, OTHER)["can_import"]
        preview = _inspect(receiver, delivered)
        assert preview["can_import"] and preview["site_uuid"] == exported["site_uuid"]
        before_initial_import = _business_fingerprint(hosts[0])
        response = _receive(receiver, delivered, first=True)
        assert response["result"]["site_switchable"] and not response["result"]["backup_created"]
        assert _business_fingerprint(hosts[0]) == before_initial_import
        assert _tree_signature(third) == third_before
        # The Worker published where the authenticated B product actually reads.
        assert _inspect(receiver, delivered)["can_import"]
        _switch(receiver, SITE)
        assert _inventory(hosts[0]) == _inventory(hosts[1])
        a_sites, b_sites = [SiteApplicationService(paths) for paths in hosts]
        assert a_sites.manager.load_site_metadata(SITE)["site_uuid"] == exported["site_uuid"]
        assert b_sites.manager.load_site_metadata(SITE)["site_uuid"] == exported["site_uuid"]
        group = _asset(_inventory(hosts[1]), original_uuid)
        assert group["group_id"] == shared_group and group["group_site"] == SITE
        assert group["group_name"] == "Shared TEST group"

        fresh = _device(receiver, "B discovery before collision", "198.51.100.74", shared_group)
        reverse = roots[1] / "reexport-from-b.zip"
        export_b, b_sha = _export(receiver, reverse)
        assert b_sha != source_sha
        assert export_b["package_id"] != exported["package_id"]
        assert export_b["site_uuid"] == exported["site_uuid"]
        assert export_b["site_id"] == exported["site_id"] == SITE
        returned = _deliver(reverse, roots[0] / "inbox")
        preview = _inspect(sender, returned)
        assert preview["can_import"] and not preview["engineering_merge"]["conflicts"]
        assert preview["engineering_merge"]["inserts"] == 1
        # Actual task with no preview acknowledgement may not publish.
        before_preview = _inventory(hosts[0])
        error = _receive(sender, returned, expected="FAILED")
        assert "先预览并确认" in error["error_message"]
        assert _inventory(hosts[0]) == before_preview
        result = _receive(sender, returned, token=preview["engineering_merge"]["preview_token"])["result"]
        assert not result["backup_created"] and result["engineering_merge"]["inserts"] == 1
        assert _inventory(hosts[0]) == _inventory(hosts[1])
        assert _asset(_inventory(hosts[0]), fresh["device_uuid"])["group_id"] == shared_group

        local = _device(sender, "Only in A", "198.51.100.75", shared_group)
        stable_a = _inventory(hosts[0])
        again = roots[1] / "reexport-again-from-b.zip"
        new_manifest, new_digest = _export(receiver, again)
        assert len({exported["package_id"], export_b["package_id"], new_manifest["package_id"]}) == 3
        assert len({source_sha, b_sha, new_digest}) == 3
        no_op = _deliver(again, roots[0] / "inbox")
        preview = _inspect(sender, no_op)
        assert preview["can_import"]
        assert preview["engineering_merge"]["inserts"] == preview["engineering_merge"]["updates"] == 0
        assert not preview["engineering_merge"]["conflicts"]
        _receive(sender, no_op, token=preview["engineering_merge"]["preview_token"])
        assert _inventory(hosts[0]) == stable_a
        assert _all_names(_inventory(hosts[0])) == {"Original TEST switch", "B discovery before collision", "Only in A"}

        # Model a receiver with the same stable device UUID but a different
        # local SQLite ID; the incoming number is now unused on this receiver.
        shared_uuid = fresh["device_uuid"]
        db_path = hosts[0].site_db_path(SITE)
        original_local_id = _asset(stable_a, shared_uuid)["local_id"]
        alternate_local_id = max(row["local_id"] for row in stable_a) + 100
        with closing(Database(db_path).connect()) as db, db:
            db.execute("UPDATE devices SET id=? WHERE device_uuid=?", (alternate_local_id, shared_uuid))
        diverged_fingerprint = _business_fingerprint(hosts[0])
        split_id = _inspect(sender, no_op)
        assert not split_id["can_import"]
        assert split_id["conflict_count"] == 1
        assert split_id["engineering_merge"]["device_conflict_counts"] == {"DEVICE_STABLE_UUID_DIFFERENT_LOCAL_ID": 1}
        assert "同一稳定设备 UUID 在两端的本地编号不同" in split_id["engineering_conflict_reason"]
        split_failure = _receive(sender, no_op, token=split_id["engineering_merge"]["preview_token"], expected="FAILED")
        assert "同一稳定设备 UUID 在两端的本地编号不同" in split_failure["error_message"]
        assert _business_fingerprint(hosts[0]) == diverged_fingerprint

        # The incoming number can also be occupied by an unrelated local device
        # while the same stable UUID still exists under the alternate number.
        local_only_uuid = local["device_uuid"]
        local_only_id = _asset(stable_a, local_only_uuid)["local_id"]
        with closing(Database(db_path).connect()) as db, db:
            db.execute("UPDATE devices SET id=? WHERE device_uuid=?", (original_local_id, local_only_uuid))
        occupied_fingerprint = _business_fingerprint(hosts[0])
        occupied = _inspect(sender, no_op)
        assert not occupied["can_import"] and occupied["conflict_count"] == 1
        assert occupied["engineering_merge"]["device_conflict_counts"] == {"DEVICE_LOCAL_ID_COLLISION": 1}
        locator = f"包内编号 {original_local_id} 的稳定 UUID 在接收端已有编号 {alternate_local_id}"
        assert locator in occupied["engineering_conflict_reason"]
        occupied_failure = _receive(sender, no_op, token=occupied["engineering_merge"]["preview_token"], expected="FAILED")
        assert locator in occupied_failure["error_message"]
        assert _business_fingerprint(hosts[0]) == occupied_fingerprint
        assert _asset(_inventory(hosts[0]), shared_uuid)["local_id"] == alternate_local_id
        assert _asset(_inventory(hosts[0]), local_only_uuid)["local_id"] == original_local_id
        with closing(Database(db_path).connect()) as db, db:
            db.execute("UPDATE devices SET id=? WHERE device_uuid=?", (local_only_id, local_only_uuid))
            db.execute("UPDATE devices SET id=? WHERE device_uuid=?", (original_local_id, shared_uuid))
        assert _inventory(hosts[0]) == stable_a

        independently_added = _device(receiver, "Only in B, same integer ID", "198.51.100.76", shared_group)
        assert independently_added["device_uuid"] != local["device_uuid"]
        local_row = _asset(stable_a, local["device_uuid"])
        other_local_row = _asset(_inventory(hosts[1]), independently_added["device_uuid"])
        assert local_row["local_id"] == other_local_row["local_id"]
        assert local_row["group_id"] == other_local_row["group_id"]
        returned_collision = roots[1] / "local-id-collision.zip"
        collision_manifest, _ = _export(receiver, returned_collision)
        assert collision_manifest["site_uuid"] == export_b["site_uuid"]
        collision = _deliver(returned_collision, roots[0] / "inbox")
        sender_hash = _business_fingerprint(hosts[0])
        collision_preview = _inspect(sender, collision)
        assert not collision_preview["can_import"]
        assert collision_preview["engineering_merge"]["device_conflict_counts"] == {"DEVICE_LOCAL_ID_COLLISION": 1}
        assert "不同设备 UUID" in collision_preview["engineering_conflict_reason"]
        assert "接收端已有编号" not in collision_preview["engineering_conflict_reason"]
        failure = _receive(sender, collision, token=collision_preview["engineering_merge"]["preview_token"], expected="FAILED")
        assert "不同设备 UUID" in failure["error_message"]
        assert _inventory(hosts[0]) == stable_a and _business_fingerprint(hosts[0]) == sender_hash

        edited = _device(sender, "Local edit of original A", "198.51.100.73", shared_group, update_uuid=original_uuid)
        assert edited["device_uuid"] == original_uuid
        edited_rows = _inventory(hosts[0])
        edited_hash = _business_fingerprint(hosts[0])
        changed = _inspect(sender, collision)
        assert not changed["can_import"] and changed["conflict_count"] == 2
        assert changed["engineering_merge"]["device_conflict_counts"] == {
            "DEVICE_LOCAL_ID_COLLISION": 1, "DEVICE_STABLE_UUID_CONTENT_CONFLICT": 1,
        }
        _receive(sender, collision, token=changed["engineering_merge"]["preview_token"], expected="FAILED")
        assert _inventory(hosts[0]) == edited_rows and _business_fingerprint(hosts[0]) == edited_hash

        # New source snapshot: a new device, an edited stable device and an
        # earlier shared device now absent. Only setup uses direct SQL.
        omitted = fresh["device_uuid"]
        newcomer = _device(receiver, "New in revised source", "198.51.100.77", shared_group)
        _device(receiver, "Source edit in newer package", "198.51.100.73", shared_group, update_uuid=original_uuid)
        with closing(Database(hosts[1].site_db_path(SITE)).connect()) as db, db:
            db.execute("DELETE FROM devices WHERE device_uuid=?", (omitted,))
        assert omitted not in {row["device_uuid"] for row in _inventory(hosts[1])}
        assert _asset(_inventory(hosts[1]), newcomer["device_uuid"])["local_id"] not in {
            row["local_id"] for row in edited_rows
        }

        observed = "2026-12-21T09:00:00Z"
        relative_raw = "files/g07-test/raw/omitted-device.log"
        local_raw = hosts[0].site_dir(SITE) / relative_raw
        local_raw.parent.mkdir(parents=True)
        local_raw.write_bytes(b"receiver-only optical observation: -22.5 dBm")
        with closing(Database(db_path).connect()) as db, db:
            db.execute(
                "INSERT INTO device_optical_modules_history(device_uuid,interface_name,rx_power,"
                "collected_at,created_at,raw_log_path,site_id) VALUES (?,?,?,?,?,?,?)",
                (omitted, "GE1/0/1", "-22.5", observed, observed, relative_raw, SITE),
            )
        raw_hash = _sha(local_raw)
        preserved = _business_fingerprint(hosts[0])
        revised_path = roots[1] / "revised-source.zip"
        revised_manifest, _ = _export(receiver, revised_path)
        assert revised_manifest["package_id"] != collision_manifest["package_id"]
        revised = _deliver(revised_path, roots[0] / "inbox")
        revised_preview = _inspect(sender, revised)
        assert not revised_preview["can_import"]
        assert revised_preview["engineering_merge"]["inserts"] == 1
        assert revised_preview["engineering_merge"]["device_conflict_counts"]["DEVICE_STABLE_UUID_CONTENT_CONFLICT"] == 1
        _receive(sender, revised, token=revised_preview["engineering_merge"]["preview_token"], expected="FAILED")
        assert _business_fingerprint(hosts[0]) == preserved
        assert _sha(local_raw) == raw_hash
        with closing(Database(db_path).connect_readonly()) as db:
            assert tuple(db.execute(
                "SELECT rx_power,raw_log_path FROM device_optical_modules_history WHERE device_uuid=?",
                (omitted,),
            ).fetchone()) == ("-22.5", relative_raw)
        assert omitted in {row["device_uuid"] for row in _inventory(hosts[0])}
        assert newcomer["device_uuid"] not in {row["device_uuid"] for row in _inventory(hosts[0])}
        assert _inventory(hosts[1], OTHER) == independent and _sha(source_package) == source_sha
        assert a_sites.manager.load_site_metadata(SITE)["site_uuid"] == b_sites.manager.load_site_metadata(SITE)["site_uuid"]
        assert {root for root, _ in worker_processes} == {path.data_root for path in hosts}

    assert len({process.pid for _, process in worker_processes}) == len(worker_processes)
    assert all(process.pid != os.getpid() and process.poll() is not None for _, process in worker_processes)
    assert _tree_signature(third) == third_before



@pytest.mark.skipif(os.name != "posix", reason="Desktop fixture uses local Linux worker processes")
def test_unchanged_device_resave_does_not_block_lightweight_addition_or_local_ap_history(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories import device_repository

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    host_root, receiver_root = tmp_path / "host", tmp_path / "receiver"
    with _client(host_root) as host, _client(receiver_root) as receiver:
        host_paths, receiver_paths = host.app.state.paths, receiver.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "Shared TEST equipment")
        device = _device(host, "Original TEST inventory", "198.51.100.80", group)
        ctl = _call(host, "POST", f"{DEVICES}/devices", 201, json={
            "name": "TEST controller", "primary_address": "192.0.2.81", "group_id": group,
            "device_vendor": "H3C", "device_type": "AC",
        })["device"]
        initial = host_root / "initial.zip"
        _export(host, initial)
        _receive(receiver, _deliver(initial, receiver_root / "inbox"), first=True)
        _switch(receiver, SITE)
        ap_repo = AcRepository(Database(receiver_paths.site_db_path(SITE)))
        ap = {"ap_name": "Receiver-only AP", "ap_mac": "0200-0000-ab01", "serial_number": "D26-LOCAL-AP",
              "lldp_local_interface": "GE1/0/1", "lldp_neighbor_name": "TEST switch",
              "lldp_neighbor_mac": "02:00:00:00:ab:02", "lldp_neighbor_interface": "GE1/0/8"}
        ap_uuid = ap_repo.upsert_fit_ap_resource(ctl["device_uuid"], ap)["ap_uuid"]
        ap_repo.upsert_fit_ap_resource(ctl["device_uuid"], {**ap, "lldp_neighbor_interface": "GE1/0/9"})
        lldp_path = f"/api/ac-management/aps/{ap_uuid}/history/lldp"
        scope = {"expected_site_id": SITE}
        old_history = _call(receiver, "GET", lldp_path, params=scope)
        assert old_history["total"] == 1
        raw = receiver_paths.site_dir(SITE) / "files/ap-local/raw/local-observation.log"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"synthetic receiver-only AP observation")
        raw_sha = _sha(raw)

        def device_record(paths):
            with closing(Database(paths.site_db_path(SITE)).connect_readonly()) as db:
                db.row_factory = sqlite3.Row
                return dict(db.execute("SELECT * FROM devices WHERE device_uuid=?", (device["device_uuid"],)).fetchone())

        old_target = device_record(receiver_paths)
        old_source = device_record(host_paths)
        later = datetime.fromisoformat(old_source["updated_at"]) + timedelta(seconds=10)

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return later if tz is None else later.astimezone(tz)

        with monkeypatch.context() as clock:
            clock.setattr(device_repository, "datetime", Later)
            _device(host, "Original TEST inventory", "198.51.100.80", group, update_uuid=device["device_uuid"])
        new_source = device_record(host_paths)
        assert {key for key in old_source if old_source[key] != new_source[key]} == {"updated_at"}
        added = _device(host, "New legitimate device", "198.51.100.83", group)
        revised = host_root / "revised.zip"
        _export(host, revised)
        received = _deliver(revised, receiver_root / "inbox")
        preview = _inspect(receiver, received)
        assert preview["can_import"], preview["engineering_merge"]["conflicts"]
        assert preview["engineering_merge"]["inserts"] == 1
        assert preview["engineering_merge"]["updates"] == 0
        result = _receive(receiver, received, token=preview["engineering_merge"]["preview_token"])["result"]
        assert result["engineering_merge"]["inserts"] == 1 and result["engineering_merge"]["updates"] == 0
        assert _asset(_inventory(receiver_paths), added["device_uuid"])["name"] == "New legitimate device"
        assert device_record(receiver_paths) == old_target
        assert _call(receiver, "GET", lldp_path, params=scope) == old_history
        assert _sha(raw) == raw_sha
        assert ap_repo.list_fit_ap_resources(ctl["device_uuid"])[0]["ap_uuid"] == ap_uuid

        accepted_state = _business_fingerprint(receiver_paths)
        repeated = _inspect(receiver, received)
        assert repeated["can_import"] and repeated["engineering_merge"]["inserts"] == repeated["engineering_merge"]["updates"] == 0
        replay = _receive(receiver, received, token=repeated["engineering_merge"]["preview_token"])["result"]
        assert replay["engineering_merge"]["inserts"] == replay["engineering_merge"]["updates"] == 0
        assert _business_fingerprint(receiver_paths) == accepted_state

        with monkeypatch.context() as clock:
            clock.setattr(device_repository, "datetime", Later)
            _device(host, "Actually changed inventory name", "198.51.100.80", group, update_uuid=device["device_uuid"])
        changed_source = device_record(host_paths)
        assert {key for key in new_source if new_source[key] != changed_source[key]} == {"name"}
        blocked_device = _device(host, "Blocked candidate device", "198.51.100.84", group)
        blocked_package = host_root / "real-change.zip"
        _export(host, blocked_package)
        blocked = _deliver(blocked_package, receiver_root / "inbox")
        protected = _business_fingerprint(receiver_paths)
        blocked_preview = _inspect(receiver, blocked)
        assert not blocked_preview["can_import"] and blocked_preview["engineering_merge"]["inserts"] == 1
        assert blocked_preview["engineering_merge"]["device_conflict_counts"] == {"DEVICE_STABLE_UUID_CONTENT_CONFLICT": 1}
        failure = _receive(receiver, blocked, token=blocked_preview["engineering_merge"]["preview_token"], expected="FAILED")
        for diagnostic in (blocked_preview["engineering_merge"]["conflicts"], failure):
            serialized = json.dumps(diagnostic, ensure_ascii=False)
            assert "资料内容不同" in serialized
            assert all(detail not in serialized for detail in (
                "Actually changed inventory name", "Original TEST inventory", "198.51.100.80", device["device_uuid"],
            ))
        assert _business_fingerprint(receiver_paths) == protected
        assert blocked_device["device_uuid"] not in {row["device_uuid"] for row in _inventory(receiver_paths)}
        assert _call(receiver, "GET", lldp_path, params=scope) == old_history and _sha(raw) == raw_sha


@pytest.mark.parametrize("other_controller", [False, True])
def test_migration_merge_ac_serial_checks_same_controller_in_plan_and_apply(tmp_path, other_controller):
    from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
    from netconsole.services.lightweight_site_database import merge_engineering

    source, target = tmp_path / "incoming.db", tmp_path / "target.db"
    for file, row in (
        (source, (8, "other-ac" if other_controller else "same-ac", "incoming-ap", "d26-serial")),
        (target, (7, "same-ac", "existing-ap", "D26-SERIAL")),
    ):
        with closing(Database(file).connect()) as db, db:
            db.executescript(
                """CREATE TABLE ac_fit_ap_resources (
                    id INTEGER PRIMARY KEY, ac_device_uuid TEXT NOT NULL, ap_uuid TEXT NOT NULL,
                    serial_number TEXT, serial_identity_key TEXT,
                    UNIQUE(ac_device_uuid, ap_uuid), UNIQUE(ac_device_uuid, serial_identity_key)
                );
                CREATE TABLE rail_infra_relation_audit (
                    audit_id TEXT, site_id TEXT, operation TEXT, payload_json TEXT, created_at TEXT
                );"""
            )
            db.execute("INSERT INTO ac_fit_ap_resources VALUES (?, ?, ?, ?, ?)",
                       (*row, fit_ap_serial_identity_key(row[-1])))
    before = (source.read_bytes(), target.read_bytes())
    preview = merge_engineering(source, target, apply=False, package_id="synthetic", migration=True)
    applied = merge_engineering(source, target, apply=True, package_id="synthetic", migration=True,
                                expected_preview=preview["preview_token"])
    assert source.read_bytes() == before[0]
    if other_controller:
        assert preview["conflicts"] == applied["conflicts"] == []
        assert preview["inserts"] == applied["inserts"] == 1
        with closing(Database(target).connect_readonly()) as db:
            db.row_factory = None
            assert db.execute("SELECT ap_uuid FROM ac_fit_ap_resources ORDER BY id").fetchall() == [
                ("existing-ap",), ("incoming-ap",),
            ]
    else:
        assert preview["inserts"] == applied["inserts"] == 0
        assert preview["conflicts"] == applied["conflicts"] == [
            "同一 AC 的 FIT-AP 序列号已归属另一设备，未导入或覆盖。",
        ]
        assert target.read_bytes() == before[1]


@pytest.mark.skipif(os.name != "posix", reason="cloud Desktop fixture uses local Linux worker processes")
def test_lightweight_preview_and_worker_reject_duplicate_ac_serial_across_two_discoveries(tmp_path, monkeypatch):
    from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
    from netconsole.repositories.ac_repository import AcRepository

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    host_root, receiver_root = tmp_path / "host", tmp_path / "receiver"
    with _client(host_root) as host, _client(receiver_root) as receiver:
        host_paths, receiver_paths = host.app.state.paths, receiver.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        ctl = _call(host, "POST", f"{DEVICES}/devices", 201, json={
            "name": "TEST controller", "primary_address": "192.0.2.81",
            "group_id": _group(host, "Shared TEST equipment"),
            "device_vendor": "H3C", "device_type": "AC",
        })["device"]
        initial = host_root / "initial.zip"
        _export(host, initial)
        _receive(receiver, _deliver(initial, receiver_root / "inbox"), first=True)
        _switch(receiver, SITE)
        ac_id = ctl["device_uuid"]
        left = "D26-SERIAL-SHARED"
        right = "d26-serial-shared"
        assert fit_ap_serial_identity_key(left) == fit_ap_serial_identity_key(right)
        host_db = Database(host_paths.site_db_path(SITE))
        target_db = Database(receiver_paths.site_db_path(SITE))
        incoming = AcRepository(host_db).upsert_fit_ap_resource(ac_id, {
            "ap_name": "Sender discovery", "ap_mac": "0200-0000-ab01", "serial_number": left,
        })
        existing = AcRepository(target_db).upsert_fit_ap_resource(ac_id, {
            "ap_name": "Receiver discovery", "ap_mac": "0200-0000-ab02", "serial_number": right,
        })
        assert incoming["ap_uuid"] != existing["ap_uuid"]
        with closing(host_db.connect_readonly()) as db:
            row_id = db.execute(
                "SELECT id FROM ac_fit_ap_resources WHERE ac_device_uuid=? AND ap_uuid=?",
                (ac_id, incoming["ap_uuid"]),
            ).fetchone()[0]
        with closing(target_db.connect()) as db, db:
            # The mismatch is a stable serial conflict, not a local integer-ID collision.
            db.execute("UPDATE ac_fit_ap_resources SET id=? WHERE ac_device_uuid=? AND ap_uuid=?",
                       (row_id + 500, ac_id, existing["ap_uuid"]))
            assert not db.execute("SELECT 1 FROM ac_fit_ap_resources WHERE id=?", (row_id,)).fetchone()
        output = host_root / "independent-discovery.zip"
        _export(host, output)
        received = _deliver(output, receiver_root / "inbox")
        target_state = _business_fingerprint(receiver_paths)
        source_hash = _sha(host_db.path)
        package_hash = _sha(received)

        preview = _inspect(receiver, received)
        assert not preview["can_import"]
        assert preview["engineering_merge"]["inserts"] == 0
        failure = _receive(receiver, received, expected="FAILED")
        for diagnostic in (preview["engineering_merge"]["conflicts"], failure):
            serialized = json.dumps(diagnostic, ensure_ascii=False)
            assert "序列号已归属另一设备" in serialized
            assert not any(value in serialized for value in (left, right, incoming["ap_uuid"], existing["ap_uuid"], "UNIQUE"))
        assert _business_fingerprint(receiver_paths) == target_state
        assert (_sha(host_db.path), _sha(received)) == (source_hash, package_hash)
        rows = AcRepository(target_db).list_fit_ap_resources(ac_id)
        assert [row["ap_uuid"] for row in rows] == [existing["ap_uuid"]]


def _all_names(rows):
    return {row["name"] for row in rows}



def _business_fingerprint(paths):
    return (
        _inventory(paths),
        _sha(paths.site_db_path(SITE)),
        _sha(paths.site_dir(SITE) / "site_meta.json"),
    )


def _untouched_root(tmp_path):
    root = tmp_path / "unrelated-inherited-root"
    root.mkdir()
    (root / "canary.txt").write_text("untouched isolated TEST root", encoding="utf-8")
    return root


def _tree_signature(root):
    return {
        item.relative_to(root).as_posix(): _sha(item) if item.is_file() else "<directory>"
        for item in root.rglob("*")
    }


@pytest.mark.parametrize("fault", [
    "obsolete_unbound", "other_data_root", "changed_registry", "replaced_runtime_root",
    "replaced_lock_namespace", "replaced_site_namespace", "wrong_inherited_runtime",
])
def test_real_worker_rejects_stale_or_mismatched_import_authority(tmp_path, fault):
    third = _untouched_root(tmp_path)
    host = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    host.app_root.mkdir()
    host.runtime_dir.mkdir(parents=True)
    sites = SiteApplicationService(host)
    sites.create_site(SITE, SITE)
    original = _business_fingerprint(host)
    pin = freeze_site_import_scope(host)
    params = {
        "site_id": SITE, "app_root": str(host.app_root), "data_root": str(host.data_root),
        "site_import_scope": pin, "package_path": str(tmp_path / "must-not-be-opened.zip"),
    }
    env = {**os.environ, "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
           "NETCONSOLE_DATA_ROOT": str(third)}
    env.pop("NETCONSOLE_RUNTIME_ROOT", None)
    if fault == "obsolete_unbound":
        for key in ("app_root", "data_root", "site_import_scope"):
            params.pop(key)
    elif fault == "other_data_root":
        params["data_root"] = str(third)
    elif fault == "changed_registry":
        sites.create_site(OTHER, OTHER)
    elif fault == "replaced_runtime_root":
        host.runtime_dir.rename(host.runtime_dir.with_name("old-runtime"))
        host.runtime_dir.mkdir()
    elif fault == "replaced_lock_namespace":
        host.locks_dir.rename(host.locks_dir.with_name("old-locks"))
        host.locks_dir.mkdir()
    elif fault == "replaced_site_namespace":
        host.sites_dir.rename(host.sites_dir.with_name("old-sites"))
        host.sites_dir.mkdir()
    else:
        env["NETCONSOLE_RUNTIME_ROOT"] = str(third)
    root_before = _tree_signature(third)
    job = JobSpec(uuid4().hex, "site_import", params)
    spec = tmp_path / "scheduled-job.json"
    spec.write_text(json.dumps(job.to_dict()), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "netconsole.background_worker", "--job", str(spec)],
        env=env, capture_output=True, text=True, check=False, timeout=15,
    )
    assert result.returncode == 1
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert events and all(event.get("stage") != "publish" for event in events)
    assert events[-1]["type"] == "error" and "SITE_IMPORT_SCOPE_CONFLICT" in events[-1]["error"]
    assert _tree_signature(third) == root_before
    if fault == "replaced_site_namespace":
        # The rejected Worker left the substitute namespace empty. Restore the
        # fixture's original namespace only to verify its unchanged bytes.
        host.sites_dir.rmdir()
        host.sites_dir.with_name("old-sites").rename(host.sites_dir)
    assert _business_fingerprint(host) == original
