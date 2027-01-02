"""Server-side, bounded vehicle communication quality aggregation.

This module deliberately consumes the already verified V2 History readers.  It
does not create a second fact store and it never turns a missing source into a
negative observation.  The response is a query snapshot: the selected receive
window is fixed and the opaque cursor is valid only for the exact query scope.
"""

from __future__ import annotations

import base64
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
import json
import math
import re
from typing import Any

from fastapi import HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_ap_connection_evidence import project_verified_syslog_ap_connection
from netconsole.backend.v2_ap_connection_history import _MAX_SCAN as _AP_EVENT_PAGE_LIMIT
from netconsole.backend.v2_ap_connection_history import attach_ap_connection_positions
from netconsole.backend.v2_persistent_vehicle_history import _MAX_PAGE as _VEHICLE_HISTORY_PAGE_LIMIT
from netconsole.backend.v2_persistent_vehicle_history import (
    _read_assignment,
    _read_vehicle_history_page,
    _read_vehicle_mr_history_page,
    _read_vehicle_online_mr_round_page,
)
from netconsole.backend.v2_product_runtime_syslog_history import read_held_enrolled_syslog_page
from netconsole.core.v2_history_index_scope import (
    HistoryIndexCursor, history_epoch_millis, history_epoch_nanos, history_utc_millis,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.services.export.export_job import check_export_cancelled


_PATH = "/api/v2/integer/vehicle-quality/cross-source"
_NO_STORE = {"Cache-Control": "no-store"}
_MAX_PAGE = 64
_MAX_EVENTS_PER_SOURCE = 4_000
_MAX_TOTAL_EVENTS = 16_000
_SOURCE_ORDER = {
    "MR": 10,
    "MESH": 20,
    "ONLINE_MR": 30,
    "QUICK_PING": 40,
    "HEARTBEAT": 50,
    "AC_FIT_AP": 60,
    "SYSLOG": 70,
}
_SOURCES = tuple(_SOURCE_ORDER)
_MR_HISTORY_STREAMS = (
    ("MR_MESH_LINK", "MESH"),
    ("MR_MESH_SWITCH_HISTORY", "MR"),
    ("MR_CHANNEL_BUSY", "MR"),
    ("MR_RADIO_STATISTICS", "MR"),
)
_EVENT_ID = re.compile(r"^[a-z0-9_.:-]{1,512}$")
_POSITION_STATUSES = {"MATCHED", "AMBIGUOUS", "UNKNOWN"}


def _wire_time(ns: int) -> str:
    if type(ns) is not int or ns < 0:
        raise ValueError("invalid vehicle quality event time")
    seconds, nanos = divmod(ns, 1_000_000_000)
    moment = datetime.fromtimestamp(seconds, tz=UTC)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{nanos:09d}Z"


def _ns_from_utc(value: str) -> int:
    return history_epoch_millis(value) * 1_000_000


def _cursor_from_probe(value: dict[str, Any]) -> HistoryIndexCursor:
    sequence = int(value["sequence"])
    return HistoryIndexCursor(
        value["received_utc"], require_id(int(value["collection_id"])),
        0 if sequence == 0 else require_id(sequence),
    )


def _source_status(state: str, *, count: int = 0, reason: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"state": state, "count": count}
    if reason:
        result["reason"] = reason[:240]
    return result


def _number(value: Any) -> float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _position_evidence(details: dict[str, Any]) -> dict[str, Any]:
    """Return only event-time location evidence supplied by a verified reader.

    A vehicle/address assignment proves the vehicle identity at receipt time,
    but it does not prove the train's physical AP, station, or section.  The
    latter requires a Radio/BSSID alias with a validity interval.  Do not use
    the current AP index or the vehicle operating range as a fallback.

    A verified reader can supply its reconciled position evidence. Other
    observations retain independently verified vehicle identity or ambiguity.
    """
    supplied = details.get("position_evidence")
    if isinstance(supplied, dict) and supplied.get("status") in _POSITION_STATUSES:
        return dict(supplied)

    location = details.get("vehicle_location")
    if isinstance(location, dict):
        vehicle_status = location.get("status")
        if vehicle_status == "MATCHED":
            result: dict[str, Any] = {
                "status": "UNKNOWN",
                "reason": "EVENT_TIME_RADIO_BSSID_BINDING_UNAVAILABLE",
                "vehicle_identity_status": "MATCHED",
            }
            for key in ("vehicle_id", "fleet_code"):
                if location.get(key) is not None:
                    result[key] = location[key]
            return result
        if vehicle_status in {"AMBIGUOUS", "UNASSIGNED"}:
            return {
                "status": "UNKNOWN",
                "reason": "VEHICLE_ADDRESS_ASSIGNMENT_AMBIGUOUS"
                if vehicle_status == "AMBIGUOUS" else "VEHICLE_ADDRESS_ASSIGNMENT_UNAVAILABLE",
                "vehicle_identity_status": vehicle_status,
            }

    if "ap_identity_state" in details:
        return {
            "status": "UNKNOWN",
            "reason": "AP_EVENT_TIME_RADIO_BSSID_BINDING_UNAVAILABLE",
            "ap_identity_state": details.get("ap_identity_state", "UNKNOWN"),
        }
    return {"status": "UNKNOWN", "reason": "EVENT_TIME_RADIO_BSSID_BINDING_UNAVAILABLE"}


def _event(*, source: str, timestamp_ns: int, event_id: str, event_type: str, state: str,
           details: dict[str, Any], raw_reference: dict[str, Any] | None = None,
           outcome: str | None = None, rtt_ms: float | None = None,
           observations: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    if source not in _SOURCE_ORDER or not _EVENT_ID.fullmatch(event_id):
        raise ValueError("invalid cross-source vehicle quality event identity")
    details = dict(details)
    details.setdefault("position_evidence", _position_evidence(details))
    return {
        "event_id": event_id,
        "source": source,
        "timestamp_ns": str(timestamp_ns),
        "timestamp": _wire_time(timestamp_ns),
        "time_semantic": "receive_time" if source not in {"ONLINE_MR"} else "admission_time",
        "event_type": event_type,
        "state": state,
        "outcome": outcome,
        "rtt_ms": rtt_ms,
        "details": details,
        "observations": list(observations),
        "raw_reference": raw_reference,
    }


def _probe_events(site, root, held, *, site_id: int, launch_id: str, vehicle_id: int,
                  assignment_id: int, kind: str, start: str, before: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = _read_vehicle_history_page(
            site, root, held, site_id=site_id, launch_id=launch_id, vehicle_id=vehicle_id,
            assignment_id=assignment_id, kind=kind, received_from=start, received_before=before,
            cursor=cursor, limit=min(_MAX_PAGE, _MAX_EVENTS_PER_SOURCE - len(events)),
        )
        for item in page["items"]:
            fact = item["fact"]
            received_ns = _ns_from_utc(item["received_utc"])
            ref = item["raw_ref"]
            events.append(_event(
                source=kind, timestamp_ns=received_ns,
                event_id=f"{kind.lower()}:{ref['task_id']}:{ref.get('collection_id')}:{ref.get('sequence', '')}",
                event_type=kind.lower(), state="OBSERVED" if fact["outcome"] == "REPLY" else "NO_REPLY",
                outcome=fact["outcome"], rtt_ms=_number(fact.get("rtt_ms")),
                details={"device_id": str(item["device_id"]), "address_id": str(item["address_id"]),
                         "role": item["role"], "vehicle_location": item["vehicle_location"]},
                raw_reference=ref,
            ))
        if not page["has_more"]:
            return events
        if not page["next_cursor"] or len(events) >= _MAX_EVENTS_PER_SOURCE:
            raise ValueError(f"{kind} vehicle quality source exceeds bounded server read")
        cursor = _cursor_from_probe(page["next_cursor"])


def _mr_event(kind: str, item: dict[str, Any]) -> dict[str, Any]:
    fact = item["fact"]
    ref = item["raw_ref"]
    received_ns = history_epoch_nanos(item["received_utc"])
    if received_ns is None:
        raise ValueError("verified MR event time is unavailable")
    details = {"device_id": str(item["device_id"]), "address_id": str(item["address_id"]),
               "role": item["role"], "vehicle_location": item["vehicle_location"],
               "observation_semantics": fact.get("observation_semantics")}
    if kind == "MR_RADIO_STATISTICS":
        details["radio"] = fact["radio"]
    return _event(
        source="MESH" if kind == "MR_MESH_LINK" else "MR",
        timestamp_ns=received_ns,
        event_id=f"{kind.lower()}:{ref['task_id']}:{ref['collection_id']}:{received_ns}",
        event_type=kind.lower(), state=fact["outcome"], outcome=fact["outcome"],
        details=details,
        observations=tuple(fact.get("observations", ())), raw_reference=ref,
    )


def _mr_events(site, root, *, site_id: int, launch_id: str, vehicle_id: int,
               assignment_id: int, kind: str, start: str, before: str, identity) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = _read_vehicle_mr_history_page(
            site, root, source_id=identity.source_id, generation_id=identity.generation_id,
            site_id=site_id, launch_id=launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
            kind=kind, received_from=start, received_before=before, cursor=cursor,
            limit=min(_VEHICLE_HISTORY_PAGE_LIMIT, _MAX_EVENTS_PER_SOURCE - len(events)),
        )
        events.extend(_mr_event(kind, item) for item in page["items"])
        if not page["has_more"]:
            return events
        if not page["next_cursor"] or len(events) >= _MAX_EVENTS_PER_SOURCE:
            raise ValueError(f"{kind} vehicle quality source exceeds bounded server read")
        cursor = (int(page["next_cursor"]["received_ns"]), require_id(int(page["next_cursor"]["task_id"])))


def _online_events(site, *, launch_id: str, vehicle_id: int, assignment_id: int,
                   start: str, before: str, identity) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = _read_vehicle_online_mr_round_page(
            site, launch_id=launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
            source_id=identity.source_id, generation_id=identity.generation_id,
            start=start, before=before, after=cursor, limit=min(_MAX_PAGE, _MAX_EVENTS_PER_SOURCE - len(events)),
        )
        for item in page["items"]:
            events.append(_event(
                source="ONLINE_MR", timestamp_ns=int(item["admitted_ns"]),
                event_id=f"online-mr:{item['task_id']}:{item['admitted_ns']}",
                event_type="online_mr_round", state=item["outcome"] or "UNKNOWN", outcome=item["outcome"],
                details={"device_id": page["device_id"], "address_id": page["address_id"],
                         "role": page["role"], "round_number": item["round_number"],
                         "session_state": item["session_state"], "vehicle_location": item["vehicle_location"]},
                raw_reference={"kind": "MR_MESH_LINK", "task_id": item["task_id"],
                               "collection_id": item["session_id"],
                               "receipt_sha256": item["raw_receipt_sha256"]} if item["raw_receipt_sha256"] else None,
            ))
        if not page["next_cursor"]:
            return events
        if len(events) >= _MAX_EVENTS_PER_SOURCE:
            raise ValueError("Online MR vehicle quality source exceeds bounded server read")
        cursor = (int(page["next_cursor"]["admitted_ns"]), require_id(int(page["next_cursor"]["task_id"])))


def _read_syslog_vehicle_page(runtime, site, root, *, assignment: dict, start_ns: int, before_ns: int,
                              after, limit: int):
    rows, more, origins, radio, originals, collections = read_held_enrolled_syslog_page(
        runtime, site, root, device_id=assignment["device_id"], address_id=assignment["address_id"],
        received_from_ns=start_ns, received_before_ns=before_ns, after=after, limit=limit,
        include_origins=True, include_radio_events=True, include_original_payloads=True,
        include_collection_evidence=True,
    )
    events: list[dict[str, Any]] = []
    ap_events: list[dict[str, Any]] = []
    ap_page = []
    for row, origin, event, original, bound in zip(rows, origins, radio, originals, collections, strict=True):
        ref = {
            "kind": "SYSLOG", "task_id": str(bound.task_id), "task_session_id": str(bound.session_id),
            "collection_id": str(row[0]), "raw_stream_id": str(row[1]), "sequence": str(row[2]),
            "run_id": str(row[3]), "segment_id": str(row[4]), "origin": origin,
            "source_id": str(original[1][0]), "generation_id": str(original[1][1]),
            "raw_sha256": row[10], "receipt_sha256": row[11], "raw_locator": bound.raw_locator,
        }
        details = {"device_id": str(row[18]), "address_id": str(row[19]), "transport": row[5],
                   "parse_state": row[12], "mapping_state": row[20], "event_type": getattr(event, "event_type", None),
                   "reported_time_text": row[16]}
        syslog_event = _event(
            source="SYSLOG", timestamp_ns=row[8], event_id=f"syslog:{row[0]}:{row[1]}:{row[2]}",
            event_type=str(getattr(event, "event_type", None) or row[12]).lower(),
            state=str(getattr(event, "state", None) or row[12]), details=details,
            raw_reference=ref,
        )
        events.append(syslog_event)
        projected = project_verified_syslog_ap_connection(
            site_id=site.site_id, row=row, event=event, origin=origin,
            original=original, bound=bound, current_role=assignment["role"],
        )
        if projected is not None:
            ap_page.append((projected, row, syslog_event))
    if ap_page:
        attach_ap_connection_positions(site, [(projected, row) for projected, row, _ in ap_page], assignment=assignment)
    for projected, row, syslog_event in ap_page:
        if "position_evidence" in projected:
            syslog_event["details"]["position_evidence"] = projected["position_evidence"]
        ap_events.append(_event(
            source="AC_FIT_AP", timestamp_ns=row[8],
            event_id=f"ap:{row[0]}:{row[1]}:{row[2]}",
            event_type=str(projected.get("reported_event_type") or "ap_event").lower(),
            state=str(projected.get("evidence_state") or "UNKNOWN"),
            details=projected, raw_reference=syslog_event["raw_reference"],
        ))
    if more and not rows:
        raise ValueError("Syslog vehicle quality continuation is empty")
    next_raw = (rows[-1][8], rows[-1][0], rows[-1][1], rows[-1][2]) if more else None
    return events, ap_events, next_raw


def _syslog_events(runtime, site, root, *, assignment: dict, start_ns: int,
                   before_ns: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    ap_events: list[dict[str, Any]] = []
    after = None
    while True:
        syslog_page, ap_page, after = _read_syslog_vehicle_page(
            runtime, site, root, assignment=assignment, start_ns=start_ns, before_ns=before_ns,
            after=after, limit=_AP_EVENT_PAGE_LIMIT,
        )
        events.extend(syslog_page)
        ap_events.extend(ap_page)
        if after is None:
            return events, ap_events
        if len(events) >= _MAX_EVENTS_PER_SOURCE:
            raise ValueError("Syslog vehicle quality source exceeds bounded server read")


def _sort_key(row: dict[str, Any]) -> tuple[int, int, str]:
    stream, position = _event_stream_cursor(row)
    # At equal times, preserve each native stream's numeric cursor order.
    ids = (str(position[key] or 0).zfill(19) for key in ("collection_id", "stream_id", "sequence", "task_id")
           if key in position)
    native_order = ":".join((stream.lower(), *ids, row["event_id"]))
    return int(row["timestamp_ns"]), _SOURCE_ORDER[row["source"]], native_order


def _stats(events: list[dict[str, Any]], start_ns: int, before_ns: int) -> dict[str, Any]:
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in events:
        by_source[row["source"]].append(row)
    result: dict[str, Any] = {}
    for source in _SOURCES:
        rows = by_source.get(source, [])
        position_counts = Counter(
            str((row.get("details") or {}).get("position_evidence", {}).get("status", "UNKNOWN"))
            for row in rows
        )
        rtts = sorted(row["rtt_ms"] for row in rows if row["rtt_ms"] is not None)
        metric_values: dict[str, list[float]] = defaultdict(list)
        for row in rows:
            for observation in row.get("observations", ()):
                if not isinstance(observation, dict):
                    continue
                for name in ("rssi", "tx_busy", "rx_busy", "tx_throughput", "rx_throughput", "throughput"):
                    value = _number(observation.get(name))
                    if value is not None:
                        metric_values[name].append(value)
        replies = sum(row.get("outcome") == "REPLY" for row in rows)
        no_replies = sum(row.get("outcome") == "NO_REPLY" for row in rows)
        known = replies + no_replies
        observed = sum(row.get("outcome") in {"OBSERVED", "REPLY"} for row in rows)
        result[source] = {
            "count": len(rows), "valid_observations": known or observed,
            "replies": replies, "no_replies": no_replies,
            "unknown": sum(row.get("state") in {"UNKNOWN", "UNAVAILABLE"} for row in rows),
            "error": sum(row.get("state") in {"FAILED", "ERROR"} for row in rows),
            "rtt_count": len(rtts),
            "rtt_min_ms": min(rtts) if rtts else None,
            "rtt_avg_ms": sum(rtts) / len(rtts) if rtts else None,
            "rtt_p95_ms": rtts[max(0, math.ceil(len(rtts) * .95) - 1)] if rtts else None,
            "rtt_max_ms": max(rtts) if rtts else None,
            "metrics": {name: {"count": len(values), "min": min(values),
                               "avg": sum(values) / len(values), "max": max(values)}
                        for name, values in metric_values.items()},
            "coverage_minutes": len({int(row["timestamp_ns"]) // 60_000_000_000 for row in rows}),
            # Match coverage_minutes: intersecting UTC buckets, with an exclusive upper bound.
            "window_minutes": max(0, (before_ns - 1) // 60_000_000_000 - start_ns // 60_000_000_000 + 1)
            if before_ns > start_ns else 0,
            "first_timestamp": rows[0]["timestamp"] if rows else None,
            "last_timestamp": rows[-1]["timestamp"] if rows else None,
            "status": "AVAILABLE",
            "position_evidence": {
                "matched": position_counts.get("MATCHED", 0),
                "ambiguous": position_counts.get("AMBIGUOUS", 0),
                "unknown": position_counts.get("UNKNOWN", 0),
            },
        }
    return result


def _scope_digest(*, site_id: int, launch_id: str, vehicle_id: int, assignment_id: int,
                  start: str, before: str, sources: tuple[str, ...]) -> str:
    value = json.dumps([site_id, launch_id, vehicle_id, assignment_id, start, before, sources], separators=(",", ":"))
    return sha256(value.encode()).hexdigest()[:32]


def encode_global_cursor(scope_digest: str, key: tuple[int, int, str],
                        source_cursors: dict[str, dict[str, Any]] | None = None) -> str:
    payload_value: dict[str, Any] = {
        "scope": scope_digest, "timestamp_ns": str(key[0]), "source_order": key[1], "event_id": key[2],
    }
    if source_cursors:
        payload_value["source_cursors"] = source_cursors
    payload = json.dumps(payload_value, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_global_cursor_state(value: str, scope_digest: str) -> tuple[tuple[int, int, str], dict[str, dict[str, Any]]]:
    if type(value) is not str or len(value) > 8192:
        raise ValueError("invalid cross-source vehicle quality cursor")
    try:
        payload = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        key = (int(payload["timestamp_ns"]), int(payload["source_order"]), payload["event_id"])
        source_cursors = payload.get("source_cursors", {})
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise ValueError("invalid cross-source vehicle quality cursor") from None
    if (payload.get("scope") != scope_digest or key[1] not in _SOURCE_ORDER.values()
            or not _EVENT_ID.fullmatch(key[2]) or not isinstance(source_cursors, dict)):
        raise ValueError("cross-source vehicle quality cursor scope differs")
    if len(source_cursors) > len(_SOURCE_ORDER) + 3:
        raise ValueError("cross-source vehicle quality cursor has too many source positions")
    for stream, position in source_cursors.items():
        if (not isinstance(stream, str) or len(stream) > 80 or not isinstance(position, dict)
                or not isinstance(position.get("kind"), str)):
            raise ValueError("invalid cross-source vehicle quality source cursor")
    return key, source_cursors


def decode_global_cursor(value: str, scope_digest: str) -> tuple[int, int, str]:
    return _decode_global_cursor_state(value, scope_digest)[0]


def _event_stream_cursor(event: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return the exact native cursor position represented by one event.

    The cursor is deliberately per native History stream. MR has multiple
    event kinds and Syslog also backs the AP projection, so one cursor for the
    public source name would be insufficient to avoid skipping a same-row
    event on the next page.
    """
    source = event["source"]
    reference = event.get("raw_reference") or {}
    if source in {"QUICK_PING", "HEARTBEAT"}:
        return source, {
            "kind": "probe", "received_utc": event["timestamp"][:23] + "Z",
            "collection_id": reference.get("collection_id"), "sequence": reference.get("sequence", 0),
        }
    if source in {"MR", "MESH"}:
        kind = str(reference.get("kind") or "")
        return f"{source}:{kind}", {
            "kind": "mr", "received_ns": event["timestamp_ns"], "task_id": reference.get("task_id"),
        }
    if source == "ONLINE_MR":
        task_id = reference.get("task_id")
        if task_id is None:
            parts = event["event_id"].split(":")
            if len(parts) == 3:
                task_id = parts[1]
        return source, {
            "kind": "online", "admitted_ns": event["timestamp_ns"], "task_id": task_id,
        }
    if source in {"SYSLOG", "AC_FIT_AP"}:
        parts = event["event_id"].split(":")
        if len(parts) != 4 or parts[0] not in {"syslog", "ap"}:
            raise ValueError("invalid Syslog vehicle quality event identity")
        return source, {
            "kind": "syslog", "timestamp_ns": event["timestamp_ns"],
            "collection_id": parts[1], "stream_id": parts[2], "sequence": parts[3],
        }
    raise ValueError("unsupported cross-source vehicle quality stream")


def _with_stream_cursor(event: dict[str, Any]) -> dict[str, Any]:
    stream, position = _event_stream_cursor(event)
    event["_stream_key"] = stream
    event["_source_cursor"] = position
    return event


def _public_event(event: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in event.items() if not key.startswith("_")}


def _probe_events_page(site, root, held, *, site_id: int, launch_id: str, vehicle_id: int,
                       assignment_id: int, kind: str, start: str, before: str,
                       source_cursor: dict[str, Any] | None, limit: int) -> tuple[list[dict[str, Any]], bool]:
    cursor = _cursor_from_probe(source_cursor) if source_cursor is not None else None
    page = _read_vehicle_history_page(
        site, root, held, site_id=site_id, launch_id=launch_id, vehicle_id=vehicle_id,
        assignment_id=assignment_id, kind=kind, received_from=start, received_before=before,
        cursor=cursor, limit=limit,
    )
    events: list[dict[str, Any]] = []
    for item in page["items"]:
        fact = item["fact"]
        ref = item["raw_ref"]
        events.append(_with_stream_cursor(_event(
            source=kind, timestamp_ns=_ns_from_utc(item["received_utc"]),
            event_id=f"{kind.lower()}:{ref['task_id']}:{ref.get('collection_id')}:{ref.get('sequence', '')}",
            event_type=kind.lower(), state="OBSERVED" if fact["outcome"] == "REPLY" else "NO_REPLY",
            outcome=fact["outcome"], rtt_ms=_number(fact.get("rtt_ms")),
            details={"device_id": str(item["device_id"]), "address_id": str(item["address_id"]),
                     "role": item["role"], "vehicle_location": item["vehicle_location"]},
            raw_reference=ref,
        )))
    return events, page["has_more"]


def _mr_events_page(site, root, *, site_id: int, launch_id: str, vehicle_id: int,
                    assignment_id: int, kind: str, start: str, before: str, identity,
                    source_cursor: dict[str, Any] | None, limit: int) -> tuple[list[dict[str, Any]], bool]:
    cursor = None if source_cursor is None else (
        int(source_cursor["received_ns"]), require_id(int(source_cursor["task_id"])),
    )
    events: list[dict[str, Any]] = []
    while True:
        page = _read_vehicle_mr_history_page(
            site, root, source_id=identity.source_id, generation_id=identity.generation_id,
            site_id=site_id, launch_id=launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
            kind=kind, received_from=start, received_before=before, cursor=cursor,
            limit=min(_VEHICLE_HISTORY_PAGE_LIMIT, limit - len(events)),
        )
        events.extend(_with_stream_cursor(_mr_event(kind, item)) for item in page["items"])
        if not page["has_more"] or len(events) == limit:
            return events, page["has_more"]
        if not page["items"] or not page["next_cursor"]:
            raise ValueError("MR vehicle quality continuation is empty")
        cursor = (int(page["next_cursor"]["received_ns"]), require_id(int(page["next_cursor"]["task_id"])))


def _online_events_page(site, *, launch_id: str, vehicle_id: int, assignment_id: int,
                        start: str, before: str, identity, source_cursor: dict[str, Any] | None,
                        limit: int) -> tuple[list[dict[str, Any]], bool]:
    cursor = None if source_cursor is None else (
        int(source_cursor["admitted_ns"]), require_id(int(source_cursor["task_id"])),
    )
    page = _read_vehicle_online_mr_round_page(
        site, launch_id=launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
        source_id=identity.source_id, generation_id=identity.generation_id,
        start=start, before=before, after=cursor, limit=limit,
    )
    events: list[dict[str, Any]] = []
    for item in page["items"]:
        events.append(_with_stream_cursor(_event(
            source="ONLINE_MR", timestamp_ns=int(item["admitted_ns"]),
            event_id=f"online-mr:{item['task_id']}:{item['admitted_ns']}",
            event_type="online_mr_round", state=item["outcome"] or "UNKNOWN", outcome=item["outcome"],
            details={"device_id": page["device_id"], "address_id": page["address_id"],
                     "role": page["role"], "round_number": item["round_number"],
                     "session_state": item["session_state"], "vehicle_location": item["vehicle_location"]},
            raw_reference={"kind": "MR_MESH_LINK", "task_id": item["task_id"],
                           "collection_id": item["session_id"],
                           "receipt_sha256": item["raw_receipt_sha256"]} if item["raw_receipt_sha256"] else None,
        )))
    return events, bool(page["next_cursor"])


def _syslog_events_page(runtime, site, root, *, assignment: dict, start_ns: int, before_ns: int,
                        source: str, source_cursor: dict[str, Any] | None,
                        limit: int) -> tuple[list[dict[str, Any]], bool]:
    if start_ns >= before_ns:
        return [], False
    after = None if source_cursor is None else (
        int(source_cursor["timestamp_ns"]), require_id(int(source_cursor["collection_id"])),
        require_id(int(source_cursor["stream_id"])), require_id(int(source_cursor["sequence"])),
    )
    events: list[dict[str, Any]] = []
    remaining = _MAX_EVENTS_PER_SOURCE
    while remaining:
        syslog_page, ap_page, after = _read_syslog_vehicle_page(
            runtime, site, root, assignment=assignment, start_ns=start_ns, before_ns=before_ns,
            after=after, limit=min(_AP_EVENT_PAGE_LIMIT, limit - len(events), remaining),
        )
        remaining -= len(syslog_page)
        selected = syslog_page if source == "SYSLOG" else ap_page
        events.extend(_with_stream_cursor(event) for event in selected)
        if after is None or len(events) == limit:
            return events, after is not None
    raise ValueError("Syslog vehicle quality continuation exceeds bounded server read")


def _read_all(runtime, *, vehicle_id: int, assignment_id: int, start: str, before: str,
              selected: tuple[str, ...], expected_assignment: dict | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    site_id = require_id(runtime.enrollment.site_id)
    with runtime.hold_site() as (site, root, held), ExitStack() as local_source:
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)

        def verify_assignment():
            if expected_assignment is not None:
                current = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
                if current is None or any(
                    assignment[key] != value or current[key] != value for key, value in expected_assignment.items()
                ):
                    raise ValueError("车辆地址分配已变化，请重新选择")

        verify_assignment()
        statuses = {source: _source_status("UNAVAILABLE", reason="source not selected") for source in _SOURCES}
        events: list[dict[str, Any]] = []
        failures: dict[str, str] = {}

        def add(source: str, callback):
            if source not in selected:
                return
            verify_assignment()
            try:
                rows = callback()
                events.extend(rows)
                statuses[source] = _source_status("AVAILABLE", count=statuses[source]["count"] + len(rows))
            except (OSError, RuntimeError, TypeError, ValueError, LookupError, PermissionError) as error:
                failures[source] = type(error).__name__
            # Identity drift invalidates the report, not merely this source.
            verify_assignment()

        try:
            identity = local_source.enter_context(runtime.hold_local_source(site))
        except PermissionError:
            identity = None
            for source in ("MR", "MESH", "ONLINE_MR"):
                if source in selected:
                    statuses[source] = _source_status("UNAVAILABLE", reason="local source unavailable")
        for kind, source in _MR_HISTORY_STREAMS:
            if source in selected and identity is not None:
                add(source, lambda kind=kind: _mr_events(site, root, site_id=site_id, launch_id=runtime.launch_id,
                    vehicle_id=vehicle_id, assignment_id=assignment_id, kind=kind, start=start, before=before,
                    identity=identity))
        add("QUICK_PING", lambda: _probe_events(site, root, held, site_id=site_id, launch_id=runtime.launch_id,
            vehicle_id=vehicle_id, assignment_id=assignment_id, kind="QUICK_PING", start=start, before=before))
        add("HEARTBEAT", lambda: _probe_events(site, root, held, site_id=site_id, launch_id=runtime.launch_id,
            vehicle_id=vehicle_id, assignment_id=assignment_id, kind="HEARTBEAT", start=start, before=before))
        if identity is not None and "ONLINE_MR" in selected:
            add("ONLINE_MR", lambda: _online_events(site, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                assignment_id=assignment_id, start=start, before=before, identity=identity))
        if "SYSLOG" in selected or "AC_FIT_AP" in selected:
            lower = max(start, assignment["effective_from"])
            upper = min(before, assignment["effective_until"] or before)
            syslog, ap = ([], [])
            verify_assignment()
            try:
                if lower < upper:
                    syslog, ap = _syslog_events(runtime, site, root, assignment=assignment,
                        start_ns=_ns_from_utc(lower), before_ns=_ns_from_utc(upper))
                for source, rows in (("SYSLOG", syslog), ("AC_FIT_AP", ap)):
                    if source in selected:
                        events.extend(rows)
                        statuses[source] = _source_status("AVAILABLE", count=len(rows))
            except (OSError, RuntimeError, TypeError, ValueError, LookupError, PermissionError) as error:
                for source in ("SYSLOG", "AC_FIT_AP"):
                    if source in selected:
                        statuses[source] = _source_status("UNAVAILABLE", reason=type(error).__name__)
            verify_assignment()
        for source, reason in failures.items():
            statuses[source] = _source_status("UNAVAILABLE", count=statuses[source]["count"], reason=reason)
        events.sort(key=_sort_key)
        if len(events) > _MAX_TOTAL_EVENTS:
            raise ValueError("cross-source vehicle quality query exceeds bounded event limit")
        for event in events:
            _with_stream_cursor(event)
        verify_assignment()
        return events, statuses


def _read_bounded_page(runtime, *, vehicle_id: int, assignment_id: int, start: str, before: str,
                       selected: tuple[str, ...], source_cursors: dict[str, dict[str, Any]],
                       limit: int) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    """Read only the next bounded slice from each native History stream.

    The first page still performs the complete range read for authoritative
    statistics.  Continuation pages carry one exact native cursor per stream
    and use a small k-way merge, so they do not re-read or re-sort the range
    already returned.  Syslog and its AP projection intentionally have
    separate positions because one Raw row can yield two ordered events.
    """
    site_id = require_id(runtime.enrollment.site_id)
    page_limit = min(_MAX_PAGE, limit + 1)
    statuses = {source: _source_status("UNAVAILABLE", reason="source not selected") for source in _SOURCES}
    stream_rows: list[tuple[str, list[dict[str, Any]], bool]] = []
    counts: Counter[str] = Counter()
    failures: dict[str, str] = {}

    with runtime.hold_site() as (site, root, held):
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)

        def add(source: str, stream: str, callback) -> None:
            if source not in selected:
                return
            try:
                rows, more = callback()
                stream_rows.append((stream, rows, more))
                counts[source] += len(rows)
            except (OSError, RuntimeError, TypeError, ValueError, LookupError, PermissionError) as error:
                failures[source] = type(error).__name__

        identity = None
        try:
            local_source = runtime.hold_local_source(site)
            identity = local_source.__enter__()
        except PermissionError:
            identity = None
            for source in ("MR", "MESH", "ONLINE_MR"):
                if source in selected:
                    failures[source] = "local source unavailable"
        try:
            if identity is not None:
                for kind, source in _MR_HISTORY_STREAMS:
                    stream = f"{source}:{kind}"
                    add(source, stream, lambda kind=kind, stream=stream: _mr_events_page(
                        site, root, site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                        assignment_id=assignment_id, kind=kind, start=start, before=before,
                        identity=identity, source_cursor=source_cursors.get(stream), limit=page_limit,
                    ))
            add("QUICK_PING", "QUICK_PING", lambda: _probe_events_page(
                site, root, held, site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                assignment_id=assignment_id, kind="QUICK_PING", start=start, before=before,
                source_cursor=source_cursors.get("QUICK_PING"), limit=page_limit,
            ))
            add("HEARTBEAT", "HEARTBEAT", lambda: _probe_events_page(
                site, root, held, site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                assignment_id=assignment_id, kind="HEARTBEAT", start=start, before=before,
                source_cursor=source_cursors.get("HEARTBEAT"), limit=page_limit,
            ))
            if identity is not None:
                add("ONLINE_MR", "ONLINE_MR", lambda: _online_events_page(
                    site, launch_id=runtime.launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
                    start=start, before=before, identity=identity,
                    source_cursor=source_cursors.get("ONLINE_MR"), limit=page_limit,
                ))
            start_ns = _ns_from_utc(max(start, assignment["effective_from"]))
            before_ns = _ns_from_utc(min(before, assignment["effective_until"] or before))
            add("SYSLOG", "SYSLOG", lambda: _syslog_events_page(
                runtime, site, root, assignment=assignment, start_ns=start_ns, before_ns=before_ns,
                source="SYSLOG", source_cursor=source_cursors.get("SYSLOG"), limit=page_limit,
            ))
            add("AC_FIT_AP", "AC_FIT_AP", lambda: _syslog_events_page(
                runtime, site, root, assignment=assignment, start_ns=start_ns, before_ns=before_ns,
                source="AC_FIT_AP", source_cursor=source_cursors.get("AC_FIT_AP"), limit=page_limit,
            ))
        finally:
            if identity is not None:
                local_source.__exit__(None, None, None)

    for source in selected:
        statuses[source] = _source_status(
            "UNAVAILABLE" if source in failures else "AVAILABLE",
            count=counts[source], reason=failures.get(source),
        )
    merged: list[dict[str, Any]] = []
    more = False
    for _stream, rows, stream_more in stream_rows:
        merged.extend(rows)
        more = more or stream_more
    merged.sort(key=_sort_key)
    has_more = len(merged) > limit or (more and bool(merged))
    return merged[:limit], statuses, has_more


def query_cross_source_vehicle_quality(runtime, *, vehicle_id: int, assignment_id: int,
                                       received_from: str, received_before: str, limit: int = 32,
                                       after: str | None = None, sources: tuple[str, ...] = _SOURCES,
                                       include_stats: bool = True) -> dict[str, Any]:
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (start != received_from or before != received_before or start >= before
            or history_epoch_millis(before) - history_epoch_millis(start) > 31 * 86_400_000):
        raise ValueError("canonical bounded cross-source vehicle quality window required")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE or not sources or any(source not in _SOURCES for source in sources):
        raise ValueError("invalid cross-source vehicle quality page")
    sources = tuple(dict.fromkeys(sources))
    scope = _scope_digest(site_id=runtime.enrollment.site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                          assignment_id=assignment_id, start=start, before=before, sources=sources)
    key: tuple[int, int, str] | None = None
    source_cursors: dict[str, dict[str, Any]] = {}
    if after:
        key, source_cursors = _decode_global_cursor_state(after, scope)

    bounded_continuation = bool(after and source_cursors and not include_stats)
    if bounded_continuation:
        page, statuses, has_more = _read_bounded_page(
            runtime, vehicle_id=vehicle_id, assignment_id=assignment_id, start=start, before=before,
            selected=sources, source_cursors=source_cursors, limit=limit,
        )
        full_stats = None
    else:
        events, statuses = _read_all(runtime, vehicle_id=vehicle_id, assignment_id=assignment_id,
                                     start=start, before=before, selected=sources)
        full_stats = _stats(events, _ns_from_utc(start), _ns_from_utc(before)) if include_stats else None
        if key is not None:
            events = [row for row in events if _sort_key(row) > key]
        page = events[:limit]
        has_more = len(events) > limit

    next_cursors = dict(source_cursors)
    for row in page:
        stream = row.get("_stream_key")
        position = row.get("_source_cursor")
        if isinstance(stream, str) and isinstance(position, dict):
            next_cursors[stream] = position
    next_cursor = encode_global_cursor(scope, _sort_key(page[-1]), next_cursors) if has_more and page else None
    return {
        "model": "netconsole-v2-cross-source-vehicle-quality",
        "schema_version": 1, "site_id": encode_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id,
        "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
        "received_from": start, "received_before": before,
        "sources": list(sources), "source_status": statuses, "stats": full_stats,
        "stats_complete": full_stats is not None,
        "time_basis": "ORIGINAL_EVENT_OR_RECEIVE_TIME_BEFORE_EXCLUSIVE",
        "snapshot": "FIXED_QUERY_SCOPE_APPEND_ONLY_HISTORY",
        "events": [_public_event(row) for row in page], "has_more": next_cursor is not None, "next_cursor": next_cursor,
    }


def prepare_cross_source_snapshot(runtime, snapshot_path, *, vehicle_id: int, assignment_id: int,
                                  received_from: str, received_before: str,
                                  expected_assignment: dict | None = None, should_cancel=None) -> str:
    """Freeze the complete bounded cross-source query for the Export Worker."""
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (start != received_from or before != received_before or start >= before
            or history_epoch_millis(before) - history_epoch_millis(start) > 31 * 86_400_000):
        raise ValueError("canonical bounded cross-source vehicle quality window required")
    if not snapshot_path.is_absolute():
        raise ValueError("cross-source vehicle quality snapshot path must be absolute")
    check_export_cancelled(should_cancel)
    events, statuses = _read_all(runtime, vehicle_id=vehicle_id, assignment_id=assignment_id,
                                 start=start, before=before, selected=_SOURCES, expected_assignment=expected_assignment)
    if len(events) > 10_000:
        raise ValueError("cross-source vehicle quality export exceeds 10000 events; narrow the time window")
    stats = _stats(events, _ns_from_utc(start), _ns_from_utc(before))
    payload = json.dumps({
        "selection": {"site_id": require_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id,
                      "vehicle_id": vehicle_id, "assignment_id": assignment_id, "kind": "CROSS_SOURCE",
                      "received_from": start, "received_before": before},
        "window": {"received_from": start, "received_before": before,
                   "frozen_at": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")},
        "source_status": statuses, "stats": stats, "rows": [_public_event(event) for event in events],
    }, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > 16 * 1024 * 1024:
        raise ValueError("cross-source vehicle quality report exceeds 16 MiB")
    created = False
    try:
        with snapshot_path.open("xb") as output:
            created = True
            output.write(payload)
        check_export_cancelled(should_cancel)
    except BaseException:
        if created:
            snapshot_path.unlink(missing_ok=True)
        raise
    return sha256(payload).hexdigest()


def query_vehicle_role_window(runtime, *, vehicle_id: int, role: str, received_from: str,
                              received_before: str, limit: int = 32, after: str | None = None,
                              sources: tuple[str, ...] = _SOURCES, include_stats: bool = False):
    """Merge at most eight concurrent assignment views without rescanning their past pages."""
    from netconsole.repositories.v2_persistent_rail_base_data import read_vehicle_role_window_assignments

    require_id(vehicle_id)
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if ((start, before) != (received_from, received_before) or start >= before
            or history_epoch_millis(before) - history_epoch_millis(start) > 31 * 86_400_000
            or role not in {"PRIMARY", "BACKUP"} or type(limit) is not int or not 1 <= limit <= _MAX_PAGE
            or not sources or any(source not in _SOURCES for source in sources)):
        raise ValueError("exact bounded vehicle role window required")
    sources = tuple(dict.fromkeys(sources))

    def manifest():
        with runtime.hold_site() as (site, _, __):
            return read_vehicle_role_window_assignments(site, vehicle_id=vehicle_id, role=role, start=start, before=before)

    assignments = manifest()
    scope = sha256(json.dumps(["role-window-v2", runtime.enrollment.site_id, runtime.launch_id,
                              vehicle_id, role, start, before, sources, assignments],
                             sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    positions = {}
    boundary = None
    returned_counts = Counter()
    if after is not None:
        if type(after) is not str or len(after) > 32768:
            raise ValueError("role window cursor exceeds bound")
        try:
            cursor = json.loads(base64.urlsafe_b64decode(after + "=" * (-len(after) % 4)))
            if set(cursor) != {"scope", "positions", "counts", "boundary"} or cursor["scope"] != scope:
                raise ValueError("role window cursor scope changed")
            boundary = cursor["boundary"]
            if (not isinstance(boundary, list) or len(boundary) != 3
                    or type(boundary[0]) is not int or boundary[0] < 0
                    or boundary[1] not in _SOURCE_ORDER.values()
                    or not isinstance(boundary[2], str) or len(boundary[2]) > 1024):
                raise ValueError("invalid role window boundary")
            boundary = tuple(boundary)
            if (not isinstance(cursor["counts"], dict) or set(cursor["counts"]) - set(sources)
                    or any(type(value) is not int or not 0 <= value <= _MAX_EVENTS_PER_SOURCE
                           for value in cursor["counts"].values())
                    or sum(cursor["counts"].values()) > _MAX_TOTAL_EVENTS):
                raise ValueError("invalid role window counts")
            returned_counts.update(cursor["counts"])
            positions = cursor["positions"]
            allowed = {str(row["assignment_id"]) for row in assignments}
            if not isinstance(positions, dict) or not set(positions) <= allowed:
                raise ValueError("invalid role window assignment cursor")
            for state in positions.values():
                if not isinstance(state, dict):
                    raise ValueError("invalid role window stream positions")
                # Reuse the native stream shape and stream-count admission.
                _decode_global_cursor_state(encode_global_cursor("role", (0, 10, "cursor"), state), "role")
        except (KeyError, TypeError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("invalid role window cursor") from error

    def complete(statuses):
        if any(statuses[source]["state"] != "AVAILABLE" for source in sources):
            raise ValueError("vehicle role window source incomplete")

    stats = None
    if include_stats:
        all_events = {}
        source_counts = Counter()
        for assignment in assignments:
            rows, status = _read_all(runtime, vehicle_id=vehicle_id, assignment_id=assignment["assignment_id"],
                                     start=start, before=before, selected=sources, expected_assignment=assignment)
            complete(status)
            for event in rows:
                key = (event["source"], event["event_id"])
                if key in all_events and _public_event(all_events[key]) != _public_event(event):
                    raise ValueError("conflicting native event identity")
                if key not in all_events:
                    all_events[key] = event
                    source_counts[event["source"]] += 1
                if len(all_events) > _MAX_TOTAL_EVENTS or source_counts[event["source"]] > _MAX_EVENTS_PER_SOURCE:
                    raise ValueError("vehicle role window exceeds global event bound")
        stats = _stats(sorted(all_events.values(), key=_sort_key), _ns_from_utc(start), _ns_from_utc(before))

    merged = []
    pending = {}
    read_batches = 0
    for assignment in assignments:
        identity = str(assignment["assignment_id"])
        state = positions.setdefault(identity, {})
        scan = dict(state)
        rows = []
        # Re-probe exhausted views: exhaustion is not a permanent fact in append-only History.
        # Only skip the already-passed prefix; never rescan an unbounded window.
        while len(rows) < _MAX_PAGE:
            read_batches += 1
            if read_batches > 64:
                raise ValueError("role window forward read exceeds 64 bounded batches")
            batch, status, more = _read_bounded_page(
                runtime, vehicle_id=vehicle_id, assignment_id=assignment["assignment_id"], start=start, before=before,
                selected=sources, source_cursors=scan, limit=_MAX_PAGE - len(rows),
            )
            complete(status)
            previous = dict(scan)
            for row in batch:
                stream, position = _event_stream_cursor(row)
                scan[stream] = position
                if boundary is not None and _sort_key(row) <= boundary:
                    state[stream] = position
                else:
                    rows.append(row)
            if not more:
                break
            if previous == scan:
                raise ValueError("role window forward reader made no progress")
        pending[identity] = (len(rows), more)
        for row in rows:
            merged.append(dict(row, assignment_id=identity))
    merged.sort(key=lambda row: (*_sort_key(row), int(row["assignment_id"])))
    selected_rows = []
    seen = {}
    consumed = Counter()
    for row in merged:
        key = (row["source"], row["event_id"])
        evidence = {field: value for field, value in _public_event(row).items() if field != "assignment_id"}
        if key in seen and seen[key] != evidence:
            raise ValueError("conflicting native event identity")
        if key not in seen and len(selected_rows) == limit:
            break
        identity = row["assignment_id"]
        consumed[identity] += 1
        state = positions.setdefault(identity, {})
        stream, position = _event_stream_cursor(row)
        state[stream] = position
        if key not in seen:
            seen[key] = evidence
            selected_rows.append(row)
            returned_counts[row["source"]] += 1
            if (sum(returned_counts.values()) > _MAX_TOTAL_EVENTS
                    or returned_counts[row["source"]] > _MAX_EVENTS_PER_SOURCE):
                raise ValueError("vehicle role window exceeds global event bound")
    # Endpoint conflicts and manifest drift invalidate the whole query, not a source.
    if manifest() != assignments:
        raise ValueError("vehicle role window assignment manifest changed")
    has_more = any(consumed[identity] < count or more for identity, (count, more) in pending.items())
    next_cursor = None
    if has_more:
        next_cursor = base64.urlsafe_b64encode(json.dumps(
            {"scope": scope, "positions": positions, "counts": dict(returned_counts),
             "boundary": _sort_key(selected_rows[-1]) if selected_rows else boundary},
            separators=(",", ":")).encode()).decode().rstrip("=")
        if len(next_cursor) > 32768:
            raise ValueError("role window cursor exceeds bound")
    return {
        "model": "netconsole-v2-vehicle-role-window-quality", "schema_version": 1,
        "site_id": encode_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id,
        "vehicle_id": encode_id(vehicle_id), "role": role, "received_from": start, "received_before": before,
        "assignments": [{key: encode_id(value) if key.endswith("_id") else value for key, value in row.items()}
                        for row in assignments],
        "assignment_digest": scope, "sources": list(sources), "stats": stats, "stats_complete": include_stats,
        "source_status": {source: {"state": "AVAILABLE"} for source in sources},
        "limits": {"assignments": 8, "native_streams": 80, "cursor_bytes": 32768,
                   "events": _MAX_TOTAL_EVENTS, "events_per_source": _MAX_EVENTS_PER_SOURCE,
                   "assignment_page_events": _MAX_PAGE, "forward_read_batches": 64},
        "events": [_public_event(row) for row in selected_rows], "has_more": has_more, "next_cursor": next_cursor,
        "snapshot": "FIXED_ASSIGNMENT_MANIFEST_APPEND_ONLY_HISTORY",
        "continuation": "FORWARD_ONLY_VISIBLE_APPEND_LATE_PREFIX_REQUIRES_NEW_QUERY",
    }


def install_cross_source_vehicle_quality(app, runtime, *, lease_active):
    @app.get(_PATH + "/role-window")
    def role_window(request: Request, response: Response, site_id: str, requested_launch_id: str,
                    vehicle_id: str, role: str, received_from: str, received_before: str,
                    limit: int = Query(default=32, ge=1, le=_MAX_PAGE), after: str | None = None,
                    sources: str | None = None, include_stats: bool = False):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id) or not lease_active():
            raise HTTPException(409, "vehicle role window scope changed", headers=_NO_STORE)
        try:
            fields = [key for key, _ in request.query_params.multi_items()]
            if len(fields) != len(set(fields)) or set(fields) - {
                "site_id", "requested_launch_id", "vehicle_id", "role", "received_from", "received_before",
                "limit", "after", "sources", "include_stats",
            } or not re.fullmatch(r"[1-9][0-9]{0,18}", vehicle_id):
                raise ValueError("unexpected role window selector")
            return query_vehicle_role_window(
                runtime, vehicle_id=require_id(int(vehicle_id)), role=role, received_from=received_from,
                received_before=received_before, limit=limit, after=after,
                sources=_SOURCES if sources is None else tuple(sources.split(",")), include_stats=include_stats,
            )
        except HTTPException:
            raise
        except (ValueError, TypeError, OSError, RuntimeError, LookupError):
            raise HTTPException(409, "vehicle role window query unavailable", headers=_NO_STORE) from None

    @app.get(_PATH)
    def cross_source(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     vehicle_id: str, assignment_id: str, received_from: str, received_before: str,
                     limit: int = Query(default=32, ge=1, le=_MAX_PAGE), after: str | None = None,
                     sources: str | None = None, include_stats: bool = True):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id) or not lease_active():
            raise HTTPException(409, "cross-source vehicle quality scope changed", headers=_NO_STORE)
        try:
            selected = _SOURCES if sources is None else tuple(part for part in sources.split(",") if part)
            result = query_cross_source_vehicle_quality(runtime, vehicle_id=require_id(int(vehicle_id)),
                assignment_id=require_id(int(assignment_id)), received_from=received_from,
                received_before=received_before, limit=limit, after=after, sources=selected,
                include_stats=include_stats)
        except HTTPException:
            raise
        except (TypeError, ValueError, OSError, RuntimeError, LookupError) as error:
            raise HTTPException(409, f"cross-source vehicle quality query unavailable: {type(error).__name__}", headers=_NO_STORE) from None
        return result
