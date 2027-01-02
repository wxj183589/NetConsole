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
from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
from netconsole.repositories.v2_persistent_management_address import change_management_address


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-ac-resource-current"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _native_ac_resource_result(site, source, generation, ac, local_id, stamp):
    site.bind_source_device(SourceDeviceKey(source, generation, local_id), ac)
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='PRIMARY'",
            (ac,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="AC_FIT_AP_RESOURCES", session_id=None,
        source_id=source, generation_id=generation, device_id=ac,
        address_id=address_id, role="PRIMARY", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    items = [{"ap_name": "AP-01", "online": True}]
    payload = f"ac-resource-response-{stamp}\n".encode()
    evidence = sha256(payload).hexdigest()
    publish_fit_ap_resource_snapshot(
        owner, task_id=admission.task_id, session_id=admission.session_id,
        ac_id=ac, address_id=address_id, source_id=source, generation_id=generation,
        observed_at_ns=stamp, evidence=evidence, resources=items,
    )
    locator = f"ac_fit_ap_resources/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    receipt = json.dumps({
        "kind": "ac-fit-ap-resources", "schema": 1,
        "capture": {
            "site_id": site.site_id, "source_id": source, "generation_id": generation,
            "ac_id": ac, "address_id": address_id, "approved_address": address,
            "role": "PRIMARY",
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


def test_duplicate_machine_import_repairs_ac_resource_current_and_rejects_same_time_conflict(isolated):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 509)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 509)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    ac = sender.save_device("AC from slave", kind="ac", primary_address="192.0.2.23")
    _native_ac_resource_result(sender, source, generation, ac, 99, 100)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    facts, raw, selected = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair,
    )
    assert selected and len(facts) == 1
    package = isolated / "exchange" / "ac-resource.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=509, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[{
            "op": "upsert", "local_id": ac, "expected_revision": 0,
            "name": "AC from slave", "kind": "ac", "org_id": None,
            "primary_address": "192.0.2.23", "backup_address": None,
            "controller_local_id": None, "ports": [],
        }], facts=facts, raw=raw,
    )
    first = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    target = dict(first.device_bindings)[ac]
    with closing(receiver._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'",
            (target,),
        ).fetchone()[0]
    current_sql = (
        "SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
        "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?"
    )
    with closing(receiver._open("dynamic")) as db:
        original = db.execute(current_sql, (target, address_id)).fetchone()
    assert original is not None

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "DELETE FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?",
            (target, address_id),
        )
    repeat = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    assert not repeat.imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchone() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE fit_ap_resource_current SET observed_at_ns=? WHERE ac_id=? AND address_id=?",
            (99, target, address_id),
        )
    transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchone() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE fit_ap_resource_current SET resources_json=? WHERE ac_id=? AND address_id=?",
            ("[]", target, address_id),
        )
    with closing(receiver._open("dynamic")) as db:
        conflict = db.execute(current_sql, (target, address_id)).fetchone()
    assert conflict[4] == facts[0]["observed_at_ns"], conflict
    assert conflict[6] == "[]", conflict
    with pytest.raises(ValueError, match="FIT-AP resource Current differs"):
        transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)

    line = receiver.register_organization("Receiver line", "line")
    receiver.register_site_profile("Receiver test site", line)
    receiver.set_syslog_settings()
    change_management_address(receiver, target, role="PRIMARY", expected_address_id=address_id,
                              expected_address="192.0.2.23", replacement_address="192.0.2.24", allow_period_schema=True)
    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute("DELETE FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?", (target, address_id))
    with closing(receiver._open("history")) as history:
        task_id, session_id = history.execute(
            "SELECT task_id,session_id FROM fit_ap_resource_facts WHERE ac_id=? AND address_id=?", (target, address_id),
        ).fetchone()
    transfer._ensure_completed_fit_ap_resource_current(
        receiver, task_id=task_id, session_id=session_id, target=target, address_id=address_id, source_id=source,
        generation_id=generation, stamp=original[4], evidence=original[5], resources=json.loads(original[6]),
    )
    with closing(receiver._open("dynamic")) as db, closing(receiver._open("history")) as history:
        assert db.execute(current_sql, (target, address_id)).fetchone() is None
        assert history.execute("SELECT address_id FROM fit_ap_resource_facts WHERE ac_id=?", (target,)).fetchall() == [(address_id,)]
