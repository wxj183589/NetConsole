"""AP connection event evidence from exact, already reconciled native Syslog.

No independent parser or second fact store: the verified Syslog reader supplies
the committed mapping, original payload, parsed H3C radio event and terminal
segment binding. Event-time attribution requires the corresponding typed Static
MAC period and rail placement. MR/AC polling observations are not transitions.
"""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import re

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.v2_history_index_scope import history_epoch_millis, history_epoch_nanos
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.repositories.v2_persistent_rail_placement import read_fit_ap_segment_candidates_at_times
from netconsole.services.local_network_services.v2_syslog_radio_event import APMGR_TRANSITIONS, SyslogRadioEvent

_WMESH_EVENTS={
    "MESH_LINKUP":"LINK_UP",
    "MESH_LINKDOWN":"LINK_DOWN",
    "MESH_ACTIVELINK_SWITCH":"ACTIVE_LINK_SWITCH",
}
_HEX64=re.compile(r"[a-f0-9]{64}")
_MACHINE_LOCATOR=re.compile(r"machine-transfer/[a-f0-9]{16}-[1-9][0-9]{0,18}\.raw")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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
        ordered = sorted(matches, key=lambda match: match[1])
        if any(end is None or end > following[1] for (_, _, end), following in zip(ordered, ordered[1:])):
            return {"status": "AMBIGUOUS"}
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


def _unicast_mac(value: str | None) -> str | None:
    mac = normalize_mac_key(value)
    return mac if mac not in (None, "000000000000") and not int(mac[:2], 16) & 1 else None


def resolve_verified_wmesh_switch_position(site, item: dict, *, vehicle: dict, assignment: dict | None = None) -> dict:
    """Resolve the destination of one verified ACTIVE_LINK_SWITCH at device time."""
    if item["event_kind"] != "ACTIVE_LINK_SWITCH":
        return {"status": "UNKNOWN", "reason": "SWITCH_UNCONFIRMED"}
    if item["origin"] != "NATIVE_CAPTURE":
        return {"status": "UNKNOWN", "reason": "NATIVE_SWITCH_PROVENANCE_UNAVAILABLE"}
    timestamp = reported_wmesh_switch_time_ns(item)
    if timestamp is None:
        return {"status": "UNKNOWN", "reason": "DEVICE_TIME_UNAVAILABLE"}
    if vehicle["status"] == "AMBIGUOUS":
        return {"status": "AMBIGUOUS", "reason": "VEHICLE_ADDRESS_ASSIGNMENT_AMBIGUOUS"}
    if vehicle["status"] != "MATCHED":
        return {"status": "UNKNOWN", "reason": "EVENT_TIME_ASSOCIATIONS_UNAVAILABLE"}
    if assignment is not None and (
        vehicle["vehicle_id"], item["reporter_role_evidence"], vehicle["effective_from"], vehicle["effective_until"],
    ) != (
        encode_id(assignment["vehicle_id"]), assignment["role"], assignment["effective_from"], assignment["effective_until"],
    ):
        return {"status": "UNKNOWN", "reason": "EVENT_TIME_ASSIGNMENT_OUTSIDE_SELECTION"}

    # A legacy single-MAC endpoint reports a Mesh peer. A two-MAC endpoint
    # explicitly provides the destination peer radio in a separate field.
    has_radio = item["peer_radio_mac"] is not None
    mac_kind = "MESH_PEER_RADIO_MAC" if has_radio else "MESH_PEER_MAC"
    mac = _unicast_mac(item["peer_radio_mac"] if has_radio else item["peer_mac"])
    if mac is None:
        return {"status": "UNKNOWN", "reason": "DESTINATION_MESH_MAC_UNAVAILABLE"}

    from netconsole.repositories.v2_persistent_fit_ap_mac_periods import read_fit_ap_mac_periods_at

    candidates = read_fit_ap_mac_periods_at(site, mac_kind=mac_kind, mac=mac, at_ns=timestamp)
    if not candidates:
        return {"status": "UNKNOWN", "reason": "FIT_AP_RADIO_PERIOD_UNAVAILABLE"}
    if len(candidates) != 1:
        return {"status": "AMBIGUOUS", "reason": "FIT_AP_RADIO_AMBIGUOUS"}
    candidate, = candidates

    # Static placements use half-open UTC milliseconds. Flooring a timestamp
    # preserves membership at both boundaries of those stored intervals.
    at = (_EPOCH + timedelta(milliseconds=timestamp // 1_000_000)).isoformat(timespec="milliseconds")
    at = at.replace("+00:00", "Z")
    placements = read_fit_ap_segment_candidates_at_times(site, fit_ap_id=candidate.fit_ap_id, times=(at,))[at]
    if not placements:
        return {"status": "UNKNOWN", "reason": "FIT_AP_SEGMENT_PERIOD_UNAVAILABLE"}
    if len(placements) != 1:
        return {"status": "AMBIGUOUS", "reason": "FIT_AP_SEGMENT_PERIOD_OVERLAP"}
    segment_id, from_station, to_station = placements[0]
    return {
        "status": "MATCHED", "reason": "EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED",
        "vehicle_id": vehicle["vehicle_id"], "fleet_code": vehicle["fleet_code"],
        "ap_device_id": encode_id(candidate.fit_ap_id), "segment_id": encode_id(segment_id),
        "from_station_id": encode_id(from_station), "to_station_id": encode_id(to_station),
        "event_time_ns": str(timestamp), "time_basis": "DEVICE_REPORTED",
        "device_time_with_offset": item["device_time_with_offset"], "received_ns": item["received_ns"],
        "mac_evidence": {
            "period_id": encode_id(candidate.period_id), "ac_id": encode_id(candidate.ac_id),
            "assignment_period": str(candidate.assignment_period),
            "mac_kind": mac_kind, "mac": mac, "physical_mac": candidate.mac, "radio_id": candidate.matched_radio_id,
            "effective_from_ns": str(candidate.effective_from_ns), "effective_until_ns": (
                None if candidate.effective_until_ns is None else str(candidate.effective_until_ns)
            ),
        },
    }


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
