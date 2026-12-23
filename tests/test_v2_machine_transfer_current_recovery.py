from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest, _verified_lldp_list_reply,
)
from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-current"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _native_lldp_result(site, source, generation, device, local_device, stamp, terminal, payload):
    site.bind_source_device(SourceDeviceKey(source, generation, local_device), device)
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (device,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="SWITCH_LLDP", session_id=None, source_id=source, generation_id=generation,
        device_id=device, address_id=address_id, role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    request = IntegerTracksideSwitchRequest(
        site.site_id, source, generation, local_device, device, address_id, "BACKUP",
    )
    receipt = _switch_lldp_receipt(request, address, admission.session_id, payload, stamp)
    rows = list(_verified_lldp_list_reply(payload.decode()))
    locator = f"switch_lldp/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    digest = sha256(receipt).hexdigest()
    _publish_verified_switch_lldp(
        owner, (device, address_id, source, generation, stamp, digest,
                json.dumps(rows, sort_keys=True, separators=(",", ":"))),
    )
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=digest,
        raw_file_id=f"{2 * admission.task_id:032x}",
        receipt_file_id=f"{2 * admission.task_id + 1:032x}",
        raw_locator=locator, observed_at_ns=terminal,
    )
    return admission


def test_duplicate_machine_import_restores_missing_lldp_current(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 507)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 507)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    switch = sender.save_device(
        "Switch from slave", kind="switch", primary_address="192.0.2.3", backup_address="192.0.2.4",
    )
    payload = (
        b"<TEST-SW>display lldp neighbor-information list\r\n"
        b"Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
        b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n"
        b"<TEST-SW>\r\n"
    )
    _native_lldp_result(sender, source, generation, switch, 77, 100, 110, payload)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    facts, raw, selected = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair, operations=frozenset({"SWITCH_LLDP"}),
    )
    assert selected and len(facts) == 1
    package = isolated / "exchange" / "lldp.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=507, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "upsert", "local_id": switch, "expected_revision": 0,
            "name": "Switch from slave", "kind": "switch", "org_id": None,
            "primary_address": "192.0.2.3", "backup_address": "192.0.2.4",
            "controller_local_id": None, "ports": [],
        }], facts=facts, raw=raw,
    )
    first = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation,
        allowed_operations=frozenset({"SWITCH_LLDP"}),
    )
    target = dict(first.device_bindings)[switch]
    with closing(receiver._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (target,),
        ).fetchone()[0]
    with closing(receiver._open("dynamic")) as db:
        original = db.execute(
            "SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json "
            "FROM switch_lldp_current WHERE device_id=? AND address_id=?",
            (target, address_id),
        ).fetchone()
    assert original is not None
    with closing(receiver._open("dynamic", writable=True)) as db:
        db.execute(
            "DELETE FROM switch_lldp_current WHERE device_id=? AND address_id=?",
            (target, address_id),
        )

    repeat = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation,
        allowed_operations=frozenset({"SWITCH_LLDP"}),
    )
    assert not repeat.imported
    with closing(receiver._open("dynamic")) as db:
        restored = db.execute(
            "SELECT source_id,generation_id,observed_at_ns,evidence,neighbors_json "
            "FROM switch_lldp_current WHERE device_id=? AND address_id=?",
            (target, address_id),
        ).fetchone()
    assert restored == original[2:]
