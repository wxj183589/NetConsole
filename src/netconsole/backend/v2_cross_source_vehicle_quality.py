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
    return HistoryIndexCursor(
        value["received_utc"], require_id(int(value["collection_id"])),
        0 if value["sequence"] == 0 else require_id(int(value["sequence"])),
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

    A future reader may provide an explicit, already reconciled
    ``position_evidence`` object.  Until then this function deliberately
    reports UNKNOWN while retaining any independently verified vehicle
    identity or ambiguity.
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
        for item in page["items"]:
            fact = item["fact"]
            ref = item["raw_ref"]
            received_ns = history_epoch_nanos(item["received_utc"])
            if received_ns is None:
                raise ValueError("verified MR event time is unavailable")
            # MR/MESH facts expose typed observations. Keep the raw observation
            # objects in the response, but calculate no cross-source score.
            events.append(_event(
                source="MESH" if kind == "MR_MESH_LINK" else "MR",
                timestamp_ns=received_ns,
                event_id=f"{kind.lower()}:{ref['task_id']}:{ref['collection_id']}:{received_ns}",
                event_type=kind.lower(), state=fact["outcome"], outcome=fact["outcome"],
                details={"device_id": str(item["device_id"]), "address_id": str(item["address_id"]),
                         "role": item["role"], "vehicle_location": item["vehicle_location"],
                         "observation_semantics": fact.get("observation_semantics")},
                observations=tuple(fact.get("observations", ())), raw_reference=ref,
            ))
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


def _syslog_events(runtime, site, root, *, device_id: int, address_id: int, start_ns: int, before_ns: int,
                   current_role: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    ap_events: list[dict[str, Any]] = []
    after = None
    while True:
        rows, more, origins, radio, originals, collections = read_held_enrolled_syslog_page(
            runtime, site, root, device_id=device_id, address_id=address_id,
            received_from_ns=start_ns, received_before_ns=before_ns, after=after, limit=_MAX_PAGE,
            include_origins=True, include_radio_events=True, include_original_payloads=True,
            include_collection_evidence=True,
        )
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
            events.append(_event(
                source="SYSLOG", timestamp_ns=row[8], event_id=f"syslog:{row[0]}:{row[1]}:{row[2]}",
                event_type=str(getattr(event, "event_type", None) or row[12]).lower(),
                state=str(getattr(event, "state", None) or row[12]), details=details,
                raw_reference=ref,
            ))
            projected = project_verified_syslog_ap_connection(
                site_id=site.site_id, row=row, event=event, origin=origin,
                original=original, bound=bound, current_role=current_role,
            )
            if projected is not None:
                ap_events.append(_event(
                    source="AC_FIT_AP", timestamp_ns=row[8],
                    event_id=f"ap:{row[0]}:{row[1]}:{row[2]}",
                    event_type=str(projected.get("reported_event_type") or "ap_event").lower(),
                    state=str(projected.get("evidence_state") or "UNKNOWN"),
                    details=projected, raw_reference=ref,
                ))
        if not more:
            return events, ap_events
        if not rows:
            raise ValueError("Syslog vehicle quality continuation is empty")
        after = (rows[-1][8], rows[-1][0], rows[-1][1], rows[-1][2])
        if len(events) >= _MAX_EVENTS_PER_SOURCE:
            raise ValueError("Syslog vehicle quality source exceeds bounded server read")


def _sort_key(row: dict[str, Any]) -> tuple[int, int, str]:
    return int(row["timestamp_ns"]), _SOURCE_ORDER[row["source"]], row["event_id"]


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
            "window_minutes": max(0, math.ceil((before_ns - start_ns) / 60_000_000_000)),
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


def encode_global_cursor(scope_digest: str, key: tuple[int, int, str]) -> str:
    payload = json.dumps({"scope": scope_digest, "timestamp_ns": str(key[0]), "source_order": key[1], "event_id": key[2]}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_global_cursor(value: str, scope_digest: str) -> tuple[int, int, str]:
    if type(value) is not str or len(value) > 1024:
        raise ValueError("invalid cross-source vehicle quality cursor")
    try:
        payload = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        key = (int(payload["timestamp_ns"]), int(payload["source_order"]), payload["event_id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise ValueError("invalid cross-source vehicle quality cursor") from None
    if payload.get("scope") != scope_digest or key[1] not in _SOURCE_ORDER.values() or not _EVENT_ID.fullmatch(key[2]):
        raise ValueError("cross-source vehicle quality cursor scope differs")
    return key


def _read_all(runtime, *, vehicle_id: int, assignment_id: int, start: str, before: str,
              selected: tuple[str, ...]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    site_id = require_id(runtime.enrollment.site_id)
    with runtime.hold_site() as (site, root, held), ExitStack() as local_source:
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)
        statuses = {source: _source_status("UNAVAILABLE", reason="source not selected") for source in _SOURCES}
        events: list[dict[str, Any]] = []
        def add(source: str, callback):
            if source not in selected:
                return
            try:
                rows = callback()
                events.extend(rows)
                prior = statuses[source]
                count = prior.get("count", 0) if prior.get("state") == "AVAILABLE" else 0
                statuses[source] = _source_status("AVAILABLE", count=count + len(rows))
            except (OSError, RuntimeError, TypeError, ValueError, LookupError, PermissionError) as error:
                statuses[source] = _source_status("UNAVAILABLE", reason=type(error).__name__)

        try:
            identity = local_source.enter_context(runtime.hold_local_source(site))
        except PermissionError:
            identity = None
            for source in ("MR", "MESH", "ONLINE_MR"):
                if source in selected:
                    statuses[source] = _source_status("UNAVAILABLE", reason="local source unavailable")
        for kind, source in (("MR_MESH_LINK", "MESH"), ("MR_MESH_SWITCH_HISTORY", "MR"), ("MR_CHANNEL_BUSY", "MR")):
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
            try:
                if lower < upper:
                    syslog, ap = _syslog_events(runtime, site, root, device_id=assignment["device_id"],
                        address_id=assignment["address_id"], start_ns=_ns_from_utc(lower), before_ns=_ns_from_utc(upper),
                        current_role=assignment["role"])
                for source, rows in (("SYSLOG", syslog), ("AC_FIT_AP", ap)):
                    if source in selected:
                        events.extend(rows)
                        statuses[source] = _source_status("AVAILABLE", count=len(rows))
            except (OSError, RuntimeError, TypeError, ValueError, LookupError, PermissionError) as error:
                for source in ("SYSLOG", "AC_FIT_AP"):
                    if source in selected:
                        statuses[source] = _source_status("UNAVAILABLE", reason=type(error).__name__)
        events.sort(key=_sort_key)
        if len(events) > _MAX_TOTAL_EVENTS:
            raise ValueError("cross-source vehicle quality query exceeds bounded event limit")
        return events, statuses


def query_cross_source_vehicle_quality(runtime, *, vehicle_id: int, assignment_id: int,
                                       received_from: str, received_before: str, limit: int = 32,
                                       after: str | None = None, sources: tuple[str, ...] = _SOURCES) -> dict[str, Any]:
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (start != received_from or before != received_before or start >= before
            or history_epoch_millis(before) - history_epoch_millis(start) > 31 * 86_400_000):
        raise ValueError("canonical bounded cross-source vehicle quality window required")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE or not sources or any(source not in _SOURCES for source in sources):
        raise ValueError("invalid cross-source vehicle quality page")
    sources = tuple(dict.fromkeys(sources))
    scope = _scope_digest(site_id=runtime.enrollment.site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id,
                          assignment_id=assignment_id, start=start, before=before, sources=sources)
    events, statuses = _read_all(runtime, vehicle_id=vehicle_id, assignment_id=assignment_id,
                                 start=start, before=before, selected=sources)
    full_stats = _stats(events, _ns_from_utc(start), _ns_from_utc(before))
    key = decode_global_cursor(after, scope) if after else None
    if key is not None:
        events = [row for row in events if _sort_key(row) > key]
    page = events[:limit]
    next_cursor = encode_global_cursor(scope, _sort_key(page[-1])) if len(events) > limit and page else None
    return {
        "model": "netconsole-v2-cross-source-vehicle-quality",
        "schema_version": 1, "site_id": encode_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id,
        "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
        "received_from": start, "received_before": before,
        "sources": list(sources), "source_status": statuses, "stats": full_stats,
        "time_basis": "ORIGINAL_EVENT_OR_RECEIVE_TIME_BEFORE_EXCLUSIVE",
        "snapshot": "FIXED_QUERY_SCOPE_APPEND_ONLY_HISTORY",
        "events": page, "has_more": next_cursor is not None, "next_cursor": next_cursor,
    }


def prepare_cross_source_snapshot(runtime, snapshot_path, *, vehicle_id: int, assignment_id: int,
                                  received_from: str, received_before: str, should_cancel=None) -> str:
    """Freeze the complete bounded cross-source query for the Export Worker."""
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if (start != received_from or before != received_before or start >= before
            or history_epoch_millis(before) - history_epoch_millis(start) > 31 * 86_400_000):
        raise ValueError("canonical bounded cross-source vehicle quality window required")
    if not snapshot_path.is_absolute():
        raise ValueError("cross-source vehicle quality snapshot path must be absolute")
    check_export_cancelled(should_cancel)
    events, statuses = _read_all(runtime, vehicle_id=vehicle_id, assignment_id=assignment_id,
                                 start=start, before=before, selected=_SOURCES)
    if len(events) > 10_000:
        raise ValueError("cross-source vehicle quality export exceeds 10000 events; narrow the time window")
    stats = _stats(events, _ns_from_utc(start), _ns_from_utc(before))
    payload = json.dumps({
        "selection": {"site_id": require_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id,
                      "vehicle_id": vehicle_id, "assignment_id": assignment_id, "kind": "CROSS_SOURCE",
                      "received_from": start, "received_before": before},
        "window": {"received_from": start, "received_before": before,
                   "frozen_at": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")},
        "source_status": statuses, "stats": stats, "rows": events,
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


def install_cross_source_vehicle_quality(app, runtime, *, lease_active):
    @app.get(_PATH)
    def cross_source(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     vehicle_id: str, assignment_id: str, received_from: str, received_before: str,
                     limit: int = Query(default=32, ge=1, le=_MAX_PAGE), after: str | None = None,
                     sources: str | None = None):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id) or not lease_active():
            raise HTTPException(409, "cross-source vehicle quality scope changed", headers=_NO_STORE)
        try:
            selected = _SOURCES if sources is None else tuple(part for part in sources.split(",") if part)
            result = query_cross_source_vehicle_quality(runtime, vehicle_id=require_id(int(vehicle_id)),
                assignment_id=require_id(int(assignment_id)), received_from=received_from,
                received_before=received_before, limit=limit, after=after, sources=selected)
        except HTTPException:
            raise
        except (TypeError, ValueError, OSError, RuntimeError, LookupError) as error:
            raise HTTPException(409, f"cross-source vehicle quality query unavailable: {type(error).__name__}", headers=_NO_STORE) from None
        return result
