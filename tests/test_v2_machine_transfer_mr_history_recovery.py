from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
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
from netconsole.repositories.v2_persistent_mr_mesh_link import IntegerMrMeshTarget, publish_mr_mesh_observations
from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND, parse_native_mr_mesh_rows


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-mr-history"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _site(root, site_id):
    site = foundation.IntegerSite(root, site_id)
    site.directory.mkdir()
    foundation._build_integer_site(site.directory, site_id, include_formal_mr_mesh=True)
    return site


def _native_mr_result(site, source, generation, device, local_device, stamp, terminal):
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (device,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="MR_MESH_LINK", session_id=None, source_id=source,
        generation_id=generation, device_id=device, address_id=address_id,
        role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    payload = (
        f"<MR>{MR_MESH_COMMAND}\n"
        " Peer Name              Peer MAC       RSSI BSSID          Interface         Link state       Online time\n"
        " bc5a-3457-7540         bc5a-3457-755f 51   74ad-cb9d-3321 WLAN-MeshLink694  Active(ax)       00h 36m 52s\n"
        "                        4ce9-e4ef-aae0 30   5cf7-9605-960f WLAN-MeshLink24   Standby(a)       00h 43m 07s\n"
        "<MR>\n"
    ).encode()
    request = IntegerMrMeshTarget(
        site.site_id, SourceDeviceKey(source, generation, local_device),
        device, address_id, "BACKUP",
    )
    records = parse_native_mr_mesh_rows(payload)
    receipt = json.dumps({
        "kind": "mr-mesh-link-command", "schema": 1, "target": asdict(request),
        "address": address, "task_id": admission.task_id, "session_id": admission.session_id,
        "sequence": 1, "command": MR_MESH_COMMAND, "received_ns": stamp,
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")
    locator = f"mr_mesh_link/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    receipt_sha = sha256(receipt).hexdigest()
    rows = tuple(
        (admission.session_id, 1, ordinal, device, address_id, source, generation,
         stamp, *record, receipt_sha)
        for ordinal, record in enumerate(records, 1)
    )
    assert publish_mr_mesh_observations(owner, rows) == len(rows)
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(rows),
        raw_receipt_sha256=receipt_sha,
        raw_file_id=f"{2 * admission.task_id:032x}",
        receipt_file_id=f"{2 * admission.task_id + 1:032x}",
        raw_locator=locator, observed_at_ns=terminal,
    )


def test_duplicate_machine_import_recovers_missing_mr_history_but_rejects_partial(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = _site(isolated / "sender", 511)
    receiver = _site(isolated / "receiver", 511)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    mr = sender.save_device("MR from slave", kind="mr", backup_address="192.0.2.42")
    sender.bind_source_device(SourceDeviceKey(source, generation, 10), mr)
    _native_mr_result(sender, source, generation, mr, 10, 100, 110)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    scope = frozenset({"MR_MESH_LINK"})
    sender_view = _ReadOnlySite(sender.directory, sender.site_id, Event())
    facts, raw, selected = transfer.capture_machine_return_facts(
        sender_view, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair, operations=scope,
    )
    assert selected and len(facts) == 1 and len(facts[0]["items"]) == 2
    package = isolated / "exchange" / "mr-return.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=511, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "upsert", "local_id": mr, "expected_revision": 0,
            "name": "MR from slave", "kind": "mr", "org_id": None,
            "primary_address": None, "backup_address": "192.0.2.42",
            "controller_local_id": None, "ports": [],
        }], facts=facts, raw=raw,
    )
    first = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    target = dict(first.device_bindings)[mr]
    local_task = first.task_bindings[0][1]
    with closing(receiver._open("tasks")) as db:
        local_session = db.execute(
            "SELECT session_id FROM collection_admissions WHERE task_id=?", (local_task,),
        ).fetchone()[0]
    mesh_sql = (
        "SELECT session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,"
        "peer_name,peer_mac,bssid,interface,reported_link_state,reported_rssi,radio_mode,"
        "reported_online_time,receipt_sha256 FROM mr_mesh_link_observations "
        "WHERE session_id=? AND sequence=? ORDER BY ordinal"
    )
    with closing(receiver._open("history")) as db:
        original = db.execute(mesh_sql, (local_session, 1)).fetchall()
        history_index = db.execute(
            "SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index WHERE task_id=?",
            (local_task,),
        ).fetchone()
    assert len(original) == 2

    with closing(receiver._open("history", writable=True)) as db, db:
        db.execute(
            "DELETE FROM mr_mesh_link_observations WHERE session_id=? AND sequence=?",
            (local_session, 1),
        )
    repeat = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    assert not repeat.imported
    with closing(receiver._open("history")) as db:
        assert db.execute(mesh_sql, (local_session, 1)).fetchall() == original
        assert db.execute(
            "SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index WHERE task_id=?",
            (local_task,),
        ).fetchone() == history_index

    with closing(receiver._open("history", writable=True)) as db, db:
        db.execute(
            "DELETE FROM mr_mesh_link_observations WHERE session_id=? AND sequence=? AND ordinal=?",
            (local_session, 1, 1),
        )
    with pytest.raises(ValueError, match="committed observations differ"):
        transfer.import_machine_return(
            receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
        )
    with closing(receiver._open("history")) as db:
        assert len(db.execute(mesh_sql, (local_session, 1)).fetchall()) == 1
