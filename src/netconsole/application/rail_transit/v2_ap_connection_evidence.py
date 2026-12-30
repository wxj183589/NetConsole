"""AP connection event evidence from exact, already reconciled native Syslog.

No independent parser or second fact store: the verified Syslog reader supplies
the committed mapping, original payload, parsed H3C radio event and terminal
segment binding. MR/AC polling observations are not transition events. The
current integer Static contract has no authoritative radio/chassis MAC history;
do not equate reported MACs, names, or current LLDP with historical AP identity.
"""
from hashlib import sha256
import re

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.v2_history_index_scope import history_epoch_millis, history_epoch_nanos
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.services.local_network_services.v2_syslog_radio_event import APMGR_TRANSITIONS, SyslogRadioEvent

_WMESH_EVENTS={
    "MESH_LINKUP":"LINK_UP",
    "MESH_LINKDOWN":"LINK_DOWN",
    "MESH_ACTIVELINK_SWITCH":"ACTIVE_LINK_SWITCH",
}
_HEX64=re.compile(r"[a-f0-9]{64}")
_MACHINE_LOCATOR=re.compile(r"machine-transfer/[a-f0-9]{16}-[1-9][0-9]{0,18}\.raw")


def _wire_source(value):
    # Native allocation proofs carry canonical decimal text, peer imports
    # may carry exact integers. Never coerce floats, booleans or other text.
    if type(value) is str:
        if re.fullmatch(r"[1-9][0-9]{0,18}",value) is None:
            raise ValueError("invalid verified Syslog source identity")
        value=int(value)
    return encode_id(require_id(value))


def reported_wmesh_switch_time_ns(item: dict) -> int | None:
    if item["event_kind"] != "ACTIVE_LINK_SWITCH":
        return None
    try:
        reported = history_epoch_nanos(item["device_time_with_offset"])
    except (ValueError, OverflowError):
        return None
    # The raw receiver time bounds a candidate device clock. It does not certify it.
    return reported if reported is not None and 0 <= reported <= int(item["received_ns"]) else None


def resolve_reported_switch_vehicle(assignments, *, reported_ns: int, received_ns: int) -> dict:
    """Require one assignment and address period to cover both observations."""
    matches = []
    for assignment in assignments:
        start = history_epoch_millis(assignment["effective_from"]) * 1_000_000
        finish = assignment["effective_until"]
        end = None if finish is None else history_epoch_millis(finish) * 1_000_000
        if start <= received_ns and (end is None or reported_ns < end):
            matches.append((assignment, start, end))
    if len(matches) != 1:
        return {"status": "UNKNOWN"}
    assignment, start, end = matches[0]
    opened, closed = assignment["address_period"] or (None, None)
    code = assignment["fleet_code"]
    if (not start <= reported_ns <= received_ns or (end is not None and received_ns >= end)
            or opened is None or reported_ns < opened or (closed is not None and received_ns >= closed)
            or type(code) is not str or not code.strip()):
        return {"status": "UNKNOWN"}
    return {
        "status": "MATCHED", "vehicle_id": encode_id(require_id(assignment["vehicle_id"])),
        "fleet_code": code, "effective_from": assignment["effective_from"],
        "effective_until": assignment["effective_until"],
    }


def describe_wmesh_switch_position(item: dict) -> dict[str, str]:
    """Explain which evidence is missing for a location at the reported switch."""
    if item["event_kind"] != "ACTIVE_LINK_SWITCH":
        reason = "SWITCH_UNCONFIRMED"
    elif item["device_time_with_offset"] is None:
        reason = "DEVICE_TIME_UNAVAILABLE"
    elif (radio := normalize_mac_key(item["peer_radio_mac"])) in (None, "000000000000") or int(radio[:2], 16) & 1:
        reason = "PEER_RADIO_UNAVAILABLE"
    elif item.get("reporter_vehicle_location", {}).get("status") != "MATCHED":
        reason = "REPORTER_VEHICLE_UNCONFIRMED"
    elif item.get("reported_switch_vehicle", {}).get("status") == "MATCHED":
        reason = "PEER_RADIO_PERIOD_UNAVAILABLE"
    else:
        reason = "EVENT_TIME_ASSOCIATIONS_UNAVAILABLE"
    return {"status": "UNKNOWN", "reason": reason}


def project_verified_syslog_ap_connection(*,site_id:int,row:tuple,event:SyslogRadioEvent,
        origin:str,original:tuple,bound:CollectionHistoryItem,current_role:str)->dict|None:
    """Project one explicit reported connection event from verified evidence.

    The caller must hold the native reader's exact site/lease and must supply
    its paired result, never unverified payloads or arbitrary user records.
    Recheck the matched identities and payload digest at this boundary, without
    parsing the original a second time. The segment's task/session and the
    raw run/session/stream have distinct identity spaces.
    """
    if type(event) is not SyslogRadioEvent:
        raise ValueError("typed verified radio event required")
    ap_transition = APMGR_TRANSITIONS.get(event.event_type) if event.family == "APMGR" else None
    if ap_transition is not None:
        event_kind, expected_state, _ = ap_transition
    elif event.family == "WMESH" and event.event_type in _WMESH_EVENTS:
        event_kind = _WMESH_EVENTS[event.event_type]
    else:
        return None
    if (type(row) is not tuple or len(row)!=21 or type(bound) is not CollectionHistoryItem
        or bound.site_id!=require_id(site_id) or bound.operation!="SYSLOG" or bound.outcome!="OBSERVED"
        or type(bound.fact_count) is not int or not 1<=bound.fact_count<=64
        or any(value is not None for value in (bound.source_id,bound.generation_id,bound.device_id,bound.address_id,bound.role))
        or row[20]!="MAPPED" or current_role not in ("PRIMARY","BACKUP")
        or row[12]!="PARSED" or event.state not in ("PARSED","PARTIAL","MALFORMED")):
        raise ValueError("verified mapped Syslog connection evidence scope differs")
    raw_session,stream,sequence,run,segment=map(require_id,row[:5])
    device_id,address_id=map(require_id,row[18:20])
    raw_locator=bound.raw_locator
    if (type(raw_locator) is not str or
        (origin=="NATIVE_CAPTURE" and raw_locator!=f"syslog/run-{run}-session-{raw_session}-stream-{stream}/{segment}.raw")
        or (origin=="MACHINE_RETURN" and (_MACHINE_LOCATOR.fullmatch(raw_locator) is None
            or (run,raw_session,stream,segment)!=(bound.session_id,bound.session_id,bound.session_id,1)))
        or origin not in ("NATIVE_CAPTURE","MACHINE_RETURN")):
        raise ValueError("verified Syslog original segment locator differs")
    if (type(row[8]) is not int or not 0<=row[8]<=(1<<63)-1 or type(row[9]) is not int or row[9]<0
        or type(row[10]) is not str or _HEX64.fullmatch(row[10]) is None
        or type(row[11]) is not str or _HEX64.fullmatch(row[11]) is None or row[11]!=bound.raw_receipt_sha256
        or type(original) is not tuple or len(original)!=2 or type(original[0]) is not bytes
        or type(original[1]) is not tuple or len(original[1])!=2
        or len(original[0])!=row[9] or sha256(original[0]).hexdigest()!=row[10]):
        raise ValueError("verified Syslog original payload or receipt differs")
    source_id,generation_id=map(_wire_source,original[1])

    # A reported event with partial or malformed endpoint detail is retained
    # as evidence but cannot assert a transition. A LINK_DOWN does not prove
    # the AP or the device is offline; a switch to a new link is not a train
    # location or per-AP uptime estimate.
    if ap_transition is not None:
        confirmed = (
            event.state == "PARSED"
            and bool(event.ap_name)
            and event.ap_reported_state == expected_state
        )
    else:
        peer = normalize_mac_key(event.peer_mac)
        confirmed = event.state == "PARSED" and peer not in (None, "000000000000")
        if event.event_type == "MESH_ACTIVELINK_SWITCH":
            previous_peer = normalize_mac_key(event.previous_peer_mac)
            confirmed = confirmed and (
                previous_peer not in (None, "000000000000")
                or (event.previous_peer_mac is None and event.old_active_link_missing is True)
            )

    return {
        "site_id":encode_id(site_id),"source_id":source_id,"generation_id":generation_id,
        "device_id":encode_id(device_id),"address_id":encode_id(address_id),
        "current_catalog_role":current_role,"historical_role":None,
        "task_id":encode_id(bound.task_id),"task_session_id":encode_id(bound.session_id),
        "raw_session_id":encode_id(raw_session),"raw_stream_id":encode_id(stream),
        "run_id":encode_id(run),"segment_id":encode_id(segment),"sequence":encode_id(sequence),
        "received_ns":str(row[8]),"reported_time_text":row[16],"device_time_with_offset":row[17],
        "raw_locator":raw_locator,"raw_sha256":row[10],"segment_receipt_sha256":row[11],
        "raw_bytes":row[9],"origin":origin,
        "reported_event_type":event.event_type,"event_kind":event_kind if confirmed else None,
        "ap_name":event.ap_name,"ap_reported_state":event.ap_reported_state,
        "evidence_state":event.state if confirmed or event.state!="PARSED" else "PARTIAL",
        "peer_mac":event.peer_mac,"previous_peer_mac":event.previous_peer_mac,
        "peer_radio_mac":event.peer_radio_mac,"previous_peer_radio_mac":event.previous_peer_radio_mac,
        "old_active_link_missing":event.old_active_link_missing,
        "ap_device_id":None,"previous_ap_device_id":None,
        "ap_identity_state":"UNKNOWN","previous_ap_identity_state":"UNKNOWN",
        "transport":row[5],"source_ip":row[6],"source_port":row[7],
        "reported_rssi":event.reported_rssi,"previous_reported_rssi":event.previous_reported_rssi,
        "interface_name":event.interface_name,"reason_code":event.reason_code,"reason_raw":event.reason_raw,
        "switch_reason_code":event.switch_reason_code,
    }
