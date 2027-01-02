"""Bounded reported AP-link events from committed, independently verified Syslog.

This is an event readback, not a derived connected-state or AP identity
estimator. Neither native Mesh-Link command samples nor a later Static AP
association may be substituted for an actual reported WMESH transition.
"""
import re
from datetime import UTC, datetime, timedelta
from sqlite3 import DatabaseError

from fastapi import HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_ap_connection_evidence import (
    describe_wmesh_switch_position, project_verified_syslog_ap_connection,
    reported_wmesh_switch_time_ns, resolve_reported_switch_vehicle, resolve_verified_wmesh_switch_position,
)
from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.application.rail_transit.v2_vehicle_history_location import resolve_vehicle_history_location
from netconsole.backend.v2_product_runtime_syslog_history import read_held_enrolled_syslog_page
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collector_source import read_registered_source_names
from netconsole.repositories.v2_persistent_rail_base_data import read_vehicle_device_address_assignments
from netconsole.repositories.v2_persistent_syslog_facts import read_verified_native_syslog_reporter_roles

_PATH = "/api/v2/integer/history-index/ap-connection-events"
_NO_STORE = {"Cache-Control": "no-store"}
_MAX_SCAN = 32
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FIELDS = {
    "site_id", "requested_launch_id", "device_id", "address_id", "role", "source_id",
    "generation_id", "received_from_ns", "received_before_ns", "after_received_ns",
    "after_session_id", "after_raw_stream_id", "after_sequence", "scan_limit",
    "raw_task_id","raw_task_session_id","raw_session_id","raw_stream_id","raw_sequence","raw_sha256","segment_receipt_sha256",
    "raw_origin",
}


def _number(value, *, zero=False):
    if zero and value == "0":
        return 0
    if type(value) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        raise ValueError("noncanonical AP event selector")
    return require_id(int(value))


def _cursor(row):
    return {
        "received_ns": str(row[8]),
        "session_id": encode_id(row[0]),
        "raw_stream_id": encode_id(row[1]),
        "sequence": encode_id(row[2]),
    }


def _utc_millis(epoch_ns: int) -> str:
    moment = _EPOCH + timedelta(milliseconds=epoch_ns // 1_000_000)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _attach_reporter_vehicle_locations(site, reporter_items):
    reporter_roles = read_verified_native_syslog_reporter_roles(site, tuple(row for _, row in reporter_items))
    by_endpoint = {}
    for item, row in reporter_items:
        role = reporter_roles.get(row[:3])
        if role is None:
            continue
        item["reporter_role_evidence"] = role
        reported_ns = reported_wmesh_switch_time_ns(item)
        by_endpoint.setdefault((row[18], row[19], role), []).append((item, row[8], reported_ns))
    switch_vehicles = {}
    for (device_id, address_id, role), events in by_endpoint.items():
        endpoint = dict(device_id=device_id, address_id=address_id, role=role)
        first = min(received if reported is None else reported for _, received, reported in events)
        assignments = read_vehicle_device_address_assignments(
            site, **endpoint, first_received_utc=_utc_millis(first), last_received_utc=_utc_millis(events[-1][1]),
            include_address_period=any(reported is not None for _, _, reported in events),
        )
        for item, received_ns, reported_ns in events:
            item["reporter_vehicle_location"] = resolve_vehicle_history_location(
                assignments, **endpoint, received_at=_utc_millis(received_ns),
            )
            if reported_ns is not None:
                vehicle = resolve_reported_switch_vehicle(
                    assignments, reported_ns=reported_ns, received_ns=received_ns,
                )
                switch_vehicles[_frame_key(item)] = vehicle
    return switch_vehicles


def _frame_key(item):
    return item["raw_session_id"], item["raw_stream_id"], item["sequence"]


def attach_ap_connection_positions(site, projected_rows, *, assignment=None):
    """Attach one bounded page of reconciled AP events to its event-time evidence."""
    native_wmesh = [(item, row) for item, row in projected_rows
                    if item["origin"] == "NATIVE_CAPTURE" and item["reported_event_type"].startswith("MESH_")
                    and item["event_kind"] is not None]
    with site.transaction_guard():
        switch_vehicles = _attach_reporter_vehicle_locations(site, native_wmesh)
        for item, _ in projected_rows:
            if item["reported_event_type"] != "MESH_ACTIVELINK_SWITCH":
                continue
            vehicle = switch_vehicles.get(_frame_key(item), {"status": "UNKNOWN"})
            item["reported_switch_vehicle"] = vehicle if vehicle["status"] == "MATCHED" else {"status": "UNKNOWN"}
            item["position_evidence"] = resolve_verified_wmesh_switch_position(site, item, vehicle=vehicle, assignment=assignment)
            if item["position_evidence"]["status"] != "MATCHED":
                item["reported_switch_position"] = describe_wmesh_switch_position(item)


def install_ap_connection_history(app, runtime, *, lease_active):
    @app.get(_PATH)
    def connection_events(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str, role: str, received_from_ns: str,
        received_before_ns: str, source_id: str | None = None, generation_id: str | None = None,
        after_received_ns: str | None = None, after_session_id: str | None = None,
        after_raw_stream_id: str | None = None, after_sequence: str | None = None,
        scan_limit: int = Query(_MAX_SCAN, ge=1, le=_MAX_SCAN),
        raw_task_id: str | None = None, raw_task_session_id: str | None = None,
        raw_session_id: str | None = None, raw_stream_id: str | None = None, raw_sequence: str | None = None,
        raw_sha256: str | None = None, segment_receipt_sha256: str | None = None,
        raw_origin: str | None = None,
    ):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id):
            raise HTTPException(409, "AP connection History scope changed", headers=_NO_STORE)
        try:
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - _FIELDS:
                raise ValueError("unexpected AP History query")
            if role not in {"PRIMARY", "BACKUP"}:
                raise ValueError("exact current Catalog role required")
            device, address = _number(device_id), _number(address_id)
            start, before = _number(received_from_ns, zero=True), _number(received_before_ns, zero=True)
            if not 0 <= start < before or before - start > 31 * 86400 * 10**9:
                raise ValueError("invalid AP connection receive window")
            if (source_id is None) != (generation_id is None):
                raise ValueError("both source and generation required")
            source = None if source_id is None else (_number(source_id), _number(generation_id))
            cursor = (after_received_ns, after_session_id, after_raw_stream_id, after_sequence)
            if any(v is not None for v in cursor) and any(v is None for v in cursor):
                raise ValueError("complete committed raw cursor required")
            after = None if after_received_ns is None else (
                _number(after_received_ns, zero=True), *(_number(v) for v in cursor[1:]),
            )
            selection=(raw_task_id,raw_task_session_id,raw_session_id,raw_stream_id,raw_sequence,raw_sha256,segment_receipt_sha256)
            if any(v is not None for v in selection):
                if source is None or any(v is None for v in selection) or any(
                    re.fullmatch("[a-f0-9]{64}",digest) is None for digest in selection[5:]
                ):
                    raise ValueError("exact source, row and both Raw hashes required")
                raw_selection=(*map(_number,selection[:5]),*selection[5:])
            else:
                raw_selection=None
            if raw_origin is not None and (raw_selection is None or raw_origin not in {"NATIVE_CAPTURE", "MACHINE_RETURN"}):
                raise ValueError("valid Raw origin requires an exact Raw selection")
            selected_origin=raw_origin or "NATIVE_CAPTURE"

        except (TypeError, ValueError):
            raise HTTPException(400, "invalid AP connection History query", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime.hold_site() as (site, root, _held):
                _require_enrolled_history_target(site, device, address, role)
                rows, more, origins, events, originals, collections = read_held_enrolled_syslog_page(
                    runtime, site, root, device_id=device, address_id=address,
                    received_from_ns=start, received_before_ns=before, after=after, limit=scan_limit,
                    include_origins=True, include_radio_events=True, include_original_payloads=True,
                    include_collection_evidence=True,
                )
                items = []
                item_sources = []
                projected_rows = []
                selected_payload=None
                for row, origin, event, original, bound in zip(
                    rows, origins, events, originals, collections, strict=True,
                ):
                    evidence_source = tuple(require_id(v) if type(v) is int else _number(v) for v in original[1])
                    if source is not None and evidence_source != source:
                        continue
                    item = project_verified_syslog_ap_connection(
                        site_id=site.site_id, row=row, event=event, origin=origin,
                        original=original, bound=bound, current_role=role,
                    )
                    if item is not None:
                        items.append(item)
                        item_sources.append(evidence_source)
                        if raw_selection is None:
                            projected_rows.append((item, row))
                        if raw_selection is not None and item["origin"]==selected_origin and (
                            int(item["task_id"]),int(item["task_session_id"]),int(item["raw_session_id"]),
                            int(item["raw_stream_id"]),int(item["sequence"]),item["raw_sha256"],item["segment_receipt_sha256"],
                        )==raw_selection:
                            if selected_payload is not None:
                                raise ValueError("duplicate exact Raw event evidence")
                            selected_payload=original[0]
                if raw_selection is not None and selected_payload is None:
                    raise PermissionError("selected Raw event is not in the verified page for the requested origin")

                if projected_rows:
                    attach_ap_connection_positions(site, projected_rows)
                labels = read_registered_source_names(site, tuple(item_sources))
                for item, key in zip(items, item_sources, strict=True):
                    label = labels.get(key)
                    item["source_catalog_name"] = label
                    item["source_catalog_name_state"] = "CURRENT_STATIC_REGISTRATION" if label is not None else "UNAVAILABLE"
                if more and not rows:
                    raise ValueError("empty AP History continuation")
                if not site.active():
                    raise PermissionError("AP History lease ended")
        except PermissionError:
            raise HTTPException(403, "exact AP connection History scope or evidence unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, ValueError, TypeError, LookupError, DatabaseError):
            raise HTTPException(503, "AP connection Raw/Facts evidence unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        if raw_selection is not None:
            # The same bounded verified page is reread. No arbitrary raw
            # path, reconstructed bytes or inferred row identity is accepted.
            return Response(content=selected_payload,media_type="application/octet-stream",headers={
                **_NO_STORE,"X-NetConsole-Raw-Payload-SHA256":raw_selection[-2],
                "X-NetConsole-Raw-Receipt-SHA256":raw_selection[-1],
            })
        return {
            "model": "netconsole-v2-ap-connection-events",
            "schema_version": 1,
            "site_id": encode_id(runtime.enrollment.site_id),
            "launch_id": runtime.launch_id,
            "device_id": encode_id(device),
            "address_id": encode_id(address),
            "current_catalog_role": role,
            "source_id": None if source is None else encode_id(source[0]),
            "generation_id": None if source is None else encode_id(source[1]),
            "received_from_ns": str(start),
            "received_before_ns": str(before),
            "time_basis": "ORIGINAL_RECEIVED_NS_BEFORE_EXCLUSIVE",
            "evidence": "MAPPED_COMMITTED_TASKS_RAW_FACTS_RECONCILED",
            "coverage": "COMMITTED_MAPPED_CLOSED_SYSLOG_ROWS_ONLY_RAW_ONLY_UNMAPPED_OR_MISSING_NOT_ENUMERATED",
            "projection": "REPORTED_WMESH_AND_APMGR_EVENTS_ONLY_NOT_CONNECTION_STATE",
            "scan_limit": scan_limit,
            "scanned_count": len(rows),
            "items": items,
            "has_more": more,
            # The source filter and event selection run after exact bounded
            # raw verification. A page can contain no events but still need
            # continuation, including when every scanned row is another source.
            "cursor_scope": "SCANNED_MAPPED_SYSLOG_ROWS_NOT_RETURNED_EVENTS",
            "next_cursor": _cursor(rows[-1]) if more else None,
        }
