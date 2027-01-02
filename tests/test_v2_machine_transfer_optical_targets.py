"""A returned optical observation proves BOTH source AP and AC identities."""
from contextlib import closing
from hashlib import sha256
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _fit_ap_optical_receipt
from netconsole.backend.v2_persistent_catalog_child import _import_machine_with_checkpoint_evidence
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, transition_collection_task, finish_collection_task, read_collection_raw,
)
from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest
from test_v2_machine_transfer import isolated, _resource  # noqa: F401


@pytest.mark.parametrize("controller_state",["unmapped", "wrong_kind", "wrong_ap_kind", "retired_controller"])
def test_optical_return_proves_controller_before_any_import_publication(isolated,controller_state):
    (isolated/"sender").mkdir()
    (isolated/"host").mkdir()
    sender=foundation.initialize_integer_site(isolated/"sender",528)
    host=foundation.initialize_integer_site(isolated/"host",528)
    source=sender.register_source("peer")
    generation=sender.enroll_source_generation(source)
    assert source==host.register_source("peer")
    assert generation==host.enroll_source_generation(source)
    ac=sender.save_device("AC",kind="ac",primary_address="192.0.2.11")
    ap=sender.save_device("FIT-AP",kind="fit_ap",primary_address="192.0.2.12",backup_address="192.0.2.13")
    sender.enroll_fit_ap(ap,ac)
    for device in (ac,ap):
        sender.bind_source_device(SourceDeviceKey(source,generation,device),device)
    # Host integer equality alone is not a peer binding or proof of AC kind.
    ac_kind="ac" if controller_state in {"wrong_ap_kind","retired_controller"} else "switch"
    unrelated=host.save_device("existing device",kind=ac_kind,
        primary_address="192.0.2.51" if controller_state=="unmapped" else "192.0.2.11")
    assert unrelated==ac
    host_ap=host.save_device("FIT-AP",kind="switch" if controller_state=="wrong_ap_kind" else "fit_ap",
        primary_address="192.0.2.12",backup_address="192.0.2.13")
    host.bind_source_device(SourceDeviceKey(source,generation,ap),host_ap)
    if controller_state!="unmapped":
        host.bind_source_device(SourceDeviceKey(source,generation,ac),unrelated)
    if controller_state=="retired_controller":
        assert host.retire_managed_device(unrelated)

    owner=_ReadOnlySite(sender.directory,sender.site_id,Event())
    address=transfer._address_id(sender,ap,"BACKUP","192.0.2.13")
    admission=admit_collection_task(owner,operation="FIT_AP_OPTICAL",session_id=None,source_id=source,
        generation_id=generation,device_id=ap,address_id=address,role="BACKUP",admitted_at_ns=100)
    transition_collection_task(owner,admission,expected="ADMITTED",state="RUNNING")
    payload=(b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
             b"Current diagnostic parameters:\r\n"
             b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
             b"43       3.31       6.10     -7.55         -6.09\r\n")
    request=IntegerFitApRequest(sender.site_id,SourceDeviceKey(source,generation,ac),
        SourceDeviceKey(source,generation,ap),ac,ap,address,"BACKUP")
    capture=FitApOpticalCapture(request,admission.session_id,1)
    receipt=_fit_ap_optical_receipt(capture,"192.0.2.13",payload,100)
    locator=f"fit_ap_optical/session-{admission.session_id}/1.raw"
    raw_path=sender.directory/"raw"/locator
    raw_path.parent.mkdir(parents=True)
    raw_path.write_bytes(payload);raw_path.with_suffix(".receipt").write_bytes(receipt)
    receipt_sha=sha256(receipt).hexdigest()
    observations=transfer._optical_return_rows(payload)
    _publish_verified_fit_ap_optical(owner,tuple((ap,address,row["interface"],ac,source,generation,100,
        row["rx_dbm"],row["tx_dbm"],row["module_status"],row["optical_status"],receipt_sha) for row in observations))
    finish_collection_task(owner,admission,outcome="OBSERVED",fact_count=len(observations),raw_receipt_sha256=receipt_sha,
        raw_file_id="1"*32,receipt_file_id="2"*32,raw_locator=locator,observed_at_ns=110)

    def read_pair(item):
        path=sender.directory/"raw"/item.raw_locator
        return path.read_bytes(),path.with_suffix(".receipt").read_bytes()
    facts,raw,selected=transfer.capture_machine_return_facts(sender,source_id=source,generation_id=generation,
        exported_task_ids=[],read_raw_pair=read_pair,operations=frozenset({"FIT_AP_OPTICAL"}))
    assert selected=={admission.task_id} and len(facts)==1
    new=sender.save_device("independent new switch",kind="switch",primary_address="192.0.2.21")
    resources=[_resource(new,"independent new switch","switch","192.0.2.21")]

    def snapshot():
        dumps=[]
        for domain in ("static","dynamic","tasks","history"):
            with closing(host._open(domain)) as db:
                dumps.append(tuple(db.iterdump()))
        return dumps

    def export(path,records,observed,payloads):
        transfer.export_machine_return(path,site_id=528,source_id=source,generation_id=generation,
            base_revision=0,revision=1,resources=records,facts=observed,raw=payloads)
    def apply(path):
        package_id,manifest,_,__,___=transfer._read_package(path)
        return _import_machine_with_checkpoint_evidence(host,path,expected_package_id=package_id,manifest=manifest,
            source_id=source,generation_id=generation,allowed_operations=frozenset({"FIT_AP_OPTICAL"}))
    before=snapshot()
    invalid=isolated/"invalid.zip"
    export(invalid,resources,facts,raw)
    if controller_state=="retired_controller":
        # Real original observation remains history; no claim of current AC
        # availability or relation is generated from the old source capture.
        result=apply(invalid)
        assert result.imported and len(result.task_bindings)==1
        with closing(host._open("dynamic")) as db:
            assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone()==(0,)
        item,body=read_collection_raw(_ReadOnlySite(host.directory,host.site_id,Event()),result.task_bindings[0][1])
        assert item.device_id==host_ap and body==payload
        assert not apply(invalid).imported
        return
    with pytest.raises(ValueError,match="unknown source controller|host AP/controller identities differ"):
        apply(invalid)
    assert snapshot()==before
    ledger=transfer._ledger_path(host)
    assert not ledger.exists() and not ledger.with_name("import-pending.json").exists()
    assert not list(ledger.parent.iterdir())

    corrected=isolated/"corrected.zip"
    if controller_state=="unmapped":
        # Explicitly supplied new AC and AP relationship, not matching a
        # numeric host ID to the unregistered controller.
        resources += [_resource(ac,"AC","ac","192.0.2.11"),
                      {**_resource(ap,"FIT-AP","fit_ap","192.0.2.12",controller=ac),"backup_address":"192.0.2.13"}]
        export(corrected,resources,facts,raw)
        result=apply(corrected)
        assert result.imported and len(result.task_bindings)==1
        mapped=dict(result.device_bindings)
        assert mapped[ac]!=unrelated and mapped[ap]==host_ap
        with closing(host._open("dynamic")) as db:
            assert db.execute("SELECT fit_ap_id,ac_id,rx_dbm FROM fit_ap_optical_current").fetchall()==[(host_ap,mapped[ac],-7.55)]
        item,body=read_collection_raw(_ReadOnlySite(host.directory,host.site_id,Event()),result.task_bindings[0][1])
        assert body==payload and item.device_id==host_ap and item.observed_at_ns==110
        assert not apply(corrected).imported
    else:
        # A genuinely conflicting existing mapping is not silently repaired.
        # The independent valid Static can still be imported at the same
        # revision while the erroneous observation is held for investigation.
        export(corrected,resources,[],{})
        assert apply(corrected).imported
        with closing(host._open("tasks")) as db:
            assert db.execute("SELECT count(*) FROM tasks").fetchone()==(0,)
        assert host.resolve_source_device(SourceDeviceKey(source,generation,ac))==unrelated
