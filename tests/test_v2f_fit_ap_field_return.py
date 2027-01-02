"""T09 slice: existing Desktop HTTP/Workers, and D17 AC discovery with synthetic CLI only."""
from __future__ import annotations

import json
import os
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.core.runtime_mode import DataEnvironmentMode
from netconsole.services import h3c_ac_collect_service as collector
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_runner import run_job
from netconsole.services.site_import_scope import freeze_site_import_scope
from netconsole.services.site_sync import _apply_database_plan, _plan_database_merge
from netconsole.repositories.ac_repository import AcRepository
from tests.test_site_storage_api import _client
from tests.test_v2d_lightweight_roundtrip import _call, _deliver, _device, _group, _inventory, _make_site, _switch, _wait
from tests.test_v2f_lightweight_ten_imports import _sha

SITE = "f19-shared"
OTHER = "f19-independent"
SITES = "/api/v1/sites"
APS = "/api/ac-management/aps"
DEVICES = "/api/device-management/devices"
AP_NAME = "TEST-DUPLICATE-AP"
AP_IP = "198.51.100.19"


def _controller(client, address, *, group, device_uuid=None):
    return _call(
        client, "PUT" if device_uuid else "POST",
        f"{DEVICES}/{device_uuid}" if device_uuid else DEVICES,
        200 if device_uuid else 201,
        json=dict(
            name=f"TEST controller {address}", primary_address=address, group_id=group,
            device_vendor="H3C", device_type="AC", ssh_enabled=True,
            ssh_username="synthetic-admin", ssh_password="synthetic-fixture-password",
            telnet_enabled=False, snmp_enabled=False,
        ),
    )["device"]


def _export(client, output, kind):
    task = _call(client, "POST", f"{SITES}/{SITE}/export", 202,
                 json={"package_type": kind, "destination_path": str(output)})
    assert task["task_type"] == "site_export"
    result = _wait(client, task)["result"]
    assert result["package_type"] == kind and output.is_file()
    with zipfile.ZipFile(output) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    return result, manifest, _sha(output)


def _publish(client, package, *, authority=None):
    payload = {"package_path": str(package), "site_id": SITE}
    if authority:
        payload["return_authority"] = authority
    task = _call(client, "POST", f"{SITES}/import", 202, json=payload)
    assert task["task_type"] == "site_import"
    return _wait(client, task)["result"]


def _discover(paths, controller, *, serial, mac, label, monkeypatch, lldp_port=None, observed_at=None):
    required = collector.FIT_AP_RESOURCE_REQUIRED_COMMANDS
    outputs = {
        "display version": "H3C Comware Software, Version 7.1.070, Release 6607P20",
        required[0]: f"Total number of APs: 1\n{AP_NAME} 19 R WA6624X {serial} TEST-GROUP 1d\n",
        required[1]: f"AP address\n{AP_NAME} {AP_IP} {mac}\n",
        required[2]: f"{AP_NAME} 1 up 36 20 12 17 0\n",
        "display wlan ap unauthenticated": "format not recognized",
    }
    if lldp_port is not None:
        outputs["display wlan ap all lldp"] = (
            "AP name Local Interface Neighbor Name Neighbor MAC Neighbor Interface\n"
            f"{AP_NAME} GE1/0/2 TEST-SW 0200-0000-19ff GigabitEthernet2/0/{lldp_port}\n"
        )
    calls = []

    class Session:
        def send_command_timing(self, command, **_kwargs):
            calls.append(command)
            return outputs.get(command, "")

        def disconnect(self):
            pass

    def fake_transport(**args):
        assert args.get("host") == controller["primary_address"]
        return Session()

    with monkeypatch.context() as isolated:
        if observed_at is not None:
            isolated.setattr(collector, "_now", lambda: observed_at)
        isolated.setattr(collector.netmiko_connection, "ConnectHandler", fake_transport)
        isolated.setenv("NETCONSOLE_DATA_ROOT", str(paths.data_root))
        result = run_job(BackgroundJob(
            job_id=label, task_type="ac_fit_ap_resources_refresh", params={
                "mode": "collect", "device_uuid": controller["device_uuid"], "site_name": SITE,
                "db_path": str(paths.site_db_path(SITE)), "app_root": str(paths.app_root),
                "data_root": str(paths.data_root),
            },
        ))
    assert result.ok, result.error
    assert result.result["persisted_components"] == ["FIT_AP"]
    assert all(command in calls for command in required)
    picked = [row for row in _records(paths) if row["serial"] == serial and row["ac_id"] == controller["device_uuid"]]
    assert len(picked) == 1, picked
    assert picked[0]["mac"] == mac and picked[0]["ip"] == AP_IP and picked[0]["channel"] == "36"
    return picked[0]


def _records(paths, site=SITE):
    with closing(Database(paths.site_db_path(site)).connect_readonly()) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("""
            SELECT r.id AS resource_id, e.id AS entity_id, r.ac_device_uuid AS ac_id, r.ap_uuid AS uuid,
                   r.ap_name AS name, r.ap_ip AS ip, r.ap_mac AS mac, r.serial_number AS serial,
                   r.model, r.group_name, r.rid1_channel AS channel, r.collect_run_uuid AS collect_run,
                   e.serial_number AS entity_serial, e.ap_mac AS entity_mac, e.site_id AS entity_site
            FROM ac_fit_ap_resources r LEFT JOIN ap_entities e ON e.ap_uuid = r.ap_uuid
            ORDER BY r.ac_device_uuid, r.ap_uuid
        """)]


def _scope_hash(paths, site=SITE):
    return _sha(paths.site_db_path(site)), _sha(paths.site_dir(site) / "site_meta.json"), _records(paths, site)


def _audit_workers(client, owner, worker_processes, monkeypatch):
    adapter = client.app.state.site_process_adapter
    popen = adapter._popen_factory

    def audit(*args, **kwargs):
        argv = tuple(args[0])
        assert "netconsole.background_worker" in argv
        job = json.loads(Path(argv[argv.index("--job") + 1]).read_bytes())
        assert job["params"]["data_root"] == str(owner.data_root)
        assert job["params"]["app_root"] == str(owner.app_root)
        assert kwargs["env"]["NETCONSOLE_DATA_ROOT"] == str(owner.data_root)
        if job["task_type"] == "site_import":
            assert job["params"]["site_import_scope"] == freeze_site_import_scope(owner)
        process = popen(*args, **kwargs)
        worker_processes.append((owner.data_root, job, process))
        return process

    monkeypatch.setattr(adapter, "_popen_factory", audit)


@pytest.mark.skipif(os.name != "posix", reason="cloud Desktop child Worker")
@pytest.mark.parametrize("scenario", ["different-serial", "same-serial", "changed-serial", "resolved-serial", "lldp-history", "lldp-pair", "lldp-tied"])
def test_issued_field_package_and_return_roundtrip_reads_new_fit_ap_with_same_name_address_int_isolated(
    tmp_path, monkeypatch, scenario,
):
    lldp_history = scenario.startswith("lldp-")
    lldp_pair = scenario in {"lldp-pair", "lldp-tied"}
    admitted_lldp_count = {"lldp-history": 1, "lldp-pair": 2}.get(scenario, 0)
    same_serial = scenario == "same-serial"
    resolved_serial = scenario == "resolved-serial"
    changed_serial = scenario == "changed-serial" or resolved_serial
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    main_root, collecting_root = (tmp_path / child for child in ("host", "collector"))
    third = tmp_path / "unrelated-data-root"
    third.mkdir()
    (third / "canary.txt").write_text("NO WRITES to inherited root", encoding="utf-8")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(third))
    workers = []
    with _client(main_root) as host, _client(collecting_root) as station:
        host_paths, station_paths = host.app.state.paths, station.app.state.paths
        assert host_paths.data_root != station_paths.data_root
        assert host_paths.data_environment.mode is station_paths.data_environment.mode is DataEnvironmentMode.TEST
        for app_client, paths in ((host, host_paths), (station, station_paths)):
            _audit_workers(app_client, paths, workers, monkeypatch)
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "TEST controllers")
        ac1 = _controller(host, "192.0.2.61", group=group)
        ac2 = _controller(host, "192.0.2.62", group=group)
        assert _records(host_paths) == []
        assert _call(host, "GET", APS, params={"expected_site_id": SITE})["items"] == []

        existing_uuid = "11111111-1111-4111-8111-111111111120"
        if changed_serial:
            with closing(Database(host_paths.site_db_path(SITE)).connect()) as db:
                db.execute(
                    "INSERT INTO ap_entities(ap_uuid, site_id, serial_number, created_at, updated_at) "
                    "VALUES (?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (existing_uuid, SITE, "F19-BASE-SERIAL"),
                )
                db.commit()
        field = main_root / "issued.ncsite"
        issued, forward, field_sha = _export(host, field, "field_collection")
        assert forward["site_id"] == SITE and forward["baseline_id"] == issued["baseline_id"]
        assert issued["contains_credentials"] is False
        delivered = _deliver(field, collecting_root / "inbox")
        assert _sha(delivered) == field_sha
        restored = _publish(station, delivered)
        assert restored["package_type"] == "field_collection"
        _switch(station, SITE)
        assert _records(station_paths) == []
        collector_meta = json.loads((station_paths.site_dir(SITE) / "site_meta.json").read_bytes())
        assert collector_meta["site_uuid"] == forward["site_uuid"]
        assert collector_meta["sync_origin"]["source_package_id"] == forward["package_id"]
        assert collector_meta["sync_origin"]["baseline_id"] == forward["baseline_id"]
        for ac in (ac1, ac2):
            # Fake local credentials on the isolated machine, not copied from
            # the sanitized field package, and never forwarded outside this test.
            _controller(station, ac["primary_address"], group=group, device_uuid=ac["device_uuid"])
        # This host-only record is deliberately created after publication so
        # that it is absent from the return without exercising asset deletion.
        retained = _device(host, "Host-only switch retained", "198.51.100.191", group)
        assert retained["device_uuid"] not in {r["device_uuid"] for r in _inventory(station_paths, SITE)}

        station1 = _discover(station_paths, ac1, serial="F19-SERIAL-COLLECTOR", mac="0200-0000-19b1",
                             label="f19-from-ac1", monkeypatch=monkeypatch,
                             lldp_port=19 if lldp_history else None,
                             observed_at="2026-12-01T00:00:01+00:00" if lldp_pair else None)
        if lldp_history:
            first_station_uuid = station1["uuid"]
            station1 = _discover(station_paths, ac1, serial="F19-SERIAL-COLLECTOR", mac="0200-0000-19b1",
                                 label="f19-from-ac1-neighbor-change", monkeypatch=monkeypatch, lldp_port=20,
                                 observed_at="2026-12-01T00:00:02+00:00" if lldp_pair else None)
            if lldp_pair:
                station1 = _discover(
                    station_paths, ac1, serial="F19-SERIAL-COLLECTOR", mac="0200-0000-19b1",
                    label="f19-from-ac1-second-change", monkeypatch=monkeypatch, lldp_port=21,
                    observed_at=f"2026-12-01T00:00:0{3 if scenario == 'lldp-pair' else 2}+00:00",
                )
            assert station1["uuid"] == first_station_uuid
            station2 = None
        else:
            station2 = _discover(station_paths, ac2, serial="F19-SERIAL-COLLECTOR", mac="0200-0000-19b1",
                                 label="f19-from-ac2", monkeypatch=monkeypatch)
            assert station1["uuid"] == station2["uuid"] and station1["resource_id"] != station2["resource_id"]
            assert station1["entity_serial"] == station2["entity_serial"] == "F19-SERIAL-COLLECTOR"
        assert station1["entity_site"] == SITE
        assert _records(host_paths) == []

        local = _discover(host_paths, ac1, serial="f19-serial-collector" if same_serial else "F19-SERIAL-HOST",
                          mac="0200-0000-19a1",
                          label="f19-host-local", monkeypatch=monkeypatch)
        assert (local["name"], local["ip"]) == (station1["name"], station1["ip"])
        assert local["uuid"] != station1["uuid"] and local["mac"] != station1["mac"]
        assert local["resource_id"] == station1["resource_id"] and local["entity_id"] == station1["entity_id"]
        _make_site(host, OTHER)
        _switch(host, OTHER)
        _device(host, "Independent same IP", AP_IP, _group(host, "Independent TEST"))
        other_before = _scope_hash(host_paths, OTHER)
        _switch(host, SITE)
        if resolved_serial:
            with closing(Database(host_paths.site_db_path(SITE)).connect()) as db:
                assert db.execute(
                    "UPDATE ap_entities SET serial_number = ? WHERE ap_uuid = ?",
                    ("F19-LOCAL-SERIAL", existing_uuid),
                ).rowcount == 1
                db.commit()
        host_before = _scope_hash(host_paths)

        raw_rel = Path("files/fit-ap/raw/synthetic-sample.txt")
        raw_sample = b"synthetic FIT-AP capture"
        if changed_serial:
            # A baseline entity has a collector-side serial correction while the host
            # independently acquired another authority for the new serial.
            with closing(Database(station_paths.site_db_path(SITE)).connect()) as db:
                assert db.execute(
                    "UPDATE ap_entities SET serial_number = ? WHERE ap_uuid = ?",
                    ("f19-serial-host", existing_uuid),
                ).rowcount == 1
                db.commit()
        if same_serial or changed_serial:
            raw = station_paths.site_dir(SITE) / raw_rel
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_bytes(raw_sample)
        returned_path = collecting_root / "returned.ncresult"
        _, returned, returned_sha = _export(station, returned_path, "collection_return")
        export_task = workers[-1][1]["job_id"]
        assert _call(station, "GET", f"/api/tasks/{export_task}")["status"] == "COMPLETED"
        assert returned["site_uuid"] == forward["site_uuid"] and returned["baseline_id"] == forward["baseline_id"]
        assert returned["source_package_id"] == forward["package_id"]
        assert returned["source_machine_id"] != forward["source_machine_id"]
        authority = dict(package_sha256=returned_sha, site_uuid=forward["site_uuid"],
                         baseline_id=forward["baseline_id"], source_package_id=forward["package_id"])
        host_inbox = _deliver(returned_path, main_root / "inbox")
        params = {"package_path": str(host_inbox), "target_site_id": SITE, "return_authority": authority}
        wrong = _call(host, "POST", f"{SITES}/import/inspect", 422, json=params | {"target_site_id": OTHER})
        assert wrong["detail"]["code"] == "SITE_IMPORT_RETURN_AUTHORITY_MISMATCH"
        wrong_id = _call(host, "POST", f"{SITES}/import/inspect", 422, json=params | {
            "return_authority": authority | {"source_package_id": returned["package_id"]},
        })
        assert wrong_id["detail"]["code"] == "SITE_IMPORT_RETURN_AUTHORITY_MISMATCH"
        wrong_hash = _call(host, "POST", f"{SITES}/import", 422, json={
            "package_path": str(host_inbox), "site_id": SITE,
            "return_authority": authority | {"package_sha256": "0" * 64},
        })
        assert wrong_hash["detail"]["code"] == "SITE_IMPORT_RETURN_AUTHORITY_MISMATCH"
        assert _scope_hash(host_paths) == host_before and _scope_hash(host_paths, OTHER) == other_before

        planned = _call(host, "POST", f"{SITES}/import/inspect", json=params)
        if scenario == "lldp-history":
            raw_evidence = Path(f"files/rail_transit/trackside_ap/raw/ac/{station1['collect_run']}/{ac1['device_uuid']}.log")
            original_raw = (station_paths.site_dir(SITE) / raw_evidence).read_bytes()
            canonical_raw = host_paths.site_dir(SITE) / raw_evidence
            archived_raw = host_paths.site_dir(SITE) / "files/local-diagnostics/copied-ac-observation.log"
            archived_raw.parent.mkdir(parents=True)
            archived_raw.write_bytes(original_raw)
            assert not canonical_raw.exists()
            with_copy = _call(host, "POST", f"{SITES}/import/inspect", json=params)
        assert planned["target_site_id"] == SITE and planned["site_identity_match"]
        if lldp_history:
            unpinned = _call(host, "POST", f"{SITES}/import/inspect", json={
                "package_path": str(host_inbox), "target_site_id": SITE,
            })
            assert unpinned["new_records"] + admitted_lldp_count == planned["new_records"]
            assert unpinned["unsupported_records"] == planned["unsupported_records"] + admitted_lldp_count
        if resolved_serial:
            conflict, = planned["conflicts"]
            assert (conflict["entity_id"], conflict["field"]) == (existing_uuid, "serial_number")
            assert conflict.get("resolvable", True)
            assert conflict["local_value"] == "F19-LOCAL-SERIAL"
            assert conflict["returned_value"] == "f19-serial-host"
            collector_before = _scope_hash(station_paths)
            payload = {"package_path": str(host_inbox), "site_id": SITE, "return_authority": authority}
            target_raw = host_paths.site_dir(SITE) / raw_rel
            for item in ({"choice": "returned"}, {"choice": "manual", "manual_value": " Ｆ１９-SERIAL-HOST "}):
                submit = _call(host, "POST", f"{SITES}/import", 202, json=payload | {
                    "conflict_resolutions": [{"conflict_id": conflict["conflict_id"], **item}],
                })
                failed = _wait(host, submit, expected="FAILED")
                assert "FIT-AP 序列号" in str(failed) and "UNIQUE constraint" not in str(failed)
                assert workers[-1][1]["job_id"] == submit["task_id"]
                assert workers[-1][2].pid != os.getpid()
                assert not target_raw.exists()
                assert _scope_hash(host_paths) == host_before and _scope_hash(host_paths, OTHER) == other_before
                assert _scope_hash(station_paths) == collector_before and _sha(host_inbox) == returned_sha
            raw = _call(host, "POST", f"{SITES}/import", 202, json=payload | {"raw_only": True})
            assert _wait(host, raw)["result"]["new_files"] >= 1
            assert target_raw.read_bytes() == raw_sample and _sha(host_paths.site_db_path(SITE)) == host_before[0]
            keep = _call(host, "POST", f"{SITES}/import", 202, json=payload | {
                "conflict_resolutions": [{"conflict_id": conflict["conflict_id"], "choice": "local"}],
            })
            assert _wait(host, keep)["result"]["new_records"] >= 3
            with closing(Database(host_paths.site_db_path(SITE)).connect_readonly()) as host_db:
                assert host_db.execute("SELECT serial_number FROM ap_entities WHERE ap_uuid=?", (existing_uuid,)).fetchone()[0] == "F19-LOCAL-SERIAL"
                assert host_db.execute("SELECT serial_number FROM ap_entities WHERE ap_uuid=?", (local["uuid"],)).fetchone()[0] == local["serial"]
            assert target_raw.read_bytes() == raw_sample
            return
        if same_serial or changed_serial:
            conflict, = planned["conflicts"]
            assert planned["conflict_count"] == 1
            assert (conflict["entity_type"], conflict["field"], conflict["resolvable"]) == (
                "ap_entities", "__serial_identity__", False,
            )
            assert conflict["local_value"] == local["uuid"]
            assert conflict["returned_value"] == (existing_uuid if changed_serial else station1["uuid"])
            collector_before = _scope_hash(station_paths)
            submit = _call(host, "POST", f"{SITES}/import", 202, json={
                "package_path": str(host_inbox), "site_id": SITE, "return_authority": authority,
                "conflict_resolutions": [{"conflict_id": conflict["conflict_id"], "choice": "returned"}],
            })
            failed = _wait(host, submit, expected="FAILED")
            assert "FIT-AP 序列号" in str(failed) and "UNIQUE constraint" not in str(failed)
            assert workers[-1][1]["job_id"] == submit["task_id"]
            assert workers[-1][2].pid != os.getpid()
            assert _scope_hash(host_paths) == host_before and _scope_hash(host_paths, OTHER) == other_before
            assert _scope_hash(station_paths) == collector_before and _sha(host_inbox) == returned_sha
            target_raw = host_paths.site_dir(SITE) / raw_rel
            assert not target_raw.exists()
            raw_payload = {
                "package_path": str(host_inbox), "site_id": SITE, "return_authority": authority, "raw_only": True,
            }
            raw_task = _call(host, "POST", f"{SITES}/import", 202, json=raw_payload)
            result = _wait(host, raw_task)["result"]
            assert result["new_files"] >= 1 and result["new_records"] == result["updated_records"] == 0
            assert target_raw.read_bytes() == raw_sample
            assert _sha(host_paths.site_db_path(SITE)) == host_before[0] and _records(host_paths) == host_before[2]
            repeat_task = _call(host, "POST", f"{SITES}/import", 202, json=raw_payload)
            repeat = _wait(host, repeat_task)["result"]
            assert repeat["idempotent_replay"] and repeat["new_files"] == 0
            assert _scope_hash(host_paths, OTHER) == other_before and _scope_hash(station_paths) == collector_before
            return
        assert planned["new_records"] >= 3 and planned["conflict_count"] == 0
        assert planned["deletion_requests"] == 0
        if scenario == "lldp-tied":
            assert planned["lldp_history"] == {
                "admitted": 0, "already_present": 0, "skipped": 2, "reason": "ambiguous_batch",
            }
            raw_task = _call(host, "POST", f"{SITES}/import", 202, json={
                "package_path": str(host_inbox), "site_id": SITE, "return_authority": authority, "raw_only": True,
            })
            assert _wait(host, raw_task)["result"]["lldp_history"] == {
                "imported": 0, "already_present": 0, "skipped": 2, "reason": "raw_only",
            }
        first = _publish(host, host_inbox, authority=authority)
        if scenario == "lldp-history":
            assert with_copy["lldp_history"]["admitted"] == 1
            assert with_copy["new_files"] == planned["new_files"]
            assert with_copy["duplicate_files"] == planned["duplicate_files"]
            assert first["new_files"] == with_copy["new_files"]
            assert canonical_raw.read_bytes() == archived_raw.read_bytes() == original_raw
        if lldp_history:
            assert first["lldp_history"] == {
                "imported": admitted_lldp_count, "already_present": 0, "skipped": 2 if scenario == "lldp-tied" else 0,
                **({"reason": "ambiguous_batch"} if scenario == "lldp-tied" else {}),
            }
        _call(host, "GET", f"/api/tasks/{export_task}", 404)
        assert first["new_records"] == planned["new_records"] and first["backup_created"]
        assert first["deletion_requests_ignored"] == 0
        assert retained["device_uuid"] in {row["device_uuid"] for row in _inventory(host_paths, SITE)}

        imported = _records(host_paths)
        previous, = [row for row in imported if row["uuid"] == local["uuid"]]
        assert previous == local
        discovered = [row for row in imported if row["uuid"] == station1["uuid"]]
        assert len(discovered) == (1 if lldp_history else 2)
        with closing(Database(host_paths.site_db_path(SITE)).connect_readonly()) as host_db:
            merged_runs = {row[0] for row in host_db.execute("SELECT collect_run_uuid FROM collect_runs")}
        assert {row["collect_run"] for row in discovered} <= merged_runs
        assert len({row["entity_id"] for row in discovered}) == 1
        assert all(row["entity_id"] != station1["entity_id"] for row in discovered)
        for observed in discovered:
            from_ac = station1 if observed["ac_id"] == ac1["device_uuid"] else station2
            assert all(observed[key] == from_ac[key] for key in set(from_ac) - {"resource_id", "entity_id"})
            assert observed["resource_id"] != previous["resource_id"]
            page = _call(host, "GET", APS, params={"expected_site_id": SITE, "ac_id": observed["ac_id"]})
            [linked] = [row for row in page["items"] if row["id"] == observed["uuid"]]
            assert linked["ac_id"] == observed["ac_id"] and linked["ip"] == AP_IP
        lldp_uri = f"{APS}/{station1['uuid']}/history/lldp"
        if lldp_history:
            source_history = _call(station, "GET", lldp_uri, params={"expected_site_id": SITE})
            assert source_history["total"] == (2 if lldp_pair else 1)
            assert source_history["ac_device_uuid"] == ac1["device_uuid"]
            def evidence_rows(paths):
                with closing(Database(paths.site_db_path(SITE)).connect_readonly()) as database:
                    return [tuple(row) for row in database.execute(
                        "SELECT collect_run_uuid, source, raw_log_path, state_fingerprint "
                        "FROM fit_ap_lldp_history WHERE ap_uuid=? ORDER BY collect_run_uuid",
                        (station1["uuid"],),
                    )]
            evidence = evidence_rows(station_paths)
            assert station1["collect_run"] in {row[0] for row in evidence}
            for run, source, raw_path, fingerprint in evidence:
                assert source == "ac_bulk_lldp"
                assert raw_path.endswith(f"/{run}/{ac1['device_uuid']}.log") and len(fingerprint) == 64
            actual = _call(host, "GET", lldp_uri, params={"expected_site_id": SITE})
            assert actual["ac_device_uuid"] == ac1["device_uuid"]
            assert actual["total"] == admitted_lldp_count
            def public_events(rows):
                return [{key: value for key, value in row.items() if key != "id"} for row in rows]
            assert public_events(actual["items"]) == public_events(source_history["items"])[:admitted_lldp_count]
            assert evidence_rows(host_paths) == (evidence if admitted_lldp_count else [])
            with closing(Database(host_paths.site_db_path(SITE)).connect_readonly()) as host_db:
                assert not host_db.execute("SELECT 1 FROM fit_ap_lldp_current WHERE ap_uuid=?", (station1["uuid"],)).fetchone()
            published_events = actual["items"]
            unrelated = _call(host, "GET", f"{APS}/{local['uuid']}/history/lldp", params={"expected_site_id": SITE})
            assert unrelated["items"] == []
        assert _scope_hash(host_paths, OTHER) == other_before
        sealed = _scope_hash(host_paths)
        collector_before = _scope_hash(station_paths)
        again = _publish(host, host_inbox, authority=authority)
        assert again["idempotent_replay"] and not again["backup_created"]
        if lldp_history:
            assert again["lldp_history"] == {**first["lldp_history"], "imported": 0}
        assert again["import_id"] == first["import_id"]
        assert all(again[key] == 0 for key in ("new_records", "updated_records", "new_files", "new_tasks"))
        assert _scope_hash(host_paths) == sealed and _scope_hash(station_paths) == collector_before
        # A different package ID, with the same B business rows, also previews no
        # new/updated facts. This is stronger than same-package audit replay alone.
        fresh_path = collecting_root / "returned-again.ncresult"
        _, fresh_return, fresh_sha = _export(station, fresh_path, "collection_return")
        new_export_task = workers[-1][1]["job_id"]
        assert fresh_return["package_id"] != returned["package_id"]
        assert _call(station, "GET", f"/api/tasks/{new_export_task}")["status"] == "COMPLETED"
        fresh_inbox = _deliver(fresh_path, main_root / "inbox")
        fresh_pin = authority | {"package_sha256": fresh_sha}
        fresh = _call(host, "POST", f"{SITES}/import/inspect", json=params | {
            "package_path": str(fresh_inbox), "return_authority": fresh_pin,
        })
        assert fresh["new_records"] == fresh["updated_records"] == 0
        applied_fresh = _publish(host, fresh_inbox, authority=fresh_pin)
        assert applied_fresh["new_records"] == applied_fresh["updated_records"] == 0
        assert _call(host, "GET", f"/api/tasks/{export_task}")["status"] == "COMPLETED"
        _call(host, "GET", f"/api/tasks/{new_export_task}", 404)
        assert _records(host_paths) == imported and _scope_hash(host_paths, OTHER) == other_before
        if lldp_history:
            assert _call(host, "GET", lldp_uri, params={"expected_site_id": SITE})["items"] == published_events
        if scenario == "lldp-history":
            assert fresh["lldp_history"] == {"admitted": 0, "already_present": 1, "skipped": 0}
            assert applied_fresh["lldp_history"] == {"imported": 0, "already_present": 1, "skipped": 0}
            # Archived away locally: keep the existing logical event and its
            # preserved bytes, but do not claim the original locator was verified.
            retained_raw = archived_raw.with_name("retained-after-return.log")
            canonical_raw.rename(retained_raw)
            archived_copy_path = collecting_root / "returned-after-local-archive.ncresult"
            _, archived_manifest, archived_sha = _export(station, archived_copy_path, "collection_return")
            assert archived_manifest["package_id"] != fresh_return["package_id"]
            archived_inbox = _deliver(archived_copy_path, main_root / "inbox")
            archived_pin = authority | {"package_sha256": archived_sha}
            archived_preview = _call(host, "POST", f"{SITES}/import/inspect", json=params | {
                "package_path": str(archived_inbox), "return_authority": archived_pin,
            })
            existing_diagnostic = {"already_present": 1, "skipped": 0, "existing_raw_unverified": 1}
            assert archived_preview["lldp_history"] == {"admitted": 0, **existing_diagnostic}
            archived_result = _publish(host, archived_inbox, authority=archived_pin)
            assert archived_result["lldp_history"] == {"imported": 0, **existing_diagnostic}
            assert archived_result["new_records"] == archived_result["updated_records"] == 0
            audit_replay = _publish(host, archived_inbox, authority=archived_pin)
            assert audit_replay["idempotent_replay"]
            assert audit_replay["lldp_history"] == {"imported": 0, "already_present": 0, "skipped": 0}
            assert not canonical_raw.exists() and retained_raw.read_bytes() == archived_raw.read_bytes() == original_raw
            assert _call(host, "GET", lldp_uri, params={"expected_site_id": SITE})["items"] == published_events
            _discover(station_paths, ac1, serial="F19-SERIAL-COLLECTOR", mac="0200-0000-19b1",
                      label="f19-outside-single-event-bound", monkeypatch=monkeypatch, lldp_port=21)
            assert _call(station, "GET", lldp_uri, params={"expected_site_id": SITE})["total"] == 2
            extra_path = collecting_root / "outside-bound.ncresult"
            _, _, extra_sha = _export(station, extra_path, "collection_return")
            extra_inbox = _deliver(extra_path, main_root / "inbox")
            extra_pin = authority | {"package_sha256": extra_sha}
            extra = _call(host, "POST", f"{SITES}/import/inspect", json={
                "package_path": str(extra_inbox), "target_site_id": SITE, "return_authority": extra_pin,
            })
            assert extra["unsupported_records"] >= 2
            extra_task = _call(host, "POST", f"{SITES}/import", 202, json={
                "package_path": str(extra_inbox), "site_id": SITE, "return_authority": extra_pin,
                "conflict_resolutions": [
                    {"conflict_id": item["conflict_id"], "choice": "local"} for item in extra["conflicts"]
                ],
            })
            _wait(host, extra_task)
            assert _call(host, "GET", lldp_uri, params={"expected_site_id": SITE})["items"] == published_events
        assert _sha(host_inbox) == returned_sha and _sha(field) == field_sha

    assert {root for root, _, _ in workers} == {host_paths.data_root, station_paths.data_root}
    assert len({process.pid for _, _, process in workers}) == len(workers)
    assert all(process.pid != os.getpid() and process.poll() is not None for _, _, process in workers)
    assert [(third / "canary.txt").relative_to(third)] == [p.relative_to(third) for p in third.rglob("*")]
    assert (third / "canary.txt").read_text(encoding="utf-8") == "NO WRITES to inherited root"


@pytest.mark.skipif(os.name != "posix", reason="cloud Desktop child Worker")
def test_product_return_ignores_missing_baseline_ap_and_preserves_host_history(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    host_root, source_root = tmp_path / "host", tmp_path / "source"
    with _client(host_root) as host, _client(source_root) as source:
        host_paths, source_paths = host.app.state.paths, source.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "TEST controllers")
        host_ac = _controller(host, "192.0.2.61", group=group)
        source_ac = _controller(host, "192.0.2.62", group=group)
        common = dict(serial="F19-RETAINED-BASELINE", mac="0200-0000-19a1", monkeypatch=monkeypatch)
        _discover(host_paths, host_ac, **common, label="host-first", lldp_port=19)
        old = _discover(host_paths, host_ac, **common, label="host-change", lldp_port=20)
        history_route = f"{APS}/{old['uuid']}/history/lldp"
        scope = {"expected_site_id": SITE}
        old_history = _call(host, "GET", history_route, params=scope)
        assert old_history["total"] == 1
        history_raw = host_paths.site_dir(SITE) / (
            f"files/rail_transit/trackside_ap/raw/ac/{old['collect_run']}/{host_ac['device_uuid']}.log"
        )
        original_raw = history_raw.read_bytes()
        assert original_raw

        field = host_root / "issued.ncsite"
        _, issued, _ = _export(host, field, "field_collection")
        _publish(source, _deliver(field, source_root / "inbox"))
        _switch(source, SITE)
        assert old["uuid"] in {row["uuid"] for row in _records(source_paths)}
        _controller(source, source_ac["primary_address"], group=group, device_uuid=source_ac["device_uuid"])
        # Model a baseline AP missing from the returning snapshot, not a
        # deletion operation on the actual receiving site.
        with closing(Database(source_paths.site_db_path(SITE)).connect()) as db, db:
            assert db.execute("DELETE FROM ac_fit_ap_resources WHERE ap_uuid=?", (old["uuid"],)).rowcount == 1
            assert db.execute("DELETE FROM ap_entities WHERE ap_uuid=?", (old["uuid"],)).rowcount == 1
        new = _discover(source_paths, source_ac, serial="F19-INDEPENDENT-NEW", mac="0200-0000-19b1",
                        monkeypatch=monkeypatch, label="source-new")
        assert old["uuid"] not in {row["uuid"] for row in _records(source_paths)}

        returned = source_root / "return.ncresult"
        _, _, digest = _export(source, returned, "collection_return")
        inbox = _deliver(returned, host_root / "inbox")
        authority = {"package_sha256": digest, "site_uuid": issued["site_uuid"],
                     "baseline_id": issued["baseline_id"], "source_package_id": issued["package_id"]}
        inspected = _call(host, "POST", f"{SITES}/import/inspect", json={
            "package_path": str(inbox), "target_site_id": SITE, "return_authority": authority,
        })
        assert inspected["can_import"] and inspected["deletion_requests"] >= 2
        completed = _publish(host, inbox, authority=authority)
        assert completed["deletion_requests_ignored"] == inspected["deletion_requests"]
        rows = {row["uuid"]: row for row in _records(host_paths)}
        assert rows[old["uuid"]] == old and rows[new["uuid"]]["serial"] == new["serial"]
        assert _call(host, "GET", history_route, params=scope) == old_history
        assert history_raw.read_bytes() == original_raw


def test_missing_baseline_fit_ap_is_a_reported_non_action_not_a_delete(tmp_path):
    local, base, returned = [tmp_path / f"{role}.db" for role in ("host", "baseline", "returned")]
    for path in (local, base, returned):
        Database(path).initialize()
    for path in (local, base):
        AcRepository(Database(path)).upsert_fit_ap_resource("synthetic-owner", {
            "ap_uuid": "11111111-1111-4111-8111-111111111119",
            "ap_name": "retained synthetic AP", "ap_mac": "0200-0000-99a1", "serial_number": "F19-RETAINED",
        })
    with closing(Database(local).connect_readonly()) as connection:
        before = [tuple(row) for row in connection.execute("SELECT ap_uuid, serial_number FROM ac_fit_ap_resources")]
    plan = _plan_database_merge(local, base, returned)
    assert not plan.actions and not plan.conflicts and plan.deletion_requests == 2  # resource and physical authority row
    applied = _apply_database_plan(local, plan, {})
    assert applied["new_records"] == applied["updated_records"] == 0
    with closing(Database(local).connect_readonly()) as connection:
        assert [tuple(row) for row in connection.execute("SELECT ap_uuid, serial_number FROM ac_fit_ap_resources")] == before
        assert connection.execute("SELECT count(*) FROM ap_entities").fetchone()[0] == 1


@pytest.mark.parametrize("local_serial,returned_serial", [
    ("BASE", "Return-EDIT"),
    ("BASE", "base"),
    ("HOST-EDIT", "Return-EDIT"),
])
def test_ap_serial_key_is_derived_not_an_independent_return_conflict(tmp_path, local_serial, returned_serial):
    local, base, returned = [tmp_path / f"{role}.db" for role in ("host", "baseline", "returned")]
    existing_uuid = "11111111-1111-4111-8111-111111111120"
    for path, serial in ((local, local_serial), (base, "BASE"), (returned, returned_serial)):
        db = Database(path)
        db.initialize()
        with closing(db.connect()) as conn:
            conn.execute(
                "INSERT INTO ap_entities(ap_uuid, site_id, serial_number, created_at, updated_at) "
                "VALUES (?, ?, ?, '2026-01-01', '2026-01-01')",
                (existing_uuid, SITE, serial),
            )
            conn.commit()

    plan = _plan_database_merge(local, base, returned)
    if local_serial == "BASE":
        [action] = plan.actions
        assert action.update_values == {"serial_number": returned_serial}
        assert not plan.conflicts
        resolution = {}
        expected = (returned_serial, returned_serial.casefold())
    else:
        assert not plan.actions
        [conflict] = plan.conflicts
        assert conflict.field == "serial_number" and conflict.resolvable
        resolution = {conflict.conflict_id: {"choice": "local"}}
        expected = ("HOST-EDIT", "host-edit")
    _apply_database_plan(local, plan, resolution)
    with closing(Database(local).connect_readonly()) as db:
        assert tuple(db.execute("SELECT serial_number, serial_identity_key FROM ap_entities").fetchone()) == expected



@pytest.mark.parametrize("explicit_choice", [False, True], ids=["automatic", "returned-choice"])
def test_return_plan_does_not_block_owner_changing_earlier_in_same_plan(tmp_path, explicit_choice):
    local, base, returned = [tmp_path / f"{role}.db" for role in ("host", "baseline", "returned")]
    # Existing merge order applies the first UUID before the second UUID.
    first, second = "11111111-1111-4111-8111-111111111120", "22222222-2222-4222-8222-222222222120"
    for path in (local, base, returned):
        db = Database(path)
        db.initialize()
        serials = ("RELEASED", "AVAILABLE-NOW") if path == returned else ("AVAILABLE-NOW", "KEEP")
        if explicit_choice and path == local:
            serials = ("AVAILABLE-NOW", "LOCAL-EDIT")
        with closing(db.connect()) as conn:
            conn.executemany(
                "INSERT INTO ap_entities(ap_uuid, site_id, serial_number, created_at, updated_at) "
                "VALUES (?, ?, ?, '2026-01-01', '2026-01-01')",
                [(first, SITE, serials[0]), (second, SITE, serials[1])],
            )
            conn.commit()
    plan = _plan_database_merge(local, base, returned)
    choices = {}
    if explicit_choice:
        [conflict] = plan.conflicts
        assert conflict.field == "serial_number" and conflict.resolvable
        choices[conflict.conflict_id] = {"choice": "returned"}
    else:
        assert not plan.conflicts
    assert _apply_database_plan(local, plan, choices)["updated_records"] == 2
    with closing(Database(local).connect_readonly()) as db:
        actual = db.execute("SELECT ap_uuid, serial_identity_key FROM ap_entities ORDER BY ap_uuid").fetchall()
    assert [tuple(row) for row in actual] == [(first, "released"), (second, "available-now")]


@pytest.mark.skipif(os.name != "posix", reason="uses the cloud Desktop child Worker")
def test_device_name_return_requires_fresh_review_and_preserves_intervening_edit(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from netconsole.repositories import device_repository
    from netconsole.services import site_sync
    from netconsole.services.site_storage import SiteApplicationService, SiteStorageError

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)

    host_root, field_root = tmp_path / "host", tmp_path / "field"
    with _client(host_root) as host, _client(field_root) as field:
        host_paths = host.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "TEST devices")
        address = "198.51.100.81"
        device_id = _device(host, "Baseline name", address, group)["device_uuid"]
        outbound = host_root / "issued.ncsite"
        _, issued, _ = _export(host, outbound, "field_collection")
        _publish(field, _deliver(outbound, field_root / "inbox"))
        _switch(field, SITE)
        field_group = _inventory(field.app.state.paths, SITE)[0]["group_id"]

        with closing(Database(host_paths.site_db_path(SITE)).connect_readonly()) as db:
            timestamp = db.execute("SELECT updated_at FROM devices WHERE device_uuid=?", (device_id,)).fetchone()[0]
        fixed = datetime.fromisoformat(timestamp) + timedelta(seconds=10)

        class FixedDeviceClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed.replace(tzinfo=tz)

        monkeypatch.setattr(device_repository, "datetime", FixedDeviceClock)

        def rename(client, name, group_id=group):
            return _device(client, name, address, group_id, update_uuid=device_id)

        rename(field, "Returned name", field_group)
        rename(host, "Reviewed local name")
        returned = field_root / "returned.ncresult"
        _, manifest, package_hash = _export(field, returned, "collection_return")
        inbox = _deliver(returned, host_root / "inbox")
        authority = {
            "site_uuid": issued["site_uuid"], "baseline_id": issued["baseline_id"],
            "source_package_id": issued["package_id"], "package_sha256": package_hash,
        }

        def inspect():
            result = _call(host, "POST", f"{SITES}/import/inspect", json={
                "package_path": str(inbox), "target_site_id": SITE, "return_authority": authority,
            })
            [conflict] = result["conflicts"]
            assert (conflict["entity_type"], conflict["entity_id"], conflict["field"]) == ("devices", device_id, "name")
            return conflict

        def submit(review_id, *, expected="COMPLETED"):
            task = _call(host, "POST", f"{SITES}/import", 202, json={
                "package_path": str(inbox), "site_id": SITE, "return_authority": authority,
                "conflict_resolutions": [{"conflict_id": review_id, "choice": "returned"}],
            })
            assert task["task_type"] == "site_import"
            return _wait(host, task, expected=expected)

        older = inspect()
        assert older["local_value"] == "Reviewed local name"
        rename(host, "Newer local name")
        assert _inventory(host_paths, SITE)[0]["name"] == "Newer local name"
        before = _scope_hash(host_paths)
        failed = submit(older["conflict_id"], expected="FAILED")
        assert "请重新预检" in json.dumps(failed, ensure_ascii=False)
        for value in ("Reviewed local name", "Newer local name", "Returned name"):
            assert value not in json.dumps(failed, ensure_ascii=False)
        assert _scope_hash(host_paths) == before
        assert _inventory(host_paths, SITE)[0]["name"] == "Newer local name"
        current = inspect()
        assert current["conflict_id"] != older["conflict_id"]

        apply = site_sync._apply_database_plan

        def apply_after_local_edit(*args, **kwargs):
            rename(host, "Edited during preparation")
            return apply(*args, **kwargs)

        with monkeypatch.context() as local_patch:
            local_patch.setattr(site_sync, "_apply_database_plan", apply_after_local_edit)
            sync = site_sync.SiteSyncService(host_paths, SiteApplicationService(host_paths))
            with pytest.raises(SiteStorageError, match="请重新预检") as stale:
                sync.import_return_package(
                    inbox, manifest, target_site_id=SITE, raw_only=False, pinned_return=True,
                    conflict_resolutions=[{"conflict_id": current["conflict_id"], "choice": "returned"}],
                )
            assert stale.value.code == "SITE_IMPORT_REVIEW_STALE"
        assert _inventory(host_paths, SITE)[0]["name"] == "Edited during preparation"

        fresh = inspect()
        assert fresh["conflict_id"] != current["conflict_id"]
        submit(fresh["conflict_id"])
        assert _inventory(host_paths, SITE)[0]["name"] == "Returned name"
        committed = _scope_hash(host_paths)
        assert _publish(host, inbox, authority=authority)["idempotent_replay"] is True
        assert _scope_hash(host_paths) == committed


@pytest.mark.skipif(os.name != "posix", reason="uses cloud Desktop child Workers for export")
@pytest.mark.parametrize("cold_recovery", [False, True])
def test_structured_return_preserves_pending_data_and_intervening_device_commit(tmp_path, monkeypatch, cold_recovery):
    from netconsole.services import site_sync
    from netconsole.services.site_storage import SitePackageService, SiteStorageError

    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_STORAGE_MODE": "persistent", "NETCONSOLE_COLLECTION_MODE": "disabled",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    host_root, field_root = tmp_path / "host", tmp_path / "field"
    with _client(host_root) as host, _client(field_root) as field:
        host_paths, field_paths = host.app.state.paths, field.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "Test group")
        a = _device(host, "original-a", "198.51.100.81", group)["device_uuid"]
        b = _device(host, "original-b", "198.51.100.82", group)["device_uuid"]
        outbound = host_root / "issued.ncsite"
        _, issued, _ = _export(host, outbound, "field_collection")
        _publish(field, _deliver(outbound, field_root / "inbox"))
        _switch(field, SITE)
        field_group = next(row["group_id"] for row in _inventory(field_paths, SITE) if row["device_uuid"] == a)
        _device(field, "field-change-a", "198.51.100.81", field_group, update_uuid=a)
        returned = field_root / "return.ncresult"
        _, _, digest = _export(field, returned, "collection_return")
        inbox = _deliver(returned, host_root / "inbox")
        authority = {
            "package_sha256": digest, "site_uuid": issued["site_uuid"],
            "baseline_id": issued["baseline_id"], "source_package_id": issued["package_id"],
        }

        def names():
            return {row["device_uuid"]: row["name"] for row in _inventory(host_paths, SITE)}

        def later_failure(*_args, **_kwargs):
            assert names()[a] == "field-change-a"
            _device(host, "other-writer-b", "198.51.100.82", group, update_uuid=b)
            assert names()[b] == "other-writer-b"
            raise RuntimeError("injected before tasks merge")

        with monkeypatch.context() as patch:
            patch.setattr(site_sync, "_apply_task_merge", later_failure)
            if cold_recovery:
                patch.setattr(site_sync.SitePackageStagingLifecycle, "reconcile_sync_import", lambda *_a, **_k: None)
            if cold_recovery:
                with pytest.raises(RuntimeError, match="injected before tasks merge"):
                    SitePackageService(host_paths).import_site(inbox, site_id=SITE, return_authority=authority)
            else:
                with pytest.raises(SiteStorageError) as pending:
                    SitePackageService(host_paths).import_site(inbox, site_id=SITE, return_authority=authority)
                assert pending.value.code == "SITE_IMPORT_RECOVERY_REQUIRED"
                assert "设备库提交已确认，任务库提交尚未确认" in str(pending.value)
                assert "other-writer-b" not in str(pending.value)
        service = SitePackageService(host_paths)
        [journal] = service.staging_lifecycle.sync_import_journal_dir.glob("*.json")
        state = json.loads(journal.read_text(encoding="utf-8"))
        assert state["state"] == "APPLYING"
        # A crash can also leave the audit file before the APPLIED marker.
        # Its presence alone must not advertise the unfinished return as a success.
        audit_path = Path(state["audit_path"])
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(json.dumps({
            "package_id": state["package_id"], "package_sha256": state["package_sha256"],
            "base_revision": state["base_revision"], "raw_only": False,
            "result": {"unfinished": True},
        }), encoding="utf-8")
        for _ in range(2):
            recovery = service.recover_orphaned_staging()
            assert recovery.status == "PARTIAL" and recovery.pending_sync_imports == 1
            assert audit_path.is_file() and Path(state["recovery_path"]).is_dir()
            assert names() == {a: "field-change-a", b: "other-writer-b"}
        inspection = service.inspect_package(inbox, target_site_id=SITE, return_authority=authority)
        assert inspection["structured_recovery_pending"] is True
        assert inspection["can_import"] is True  # Raw-only remains available.
        assert names() == {a: "field-change-a", b: "other-writer-b"}
        with pytest.raises(SiteStorageError) as pending:
            service.import_site(inbox, site_id=SITE, return_authority=authority)
        assert pending.value.code == "SITE_IMPORT_RECOVERY_REQUIRED"
        assert "设备库提交已确认，任务库提交尚未确认" in str(pending.value)
        result = service.import_site(inbox, site_id=SITE, return_authority=authority, raw_only=True)
        assert result["package_type"] == "collection_return"
        assert names() == {a: "field-change-a", b: "other-writer-b"}


@pytest.mark.parametrize(
    "interruption", [
        "hot", "cold", "missing-task-receipt", "changed-metadata", "undeclared-member",
        "before-audit-rename", "after-audit-rename", "changed-audit", "after-audit-rename-service",
    ],
)
def test_asset_free_return_can_finish_from_two_committed_databases(tmp_path, monkeypatch, interruption):
    service_only = interruption == "after-audit-rename-service"
    if os.name != "posix" and not service_only:
        pytest.skip("this variant uses cloud Desktop child Workers for site packages")
    import subprocess
    import sys

    from netconsole.services import site_sync
    from netconsole.services.site_storage import SitePackageService, SiteStorageError

    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_STORAGE_MODE": "persistent", "NETCONSOLE_COLLECTION_MODE": "disabled",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    host_root, field_root = tmp_path / "host", tmp_path / "field"
    with _client(host_root) as host, _client(field_root) as field:
        host_paths, field_paths = host.app.state.paths, field.app.state.paths
        _make_site(host, SITE)
        _switch(host, SITE)
        group = _group(host, "TEST devices")
        a = _device(host, "original-a", "198.51.100.81", group)["device_uuid"]
        b = _device(host, "original-b", "198.51.100.82", group)["device_uuid"]
        def export_fixture(client, paths, output, kind):
            if not service_only:
                return _export(client, output, kind)
            result = SitePackageService(paths).export_site(SITE, output, package_type=kind)
            assert result["package_type"] == kind and output.is_file()
            with zipfile.ZipFile(output) as package:
                return result, json.loads(package.read("manifest.json")), _sha(output)

        outbound = host_root / "issued.ncsite"
        _, issued, _ = export_fixture(host, host_paths, outbound, "field_collection")
        field_copy = _deliver(outbound, field_root / "inbox")
        if service_only:
            assert SitePackageService(field_paths).import_site(field_copy, site_id=SITE)["package_type"] == "field_collection"
        else:
            _publish(field, field_copy)
        _switch(field, SITE)
        field_group = next(row["group_id"] for row in _inventory(field_paths, SITE) if row["device_uuid"] == a)
        _device(field, "returned-a", "198.51.100.81", field_group, update_uuid=a)
        returned = field_root / "returned.ncresult"
        _, manifest, digest = export_fixture(field, field_paths, returned, "collection_return")
        assert manifest["file_entries"] == []
        if interruption == "undeclared-member":
            with zipfile.ZipFile(returned, "a") as package:
                package.writestr("extra-synthetic-note.txt", "Not an enrolled recovery member.")
            digest = _sha(returned)
        import_file = _deliver(returned, host_root / "inbox")
        authority = {
            "package_sha256": digest, "site_uuid": issued["site_uuid"],
            "baseline_id": issued["baseline_id"], "source_package_id": issued["package_id"],
        }
        original_mark = site_sync.SitePackageStagingLifecycle.mark_sync_import
        original_replace = os.replace
        imports_dir = host_paths.site_sync_dir(SITE) / "imports"
        injected = False

        def inventory():
            return {row["device_uuid"]: row["name"] for row in _inventory(host_paths, SITE)}

        class SimulatedCrash(BaseException):
            pass

        def separate_process_edit():
            subprocess.run([
                sys.executable, "-c",
                "import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); "
                "r = c.execute('UPDATE devices SET name=? WHERE device_uuid=?', (sys.argv[3], sys.argv[2])); "
                "assert r.rowcount == 1; c.commit(); c.close()",
                str(host_paths.site_db_path(SITE)), b, "separate-process-b",
            ], check=True, timeout=10)

        def pause_after_evidence(lifecycle, journal, state, **kwargs):
            nonlocal injected
            if state == "APPLIED" and not injected:
                injected = True
                _device(host, "newer-local-b", "198.51.100.82", group, update_uuid=b)
                separate_process_edit()
                if interruption == "hot":
                    raise RuntimeError("injected terminal journal failure")
                raise SimulatedCrash()
            return original_mark(lifecycle, journal, state, **kwargs)

        def interrupt_audit_replace(source, destination, *args, **kwargs):
            nonlocal injected
            if Path(destination).parent != imports_dir:
                return original_replace(source, destination, *args, **kwargs)
            if interruption != "before-audit-rename":
                original_replace(source, destination, *args, **kwargs)
            injected = True
            separate_process_edit()
            raise SimulatedCrash()

        service = SitePackageService(host_paths)
        with monkeypatch.context() as patch:
            if interruption in {"before-audit-rename", "after-audit-rename", "changed-audit", "after-audit-rename-service"}:
                patch.setattr(site_sync.os, "replace", interrupt_audit_replace)
            else:
                patch.setattr(site_sync.SitePackageStagingLifecycle, "mark_sync_import", pause_after_evidence)
            if interruption == "hot":
                response = service.import_site(import_file, site_id=SITE, return_authority=authority)
                assert response["package_type"] == "collection_return"
                assert not list(service.staging_lifecycle.sync_import_journal_dir.glob("*.json"))
            else:
                with pytest.raises(SimulatedCrash):
                    service.import_site(import_file, site_id=SITE, return_authority=authority)
        assert injected
        expected = {a: "returned-a", b: "separate-process-b"}
        assert inventory() == expected
        cold = SitePackageService(host_paths)
        if interruption in {
            "missing-task-receipt", "changed-metadata", "undeclared-member", "before-audit-rename", "changed-audit",
        }:
            if interruption == "missing-task-receipt":
                with closing(Database(host_paths.site_tasks_db_path(SITE)).connect()) as db, db:
                    db.execute("DELETE FROM netconsole_sync_commit_receipt")
            elif interruption == "changed-metadata":
                metadata = host_paths.site_dir(SITE) / "site_meta.json"
                payload = json.loads(metadata.read_text(encoding="utf-8"))
                payload["revision"] += 1
                metadata.write_text(json.dumps(payload), encoding="utf-8")
            elif interruption == "before-audit-rename":
                assert not list(imports_dir.glob("*.json"))
            elif interruption == "changed-audit":
                audit, = imports_dir.glob("*.json")
                # Keep semantic identity identical; only exact bytes differ.
                audit.write_bytes(audit.read_bytes() + b" ")
            else:
                for local in (host_paths.site_db_path(SITE), host_paths.site_tasks_db_path(SITE)):
                    with closing(Database(local).connect_readonly()) as db:
                        assert not db.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='netconsole_sync_commit_receipt'"
                        ).fetchone()
            interrupted = cold.recover_orphaned_staging()
            assert interrupted.status == "PARTIAL" and interrupted.pending_sync_imports == 1
            with pytest.raises(SiteStorageError) as unresolved:
                cold.import_site(import_file, site_id=SITE, return_authority=authority)
            assert unresolved.value.code == "SITE_IMPORT_RECOVERY_REQUIRED"
            if interruption == "missing-task-receipt":
                assert "任务库提交尚未确认" in str(unresolved.value)
                with closing(Database(host_paths.site_db_path(SITE)).connect()) as db, db:
                    db.execute("UPDATE netconsole_sync_commit_receipt SET package_sha256=?", ("e" * 64,))
                with pytest.raises(SiteStorageError) as uncertain:
                    cold.import_site(import_file, site_id=SITE, return_authority=authority)
                assert "尚未取得可核对的提交证据" in str(uncertain.value)
            elif interruption in {"changed-metadata", "before-audit-rename", "changed-audit"}:
                assert "设备库和任务库提交已确认，回传收尾尚未确认" in str(unresolved.value)
            else:
                assert "尚未取得可核对的提交证据" in str(unresolved.value)
        else:
            if service_only:
                journal, = service.staging_lifecycle.sync_import_journal_dir.glob("*.json")
                journal_data = json.loads(journal.read_bytes())
                assert journal_data["state"] == "APPLYING"
                assert journal_data["schema_version"] == (3 if os.name == "posix" and hasattr(os, "O_DIRECTORY") else 2)
                operation = journal_data["operation_id"]
                owner = (operation, digest, issued["site_uuid"])
                databases = {
                    "devices": host_paths.site_db_path(SITE), "tasks": host_paths.site_tasks_db_path(SITE),
                }
                for role, path in databases.items():
                    with closing(Database(path).connect_readonly()) as connection:
                        rows = connection.execute(
                            "SELECT role FROM netconsole_sync_commit_receipt "
                            "WHERE operation_id=? AND package_sha256=? AND site_uuid=?", owner,
                        ).fetchall()
                    assert [tuple(row) for row in rows] == [(role,)]
                before = {role: _sha(path) for role, path in databases.items()}
                # Cold recovery in a genuinely fresh interpreter, keeping the Desktop Worker
                # transport out of scope. Only production services create/read the evidence.
                output = subprocess.run([
                    sys.executable, "-c",
                    "import json, sys; from pathlib import Path; "
                    "from netconsole.core.paths import PathResolver; "
                    "from netconsole.services.site_storage import SitePackageService; "
                    "r = SitePackageService(PathResolver(data_root=Path(sys.argv[1]))).recover_orphaned_staging(); "
                    "print(json.dumps([r.status, r.completed_sync_imports, r.pending_sync_imports]))",
                    str(host_paths.data_root),
                ], check=True, timeout=30, text=True, capture_output=True)
                assert json.loads(output.stdout.strip().splitlines()[-1]) == ["PASS", 1, 0]
                assert not journal.exists()
                assert {role: _sha(path) for role, path in databases.items()} == before
            else:
                recovery = cold.recover_orphaned_staging()
                assert recovery.status == "PASS"
                assert recovery.completed_sync_imports == (1 if interruption in {"cold", "after-audit-rename"} else 0)
            replay = cold.import_site(import_file, site_id=SITE, return_authority=authority)
            assert replay["idempotent_replay"] is True
            if interruption in {"after-audit-rename", "after-audit-rename-service"}:
                assert cold.recover_orphaned_staging().completed_sync_imports == 0
                assert inventory() == expected
                return
            copy = host_root / "next-issue.ncsite"
            _export(host, copy, "field_collection")
            with zipfile.ZipFile(copy) as package:
                for index, name in enumerate(entry for entry in package.namelist() if entry.endswith(".db")):
                    portable = tmp_path / f"exported-{index}.sqlite"
                    portable.write_bytes(package.read(name))
                    with closing(Database(portable).connect_readonly()) as db:
                        assert db.execute(
                            "SELECT name FROM sqlite_master WHERE name='netconsole_sync_commit_receipt'"
                        ).fetchone() is None
        assert inventory() == expected
