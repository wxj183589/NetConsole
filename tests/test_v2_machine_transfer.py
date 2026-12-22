from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json

import pytest

from netconsole.application.rail_transit.v2_machine_transfer import export_machine_return, import_machine_return
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_current


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _resource(local_id, name, kind, address, *, controller=None, ports=None):
    return {
        "op": "upsert", "local_id": local_id, "expected_revision": 0, "name": name, "kind": kind,
        "org_id": None, "primary_address": address, "backup_address": None,
        "controller_local_id": controller, "ports": ports or [],
    }


def _fact(task, local_id, operation, address, items, raw_name, payload, observed):
    return {
        "remote_task_id": task, "remote_session_id": task + 1000, "operation": operation,
        "device_local_id": local_id, "address": address, "role": "PRIMARY", "observed_at_ns": observed,
        "items": items, "raw_member": raw_name, "raw_sha256": sha256(payload).hexdigest(),
    }


def test_slave_return_creates_missing_fit_ap_maps_ids_persists_raw_facts_and_is_idempotent(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    foundation.initialize_integer_site(isolated / "sender", 501)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 501)
    source = receiver.register_source("slave-01")
    generation = receiver.enroll_source_generation(source)
    # Force different local AUTOINCREMENT values to prove no local-ID reuse.
    receiver.register_device("host-only", kind="switch")
    ac = 17
    ap = 29
    resources = [
        _resource(ac, "AC from slave", "ac", "192.0.2.51"),
        _resource(ap, "FIT-AP absent on host", "fit_ap", "192.0.2.52", controller=ac, ports=["radio-1"]),
    ]
    payload = b"raw-fit-ap-resource-response\n"
    facts = [_fact(7001, ac, "AC_FIT_AP_RESOURCES", "192.0.2.51", [{"ap": "FIT-AP absent on host", "online": True}], "raw/7001.bin", payload, 10)]
    package = isolated / "exchange" / "slave-return-v1.zip"
    exported = export_machine_return(package, site_id=501, source_id=11, generation_id=3, base_revision=0, revision=1,
                                     resources=resources, facts=facts, raw={"raw/7001.bin": payload})
    assert exported.package_id
    # The receiver's source-generation IDs are intentionally different from the
    # sender's package source IDs; the caller selects the enrolled host scope.
    package_manifest = json.loads(__import__("zipfile").ZipFile(package).read("manifest.json"))
    assert package_manifest["source_id"] == 11
    # Re-export with the host-enrolled source context, preserving remote local IDs.
    package = isolated / "exchange" / "slave-return-host-scope.zip"
    export_machine_return(package, site_id=501, source_id=source, generation_id=generation, base_revision=0, revision=1,
                          resources=resources, facts=facts, raw={"raw/7001.bin": payload})

    first = import_machine_return(receiver, package, source_id=source, generation_id=generation)
    assert first.imported and first.device_bindings[0][0] == ac
    mapped_ac = dict(first.device_bindings)[ac]
    mapped_ap = dict(first.device_bindings)[ap]
    assert mapped_ac != ac and mapped_ap != ap
    assert receiver.device(mapped_ap) == (mapped_ap, "FIT-AP absent on host", False)
    with closing(receiver._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (mapped_ap,)).fetchone() == (mapped_ac,)
        address = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (mapped_ac,)).fetchone()[0]
    # The fact landed in the receiver's local task/history IDs and points to Raw.
    local_task = first.task_bindings[0][1]
    assert read_collection_task(__import__("netconsole.repositories.v2_persistent_catalog", fromlist=["_ReadOnlySite"])._ReadOnlySite(receiver.directory, 501, __import__("threading").Event()), local_task).state == "COMPLETED"
    with closing(receiver._open("history")) as db:
        assert db.execute("SELECT outcome,raw_locator FROM collection_history_index WHERE task_id=?", (local_task,)).fetchone()[0] == "OBSERVED"
    assert read_fit_ap_resource_current(__import__("types").SimpleNamespace(active=lambda: True, site_id=501, directory=receiver.directory, _open=receiver._open), ac_id=mapped_ac, address_id=address)["items"][0]["online"] is True
    assert (receiver.directory / "raw" / "machine-transfer").exists()
    second = import_machine_return(receiver, package, source_id=source, generation_id=generation)
    assert not second.imported and second.task_bindings == first.task_bindings


def test_machine_transfer_revision_conflict_and_switch_fact_return(isolated):
    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 502)
    source = site.register_source("slave-02")
    generation = site.enroll_source_generation(source)
    payload = b"switch-port-response\n"
    resources = [_resource(91, "switch-from-slave", "switch", "192.0.2.91", ports=["Gi1/0/1"])]
    facts = [_fact(9001, 91, "SWITCH_PORT_INVENTORY", "192.0.2.91", [{"interface_name": "Gi1/0/1", "status": "up"}], "raw/9001.bin", payload, 20)]
    first_package = isolated / "exchange" / "switch-v1.zip"
    export_machine_return(first_package, site_id=502, source_id=source, generation_id=generation, base_revision=0, revision=1,
                          resources=resources, facts=facts, raw={"raw/9001.bin": payload})
    result = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    mapped = dict(result.device_bindings)[91]
    with closing(site._open("static")) as db:
        address = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (mapped,)).fetchone()[0]
    assert read_switch_port_current(__import__("types").SimpleNamespace(active=lambda: True, site_id=502, directory=site.directory, _open=site._open), device_id=mapped, address_id=address)["items"][0]["status"] == "up"
    conflicting = isolated / "exchange" / "switch-conflict.zip"
    export_machine_return(conflicting, site_id=502, source_id=source, generation_id=generation, base_revision=0, revision=1,
                          resources=[_resource(91, "different", "switch", "192.0.2.91")], facts=[], raw={})
    with pytest.raises(ValueError, match="revision"):
        import_machine_return(site, conflicting, source_id=source, generation_id=generation)
