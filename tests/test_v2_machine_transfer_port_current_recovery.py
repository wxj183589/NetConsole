from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-port-current"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _native_switch_port_result(site, source, generation, device, local_device, stamp):
    site.bind_source_device(SourceDeviceKey(source, generation, local_device), device)
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (device,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="SWITCH_PORT_INVENTORY", session_id=None,
        source_id=source, generation_id=generation, device_id=device,
        address_id=address_id, role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    items = [{"interface_name": "Gi1/0/1", "status": "up"}]
    payload = f"switch-port-response-{stamp}\n".encode()
    evidence = sha256(payload).hexdigest()
    publish_switch_port_snapshot(
        owner, task_id=admission.task_id, session_id=admission.session_id,
        device_id=device, address_id=address_id, source_id=source,
        generation_id=generation, observed_at_ns=stamp, evidence=evidence, ports=items,
    )
    locator = f"switch_port_inventory/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    receipt = json.dumps({
        "kind": "switch-port-inventory", "schema": 1,
        "capture": {
            "site_id": site.site_id, "source_id": source, "generation_id": generation,
            "device_id": device, "address_id": address_id, "approved_address": address,
        },
        "session_id": admission.session_id, "observed_at_ns": stamp,
        "size": len(payload), "raw_sha256": evidence,
    }, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(items),
        raw_receipt_sha256=sha256(receipt).hexdigest(),
        raw_file_id=f"{2 * admission.task_id:032x}",
        receipt_file_id=f"{2 * admission.task_id + 1:032x}",
        raw_locator=locator, observed_at_ns=stamp,
    )
    return admission


def test_duplicate_machine_import_repairs_port_current_and_rejects_same_time_conflict(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 508)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 508)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    switch = sender.save_device(
        "Switch from slave", kind="switch", primary_address="192.0.2.13", backup_address="192.0.2.14",
    )
    _native_switch_port_result(sender, source, generation, switch, 88, 100)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    facts, raw, selected = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair,
    )
    assert selected and len(facts) == 1
    package = isolated / "exchange" / "switch-port.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=508, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "upsert", "local_id": switch, "expected_revision": 0,
            "name": "Switch from slave", "kind": "switch", "org_id": None,
            "primary_address": "192.0.2.13", "backup_address": "192.0.2.14",
            "controller_local_id": None, "ports": ["Gi1/0/1"],
        }], facts=facts, raw=raw,
    )
    first = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    target = dict(first.device_bindings)[switch]
    with closing(receiver._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (target,),
        ).fetchone()[0]
    current_sql = (
        "SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
        "FROM switch_port_current WHERE device_id=? AND address_id=?"
    )
    with closing(receiver._open("dynamic")) as db:
        original = db.execute(current_sql, (target, address_id)).fetchone()
    assert original is not None

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "DELETE FROM switch_port_current WHERE device_id=? AND address_id=?",
            (target, address_id),
        )
    repeat = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    assert not repeat.imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchone() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE switch_port_current SET observed_at_ns=? WHERE device_id=? AND address_id=?",
            (99, target, address_id),
        )
    transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchone() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE switch_port_current SET ports_json=? WHERE device_id=? AND address_id=?",
            ("[]", target, address_id),
        )
    with closing(receiver._open("dynamic")) as db:
        conflict = db.execute(current_sql, (target, address_id)).fetchone()
    assert conflict[4] == facts[0]["observed_at_ns"], conflict
    assert conflict[6] == "[]", conflict
    with pytest.raises(ValueError, match="switch port Current differs"):
        transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
