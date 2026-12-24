"""Exact persisted switch observations, never the mutable Current projection."""
from contextlib import contextmanager, closing
from ipaddress import ip_address
import json

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import _receipt, verify_switch_port_readback
from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw, read_collection_raw_evidence
from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_facts


@contextmanager
def _held_native_switch_history(runtime, task, session, receipt_sha256, operation):
    with runtime.hold_site() as (site,root,held),site.transaction_guard():
        item,payload=read_exact_persisted_task_raw(site,task,session,receipt_sha256)
        if item.operation!=operation or item.outcome!="OBSERVED" or item.fact_count is None:
            raise ValueError("only complete native switch observations have verified history")
        domain={"SWITCH_PORT_INVENTORY":"switch_port_inventory","SWITCH_LLDP":"switch_lldp"}[operation]
        locator=f"{domain}/session-{session}/1.raw"
        if item.raw_locator!=locator:
            raise ValueError("native switch locator required")
        folder=site.directory/"raw"/domain/f"session-{session}"
        _pin_raw_object(root,folder.parent,held,directory=True)
        _pin_raw_object(root,folder,held,directory=True)
        raw,raw_id=_pin_raw_object(root,folder/"1.raw",held)
        receipt,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
        indexed,original,receipt_bytes=read_collection_raw_evidence(site,task)
        if ((raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id) or indexed!=item or original!=payload
            or root.api.read_snapshot(raw,root.api.snapshot_length(raw,4*1024*1024))!=payload
            or root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,4096))!=receipt_bytes):
            raise ValueError("native history Raw evidence differs")
        yield site,item,payload,receipt_bytes


def read_exact_switch_port_history(runtime, task, session, receipt_sha256):
    with _held_native_switch_history(runtime,task,session,receipt_sha256,"SWITCH_PORT_INVENTORY") as (site,item,payload,receipt_bytes):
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


def read_exact_switch_lldp_history(runtime, task, session, receipt_sha256):
    from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest
    from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt, _verified_switch_lldp_raw
    with _held_native_switch_history(runtime,task,session,receipt_sha256,"SWITCH_LLDP") as (site,item,payload,body):
        metadata=json.loads(body)
        request_scope=metadata.get("request") if type(metadata) is dict else None
        if type(request_scope) is not dict:
            raise ValueError("native LLDP receipt lacks original request")
        local_id=request_scope.get("local_device_id")
        request=IntegerTracksideSwitchRequest(site.site_id,item.source_id,item.generation_id,local_id,
                                              item.device_id,item.address_id,item.role)
        # Resolve only the historical integer mapping. Do not require a current
        # generation, non-retired device, or equal current address string.
        with closing(site._open("static")) as static:
            if static.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                              (item.source_id,item.generation_id,local_id)).fetchall()!=[(item.device_id,)]:
                raise ValueError("native LLDP historical integer mapping differs")
        address=metadata.get("address")
        if type(address) is not str or "%" in address:
            raise ValueError("native LLDP receipt address invalid")
        canonical=ip_address(address)
        if str(canonical)!=address or canonical.is_unspecified or canonical.is_multicast:
            raise ValueError("native LLDP receipt address invalid")
        vendor=metadata.get("vendor","H3C")
        if body!=_switch_lldp_receipt(request,address,session,payload,item.observed_at_ns,vendor=vendor):
            raise ValueError("native LLDP original receipt differs")
        neighbors=_verified_switch_lldp_raw(payload,vendor)
        if len(neighbors)!=item.fact_count or len(neighbors)>1000 or len(json.dumps(neighbors,ensure_ascii=True))>1024*1024:
            raise ValueError("native LLDP original neighbor count or bound differs")
        if not site.active():
            raise ValueError("history lease ended")
        # LLDP has a Dynamic Current table, not an independent History Facts
        # table. Return original receipt reparse, explicitly distinguish it.
        return {"task_id":encode_id(task),"session_id":encode_id(session),
                "device_id":encode_id(item.device_id),"address_id":encode_id(item.address_id),"role":item.role,
                "observed_at_ns":encode_id(item.observed_at_ns),"receipt_sha256":receipt_sha256,
                "captured_address":address,"vendor":vendor,
                "evidence":"NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS","items":neighbors}
