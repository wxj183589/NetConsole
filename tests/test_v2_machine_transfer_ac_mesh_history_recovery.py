from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import parse_native_ac_mesh_rows
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.parsers.h3c.ac.mesh_link_parser import C08_MESH_V9
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget, publish_ac_mesh_observations
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)


def test_duplicate_machine_import_recovers_missing_ac_history_but_rejects_partial(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-ac-history"
    run.mkdir(parents=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    test_file = Path(__file__).resolve()
    check = """
from importlib.abc import MetaPathFinder
from pathlib import Path
import runpy
import sys

legacy = {
    "netconsole.services.ac.mesh_link_v2",
    "netconsole.services.vehicle_mr_online",
}

class RejectLegacyImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in legacy:
            raise AssertionError(f"Unexpected legacy import: {fullname}")

sys.meta_path.insert(0, RejectLegacyImports())
test_file, run = map(Path, sys.argv[1:])
sys.path.insert(0, str(test_file.parents[1] / "src"))
from netconsole.repositories import v2_integer_foundation as foundation

foundation.test_data_root_base = lambda: run.parents[1]
runpy.run_path(str(test_file))["_check_ac_machine_return_recovery"](run)
assert not legacy.intersection(sys.modules)
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(test_file), str(run)],
        capture_output=True, text=True, timeout=30,
    )
    assert child.returncode == 0, child.stdout + child.stderr


def _site(root, site_id):
    site = foundation.IntegerSite(root, site_id)
    site.directory.mkdir()
    foundation._build_integer_site(site.directory, site_id, include_formal_ac_mesh=True)
    return site


def _native_ac_result(site, source, generation, ac, local_ac, stamp, terminal):
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (ac,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="AC_MESH_LINK", session_id=None, source_id=source,
        generation_id=generation, device_id=ac, address_id=address_id,
        role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    payload = (
        "<AC>display wlan mesh-link ap\n"
        "09:22:01\n"
        "AP name : AP-01\n"
        "Peer Name             Peer Mac        Local Mac        Status   RSSI  Rx/Tx\n"
        "MR-02                 0011-2233-4455  6677-8899-aabb  Forwarding -52   123/456\n"
        "<AC>\n"
    ).encode()
    request = IntegerAcMeshTarget(
        site.site_id, SourceDeviceKey(source, generation, local_ac),
        ac, address_id, "BACKUP",
    )
    records = parse_native_ac_mesh_rows(payload)
    receipt = json.dumps({
        "kind": "ac-mesh-link-v9", "schema": 1, "target": asdict(request),
        "address": address, "task_id": admission.task_id, "session_id": admission.session_id,
        "sequence": 1, "command": C08_MESH_V9, "received_ns": stamp,
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")
    locator = f"ac_mesh_link/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    receipt_sha = sha256(receipt).hexdigest()
    rows = tuple(
        (admission.session_id, 1, ordinal, ac, address_id, source, generation,
         stamp, *record, receipt_sha)
        for ordinal, record in enumerate(records, 1)
    )
    assert publish_ac_mesh_observations(owner, rows) == len(rows)
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(rows),
        raw_receipt_sha256=receipt_sha,
        raw_file_id=f"{2 * admission.task_id:032x}",
        receipt_file_id=f"{2 * admission.task_id + 1:032x}",
        raw_locator=locator, observed_at_ns=terminal,
    )


def _check_ac_machine_return_recovery(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = _site(isolated / "sender", 512)
    receiver = _site(isolated / "receiver", 512)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    ac = sender.save_device("AC from slave", kind="ac", backup_address="192.0.2.52")
    sender.bind_source_device(SourceDeviceKey(source, generation, 10), ac)
    _native_ac_result(sender, source, generation, ac, 10, 100, 110)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    scope = frozenset({"AC_MESH_LINK"})
    sender_view = _ReadOnlySite(sender.directory, sender.site_id, Event())
    facts, raw, selected = transfer.capture_machine_return_facts(
        sender_view, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair, operations=scope,
    )
    assert selected and len(facts) == 1 and len(facts[0]["items"]) == 1
    package = isolated / "exchange" / "ac-return.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=512, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "upsert", "local_id": ac, "expected_revision": 0,
            "name": "AC from slave", "kind": "ac", "org_id": None,
            "primary_address": None, "backup_address": "192.0.2.52",
            "controller_local_id": None, "ports": [],
        }], facts=facts, raw=raw,
    )
    first = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    target = dict(first.device_bindings)[ac]
    local_task = first.task_bindings[0][1]
    with closing(receiver._open("tasks")) as db:
        local_session = db.execute(
            "SELECT session_id FROM collection_admissions WHERE task_id=?", (local_task,),
        ).fetchone()[0]
    mesh_sql = (
        "SELECT session_id,sequence,ordinal,ac_id,address_id,source_id,generation_id,received_ns,"
        "device_clock,local_ap_name,peer_name,peer_mac,local_mac,reported_state,rssi,rx_packets,"
        "tx_packets,evidence FROM ac_mesh_link_observations "
        "WHERE session_id=? AND sequence=? ORDER BY ordinal"
    )
    with closing(receiver._open("history")) as db:
        original = db.execute(mesh_sql, (local_session, 1)).fetchall()
        history_index = db.execute(
            "SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index WHERE task_id=?",
            (local_task,),
        ).fetchone()
    assert len(original) == 1
    assert original[0][3] == target

    with closing(receiver._open("history", writable=True)) as db, db:
        db.execute(
            "DELETE FROM ac_mesh_link_observations WHERE session_id=? AND sequence=?",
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
            "UPDATE ac_mesh_link_observations SET rssi=? WHERE session_id=? AND sequence=? AND ordinal=?",
            (-99, local_session, 1, 1),
        )
    with pytest.raises(ValueError, match="response identity conflicts"):
        transfer.import_machine_return(
            receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
        )
    with closing(receiver._open("history")) as db:
        assert db.execute(mesh_sql, (local_session, 1)).fetchone()[14] == -99
