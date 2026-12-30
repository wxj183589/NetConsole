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


@pytest.mark.parametrize("mutation,match", [
    (lambda fact: fact.update(address=None), "exact management address"),
    (lambda fact: fact.update(raw_sha256=sha256(b"").hexdigest()), "Raw payload"),
])
def test_machine_transfer_rejects_unreplayable_fact_boundary(isolated, mutation, match):
    package = isolated / "exchange" / "invalid.zip"
    payload = b"native response"
    fact = _fact(7001, 91, "SWITCH_PORT_INVENTORY", "192.0.2.91", [], "raw/7001.bin", payload, 10)
    raw = {"raw/7001.bin": payload}
    mutation(fact)
    if fact["raw_sha256"] == sha256(b"").hexdigest():
        raw["raw/7001.bin"] = b""
    with pytest.raises(ValueError, match=match):
        export_machine_return(
            package, site_id=501, source_id=11, generation_id=3, base_revision=0, revision=1,
            resources=[_resource(91, "switch", "switch", "192.0.2.91")], facts=[fact], raw=raw,
        )
    assert not package.exists()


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
    # The package must not require the controller to precede its FIT-AP.
    resources = [
        _resource(ap, "FIT-AP absent on host", "fit_ap", "192.0.2.52", controller=ac, ports=["radio-1"]),
        _resource(ac, "AC from slave", "ac", "192.0.2.51"),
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
    # A completed package must reconcile the exact immutable evidence again.
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    raw_file=next((receiver.directory/"raw"/"machine-transfer").glob("*.raw"))
    original=raw_file.read_bytes();raw_file.write_bytes(original+b"tampered")
    try:
        with pytest.raises((PermissionError,ValueError)):
            import_machine_return(receiver,package,source_id=source,generation_id=generation)
    finally:
        raw_file.write_bytes(original)
    with closing(receiver._open("history",writable=True)) as db,db:
        original=db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",(local_task,)).fetchone()[0]
        changed=json.loads(original);changed[0]["ap_name"]="tampered"
        db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",(json.dumps(changed),local_task))
    try:
        with pytest.raises(ValueError,match="immutable Facts differ"):
            import_machine_return(receiver,package,source_id=source,generation_id=generation)
    finally:
        with closing(receiver._open("history",writable=True)) as db,db:
            db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",(original,local_task))
    ledger=transfer._ledger_path(receiver);original=ledger.read_bytes()
    data=json.loads(original);data["packages"][0]["task_bindings"][0][1]=999999
    ledger.write_bytes(transfer._canonical(data))
    try:
        with pytest.raises(ValueError,match="session proof"):
            import_machine_return(receiver,package,source_id=source,generation_id=generation)
    finally:
        ledger.write_bytes(original)
    assert not import_machine_return(receiver,package,source_id=source,generation_id=generation).imported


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


@pytest.mark.parametrize("include_facts", [True, False], ids=["with-facts", "static-only"])
def test_completed_machine_return_keeps_exact_history_after_management_role_swap(isolated, include_facts):
    from io import StringIO
    from types import SimpleNamespace

    from netconsole.backend.v2_persistent_catalog_child import _machine_export_command, _machine_resources
    from netconsole.repositories.v2_persistent_management_address import (
        read_management_address_roles, swap_management_address_roles,
    )

    site = foundation.initialize_integer_site(isolated, 502)
    line = site.register_organization("Line", "line")
    site.register_site_profile("Imported switch site", line)
    site.set_syslog_settings()
    source = site.register_source("slave-role-swap")
    generation = site.enroll_source_generation(source)
    old_primary, old_backup = "192.0.2.91", "192.0.2.92"
    resource = _resource(91, "Switch with two addresses", "switch", old_primary, ports=["Gi1/0/1"])
    resource["backup_address"] = old_backup
    payload = b"isolated switch reply"
    items = [{"interface_name": "Gi1/0/1", "status": "up"}]
    fact = _fact(9001, 91, "SWITCH_PORT_INVENTORY", old_primary, items, "raw/9001.bin", payload, 20)
    package = isolated / "exchange" / "previous-slot.zip"
    export_machine_return(package, site_id=502, source_id=source, generation_id=generation, base_revision=0, revision=1,
                          resources=[resource], facts=[fact] if include_facts else [],
                          raw={fact["raw_member"]: payload} if include_facts else {})

    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    device = dict(first.device_bindings)[91]
    before = read_management_address_roles(site, device)
    assert _machine_resources(site)[0]["primary_address"] == old_primary
    after = swap_management_address_roles(site, device, expected=before, allow_role_swap_schema=True)
    assert after.primary == before.backup and after.backup == before.primary
    destination = isolated / "child-export"
    destination.mkdir()
    output = StringIO()
    assert _machine_export_command({"command": "export-machine-transfer", "request_id": "a" * 32,
                                    "site_id": site.site_id, "launch_id": "b" * 32, "filename": "after-swap.zip"},
                                   destination=SimpleNamespace(canonical_root=destination), site=site, site_id=site.site_id,
                                   launch_id="b" * 32, source_id=source, generation_id=generation, output=output)
    assert json.loads(output.getvalue())["status"] == "unsupported_static_extension"
    assert list(destination.iterdir()) == []

    if include_facts:
        # A completed old package cannot recreate a removed projection after the role changes.
        with closing(site._open("dynamic", writable=True)) as db:
            assert db.execute("DELETE FROM switch_port_current WHERE device_id=?", (device,)).rowcount > 0
            db.commit()

    def durable_bytes():
        return {path.relative_to(site.directory): path.read_bytes() for path in site.directory.rglob("*") if path.is_file()}

    before_replay = durable_bytes()
    replay = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not replay.imported and replay.task_bindings == first.task_bindings
    assert durable_bytes() == before_replay
    assert read_management_address_roles(site, device) == after

    # A fresh package still requires the current role for its selected endpoint.
    stale_fact = _fact(9002, 91, "SWITCH_PORT_INVENTORY", old_primary, items, "raw/9002.bin", payload, after.revision + 1)
    stale = isolated / "exchange" / "stale-new-slot.zip"
    export_machine_return(stale, site_id=502, source_id=source, generation_id=generation, base_revision=1, revision=2,
                          resources=[] if include_facts else [{**resource, "expected_revision": 1}],
                          facts=[stale_fact] if include_facts else [], raw={stale_fact["raw_member"]: payload} if include_facts else {})
    with pytest.raises(ValueError, match="address"):
        import_machine_return(site, stale, source_id=source, generation_id=generation)
    assert durable_bytes() == before_replay


def _native_collection_fixture(site, source, generation, device, operation, role, stamp, *, native_path_ids=False, native_projection=False, native_vendor="H3C"):
    """Provision isolated, deterministic completed evidence, not actual Windows capture."""
    from threading import Event
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, transition_collection_task,
    )
    from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
    from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot

    site.bind_source_device(SourceDeviceKey(source, generation, device), device)
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role=?", (device, role)
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation=operation, session_id=None, source_id=source, generation_id=generation,
        device_id=device, address_id=address_id, role=role, admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    raw_payload = f"isolated evidence for {operation} at {stamp}\n".encode()
    resource_items=[{"name":"observed AP","online":True}]
    switch_items=[{"interface_name":"Gi1/0/1","status":"up"}]
    if native_projection:
        if operation=="AC_FIT_AP_RESOURCES":
            from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import _raw_payload,_resource_rows
            outputs={"display wlan ap all":"AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
                "display wlan ap all address":"AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
                "display wlan ap all radio":"AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n"}
            raw_payload=_raw_payload(outputs)
            resource_items=list(_resource_rows(outputs,device,stamp))
        else:
            from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture,_raw_envelope,parse_switch_port_outputs
            from test_v2_persistent_switch_ports import _INTERFACE,_LLDP,_OPTICAL,_zte_outputs
            outputs={"display interface brief":_INTERFACE,"display lldp neighbor-information list":_LLDP,"display transceiver diagnosis interface":_OPTICAL}
            if native_vendor == "ZTE":
                outputs = _zte_outputs()
            raw_payload=_raw_envelope(IntegerSwitchPortCapture(site.site_id,source,generation,device,address_id,address,native_vendor),stamp,outputs)
            switch_items=parse_switch_port_outputs(outputs,vendor=native_vendor)
    digest = sha256(raw_payload).hexdigest()
    capture = dict(
        site_id=site.site_id, source_id=source, generation_id=generation,
        address_id=address_id, approved_address=address,
    )
    if operation == "AC_FIT_AP_RESOURCES":
        capture.update(ac_id=device, role=role)
        kind, domain = "ac-fit-ap-resources", "ac_fit_ap_resources"
        count = publish_fit_ap_resource_snapshot(
            owner, task_id=admission.task_id, session_id=admission.session_id, ac_id=device,
            address_id=address_id, source_id=source, generation_id=generation,
            observed_at_ns=stamp, evidence=digest, resources=resource_items,
        )
    else:
        capture.update(device_id=device)
        if native_vendor == "ZTE":
            capture["vendor"]="ZTE"
        kind, domain = "switch-port-inventory", "switch_port_inventory"
        count = publish_switch_port_snapshot(
            owner, task_id=admission.task_id, session_id=admission.session_id, device_id=device,
            address_id=address_id, source_id=source, generation_id=generation,
            observed_at_ns=stamp, evidence=digest, ports=switch_items,
        )
    locator = f"{domain}/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    receipt = json.dumps({
        "kind": kind, "schema": 1, "capture": capture, "session_id": admission.session_id,
        "observed_at_ns": stamp, "size": len(raw_payload), "raw_sha256": digest,
    }, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    path.write_bytes(raw_payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=count, raw_receipt_sha256=sha256(receipt).hexdigest(),
        raw_file_id=sha256(str(path).encode()).hexdigest()[:32] if native_path_ids else f"{2*admission.task_id:032x}",
        receipt_file_id=sha256(str(path.with_suffix(".receipt")).encode()).hexdigest()[:32] if native_path_ids else f"{2*admission.task_id+1:032x}",
        raw_locator=locator, observed_at_ns=stamp,
    )
    return admission, raw_payload, path


def test_product_exchange_returns_native_completed_facts_in_fact_only_revision(isolated):
    from contextlib import contextmanager
    from io import StringIO
    from types import SimpleNamespace
    from zipfile import ZipFile
    from netconsole.application.rail_transit.v2_machine_transfer import capture_machine_return_facts
    from netconsole.backend import v2_persistent_catalog_child as child

    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 503)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 503)
    source = sender.register_source("local-slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("local-slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("unrelated host device", kind="switch")
    ac = sender.save_device("ac", kind="ac", primary_address="192.0.2.1")
    switch = sender.save_device("switch", kind="switch", primary_address="192.0.2.3", backup_address="192.0.2.4")
    ac_task, ac_payload, ac_raw_path = _native_collection_fixture(
        sender, source, generation, ac, "AC_FIT_AP_RESOURCES", "PRIMARY", 100,
    )
    sw_task, sw_payload, sw_raw_path = _native_collection_fixture(
        sender, source, generation, switch, "SWITCH_PORT_INVENTORY", "BACKUP", 110,
    )

    folder = isolated / "exports"
    folder.mkdir()
    destination = SimpleNamespace(canonical_root=folder)
    calls = []
    def read_raw_pair(item):
        calls.append(item.task_id)
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    @contextmanager
    def capture(previous):
        yield capture_machine_return_facts(
            sender, source_id=source, generation_id=generation,
            exported_task_ids=previous, read_raw_pair=read_raw_pair,
        )

    def command(filename, *, return_results=False, authorized=True):
        result = StringIO()
        body = {"command": "export-machine-transfer", "request_id": "1" * 32,
                "site_id": 503, "launch_id": "launch", "filename": filename}
        if return_results:
            body["include_collection_results"] = True
        assert child._machine_export_command(
            body, destination=destination, site=sender, site_id=503, launch_id="launch",
            source_id=source, generation_id=generation, output=result,
            capture_return=capture if authorized else None,
        )
        return json.loads(result.getvalue())["status"]

    assert command("no-grant.zip", return_results=True, authorized=False) == "failed"
    assert not calls and not list(folder.iterdir())
    assert command("static.zip") == "saved"
    assert not calls
    with ZipFile(folder / "static.zip") as archive:
        assert json.loads(archive.read("facts.json")) == []
    first = import_machine_return(receiver, folder / "static.zip", source_id=source, generation_id=generation)

    assert command("return.zip", return_results=True) == "saved"
    assert calls == [ac_task.task_id, sw_task.task_id]
    with ZipFile(folder / "return.zip") as archive:
        assert json.loads(archive.read("resources.json")) == []
        manifest = json.loads(archive.read("manifest.json"))
        returned = json.loads(archive.read("facts.json"))
        assert manifest["revision"] == 2 and manifest["fact_count"] == 2
        assert [entry["role"] for entry in returned] == ["PRIMARY", "BACKUP"]
        assert [archive.read(entry["raw_member"]) for entry in returned] == [ac_payload, sw_payload]
    second = import_machine_return(receiver, folder / "return.zip", source_id=source, generation_id=generation)
    assert second.imported
    assert dict(second.task_bindings).keys() == {ac_task.task_id, sw_task.task_id}
    with closing(receiver._open("history")) as db:
        rows = db.execute("SELECT device_id, role, outcome FROM collection_history_index ORDER BY observed_at_ns").fetchall()
        assert rows == [(dict(first.device_bindings)[ac], "PRIMARY", "OBSERVED"),
                        (dict(first.device_bindings)[switch], "BACKUP", "OBSERVED")]
    assert not import_machine_return(receiver, folder / "return.zip", source_id=source, generation_id=generation).imported
    calls.clear()
    assert command("repeat.zip", return_results=True) == "unchanged"
    assert not calls and not (folder / "repeat.zip").exists()
    assert command("return.zip", return_results=True) == "exists"
    assert not calls and ac_raw_path.read_bytes() == ac_payload and sw_raw_path.read_bytes() == sw_payload

    # Host-imported collection Raw must not be echoed as a new native return.
    assert capture_machine_return_facts(
        receiver, source_id=source, generation_id=generation,
        exported_task_ids=set(), read_raw_pair=lambda _: pytest.fail("re-export of imported Raw"),
    ) == ([], {}, set())

    # A subsequent corrupt native Raw result fails closed, leaving the export
    # revision/task checkpoint unchanged (not a fabricated success).
    _, _, damaged = _native_collection_fixture(
        sender, source, generation, switch, "SWITCH_PORT_INVENTORY", "BACKUP", 120,
    )
    damaged.write_bytes(b"not the original payload")
    state = (folder / "machine-transfer-export-state.json").read_bytes()
    assert command("corrupt.zip", return_results=True) == "failed"
    assert not (folder / "corrupt.zip").exists()
    assert (folder / "machine-transfer-export-state.json").read_bytes() == state


def test_machine_return_approval_is_distinct_from_static_grant_and_pins_scope(isolated, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from netconsole.application.rail_transit import v2_machine_return_approval as approval

    operator = isolated / "operator"
    dest = SimpleNamespace(canonical_root=isolated / "exports", volume_id="0"*15+"2", file_id="3"*32)
    enrollment = SimpleNamespace(site_id=503, approved_root_volume_id="0"*15+"4", approved_root_file_id="5"*32)
    record = {
        "kind": "netconsole-v2-machine-return-approval", "schema": 1,
        "site_id": 503, "root_volume_id": enrollment.approved_root_volume_id,
        "root_file_id": enrollment.approved_root_file_id, "source_id": 1, "generation_id": 2,
        "directory": str(dest.canonical_root), "volume_id": dest.volume_id, "file_id": dest.file_id,
        "operations": ["AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "MR_MESH_LINK", "AC_MESH_LINK"],
    }
    class Native:
        def open_checked(self, path, held, **flags):
            assert path == operator / "catalog-machine-return-approval.json"
            assert flags["snapshot_reader"]
            return object(), SimpleNamespace(volume=1)
        def snapshot_length(self, handle, cap):
            assert cap == 4096
            return len(json.dumps(record))
        def read_snapshot(self, handle, size):
            return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()

    @contextmanager
    def pin(path):
        assert path == operator
        yield SimpleNamespace(api=Native(), volume_id="0"*15+"1", acl=SimpleNamespace(check=lambda *a, **kw: None))

    monkeypatch.setattr(approval, "pin_operator_private_windows_profile", pin)
    with approval.hold_machine_return_approval(operator, dest, enrollment, source_id=1, generation_id=2):
        pass
    for key, value in (("kind", "netconsole-v2-static-export-target"), ("site_id", "504"),
                       ("source_id", "3"), ("operations", ["HEARTBEAT"]), ("file_id", "9"*32)):
        old = record[key]
        record[key] = value
        with pytest.raises(ValueError, match="scope differs"):
            with approval.hold_machine_return_approval(operator, dest, enrollment, source_id=1, generation_id=2):
                pytest.fail("broader grant accepted")
        record[key] = old


def test_completed_static_checkpoint_finalizes_without_rewriting_host_edit(isolated, monkeypatch):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 504)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    package = isolated / "exchange" / "candidate.zip"
    export_machine_return(package, site_id=504, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[_resource(91, "switch", "switch", "192.0.2.91")], facts=[], raw={})
    original = transfer._write_ledger
    monkeypatch.setattr(transfer, "_write_ledger", lambda *a: (_ for _ in ()).throw(OSError("simulated interruption")))
    with pytest.raises(OSError, match="interruption"):
        import_machine_return(site, package, source_id=source, generation_id=generation)
    before = (site.directory / "raw" / "machine-transfer" / "import-pending.json").read_bytes()
    monkeypatch.setattr(transfer, "_write_ledger", original)
    mapped = json.loads(before)["bindings"][0][1]
    site.save_device("host edited", kind="switch", device_id=mapped)
    monkeypatch.setattr(transfer, "_resource_bindings", lambda *a: pytest.fail("replaying completed Static"))
    recovered = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert recovered.imported and dict(recovered.device_bindings) == {91: mapped}
    assert site.device(mapped) == (mapped, "host edited", False)
    assert not (site.directory / "raw" / "machine-transfer" / "import-pending.json").exists()
    assert not import_machine_return(site, package, source_id=source, generation_id=generation).imported


def test_export_after_unconfirmed_package_does_not_reuse_revision(isolated, monkeypatch):
    from netconsole.backend import v2_persistent_catalog_child as child
    from types import SimpleNamespace
    (isolated / "sender").mkdir()
    site = foundation.initialize_integer_site(isolated / "sender", 505)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    folder = isolated / "export"
    folder.mkdir()
    destination = SimpleNamespace(canonical_root=folder)
    resources = [_resource(91, "switch", "switch", "192.0.2.91")]
    write_state = child._write_machine_export_state
    monkeypatch.setattr(child, "_write_machine_export_state", lambda *a: (_ for _ in ()).throw(OSError("simulated interruption")))
    with pytest.raises(OSError, match="interruption"):
        child._publish_machine_delta(destination, folder / "one.zip", site_id=505, source_id=source, generation_id=generation,
            base_revision=0, resources=resources, changes=resources, facts=[], raw={}, exported_task_ids=set(), schema=2)
    assert (folder / "one.zip").is_file()
    assert (folder / "machine-transfer-export-pending.json").is_file()
    with pytest.raises(ValueError, match="previous publication is unconfirmed"):
        child._machine_export_delta(destination, 505, source, generation, resources)
    monkeypatch.setattr(child, "_write_machine_export_state", write_state)
    assert child._recover_machine_export_state(
        destination, site_id=505, source_id=source, generation_id=generation,
        include_results=False, hold_return=None,
    )
    assert not (folder / "machine-transfer-export-pending.json").exists()
    assert child._machine_export_delta(destination, 505, source, generation, resources) == ([], 1, set(), 2)


def test_recovery_of_return_requires_exact_package_and_independent_authority(isolated, monkeypatch):
    from contextlib import nullcontext
    from netconsole.backend import v2_persistent_catalog_child as child
    from types import SimpleNamespace
    folder = isolated / "exports"
    folder.mkdir()
    destination = SimpleNamespace(canonical_root=folder)
    resources = [_resource(91, "switch", "switch", "192.0.2.91")]
    child._publish_machine_delta(destination, folder / "base.zip", site_id=506, source_id=1, generation_id=1,
        base_revision=0, resources=resources, changes=resources, facts=[], raw={}, exported_task_ids=set(), schema=2)
    payload = b"native response"
    fact = _fact(9001, 91, "SWITCH_PORT_INVENTORY", "192.0.2.91",
                 [{"interface_name":"Gi1/0/1","status":"up"}], "raw/9001.bin", payload, 20)
    write_state = child._write_machine_export_state
    monkeypatch.setattr(child, "_write_machine_export_state", lambda *a: (_ for _ in ()).throw(OSError("simulated interruption")))
    path = folder / "return.zip"
    with pytest.raises(OSError, match="interruption"):
        child._publish_machine_delta(destination, path, site_id=506, source_id=1, generation_id=1,
            base_revision=1, resources=resources, changes=[], facts=[fact], raw={"raw/9001.bin":payload},
            exported_task_ids={9001}, schema=2, include_results=True)
    monkeypatch.setattr(child, "_write_machine_export_state", write_state)
    state = (folder / "machine-transfer-export-state.json").read_bytes()
    with pytest.raises(ValueError):
        child._recover_machine_export_state(destination, site_id=506, source_id=1, generation_id=1,
            include_results=False, hold_return=None)
    with pytest.raises(ValueError, match="separate existing operator approval"):
        child._recover_machine_export_state(destination, site_id=506, source_id=1, generation_id=1,
            include_results=True, hold_return=None)

    package_bytes = path.read_bytes()
    path.unlink()
    # Different canonical packet with same source/revision cannot advance checkpoint.
    changed = b"different response"
    tampered = {**fact,"raw_sha256":sha256(changed).hexdigest()}
    export_machine_return(path, site_id=506, source_id=1, generation_id=1, base_revision=1,
        revision=2, resources=[], facts=[tampered], raw={"raw/9001.bin":changed})
    with pytest.raises(ValueError, match="package identity differs"):
        child._recover_machine_export_state(destination, site_id=506, source_id=1, generation_id=1,
            include_results=True, hold_return=nullcontext)
    assert (folder / "machine-transfer-export-state.json").read_bytes() == state
    path.write_bytes(package_bytes)
    assert child._recover_machine_export_state(destination, site_id=506, source_id=1, generation_id=1,
        include_results=True, hold_return=nullcontext)
    assert child._machine_export_delta(destination, 506, 1, 1, resources) == ([], 2, {9001}, 2)


def _native_lldp_return_fixture(site, source, generation, device, local_device, stamp, terminal, payload, *, native_path_ids=False, vendor="H3C"):
    from threading import Event
    from netconsole.application.rail_transit.v2_integer_trackside_switch import (
        IntegerTracksideSwitchRequest,
    )
    from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt, _verified_switch_lldp_raw
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, transition_collection_task,
    )
    from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp

    site.bind_source_device(SourceDeviceKey(source, generation, local_device), device)
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'", (device,)
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="SWITCH_LLDP", session_id=None, source_id=source, generation_id=generation,
        device_id=device, address_id=address_id, role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    request = IntegerTracksideSwitchRequest(site.site_id, source, generation, local_device, device, address_id, "BACKUP")
    receipt = _switch_lldp_receipt(request, address, admission.session_id, payload, stamp, vendor=vendor)
    rows = list(_verified_switch_lldp_raw(payload, vendor))
    locator = f"switch_lldp/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    digest = sha256(receipt).hexdigest()
    _publish_verified_switch_lldp(owner, (
        device, address_id, source, generation, stamp, digest, json.dumps(rows, sort_keys=True, separators=(",", ":")),
    ))
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=digest,
        raw_file_id=sha256(str(path).encode()).hexdigest()[:32] if native_path_ids else f"{2*admission.task_id:032x}",
        receipt_file_id=sha256(str(path.with_suffix(".receipt")).encode()).hexdigest()[:32] if native_path_ids else f"{2*admission.task_id+1:032x}",
        raw_locator=locator, observed_at_ns=terminal,
    )
    return admission, receipt


def test_lldp_return_replays_exact_native_raw_not_current_and_preserves_newer_host_history(isolated):
    from contextlib import contextmanager
    from threading import Event
    from io import StringIO
    from types import SimpleNamespace
    from zipfile import ZipFile
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw
    from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current

    header = b"<TEST-SW>display lldp neighbor-information list\r\nLocal Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
    end = b"<TEST-SW>\r\n"
    one = header + b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n" + end
    zero = header + end
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 507)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 507)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    switch = sender.save_device("Switch", kind="switch", primary_address="192.0.2.3", backup_address="192.0.2.4")
    first, first_receipt = _native_lldp_return_fixture(sender, source, generation, switch, 77, 100, 112, one)
    second, second_receipt = _native_lldp_return_fixture(sender, source, generation, switch, 77, 200, 222, zero)

    folder = isolated / "exports"
    folder.mkdir()
    destination = SimpleNamespace(canonical_root=folder)
    reads = []
    def read_pair(item):
        reads.append(item.task_id)
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()
    @contextmanager
    def capture_lldp(previous):
        yield transfer.capture_machine_return_facts(
            sender, source_id=source, generation_id=generation, exported_task_ids=previous,
            read_raw_pair=read_pair, operations=frozenset({"SWITCH_LLDP"}),
        )
    @contextmanager
    def capture_base(previous):
        yield transfer.capture_machine_return_facts(
            sender, source_id=source, generation_id=generation, exported_task_ids=previous, read_raw_pair=read_pair,
        )
    def command(filename, *, mode=None, lldp_approved=False):
        output = StringIO()
        message = {"command":"export-machine-transfer","request_id":"1"*32,"site_id":507,
                   "launch_id":"launch","filename":filename}
        if mode:
            message[mode] = True
        assert child._machine_export_command(
            message, destination=destination, site=sender, site_id=507, launch_id="launch",
            source_id=source, generation_id=generation, output=output, capture_return=capture_base,
            capture_lldp_return=capture_lldp if lldp_approved else None,
        )
        return json.loads(output.getvalue())["status"]
    assert command("static.zip", mode="include_collection_results") == "saved"
    assert not reads
    initial = import_machine_return(receiver, folder / "static.zip", source_id=source, generation_id=generation)
    target = dict(initial.device_bindings)[switch]
    assert target != switch
    # Existing host observation is newer than both slave observations; returned
    # immutable history must not replace it or append a fake zero to Current.
    host_task, _ = _native_lldp_return_fixture(receiver, source, generation, target, target, 300, 334, one)
    assert command("not-approved.zip", mode="include_lldp_results") == "failed"
    assert not reads
    assert command("lldp.zip", mode="include_lldp_results", lldp_approved=True) == "saved"
    assert reads == [first.task_id, second.task_id]
    with ZipFile(folder / "lldp.zip") as package:
        facts=json.loads(package.read("facts.json"))
        assert [len(item["items"]) for item in facts] == [1, 0]
        assert [item["observed_at_ns"] for item in facts] == [100, 200]
        assert [item["terminal_at_ns"] for item in facts] == [112, 222]
        assert [item["source_receipt"].encode() for item in facts] == [first_receipt, second_receipt]
    with pytest.raises(PermissionError, match="not independently approved"):
        import_machine_return(receiver, folder / "lldp.zip", source_id=source, generation_id=generation)
    result = import_machine_return(receiver, folder / "lldp.zip", source_id=source, generation_id=generation,
                                   allowed_operations=frozenset({"SWITCH_LLDP"}))
    owner = _ReadOnlySite(receiver.directory, receiver.site_id, Event())
    for remote, local in result.task_bindings:
        item, data = read_collection_raw(owner, local)
        assert item.device_id == target and item.role == "BACKUP"
        assert (data, item.observed_at_ns) == ((one,112) if remote == first.task_id else (zero,222))
        assert item.fact_count == (1 if remote == first.task_id else 0)
    with closing(receiver._open("history")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (3,)
    with closing(receiver._open("static")) as db:
        address_id = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'", (target,)).fetchone()[0]
    current = read_switch_lldp_current(owner, device_id=target, address_id=address_id, limit=100, cursor=None)
    assert current["observed_at_ns"] == "300" and len(current["items"]) == 1
    assert not import_machine_return(receiver, folder / "lldp.zip", source_id=source, generation_id=generation,
                                     allowed_operations=frozenset({"SWITCH_LLDP"})).imported
    reads.clear()
    assert command("duplicate.zip", mode="include_lldp_results", lldp_approved=True) == "unchanged"
    assert not reads
    third, _ = _native_lldp_return_fixture(sender, source, generation, switch, 77, 400, 444, zero)
    assert command("lldp-newer.zip", mode="include_lldp_results", lldp_approved=True) == "saved"
    assert reads == [third.task_id]
    assert import_machine_return(receiver, folder / "lldp-newer.zip", source_id=source, generation_id=generation,
                                 allowed_operations=frozenset({"SWITCH_LLDP"})).imported
    assert read_switch_lldp_current(owner, device_id=target, address_id=address_id, limit=100, cursor=None)["items"] == []

    # A package whose structured neighbors contradict its receipt-bound native
    # Raw cannot be made canonical, even using an otherwise valid source ID.
    with pytest.raises(ValueError, match="facts differ"):
        export_machine_return(folder / "tampered.zip", site_id=507, source_id=source, generation_id=generation,
            base_revision=3, revision=4, resources=[], facts=[{**facts[0], "items": []}],
            raw={facts[0]["raw_member"]:one})


def test_optical_return_native_receipts_map_ap_and_ac_and_preserve_newer_current(isolated):
    from contextlib import contextmanager
    from io import StringIO
    from threading import Event
    from types import SimpleNamespace
    from zipfile import ZipFile
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, transition_collection_task, finish_collection_task, read_collection_raw
    from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical

    payload = (b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
               b"Module status: present\r\nOptical status: normal\r\n"
               b"Current diagnostic parameters:\r\n"
               b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
               b"43       3.31       6.10     -7.55         -6.09\r\n")
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 509)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 509)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    ac = sender.save_device("AC", kind="ac", primary_address="192.0.2.3")
    ap = sender.save_device("AP", kind="fit_ap", primary_address="192.0.2.4", backup_address="192.0.2.5")
    sender.enroll_fit_ap(ap, ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, 78), ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, 79), ap)

    def observe(site, ac_id, ap_id, local_ac, local_ap, stamp, terminal, data):
        owner = _ReadOnlySite(site.directory, site.site_id, Event())
        with closing(site._open("static")) as db:
            address_id, address = db.execute(
                "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'", (ap_id,)
            ).fetchone()
        admission = admit_collection_task(owner, operation="FIT_AP_OPTICAL", session_id=None, source_id=source,
            generation_id=generation, device_id=ap_id, address_id=address_id, role="BACKUP", admitted_at_ns=stamp)
        transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
        request = IntegerFitApRequest(site.site_id, SourceDeviceKey(source,generation,local_ac),
            SourceDeviceKey(source,generation,local_ap), ac_id, ap_id, address_id, "BACKUP")
        capture = FitApOpticalCapture(request, admission.session_id, 1)
        receipt = _fit_ap_optical_receipt(capture,address,data,stamp)
        locator=f"fit_ap_optical/session-{admission.session_id}/1.raw"
        path=site.directory/"raw"/locator
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        path.with_suffix(".receipt").write_bytes(receipt)
        rows=transfer._optical_return_rows(data)
        digest=sha256(receipt).hexdigest()
        _publish_verified_fit_ap_optical(owner,tuple((ap_id,address_id,row["interface"],ac_id,source,generation,
            stamp,row["rx_dbm"],row["tx_dbm"],row["module_status"],row["optical_status"],digest) for row in rows))
        finish_collection_task(owner,admission,outcome="OBSERVED",fact_count=len(rows),raw_receipt_sha256=digest,
            raw_file_id=f"{2*admission.task_id:032x}",receipt_file_id=f"{2*admission.task_id+1:032x}",
            raw_locator=locator,observed_at_ns=terminal)
        return admission,receipt

    old,receipt=observe(sender,ac,ap,78,79,100,110,payload)
    folder=isolated/"exports";folder.mkdir()
    destination=SimpleNamespace(canonical_root=folder)
    reads=[]
    def read_pair(item):
        reads.append(item.task_id)
        path=sender.directory/"raw"/item.raw_locator
        return path.read_bytes(),path.with_suffix(".receipt").read_bytes()
    @contextmanager
    def capture(previous):
        yield transfer.capture_machine_return_facts(sender,source_id=source,generation_id=generation,
            exported_task_ids=previous,read_raw_pair=read_pair,operations=frozenset({"FIT_AP_OPTICAL"}))
    def command(filename, mode=None, approved=False):
        output=StringIO()
        message={"command":"export-machine-transfer","request_id":"1"*32,"site_id":509,
                 "launch_id":"launch","filename":filename}
        if mode: message[mode]=True
        assert child._machine_export_command(message,destination=destination,site=sender,site_id=509,
            launch_id="launch",source_id=source,generation_id=generation,output=output,
            capture_optical_return=capture if approved else None)
        return json.loads(output.getvalue())["status"]
    assert command("static.zip")=="saved" and not reads
    initial=import_machine_return(receiver,folder/"static.zip",source_id=source,generation_id=generation)
    mapping=dict(initial.device_bindings)
    assert mapping[ac]!=ac and mapping[ap]!=ap
    host,_=observe(receiver,mapping[ac],mapping[ap],ac,ap,200,222,payload.replace(b"-7.55",b"-8.55"))
    assert command("denied.zip","include_optical_results")=="failed" and not reads
    assert command("optical.zip","include_optical_results",True)=="saved"
    assert reads==[old.task_id]
    with ZipFile(folder/"optical.zip") as package:
        fact=json.loads(package.read("facts.json"))[0]
    assert fact["source_receipt"].encode()==receipt
    assert fact["terminal_at_ns"]==110 and fact["observed_at_ns"]==100
    assert fact["items"][0]["module_status"] == "present"
    assert fact["items"][0]["optical_status"] == "normal"
    with pytest.raises(PermissionError,match="not independently approved"):
        import_machine_return(receiver,folder/"optical.zip",source_id=source,generation_id=generation,
                              allowed_operations=frozenset({"SWITCH_LLDP"}))
    scope=frozenset({"FIT_AP_OPTICAL"})
    result=import_machine_return(receiver,folder/"optical.zip",source_id=source,generation_id=generation,allowed_operations=scope)
    local=result.task_bindings[0][1]
    owner=_ReadOnlySite(receiver.directory,receiver.site_id,Event())
    item,data=read_collection_raw(owner,local)
    assert data==payload and item.device_id==mapping[ap] and item.observed_at_ns==110
    with closing(receiver._open("dynamic")) as db:
        assert db.execute("SELECT fit_ap_id,ac_id,observed_at_ns,rx_dbm,module_status,optical_status FROM fit_ap_optical_current").fetchall()==[
            (mapping[ap],mapping[ac],200,-8.55,"present","normal")]
    assert not import_machine_return(receiver,folder/"optical.zip",source_id=source,generation_id=generation,allowed_operations=scope).imported
    new,_=observe(sender,ac,ap,78,79,300,330,payload.replace(b"-7.55",b"-9.55"))
    assert command("new.zip","include_optical_results",True)=="saved"
    assert reads==[old.task_id,new.task_id]
    assert import_machine_return(receiver,folder/"new.zip",source_id=source,generation_id=generation,allowed_operations=scope).imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute("SELECT fit_ap_id,ac_id,observed_at_ns,rx_dbm,module_status,optical_status FROM fit_ap_optical_current").fetchall()==[
            (mapping[ap],mapping[ac],300,-9.55,"present","normal")]
    with pytest.raises(ValueError,match="facts differ"):
        export_machine_return(folder/"tamper.zip",site_id=509,source_id=source,generation_id=generation,
            base_revision=3,revision=4,resources=[],facts=[{**fact,"items":[]}],raw={fact["raw_member"]:payload})

@pytest.mark.parametrize("stage", ["terminal", "prefix", "after_admit", "partial_static", "tamper", "fact_tamper"])
def test_interrupted_return_resumes_exact_terminal_or_holds_unknown_phase(isolated, monkeypatch, stage):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    (isolated/"host").mkdir()
    site=foundation.initialize_integer_site(isolated/"host",511)
    source=site.register_source("slave")
    generation=site.enroll_source_generation(source)
    package=isolated/"exchange"/"return.zip"
    other=isolated/"exchange"/"other.zip"
    resources=[_resource(91,"switch","switch","192.0.2.91"),_resource(92,"AC","ac","192.0.2.92")]
    facts=[_fact(101,91,"SWITCH_PORT_INVENTORY","192.0.2.91",[{"interface_name":"Gi1/0/1","status":"up"}],"raw/101.bin",b"switch",10),
           _fact(102,92,"AC_FIT_AP_RESOURCES","192.0.2.92",[{"ap":"AP","online":True}],"raw/102.bin",b"ac",20)]
    raw={"raw/101.bin":b"switch","raw/102.bin":b"ac"}
    export_machine_return(package,site_id=511,source_id=source,generation_id=generation,base_revision=0,revision=1,
        resources=resources,facts=facts,raw=raw)
    export_machine_return(other,site_id=511,source_id=source,generation_id=generation,base_revision=0,revision=1,
        resources=[_resource(99,"different","switch","192.0.2.99")],facts=[],raw={})
    real_finish=transfer.finish_collection_task
    real_admit=transfer.admit_collection_task
    real_static=transfer._resource_bindings
    def finish_then_crash(*a,**kw):
        real_finish(*a,**kw)
        raise OSError("crash after terminal COMMIT")
    def admit_then_crash(*a,**kw):
        real_admit(*a,**kw)
        raise OSError("crash before local admission witness")
    def static_then_crash(site,source,generation,resources):
        real_static(site,source,generation,resources[:1])
        raise OSError("crash during Static resource admission")
    real_update=transfer._ImportCheckpoint.update
    def checkpoint_then_crash(self,**changes):
        real_update(self,**changes)
        if changes.get("tasks"):
            raise OSError("crash after exact completed task checkpoint")
    if stage=="prefix":
        monkeypatch.setattr(transfer._ImportCheckpoint,"update",checkpoint_then_crash)
    elif stage in ("terminal","tamper","fact_tamper"):
        monkeypatch.setattr(transfer,"finish_collection_task",finish_then_crash)
    elif stage=="after_admit":
        monkeypatch.setattr(transfer,"admit_collection_task",admit_then_crash)
    else:
        monkeypatch.setattr(transfer,"_resource_bindings",static_then_crash)
    with pytest.raises(OSError,match="crash"):
        import_machine_return(site,package,source_id=source,generation_id=generation)
    monkeypatch.setattr(transfer._ImportCheckpoint,"update",real_update)
    monkeypatch.setattr(transfer,"finish_collection_task",real_finish)
    monkeypatch.setattr(transfer,"admit_collection_task",real_admit)
    monkeypatch.setattr(transfer,"_resource_bindings",real_static)
    marker=site.directory/"raw"/"machine-transfer"/"import-pending.json"
    checkpoint=json.loads(marker.read_bytes())
    with pytest.raises(ValueError,match="previous import is unconfirmed"):
        import_machine_return(site,other,source_id=source,generation_id=generation)
    if stage in ("terminal","prefix","after_admit"):
        if stage == "after_admit":
            with closing(site._open("tasks")) as db:
                existing = db.execute("SELECT task_id FROM tasks ORDER BY task_id LIMIT 1").fetchone()[0]
        else:
            existing=(checkpoint["inflight"] if stage=="terminal" else checkpoint["tasks"][0])[1]
        mapped=dict(checkpoint["bindings"])[91]
        site.save_device("host updated",kind="switch",device_id=mapped)
        monkeypatch.setattr(transfer,"_resource_bindings",lambda *a: pytest.fail("Static replay"))
        result=import_machine_return(site,package,source_id=source,generation_id=generation)
        assert dict(result.task_bindings)[101]==existing and len(result.task_bindings)==2
        assert site.device(mapped)==(mapped,"host updated",False)
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM collection_history_index").fetchone()==(2,)
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT count(*) FROM collection_admissions").fetchone()==(2,)
        assert not marker.exists()
    else:
        if stage=="tamper":
            raw_path=next((site.directory/"raw"/"machine-transfer").glob("*.raw"))
            raw_path.write_bytes(b"corrupt")
        elif stage=="fact_tamper":
            with closing(site._open("history", writable=True)) as db:
                db.execute("UPDATE switch_port_facts SET ports_json='[]'")
                db.commit()
        before=marker.read_bytes()
        with pytest.raises(ValueError,match="previous import is unconfirmed"):
            import_machine_return(site,package,source_id=source,generation_id=generation)
        assert marker.read_bytes()==before


def test_checkpoint_before_admission_restarts_without_duplicate_task(isolated, monkeypatch):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 512)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    payload = b"switch-port-response"
    resource = _resource(91, "switch", "switch", "192.0.2.91")
    fact = _fact(
        101,
        91,
        "SWITCH_PORT_INVENTORY",
        "192.0.2.91",
        [{"interface_name": "Gi1/0/1", "status": "up"}],
        "raw/101.bin",
        payload,
        20,
    )
    package = isolated / "exchange" / "before-admission.zip"
    export_machine_return(
        package,
        site_id=512,
        source_id=source,
        generation_id=generation,
        base_revision=0,
        revision=1,
        resources=[resource],
        facts=[fact],
        raw={fact["raw_member"]: payload},
    )
    real_admit = transfer.admit_collection_task

    def fail_before_admission(*_args, **_kwargs):
        raise OSError("interrupted before admission")

    monkeypatch.setattr(transfer, "admit_collection_task", fail_before_admission)
    with pytest.raises(OSError, match="before admission"):
        import_machine_return(site, package, source_id=source, generation_id=generation)
    marker = site.directory / "raw" / "machine-transfer" / "import-pending.json"
    checkpoint = json.loads(marker.read_bytes())
    assert checkpoint["inflight"] == [101, None, None]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (0,)

    monkeypatch.setattr(transfer, "admit_collection_task", real_admit)
    restarted = foundation.PersistentIntegerSite(isolated / "host", 512)
    result = import_machine_return(restarted, package, source_id=source, generation_id=generation)
    assert result.imported and result.task_bindings[0][0] == 101
    assert not marker.exists()
    with closing(restarted._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (1,)
        assert db.execute("SELECT state FROM tasks").fetchone() == ("COMPLETED",)
    with closing(restarted._open("history")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (1,)


def test_checkpoint_after_admission_before_binding_resumes_without_duplicate_raw_or_facts(isolated, monkeypatch):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 512)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    payload = b"switch-port-after-admission"
    resource = _resource(91, "switch", "switch", "192.0.2.91")
    fact = _fact(
        101, 91, "SWITCH_PORT_INVENTORY", "192.0.2.91",
        [{"interface_name": "Gi1/0/1", "status": "up"}], "raw/101.bin", payload, 20,
    )
    package = isolated / "exchange" / "after-admission.zip"
    export_machine_return(
        package, site_id=512, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[fact],
        raw={fact["raw_member"]: payload},
    )
    real_admit = transfer.admit_collection_task

    def admit_then_crash(*args, **kwargs):
        real_admit(*args, **kwargs)
        raise OSError("interrupted after admission")

    monkeypatch.setattr(transfer, "admit_collection_task", admit_then_crash)
    with pytest.raises(OSError, match="after admission"):
        transfer.import_machine_return(site, package, source_id=source, generation_id=generation)
    marker = site.directory / "raw" / "machine-transfer" / "import-pending.json"
    checkpoint = json.loads(marker.read_bytes())
    assert checkpoint["bindings"] == [[91, site.resolve_source_device(SourceDeviceKey(source, generation, 91))]]
    assert checkpoint["inflight"] == [101, None, None]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (1,)
        assert db.execute("SELECT state FROM tasks").fetchone() == ("ADMITTED",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
    assert not list((site.directory / "raw" / "machine-transfer").glob("*.raw"))

    monkeypatch.setattr(transfer, "admit_collection_task", real_admit)
    restarted = foundation.PersistentIntegerSite(isolated / "host", 512)
    result = transfer.import_machine_return(restarted, package, source_id=source, generation_id=generation)
    assert result.imported and result.task_bindings[0][0] == 101
    assert not marker.exists()
    view = _ReadOnlySite(restarted.directory, restarted.site_id, __import__("threading").Event())
    bound, restored, _ = read_collection_raw_evidence(view, result.task_bindings[0][1])
    assert restored == payload and bound.task_id == result.task_bindings[0][1]
    with closing(restarted._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (1,)
        assert db.execute("SELECT state FROM tasks").fetchone() == ("COMPLETED",)
    with closing(restarted._open("history")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM switch_port_facts").fetchone() == (1,)
    duplicate = transfer.import_machine_return(restarted, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.task_bindings == result.task_bindings


def test_quick_ping_checkpoint_recovers_exact_admission_after_checkpoint_gap(monkeypatch, tmp_path, facts_trial):
    from threading import Event
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    facts_owner, authority, tasks, _history, _paths, proof = facts_trial
    assert facts_owner.publish_completed_quick_ping_facts(
        authority, proof(losses=(1,), sequences=(2, 0, 1)), current_launch_id=authority.launch_id,
    ) == 3
    enrollment = authority.start.scope.reservation.enrollment
    request = authority.start.scope.approved_request
    source = _ReadOnlySite(tasks.parent, enrollment.site_id, Event())
    with facts_owner.pin_persistent_windows_root(enrollment.root) as root:
        facts, raw, _ = transfer.capture_machine_return_quick_ping(
            source, root, source_id=request.source_id, generation_id=request.generation_id, exported_task_ids=[],
        )
    host_root = tmp_path / "quick-ping-admission-gap-host"
    host_root.mkdir()
    host = foundation.PersistentIntegerSite(host_root, enrollment.site_id)
    host.directory.mkdir()
    foundation._build_integer_site(host.directory, enrollment.site_id, include_formal_quick_ping=True)
    for i in range(request.source_id):
        peer = host.register_source(f"peer-{i}")
    for _ in range(request.generation_id):
        generation = host.enroll_source_generation(peer)
    host.save_device("existing host device", kind="switch")
    resource = _resource(request.device_id, "sender switch", "switch", "192.0.2.77")
    resource["backup_address"] = "127.0.0.1"
    package = tmp_path / "quick-ping-admission-gap.zip"
    transfer.export_machine_return(
        package, site_id=host.site_id, source_id=peer, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=facts, raw=raw,
    )
    real_update = transfer._ImportCheckpoint.update

    def crash_after_admission(self, **changes):
        if changes.get("inflight", [None, None, None])[1] is not None:
            raise OSError("crash before Quick Ping admission checkpoint binding")
        return real_update(self, **changes)

    monkeypatch.setattr(transfer._ImportCheckpoint, "update", crash_after_admission)
    with pytest.raises(OSError, match="admission checkpoint"):
        transfer.import_machine_return(
            host, package, source_id=peer, generation_id=generation, allowed_operations=frozenset({"QUICK_PING"}),
        )
    marker = host.directory / "raw" / "machine-transfer" / "import-pending.json"
    checkpoint = json.loads(marker.read_bytes())
    assert checkpoint["inflight"] == [facts[0]["remote_task_id"], None, None]
    with closing(host._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM quick_ping_admissions").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (1,)
        collection = db.execute(
            "SELECT c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
            "a.device_id,a.address_id,a.role,c.started_at_ns FROM collection_admissions c "
            "JOIN quick_ping_admissions a USING(session_id) WHERE c.task_id=(SELECT task_id FROM tasks)",
        ).fetchone()
        assert collection[:3] == ("QUICK_PING", peer, generation)
        assert collection[3:6] == collection[6:9] and collection[9] is None

    monkeypatch.setattr(transfer._ImportCheckpoint, "update", real_update)
    restarted = foundation.PersistentIntegerSite(host_root, enrollment.site_id)
    result = transfer.import_machine_return(
        restarted, package, source_id=peer, generation_id=generation, allowed_operations=frozenset({"QUICK_PING"}),
    )
    assert result.imported and result.task_bindings[0][0] == facts[0]["remote_task_id"]
    assert not marker.exists()
    with closing(restarted._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM quick_ping_admissions").fetchone() == (1,)
        assert db.execute("SELECT state FROM tasks").fetchone() == ("COMPLETED",)
    with closing(restarted._open("history")) as db:
        assert db.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (3,)
        assert db.execute("SELECT count(*) FROM quick_ping_completion_evidence").fetchone() == (1,)


def test_completed_ac_resource_import_recovers_missing_history_raw_binding(isolated):
    import os
    import subprocess
    import sys
    from pathlib import Path

    from threading import Event
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 513)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    payload = b"ac-resource-response"
    resource = _resource(92, "returned AC", "ac", "192.0.2.92")
    fact = _fact(
        102,
        92,
        "AC_FIT_AP_RESOURCES",
        "192.0.2.92",
        [{"ap": "FIT-AP-92", "online": True}],
        "raw/102.bin",
        payload,
        30,
    )
    package = isolated / "exchange" / "missing-history.zip"
    export_machine_return(
        package,
        site_id=513,
        source_id=source,
        generation_id=generation,
        base_revision=0,
        revision=1,
        resources=[resource],
        facts=[fact],
        raw={fact["raw_member"]: payload},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    task_id = first.task_bindings[0][1]
    with closing(site._open("history", writable=True)) as db:
        original = db.execute(
            "SELECT * FROM collection_history_index WHERE task_id=?", (task_id,),
        ).fetchone()
        assert original is not None
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (task_id,))
        db.commit()
    repo_root = Path(__file__).resolve().parents[1]
    child_code = """
import json
import sys
from pathlib import Path
from netconsole.application.rail_transit.v2_machine_transfer import import_machine_return
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
site = PersistentIntegerSite(Path(sys.argv[1]), int(sys.argv[2]))
result = import_machine_return(site, Path(sys.argv[5]), source_id=int(sys.argv[3]), generation_id=int(sys.argv[4]))
print(json.dumps({"imported": result.imported, "task_bindings": result.task_bindings}))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in (repo_root / "src", repo_root / "tests", env.get("PYTHONPATH", "")) if path
    )
    env["NETCONSOLE_RUNTIME_MODE"] = "test"
    env["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "0"
    env.pop("NETCONSOLE_DEV_REAL_DATA", None)
    child = subprocess.run(
        [sys.executable, "-c", child_code, str(site.directory.parent), str(site.site_id), str(source),
         str(generation), str(package)],
        cwd=repo_root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
    )
    duplicate = json.loads(child.stdout)
    assert not duplicate["imported"]
    assert duplicate["task_bindings"] == [list(pair) for pair in first.task_bindings]
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    bound, restored_payload, restored_receipt = read_collection_raw_evidence(view, task_id)
    assert restored_payload == payload
    with closing(site._open("history")) as db:
        assert db.execute(
            "SELECT * FROM collection_history_index WHERE task_id=?", (task_id,),
        ).fetchone() == original
    assert bound.raw_locator == original[15] and restored_receipt == (site.directory / "raw" / original[15]).with_suffix(".receipt").read_bytes()


@pytest.mark.parametrize("conflict", ["session", "session_missing_history", "history", "both_with_raw"])
@pytest.mark.parametrize("identity", ["source_id", "generation_id"])
def test_completed_return_refuses_source_conflict_before_recovery(isolated, conflict, identity):
    from threading import Event

    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    host_root = isolated / "host"
    host_root.mkdir()
    site = foundation.initialize_integer_site(host_root, 513)
    source = site.register_source("original")
    other_generation = site.enroll_source_generation(source)
    generation = site.enroll_source_generation(source)
    other_source = site.register_source("different")
    payload = b"source-scoped-ac-response"
    resource = _resource(92, "returned AC", "ac", "192.0.2.92")
    fact = _fact(102, 92, "AC_FIT_AP_RESOURCES", "192.0.2.92", [{"ap": "FIT-AP-92", "online": True}],
                 "raw/102.bin", payload, 30)
    package = isolated / "exchange" / "session-conflict.zip"
    export_machine_return(
        package, site_id=513, source_id=source, generation_id=generation, base_revision=0,
        revision=1, resources=[resource], facts=[fact], raw={fact["raw_member"]: payload},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    task_id = dict(first.task_bindings)[102]
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    item, original_raw, original_receipt = read_collection_raw_evidence(view, task_id)
    raw_path = site.directory / "raw" / item.raw_locator
    receipt_path = raw_path.with_suffix(".receipt")
    keep_raw = conflict == "both_with_raw"
    if not keep_raw:
        raw_path.unlink()
        receipt_path.unlink()
    if conflict == "session_missing_history":
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("DELETE FROM collection_history_index WHERE task_id=?", (task_id,))
    conflicting = other_source if identity == "source_id" else other_generation
    original = source if identity == "source_id" else generation
    assert conflicting != original
    targets = {
        "session": [("tasks", "sessions")],
        "session_missing_history": [("tasks", "sessions")],
        "history": [("history", "collection_history_index")],
        "both_with_raw": [("tasks", "sessions"), ("tasks", "collection_admissions"),
                          ("history", "collection_history_index")],
    }[conflict]

    def set_source(value):
        for domain, table in targets:
            with closing(site._open(domain, writable=True)) as db, db:
                assert db.execute(f"UPDATE {table} SET {identity}=? WHERE session_id=?",
                                  (value, item.session_id)).rowcount == 1

    set_source(conflicting)
    if keep_raw:
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (task_id,))

    databases = tuple(site.directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history"))
    package_before = package.read_bytes()
    before = tuple(path.read_bytes() for path in databases)
    with pytest.raises(ValueError, match="scope changed|(?:identities|task evidence) differ[s]?; no replay"):
        import_machine_return(foundation.PersistentIntegerSite(host_root, 513), package,
                              source_id=source, generation_id=generation)
    if keep_raw:
        assert (raw_path.read_bytes(), receipt_path.read_bytes()) == (original_raw, original_receipt)
    else:
        assert not raw_path.exists() and not receipt_path.exists()
    assert tuple(path.read_bytes() for path in databases) == before
    assert package.read_bytes() == package_before

    set_source(original)
    after = None
    for _ in range(2):
        reopened = foundation.PersistentIntegerSite(host_root, 513)
        result = import_machine_return(reopened, package, source_id=source, generation_id=generation)
        assert not result.imported and result.task_bindings == first.task_bindings
        assert (raw_path.read_bytes(), receipt_path.read_bytes()) == (original_raw, original_receipt)
        assert read_collection_raw_evidence(_ReadOnlySite(reopened.directory, 513, Event()), task_id)[0] == item
        assert package.read_bytes() == package_before
        current = tuple(path.read_bytes() for path in databases)
        if after is not None:
            assert current == after
        after = current


@pytest.mark.parametrize("condition", [
    "RUNNING", "ADMITTED", "tasks-receipt", "tasks-count", "history-file-id", "history-missing",
    "facts-content", "raw-content", "receipt-content",
])
def test_completed_fact_history_recovers_missing_raw_and_task_terminal_state(isolated, condition):
    from threading import Event
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 515)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    payload = b"completed-facts-with-missing-raw"
    resource = _resource(92, "returned AC", "ac", "192.0.2.92")
    fact = _fact(
        902, 92, "AC_FIT_AP_RESOURCES", "192.0.2.92", [{"ap": "FIT-AP-92", "online": True}],
        "raw/902.bin", payload, 30,
    )
    package = isolated / "exchange" / "completed-facts-missing-raw.zip"
    export_machine_return(
        package, site_id=515, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[fact],
        raw={fact["raw_member"]: payload},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    task_id = dict(first.task_bindings)[902]
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    bound, _, _ = read_collection_raw_evidence(view, task_id)
    raw_path = site.directory / "raw" / bound.raw_locator
    receipt_path = raw_path.with_suffix(".receipt")
    raw_path.unlink()
    receipt_path.unlink()
    prior_state = "ADMITTED" if condition == "ADMITTED" else "RUNNING"
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state=? WHERE task_id=?", (prior_state, task_id))
    with pytest.raises(ValueError, match="nonterminal collection Tasks row contains terminal evidence"):
        read_collection_task(view, task_id)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id=?", (task_id,)).fetchone() == (1,)
        assert db.execute("SELECT outcome FROM collection_history_index WHERE task_id=?", (task_id,)).fetchone() == ("OBSERVED",)

    invalid_witness = {
        "tasks-receipt": ("tasks", "UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?", "0" * 64),
        "tasks-count": ("tasks", "UPDATE collection_admissions SET fact_count=? WHERE task_id=?", 2),
        "history-file-id": ("history", "UPDATE collection_history_index SET raw_file_id=? WHERE task_id=?", "0" * 32),
        "facts-content": ("history", "UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?", "[]"),
    }.get(condition)
    if invalid_witness is not None:
        domain, sql, replacement = invalid_witness
        with closing(site._open(domain, writable=True)) as db, db:
            assert db.execute(sql, (replacement, task_id)).rowcount == 1
    elif condition == "history-missing":
        with closing(site._open("history", writable=True)) as db, db:
            assert db.execute("DELETE FROM collection_history_index WHERE task_id=?", (task_id,)).rowcount == 1
    elif condition == "raw-content":
        raw_path.write_bytes(b"different payload")
    elif condition == "receipt-content":
        receipt_path.write_bytes(b"different receipt")
    if condition not in {"ADMITTED", "RUNNING"}:
        def snapshot():
            return {path.relative_to(site.directory): path.read_bytes()
                    for path in site.directory.rglob("*") if path.is_file()}

        before = snapshot()
        package_before = package.read_bytes()
        with pytest.raises(ValueError, match="evidence differs|Facts differ"):
            import_machine_return(site, package, source_id=source, generation_id=generation)
        assert snapshot() == before
        assert package.read_bytes() == package_before
        return

    duplicate = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.task_bindings == first.task_bindings
    assert raw_path.read_bytes() == payload and receipt_path.is_file()
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("COMPLETED",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id=?", (task_id,)).fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM collection_history_index WHERE task_id=?", (task_id,)).fetchone() == (1,)


def test_completed_fact_history_repairs_missing_tasks_terminal_admission(isolated):
    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 516)
    source = site.register_source("slave")
    generation = site.enroll_source_generation(source)
    payload = b"history-terminal-admission-gap"
    resource = _resource(93, "returned AC", "ac", "192.0.2.93")
    fact = _fact(903, 93, "AC_FIT_AP_RESOURCES", "192.0.2.93", [{"ap": "FIT-AP-93", "online": True}],
                 "raw/903.bin", payload, 31)
    package = isolated / "exchange" / "history-terminal-admission-gap.zip"
    export_machine_return(
        package, site_id=516, source_id=source, generation_id=generation, base_revision=0, revision=1,
        resources=[resource], facts=[fact], raw={fact["raw_member"]: payload},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    task_id = dict(first.task_bindings)[903]
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=?", (task_id,))
        db.execute("UPDATE collection_admissions SET outcome=NULL,fact_count=NULL,completed_at_ns=NULL,"
                   "raw_receipt_sha256=NULL,raw_file_id=NULL,receipt_file_id=NULL,raw_locator=NULL WHERE task_id=?",
                   (task_id,))
    duplicate = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.task_bindings == first.task_bindings
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state,outcome,fact_count,completed_at_ns FROM tasks JOIN collection_admissions USING(task_id) WHERE task_id=?",
                          (task_id,)).fetchone() == ("COMPLETED", "OBSERVED", 1, 31)


from test_v2_persistent_collector_lease import enrolled, quick_ping, facts_trial


def test_quick_ping_return_exact_native_run_and_mapped_facts(monkeypatch,tmp_path,facts_trial):
    from threading import Event
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_quick_ping_facts import read_quick_ping_completion_evidence
    facts_owner,authority,tasks,history,_paths,proof=facts_trial
    assert facts_owner.publish_completed_quick_ping_facts(authority,proof(losses=(1,),sequences=(2,0,1)),current_launch_id=authority.launch_id)==3
    enrollment=authority.start.scope.reservation.enrollment
    request=authority.start.scope.approved_request
    source=_ReadOnlySite(tasks.parent,enrollment.site_id,Event())
    with facts_owner.pin_persistent_windows_root(enrollment.root) as root:
        facts,raw,selected=transfer.capture_machine_return_quick_ping(source,root,source_id=request.source_id,generation_id=request.generation_id,exported_task_ids=[])
        assert transfer.capture_machine_return_quick_ping(source,root,source_id=request.source_id,generation_id=request.generation_id,exported_task_ids=selected)==([],{},set())
    assert len(facts)==1 and len(raw)==1
    assert [item["outcome"] for item in facts[0]["items"]]==["REPLY","NO_REPLY","REPLY"]
    host_root=tmp_path/"independent-host"
    host_root.mkdir()
    host=foundation.PersistentIntegerSite(host_root,enrollment.site_id)
    host.directory.mkdir()
    foundation._build_integer_site(host.directory,enrollment.site_id,include_formal_quick_ping=True)
    for i in range(request.source_id):
        peer=host.register_source(f"peer-{i}")
    assert peer==request.source_id
    for _ in range(request.generation_id):
        generation=host.enroll_source_generation(peer)
    assert generation==request.generation_id
    host.save_device("existing host device",kind="switch")
    resource=_resource(request.device_id,"sender switch","switch","192.0.2.77")
    resource["backup_address"]="127.0.0.1"
    package=tmp_path/"quick-ping-return.zip"
    exported=transfer.export_machine_return(package,site_id=host.site_id,source_id=peer,generation_id=generation,
                           base_revision=0,revision=1,resources=[resource],facts=facts,raw=raw)
    with pytest.raises(PermissionError):
        transfer.import_machine_return(host,package,source_id=peer,generation_id=generation)
    import_scope=frozenset({"QUICK_PING"})
    # Recovery verifies existing completed task/facts; it may not repeat admission.
    publish=transfer._publish_return_quick_ping
    def interrupt(*args,**kwargs):
        publish(*args,**kwargs)
        raise OSError("post completion interruption")
    monkeypatch.setattr(transfer,"_publish_return_quick_ping",interrupt)
    with pytest.raises(OSError,match="post completion"):
        transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=import_scope)
    monkeypatch.setattr(transfer,"_publish_return_quick_ping",publish)
    result=transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=import_scope)
    assert result.imported and result.package_id==exported.package_id
    mapped=dict(result.device_bindings)[request.device_id]
    task=result.task_bindings[0][1]
    target,probes,rows,completion=read_quick_ping_completion_evidence(_ReadOnlySite(host.directory,host.site_id,Event()),task_id=task,
                                                          session_id=1,launch_id=authority.launch_id)
    assert target.device_id==mapped!=request.device_id and target.role=="BACKUP"
    assert [probe.outcome for probe in probes]==["REPLY","NO_REPLY","REPLY"]
    assert probes[1].rtt_ms is None and json.loads(completion)["kind"]=="netconsole-v2-quick-ping-machine-return"
    from contextlib import ExitStack
    from types import SimpleNamespace
    receiver_root=SimpleNamespace(api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="e"*32)
    view=_ReadOnlySite(host.directory,host.site_id,Event())
    def replay():
        with ExitStack() as held:
            return facts_owner.read_enrolled_quick_ping_completion(view,receiver_root,held,task_id=task,session_id=1,
              capture_launch_id=authority.launch_id,include_origin=True)
    assert replay()==((target,probes,"127.0.0.1"),"MACHINE_RETURN")
    returned=host.directory/"raw"/json.loads(completion)["raw_locator"]
    original=returned.read_bytes()
    returned.write_bytes(original+b"x")
    try:
        with pytest.raises(ValueError):
            replay()
    finally:
        returned.write_bytes(original)
    assert replay()==((target,probes,"127.0.0.1"),"MACHINE_RETURN")
    repeat=transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=import_scope)
    assert not repeat.imported and repeat.task_bindings==result.task_bindings
    bad=[{**facts[0],"items":[{**facts[0]["items"][0],"rtt_ms":999},*facts[0]["items"][1:]]}]
    with pytest.raises(ValueError,match="Facts differ"):
        transfer.export_machine_return(tmp_path/"wrong-quick.zip",site_id=host.site_id,source_id=peer,generation_id=generation,
                                      base_revision=1,revision=2,resources=[],facts=bad,raw=raw)


def test_quick_ping_duplicate_import_recovers_missing_facts(tmp_path, facts_trial):
    from threading import Event
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_quick_ping_facts import read_quick_ping_completion_evidence

    facts_owner, authority, tasks, _history, _paths, proof = facts_trial
    assert facts_owner.publish_completed_quick_ping_facts(
        authority,
        proof(losses=(1,), sequences=(2, 0, 1)),
        current_launch_id=authority.launch_id,
    ) == 3
    enrollment = authority.start.scope.reservation.enrollment
    request = authority.start.scope.approved_request
    source = _ReadOnlySite(tasks.parent, enrollment.site_id, Event())
    with facts_owner.pin_persistent_windows_root(enrollment.root) as root:
        facts, raw, selected = transfer.capture_machine_return_quick_ping(
            source,
            root,
            source_id=request.source_id,
            generation_id=request.generation_id,
            exported_task_ids=[],
        )
    assert len(facts) == len(raw) == len(selected) == 1

    host_root = tmp_path / "quick-ping-missing-facts-host"
    host_root.mkdir()
    host = foundation.PersistentIntegerSite(host_root, enrollment.site_id)
    host.directory.mkdir()
    foundation._build_integer_site(host.directory, enrollment.site_id, include_formal_quick_ping=True)
    for i in range(request.source_id):
        peer = host.register_source(f"peer-{i}")
    assert peer == request.source_id
    for _ in range(request.generation_id):
        generation = host.enroll_source_generation(peer)
    assert generation == request.generation_id
    host.save_device("existing host device", kind="switch")
    resource = _resource(request.device_id, "sender switch", "switch", "192.0.2.77")
    resource["backup_address"] = "127.0.0.1"
    package = tmp_path / "quick-ping-return-missing-facts.zip"
    exported = transfer.export_machine_return(
        package,
        site_id=host.site_id,
        source_id=peer,
        generation_id=generation,
        base_revision=0,
        revision=1,
        resources=[resource],
        facts=facts,
        raw=raw,
    )
    scope = frozenset({"QUICK_PING"})
    imported = transfer.import_machine_return(
        host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
    )
    assert imported.imported and imported.package_id == exported.package_id

    view = _ReadOnlySite(host.directory, host.site_id, Event())
    task_id = imported.task_bindings[0][1]
    with closing(host._open("tasks")) as db:
        session_id = db.execute("SELECT session_id FROM sessions WHERE task_id=?", (task_id,)).fetchone()[0]
    target_before, probes_before, expected, completion = read_quick_ping_completion_evidence(
        view,
        task_id=task_id,
        session_id=session_id,
        launch_id=authority.launch_id,
    )
    raw_locator = json.loads(completion)["raw_locator"]
    raw_path = host.directory / "raw" / raw_locator
    body, receipt = raw_path.read_bytes(), raw_path.with_suffix(".receipt").read_bytes()
    with closing(host._open("history", writable=True)) as db:
        evidence = db.execute(
            "SELECT * FROM quick_ping_completion_evidence WHERE session_id=?",
            (session_id,),
        ).fetchone()
        assert len(expected) == 3 and evidence is not None
        db.execute("DELETE FROM quick_ping_facts WHERE session_id=?", (session_id,))
        db.commit()

    duplicate = transfer.import_machine_return(
        host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
    )
    assert not duplicate.imported and duplicate.task_bindings == imported.task_bindings
    target_after, probes_after, restored, completion_after = read_quick_ping_completion_evidence(
        view,
        task_id=task_id,
        session_id=session_id,
        launch_id=authority.launch_id,
    )
    assert target_after == target_before and probes_after == probes_before
    assert restored == expected and completion_after == completion
    assert raw_path.read_bytes() == body and raw_path.with_suffix(".receipt").read_bytes() == receipt

    with closing(host._open("history", writable=True)) as db:
        db.execute(
            "UPDATE quick_ping_facts SET run_sha256=? WHERE session_id=? AND probe_sequence=0",
            ("0" * 64, session_id),
        )
        db.commit()
    with pytest.raises(ValueError, match="Quick Ping.*conflicting"):
        transfer.import_machine_return(
            host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
        )


@pytest.mark.parametrize("stage", ["normal", "before_raw", "after_facts"])
def test_private_runtime_quick_ping_transfer_selected_peer(monkeypatch,tmp_path,enrolled,stage):
    from io import StringIO
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as facts_owner, v2_persistent_quick_ping_native as native,
        v2_persistent_quick_ping_runner as runner, v2_persistent_quick_ping_raw as raw,
        v2_persistent_quick_ping_raw_provision as provision,
    )
    from netconsole.backend import v2_persistent_catalog_child as child,v2_persistent_catalog as catalog
    from netconsole.backend import electron_integer_quick_ping as desktop,v2_product_runtime_admission as runtime
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from test_v2_persistent_collector_lease import _RAW_TIME,enrolled as enrolled_fixture
    sender,leaf,_control,pin,_=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    for module in (facts_owner,runner,provision,raw):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    monkeypatch.setattr(provision,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(raw,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(native,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(desktop,"runtime_mode",lambda:desktop.RuntimeMode.DESKTOP)
    class Child:
        def __init__(self,host): self.host=host
        def records(self):
            for seq in range(3):
                yield json.dumps({"resp":{"host":self.host,"seq":seq,"rtt":12.5}}).encode()+b"\n",_RAW_TIME,100
            yield json.dumps({"summary":{"host":self.host,"xmt":3,"rcv":3,"loss":0}}).encode()+b"\n",_RAW_TIME,100
        def finish(self): return 0
    monkeypatch.setattr(native,"_spawn_desktop",lambda host,*_args:Child(host))
    sender.register_local_source(11,22)
    enrollment=sender.enrollment
    params={"site_id":str(enrollment.site_id),"launch_id":sender.launch_id}
    token="a"*32; headers={"x-netconsole-session":token}
    directory=tmp_path/"approved-exchange";directory.mkdir()
    with pin(enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=directory,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="e"*32)
    def action(owner,kind,name):
        command={"command":kind,"request_id":"3"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":name}
        out=StringIO()
        assert child._runtime_collection_transfer_command(command,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
             launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=sender.launch_id,
              runtime_admission=sender,live_static_enrollment=sender.live_static_enrollment) as app,TestClient(app) as client:
        for address in ("21","22"):
            response=client.post("/api/v2/integer/quick-ping/start",params=params,headers=headers,json={"device_id":"11","address_id":address})
            assert response.status_code==200,response.text
        assert action(sender,"export-quick-ping-transfer","quick.zip")=="saved"
        assert action(sender,"export-quick-ping-transfer","quick2.zip")=="unchanged"
        assert action(sender,"import-quick-ping-transfer","quick.zip")=="failed"
    host_tmp=tmp_path/"host-product";host_tmp.mkdir()
    host_fixture=enrolled_fixture.__wrapped__(monkeypatch,host_tmp)
    host,_leaf,_control,_pin,_=runtime_site_fixture(monkeypatch,host_tmp,host_fixture,writable_receipt=True)
    target_site=foundation.PersistentIntegerSite(host.enrollment.root,host.enrollment.site_id)
    peer=target_site.register_source("sender")
    generation=target_site.enroll_source_generation(peer)
    target_site.bind_source_device(SourceDeviceKey(peer,generation,11),11)
    target_site.bind_source_device(SourceDeviceKey(peer,generation,33),33)
    host.register_local_source(11,21)
    assert host.resolve_target(11,21).source_id!=peer
    assert action(host,"import-heartbeat-transfer","quick.zip")=="failed"
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories import v2_persistent_quick_ping_facts as repository
    marker=target_site.directory/"raw"/"machine-transfer"/"import-pending.json"
    if stage != "normal":
        write=transfer._write_raw
        publish=repository._publish_verified_facts
        def before_raw(*args,**kwargs):
            raise OSError("interrupted before Raw publication")
        def after_facts(*args,**kwargs):
            publish(*args,**kwargs)
            raise OSError("interrupted after immutable Facts")
        monkeypatch.setattr(transfer,"_write_raw",before_raw if stage=="before_raw" else write)
        monkeypatch.setattr(repository,"_publish_verified_facts",after_facts if stage=="after_facts" else publish)
        assert action(host,"import-quick-ping-transfer","quick.zip")=="unconfirmed"
        pending=json.loads(marker.read_bytes())
        assert pending["inflight"][1:]==[1,1] and pending["tasks"]==[]
        monkeypatch.setattr(transfer,"_write_raw",write)
        monkeypatch.setattr(repository,"_publish_verified_facts",publish)
        host=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"d"*32)
        if stage=="after_facts":
            receipt=next(marker.parent.glob("*.receipt"))
            saved=receipt.read_bytes()
            receipt.write_bytes(saved+b"x")
            assert action(host,"import-quick-ping-transfer","quick.zip")=="unconfirmed"
            assert json.loads(marker.read_bytes())==pending
            receipt.write_bytes(saved)
            with closing(target_site._open("history",writable=True)) as db:
                db.execute("UPDATE quick_ping_facts SET rtt_ms=99 WHERE session_id=1 AND probe_sequence=0")
                db.commit()
            assert action(host,"import-quick-ping-transfer","quick.zip")=="unconfirmed"
            assert json.loads(marker.read_bytes())==pending
            with closing(target_site._open("history",writable=True)) as db:
                assert db.execute("SELECT rtt_ms FROM quick_ping_facts WHERE session_id=1 AND probe_sequence=0").fetchone()==(99,)
                db.execute("UPDATE quick_ping_facts SET rtt_ms=12.5 WHERE session_id=1 AND probe_sequence=0")
                db.commit()
    assert action(host,"import-quick-ping-transfer","quick.zip")=="imported"
    assert action(host,"import-quick-ping-transfer","quick.zip")=="imported"
    assert not marker.exists()
    reopened=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"b"*32)
    with reopened.hold_site() as (site,root,held):
        for i,address in enumerate(("192.0.2.1","127.0.0.1"),1):
            result,origin=facts_owner.read_enrolled_quick_ping_completion(site,root,held,task_id=i,session_id=i,
                capture_launch_id=sender.launch_id,include_origin=True)
            assert origin=="MACHINE_RETURN" and result[2]==address and len(result[1])==3
    if stage=="normal":
        from datetime import datetime,timedelta
        from netconsole.core.v2_history_index_scope import history_utc_millis
        from netconsole.backend import v2_unattended_history_export as export
        monkeypatch.setattr(export,"_ENROLLED_PAGE",1)
        start=history_utc_millis(_RAW_TIME);before=history_utc_millis((datetime.fromisoformat(start.replace("Z","+00:00"))+timedelta(seconds=1)).isoformat(timespec="milliseconds"))
        request={"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,"operation":"QUICK_PING",
                 "from_at":start,"before_at":before,"targets":json.dumps([["11","22","BACKUP"],["11","21","PRIMARY"]])}
        endpoint="/api/v2/integer/unattended/history/export"
        for module in (facts_owner,runner,provision,raw):
            monkeypatch.setattr(module,"pin_persistent_windows_root",_pin)
        with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
                runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app,TestClient(app) as client:
            response=client.get(endpoint,params=request,headers=headers)
            assert response.status_code==200,response.text
            assert response.json()["summary"]["facts"]==6
            assert [item["origin"] for item in response.json()["items"]]==["MACHINE_RETURN","MACHINE_RETURN"]
            ledger_path=target_site.directory/"raw"/"machine-transfer"/"import-ledger.json"
            original_ledger=ledger_path.read_bytes()
            drift=json.loads(original_ledger)
            assert len(drift["packages"])==1
            drift["packages"][0]["revision"]=2
            ledger_path.write_bytes(transfer._canonical(drift))
            try:
                invalid=client.get(endpoint,params=request,headers=headers)
                assert invalid.status_code in (403,409,503),invalid.text
                assert "items" not in invalid.json()
            finally:
                ledger_path.write_bytes(original_ledger)
            assert client.get(endpoint,params=request,headers=headers).json()==response.json()
            started=client.post("/api/v2/integer/quick-ping/start",params={"site_id":request["site_id"],"launch_id":reopened.launch_id},
                                headers=headers,json={"device_id":"11","address_id":"21"})
            assert started.status_code==200,started.text
            response=client.get(endpoint,params=request,headers=headers)
            assert response.status_code==200,response.text
            items=response.json()["items"]
            assert response.json()["summary"]["facts"]==9
            assert [item["origin"] for item in items]==["MACHINE_RETURN","MACHINE_RETURN","NATIVE_CAPTURE"]
            assert items[-1]["task"]["source_id"]!=items[0]["task"]["source_id"]
            assert all(len(item["raw"])==4 for item in items)


@pytest.mark.parametrize("stage", ["after_terminal", "after_facts", "before_facts"])
def test_syslog_return_actual_closed_native_segment_preserves_unknown_mapping(monkeypatch,tmp_path,enrolled,stage):
    from threading import Event
    import socket
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import (
        v2_machine_transfer as transfer,v2_persistent_syslog_raw_run as raw,
        v2_persistent_syslog_history as history,v2_persistent_syslog_segment as segment,
        v2_persistent_raw_pair as pair,
    )
    from netconsole.backend import v2_persistent_catalog as catalog,v2_product_syslog_evidence as evidence,v2_product_runtime_syslog_history as replay
    from netconsole.storage import v2_catalog_operator_receipt as controls
    from netconsole.application.rail_transit.v2_integer_syslog_desktop import SyslogListenerConfig
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_syslog_facts,read_stopped_copy_unassociated_syslog_facts
    from test_v2_product_runtime_syslog import _port,_wait,runtime_site_fixture
    sender,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    for module in (evidence,replay,controls):
        monkeypatch.setattr(module,"_protected_profile",protected)
    sender.register_local_source(11,22)
    target=sender.resolve_target(11,22); enrollment=sender.enrollment; token="a"*32
    params={"site_id":str(enrollment.site_id),"launch_id":sender.launch_id}
    headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=sender.launch_id,
             runtime_admission=sender,live_static_enrollment=sender.live_static_enrollment) as app,TestClient(app) as client:
        original=client.get(url+"/config",params=params,headers=headers).json()["saved_listener"]
        assert client.put(url+"/config",params=params,headers=headers,json={**config.as_settings(),"expected_revision":original["revision"]}).status_code==200
        assert client.post(url+"/reopen",params=params,headers=headers).status_code==200
        unknown_payload = b"<34>Dec 22 12:00:00 host unknown"
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            udp.bind(("127.0.0.2",0))
            udp.sendto(unknown_payload,("127.0.0.1",config.port))
        # The interruption cases require two distinct durable segments;
        # concurrent UDP/TCP ingress may legitimately batch both messages.
        _wait(lambda: client.get(url+"/status",params=params,headers=headers).json()["storage"]["sealed_records"]==1)
        _wait(lambda: len(next(row for row in client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()["other_runs"] if row["owner"]=="syslog")["tasks"])==1)
        with socket.create_connection(("127.0.0.1",config.port),timeout=2) as tcp:
            from pathlib import Path
            data=(Path(__file__).parent/"fixtures"/"ground_unattended"/"h3c_mr_syslog_3cd.txt").read_bytes().splitlines()[4]
            data = b"<189>1 2026-07-26T05:25:36+00:60 TEST-MR-CT WMESH - - - " + data[data.index(b"%%10WMESH"):]
            tcp.sendall(str(len(data)).encode()+b" "+data)
        # A sealed segment may contain both messages. Task fact counts are set on stop.
        _wait(lambda: client.get(url+"/status",params=params,headers=headers).json()["storage"]["sealed_records"]==2)
        assert client.post(url+"/stop",params=params,headers=headers).status_code==200
        runs=client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()["other_runs"]
        tasks=next(row for row in runs if row["owner"]=="syslog")["tasks"]
        assert 1<=len(tasks)<=2 and sum(task["fact_count"] for task in tasks)==2
    with sender.hold_site(exclusive=True) as (site,root,held):
        facts,raws,ids=transfer.capture_machine_return_syslog(sender,site,root,source_id=target.source_id,
                   generation_id=target.generation_id,exported_task_ids=[],runtime_run_evidence=replay._runtime_run_evidence,
                   read_segment=replay.read_enrolled_syslog_segment)
        assert transfer.capture_machine_return_syslog(sender,site,root,source_id=target.source_id,
                   generation_id=target.generation_id,exported_task_ids=ids,runtime_run_evidence=replay._runtime_run_evidence,
                   read_segment=replay.read_enrolled_syslog_segment)==([],{},set())
    assert 1<=len(facts)==len(raws)<=2 and sum(len(fact["items"]) for fact in facts)==2
    assert {row["mapping_state"] for fact in facts for row in fact["items"]}=={"MAPPED","UNMAPPED"}
    if stage == "after_terminal":
        fact = facts[0]
        packet = json.loads(raws[fact["raw_member"]])
        allocation = packet["allocation"]
        assert allocation["schema"] == 2
        verify_scope = {"site_id": enrollment.site_id, "source_id": target.source_id, "generation_id": target.generation_id}
        schema_one = {key: value for key, value in allocation.items()
                      if key not in {"ready_marker_sha256", "static_snapshot_sha256"}}
        schema_one["schema"] = 1
        proof = {"allocation": schema_one, "segment": packet["segment"], "closed": packet["closed"]}
        prior = transfer._canonical({**packet, **proof})
        prior_fact = {**fact, "raw_sha256": sha256(prior).hexdigest(),
                      "segment_proof_sha256": sha256(transfer._canonical(proof)).hexdigest()}
        assert transfer._verified_return_syslog(prior_fact, prior, **verify_scope)[:3] == (
            transfer._verified_return_syslog(fact, raws[fact["raw_member"]], **verify_scope)[:3])
        for field, value in (("schema", 3), ("ready_marker_sha256", "f" * 63), ("static_snapshot_sha256", None)):
            mutated = {**allocation, field: value}
            if value is None:
                del mutated[field]
            proof = {"allocation": mutated, "segment": packet["segment"], "closed": packet["closed"]}
            altered = transfer._canonical({**packet, **proof})
            with pytest.raises(ValueError, match="Syslog original segment proof invalid"):
                transfer._verified_return_syslog({**fact, "raw_sha256": sha256(altered).hexdigest(),
                    "segment_proof_sha256": sha256(transfer._canonical(proof)).hexdigest()}, altered, **verify_scope)
        altered = transfer._canonical({**packet, "facts": []})
        with pytest.raises(ValueError, match="Syslog returned Raw container invalid"):
            transfer._verified_return_syslog({**fact, "raw_sha256": sha256(altered).hexdigest()}, altered, **verify_scope)
    mapped_packet = next(fact for fact in facts if any(row["mapping_state"] == "MAPPED" for row in fact["items"]))
    mapped_row = next(row for row in mapped_packet["items"] if row["mapping_state"] == "MAPPED")
    assert mapped_row["reported_time_text"] == "2026-07-26T05:25:36+00:60"
    assert mapped_row["device_time_with_offset"] is None
    # Emulate persisted Facts from an earlier sender while retaining the sealed Raw.
    mapped_row["device_time_with_offset"] = "2026-07-26T05:25:36+01:00"
    member = mapped_packet["raw_member"]
    packet = json.loads(raws[member])
    raws[member] = transfer._canonical({**packet, "facts": mapped_packet["items"]})
    mapped_packet["raw_sha256"] = sha256(raws[member]).hexdigest()
    root=tmp_path/"host";root.mkdir()
    host=foundation.PersistentIntegerSite(root,enrollment.site_id);host.directory.mkdir()
    foundation._build_integer_site(host.directory,host.site_id,include_formal_syslog=True)
    peer=host.register_source("sender")
    generation=host.enroll_source_generation(peer)
    assert (peer,generation)==(target.source_id,target.generation_id)
    host.save_device("host-known-but-source-unknown",kind="switch",primary_address="127.0.0.2")
    res=_resource(11,"sender","switch","192.0.2.1");res["backup_address"]="127.0.0.1"
    package=tmp_path/"syslog-return.zip"
    report=transfer.export_machine_return(package,site_id=host.site_id,source_id=peer,generation_id=generation,
                         base_revision=0,revision=1,resources=[res],facts=facts,raw=raws)
    scope=frozenset({"SYSLOG"})
    with pytest.raises(PermissionError):
        transfer.import_machine_return(host,package,source_id=peer,generation_id=generation)
    finished=transfer.finish_collection_task
    from netconsole.repositories import v2_persistent_syslog_facts as repository
    publish=repository._publish_verified_syslog_facts
    def interrupt_after_complete(*args,**kwargs):
        if stage=="after_terminal": finished(*args,**kwargs)
        raise OSError("terminal interrupted")
    def interrupt_before_facts(*args,**kwargs):
        raise OSError("terminal interrupted before Facts")
    monkeypatch.setattr(transfer,"finish_collection_task",interrupt_after_complete if stage!="before_facts" else finished)
    monkeypatch.setattr(repository,"_publish_verified_syslog_facts",interrupt_before_facts if stage=="before_facts" else publish)
    with pytest.raises(OSError,match="terminal interrupted"):
        transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=scope)
    monkeypatch.setattr(transfer,"finish_collection_task",finished)
    monkeypatch.setattr(repository,"_publish_verified_syslog_facts",publish)
    checkpoint=host.directory/"raw"/"machine-transfer"/"import-pending.json"
    saved=json.loads(checkpoint.read_bytes())
    host=foundation.PersistentIntegerSite(root,enrollment.site_id)
    if stage=="before_facts":
        with pytest.raises(ValueError,match="unfinished task blocked"):
            transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=scope)
        assert json.loads(checkpoint.read_bytes())==saved
        assert (checkpoint.parent/"import-ledger.json").exists() is False
        return
    if stage=="after_facts":
        receipt=next(checkpoint.parent.glob("*.receipt")); saved_receipt=receipt.read_bytes()
        receipt.write_bytes(saved_receipt+b"x")
        with pytest.raises(ValueError,match="unfinished task blocked"):
            transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=scope)
        assert json.loads(checkpoint.read_bytes())==saved
        receipt.write_bytes(saved_receipt)
    result=transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=scope)
    assert result.task_bindings[0]==tuple(saved["inflight"][:2])
    assert not checkpoint.exists()
    assert result.imported and result.package_id==report.package_id
    mapped=dict(result.device_bindings)[11];assert mapped!=11
    view=_ReadOnlySite(host.directory,host.site_id,Event())
    for fact in facts:
        task=dict(result.task_bindings)[fact["remote_task_id"]]
        bound,raw_bytes,receipt=read_collection_raw_evidence(view,task)
        assert raw_bytes==raws[fact["raw_member"]] and bound.operation=="SYSLOG" and bound.device_id is None
        saved=json.loads(receipt)["host_mapping"]
        from contextlib import ExitStack
        from types import SimpleNamespace
        source_pin=sender.pins.reservation.enrollment
        with pin(source_pin.root) as source_root,ExitStack() as imported_pins:
            receiver_pin=SimpleNamespace(api=source_root.api,acl=source_root.acl,volume_id=source_root.volume_id,file_id="e"*32)
            verified,full,container,wrapper=transfer.read_imported_syslog_segment(view,receiver_pin,imported_pins,
                run_id=bound.session_id,session_id=bound.session_id,stream_id=bound.session_id,segment_id=1)
            assert verified==bound and container==raw_bytes and wrapper==receipt
            assert [row[-3:] for row in full]==[tuple(item) for item in saved]
        assert len(saved)==len(fact["items"])
        for original,mapping in zip(fact["items"],saved,strict=True):
            if original["mapping_state"]=="UNMAPPED":
                assert mapping==[None,None,"UNMAPPED"]
                rows,_=read_stopped_copy_unassociated_syslog_facts(view,source_ip="127.0.0.2",mapping_state="UNMAPPED",
                    received_from_ns=original["received_ns"],received_before_ns=original["received_ns"]+1,limit=10)
                assert len(rows)==1 and rows[0][-3:]==(None,None,"UNMAPPED")
            else:
                assert mapping[0]==mapped
                rows,_=read_stopped_copy_syslog_facts(view,device_id=mapped,address_id=mapping[1],
                        received_from_ns=original["received_ns"],received_before_ns=original["received_ns"]+1,limit=10)
                assert len(rows)==1 and rows[0][-1]=="MAPPED"
                assert rows[0][16:18] == ("2026-07-26T05:25:36+00:60", None)
    duplicate=transfer.import_machine_return(host,package,source_id=peer,generation_id=generation,allowed_operations=scope)
    assert not duplicate.imported and duplicate.task_bindings==result.task_bindings
    # The private product transport must choose the source from protected
    # runtime identity or the verified peer package, never renderer IDs.
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child,v2_product_runtime_admission as runtime
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    exchange=tmp_path/"approved-exchange";exchange.mkdir()
    with pin(enrollment.root) as source_root:
        destination=SimpleNamespace(canonical_root=exchange,api=source_root.api,acl=source_root.acl,
                                    volume_id=source_root.volume_id,file_id="f"*32)
    def action(owner,kind,name):
        command={"command":kind,"request_id":"4"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":name}
        out=StringIO()
        assert child._runtime_collection_transfer_command(command,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
                  launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    assert action(sender,"export-syslog-transfer","syslog.zip")=="saved"
    assert action(sender,"export-syslog-transfer","again.zip")=="unchanged"
    assert action(sender,"import-syslog-transfer","syslog.zip")=="failed"
    receiver_tmp=tmp_path/"receiver";receiver_tmp.mkdir()
    receiver_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_leaf,_control,_pin,host_protected=runtime_site_fixture(monkeypatch,receiver_tmp,receiver_fixture,writable_receipt=True)
    for module in (controls,replay,evidence): monkeypatch.setattr(module,"_protected_profile",host_protected)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    registered=recipient.register_source("sender")
    gen=recipient.enroll_source_generation(registered)
    recipient.bind_source_device(SourceDeviceKey(registered,gen,11),11)
    recipient.bind_source_device(SourceDeviceKey(registered,gen,33),33)
    with receiver.metadata_writer().open(runtime=receiver) as session:
        session.mutate(lambda site:site.save_device("host-known-unmapped",kind="switch",primary_address="127.0.0.2"))
    receiver.register_local_source(11,21)
    assert receiver.resolve_target(11,21).source_id!=registered
    assert action(receiver,"import-heartbeat-transfer","syslog.zip")=="failed"
    if stage=="after_facts":
        # Stop the receiving product on its second segment (the mapped WMESH
        # event) after real Facts persist, but before terminal result and
        # package-ledger proof. The first unmapped segment completes normally.
        receiver_terminals=0
        def interrupt_mapped_terminal(*args,**kwargs):
            nonlocal receiver_terminals
            receiver_terminals+=1
            if receiver_terminals==2:
                raise OSError("mapped transfer terminal interrupted")
            return finished(*args,**kwargs)
        monkeypatch.setattr(transfer,"finish_collection_task",interrupt_mapped_terminal)
        assert action(receiver,"import-syslog-transfer","syslog.zip")=="unconfirmed"
        assert receiver_terminals==2
        marker=recipient.directory/"raw"/"machine-transfer"/"import-pending.json"
        original_checkpoint=json.loads(marker.read_bytes())
        assert not (marker.parent/"import-ledger.json").exists()
        monkeypatch.setattr(transfer,"finish_collection_task",finished)
        receiver=runtime.ProductRuntimeAdmission(receiver._selection,receiver._receipt,"c"*32)
        mapped_received=next(row["received_ns"] for fact in facts for row in fact["items"] if row["mapping_state"]=="MAPPED")
        interrupted_scope={"site_id":str(receiver.enrollment.site_id),"requested_launch_id":receiver.launch_id,
            "device_id":"11","address_id":"22","role":"BACKUP","source_id":str(registered),"generation_id":str(gen),
            "received_from_ns":str(mapped_received),"received_before_ns":str(mapped_received+1)}
        with catalog.open_v2_persistent_catalog(receiver.enrollment,session_token=token,launch_id=receiver.launch_id,
                runtime_admission=receiver,live_static_enrollment=receiver.live_static_enrollment) as app,TestClient(app) as client:
            pending=client.get("/api/v2/integer/history-index/ap-connection-events",params=interrupted_scope,headers=headers)
            assert pending.status_code in (403,503),pending.text
            assert "items" not in pending.json()
        assert json.loads(marker.read_bytes())==original_checkpoint
        assert not (marker.parent/"import-ledger.json").exists()
    assert action(receiver,"import-syslog-transfer","syslog.zip")=="imported"
    assert action(receiver,"import-syslog-transfer","syslog.zip")=="imported"
    if stage=="after_facts":
        imported_ledger=json.loads((marker.parent/"import-ledger.json").read_bytes())
        assert list(original_checkpoint["inflight"][:2]) in imported_ledger["packages"][0]["task_bindings"]
        assert not marker.exists()
    reopened=runtime.ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    low=min(row["received_ns"] for fact in facts for row in fact["items"])
    high=max(row["received_ns"] for fact in facts for row in fact["items"])+1
    rows,more,origins=replay.read_enrolled_syslog_page(reopened,device_id=11,address_id=22,
                          received_from_ns=low,received_before_ns=high,include_origins=True)
    assert len(rows)==1 and not more and origins==("MACHINE_RETURN",) and "active link" in rows[0][15].lower()
    # Mature HTTP replay exposes distinct provenance for mapped and unknown
    # results after reopen, without inventing a host mapping for 127.0.0.2.
    with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
            runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app,TestClient(app) as client:
        window={"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
                "received_from_ns":str(low),"received_before_ns":str(high)}
        mapped_response=client.get("/api/v2/integer/history-index/syslog-facts",params=window|{"device_id":"11","address_id":"22"},headers=headers)
        assert mapped_response.status_code==200,mapped_response.text
        assert mapped_response.json()["items"][0]["origin"]=="MACHINE_RETURN"
        radio=mapped_response.json()["items"][0]["radio_event"]
        assert radio["event_type"]=="MESH_ACTIVELINK_SWITCH" and radio["peer_mac"]=="0200-0000-0002"
        assert radio["previous_peer_radio_mac"]=="0200-0000-00a1" and radio["reported_rssi"]==56
        from datetime import UTC,datetime
        import base64
        scope={"site_id":window["site_id"],"requested_launch_id":window["requested_launch_id"],"device_id":"11","address_id":"22",
               "role":"BACKUP","event_type":"WMESH_ALL","from_at":datetime.fromtimestamp(low//1_000_000/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z"),
               "before_at":datetime.fromtimestamp((high//1_000_000+1)/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z"),"format":"json"}
        event_export=client.get("/api/v2/integer/history-index/wmesh-event-export",params=scope,headers=headers)
        assert event_export.status_code==200,event_export.text
        doc=event_export.json()
        returned,=doc["items"]
        assert returned["origin"]=="MACHINE_RETURN" and returned["source_id"]==str(registered)
        assert base64.b64decode(returned["original_payload_base64"])==data
        assert returned["reported_time_text"] == "2026-07-26T05:25:36+00:60"
        assert returned["device_time_with_offset"] is None
        assert doc["summary"]["scanned_committed_rows"]==1
        ap_query=window|{"device_id":"11","address_id":"22","role":"BACKUP",
                         "source_id":str(registered),"generation_id":str(gen)}
        ap_path="/api/v2/integer/history-index/ap-connection-events"
        ap_response=client.get(ap_path,params=ap_query,headers=headers)
        assert ap_response.status_code==200,ap_response.text
        ap=ap_response.json()
        assert ap["scanned_count"]==1 and not ap["has_more"]
        observation,=ap["items"]
        assert observation["origin"]=="MACHINE_RETURN"
        assert observation["source_catalog_name"]=="sender" and observation["source_catalog_name_state"]=="CURRENT_STATIC_REGISTRATION"
        assert observation["event_kind"]=="ACTIVE_LINK_SWITCH"
        assert (str(observation["source_id"]),str(observation["generation_id"]))==(str(registered),str(gen))
        assert (observation["peer_mac"],observation["peer_radio_mac"])==("0200-0000-0002","0200-0000-00b1")
        assert (observation["previous_peer_mac"],observation["previous_peer_radio_mac"])==("0200-0000-0001","0200-0000-00a1")
        assert observation["ap_device_id"] is None and observation["ap_identity_state"]=="UNKNOWN"
        assert observation["historical_role"] is None and observation["current_catalog_role"]=="BACKUP"
        assert observation["raw_locator"].startswith("machine-transfer/")
        assert (observation["raw_sha256"],observation["segment_receipt_sha256"])==(returned["raw_sha256"],returned["segment_receipt_sha256"])
        assert observation["received_ns"]==returned["received_ns"]
        assert observation["reported_time_text"] == "2026-07-26T05:25:36+00:60"
        assert observation["device_time_with_offset"] is None
        assert sha256(data).hexdigest()==observation["raw_sha256"]
        with reopened.hold_site() as (read_site,_root,_held):
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
            binding=read_collection_history_task(read_site,int(observation["task_id"]))
            assert binding.operation=="SYSLOG" and str(binding.session_id)==str(observation["task_session_id"])
            assert binding.raw_locator==observation["raw_locator"] and binding.raw_receipt_sha256==observation["segment_receipt_sha256"]
        no_local=client.get(ap_path,params=ap_query|{"source_id":str(receiver.resolve_target(11,21).source_id)},headers=headers)
        assert no_local.status_code==200 and not no_local.json()["items"] and no_local.json()["scanned_count"]==1
        if stage == "after_terminal":
            # Canonical JSON and a matching package/task alone are insufficient:
            # the completed transfer ledger must also be a valid revision chain.
            ledger_path = recipient.directory / "raw" / "machine-transfer" / "import-ledger.json"
            original_ledger = ledger_path.read_bytes()
            drift = json.loads(original_ledger)
            assert len(drift["packages"]) == 1
            drift["packages"][0]["revision"] = 2
            ledger_path.write_bytes(transfer._canonical(drift))
            try:
                refused = client.get(ap_path, params=ap_query, headers=headers)
                assert refused.status_code in (403, 503), refused.text
                assert "items" not in refused.json()
            finally:
                ledger_path.write_bytes(original_ledger)
            assert client.get(ap_path, params=ap_query, headers=headers).json() == ap

        path="/api/v2/integer/history-index/syslog-unassociated-facts"
        query=window|{"source_ip":"127.0.0.2","mapping_state":"UNMAPPED"}
        assert client.get(path,params=query).status_code==401
        unknown=client.get(path,params=query,headers=headers)
        assert unknown.status_code==200,unknown.text
        assert len(unknown.json()["items"])==1
        unknown_row=unknown.json()["items"][0]
        assert unknown_row["origin"]=="MACHINE_RETURN" and unknown_row["device_id"] is None and unknown_row["address_id"] is None
        raw_evidence = unknown_row["raw_evidence"]
        raw_query = query | {f"raw_{key}": str(unknown_row[key]) for key in (
            "session_id", "sequence", "run_id", "segment_id", "received_ns", "origin",
        )} | {"raw_stream_id": str(unknown_row["raw_stream_id"]), "raw_sha256": raw_evidence["sha256"],
              "segment_receipt_sha256": raw_evidence["segment_receipt_sha256"]}
        raw_path = "/api/v2/integer/history-index/syslog-facts"
        original = client.get(raw_path, params=raw_query, headers=headers)
        assert original.status_code == 200 and original.content == unknown_payload
        assert original.headers["x-netconsole-raw-receipt-sha256"] == raw_evidence["segment_receipt_sha256"]
        assert client.get(raw_path, params=raw_query | {"raw_origin": "NATIVE_CAPTURE"}, headers=headers).status_code == 403
    from datetime import UTC,datetime,timedelta
    from netconsole.backend import v2_unattended_history_export as export
    epoch=datetime(1970,1,1,tzinfo=UTC)
    with export.build_enrolled_unattended_history_export(reopened,operation="SYSLOG",
             from_at=(epoch+timedelta(milliseconds=low//1_000_000)).isoformat(timespec="milliseconds"),
             before_at=(epoch+timedelta(milliseconds=high//1_000_000+1)).isoformat(timespec="milliseconds"),
             device_id=None,address_id=None) as exported:
        document=json.load(exported)
    assert document["summary"]=={"items":len(facts),"facts":2,"complete_committed_range":True}
    assert {fact["mapping_state"] for item in document["items"] for fact in item["facts"]}=={"MAPPED","UNMAPPED"}
    assert all(item["origin"]=="MACHINE_RETURN" and item["raw"]["encoding"]=="MACHINE_RETURN_CONTAINER" for item in document["items"])
    if stage=="after_terminal":
        # Real mixed native and returned AP events: append one new local
        # socket frame at the exact same receive-clock value as the returned
        # event. Neither source can replace the other at a timestamp tie.
        for module in (raw,history,segment):
            monkeypatch.setattr(module,"pin_persistent_windows_root",_pin)
        from netconsole.services.local_network_services import syslog_tcp_transport
        tied_ns=int(observation["received_ns"])
        monkeypatch.setattr(syslog_tcp_transport,"time_ns",lambda:tied_ns)
        local=runtime.ProductRuntimeAdmission(receiver._selection,receiver._receipt,"e"*32)
        local_source=local.resolve_target(11,21)
        assert local_source.source_id!=registered
        local_scope={"site_id":str(local.enrollment.site_id),"launch_id":local.launch_id}
        local_config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
        local_payload=(Path(__file__).parent/"fixtures"/"ground_unattended"/"h3c_mr_syslog_3cd.txt").read_bytes().splitlines()[1]
        with catalog.open_v2_persistent_catalog(local.enrollment,session_token=token,launch_id=local.launch_id,
                runtime_admission=local,live_static_enrollment=local.live_static_enrollment) as app,TestClient(app) as client:
            saved=client.get(url+"/config",params=local_scope,headers=headers).json()["saved_listener"]
            configured=client.put(url+"/config",params=local_scope,headers=headers,json={**local_config.as_settings(),"expected_revision":saved["revision"]})
            assert configured.status_code==200,configured.text
            assert client.post(url+"/reopen",params=local_scope,headers=headers).status_code==200
            with socket.create_connection(("127.0.0.1",local_config.port),timeout=2) as native_socket:
                native_socket.sendall(str(len(local_payload)).encode()+b" "+local_payload)
            _wait(lambda: len(next(row for row in client.get("/api/v2/integer/unattended/tasks",params=local_scope,headers=headers).json()["other_runs"] if row["owner"]=="syslog")["tasks"])==1)
            stopped=client.post(url+"/stop",params=local_scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["state"]=="STOPPED" and local.collector_guard_drained
        cold=runtime.ProductRuntimeAdmission(local._selection,local._receipt,"f"*32)
        from contextlib import contextmanager
        @contextmanager
        def cold_live_static(candidate, *, hold_files=True):
            assert candidate == cold.live_static_enrollment and not hold_files
            closed = Event()
            try:
                yield _ReadOnlySite(recipient.directory, cold.enrollment.site_id, closed, ("static",))
            finally:
                closed.set()
        monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", cold_live_static)
        with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
                runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
            mixed_query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,
                "device_id":"11","address_id":"22","role":"BACKUP","received_from_ns":str(tied_ns),
                "received_before_ns":str(tied_ns+1),"scan_limit":1}
            first=client.get(ap_path,params=mixed_query,headers=headers)
            assert first.status_code==200,first.text
            assert first.json()["has_more"] and first.json()["scanned_count"]==1
            cursor={f"after_{key}":str(value) for key,value in first.json()["next_cursor"].items()}
            second=client.get(ap_path,params=mixed_query|cursor,headers=headers)
            assert second.status_code==200,second.text
            assert not second.json()["has_more"] and second.json()["scanned_count"]==1
            combined=first.json()["items"]+second.json()["items"]
            assert len(combined)==2
            assert {item["received_ns"] for item in combined}=={str(tied_ns)}
            assert len({(item["task_id"],item["task_session_id"]) for item in combined})==2
            assert len({(item["raw_session_id"],item["raw_stream_id"],item["sequence"]) for item in combined})==2
            by_origin={item["origin"]:item for item in combined}
            assert set(by_origin)=={"NATIVE_CAPTURE","MACHINE_RETURN"}
            assert by_origin["MACHINE_RETURN"]==observation
            native=by_origin["NATIVE_CAPTURE"]
            assert native["event_kind"]=="LINK_UP" and sha256(local_payload).hexdigest()==native["raw_sha256"]
            assert (str(native["source_id"]),str(native["generation_id"]))==(str(local_source.source_id),str(local_source.generation_id))
            with cold.hold_site() as (read_site,_root,_held),cold.hold_local_source(read_site) as local_identity:
                assert native["source_catalog_name"]==local_identity.name
                assert native["source_catalog_name_state"]=="CURRENT_STATIC_REGISTRATION"
                from netconsole.repositories.v2_persistent_collector_source import read_registered_source_names
                labels=read_registered_source_names(read_site,((registered,gen),(registered,gen+1),
                    (local_source.source_id,local_source.generation_id)))
                assert labels=={(registered,gen):"sender",(local_source.source_id,local_source.generation_id):local_identity.name}
            assert all(item["ap_identity_state"]=="UNKNOWN" and item["ap_device_id"] is None for item in combined)
            for expected in combined:
                selected=mixed_query|{"source_id":str(expected["source_id"]),"generation_id":str(expected["generation_id"])}
                page=client.get(ap_path,params=selected,headers=headers)
                assert page.status_code==200,page.text
                next_cursor={f"after_{key}":str(value) for key,value in page.json()["next_cursor"].items()}
                continued=client.get(ap_path,params=selected|next_cursor,headers=headers)
                assert continued.status_code==200,continued.text
                assert page.json()["items"]+continued.json()["items"]==[expected]
                assert page.json()["has_more"] and not continued.json()["has_more"]
                assert sorted([len(page.json()["items"]),len(continued.json()["items"])])==[0,1]


def test_syslog_duplicate_import_recovers_missing_facts(monkeypatch, tmp_path, enrolled):
    from threading import Event
    import socket
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import (
        v2_machine_transfer as transfer,
        v2_persistent_raw_pair as pair,
        v2_persistent_syslog_history as history,
        v2_persistent_syslog_raw_run as raw,
        v2_persistent_syslog_segment as segment,
    )
    from netconsole.application.rail_transit.v2_integer_syslog_desktop import SyslogListenerConfig
    from netconsole.backend import (
        v2_persistent_catalog as catalog,
        v2_product_runtime_syslog_history as replay,
        v2_product_syslog_evidence as evidence,
    )
    from netconsole.repositories import v2_persistent_syslog_facts as facts_repository
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task
    from netconsole.storage import v2_catalog_operator_receipt as controls
    from test_v2_product_runtime_syslog import _port, _wait, runtime_site_fixture

    sender, _leaf, _control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(
        segment,
        "_publish_approved_empty_pair",
        lambda *args, **kwargs: pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)),
    )
    for module in (evidence, replay, controls):
        monkeypatch.setattr(module, "_protected_profile", protected)

    sender.register_local_source(11, 22)
    target = sender.resolve_target(11, 22)
    enrollment = sender.enrollment
    token = "a" * 32
    params = {"site_id": str(enrollment.site_id), "launch_id": sender.launch_id}
    headers = {"x-netconsole-session": token}
    url = "/api/v2/integer/syslog"
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    with catalog.open_v2_persistent_catalog(
        enrollment,
        session_token=token,
        launch_id=sender.launch_id,
        runtime_admission=sender,
        live_static_enrollment=sender.live_static_enrollment,
    ) as app, TestClient(app) as client:
        saved = client.get(url + "/config", params=params, headers=headers).json()["saved_listener"]
        assert client.put(
            url + "/config", params=params, headers=headers,
            json={**config.as_settings(), "expected_revision": saved["revision"]},
        ).status_code == 200
        assert client.post(url + "/reopen", params=params, headers=headers).status_code == 200
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"<34>Dec 22 12:00:00 host unknown", ("127.0.0.1", config.port))
        _wait(
            lambda: len(next(
                row for row in client.get(
                    "/api/v2/integer/unattended/tasks", params=params, headers=headers,
                ).json()["other_runs"] if row["owner"] == "syslog"
            )["tasks"]) == 1
        )
        assert client.post(url + "/stop", params=params, headers=headers).status_code == 200

    with sender.hold_site(exclusive=True) as (site, root, _held):
        captured, raw_payloads, _ids = transfer.capture_machine_return_syslog(
            sender,
            site,
            root,
            source_id=target.source_id,
            generation_id=target.generation_id,
            exported_task_ids=[],
            runtime_run_evidence=replay._runtime_run_evidence,
            read_segment=replay.read_enrolled_syslog_segment,
        )
    assert len(captured) == len(raw_payloads) == 1

    root = tmp_path / "host"
    root.mkdir()
    host = foundation.PersistentIntegerSite(root, enrollment.site_id)
    host.directory.mkdir()
    foundation._build_integer_site(host.directory, host.site_id, include_formal_syslog=True)
    peer = host.register_source("sender")
    generation = host.enroll_source_generation(peer)
    host.save_device("host-known-but-source-unknown", kind="switch", primary_address="127.0.0.2")
    resource = _resource(11, "sender", "switch", "192.0.2.1")
    resource["backup_address"] = "127.0.0.1"
    package = tmp_path / "syslog-return-missing-facts.zip"
    export_machine_return(
        package,
        site_id=host.site_id,
        source_id=peer,
        generation_id=generation,
        base_revision=0,
        revision=1,
        resources=[resource],
        facts=captured,
        raw=raw_payloads,
    )
    scope = frozenset({"SYSLOG"})
    imported = transfer.import_machine_return(
        host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
    )
    assert imported.imported

    view = _ReadOnlySite(host.directory, host.site_id, Event())
    task_id = dict(imported.task_bindings)[captured[0]["remote_task_id"]]
    task_before = read_collection_task(view, task_id)
    bound, payload, receipt = read_collection_raw_evidence(view, task_id)
    with closing(host._open("history", writable=True)) as db:
        expected = tuple(db.execute(
            "SELECT * FROM syslog_facts WHERE session_id=? ORDER BY sequence", (bound.session_id,),
        ).fetchall())
        assert expected
        db.execute("DELETE FROM syslog_facts WHERE session_id=?", (bound.session_id,))
        db.commit()
    base = tuple(row[:-3] for row in expected)
    assert facts_repository._read_verified_syslog_facts(view, base, required=False) == ()

    duplicate = transfer.import_machine_return(
        host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
    )
    assert not duplicate.imported
    assert facts_repository._read_verified_syslog_facts(view, base) == expected
    assert read_collection_task(view, task_id) == task_before
    assert read_collection_raw_evidence(view, task_id)[1:] == (payload, receipt)

    with closing(host._open("history", writable=True)) as db:
        db.execute(
            "UPDATE syslog_facts SET message=message || ' conflict' WHERE session_id=? AND sequence=1",
            (bound.session_id,),
        )
        db.commit()
    with pytest.raises(ValueError, match="Syslog.*differs"):
        transfer.import_machine_return(
            host, package, source_id=peer, generation_id=generation, allowed_operations=scope,
        )


def test_confirmed_archive_metadata_versioned_actual_export_and_host_conflict_preflight(isolated):
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from types import SimpleNamespace
    from io import StringIO
    for name in ("sender","host","exchange"):
        (isolated/name).mkdir()
    sender=foundation.initialize_integer_site(isolated/"sender",510)
    host=foundation.initialize_integer_site(isolated/"host",510)
    source=host.register_source("site-source")
    generation=host.enroll_source_generation(source)
    host.register_device("host existing",kind="other")
    remote=sender.save_device("remote-device",kind="switch",primary_address="192.0.2.50")
    meta={"vendor":"Vendor","model":"Model","serial":"SN-1","source":"USER_CONFIRMED","updated_at_ns":100}
    with closing(sender._open("static",writable=True)) as db,db:
        db.execute(foundation._DEVICE_METADATA_DDL)
        db.execute("INSERT INTO device_metadata VALUES(?,?,?,?,?,?)",(remote,*meta.values()))
    destination=SimpleNamespace(canonical_root=isolated/"exchange")
    launch="a"*32; result=StringIO()
    assert child._machine_export_command({"command":"export-machine-transfer","request_id":"b"*32,"site_id":510,"launch_id":launch,"filename":"return.zip"},
        destination=destination,site=sender,site_id=510,launch_id=launch,source_id=source,generation_id=generation,output=result)
    package=destination.canonical_root/"return.zip"
    assert package.exists(),result.getvalue()
    _,manifest,resources,_,_=transfer._read_package(package)
    assert manifest["schema"]==2 and resources[0]["device_metadata"]==meta
    before=(host.directory/"static.sqlite3").read_bytes()
    with pytest.raises(ValueError,match="not enabled"):
        import_machine_return(host,package,source_id=source,generation_id=generation)
    assert (host.directory/"static.sqlite3").read_bytes()==before
    with closing(host._open("static",writable=True)) as db,db:
        db.execute(foundation._DEVICE_METADATA_DDL)
    report=import_machine_return(host,package,source_id=source,generation_id=generation)
    mapped=dict(report.device_bindings)[remote]
    assert mapped!=remote
    with closing(host._open("static")) as db:
        assert transfer._archive_metadata_record(db,mapped)==meta
    assert not import_machine_return(host,package,source_id=source,generation_id=generation).imported
    # Even a syntactically valid schema-1 delta cannot use a stale resource base.
    stale=destination.canonical_root/"stale.zip"
    stale_resource=_resource(remote,"renamed","switch","192.0.2.50")
    export_machine_return(stale,site_id=510,source_id=source,generation_id=generation,base_revision=1,revision=2,
                          resources=[stale_resource],facts=[],raw={})
    before=(host.directory/"static.sqlite3").read_bytes()
    ledger=transfer._ledger_path(host)
    ledger_before=ledger.read_bytes()
    with pytest.raises(ValueError,match="resource revision"):
        import_machine_return(host,stale,source_id=source,generation_id=generation)
    assert (host.directory/"static.sqlite3").read_bytes()==before
    assert ledger.read_bytes()==ledger_before
    assert not ledger.with_name("import-pending.json").exists()
    # Older legal schema-1 source changes never implicitly erase archive fields.
    legacy=destination.canonical_root/"legacy.zip"
    export_machine_return(legacy,site_id=510,source_id=source,generation_id=generation,base_revision=1,revision=2,
                          resources=[{**stale_resource,"expected_revision":1}],facts=[],raw={})
    assert transfer._read_package(legacy)[1]["schema"]==1
    import_machine_return(host,legacy,source_id=source,generation_id=generation)
    conflict=destination.canonical_root/"conflict.zip"
    export_machine_return(conflict,site_id=510,source_id=source,generation_id=generation,base_revision=2,revision=3,
                          resources=[_resource(77,"must not write","other","192.0.2.77"),
                                     {**_resource(remote,"conflict","switch","192.0.2.50"), "expected_revision":2,
                                      "device_metadata":{**meta,"model":"different","updated_at_ns":999}}],facts=[],raw={})
    before=(host.directory/"static.sqlite3").read_bytes()
    with pytest.raises(ValueError,match="conflicting independently"):
        import_machine_return(host,conflict,source_id=source,generation_id=generation)
    assert (host.directory/"static.sqlite3").read_bytes()==before
    with closing(host._open("static")) as db:
        assert transfer._archive_metadata_record(db,mapped)==meta
    with pytest.raises(ValueError,match="user confirmed"):
        transfer._normalize_resource({**_resource(remote,"bad","switch","192.0.2.50"),
            "device_metadata":{**meta,"source":"GUESSED"}})


def test_machine_export_promotes_legacy_checkpoint_for_confirmed_metadata(isolated):
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from types import SimpleNamespace
    from io import StringIO

    (isolated / "sender").mkdir()
    (isolated / "exchange").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 513)
    source = sender.register_source("site-source")
    generation = sender.enroll_source_generation(source)
    device = sender.save_device("confirmed-switch", kind="switch", primary_address="192.0.2.53")
    metadata = {
        "vendor": "Vendor", "model": "Model", "serial": "SN-53",
        "source": "USER_CONFIRMED", "updated_at_ns": 153,
    }
    with closing(sender._open("static", writable=True)) as db, db:
        db.execute(foundation._DEVICE_METADATA_DDL)
        db.execute("INSERT INTO device_metadata VALUES(?,?,?,?,?,?)", (device, *metadata.values()))

    destination = SimpleNamespace(canonical_root=isolated / "exchange")
    state_path = destination.canonical_root / "machine-transfer-export-state.json"
    state_path.write_bytes(json.dumps({
        "schema": 1, "source_id": source, "generation_id": generation,
        "revision": 0, "resources": [],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    output = StringIO()
    child._machine_export_command(
        {"command": "export-machine-transfer", "request_id": "b" * 32,
         "site_id": 513, "launch_id": "a" * 32, "filename": "return.zip"},
        destination=destination, site=sender, site_id=513, launch_id="a" * 32,
        source_id=source, generation_id=generation, output=output,
    )

    assert json.loads(output.getvalue())["status"] == "saved"
    assert json.loads(state_path.read_bytes())["schema"] == 2
    package = destination.canonical_root / "return.zip"
    assert transfer._read_package(package)[1]["schema"] == 2


def test_archive_metadata_import_interruption_preserves_exact_source_and_refuses_changed_checkpoint(isolated,monkeypatch):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    (isolated/"host").mkdir()
    host=foundation.initialize_integer_site(isolated/"host",511)
    source=host.register_source("site-source"); generation=host.enroll_source_generation(source)
    with closing(host._open("static",writable=True)) as db,db:
        db.execute(foundation._DEVICE_METADATA_DDL)
    metadata={"vendor":"Vendor","model":None,"serial":None,"source":"USER_CONFIRMED","updated_at_ns":121}
    package=isolated/"exchange"/"metadata.zip"
    export_machine_return(package,site_id=511,source_id=source,generation_id=generation,base_revision=0,revision=1,
                          resources=[{**_resource(99,"remote","switch","192.0.2.99"),"device_metadata":metadata}],facts=[],raw={})
    original=transfer._write_ledger
    monkeypatch.setattr(transfer,"_write_ledger",lambda *a: (_ for _ in ()).throw(OSError("interrupted ledger")))
    with pytest.raises(OSError,match="interrupted ledger"):
        import_machine_return(host,package,source_id=source,generation_id=generation)
    pending=host.directory/"raw"/"machine-transfer"/"import-pending.json"
    mapped=json.loads(pending.read_bytes())["bindings"][0][1]
    with closing(host._open("static")) as db:
        assert transfer._archive_metadata_record(db,mapped)==metadata
    monkeypatch.setattr(transfer,"_write_ledger",original)
    monkeypatch.setattr(transfer,"_resource_bindings",lambda *a:pytest.fail("replayed existing identity"))
    with closing(host._open("static",writable=True)) as db,db:
        db.execute("UPDATE device_metadata SET model='host edit' WHERE device_id=?",(mapped,))
    prior=pending.read_bytes()
    with pytest.raises(ValueError,match="conflicting independently"):
        import_machine_return(host,package,source_id=source,generation_id=generation)
    assert pending.read_bytes()==prior
    with closing(host._open("static",writable=True)) as db,db:
        db.execute("UPDATE device_metadata SET model=NULL WHERE device_id=?",(mapped,))
    result=import_machine_return(host,package,source_id=source,generation_id=generation)
    assert dict(result.device_bindings)=={99:mapped} and not pending.exists()


def test_retired_archive_metadata_export_refusal_is_explicit_and_has_no_checkpoint(isolated):
    from netconsole.backend import v2_persistent_catalog_child as child
    from types import SimpleNamespace
    from io import StringIO
    for name in ("sender","exchange"):
        (isolated/name).mkdir()
    sender=foundation.initialize_integer_site(isolated/"sender",512)
    source=sender.register_source("test");generation=sender.enroll_source_generation(source)
    device=sender.save_device("retired",kind="switch",primary_address="192.0.2.90")
    with closing(sender._open("static",writable=True)) as db,db:
        db.execute(foundation._DEVICE_METADATA_DDL)
        db.execute("INSERT INTO device_metadata VALUES(?, 'vendor', NULL,NULL,'USER_CONFIRMED',123)",(device,))
    sender.retire_device(device)
    destination=SimpleNamespace(canonical_root=isolated/"exchange")
    result=StringIO()
    assert child._machine_export_command({"command":"export-machine-transfer","request_id":"b"*32,"site_id":512,"launch_id":"a"*32,"filename":"return.zip"},
        destination=destination,site=sender,site_id=512,launch_id="a"*32,source_id=source,generation_id=generation,output=result)
    assert json.loads(result.getvalue())["status"]=="unsupported_static_extension"
    assert not list(destination.canonical_root.iterdir())


from test_v2_persistent_mr_mesh_link import native_mr


@pytest.mark.parametrize("stage", ["after_terminal", "before_raw", "after_facts"])
def test_mr_mesh_return_verifies_original_command_and_host_positive_observations(tmp_path,monkeypatch,native_mr,stage):
    from contextlib import ExitStack
    from threading import Event
    from netconsole.application.rail_transit import v2_machine_transfer as transfer,v2_persistent_mr_mesh_link as mesh
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task
    from netconsole.repositories.v2_persistent_mr_mesh_link import read_mr_mesh_observations
    sender,slot,raw,receipt,_events,confirmed=native_mr
    projection=confirmed()
    assert mesh.project_mr_mesh(projection)==2
    source=slot.target.source.source_id;generation=slot.target.source.generation_id
    sender_view=_ReadOnlySite(sender.directory,sender.site_id,Event())
    terminal = read_collection_task(sender_view, slot.task_id)
    assert (terminal.session_id, terminal.operation, terminal.state, terminal.outcome, terminal.fact_count,
            terminal.raw_receipt_sha256) == (
        slot.session_id, "MR_MESH_LINK", "COMPLETED", "OBSERVED", 2, sha256(receipt.read_bytes()).hexdigest(),
    )
    operation=frozenset({"MR_MESH_LINK"})
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        def native_read(item):
            with ExitStack() as held:
                data,data_id=_pin_raw_object(root,raw,held);index,index_id=_pin_raw_object(root,receipt,held)
                assert (data_id,index_id)==(item.raw_file_id,item.receipt_file_id)
                return root.api.read_snapshot(data,root.api.snapshot_length(data,transfer.MAX_RAW_BYTES)),root.api.read_snapshot(index,root.api.snapshot_length(index,4096))
        facts,raws,selected=transfer.capture_machine_return_facts(sender_view,source_id=source,generation_id=generation,
            exported_task_ids=[],read_raw_pair=native_read,operations=operation)
    assert len(facts)==1 and len(facts[0]["items"])==2 and selected=={slot.task_id}
    assert facts[0]["items"][0]["reported_rssi"]==51 and facts[0]["role"]=="BACKUP"
    host_root=tmp_path/"mr-host";host_root.mkdir()
    host=foundation.PersistentIntegerSite(host_root,sender.site_id);host.directory.mkdir()
    foundation._build_integer_site(host.directory,host.site_id,include_formal_mr_mesh=True)
    assert host.register_source("sender")==source
    assert host.enroll_source_generation(source)==generation
    host.save_device("other device",kind="switch")
    resource=_resource(slot.target.device_id,"returned MR","mr",None);resource["backup_address"]=slot.address
    # Model a delayed terminal acknowledgement; history must still use original receipt time.
    facts[0]={**facts[0],"terminal_at_ns":facts[0]["observed_at_ns"]+1_000_000_000}
    package=tmp_path/"mr-return.zip"
    report=transfer.export_machine_return(package,site_id=sender.site_id,source_id=source,generation_id=generation,
        base_revision=0,revision=1,resources=[resource],facts=facts,raw=raws)
    with pytest.raises(PermissionError):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation)
    finish=transfer.finish_collection_task
    write=transfer._write_raw
    def interrupt(*args,**kwargs):
        if stage=="after_terminal": finish(*args,**kwargs)
        raise OSError("MR terminal interruption")
    def interrupt_raw(*args,**kwargs):
        raise OSError("MR terminal interruption before Raw")
    monkeypatch.setattr(transfer,"finish_collection_task",interrupt if stage!="before_raw" else finish)
    monkeypatch.setattr(transfer,"_write_raw",interrupt_raw if stage=="before_raw" else write)
    with pytest.raises(OSError,match="terminal interruption"):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    monkeypatch.setattr(transfer,"finish_collection_task",finish)
    monkeypatch.setattr(transfer,"_write_raw",write)
    pending_path=host.directory/"raw"/"machine-transfer"/"import-pending.json"
    pending=json.loads(pending_path.read_bytes())
    host=foundation.PersistentIntegerSite(host_root,sender.site_id)
    if stage=="after_facts":
        returned=next(pending_path.parent.glob("*.raw")); saved=returned.read_bytes()
        returned.write_bytes(saved+b"x")
        with pytest.raises(ValueError,match="unfinished task blocked"):
            transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
        assert json.loads(pending_path.read_bytes())==pending
        returned.write_bytes(saved)
    result=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert result.task_bindings==((pending["inflight"][0],pending["inflight"][1]),)
    assert not pending_path.exists()
    assert result.imported and result.package_id==report.package_id
    mapped=dict(result.device_bindings)[slot.target.device_id];assert mapped!=slot.target.device_id
    view=_ReadOnlySite(host.directory,host.site_id,Event())
    bound,payload,body=read_collection_raw_evidence(view,result.task_bindings[0][1])
    assert payload==raw.read_bytes() and json.loads(body)["source_receipt"]==receipt.read_text()
    expected=transfer._mr_mesh_host_rows(view,facts[0],payload,session=bound.session_id,target=mapped,address_id=bound.address_id,
                            source_id=source,generation_id=generation,receipt_sha=bound.raw_receipt_sha256)
    actual=read_mr_mesh_observations(view,expected)
    assert len(actual)==2 and [row[13] for row in actual]==[51,30]
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root, ExitStack() as held:
        assert transfer.verify_imported_mr_mesh_evidence(view,root,held,bound)==(payload,body)
    returned=host.directory/"raw"/bound.raw_locator
    returned.write_bytes(payload+b"changed")
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root, ExitStack() as held:
        with pytest.raises(ValueError,match="wrapper differs"):
            transfer.verify_imported_mr_mesh_evidence(view,root,held,bound)
    returned.write_bytes(payload)
    repeat=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert not repeat.imported and repeat.task_bindings==result.task_bindings
    # A completed package must remain idempotently recoverable when its Raw
    # payload disappears but the committed History/Tasks binding remains.
    returned_raw = host.directory / "raw" / bound.raw_locator
    returned_raw.unlink()
    recovered = transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert not recovered.imported and recovered.task_bindings==result.task_bindings
    assert returned_raw.read_bytes() == payload
    bad=[{**facts[0],"items":[{**facts[0]["items"][0],"reported_rssi":999},facts[0]["items"][1]]}]
    with pytest.raises(ValueError,match="Facts differ"):
        transfer.export_machine_return(tmp_path/"invalid-mr.zip",site_id=sender.site_id,source_id=source,generation_id=generation,
                                      base_revision=1,revision=2,resources=[],facts=bad,raw=raws)
    # Reopen a separately enrolled recipient and read the actual authenticated
    # mature History route, not the generic unprotected fixture reader.
    from fastapi.testclient import TestClient
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from netconsole.backend import v2_persistent_catalog as catalog
    receiver_tmp=tmp_path/"mr-runtime-receiver";receiver_tmp.mkdir()
    receiver_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    runtime,_leaf,_control,_pin,_protected=runtime_site_fixture(monkeypatch,receiver_tmp,receiver_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(runtime.enrollment.root,runtime.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    with runtime.metadata_writer().open(runtime=runtime) as session:
        imported=transfer.import_machine_return(session.site,package,source_id=source,generation_id=generation,allowed_operations=operation,
            static_stage=lambda fn: session.mutate(fn,managed_transfer=True))
    view=_ReadOnlySite(recipient.directory,recipient.site_id,Event())
    bound,_,recipient_receipt=read_collection_raw_evidence(view,imported.task_bindings[0][1])
    token="a"*32
    with catalog.open_v2_persistent_catalog(runtime.enrollment,session_token=token,launch_id=runtime.launch_id,
            runtime_admission=runtime,live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        url="/api/v2/integer/history-index/mr-mesh-return"
        params={"site_id":str(runtime.enrollment.site_id),"requested_launch_id":runtime.launch_id,
                "device_id":str(bound.device_id),"address_id":str(bound.address_id)}
        headers={"x-netconsole-session":token}
        assert client.get(url,params=params|{"after_observed_at_ns":str(bound.observed_at_ns-1),"before_observed_at_ns":str(bound.observed_at_ns+1)}).status_code==401
        unscoped=client.get(url,params=params|{"after_observed_at_ns":str(bound.observed_at_ns-1),"before_observed_at_ns":str(bound.observed_at_ns+1)},headers=headers)
        assert unscoped.status_code==400
        result=client.get(url,params=params|{"role":"BACKUP","after_observed_at_ns":str(bound.observed_at_ns-1),"before_observed_at_ns":str(bound.observed_at_ns+1)},headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["evidence"]=="MACHINE_RETURN_RECONCILED"
        assert result.json()["role"]=="BACKUP"
        assert len(result.json()["items"])==1 and result.json()["items"][0]["task_id"]==str(bound.task_id)
        primary=client.get(url,params=params|{"role":"PRIMARY","after_observed_at_ns":str(bound.observed_at_ns-1),"before_observed_at_ns":str(bound.observed_at_ns+1)},headers=headers)
        assert primary.status_code==200,primary.text
        assert primary.json()["role"]=="PRIMARY" and primary.json()["items"]==[]
        received=facts[0]["observed_at_ns"]
        selection=params|{"role":"BACKUP","from_ns":str(received-1),"before_ns":str(received+1)}
        observed=client.get(url+"/observations",params=selection,headers=headers)
        assert observed.status_code==200,observed.text
        command,=observed.json()["items"]
        assert command["received_ns"]==str(received) and command["terminal_at_ns"]==str(bound.observed_at_ns)
        assert int(command["terminal_at_ns"])>received
        assert command["observation_semantics"]=="OBSERVATION_ONLY" and command["origin"]=="MACHINE_RETURN"
        assert (str(command["site_id"]),str(command["device_id"]),str(command["address_id"]),command["historical_role"])==(params["site_id"],params["device_id"],params["address_id"],"BACKUP")
        assert command["raw_sha256"]==sha256(payload).hexdigest()
        assert command["original_receipt_sha256"]==sha256(receipt.read_bytes()).hexdigest()
        assert command["raw_receipt_sha256"]!=command["original_receipt_sha256"]
        assert command["raw_locator"].startswith("machine-transfer/")
        assert "event_kind" not in command and "event_at_ns" not in command

        assert command["observations"][0]["rssi"]==51
        assert [row["raw_line_number"] for row in command["observations"]]==[3,4]
        for row in command["observations"]:
            assert row["interface"].encode() in payload.splitlines()[row["raw_line_number"]-1]
        assert observed.json()["evidence"]=="MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED"
        from datetime import UTC,datetime
        import base64
        def boundary(value):return datetime.fromtimestamp(value/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z")
        export_scope=params|{"role":"BACKUP","origin":"MACHINE_RETURN","operation":"MR_MESH_LINK",
                            "from_at":boundary(received//1_000_000),"before_at":boundary(received//1_000_000+1),"format":"json"}
        exported=client.get("/api/v2/integer/history-index/mesh-observation-export",params=export_scope,headers=headers)
        assert exported.status_code==200,exported.text
        exported_command,=exported.json()["items"]
        assert exported_command["origin"]=="MACHINE_RETURN" and exported_command["received_ns"]==str(received)
        assert exported_command["operation"]=="MR_MESH_LINK" and exported_command["fact_count"]==len(command["observations"])
        assert exported_command["task_id"]==command["task_id"] and exported_command["session_id"]==command["session_id"]
        assert int(exported_command["terminal_at_ns"])>received
        assert base64.b64decode(exported_command["raw_payload_base64"])==payload
        assert base64.b64decode(exported_command["raw_receipt_base64"])==recipient_receipt
        assert exported_command["raw_receipt_sha256"]==sha256(recipient_receipt).hexdigest()
        assert base64.b64decode(exported_command["original_receipt_base64"])==receipt.read_bytes()
        assert exported_command["observations"]==command["observations"]
        assert exported.json()["summary"]["commands"]==1

        assert client.get(url+"/observations",params=selection|{"role":"PRIMARY"},headers=headers).status_code==403
        result=client.get(f"{url}/{bound.task_id}/raw",params=params,headers=headers)
        assert result.status_code==200,result.text
        assert result.content==payload and result.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
        if stage=="after_terminal":
            ledger_path=recipient.directory/"raw"/"machine-transfer"/"import-ledger.json"
            original_ledger=ledger_path.read_bytes()
            drift=json.loads(original_ledger)
            assert len(drift["packages"])==1
            drift["packages"][0]["revision"]=2
            ledger_path.write_bytes(transfer._canonical(drift))
            try:
                invalid=client.get(url+"/observations",params=selection,headers=headers)
                assert invalid.status_code in (403,503),invalid.text
                assert "items" not in invalid.json()
                invalid_raw=client.get(f"{url}/{bound.task_id}/raw",params=params,headers=headers)
                assert invalid_raw.status_code in (403,503)
                invalid_export=client.get("/api/v2/integer/history-index/mesh-observation-export",params=export_scope,headers=headers)
                assert invalid_export.status_code==409,invalid_export.text
                assert invalid_export.json()=={"detail":"Mesh-Link export limit or evidence mismatch; no partial file"}
            finally:
                ledger_path.write_bytes(original_ledger)
            assert client.get(url+"/observations",params=selection,headers=headers).json()==observed.json()



from test_v2_persistent_ac_mesh_link import native_ac, _capture


@pytest.mark.parametrize("stage", ["after_terminal", "before_raw", "after_facts", "after_receipt"])
def test_ac_mesh_return_verifies_original_command_and_host_positive_observations(tmp_path,monkeypatch,native_ac,stage):
    from contextlib import ExitStack
    from threading import Event
    from netconsole.application.rail_transit import v2_machine_transfer as transfer,v2_persistent_ac_mesh_link as mesh
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_ac_mesh_link import read_ac_mesh_observations
    sender,slot,raw,receipt,_events,host_session=native_ac
    projection=_capture(slot,host_session)
    assert mesh.publish_ac_mesh(projection,stop=Event())==1
    source=slot.target.source.source_id;generation=slot.target.source.generation_id
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task,transition_collection_task
    sender_view=_ReadOnlySite(sender.directory,sender.site_id,Event())
    admission=bind_existing_collection_task(sender_view,task_id=slot.task_id,session_id=slot.session_id,operation="AC_MESH_LINK",
                  source_id=source,generation_id=generation,device_id=slot.target.ac_id,address_id=slot.target.address_id,role=slot.target.role)
    transition_collection_task(sender_view,admission,expected="DISPATCH_CLAIMED",state="COMPLETED")
    operation=frozenset({"AC_MESH_LINK"})
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        def native_read(item):
            with ExitStack() as held:
                data,data_id=_pin_raw_object(root,raw,held);index,index_id=_pin_raw_object(root,receipt,held)
                assert (data_id,index_id)==(item.raw_file_id,item.receipt_file_id)
                return root.api.read_snapshot(data,root.api.snapshot_length(data,transfer.MAX_RAW_BYTES)),root.api.read_snapshot(index,root.api.snapshot_length(index,4096))
        facts,raws,selected=transfer.capture_machine_return_facts(sender_view,source_id=source,generation_id=generation,
            exported_task_ids=[],read_raw_pair=native_read,operations=operation)
    assert len(facts)==1 and len(facts[0]["items"])==1 and selected=={slot.task_id}
    assert facts[0]["items"][0]["rssi"]==-52 and facts[0]["role"]=="BACKUP"
    host_root=tmp_path/"ac-host";host_root.mkdir()
    host=foundation.PersistentIntegerSite(host_root,sender.site_id);host.directory.mkdir()
    foundation._build_integer_site(host.directory,host.site_id,include_formal_ac_mesh=True)
    assert host.register_source("sender")==source
    assert host.enroll_source_generation(source)==generation
    host.save_device("other device",kind="switch")
    resource=_resource(slot.target.ac_id,"returned AC","ac",None);resource["backup_address"]=slot.address
    # Model a delayed terminal acknowledgement; history must still use original receipt time.
    facts[0]={**facts[0],"terminal_at_ns":facts[0]["observed_at_ns"]+1_000_000_000}
    package=tmp_path/"ac-return.zip"
    report=transfer.export_machine_return(package,site_id=sender.site_id,source_id=source,generation_id=generation,
        base_revision=0,revision=1,resources=[resource],facts=facts,raw=raws)
    with pytest.raises(PermissionError):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation)
    finish=transfer.finish_collection_task
    write=transfer._write_raw
    def interrupt(*args,**kwargs):
        if stage in {"after_terminal", "after_receipt"}: finish(*args,**kwargs)
        raise OSError("AC terminal interruption")
    def interrupt_raw(*args,**kwargs):
        raise OSError("AC terminal interruption before Raw")
    monkeypatch.setattr(transfer,"finish_collection_task",interrupt if stage!="before_raw" else finish)
    monkeypatch.setattr(transfer,"_write_raw",interrupt_raw if stage=="before_raw" else write)
    with pytest.raises(OSError,match="terminal interruption"):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    monkeypatch.setattr(transfer,"finish_collection_task",finish)
    monkeypatch.setattr(transfer,"_write_raw",write)
    pending_path=host.directory/"raw"/"machine-transfer"/"import-pending.json"
    pending=json.loads(pending_path.read_bytes())
    if stage=="after_receipt":
        receipt_path=next(pending_path.parent.glob("*.receipt"))
        receipt_path.unlink()
    host=foundation.PersistentIntegerSite(host_root,sender.site_id)
    if stage=="after_facts":
        returned=next(pending_path.parent.glob("*.raw")); saved=returned.read_bytes()
        returned.write_bytes(saved+b"x")
        with pytest.raises(ValueError,match="unfinished task blocked"):
            transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
        assert json.loads(pending_path.read_bytes())==pending
        returned.write_bytes(saved)
    result=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert result.task_bindings==((pending["inflight"][0],pending["inflight"][1]),)
    assert not pending_path.exists()
    assert result.imported and result.package_id==report.package_id
    mapped=dict(result.device_bindings)[slot.target.ac_id];assert mapped!=slot.target.ac_id
    view=_ReadOnlySite(host.directory,host.site_id,Event())
    bound,payload,body=read_collection_raw_evidence(view,result.task_bindings[0][1])
    assert payload==raw.read_bytes() and json.loads(body)["source_receipt"]==receipt.read_text()
    expected=transfer._ac_mesh_host_rows(view,facts[0],payload,session=bound.session_id,target=mapped,address_id=bound.address_id,
                            source_id=source,generation_id=generation,receipt_sha=bound.raw_receipt_sha256)
    actual=read_ac_mesh_observations(view,expected)
    assert len(actual)==1 and actual[0][14]==-52 and actual[0][15:17]==(123,456)
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root, ExitStack() as held:
        assert transfer.verify_imported_ac_mesh_evidence(view,root,held,bound)==(payload,body)
    repeat=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert not repeat.imported and repeat.task_bindings==result.task_bindings
    bad=[{**facts[0],"items":[{**facts[0]["items"][0],"rssi":999}]}]
    with pytest.raises(ValueError,match="Facts differ"):
        transfer.export_machine_return(tmp_path/"invalid-ac.zip",site_id=sender.site_id,source_id=source,generation_id=generation,
                                      base_revision=1,revision=2,resources=[],facts=bad,raw=raws)

    # Real private Main import uses the selected receiver's protected Static writer.
    from io import StringIO
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from netconsole.backend import v2_persistent_catalog_child as child,v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    recipient_tmp=tmp_path/"ac-runtime";recipient_tmp.mkdir()
    recipient_fixture=enrolled_fixture.__wrapped__(monkeypatch,recipient_tmp)
    runtime,_leaf,_control,pin,_protected=runtime_site_fixture(monkeypatch,recipient_tmp,recipient_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(runtime.enrollment.root,runtime.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    runtime.register_local_source(11,21)
    exchange=tmp_path/"ac-exchange";exchange.mkdir()
    selected=exchange/"ac-return.zip";selected.write_bytes(package.read_bytes())
    with pin(runtime.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    def action(command):
        message={"command":command,"request_id":"4"*32,"site_id":runtime.enrollment.site_id,"launch_id":runtime.launch_id,"filename":selected.name}
        out=StringIO()
        assert child._runtime_collection_transfer_command(message,runtime=runtime,destination=destination,site_id=runtime.enrollment.site_id,
            launch_id=runtime.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    prior=runtime.static_receipt
    assert action("import-mr-mesh-transfer")=="failed"
    assert action("import-ac-mesh-transfer")=="imported"
    assert runtime.static_receipt!=prior
    assert action("import-ac-mesh-transfer")=="imported"
    reopened=ProductRuntimeAdmission(runtime._selection,runtime._receipt,"b"*32)
    mapped=recipient.resolve_source_device(SourceDeviceKey(source,generation,slot.target.ac_id))
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
    with reopened.hold_site() as (site,root,held):
        address_id=transfer._address_id(recipient,mapped,"BACKUP",slot.address)
        item,=read_collection_history(site,operation="AC_MESH_LINK",device_id=mapped,address_id=address_id)
        assert transfer.verify_imported_ac_mesh_evidence(site,root,held,item)[0]==payload
    token="a"*32
    with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
          runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app,TestClient(app) as client:
        url="/api/v2/integer/history-index/ac-mesh-return"
        params={"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
                "device_id":str(mapped),"address_id":str(address_id)}
        window={"after_observed_at_ns":str(item.observed_at_ns-1),"before_observed_at_ns":str(item.observed_at_ns+1)}
        headers={"x-netconsole-session":token}
        assert client.get(url,params=params|window).status_code==401
        result=client.get(url,params=params|window,headers=headers)
        assert result.status_code==200,result.text
        assert result.json()["evidence"]=="MACHINE_RETURN_RECONCILED" and result.json()["items"][0]["operation"]=="AC_MESH_LINK"
        received=facts[0]["observed_at_ns"]
        selection=params|{"role":"BACKUP","from_ns":str(received-1),"before_ns":str(received+1)}
        observed=client.get(url+"/observations",params=selection,headers=headers)
        assert observed.status_code==200,observed.text
        command,=observed.json()["items"]
        assert command["received_ns"]==str(received) and command["terminal_at_ns"]==str(item.observed_at_ns)
        assert int(command["terminal_at_ns"])>received
        assert command["observation_semantics"]=="OBSERVATION_ONLY" and command["origin"]=="MACHINE_RETURN"
        assert (str(command["site_id"]),str(command["device_id"]),str(command["address_id"]),command["historical_role"])==(params["site_id"],params["device_id"],params["address_id"],"BACKUP")
        assert command["raw_sha256"]==sha256(payload).hexdigest()
        assert command["original_receipt_sha256"]==sha256(receipt.read_bytes()).hexdigest()
        assert command["raw_receipt_sha256"]!=command["original_receipt_sha256"]
        assert command["raw_locator"].startswith("machine-transfer/")
        assert "event_kind" not in command and "event_at_ns" not in command

        assert command["observations"][0]["rssi"]==-52
        assert observed.json()["evidence"]=="MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED"
        from datetime import UTC,datetime
        import base64
        def boundary(value):return datetime.fromtimestamp(value/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z")
        export_scope=params|{"role":"BACKUP","origin":"MACHINE_RETURN","operation":"AC_MESH_LINK",
                            "from_at":boundary(received//1_000_000),"before_at":boundary(received//1_000_000+1),"format":"json"}
        exported=client.get("/api/v2/integer/history-index/mesh-observation-export",params=export_scope,headers=headers)
        assert exported.status_code==200,exported.text
        exported_command,=exported.json()["items"]
        assert exported_command["origin"]=="MACHINE_RETURN" and exported_command["received_ns"]==str(received)
        assert int(exported_command["terminal_at_ns"])>received
        assert base64.b64decode(exported_command["raw_payload_base64"])==payload
        assert base64.b64decode(exported_command["original_receipt_base64"])==receipt.read_bytes()
        assert exported_command["observations"]==command["observations"]
        assert exported.json()["summary"]["commands"]==1

        assert client.get(url+"/observations",params=selection|{"role":"PRIMARY"},headers=headers).status_code==403
        result=client.get(f"{url}/{item.task_id}/raw",params=params,headers=headers)
        assert result.status_code==200,result.text
        assert result.content==payload and result.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
        if stage=="after_terminal":
            ledger_path=recipient.directory/"raw"/"machine-transfer"/"import-ledger.json"
            original_ledger=ledger_path.read_bytes()
            drift=json.loads(original_ledger)
            assert len(drift["packages"])==1
            drift["packages"][0]["revision"]=2
            ledger_path.write_bytes(transfer._canonical(drift))
            try:
                invalid=client.get(url+"/observations",params=selection,headers=headers)
                assert invalid.status_code in (403,503),invalid.text
                assert "items" not in invalid.json()
                invalid_raw=client.get(f"{url}/{item.task_id}/raw",params=params,headers=headers)
                assert invalid_raw.status_code in (403,503)
                invalid_export=client.get("/api/v2/integer/history-index/mesh-observation-export",params=export_scope,headers=headers)
                assert invalid_export.status_code==409,invalid_export.text
                assert invalid_export.json()=={"detail":"Mesh-Link export limit or evidence mismatch; no partial file"}
            finally:
                ledger_path.write_bytes(original_ledger)
            assert client.get(url+"/observations",params=selection,headers=headers).json()==observed.json()



@pytest.mark.parametrize(
    "fixture_name,operation,flag,marker_schema",
    [("native_mr", "MR_MESH_LINK", "include_mr_mesh_results", 8),
     ("native_ac", "AC_MESH_LINK", "include_ac_mesh_results", 9)],
)
def test_catalog_child_mesh_machine_return_schema_roundtrip(request,tmp_path,monkeypatch,fixture_name,operation,flag,marker_schema):
    from contextlib import ExitStack,contextmanager
    from io import StringIO
    from threading import Event
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import (
        bind_existing_collection_task,read_collection_raw_evidence,read_collection_task,transition_collection_task,
    )
    from netconsole.application.rail_transit import v2_machine_transfer as transfer

    fixture=request.getfixturevalue(fixture_name)
    if operation=="MR_MESH_LINK":
        sender,slot,raw,receipt,_events,confirmed=fixture
        from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
        assert mesh.project_mr_mesh(confirmed())==2
    else:
        sender,slot,raw,receipt,_events,host_session=fixture
        from netconsole.application.rail_transit import v2_persistent_ac_mesh_link as mesh
        assert mesh.publish_ac_mesh(_capture(slot,host_session),stop=Event())==1
    source=slot.target.source.source_id
    generation=slot.target.source.generation_id
    remote_device=slot.target.device_id if operation=="MR_MESH_LINK" else slot.target.ac_id
    sender_view=_ReadOnlySite(sender.directory,sender.site_id,Event())
    if operation == "AC_MESH_LINK":
        admission=bind_existing_collection_task(
            sender_view,task_id=slot.task_id,session_id=slot.session_id,operation=operation,
            source_id=source,generation_id=generation,device_id=remote_device,
            address_id=slot.target.address_id,role=slot.target.role,
        )
        transition_collection_task(sender_view,admission,expected="DISPATCH_CLAIMED",state="COMPLETED")
    terminal = read_collection_task(sender_view, slot.task_id)
    assert (terminal.session_id, terminal.operation, terminal.state, terminal.outcome, terminal.raw_receipt_sha256) == (
        slot.session_id, operation, "COMPLETED", "OBSERVED", sha256(receipt.read_bytes()).hexdigest(),
    )
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        def native_read(item):
            with ExitStack() as held:
                data,data_id=_pin_raw_object(root,raw,held)
                index,index_id=_pin_raw_object(root,receipt,held)
                assert (data_id,index_id)==(item.raw_file_id,item.receipt_file_id)
                return (
                    root.api.read_snapshot(data,root.api.snapshot_length(data,transfer.MAX_RAW_BYTES)),
                    root.api.read_snapshot(index,root.api.snapshot_length(index,4096)),
                )
        facts,raw_payloads,selected=transfer.capture_machine_return_facts(
            sender_view,source_id=source,generation_id=generation,exported_task_ids=[],
            read_raw_pair=native_read,operations=frozenset({operation}),
        )
    assert len(facts)==1 and selected=={slot.task_id}
    exchange=tmp_path/"catalog-child-mesh-exchange";exchange.mkdir()
    destination=SimpleNamespace(canonical_root=exchange)
    @contextmanager
    def captured(_previous):
        yield facts,raw_payloads,selected
    @contextmanager
    def approved():
        yield
    marker={}
    original_write=child._write_machine_export_state
    def observe_marker(*args,**kwargs):
        marker.update(json.loads((exchange/"machine-transfer-export-pending.json").read_bytes()))
        return original_write(*args,**kwargs)
    monkeypatch.setattr(child,"_write_machine_export_state",observe_marker)
    output=StringIO()
    command={"command":"export-machine-transfer","request_id":"1"*32,"site_id":sender.site_id,
             "launch_id":"a"*32,"filename":f"{operation.lower()}.zip",flag:True}
    capture_name="capture_mr_mesh_return" if operation=="MR_MESH_LINK" else "capture_ac_mesh_return"
    hold_name="hold_mr_mesh_return" if operation=="MR_MESH_LINK" else "hold_ac_mesh_return"
    assert child._machine_export_command(
        command,destination=destination,site=sender,site_id=sender.site_id,launch_id="a"*32,
        source_id=source,generation_id=generation,output=output,**{capture_name:captured,hold_name:approved},
    )
    assert json.loads(output.getvalue())["status"]=="saved"
    marker_key="mr_mesh_results" if operation=="MR_MESH_LINK" else "ac_mesh_results"
    assert marker["schema"]==marker_schema and marker[marker_key] is True
    package=exchange/command["filename"]
    package_id,manifest,resources,returned_facts,returned_raw=transfer._read_package(package)
    assert manifest["site_id"]==sender.site_id and manifest["fact_count"]==1
    resource=next(item for item in resources if item["local_id"]==remote_device)
    with closing(sender._open("static")) as db:
        expected_addresses=dict(db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=?",(remote_device,),
        ).fetchall())
    assert resource["primary_address"]==expected_addresses.get("PRIMARY")
    assert resource["backup_address"]==expected_addresses.get("BACKUP")
    assert len(resources)>=1 and returned_facts[0]["operation"]==operation
    assert returned_raw[returned_facts[0]["raw_member"]]==raw_payloads[returned_facts[0]["raw_member"]]

    host_root=tmp_path/"catalog-child-mesh-host";host_root.mkdir()
    host=foundation.PersistentIntegerSite(host_root,sender.site_id);host.directory.mkdir()
    foundation._build_integer_site(host.directory,host.site_id,include_formal_mr_mesh=operation=="MR_MESH_LINK",include_formal_ac_mesh=operation=="AC_MESH_LINK")
    assert host.register_source("sender")==source and host.enroll_source_generation(source)==generation
    host.save_device("unrelated host device",kind="switch")
    imported=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=frozenset({operation}))
    mapped=dict(imported.device_bindings)[remote_device]
    assert imported.imported and mapped not in {None,remote_device}
    with closing(host._open("static")) as db:
        assert dict(db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=?",(mapped,),
        ).fetchall())==expected_addresses
    for role,address in expected_addresses.items():
        assert transfer._address_id(host,mapped,role,address)>0
    view=_ReadOnlySite(host.directory,host.site_id,Event())
    bound,payload,wrapper=read_collection_raw_evidence(view,dict(imported.task_bindings)[facts[0]["remote_task_id"]])
    assert payload==raw_payloads[facts[0]["raw_member"]] and read_collection_task(view,bound.task_id).state=="COMPLETED"
    with closing(host._open("history")) as db:
        table="mr_mesh_link_observations" if operation=="MR_MESH_LINK" else "ac_mesh_link_observations"
        assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id=?",(bound.session_id,)).fetchone()[0]==facts[0]["items"].__len__()
    duplicate=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=frozenset({operation}))
    assert not duplicate.imported and duplicate.task_bindings==imported.task_bindings


@pytest.mark.parametrize("stage",[
    "normal","before_raw","after_facts","after_ledger","normal_zte",
    "equal","equal_zte","equal_zero","tamper_current","tamper_raw","missing_raw",
    "tamper_receipt","missing_receipt","tamper_ledger","tamper_history_source",
    "tamper_current_source","tamper_task_outcome","tamper_current_time",
    "tamper_raw_after_capture","missing_receipt_after_capture","tamper_current_after_capture",
    "tamper_history_source_after_capture",
])
def test_private_runtime_lldp_return_reopens_peer_current(monkeypatch,tmp_path,enrolled,stage):
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history,read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    sender,_leaf,_control,pin,_protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    site=foundation.PersistentIntegerSite(sender.enrollment.root,sender.enrollment.site_id)
    new_device=site.save_device("new peer switch",kind="switch",primary_address="192.0.2.77",backup_address="192.0.2.78")
    from netconsole.application.rail_transit.v2_machine_transfer import _address_id
    sender_address=_address_id(site,new_device,"BACKUP","192.0.2.78")
    sender.register_local_source(new_device,sender_address)
    selected=sender.resolve_target(new_device,sender_address)
    source,generation=selected.source_id,selected.generation_id
    payload=(b"<TEST-SW>display lldp neighbor-information list\r\nLocal Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
             b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n<TEST-SW>\r\n")
    expected_count=0 if stage=="equal_zero" else 1
    if not expected_count:
        payload=payload.replace(b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n",b"")
    vendor = "ZTE" if stage.endswith("zte") else "H3C"
    if vendor == "ZTE":
        from test_v2_persistent_switch_ports import _zte_outputs
        from netconsole.application.rail_transit import v2_persistent_switch_lldp as zte_lldp
        outputs = _zte_outputs()
        selected = {key: outputs[key] for key in zte_lldp._ZTE_LLDP_COMMANDS}
        for command in zte_lldp._ZTE_LLDP_COMMANDS[1:]:
            selected[command] = command + "\n" + selected[command] + "ZXR10#\n"
        payload = zte_lldp._zte_lldp_payload(selected)
    distinct_terminal=stage.endswith("_after_capture")
    stage=stage.removesuffix("_after_capture")
    stamp=99 if stage=="tamper_current_time" else 100
    terminal=110 if distinct_terminal or stage in {"normal","before_raw","after_facts","after_ledger","normal_zte"} else 100
    fixture,receipt=_native_lldp_return_fixture(site,source,generation,new_device,new_device,stamp,terminal,payload,native_path_ids=True,vendor=vendor)
    exchange=tmp_path/"lldp-exchange";exchange.mkdir()
    with pin(sender.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",pin)
    def action(owner,command,filename="lldp.zip"):
        message={"command":command,"request_id":"4"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":filename}
        out=StringIO()
        assert child._runtime_collection_transfer_command(message,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
            launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    with sender.hold_site(exclusive=True) as (view,root,held), transfer.native_machine_return_raw_reader(site,root_volume_id=root.volume_id,root_file_id=root.file_id) as reader:
        facts,_,_=transfer.capture_machine_return_facts(view,source_id=source,generation_id=generation,exported_task_ids=[],read_raw_pair=reader,operations=frozenset({"SWITCH_LLDP"}))
        assert len(facts)==1
    assert action(sender,"export-lldp-transfer")=="saved"
    assert action(sender,"export-lldp-transfer","again.zip")=="unchanged"
    assert action(sender,"import-lldp-transfer")=="failed"
    receiver_tmp=tmp_path/"lldp-receiver";receiver_tmp.mkdir()
    recipient_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_leaf,_control,_pin,_protected=runtime_site_fixture(monkeypatch,receiver_tmp,recipient_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    recipient.bind_source_device(SourceDeviceKey(source,generation,11),11)
    recipient.bind_source_device(SourceDeviceKey(source,generation,33),33)
    receiver.register_local_source(11,21)
    assert receiver.resolve_target(11,21).source_id!=source
    prior=receiver.static_receipt
    assert action(receiver,"import-ac-mesh-transfer")=="failed"
    if stage=="after_ledger":
        original=transfer._write_ledger
        def fail_after_ledger(*args,**kwargs):
            original(*args,**kwargs)
            raise OSError("injected interruption after durable ledger")
        monkeypatch.setattr(transfer,"_write_ledger",fail_after_ledger)
        assert action(receiver,"import-lldp-transfer")=="unconfirmed"
        monkeypatch.setattr(transfer,"_write_ledger",original)
        marker=recipient.directory/"raw"/"machine-transfer"/"import-pending.json"
        pending=marker.read_bytes()
        checkpoint=json.loads(pending)
        assert checkpoint["inflight"] is None and len(checkpoint["tasks"])==1
        ledger_path=transfer._ledger_path(recipient)
        ledger_before=ledger_path.read_bytes()
        assert json.loads(ledger_before)["packages"][0]["task_bindings"]==[checkpoint["tasks"][0][:2]]
        raw_path,=marker.parent.glob("*.raw")
        original_raw=raw_path.read_bytes()
        assert original_raw==payload
        snapshots={}
        for domain in ("static","dynamic","tasks","history"):
            with closing(recipient._open(domain)) as db:
                snapshots[domain]=tuple(db.iterdump())
        receiver=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"c"*32)
        raw_path.write_bytes(original_raw+b"tampered")
        try:
            assert action(receiver,"import-lldp-transfer")=="unconfirmed"
            assert marker.read_bytes()==pending
            assert ledger_path.read_bytes()==ledger_before
            assert raw_path.read_bytes()==original_raw+b"tampered"
            for domain,original_state in snapshots.items():
                with closing(recipient._open(domain)) as db:
                    assert tuple(db.iterdump())==original_state
        finally:
            raw_path.write_bytes(original_raw)
        # A mismatched final marker is not silently removed, including a
        # correct remote/host Task pair with the wrong persisted session.
        for changed in ({**checkpoint,"site_id":recipient.site_id+1},
                        {**checkpoint,"tasks":[[checkpoint["tasks"][0][0],checkpoint["tasks"][0][1],99999]]}):
            marker.write_bytes(transfer._canonical(changed))
            changed_bytes=marker.read_bytes()
            try:
                assert action(receiver,"import-lldp-transfer")==("failed" if changed["site_id"]!=recipient.site_id else "unconfirmed")
                assert marker.read_bytes()==changed_bytes and ledger_path.read_bytes()==ledger_before
            finally:
                marker.write_bytes(pending)
        # The next revision cannot clear a previous unresolved recovery marker.
        next_package=tmp_path/"another-revision.zip"
        transfer.export_machine_return(next_package,site_id=recipient.site_id,source_id=source,generation_id=generation,
            base_revision=1,revision=2,resources=[_resource(999,"new unrelated device","switch","192.0.2.99")],facts=[],raw={})
        with pytest.raises(ValueError,match="previous import is unconfirmed"):
            transfer.import_machine_return(recipient,next_package,source_id=source,generation_id=generation,
                allowed_operations=frozenset({"SWITCH_LLDP"}))
        assert marker.read_bytes()==pending and ledger_path.read_bytes()==ledger_before
        for domain,original_state in snapshots.items():
            with closing(recipient._open(domain)) as db:
                assert tuple(db.iterdump())==original_state
        assert action(receiver,"import-lldp-transfer")=="imported"
        assert not marker.exists() and ledger_path.read_bytes()==ledger_before
    elif stage in {"before_raw","after_facts"}:
        helper="_write_raw" if stage=="before_raw" else "finish_collection_task"
        original=getattr(transfer,helper)
        def fail(*_a,**_k):
            raise OSError("injected interruption")
        monkeypatch.setattr(transfer,helper,fail)
        assert action(receiver,"import-lldp-transfer")=="unconfirmed"
        monkeypatch.setattr(transfer,helper,original)
        marker=recipient.directory/"raw"/"machine-transfer"/"import-pending.json"
        pending=marker.read_bytes()
        checkpoint=json.loads(pending)["inflight"]
        assert checkpoint[1] and checkpoint[2]
        receiver=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"c"*32)
        if stage=="after_facts":

            with closing(recipient._open("dynamic",writable=True)) as db,db:
                original=db.execute("SELECT evidence FROM switch_lldp_current").fetchone()[0]
                db.execute("UPDATE switch_lldp_current SET evidence=?",("f"*64,))
            try:
                assert action(receiver,"import-lldp-transfer")=="unconfirmed" and marker.read_bytes()==pending
            finally:
                with closing(recipient._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE switch_lldp_current SET evidence=?",(original,))
        assert action(receiver,"import-lldp-transfer")=="imported"
        ledger=json.loads(transfer._ledger_path(recipient).read_bytes())
        assert checkpoint[:2] in ledger["packages"][0]["task_bindings"]
        assert not marker.exists()
    assert action(receiver,"import-lldp-transfer")=="imported"
    assert action(receiver,"import-lldp-transfer")=="imported"
    assert receiver.static_receipt!=prior
    host=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    target=recipient.resolve_source_device(SourceDeviceKey(source,generation,new_device))
    assert target is not None
    with host.hold_site() as (site,root,held):
        from netconsole.application.rail_transit.v2_machine_transfer import _address_id
        address=_address_id(recipient,target,"BACKUP","192.0.2.78")
        item,=read_collection_history(site,operation="SWITCH_LLDP",device_id=target,address_id=address)
        bound,data,wrapper=read_collection_raw_evidence(site,item.task_id)
        assert data==payload and json.loads(wrapper)["source_receipt"].encode()==receipt and bound.fact_count==expected_count
        current=read_switch_lldp_current(site,device_id=target,address_id=address,limit=100,cursor=None)
        assert current["observed_at_ns"]==str(stamp) and len(current["items"])==expected_count
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    budget=ResourceBudget()
    coordinator=ProductRuntimeSwitchLldpCoordinator(host,"SWITCH_LLDP",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    token="a"*32
    with catalog.open_v2_persistent_catalog(host.enrollment,session_token=token,launch_id=host.launch_id,
          runtime_admission=host,live_static_enrollment=host.live_static_enrollment,runtime_finite_owners={"SWITCH_LLDP":coordinator}) as app,TestClient(app) as client:
        url="/api/v2/integer/catalog/switch-lldp"
        params={"site_id":str(host.enrollment.site_id),"requested_launch_id":host.launch_id,
                "device_id":str(target),"address_id":str(address)}
        assert client.get(url,params=params).status_code==401
        result=client.get(url,params=params,headers={"x-netconsole-session":token})
        assert result.status_code==200,result.text
        assert result.json()["items"]==current["items"] and result.json()["observed_at_ns"]==str(stamp)
        _assert_resource_peer_history(client,host,target,address,"SWITCH_LLDP",stamp,terminal,payload,"ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX",source,expected_count=expected_count)
        if stage.startswith(("tamper_","missing_")):
            from contextlib import ExitStack
            headers={"x-netconsole-session":token}
            with ExitStack() as restore:
                if stage in {"tamper_raw","missing_raw","tamper_receipt","missing_receipt","tamper_ledger"}:
                    changed=recipient.directory/"raw"/item.raw_locator
                    if stage in {"tamper_receipt","missing_receipt"}:
                        changed=changed.with_suffix(".receipt")
                    elif stage=="tamper_ledger":
                        changed=transfer._ledger_path(recipient)
                    original=changed.read_bytes()
                    restore.callback(changed.write_bytes,original)
                    if stage.startswith("missing_"):
                        changed.unlink()
                    else:
                        changed.write_bytes(original+b"tampered")
                else:
                    domain,table,column,value,key,identity={
                        "tamper_current_time":("dynamic","switch_lldp_current","observed_at_ns",terminal,"device_id",target),
                        "tamper_current":("dynamic","switch_lldp_current","neighbors_json","[]","device_id",target),
                        "tamper_history_source":("history","collection_history_index","source_id",source+1,"task_id",item.task_id),
                        "tamper_current_source":("dynamic","switch_lldp_current","source_id",source+1,"device_id",target),
                        "tamper_task_outcome":("tasks","collection_admissions","outcome","FAILED","task_id",item.task_id),
                    }[stage]
                    def restore_column(domain,table,column,original):
                        with closing(recipient._open(domain,writable=True)) as db,db:
                            db.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?",(original,identity))
                    with closing(recipient._open(domain,writable=True)) as db,db:
                        original=db.execute(f"SELECT {column} FROM {table} WHERE {key}=?",(identity,)).fetchone()[0]
                        db.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?",(value,identity))
                    restore.callback(restore_column,domain,table,column,original)
                invalid=client.get(url,params=params,headers=headers)
                if stage=="tamper_current_source":
                    assert invalid.status_code==200 and invalid.json()["status"]=="absent" and invalid.json()["items"]==[]
                else:
                    assert invalid.status_code==503,invalid.text
                    assert "items" not in invalid.json()
            assert client.get(url,params=params,headers=headers).json()==result.json()



@pytest.mark.parametrize("stage",["normal","before_raw","after_facts"])
def test_private_runtime_optical_return_reopens_peer_current(monkeypatch,tmp_path,enrolled,stage):
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history,read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    sender,_leaf,_control,pin,_protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    site=foundation.PersistentIntegerSite(sender.enrollment.root,sender.enrollment.site_id)
    from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
    from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task,transition_collection_task,finish_collection_task
    from netconsole.application.rail_transit.v2_machine_transfer import _address_id,_optical_return_rows
    from threading import Event
    ac=site.save_device("new AC",kind="ac",primary_address="192.0.2.77")
    new_device=site.save_device("new FIT-AP",kind="fit_ap",primary_address="192.0.2.78",backup_address="192.0.2.79")
    site.enroll_fit_ap(new_device,ac)
    sender.register_local_source(ac,_address_id(site,ac,"PRIMARY","192.0.2.77"))
    selected=sender.resolve_target(ac,_address_id(site,ac,"PRIMARY","192.0.2.77"))
    source,generation=selected.source_id,selected.generation_id
    site.bind_source_device(SourceDeviceKey(source,generation,new_device),new_device)
    address=_address_id(site,new_device,"BACKUP","192.0.2.79")
    payload=(b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
             b"Current diagnostic parameters:\r\n"
             b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
             b"43       3.31       6.10     -7.55         -6.09\r\n")
    view=_ReadOnlySite(site.directory,site.site_id,Event())
    fixture=admit_collection_task(view,operation="FIT_AP_OPTICAL",session_id=None,source_id=source,generation_id=generation,
        device_id=new_device,address_id=address,role="BACKUP",admitted_at_ns=100)
    transition_collection_task(view,fixture,expected="ADMITTED",state="RUNNING")
    request=IntegerFitApRequest(site.site_id,SourceDeviceKey(source,generation,selected.local_device_id),SourceDeviceKey(source,generation,new_device),
        ac,new_device,address,"BACKUP")
    capture=FitApOpticalCapture(request,fixture.session_id,1)
    receipt=_fit_ap_optical_receipt(capture,"192.0.2.79",payload,100)
    locator=f"fit_ap_optical/session-{fixture.session_id}/1.raw"
    raw_path=site.directory/"raw"/locator;raw_path.parent.mkdir(parents=True,exist_ok=True)
    raw_path.write_bytes(payload);raw_path.with_suffix(".receipt").write_bytes(receipt)
    digest=sha256(receipt).hexdigest()
    observations=_optical_return_rows(payload)
    _publish_verified_fit_ap_optical(view,tuple((new_device,address,row["interface"],ac,source,generation,100,
        row["rx_dbm"],row["tx_dbm"],row["module_status"],row["optical_status"],digest) for row in observations))
    finish_collection_task(view,fixture,outcome="OBSERVED",fact_count=len(observations),raw_receipt_sha256=digest,
        raw_file_id=sha256(str(raw_path).encode()).hexdigest()[:32],receipt_file_id=sha256(str(raw_path.with_suffix(".receipt")).encode()).hexdigest()[:32],
        raw_locator=locator,observed_at_ns=110)
    exchange=tmp_path/"optical-exchange";exchange.mkdir()
    with pin(sender.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",pin)
    def action(owner,command,filename="optical.zip"):
        message={"command":command,"request_id":"4"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":filename}
        out=StringIO()
        assert child._runtime_collection_transfer_command(message,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
            launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    with sender.hold_site(exclusive=True) as (view,root,held), transfer.native_machine_return_raw_reader(site,root_volume_id=root.volume_id,root_file_id=root.file_id) as reader:
        facts,_,_=transfer.capture_machine_return_facts(view,source_id=source,generation_id=generation,exported_task_ids=[],read_raw_pair=reader,operations=frozenset({"FIT_AP_OPTICAL"}))
        assert len(facts)==1
    assert action(sender,"export-optical-transfer")=="saved"
    assert action(sender,"export-optical-transfer","again.zip")=="unchanged"
    assert action(sender,"import-optical-transfer")=="failed"
    receiver_tmp=tmp_path/"optical-receiver";receiver_tmp.mkdir()
    recipient_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_leaf,_control,_pin,_protected=runtime_site_fixture(monkeypatch,receiver_tmp,recipient_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    recipient.bind_source_device(SourceDeviceKey(source,generation,11),11)
    recipient.bind_source_device(SourceDeviceKey(source,generation,33),33)
    receiver.register_local_source(11,21)
    assert receiver.resolve_target(11,21).source_id!=source
    prior=receiver.static_receipt
    assert action(receiver,"import-ac-mesh-transfer")=="failed"
    if stage!="normal":
        helper="_write_raw" if stage=="before_raw" else "finish_collection_task"
        original=getattr(transfer,helper)
        def fail(*_a,**_k):
            raise OSError("injected interruption")
        monkeypatch.setattr(transfer,helper,fail)
        assert action(receiver,"import-optical-transfer")=="unconfirmed"
        monkeypatch.setattr(transfer,helper,original)
        marker=recipient.directory/"raw"/"machine-transfer"/"import-pending.json"
        pending=marker.read_bytes()
        checkpoint=json.loads(pending)["inflight"]
        assert checkpoint[1] and checkpoint[2]
        receiver=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"c"*32)
        if stage=="after_facts":

            with closing(recipient._open("dynamic",writable=True)) as db,db:
                original=db.execute("SELECT evidence FROM fit_ap_optical_current").fetchone()[0]
                db.execute("UPDATE fit_ap_optical_current SET evidence=?",("f"*64,))
            try:
                assert action(receiver,"import-optical-transfer")=="unconfirmed" and marker.read_bytes()==pending
            finally:
                with closing(recipient._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_optical_current SET evidence=?",(original,))
        assert action(receiver,"import-optical-transfer")=="imported"
        ledger=json.loads(transfer._ledger_path(recipient).read_bytes())
        assert checkpoint[:2] in ledger["packages"][0]["task_bindings"]
        assert not marker.exists()
    assert action(receiver,"import-optical-transfer")=="imported"
    assert action(receiver,"import-optical-transfer")=="imported"
    assert receiver.static_receipt!=prior
    host=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    target=recipient.resolve_source_device(SourceDeviceKey(source,generation,new_device))
    assert target is not None
    with host.hold_site() as (site,root,held):
        from netconsole.application.rail_transit.v2_machine_transfer import _address_id
        address=_address_id(recipient,target,"BACKUP","192.0.2.79")
        item,=read_collection_history(site,operation="FIT_AP_OPTICAL",device_id=target,address_id=address)
        bound,data,wrapper=read_collection_raw_evidence(site,item.task_id)
        assert data==payload and json.loads(wrapper)["source_receipt"].encode()==receipt and bound.fact_count==1
        rows,next_cursor=read_fit_ap_optical_current(site,fit_ap_id=target,address_id=address,limit=100,after="")
        assert len(rows)==1 and next_cursor is None
        assert rows[0][5]==-7.55 and rows[0][1]==recipient.resolve_source_device(SourceDeviceKey(source,generation,ac))
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    budget=ResourceBudget()
    coordinator=ProductRuntimeOpticalCoordinator(host,"FIT_AP_OPTICAL",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    token="a"*32
    with catalog.open_v2_persistent_catalog(host.enrollment,session_token=token,launch_id=host.launch_id,
          runtime_admission=host,live_static_enrollment=host.live_static_enrollment,runtime_finite_owners={"FIT_AP_OPTICAL":coordinator}) as app,TestClient(app) as client:
        url="/api/v2/integer/catalog/fit-ap-optical"
        params={"site_id":str(host.enrollment.site_id),"requested_launch_id":host.launch_id,
                "fit_ap_id":str(target),"address_id":str(address)}
        assert client.get(url,params=params).status_code==401
        result=client.get(url,params=params,headers={"x-netconsole-session":token})
        assert result.status_code==200,result.text
        assert len(result.json()["items"])==1 and result.json()["items"][0]["rx_dbm"]==-7.55
        _assert_resource_peer_history(client,host,target,address,"FIT_AP_OPTICAL",100,110,payload,"ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX",source)


def test_opaque_v2_resource_raw_is_not_reprojection_evidence():
    from netconsole.application.rail_transit.v2_machine_transfer import _verify_native_base_return_projection
    fact={"operation":"SWITCH_PORT_INVENTORY"}
    for required in (False,True):
        if required:
            with pytest.raises(ValueError,match="native resource Raw command envelope"):
                _verify_native_base_return_projection(fact,b"old opaque V2 receipt",site_id=8,source_id=1,generation_id=1,required=True)
        else:
            assert not _verify_native_base_return_projection(fact,b"old opaque V2 receipt",site_id=8,source_id=1,generation_id=1)
    with pytest.raises(ValueError):
        _verify_native_base_return_projection(fact,b'{"kind":"switch-port-inventory"}',site_id=8,source_id=1,generation_id=1)


def test_old_ac_resource_raw_keeps_exact_pre_connection_record_fact_shape():
    from netconsole.application.rail_transit.v2_machine_transfer import _verify_native_base_return_projection
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import _raw_payload, _resource_rows

    outputs = {
        "display wlan ap all": "Total number of APs: 1\nAP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
        "display wlan ap all address": "AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n",
    }
    payload = _raw_payload(outputs)
    items = list(_resource_rows(outputs, 4, 1_798_120_000_000_000_000))
    assert "connection_record_status" not in items[0]
    fact = {
        "operation": "AC_FIT_AP_RESOURCES",
        "device_local_id": 4,
        "observed_at_ns": 1_798_120_000_000_000_000,
        "items": items,
    }

    assert _verify_native_base_return_projection(
        fact, payload, site_id=8, source_id=2, generation_id=3, required=True,
    )


@pytest.mark.parametrize("stage",["normal","before_raw","after_facts","shared_address","normal_zte",
    "tamper_current","tamper_facts","tamper_raw","tamper_receipt","tamper_ledger",
    "tamper_history_source","tamper_current_source","tamper_task_outcome"])
def test_private_runtime_base_return_reopens_both_current(monkeypatch,tmp_path,enrolled,stage):
    from io import StringIO
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog_child as child,v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history, read_collection_history_task, read_collection_raw_evidence, read_collection_task,
    )
    from netconsole.application.rail_transit.v2_machine_transfer import _address_id
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    sender,_leaf,_control,pin,_protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    site=foundation.PersistentIntegerSite(sender.enrollment.root,sender.enrollment.site_id)
    ac=site.save_device("new AC",kind="ac",primary_address="192.0.2.77")
    backup_ip="192.0.2.78" if stage=="shared_address" else "192.0.2.79"
    switch=site.save_device("new switch",kind="switch",primary_address="192.0.2.78",backup_address=backup_ip)
    sender_addr=_address_id(site,ac,"PRIMARY","192.0.2.77")
    sender.register_local_source(ac,sender_addr)
    selected=sender.resolve_target(ac,sender_addr)
    source,generation=selected.source_id,selected.generation_id
    first,ac_raw,_=_native_collection_fixture(site,source,generation,ac,"AC_FIT_AP_RESOURCES","PRIMARY",100,native_path_ids=True,native_projection=True)
    second,sw_raw,_=_native_collection_fixture(site,source,generation,switch,"SWITCH_PORT_INVENTORY","BACKUP",110,native_path_ids=True,native_projection=True,native_vendor="ZTE" if stage=="normal_zte" else "H3C")
    if stage=="normal_zte":
        from netconsole.application.rail_transit.v2_persistent_switch_ports import parse_switch_port_outputs
        from test_v2_persistent_switch_ports import _zte_outputs
        switch_count=len(parse_switch_port_outputs(_zte_outputs(),vendor="ZTE"))
    else:
        switch_count=2
    if stage=="shared_address":
        third,sw_primary_raw,_=_native_collection_fixture(site,source,generation,switch,"SWITCH_PORT_INVENTORY","PRIMARY",120,native_path_ids=True,native_projection=True)

    exchange=tmp_path/"base-exchange";exchange.mkdir()
    with pin(sender.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",pin)
    def action(owner,command,filename="base.zip"):
        message={"command":command,"request_id":"4"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":filename}
        out=StringIO()
        assert child._runtime_collection_transfer_command(message,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
            launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    with sender.hold_site(exclusive=True) as (view,root,held),transfer.native_machine_return_raw_reader(site,root_volume_id=root.volume_id,root_file_id=root.file_id) as reader:
        facts,_,_=transfer.capture_machine_return_facts(view,source_id=source,generation_id=generation,exported_task_ids=[],read_raw_pair=reader,require_native_base_projection=True)
        assert len(facts)==(3 if stage=="shared_address" else 2)
    assert action(sender,"export-base-collection-transfer")=="saved"
    assert action(sender,"export-base-collection-transfer","again.zip")=="unchanged"
    assert action(sender,"import-base-collection-transfer")=="failed"
    receiver_tmp=tmp_path/"base-receiver";receiver_tmp.mkdir()
    recipient_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_leaf,_control,_pin,_protected=runtime_site_fixture(monkeypatch,receiver_tmp,recipient_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    recipient.bind_source_device(SourceDeviceKey(source,generation,11),11)
    recipient.bind_source_device(SourceDeviceKey(source,generation,33),33)
    receiver.register_local_source(11,21)
    with receiver.hold_site() as (view, _, __), receiver.hold_local_source(view) as local_source:
        assert local_source.source_id != source
    prior=receiver.static_receipt
    assert action(receiver,"import-lldp-transfer")=="failed"
    if stage in {"before_raw","after_facts"}:
        helper="_write_raw" if stage=="before_raw" else "finish_collection_task"
        original=getattr(transfer,helper)
        def fail(*_a,**_k):
            raise OSError("injected interruption")
        monkeypatch.setattr(transfer,helper,fail)
        assert action(receiver,"import-base-collection-transfer")=="unconfirmed"
        monkeypatch.setattr(transfer,helper,original)
        marker=recipient.directory/"raw"/"machine-transfer"/"import-pending.json"
        pending=marker.read_bytes()
        checkpoint=json.loads(pending)["inflight"]
        assert checkpoint[1] and checkpoint[2]
        receiver=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"c"*32)
        with receiver.hold_site() as (view, _, __):
            task = read_collection_task(view, checkpoint[1])
            assert (task.session_id, task.state, task.outcome) == (checkpoint[2], "RUNNING", None)
            assert read_collection_history_task(view, task.task_id) is None
        assert marker.read_bytes() == pending
        if stage=="after_facts":

            with closing(recipient._open("history",writable=True)) as db,db:
                original=db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",(checkpoint[1],)).fetchone()[0]
                changed=json.loads(original);changed[0]["ap_name"]="tampered"
                db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",(json.dumps(changed),checkpoint[1]))
            try:
                assert action(receiver,"import-base-collection-transfer")=="unconfirmed" and marker.read_bytes()==pending
            finally:
                with closing(recipient._open("history",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",(original,checkpoint[1]))
        assert action(receiver,"import-base-collection-transfer")=="imported"
        ledger=json.loads(transfer._ledger_path(recipient).read_bytes())
        assert checkpoint[:2] in ledger["packages"][0]["task_bindings"]
        assert not marker.exists()
    assert action(receiver,"import-base-collection-transfer")=="imported"
    assert receiver.static_receipt!=prior
    assert action(receiver,"import-base-collection-transfer")=="imported"
    host=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    host_ac=recipient.resolve_source_device(SourceDeviceKey(source,generation,ac))
    host_sw=recipient.resolve_source_device(SourceDeviceKey(source,generation,switch))
    ac_addr=_address_id(recipient,host_ac,"PRIMARY","192.0.2.77")
    sw_addr=_address_id(recipient,host_sw,"BACKUP",backup_ip)
    if stage=="shared_address":
        sw_primary_addr=_address_id(recipient,host_sw,"PRIMARY","192.0.2.78")
        assert sw_primary_addr!=sw_addr
    with host.hold_site() as (site,root,held):
        if stage=="shared_address":
            # The Syslog mapper uses only source IP. Two role-scoped IDs for
            # one device remain ambiguous; never synthesize a role from it.
            from netconsole.repositories.v2_persistent_syslog_facts import _map_approved_static
            base = (1, 1, 1, 1, 1, 1, backup_ip, None, None, None, None, "a" * 64)
            with closing(site._open("static")) as db:
                rows, roles = _map_approved_static((base,), db, reporter_sequences={base[2]})
            assert rows == ((*base, None, None, "AMBIGUOUS"),)
            assert roles == []
        for operation,device,address,expected in (("AC_FIT_AP_RESOURCES",host_ac,ac_addr,ac_raw),("SWITCH_PORT_INVENTORY",host_sw,sw_addr,sw_raw)):
            item,=read_collection_history(site,operation=operation,device_id=device,address_id=address)
            bound,data,_=read_collection_raw_evidence(site,item.task_id)
            assert data==expected and bound.fact_count==(1 if operation=="AC_FIT_AP_RESOURCES" else switch_count)
    budget=ResourceBudget()
    owners={"AC_FIT_AP_RESOURCES":ProductRuntimeAcResourceCoordinator(host,"AC_FIT_AP_RESOURCES",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1)),
            "SWITCH_PORT_INVENTORY":ProductRuntimeSwitchPortCoordinator(host,"SWITCH_PORT_INVENTORY",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))}
    token="a"*32
    with catalog.open_v2_persistent_catalog(host.enrollment,session_token=token,launch_id=host.launch_id,
          runtime_admission=host,live_static_enrollment=host.live_static_enrollment,runtime_finite_owners=owners) as app,TestClient(app) as client:
        shared={"site_id":str(host.enrollment.site_id),"requested_launch_id":host.launch_id}
        for route,key,device,address in (("ac-fit-ap-resources","ac_id",host_ac,ac_addr),("switch-port-inventory","device_id",host_sw,sw_addr)):
            url=f"/api/v2/integer/catalog/{route}"
            params=shared|{key:str(device),"address_id":str(address)}
            assert client.get(url,params=params).status_code==401
            result=client.get(url,params=params,headers={"x-netconsole-session":token})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and len(result.json()["items"])==(1 if route=="ac-fit-ap-resources" else switch_count)

        if stage.startswith("tamper_"):
            with host.hold_site() as (view,_,__):
                imported,=read_collection_history(view,operation="SWITCH_PORT_INVENTORY",device_id=host_sw,address_id=sw_addr)
            url="/api/v2/integer/catalog/switch-port-inventory"
            params=shared|{"device_id":str(host_sw),"address_id":str(sw_addr)}
            headers={"x-netconsole-session":token}
            before=client.get(url,params=params,headers=headers).json()
            if stage in {"tamper_raw","tamper_receipt","tamper_ledger"}:
                path=recipient.directory/"raw"/imported.raw_locator
                if stage=="tamper_receipt":
                    path=path.with_suffix(".receipt")
                elif stage=="tamper_ledger":
                    path=recipient.directory/"raw"/"machine-transfer"/"import-ledger.json"
                original=path.read_bytes()
                path.write_bytes(b"{}")
                def restore():
                    path.write_bytes(original)
            else:
                domain,table,column,key,value={
                    "tamper_current":("dynamic","switch_port_current","ports_json","device_id",host_sw),
                    "tamper_facts":("history","switch_port_facts","ports_json","task_id",imported.task_id),
                    "tamper_history_source":("history","collection_history_index","source_id","task_id",imported.task_id),
                    "tamper_current_source":("dynamic","switch_port_current","source_id","device_id",host_sw),
                    "tamper_task_outcome":("tasks","collection_admissions","outcome","task_id",imported.task_id),
                }[stage]
                with closing(recipient._open(domain,writable=True)) as db,db:
                    original=db.execute(f"SELECT {column} FROM {table} WHERE {key}=?",(value,)).fetchone()[0]
                    if column=="ports_json":
                        from netconsole.repositories.v2_persistent_switch_ports import _ports_json
                        changed=json.loads(original)
                        changed[0]["interface_name"]="GE9/9/9"
                        changed=_ports_json(changed)
                    else:
                        changed=source+1 if column=="source_id" else "RAW_ONLY"
                    db.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?",(changed,value))
                def restore():
                    with closing(recipient._open(domain,writable=True)) as db,db:
                        db.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?",(original,value))
            try:
                rejected=client.get(url,params=params,headers=headers)
                if stage=="tamper_current_source":
                    # The existing repository hides an unbound source/device.
                    assert rejected.status_code==200 and rejected.json()["status"]=="absent",rejected.text
                    assert rejected.json()["items"]==[]
                else:
                    assert rejected.status_code in {403,503},rejected.text
                    assert "items" not in rejected.json()
            finally:
                restore()
            recovered=client.get(url,params=params,headers=headers)
            assert recovered.status_code==200 and recovered.json()==before,recovered.text

        _assert_resource_peer_history(client,host,host_ac,ac_addr,"AC_FIT_AP_RESOURCES",100,100,ac_raw,"COMMITTED_FACTS_NATIVE_RAW_REPARSED",source)
        _assert_resource_peer_history(client,host,host_sw,sw_addr,"SWITCH_PORT_INVENTORY",110,110,sw_raw,"COMMITTED_FACTS_NATIVE_RAW_REPARSED",source,expected_count=switch_count)
        if stage=="shared_address":
            _assert_resource_peer_history(client,host,host_sw,sw_primary_addr,"SWITCH_PORT_INVENTORY",120,120,sw_primary_raw,"COMMITTED_FACTS_NATIVE_RAW_REPARSED",source)



def _assert_resource_peer_history(client,host,device,address,operation,capture_at,terminal_at,payload,evidence,source,*,expected_count=None):
    url="/api/v2/integer/history-index/resource-return"
    params={"site_id":str(host.enrollment.site_id),"requested_launch_id":host.launch_id,"operation":operation,
        "device_id":str(device),"address_id":str(address)}
    window={"after_observed_at_ns":str(terminal_at-1),"before_observed_at_ns":str(terminal_at+1)}
    headers={"x-netconsole-session":"a"*32}
    assert client.get(url,params=params|window).status_code==401
    page=client.get(url,params=params|window,headers=headers)
    assert page.status_code==200,page.text
    result=page.json()
    assert result["evidence"]=="MACHINE_RESOURCE_RETURN_RECONCILED"
    assert result["sources"]==[{"source_id":str(source),"name":"sender"}]
    item,=result["items"]
    assert item["resource_evidence"]==evidence and item["capture_at_ns"]==str(capture_at) and len(item["observations"])==(expected_count if expected_count is not None else (2 if operation=="SWITCH_PORT_INVENTORY" else 1))
    page=client.get(url,params=params|window|{"source_id":str(source)},headers=headers)
    assert page.status_code==200 and page.json()["items"]==result["items"]
    page=client.get(url,params=params|window|{"source_id":"123456"},headers=headers)
    assert page.status_code==200 and page.json()["items"]==[]
    raw=client.get(f"{url}/{item['task_id']}/raw",params=params,headers=headers)
    assert raw.status_code==200 and raw.content==payload
    assert raw.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
    wrong=client.get(f"{url}/{item['task_id']}/raw",params=params|{"device_id":"99999"},headers=headers)
    assert wrong.status_code==503
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    site=foundation.PersistentIntegerSite(host.enrollment.root,host.enrollment.site_id)
    ledger_path=site.directory/"raw"/"machine-transfer"/"import-ledger.json"
    original_ledger=ledger_path.read_bytes()
    drift=json.loads(original_ledger)
    assert len(drift["packages"])==1
    drift["packages"][0]["revision"]=2
    ledger_path.write_bytes(transfer._canonical(drift))
    try:
        rejected=client.get(url,params=params|window,headers=headers)
        assert rejected.status_code==503,rejected.text
        assert "items" not in rejected.json()
        rejected_raw=client.get(f"{url}/{item['task_id']}/raw",params=params,headers=headers)
        assert rejected_raw.status_code==503 and rejected_raw.content!=payload
    finally:
        ledger_path.write_bytes(original_ledger)
    assert client.get(url,params=params|window,headers=headers).json()==result
    path=host.enrollment.root/str(host.enrollment.site_id)/"raw"/item["raw_locator"]
    path.write_bytes(payload+b"tampered")
    try:
        assert client.get(f"{url}/{item['task_id']}/raw",params=params,headers=headers).status_code==503
    finally:
        path.write_bytes(payload)
    if evidence=="COMMITTED_FACTS_NATIVE_RAW_REPARSED":
        site=foundation.PersistentIntegerSite(host.enrollment.root,host.enrollment.site_id)
        table,field,key=("switch_port_facts","ports_json","status") if operation=="SWITCH_PORT_INVENTORY" else ("fit_ap_resource_facts","resources_json","ap_name")
        with closing(site._open("history",writable=True)) as db,db:
            original=db.execute(f"SELECT {field} FROM {table} WHERE task_id=?",(int(item["task_id"]),)).fetchone()[0]
            changed=json.loads(original);changed[0][key]="tampered"
            db.execute(f"UPDATE {table} SET {field}=? WHERE task_id=?",(json.dumps(changed,sort_keys=True,separators=(",",":")),int(item["task_id"])))
        try:
            assert client.get(url,params=params|window,headers=headers).status_code==503
        finally:
            with closing(site._open("history",writable=True)) as db,db:
                db.execute(f"UPDATE {table} SET {field}=? WHERE task_id=?",(original,int(item["task_id"])))


@pytest.mark.parametrize("backup_ip", ["192.0.2.79", "192.0.2.78"])
def test_peer_incremental_new_fitap_and_added_backup_preserve_old_history(monkeypatch,tmp_path,enrolled,backup_ip):
    """Two genuine protected Static successors and independent optical Raw histories."""
    from io import StringIO
    from types import SimpleNamespace
    from threading import Event
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend.v2_product_local_source import profile_filename
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
    from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
    from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task,transition_collection_task,finish_collection_task,read_collection_history
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    sender,_leaf,_control,pin,_protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    def first_static(site):
        ac=site.save_device("AC new",kind="ac",primary_address="192.0.2.77")
        ap=site.save_device("AP primary only",kind="fit_ap",primary_address="192.0.2.78")
        site.enroll_fit_ap(ap,ac)
        return ac,ap
    with sender.metadata_writer().open(runtime=sender) as session:
        ac,ap=session.mutate(first_static)
    site=foundation.PersistentIntegerSite(sender.enrollment.root,sender.enrollment.site_id)
    ac_addr=transfer._address_id(site,ac,"PRIMARY","192.0.2.77")
    sender.register_local_source(ac,ac_addr)
    selected=sender.resolve_target(ac,ac_addr)
    source,generation=selected.source_id,selected.generation_id
    site.bind_source_device(SourceDeviceKey(source,generation,ap),ap)
    base_payload=(b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\nCurrent diagnostic parameters:\r\n"
                  b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n43       3.31       6.10     -7.55         -6.09\r\n")
    def capture(ap_id,role,ip,stamp,payload):
        address=transfer._address_id(site,ap_id,role,ip)
        with sender.hold_site(exclusive=True) as (view,root,held):
            task=admit_collection_task(view,operation="FIT_AP_OPTICAL",session_id=None,source_id=source,generation_id=generation,
                device_id=ap_id,address_id=address,role=role,admitted_at_ns=stamp)
            transition_collection_task(view,task,expected="ADMITTED",state="RUNNING")
            request=IntegerFitApRequest(site.site_id,SourceDeviceKey(source,generation,selected.local_device_id),
                SourceDeviceKey(source,generation,ap_id),ac,ap_id,address,role)
            receipt=_fit_ap_optical_receipt(FitApOpticalCapture(request,task.session_id,1),ip,payload,stamp)
            locator=f"fit_ap_optical/session-{task.session_id}/1.raw"
            path=site.directory/"raw"/locator;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(payload);path.with_suffix(".receipt").write_bytes(receipt)
            digest=sha256(receipt).hexdigest()
            observations=transfer._optical_return_rows(payload)
            _publish_verified_fit_ap_optical(view,tuple((ap_id,address,row["interface"],ac,source,generation,stamp,
                row["rx_dbm"],row["tx_dbm"],row["module_status"],row["optical_status"],digest) for row in observations))
            finish_collection_task(view,task,outcome="OBSERVED",fact_count=len(observations),raw_receipt_sha256=digest,
                raw_file_id=sha256(str(path).encode()).hexdigest()[:32],receipt_file_id=sha256(str(path.with_suffix(".receipt")).encode()).hexdigest()[:32],
                raw_locator=locator,observed_at_ns=stamp+1)
        return task
    old=capture(ap,"PRIMARY","192.0.2.78",100,base_payload)
    exchange=tmp_path/"incremental-exchange";exchange.mkdir()
    with pin(sender.enrollment.root) as root:
        destination=SimpleNamespace(canonical_root=exchange,api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="f"*32)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",pin)
    def action(owner,command,name):
        message={"command":command,"request_id":"4"*32,"site_id":owner.enrollment.site_id,"launch_id":owner.launch_id,"filename":name}
        out=StringIO()
        assert child._runtime_collection_transfer_command(message,runtime=owner,destination=destination,site_id=owner.enrollment.site_id,
            launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    assert action(sender,"export-optical-transfer","first.zip")=="saved"
    def add_static(site):
        site.add_managed_device_address(ap,"AP primary and backup",kind="fit_ap",org_id=None,
            primary_address="192.0.2.78",backup_address=backup_ip,expected_role="BACKUP")
        ap2=site.save_device("newly discovered FIT-AP",kind="fit_ap",primary_address="192.0.2.80")
        site.enroll_fit_ap(ap2,ac)
        return ap2
    with sender.metadata_writer().open(runtime=sender) as session:
        ap2=session.mutate(add_static)
    site.bind_source_device(SourceDeviceKey(source,generation,ap2),ap2)
    backup_payload=base_payload.replace(b"-7.55",b"-8.55")
    new_payload=base_payload.replace(b"-7.55",b"-9.55")
    capture(ap,"BACKUP",backup_ip,200,backup_payload)
    capture(ap2,"PRIMARY","192.0.2.80",300,new_payload)
    assert action(sender,"export-optical-transfer","second.zip")=="saved"
    receiver_tmp=tmp_path/"incremental-host";receiver_tmp.mkdir()
    recipient_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_leaf,_control,_pin,_protected=runtime_site_fixture(monkeypatch,receiver_tmp,recipient_fixture,writable_receipt=True)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    assert recipient.register_source("sender")==source
    assert recipient.enroll_source_generation(source)==generation
    recipient.bind_source_device(SourceDeviceKey(source,generation,11),11)
    recipient.bind_source_device(SourceDeviceKey(source,generation,33),33)
    receiver.register_local_source(11,21)
    assert action(receiver,"import-optical-transfer","second.zip")=="failed"
    with receiver.metadata_writer().open(runtime=receiver) as session:
        session.mutate(lambda site: site.register_device("receiver-only optical fixture",kind="switch"))
    assert action(receiver,"import-optical-transfer","first.zip")=="imported"
    first_ac=recipient.resolve_source_device(SourceDeviceKey(source,generation,ac))
    first_ap=recipient.resolve_source_device(SourceDeviceKey(source,generation,ap))
    address_before=transfer._address_id(recipient,first_ap,"PRIMARY","192.0.2.78")
    with receiver.hold_site() as (view,root,held):
        item,=read_collection_history(view,operation="FIT_AP_OPTICAL",device_id=first_ap,address_id=address_before)
        evidence_before=transfer.verify_imported_resource_history(view,root,held,item)
        assert evidence_before[0]==base_payload
    assert action(receiver,"import-optical-transfer","second.zip")=="imported"
    assert action(receiver,"import-optical-transfer","second.zip")=="imported"
    assert recipient.resolve_source_device(SourceDeviceKey(source,generation,ac))==first_ac
    assert recipient.resolve_source_device(SourceDeviceKey(source,generation,ap))==first_ap
    assert transfer._address_id(recipient,first_ap,"PRIMARY","192.0.2.78")==address_before
    new_host=recipient.resolve_source_device(SourceDeviceKey(source,generation,ap2))
    assert new_host not in {None,first_ac,first_ap}
    backup_address=transfer._address_id(recipient,first_ap,"BACKUP",backup_ip)
    assert backup_address!=address_before
    # An old, durably committed package must remain a no-op when a newer
    # revision from exactly the same peer has added a management address.
    ledger_path=transfer._ledger_path(recipient)
    ledger_before=ledger_path.read_bytes()
    snapshots={}
    for domain in ("static","dynamic","tasks","history"):
        with closing(recipient._open(domain)) as db:
            snapshots[domain]=tuple(db.iterdump())
    assert action(receiver,"import-optical-transfer","first.zip")=="imported"
    assert ledger_path.read_bytes()==ledger_before
    assert not ledger_path.with_name("import-pending.json").exists()
    for domain,original_state in snapshots.items():
        with closing(recipient._open(domain)) as db:
            assert tuple(db.iterdump())==original_state
    assert transfer._address_id(recipient,first_ap,"BACKUP",backup_ip)==backup_address
    # Superseded does not mean the old identity/role can be changed; verify the
    # actual immutable original PRIMARY still fails closed even with BACKUP.
    with closing(recipient._open("static",writable=True)) as db,db:
        db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",("192.0.2.98",address_before))
    altered={}
    for domain in ("static","dynamic","tasks","history"):
        with closing(recipient._open(domain)) as db:
            altered[domain]=tuple(db.iterdump())
    try:
        with pytest.raises(ValueError,match="address binding differs"):
            transfer.import_machine_return(recipient,exchange/"first.zip",source_id=source,generation_id=generation,
                allowed_operations=frozenset({"FIT_AP_OPTICAL"}))
        assert ledger_path.read_bytes()==ledger_before
        for domain,original_state in altered.items():
            with closing(recipient._open(domain)) as db:
                assert tuple(db.iterdump())==original_state
    finally:
        with closing(recipient._open("static",writable=True)) as db,db:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",("192.0.2.78",address_before))
    reopened=ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    with reopened.hold_site() as (view,root,held):
        for device,role,ip,payload in ((first_ap,"PRIMARY","192.0.2.78",base_payload),(first_ap,"BACKUP",backup_ip,backup_payload),(new_host,"PRIMARY","192.0.2.80",new_payload)):
            address=transfer._address_id(recipient,device,role,ip)
            item,=read_collection_history(view,operation="FIT_AP_OPTICAL",device_id=device,address_id=address)
            assert transfer.verify_imported_resource_history(view,root,held,item)[0]==payload
        item,=read_collection_history(view,operation="FIT_AP_OPTICAL",device_id=first_ap,address_id=address_before)
        assert transfer.verify_imported_resource_history(view,root,held,item)==evidence_before
    assert (first_ap, first_ac) != (ap, ac) and first_ac != ac
    profile = receiver._selection.location.directory / profile_filename(recipient.site_id)
    profile_bytes = profile.read_bytes()
    profile.unlink()
    cold = ProductRuntimeAdmission(receiver._selection, receiver._receipt, "c" * 32)
    assert cold._local_profile_id is None
    budget = ResourceBudget()
    reader = ProductRuntimeOpticalCoordinator(cold, "FIT_AP_OPTICAL", budget=budget,
                                             sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    def cold_current():
        return reader.read_current(fit_ap_id=first_ap, address_id=address_before, after="", limit=8)
    rows,cursor = cold_current()
    assert rows == [("ge1/0/2",first_ac,source,generation,100,-7.55,-6.09,"unknown","unknown")] and cursor is None
    receipt_path = (recipient.directory / "raw" / item.raw_locator).with_suffix(".receipt")
    for path in (ledger_path, receipt_path):
        original = path.read_bytes()
        path.write_bytes(original + b"x")
        try:
            with pytest.raises(ValueError):
                cold_current()
        finally:
            path.write_bytes(original)
    with cold.hold_site() as (view,root,held):
        with pytest.raises(PermissionError,match="original AC mapping differs"):
            transfer.verify_imported_resource_history(view,root,held,item,_expected_optical_controller=ac)
    assert cold_current() == (rows, cursor) and not profile.exists()
    profile.write_bytes(profile_bytes)
    assert recipient.enroll_source_generation(source)>generation
    assert action(receiver,"import-optical-transfer","second.zip")=="failed"


@pytest.mark.parametrize("conflict",["primary_change","backup_collision","missing_current_role","duplicate_claim"])
def test_peer_address_preflight_never_changes_existing_roles_or_partial_resources(isolated,conflict):
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    (isolated/"host").mkdir()
    site=foundation.initialize_integer_site(isolated/"host",501)
    line=site.register_organization("line","line")
    site.register_site_profile("host",line);site.set_syslog_settings()
    source=site.register_source("peer")
    generation=site.enroll_source_generation(source)
    # Initial port-free resources are independent local IDs.
    first=_resource(10,"first","switch","192.0.2.1")
    first["backup_address"]="192.0.2.2"
    second=_resource(20,"second","switch","192.0.2.3")
    package=isolated/"initial.zip"
    export_machine_return(package,site_id=501,source_id=source,generation_id=generation,base_revision=0,revision=1,
        resources=[first,second],facts=[],raw={})
    import_machine_return(site,package,source_id=source,generation_id=generation)
    mapped=site.resolve_source_device(SourceDeviceKey(source,generation,10))
    before=_static_snapshot(site)
    # First resource rename must not partially publish before later conflict.
    update1={**first,"name":"rename before conflicting item","expected_revision":1}
    update2={**second,"expected_revision":1}
    if conflict=="primary_change": update2["primary_address"]="192.0.2.4"
    elif conflict=="backup_collision": update2["backup_address"]="192.0.2.2"
    elif conflict=="missing_current_role": update1["backup_address"]=None
    else:
        update2["backup_address"]="192.0.2.4"
        update3=_resource(30,"third","switch","192.0.2.4")
    resources=[update1,update2]+([update3] if conflict=="duplicate_claim" else [])
    rejected=isolated/"conflict.zip"
    export_machine_return(rejected,site_id=501,source_id=source,generation_id=generation,base_revision=1,revision=2,
        resources=resources,facts=[],raw={})
    with pytest.raises(ValueError,match="conflict|immutable"):
        import_machine_return(site,rejected,source_id=source,generation_id=generation)
    assert _static_snapshot(site)==before
    assert site.device(mapped)==(mapped,"first",False)
    assert not (site.directory/"raw"/"machine-transfer"/"import-pending.json").exists()


def test_peer_missing_primary_addition_preserves_existing_backup_identity(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    (isolated/"host").mkdir()
    site=foundation.initialize_integer_site(isolated/"host",501)
    source=site.register_source("peer")
    generation=site.enroll_source_generation(source)
    old=_resource(10,"backup only","switch",None);old["backup_address"]="192.0.2.2"
    package=isolated/"old.zip"
    export_machine_return(package,site_id=501,source_id=source,generation_id=generation,base_revision=0,revision=1,
        resources=[old],facts=[],raw={})
    import_machine_return(site,package,source_id=source,generation_id=generation)
    mapped=site.resolve_source_device(SourceDeviceKey(source,generation,10))
    from netconsole.application.rail_transit.v2_machine_transfer import _address_id
    backup=_address_id(site,mapped,"BACKUP","192.0.2.2")
    updated={**old,"expected_revision":1,"primary_address":"192.0.2.1"}
    next_package=isolated/"next.zip"
    export_machine_return(next_package,site_id=501,source_id=source,generation_id=generation,base_revision=1,revision=2,
        resources=[updated],facts=[],raw={})
    result=import_machine_return(site,next_package,source_id=source,generation_id=generation)
    assert dict(result.device_bindings)=={10:mapped}
    assert _address_id(site,mapped,"BACKUP","192.0.2.2")==backup
    assert _address_id(site,mapped,"PRIMARY","192.0.2.1")!=backup
    assert not import_machine_return(site,next_package,source_id=source,generation_id=generation).imported


def test_existing_machine_binding_preserves_manual_static_resource_on_repeat(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    organization = site.register_organization("manual", "other")
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    mapped = site.save_device(
        "Operator name", kind="switch", org_id=organization,
        primary_address="192.0.2.1",
    )
    site.bind_source_device(SourceDeviceKey(source, generation, 10), mapped)
    with closing(site._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (mapped,),
        ).fetchone()[0]

    package = isolated / "manual-resource.zip"
    export_machine_return(
        package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[_resource(10, "remote name", "switch", "192.0.2.1")],
        facts=[], raw={},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert first.imported and dict(first.device_bindings) == {10: mapped}
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT name,kind,org_id FROM devices WHERE device_id=?", (mapped,),
        ).fetchone() == ("Operator name", "switch", organization)
        assert db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (mapped,),
        ).fetchone() == (address_id, "192.0.2.1")

    duplicate = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.device_bindings == first.device_bindings
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT name,org_id FROM devices WHERE device_id=?", (mapped,),
        ).fetchone() == ("Operator name", organization)


def test_machine_retire_rejects_active_fit_ap_controller_without_partial_static_write(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    ac = site.save_device("AC", kind="ac", primary_address="192.0.2.10")
    fit_ap = site.save_device("FIT-AP", kind="fit_ap", primary_address="192.0.2.11")
    site.enroll_fit_ap(fit_ap, ac)
    site.bind_source_device(SourceDeviceKey(source, generation, 10), ac)
    site.bind_source_device(SourceDeviceKey(source, generation, 11), fit_ap)
    package = isolated / "retire-ac.zip"
    export_machine_return(
        package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "retire", "local_id": 10, "expected_revision": 0,
            "name": None, "kind": None, "org_id": None,
            "primary_address": None, "backup_address": None,
            "controller_local_id": None, "ports": [],
        }], facts=[], raw={},
    )
    with pytest.raises(ValueError, match="FIT-AP association"):
        import_machine_return(site, package, source_id=source, generation_id=generation)
    with closing(site._open("static")) as db:
        assert db.execute("SELECT retired FROM devices WHERE device_id=?", (ac,)).fetchone() == (0,)
        assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac").fetchall() == [(fit_ap, ac)]
        assert db.execute(
            "SELECT retired FROM devices WHERE device_id=?", (fit_ap,),
        ).fetchone() == (0,)


@pytest.mark.parametrize("kind", ["mr", "ac", "fit_ap"])
def test_machine_retire_is_idempotent_and_preserves_binding_without_orphan_evidence(isolated, kind):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    controller = None
    if kind == "fit_ap":
        controller = site.save_device("AC", kind="ac", primary_address="192.0.2.10")
        mapped = site.save_device("FIT-AP", kind=kind, primary_address="192.0.2.11")
        site.enroll_fit_ap(mapped, controller)
    else:
        mapped = site.save_device(kind.upper(), kind=kind, primary_address="192.0.2.11")
    display_name = "FIT-AP" if kind == "fit_ap" else kind.upper()
    remote = 10
    site.bind_source_device(SourceDeviceKey(source, generation, remote), mapped)
    with closing(site._open("static")) as db:
        address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (mapped,),
        ).fetchone()

    package = isolated / f"retire-{kind}.zip"
    export_machine_return(
        package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "retire", "local_id": remote, "expected_revision": 0,
            "name": None, "kind": None, "org_id": None,
            "primary_address": None, "backup_address": None,
            "controller_local_id": None, "ports": [],
        }], facts=[], raw={},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert first.imported and dict(first.device_bindings) == {remote: mapped}
    assert site.device(mapped) == (mapped, display_name, True)
    assert site.resolve_source_device(SourceDeviceKey(source, generation, remote)) == mapped
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (mapped,),
        ).fetchone() == address
        if controller is not None:
            assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac").fetchall() == [(mapped, controller)]
        assert db.execute("SELECT COUNT(*) FROM source_device_bindings").fetchone() == (1,)
    with closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        assert tasks.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
        assert history.execute("SELECT COUNT(*) FROM collection_history_index").fetchone() == (0,)
    assert not list((site.directory / "raw" / "machine-transfer").glob("*.raw"))

    duplicate = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.device_bindings == first.device_bindings
    assert site.device(mapped) == (mapped, display_name, True)
    assert not list((site.directory / "raw" / "machine-transfer").glob("*.raw"))
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE devices SET retired=0 WHERE device_id=?", (mapped,))
    with pytest.raises(ValueError, match="retirement state"):
        import_machine_return(site, package, source_id=source, generation_id=generation)
    assert site.device(mapped) == (mapped, display_name, False)


def test_machine_transfer_rejects_stale_resource_revision_without_static_or_ledger_change(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    initial = _resource(10, "initial", "switch", "192.0.2.10")
    first_package = isolated / "initial-resource.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[initial], facts=[], raw={},
    )
    first = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    mapped = dict(first.device_bindings)[10]
    before_ledger = (site.directory / "raw" / "machine-transfer" / "import-ledger.json").read_bytes()
    stale = {**initial, "name": "stale update", "expected_revision": 0}
    stale_package = isolated / "stale-resource.zip"
    export_machine_return(
        stale_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[stale], facts=[], raw={},
    )
    with pytest.raises(ValueError, match="resource revision"):
        import_machine_return(site, stale_package, source_id=source, generation_id=generation)
    assert site.resolve_source_device(SourceDeviceKey(source, generation, 10)) == mapped
    assert site.device(mapped) == (mapped, "initial", False)
    assert (site.directory / "raw" / "machine-transfer" / "import-ledger.json").read_bytes() == before_ledger
    assert not (site.directory / "raw" / "machine-transfer" / "import-pending.json").exists()


def test_machine_transfer_stale_package_leaves_no_residue_then_valid_revision_resumes(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    initial = _resource(10, "initial", "switch", "192.0.2.10")
    first_package = isolated / "initial.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[initial], facts=[], raw={},
    )
    first = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    mapped = dict(first.device_bindings)[10]
    ledger_path = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    before_ledger = ledger_path.read_bytes()

    stale_package = isolated / "stale-base.zip"
    export_machine_return(
        stale_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=2, revision=3, resources=[{**initial, "expected_revision": 2}], facts=[], raw={},
    )
    with pytest.raises(ValueError, match="stale|missing base"):
        import_machine_return(site, stale_package, source_id=source, generation_id=generation)
    assert ledger_path.read_bytes() == before_ledger
    assert not (site.directory / "raw" / "machine-transfer" / "import-pending.json").exists()
    assert not list((site.directory / "raw" / "machine-transfer").glob("*.raw"))
    assert site.resolve_source_device(SourceDeviceKey(source, generation, 10)) == mapped

    valid = {**initial, "expected_revision": 1, "backup_address": "192.0.2.11"}
    valid_package = isolated / "valid-next.zip"
    export_machine_return(
        valid_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[valid], facts=[], raw={},
    )
    resumed = import_machine_return(site, valid_package, source_id=source, generation_id=generation)
    assert resumed.imported and dict(resumed.device_bindings) == {10: mapped}
    duplicate = import_machine_return(site, valid_package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.device_bindings == resumed.device_bindings
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped,),
        ).fetchall() == [("PRIMARY", "192.0.2.10"), ("BACKUP", "192.0.2.11")]


def test_machine_transfer_next_revision_keeps_raw_facts_tasks_history_and_ledger_bound(isolated):
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    resource = _resource(10, "returned AC", "ac", "192.0.2.10")
    first_payload = b"ac-resource-revision-one"
    second_payload = b"ac-resource-revision-two"
    first_fact = _fact(
        7001, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10", [{"ap": "AP-01", "online": True}],
        "raw/7001.bin", first_payload, 30,
    )
    second_fact = _fact(
        7002, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10", [{"ap": "AP-01", "online": False}],
        "raw/7002.bin", second_payload, 40,
    )
    first_package = isolated / "revision-one.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[first_fact],
        raw={first_fact["raw_member"]: first_payload},
    )
    first = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    second_package = isolated / "revision-two.zip"
    export_machine_return(
        second_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[{**resource, "expected_revision": 1}], facts=[second_fact],
        raw={second_fact["raw_member"]: second_payload},
    )
    second = import_machine_return(site, second_package, source_id=source, generation_id=generation)
    assert second.imported and dict(second.device_bindings) == dict(first.device_bindings)

    view = _ReadOnlySite(site.directory, site.site_id, __import__("threading").Event())
    first_task = dict(first.task_bindings)[7001]
    second_task = dict(second.task_bindings)[7002]
    first_bound, first_raw, _ = read_collection_raw_evidence(view, first_task)
    second_bound, second_raw, _ = read_collection_raw_evidence(view, second_task)
    assert first_raw == first_payload and second_raw == second_payload
    assert first_bound.raw_locator != second_bound.raw_locator
    with closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        assert tasks.execute(
            "SELECT COUNT(*) FROM collection_admissions WHERE operation='AC_FIT_AP_RESOURCES'"
        ).fetchone() == (2,)
        assert history.execute(
            "SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id IN (?,?)", (first_task, second_task)
        ).fetchone() == (2,)
        assert history.execute(
            "SELECT COUNT(*) FROM collection_history_index WHERE task_id IN (?,?) AND raw_locator IS NOT NULL",
            (first_task, second_task),
        ).fetchone() == (2,)
    ledger_path = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    ledger = json.loads(ledger_path.read_bytes())
    assert [entry["revision"] for entry in ledger["packages"]] == [1, 2]
    assert ledger["packages"][1]["task_bindings"] == [[7002, second_task]]
    before = ledger_path.read_bytes()
    duplicate = import_machine_return(site, second_package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.task_bindings == second.task_bindings
    assert ledger_path.read_bytes() == before


def test_machine_transfer_rejects_malformed_ledger_before_next_revision_writes(isolated):
    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    resource = _resource(10, "returned switch", "switch", "192.0.2.10")
    first_package = isolated / "revision-one.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[], raw={},
    )
    first = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    ledger_path = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    valid_ledger = ledger_path.read_bytes()
    malformed = json.loads(valid_ledger)
    malformed["packages"][0]["task_bindings"] = None
    ledger_path.write_bytes(json.dumps(malformed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())

    next_package = isolated / "revision-two.zip"
    export_machine_return(
        next_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2,
        resources=[{**resource, "expected_revision": 1, "name": "renamed switch"}], facts=[], raw={},
    )
    before_static = (site.directory / "static.sqlite3").read_bytes()
    with pytest.raises(ValueError, match="ledger.*invalid"):
        import_machine_return(site, next_package, source_id=source, generation_id=generation)
    assert (site.directory / "static.sqlite3").read_bytes() == before_static
    assert ledger_path.read_bytes() != valid_ledger
    assert not (site.directory / "raw" / "machine-transfer" / "import-pending.json").exists()

    ledger_path.write_bytes(valid_ledger)
    resumed = import_machine_return(site, next_package, source_id=source, generation_id=generation)
    assert resumed.imported and dict(resumed.device_bindings) == dict(first.device_bindings)
    duplicate = import_machine_return(site, next_package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.device_bindings == resumed.device_bindings


def test_machine_transfer_rejects_non_contiguous_or_duplicate_ledger_revision_before_writes(isolated):
    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    resource = _resource(10, "returned switch", "switch", "192.0.2.10")
    first_package = isolated / "revision-one.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[], raw={},
    )
    import_machine_return(site, first_package, source_id=source, generation_id=generation)
    ledger_path = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    ledger = json.loads(ledger_path.read_bytes())
    entry = ledger["packages"][0]
    ledger["packages"].append({**entry, "package_id": "f" * 64})
    ledger_path.write_bytes(json.dumps(ledger, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())

    next_package = isolated / "revision-two.zip"
    export_machine_return(
        next_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2,
        resources=[{**resource, "expected_revision": 1, "name": "renamed switch"}], facts=[], raw={},
    )
    before_static = (site.directory / "static.sqlite3").read_bytes()
    with pytest.raises(ValueError, match="ledger.*revision"):
        import_machine_return(site, next_package, source_id=source, generation_id=generation)
    assert (site.directory / "static.sqlite3").read_bytes() == before_static
    assert not (site.directory / "raw" / "machine-transfer" / "import-pending.json").exists()


def test_catalog_child_import_reads_back_static_increment_before_four_store_publish(isolated):
    from io import StringIO
    from types import SimpleNamespace

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    destination = SimpleNamespace(canonical_root=isolated / "exchange")
    resource = _resource(10, "returned AC", "ac", "192.0.2.10")
    first_payload = b"formal-ac-resource-one"
    second_payload = b"formal-ac-resource-two"
    first_fact = _fact(
        7101, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10", [{"ap": "AP-01", "online": True}],
        "raw/7101.bin", first_payload, 30,
    )
    second_fact = _fact(
        7102, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10", [{"ap": "AP-01", "online": False}],
        "raw/7102.bin", second_payload, 40,
    )
    first_package = destination.canonical_root / "revision-one.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=[first_fact],
        raw={first_fact["raw_member"]: first_payload},
    )
    second_package = destination.canonical_root / "revision-two.zip"
    export_machine_return(
        second_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[{**resource, "expected_revision": 1}], facts=[second_fact],
        raw={second_fact["raw_member"]: second_payload},
    )

    class Session:
        def mutate(self, operation):
            return operation(site)

    class WriteOwner:
        def open(self):
            from contextlib import nullcontext
            return nullcontext(Session())

    def run_import(filename):
        output = StringIO()
        assert child._machine_import_command(
            {"command": "import-machine-transfer", "request_id": "a" * 32,
             "site_id": 501, "launch_id": "b" * 32, "filename": filename},
            destination=destination, write_owner=WriteOwner(), site_id=501, launch_id="b" * 32,
            source_id=source, generation_id=generation, output=output,
        )
        return json.loads(output.getvalue())["status"]

    assert run_import("revision-one.zip") == "imported"
    assert run_import("revision-two.zip") == "imported"
    mapped = site.resolve_source_device(SourceDeviceKey(source, generation, 10))
    assert mapped is not None
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT name,kind FROM devices WHERE device_id=?", (mapped,)
        ).fetchone() == ("returned AC", "ac")
        assert db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped,)
        ).fetchall() == [("PRIMARY", "192.0.2.10")]
    view = _ReadOnlySite(site.directory, site.site_id, __import__("threading").Event())
    with closing(site._open("history")) as db:
        tasks = [row[0] for row in db.execute(
            "SELECT task_id FROM collection_history_index WHERE operation='AC_FIT_AP_RESOURCES' ORDER BY task_id"
        ).fetchall()]
        assert len(tasks) == 2
        assert db.execute("SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id IN (?,?)", tasks).fetchone() == (2,)
    assert [read_collection_raw_evidence(view, task)[1] for task in tasks] == [first_payload, second_payload]
    with closing(site._open("tasks")) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM tasks t JOIN collection_admissions c USING(task_id) "
            "WHERE c.operation='AC_FIT_AP_RESOURCES' AND t.state='COMPLETED'"
        ).fetchone() == (2,)


def test_machine_transfer_fit_ap_ac_backup_increment_recovers_static_edges_on_repeat(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 514)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    ac = _resource(10, "returned AC", "ac", "192.0.2.10")
    ac["backup_address"] = "192.0.2.11"
    fit_ap = _resource(20, "returned FIT-AP", "fit_ap", "192.0.2.20", controller=10, ports=["radio-1", "radio-2"])
    fit_ap["backup_address"] = "192.0.2.21"
    payload = b"ac-fit-ap-resource-with-backup"
    fact = _fact(
        8001, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10", [{"ap": "FIT-AP-20", "online": True}],
        "raw/8001.bin", payload, 30,
    )
    package = isolated / "exchange" / "fit-ap-ac-revision-one.zip"
    export_machine_return(
        package, site_id=514, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[ac, fit_ap], facts=[fact],
        raw={fact["raw_member"]: payload},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    mapped_ac = dict(first.device_bindings)[10]
    mapped_ap = dict(first.device_bindings)[20]
    with closing(site._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (mapped_ap,)).fetchone() == (mapped_ac,)
        assert db.execute("SELECT name FROM ports WHERE device_id=? ORDER BY name", (mapped_ap,)).fetchall() == [("radio-1",), ("radio-2",)]
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped_ap,)).fetchall() == [
            ("PRIMARY", "192.0.2.20"), ("BACKUP", "192.0.2.21"),
        ]
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("DELETE FROM fit_ap_ac WHERE fit_ap_id=?", (mapped_ap,))
        db.execute("DELETE FROM ports WHERE device_id=? AND name=?", (mapped_ap, "radio-2"))
        db.execute("DELETE FROM management_addresses WHERE device_id=? AND role='BACKUP'", (mapped_ap,))

    duplicate = import_machine_return(site, package, source_id=source, generation_id=generation)
    assert not duplicate.imported and duplicate.device_bindings == first.device_bindings
    with closing(site._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (mapped_ap,)).fetchone() == (mapped_ac,)
        assert db.execute("SELECT name FROM ports WHERE device_id=? ORDER BY name", (mapped_ap,)).fetchall() == [("radio-1",), ("radio-2",)]
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped_ap,)).fetchall() == [
            ("PRIMARY", "192.0.2.20"), ("BACKUP", "192.0.2.21"),
        ]
        static_before_conflict = db.execute("SELECT device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id=?", (dict(first.task_bindings)[8001],)).fetchone() == (1,)
    stale = isolated / "exchange" / "fit-ap-ac-stale-revision.zip"
    export_machine_return(
        stale, site_id=514, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[{**fit_ap, "expected_revision": 0, "name": "stale AP"}], facts=[], raw={},
    )
    with pytest.raises(ValueError, match="resource revision"):
        import_machine_return(site, stale, source_id=source, generation_id=generation)
    with closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,role,address FROM management_addresses ORDER BY address_id").fetchall() == static_before_conflict


def test_retired_ac_keeps_machine_return_evidence_but_hides_dynamic_current(isolated):
    from threading import Event
    from types import SimpleNamespace
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history, read_collection_raw_evidence

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    ac = site.save_device("AC", kind="ac", primary_address="192.0.2.10")
    site.bind_source_device(SourceDeviceKey(source, generation, 10), ac)
    with closing(site._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (ac,),
        ).fetchone()[0]
    payload = b"native ac resource return"
    fact = _fact(
        7001, 10, "AC_FIT_AP_RESOURCES", "192.0.2.10",
        [{"ap": "AP-01", "online": True}], "raw/7001.bin", payload, 100,
    )
    first_package = isolated / "ac-facts.zip"
    export_machine_return(
        first_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[_resource(10, "AC", "ac", "192.0.2.10")],
        facts=[fact], raw={"raw/7001.bin": payload},
    )
    first = import_machine_return(site, first_package, source_id=source, generation_id=generation)
    task_id = dict(first.task_bindings)[7001]
    retire_package = isolated / "ac-retire-after-facts.zip"
    export_machine_return(
        retire_package, site_id=501, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[{
            "op": "retire", "local_id": 10, "expected_revision": 1,
            "name": None, "kind": None, "org_id": None,
            "primary_address": None, "backup_address": None,
            "controller_local_id": None, "ports": [],
        }], facts=[], raw={},
    )
    retired = import_machine_return(site, retire_package, source_id=source, generation_id=generation)
    assert retired.imported
    assert site.device(ac) == (ac, "AC", True)
    current_site = SimpleNamespace(active=lambda: True, site_id=site.site_id, directory=site.directory, _open=site._open)
    with pytest.raises(LookupError, match="not enrolled"):
        read_fit_ap_resource_current(current_site, ac_id=ac, address_id=address_id)
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    item, raw_payload, _receipt = read_collection_raw_evidence(view, task_id)
    assert item.device_id == ac and item.address_id == address_id and raw_payload == payload
    assert read_collection_task(view, task_id).state == "COMPLETED"
    assert len(read_collection_history(view, operation="AC_FIT_AP_RESOURCES", device_id=ac, address_id=address_id)) == 1
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM fit_ap_resource_facts WHERE task_id=?", (task_id,)).fetchone() == (1,)
    assert (site.directory / "raw" / item.raw_locator).is_file()
    duplicate = import_machine_return(site, retire_package, source_id=source, generation_id=generation)
    assert not duplicate.imported
    with pytest.raises(ValueError, match="resource is retired"):
        import_machine_return(site, first_package, source_id=source, generation_id=generation)


@pytest.mark.parametrize("kind,operation",[("mr","MR_MESH_LINK"),("ac","AC_MESH_LINK")])
def test_mesh_resource_increment_adds_both_missing_addresses_and_is_idempotent(isolated,kind,operation):
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    (isolated/"host").mkdir()
    site=foundation.initialize_integer_site(isolated/"host",501)
    source=site.register_source("peer")
    generation=site.enroll_source_generation(source)
    remote=10
    mapped=site.save_device("addressless mesh device",kind=kind)
    site.bind_source_device(SourceDeviceKey(source,generation,remote),mapped)
    resource=_resource(remote,"returned mesh device",kind,"192.0.2.1")
    resource["backup_address"]="192.0.2.2"
    package=isolated/f"{kind}-mesh-addresses.zip"
    export_machine_return(package,site_id=501,source_id=source,generation_id=generation,base_revision=0,revision=1,
        resources=[resource],facts=[],raw={})
    first=import_machine_return(site,package,source_id=source,generation_id=generation,allowed_operations=frozenset({operation}))
    assert first.imported and dict(first.device_bindings)=={remote:mapped}
    with closing(site._open("static")) as db:
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY role",(mapped,)).fetchall()==[
            ("BACKUP","192.0.2.2"),("PRIMARY","192.0.2.1"),
        ]
    duplicate=import_machine_return(site,package,source_id=source,generation_id=generation,allowed_operations=frozenset({operation}))
    assert not duplicate.imported and duplicate.device_bindings==first.device_bindings


def test_completed_resource_import_rejects_primary_backup_address_drift(isolated):
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    resource = _resource(10, "returned AC", "ac", "192.0.2.1")
    resource["backup_address"] = "192.0.2.2"
    package = isolated / "address-pair.zip"
    export_machine_return(
        package,
        site_id=501,
        source_id=source,
        generation_id=generation,
        base_revision=0,
        revision=1,
        resources=[resource],
        facts=[],
        raw={},
    )
    first = import_machine_return(site, package, source_id=source, generation_id=generation)
    mapped = dict(first.device_bindings)[10]
    assert site.resolve_source_device(SourceDeviceKey(source, generation, 10)) == mapped
    with closing(site._open("static", writable=True)) as db:
        assert db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped,),
        ).fetchall() == [("PRIMARY", "192.0.2.1"), ("BACKUP", "192.0.2.2")]
        db.execute(
            "UPDATE management_addresses SET address=? WHERE device_id=? AND role='BACKUP'",
            ("192.0.2.99", mapped),
        )
        db.commit()
    ledger = site.directory / "raw" / "machine-transfer" / "import-ledger.json"
    before = (site.directory / "static.sqlite3").read_bytes()
    ledger_before = ledger.read_bytes()
    with pytest.raises(ValueError, match="existing address roles immutable"):
        import_machine_return(site, package, source_id=source, generation_id=generation)
    assert (site.directory / "static.sqlite3").read_bytes() == before
    assert ledger.read_bytes() == ledger_before
    assert not ledger.with_name("import-pending.json").exists()
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (mapped,),
        ).fetchall() == [("PRIMARY", "192.0.2.1"), ("BACKUP", "192.0.2.99")]


def test_machine_transfer_rejects_two_remote_resources_bound_to_one_host_id(isolated):
    from netconsole.application.rail_transit.v2_machine_transfer import _validate_import_bindings
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 501)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    host_device = site.save_device("host switch", kind="switch", primary_address="192.0.2.1")
    site.bind_source_device(SourceDeviceKey(source, generation, 10), host_device)

    resources = [
        _resource(10, "remote switch", "switch", "192.0.2.1"),
        _resource(20, "remote AC", "ac", "192.0.2.2"),
    ]
    with pytest.raises(ValueError, match="Static resource scope"):
        _validate_import_bindings(
            site, source, generation, resources,
            [[10, host_device], [20, host_device]],
        )


@pytest.mark.parametrize("conflict", ["unknown", "host_integer", "switch", "retiring", "different_ac", "not_fit_ap"])
def test_machine_fit_ap_controller_preflight_preserves_static_and_allows_corrected_delta(isolated, conflict):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 515)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    first_ac = site.save_device("existing AC", kind="ac", primary_address="192.0.2.10")
    second_ac = site.save_device("other AC", kind="ac", primary_address="192.0.2.11")
    switch = site.save_device("existing switch", kind="switch", primary_address="192.0.2.12")
    fit_ap = site.save_device("existing AP", kind="fit_ap", primary_address="192.0.2.20")
    site.enroll_fit_ap(fit_ap, first_ac)
    for remote, local in [(10, first_ac), (11, second_ac), (12, switch), (20, fit_ap)]:
        site.bind_source_device(SourceDeviceKey(source, generation, remote), local)

    # A known-independent addition must not become permanent on rejected input.
    additional = _resource(30, "new AP", "fit_ap", "192.0.2.30", controller=10, ports=["radio-1"])
    corrected = [additional]
    if conflict == "unknown":
        invalid = [{**additional, "controller_local_id": 999}]
    elif conflict == "host_integer":
        # This numeric ID exists in the host, but not in this peer's identity space.
        invalid = [{**additional, "controller_local_id": first_ac}]
    elif conflict == "switch":
        invalid = [{**additional, "controller_local_id": 12}]
    elif conflict == "retiring":
        invalid = [{**additional, "controller_local_id": 11}, {
            **_resource(11, None, None, None), "op": "retire",
        }]
    elif conflict == "different_ac":
        changed = _resource(20, "existing AP", "fit_ap", "192.0.2.20", controller=11, ports=["radio-2"])
        invalid = [additional, changed]
        corrected += [{**changed, "controller_local_id": 10}]
    else:
        invalid = [{**additional, "kind": "switch"}]

    def snapshot():
        dumps = []
        for domain in ("static", "dynamic", "tasks", "history"):
            with closing(site._open(domain)) as db:
                dumps.append(tuple(db.iterdump()))
        return dumps

    before = snapshot()
    path = isolated / "exchange" / "invalid-association.zip"
    export_machine_return(path, site_id=515, source_id=source, generation_id=generation,
                          base_revision=0, revision=1, resources=invalid, facts=[], raw={})
    with pytest.raises(ValueError):
        import_machine_return(site, path, source_id=source, generation_id=generation)
    assert snapshot() == before
    ledger = transfer._ledger_path(site)
    assert not ledger.exists()
    assert not ledger.with_name("import-pending.json").exists()
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)

    valid = isolated / "exchange" / "corrected-association.zip"
    export_machine_return(valid, site_id=515, source_id=source, generation_id=generation,
                          base_revision=0, revision=1, resources=corrected, facts=[], raw={})
    result = import_machine_return(site, valid, source_id=source, generation_id=generation)
    assert result.imported
    mapped_ap = dict(result.device_bindings)[30]
    with closing(site._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (mapped_ap,)).fetchone() == (first_ac,)
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (fit_ap,)).fetchone() == (first_ac,)
    assert not import_machine_return(site, valid, source_id=source, generation_id=generation).imported


@pytest.mark.parametrize("fault", ["readback", "checkpoint"])
def test_machine_export_command_reports_published_package_unconfirmed_and_recovers(isolated,monkeypatch,fault):
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.application.rail_transit import v2_machine_transfer as transfer

    root=isolated/"sender";root.mkdir()
    site=foundation.initialize_integer_site(root,505)
    source=site.register_source("slave");generation=site.enroll_source_generation(source)
    site.save_device("switch",kind="switch",primary_address="192.0.2.91")
    folder=isolated/"export";folder.mkdir()
    destination=SimpleNamespace(canonical_root=folder)
    first=folder/"first.zip"; pending=folder/"machine-transfer-export-pending.json"

    def command(filename):
        result=StringIO()
        child._machine_export_command({"command":"export-machine-transfer","request_id":"1"*32,
            "site_id":505,"launch_id":"launch","filename":filename}, destination=destination,site=site,
            site_id=505,launch_id="launch",source_id=source,generation_id=generation,output=result)
        return json.loads(result.getvalue())["status"]

    with monkeypatch.context() as patch:
        if fault=="readback":
            real=transfer._read_package
            def fail_final(path):
                if path==first:
                    assert path.is_file()
                    raise OSError("injected final package readback failure")
                return real(path)
            patch.setattr(transfer,"_read_package",fail_final)
        else:
            patch.setattr(child,"_write_machine_export_state",lambda *a: (_ for _ in ()).throw(OSError("checkpoint interrupted")))
        assert command("first.zip")=="unconfirmed"
    assert first.is_file() and pending.is_file()
    evidence=first.read_bytes()
    assert transfer._read_package(first)[1]["revision"]==1
    assert command("second.zip")=="recovered"
    assert first.read_bytes()==evidence and not pending.exists() and not (folder/"second.zip").exists()
    assert command("second.zip")=="unchanged"
    assert first.read_bytes()==evidence and not (folder/"second.zip").exists()


@pytest.mark.parametrize("conflict", ["missing_organization", "duplicate_source_alias"])
def test_machine_static_preflight_rejects_invalid_incoming_scope_before_any_publication(isolated, conflict):
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.application.rail_transit import v2_machine_transfer as transfer

    (isolated / "host").mkdir()
    site = foundation.initialize_integer_site(isolated / "host", 516)
    source = site.register_source("peer")
    generation = site.enroll_source_generation(source)
    mapped = site.save_device("host switch", kind="switch", primary_address="192.0.2.1")
    site.bind_source_device(SourceDeviceKey(source, generation, 10), mapped)
    site.bind_source_device(SourceDeviceKey(source, generation, 11), mapped)
    valid_new = _resource(20, "new switch", "switch", "192.0.2.20", ports=["Gi1/0/1"])
    if conflict == "missing_organization":
        invalid = [valid_new, {**_resource(30, "another", "switch", "192.0.2.30"), "org_id": 999}]
        corrected = [valid_new, {**invalid[1], "org_id": None}]
    else:
        original = _resource(10, "remote switch", "switch", "192.0.2.1", ports=["Gi1/0/2"])
        invalid = [valid_new, original, {**original, "local_id": 11, "ports": ["Gi1/0/3"]}]
        corrected = [valid_new, original]

    def snapshot():
        dumps = []
        for domain in ("static", "dynamic", "tasks", "history"):
            with closing(site._open(domain)) as db:
                dumps.append(tuple(db.iterdump()))
        return dumps

    before = snapshot()
    bad = isolated / "bad.zip"
    export_machine_return(bad, site_id=516, source_id=source, generation_id=generation,
                          base_revision=0, revision=1, resources=invalid, facts=[], raw={})
    match = "organization does not exist" if conflict == "missing_organization" else "Static resource scope"
    with pytest.raises(ValueError, match=match):
        import_machine_return(site, bad, source_id=source, generation_id=generation)
    assert snapshot() == before
    ledger = transfer._ledger_path(site)
    assert not ledger.exists()
    assert not ledger.with_name("import-pending.json").exists()

    good = isolated / "good.zip"
    export_machine_return(good, site_id=516, source_id=source, generation_id=generation,
                          base_revision=0, revision=1, resources=corrected, facts=[], raw={})
    result = import_machine_return(site, good, source_id=source, generation_id=generation)
    assert result.imported
    with closing(site._open("static")) as db:
        new = dict(result.device_bindings)[20]
        assert db.execute("SELECT name FROM ports WHERE device_id=?", (new,)).fetchall() == [("Gi1/0/1",)]
        assert not db.execute("SELECT 1 FROM ports WHERE name='Gi1/0/3'").fetchall()
    assert not import_machine_return(site, good, source_id=source, generation_id=generation).imported


def test_machine_import_command_reports_exact_pending_after_real_write_then_recovers(isolated,monkeypatch):
    from contextlib import nullcontext
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.application.rail_transit import v2_machine_transfer as transfer

    root=isolated/"host";root.mkdir()
    site=foundation.initialize_integer_site(root,505)
    source=site.register_source("slave");generation=site.enroll_source_generation(source)
    folder=isolated/"exchange";folder.mkdir()
    destination=SimpleNamespace(canonical_root=folder)
    path=folder/"one.zip"
    export_machine_return(path,site_id=505,source_id=source,generation_id=generation,
        base_revision=0,revision=1,resources=[_resource(91,"new switch","switch","192.0.2.91")],facts=[],raw={})

    class Session:
        def mutate(self, operation):
            return operation(site)
    class Owner:
        def open(self):
            return nullcontext(Session())
    def command(filename):
        output=StringIO()
        child._machine_import_command({"command":"import-machine-transfer","request_id":"1"*32,
            "site_id":505,"launch_id":"launch","filename":filename},destination=destination,
            write_owner=Owner(),site_id=505,launch_id="launch",source_id=source,generation_id=generation,output=output)
        return json.loads(output.getvalue())["status"]

    assert command("missing.zip")=="failed"
    with monkeypatch.context() as patch:
        patch.setattr(transfer,"_write_ledger",lambda *a: (_ for _ in ()).throw(OSError("injected interruption before ledger receipt")))
        assert command("one.zip")=="unconfirmed"
    marker=site.directory/"raw"/"machine-transfer"/"import-pending.json"
    observed=json.loads(marker.read_bytes())
    assert observed["package_id"]==transfer._read_package(path)[0]
    with closing(site._open("static")) as db:
        first=db.execute("SELECT device_id,name FROM devices ORDER BY device_id").fetchall()
    assert len(first)==1 and first[0][1]=="new switch"
    assert command("one.zip")=="imported" and not marker.exists()
    assert command("one.zip")=="imported"
    with closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,name FROM devices ORDER BY device_id").fetchall()==first


@pytest.mark.parametrize("missing", ["source_binding", "backup_role"])
def test_machine_native_fact_targets_preflight_before_static_or_task_publication(isolated, missing):
    """An otherwise valid return must not reserve a revision before all target identities are known."""
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    (isolated / "sender").mkdir()
    (isolated / "host").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 526)
    site = foundation.initialize_integer_site(isolated / "host", 526)
    source = sender.register_source("peer")
    generation = sender.enroll_source_generation(source)
    assert source == site.register_source("peer")
    assert generation == site.enroll_source_generation(source)
    site.register_device("unrelated host ID", kind="switch")
    first = sender.save_device("first", kind="switch", primary_address="192.0.2.1")
    second = sender.save_device("second", kind="switch", primary_address="192.0.2.2", backup_address="192.0.2.3")
    if missing == "backup_role":
        mapped = site.save_device("second", kind="switch", primary_address="192.0.2.2")
        site.bind_source_device(SourceDeviceKey(source, generation, second), mapped)
    _native_collection_fixture(sender, source, generation, first, "SWITCH_PORT_INVENTORY", "PRIMARY", 100, native_projection=True)
    _native_collection_fixture(sender, source, generation, second, "SWITCH_PORT_INVENTORY", "BACKUP", 200, native_projection=True)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    facts, raw, _ = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair,
    )
    assert len(facts) == 2
    resource = _resource(first, "first", "switch", "192.0.2.1")

    def snapshot():
        with closing(site._open("static")) as static, closing(site._open("dynamic")) as dynamic, closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
            return [tuple(db.iterdump()) for db in (static, dynamic, tasks, history)]

    before = snapshot()
    invalid = isolated / "invalid-fact-targets.zip"
    export_machine_return(invalid, site_id=526, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource], facts=facts, raw=raw)
    with pytest.raises(ValueError, match="unknown source device|address has no exact host Static match"):
        import_machine_return(site, invalid, source_id=source, generation_id=generation)
    assert snapshot() == before
    ledger = transfer._ledger_path(site)
    assert not ledger.exists()
    assert not ledger.with_name("import-pending.json").exists()
    assert not list((site.directory / "raw" / "machine-transfer").glob("*"))

    valid = isolated / "corrected-fact-targets.zip"
    second_resource = {**_resource(second, "second", "switch", "192.0.2.2"), "backup_address": "192.0.2.3"}
    export_machine_return(valid, site_id=526, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[resource, second_resource], facts=facts, raw=raw)
    report = import_machine_return(site, valid, source_id=source, generation_id=generation)
    assert report.imported and len(report.task_bindings) == 2
    assert not import_machine_return(site, valid, source_id=source, generation_id=generation).imported
    with closing(site._open("history")) as db:
        assert db.execute("SELECT role,outcome FROM collection_history_index ORDER BY observed_at_ns").fetchall() == [
            ("PRIMARY", "OBSERVED"), ("BACKUP", "OBSERVED"),
        ]
