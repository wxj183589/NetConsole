"""Exact persisted switch-port Facts, never the mutable Current projection."""
import json

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import _receipt, verify_switch_port_readback
from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw, read_collection_raw_evidence
from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_facts


def read_exact_switch_port_history(runtime, task, session, receipt_sha256):
    with runtime.hold_site() as (site,root,held),site.transaction_guard():
        item,payload=read_exact_persisted_task_raw(site,task,session,receipt_sha256)
        if item.operation!="SWITCH_PORT_INVENTORY" or item.outcome!="OBSERVED" or item.fact_count is None:
            raise ValueError("only complete native switch port observations have verified Facts")
        locator=f"switch_port_inventory/session-{session}/1.raw"
        if item.raw_locator!=locator:
            raise ValueError("native switch port locator required")
        folder=site.directory/"raw"/"switch_port_inventory"/f"session-{session}"
        _pin_raw_object(root,folder.parent,held,directory=True)
        _pin_raw_object(root,folder,held,directory=True)
        raw,raw_id=_pin_raw_object(root,folder/"1.raw",held)
        receipt,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
        indexed,original,receipt_bytes=read_collection_raw_evidence(site,task)
        if ((raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id) or indexed!=item or original!=payload
            or root.api.read_snapshot(raw,root.api.snapshot_length(raw,4*1024*1024))!=payload
            or root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,4096))!=receipt_bytes):
            raise ValueError("native history Raw evidence differs")
        decoded=json.loads(payload)
        scope=decoded.get("scope") if type(decoded) is dict else None
        if type(scope) is not dict:
            raise ValueError("native history Raw scope invalid")
        target=IntegerSwitchPortCapture(item.site_id,item.source_id,item.generation_id,item.device_id,item.address_id,
                                       scope.get("approved_address"),vendor=scope.get("vendor","H3C"))
        if receipt_bytes!=_receipt(target,session,payload,item.observed_at_ns):
            raise ValueError("native history receipt differs")
        verify_switch_port_readback(site,target,task,session,item.observed_at_ns,payload,item.fact_count)
        facts=read_switch_port_facts(site,task_id=task)
        if not site.active():
            raise ValueError("history lease ended")
        return {"task_id":encode_id(task),"session_id":encode_id(session),
                "device_id":encode_id(item.device_id),"address_id":encode_id(item.address_id),"role":item.role,
                "observed_at_ns":encode_id(item.observed_at_ns),"receipt_sha256":receipt_sha256,
                "captured_address":target.approved_address,"vendor":target.vendor,
                "evidence":"NATIVE_RAW_REPARSED_COMMITTED_FACTS","items":facts["items"]}
