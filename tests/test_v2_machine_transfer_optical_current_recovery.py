from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, read_collection_raw, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "machine-transfer-optical-current"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _native_optical_result(site, source, generation, ac, ap, local_ac, local_ap, stamp, *, assignment_period=0):
    with closing(site._open("static")) as db:
        address_id, address = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (ap,),
        ).fetchone()
    owner = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        owner, operation="FIT_AP_OPTICAL", session_id=None,
        source_id=source, generation_id=generation, device_id=ap,
        address_id=address_id, role="BACKUP", admitted_at_ns=stamp,
    )
    transition_collection_task(owner, admission, expected="ADMITTED", state="RUNNING")
    payload = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    )
    request = IntegerFitApRequest(
        site.site_id, SourceDeviceKey(source, generation, local_ac),
        SourceDeviceKey(source, generation, local_ap), ac, ap, address_id, "BACKUP",
    )
    capture = FitApOpticalCapture(request, admission.session_id, 1)
    receipt = _fit_ap_optical_receipt(capture, address, payload, stamp, assignment_period=assignment_period)
    rows = transfer._optical_return_rows(payload)
    locator = f"fit_ap_optical/session-{admission.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    digest = sha256(receipt).hexdigest()
    _publish_verified_fit_ap_optical(
        owner, tuple(
            (ap, address_id, row["interface"], ac, source, generation, stamp,
             row["rx_dbm"], row["tx_dbm"], row["module_status"], row["optical_status"], digest) for row in rows
        ), assignment_period=assignment_period,
    )
    finish_collection_task(
        owner, admission, outcome="OBSERVED", fact_count=len(rows),
        raw_receipt_sha256=digest,
        raw_file_id=f"{2 * admission.task_id:032x}",
        receipt_file_id=f"{2 * admission.task_id + 1:032x}",
        raw_locator=locator, observed_at_ns=stamp,
    )
    return admission


def _cycle_assignment(site, ap, controller):
    alternative = site.save_device("Alternative AC", kind="ac", primary_address="192.0.2.36")
    replace_fit_ap_controller(site, ap, "FIT-AP from slave", None, alternative, "Alternative AC", None,
                              "192.0.2.36", None, expected_ac_id=controller, expected_assignment_period=0)
    replace_fit_ap_controller(site, ap, "FIT-AP from slave", None, controller, "AC from slave", None,
                              "192.0.2.33", None, expected_ac_id=alternative, expected_assignment_period=1)


@pytest.mark.parametrize("sender_reassigned", [False, True], ids=["legacy-peer", "versioned-peer"])
def test_duplicate_machine_import_repairs_optical_current_and_rejects_same_time_conflict(isolated, sender_reassigned):
    (isolated / "sender").mkdir()
    (isolated / "receiver").mkdir()
    sender = foundation.initialize_integer_site(isolated / "sender", 510)
    receiver = foundation.initialize_integer_site(isolated / "receiver", 510)
    source = sender.register_source("slave")
    generation = sender.enroll_source_generation(source)
    assert source == receiver.register_source("slave")
    assert generation == receiver.enroll_source_generation(source)
    receiver.register_device("host-only", kind="switch")
    ac = sender.save_device("AC from slave", kind="ac", primary_address="192.0.2.33")
    ap = sender.save_device(
        "FIT-AP from slave", kind="fit_ap", primary_address="192.0.2.34", backup_address="192.0.2.35",
    )
    sender.enroll_fit_ap(ap, ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, 78), ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, 79), ap)
    if sender_reassigned:
        _cycle_assignment(sender, ap, ac)
    _native_optical_result(sender, source, generation, ac, ap, 78, 79, 100,
                           assignment_period=2 if sender_reassigned else 0)

    def read_pair(item):
        path = sender.directory / "raw" / item.raw_locator
        return path.read_bytes(), path.with_suffix(".receipt").read_bytes()

    facts, raw, selected = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=[],
        read_raw_pair=read_pair, operations=frozenset({"FIT_AP_OPTICAL"}),
    )
    assert selected and len(facts) == 1
    package = isolated / "exchange" / "optical.zip"
    package.parent.mkdir()
    transfer.export_machine_return(
        package, site_id=510, source_id=source, generation_id=generation,
        base_revision=0, revision=1,
        resources=[
            {
                "op": "upsert", "local_id": ac, "expected_revision": 0,
                "name": "AC from slave", "kind": "ac", "org_id": None,
                "primary_address": "192.0.2.33", "backup_address": None,
                "controller_local_id": None, "ports": [],
            },
            {
                "op": "upsert", "local_id": ap, "expected_revision": 0,
                "name": "FIT-AP from slave", "kind": "fit_ap", "org_id": None,
                "primary_address": "192.0.2.34", "backup_address": "192.0.2.35",
                "controller_local_id": ac, "ports": [],
            },
        ], facts=facts, raw=raw,
    )
    scope = frozenset({"FIT_AP_OPTICAL"})
    first = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    target = dict(first.device_bindings)[ap]
    controller = dict(first.device_bindings)[ac]
    with closing(receiver._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'",
            (target,),
        ).fetchone()[0]
    current_sql = (
        "SELECT fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,"
        "rx_dbm,tx_dbm,evidence FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=?"
    )
    with closing(receiver._open("dynamic")) as db:
        original = db.execute(current_sql, (target, address_id)).fetchall()
    if sender_reassigned:
        assert original == []
        task = first.task_bindings[0][1]
        owner = _ReadOnlySite(receiver.directory, receiver.site_id, Event())
        assert read_collection_raw(owner, task)[1] == next(iter(raw.values()))
        assert not transfer.import_machine_return(
            receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
        ).imported
        with closing(receiver._open("dynamic")) as db:
            assert db.execute(current_sql, (target, address_id)).fetchall() == []
        return
    assert len(original) == 1 and original[0][3] == controller

    interface = original[0][2]
    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "DELETE FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=? AND interface=?",
            (target, address_id, interface),
        )
    repeat = transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    assert not repeat.imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchall() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE fit_ap_optical_current SET observed_at_ns=? "
            "WHERE fit_ap_id=? AND address_id=? AND interface=?",
            (99, target, address_id, interface),
        )
    transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchall() == original

    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute(
            "UPDATE fit_ap_optical_current SET rx_dbm=? "
            "WHERE fit_ap_id=? AND address_id=? AND interface=?",
            (-99.99, target, address_id, interface),
        )
    with pytest.raises(ValueError, match="FIT-AP optical Current differs"):
        transfer.import_machine_return(
            receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
        )

    _cycle_assignment(receiver, target, controller)
    with closing(receiver._open("dynamic", writable=True)) as db, db:
        db.execute("DELETE FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=?", (target, address_id))
    assert not transfer.import_machine_return(
        receiver, package, source_id=source, generation_id=generation, allowed_operations=scope,
    ).imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchall() == []

    _native_optical_result(sender, source, generation, ac, ap, 78, 79, 200)
    next_facts, next_raw, next_selected = transfer.capture_machine_return_facts(
        sender, source_id=source, generation_id=generation, exported_task_ids=list(selected),
        read_raw_pair=read_pair, operations=scope,
    )
    assert next_selected and len(next_facts) == 1
    next_package = package.with_name("late-optical.zip")
    transfer.export_machine_return(
        next_package, site_id=510, source_id=source, generation_id=generation,
        base_revision=1, revision=2, resources=[], facts=next_facts, raw=next_raw,
    )
    owner = _ReadOnlySite(receiver.directory, receiver.site_id, Event())
    assert _publish_verified_fit_ap_optical(owner, ((
        target, address_id, interface, controller, source, generation, 90, -8.75, -6.09, "unknown", "unknown", "d" * 64,
    ),), assignment_period=2)
    with closing(receiver._open("dynamic")) as db:
        fresh = db.execute(current_sql, (target, address_id)).fetchall()
    late = transfer.import_machine_return(
        receiver, next_package, source_id=source, generation_id=generation, allowed_operations=scope,
    )
    assert late.imported and read_collection_raw(owner, late.task_bindings[0][1])[1] == next(iter(next_raw.values()))
    assert not transfer.import_machine_return(
        receiver, next_package, source_id=source, generation_id=generation, allowed_operations=scope,
    ).imported
    with closing(receiver._open("dynamic")) as db:
        assert db.execute(current_sql, (target, address_id)).fetchall() == fresh
