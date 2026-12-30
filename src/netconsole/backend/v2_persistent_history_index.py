"""Read-only bounded History metadata under a trusted enrolled or closed-site lease."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from ipaddress import ip_address
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_history_index import (
    TrustedHistoryIndexApproval, read_closed_history_index, read_enrolled_history_index, read_enrolled_heartbeat_fact,
)
from netconsole.application.rail_transit.v2_vehicle_history_location import resolve_vehicle_history_location
from netconsole.core.v2_history_index_scope import (
    HistoryIndexCursor, HistoryIndexSelection, history_utc_millis, require_history_index_window,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_history_index import (
    HistoryIndexCursorInvalid, HistoryIndexUnavailable, read_history_device_addresses,
)
from netconsole.repositories.v2_persistent_rail_base_data import read_vehicle_device_address_assignments

_PATH = "/api/v2/integer/history-index"
_SCOPE_PATH = f"{_PATH}/scope"
_NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True, slots=True)
class TrustedProductHistoryIndexReader:
    approval: TrustedHistoryIndexApproval
    hold_approval: Callable[[], AbstractContextManager[TrustedHistoryIndexApproval]] = field(repr=False)

    def __post_init__(self):
        if type(self.approval) is not TrustedHistoryIndexApproval or not callable(self.hold_approval):
            raise ValueError("independent History metadata reader required")

    def scope(self) -> HistoryIndexSelection:
        """Expose only the existing, revalidated metadata read selection."""
        with self.hold_approval() as current:
            if current != self.approval:
                raise PermissionError("History metadata approval changed")
            return current.selection

    def read(self, selection, *, after=None, limit=32):
        with self.hold_approval() as current:
            if current != self.approval:
                raise PermissionError("History metadata approval changed")
            return read_closed_history_index(current, selection, after=after, limit=limit)


def _id(value, *, zero=False):
    if zero and value == "0":
        return 0
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("noncanonical integer History scope")
    return require_id(int(value))


def _require_unassociated_syslog_scope(source_ip, mapping_state):
    if (source_ip is None or "%" in source_ip or str(ip_address(source_ip)) != source_ip
            or mapping_state not in {"UNMAPPED", "AMBIGUOUS"}):
        raise ValueError("exact saved source/state required")


def _wire_cursor(cursor):
    return {"received_utc": cursor.received_utc, "collection_id": encode_id(cursor.collection_id),
            "sequence": encode_id(cursor.sequence) if cursor.sequence else 0}


def _wire_item(item, kind, vehicle_assignments=()):
    return {
        "session_id": encode_id(item.collection_id) if kind == "QUICK_PING" else None,
        "run_id": encode_id(item.collection_id) if kind == "HEARTBEAT" else None,
        "sequence": encode_id(item.sequence) if item.sequence else 0,
        "task_id": None if item.task_id is None else encode_id(item.task_id),
        "capture_launch_id": item.capture_launch_id,
        **{key: encode_id(getattr(item, key)) for key in ("source_id", "generation_id", "device_id", "address_id")},
        "role": item.role, "received_at": item.received_at, "received_utc": item.received_utc,
        "vehicle_location": resolve_vehicle_history_location(
            vehicle_assignments, device_id=item.device_id, address_id=item.address_id,
            role=item.role, received_at=item.received_utc,
        ),
    }


def install_persistent_history_index_route(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], reader: TrustedProductHistoryIndexReader | None = None,
    runtime_admission=None,
):
    if runtime_admission is not None:
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        if type(runtime_admission) is not ProductRuntimeAdmission or not runtime_admission.matches(enrollment, launch_id):
            raise ValueError("enrolled History runtime does not match active Catalog scope")
    if (
        type(enrollment) is not TrustedV2CatalogEnrollment or re.fullmatch("[a-f0-9]{32}", launch_id) is None
        or not callable(lease_active) or (reader is not None and (
            type(reader) is not TrustedProductHistoryIndexReader
            or (reader.approval.reservation.enrollment, reader.approval.audience_launch_id) != (enrollment, launch_id)
        ))
    ):
        raise ValueError("History metadata reader does not match active Catalog scope")

    if runtime_admission is not None:
        from netconsole.backend.v2_persistent_vehicle_history import install_persistent_vehicle_history_route
        install_persistent_vehicle_history_route(
            app, enrollment, launch_id, lease_active=lease_active, runtime_admission=runtime_admission,
        )
        from netconsole.backend.v2_wmesh_event_export import install_wmesh_event_export
        install_wmesh_event_export(app,runtime_admission,lease_active=lease_active)
        from netconsole.backend.v2_ap_connection_history import install_ap_connection_history
        install_ap_connection_history(app,runtime_admission,lease_active=lease_active)
        from netconsole.backend.v2_history_location_scope import install_history_location_scope
        install_history_location_scope(app,runtime_admission,lease_active=lease_active)

    @app.get(_SCOPE_PATH)
    def history_scope(request: Request, response: Response, site_id: str, requested_launch_id: str) -> dict:
        """Discover an already approved bounded metadata range; never mint read authority."""
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 History index scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != 2 or set(keys) != {"site_id", "requested_launch_id"}:
            raise HTTPException(400, "invalid History metadata discovery", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        payload = {}
        if reader is not None:
            try:
                selection = reader.scope()
            except (PermissionError, OSError, RuntimeError, TypeError, ValueError, DatabaseError):
                # Match native Syslog discovery: missing/revoked approval is not a capability.
                pass
            else:
                payload = {"site_id": encode_id(enrollment.site_id), "launch_id": launch_id,
                           "kind": selection.kind, "device_id": encode_id(selection.device_id),
                           "address_id": encode_id(selection.address_id), "role": selection.role,
                           "received_from": selection.received_from, "received_before": selection.received_before}
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return payload

    @app.get(f"{_PATH}/device-addresses")
    def history_device_addresses(
        request: Request, response: Response, site_id: str, requested_launch_id: str, kind: str,
        device_id: str, received_from: str, received_before: str,
        after_address_id: str | None = None, after_role: str | None = None,
        limit: int = Query(default=32, ge=1, le=100),
    ):
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 History address scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {
            "site_id", "requested_launch_id", "kind", "device_id", "received_from", "received_before",
            "after_address_id", "after_role", "limit",
        }
        if len(keys) != len(set(keys)) or set(keys) - allowed:
            raise HTTPException(400, "invalid History address identity query", headers=_NO_STORE)
        if runtime_admission is None:
            raise HTTPException(403, "enrolled History runtime required", headers=_NO_STORE)
        try:
            target = _id(device_id)
            start, before = map(history_utc_millis, (received_from, received_before))
            require_history_index_window(start, before)
            after = None
            if (after_address_id is None) != (after_role is None):
                raise ValueError("History address cursor fields must be paired")
            if after_address_id is not None:
                if after_role not in {"PRIMARY", "BACKUP"}:
                    raise ValueError("invalid History address cursor role")
                after = (_id(after_address_id), after_role)
            if kind not in {"QUICK_PING", "HEARTBEAT"}:
                raise ValueError("unsupported History address source")
        except (TypeError, ValueError):
            raise HTTPException(400, "invalid History address scope or cursor", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime_admission.hold_site() as (site, _root, _held):
                page, more = read_history_device_addresses(
                    site, kind=kind, device_id=target, received_from=start,
                    received_before=before, after=after, limit=limit,
                )
        except PermissionError:
            raise HTTPException(403, "enrolled History address scope unavailable", headers=_NO_STORE) from None
        except HistoryIndexCursorInvalid:
            raise HTTPException(400, "invalid History address cursor", headers=_NO_STORE) from None
        except HistoryIndexUnavailable:
            raise HTTPException(503, "History address identity index unavailable; existing DATA unchanged", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "History address identity read unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id, "kind": kind,
            "device_id": encode_id(target), "received_from": start, "received_before": before,
            "evidence": "COMMITTED_FACT_IDENTITIES_ONLY", "coverage": "PERSISTED_FACTS_WITHOUT_RAW_ENUMERATION",
            "items": [{"address_id": encode_id(item.address_id), "role": item.role,
                       "address": item.address, "address_closed": item.address_closed} for item in page],
            "has_more": more,
            "next_cursor": None if not more else {
                "address_id": encode_id(page[-1].address_id), "role": page[-1].role,
            },
        }

    @app.get(_PATH)
    def history_index(
        request: Request, response: Response, site_id: str, requested_launch_id: str, kind: str,
        device_id: str, address_id: str, role: str, received_from: str, received_before: str,
        collection_id: str | None = None, after_received_utc: str | None = None, after_collection_id: str | None = None, after_sequence: str | None = None,
        limit: int = Query(default=32, ge=1, le=100),
    ):
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 History index scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "kind", "device_id", "address_id", "role",
            "received_from", "received_before", "collection_id", "after_received_utc", "after_collection_id", "after_sequence", "limit",
        }:
            raise HTTPException(400, "invalid History metadata query", headers=_NO_STORE)
        if reader is None and runtime_admission is None:
            raise HTTPException(403, "operator History metadata approval required", headers=_NO_STORE)
        try:
            selection = HistoryIndexSelection(kind, _id(device_id), _id(address_id), role,
                                              history_utc_millis(received_from), history_utc_millis(received_before),
                                              None if collection_id is None else _id(collection_id))
            cursor = None
            values = (after_received_utc, after_collection_id, after_sequence)
            if any(value is not None for value in values):
                if any(value is None for value in values):
                    raise ValueError("all History cursor fields required")
                cursor = HistoryIndexCursor(history_utc_millis(after_received_utc), _id(after_collection_id),
                                            _id(after_sequence, zero=kind == "QUICK_PING"))
                cursor.validate(selection)
        except (TypeError, ValueError):
            raise HTTPException(400, "invalid History metadata scope or cursor", headers=_NO_STORE) from None
        if runtime_admission is None and not reader.approval.selection.contains(selection):
            raise HTTPException(403, "History metadata is outside operator approved range", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            vehicle_assignments = ()
            if runtime_admission is not None:
                with runtime_admission.hold_site() as (site, _root, _held):
                    items, more = read_enrolled_history_index(site, selection, after=cursor, limit=limit)
                    if items:
                        vehicle_assignments = read_vehicle_device_address_assignments(
                            site, device_id=selection.device_id, address_id=selection.address_id, role=selection.role,
                            first_received_utc=items[0].received_utc, last_received_utc=items[-1].received_utc,
                        )
            else:
                items, more = reader.read(selection, after=cursor, limit=limit)
            wire_items = [_wire_item(item, kind, vehicle_assignments) for item in items]
        except PermissionError:
            message = ("enrolled History target or native lease not authorized" if runtime_admission is not None
                       else "operator History metadata approval required")
            raise HTTPException(403, message, headers=_NO_STORE) from None
        except HistoryIndexCursorInvalid:
            raise HTTPException(400, "invalid History metadata cursor", headers=_NO_STORE) from None
        except HistoryIndexUnavailable:
            raise HTTPException(503, "History metadata index unavailable; existing DATA unchanged", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "History metadata read unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id, "kind": kind,
            "device_id": encode_id(selection.device_id), "address_id": encode_id(selection.address_id), "role": role,
            "received_from": selection.received_from, "received_before": selection.received_before,
            "collection_id": None if selection.collection_id is None else encode_id(selection.collection_id),
            "evidence": "COMMITTED_FACT_METADATA_ONLY", "coverage": "RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
            "items": wire_items, "has_more": more,
            "next_cursor": _wire_cursor(items[-1].cursor()) if more else None,
        }


    @app.get(f"{_PATH}/heartbeat-fact")
    @app.get(f"{_PATH}/heartbeat-fact/raw")
    def heartbeat_fact(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        run_id: str, sequence: str, source_id: str, generation_id: str, device_id: str,
        address_id: str, role: str, received_utc: str, receipt_sha256: str | None = None,
    ):
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 History scope changed", headers=_NO_STORE)
        raw_requested = request.url.path.endswith("/raw")
        expected_keys = {
            "site_id", "requested_launch_id", "run_id", "sequence", "source_id", "generation_id",
            "device_id", "address_id", "role", "received_utc",
        }
        if raw_requested:
            expected_keys.add("receipt_sha256")
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) != expected_keys:
            raise HTTPException(400, "invalid enrolled Heartbeat Fact query", headers=_NO_STORE)
        if runtime_admission is None:
            raise HTTPException(403, "enrolled History runtime required", headers=_NO_STORE)
        names = ("run_id", "sequence", "source_id", "generation_id", "device_id", "address_id")
        try:
            ids = dict(zip(names, map(_id, (run_id, sequence, source_id, generation_id, device_id, address_id)), strict=True))
            if role not in {"PRIMARY", "BACKUP"} or received_utc != history_utc_millis(received_utc):
                raise ValueError
            if raw_requested and not re.fullmatch(r"[a-f0-9]{64}", receipt_sha256 or ""):
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, "invalid enrolled Heartbeat Fact scope", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime_admission.hold_site() as (site, root, held):
                (row, binding, payload, _), origin, origin_slot = read_enrolled_heartbeat_fact(
                    site, root, held, **ids, role=role, received_utc=received_utc,
                    include_raw=True, include_origin_slot=True,
                )
                native = origin == "NATIVE_CAPTURE"
                if raw_requested and (not native or receipt_sha256 != binding.raw_receipt_sha256):
                    raise PermissionError("selected Heartbeat Raw receipt differs")
        except PermissionError:
            raise HTTPException(403, "exact committed Heartbeat evidence required", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "Heartbeat Raw/Facts evidence unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        if raw_requested:
            return Response(payload, media_type="application/octet-stream", headers={
                **_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256": binding.raw_receipt_sha256,
                "X-NetConsole-Raw-Payload-SHA256": sha256(payload).hexdigest(),
            })
        response.headers.update(_NO_STORE)
        fact = {"observed_target": row[8], "received_at": row[9],
                "probe_sequence": encode_id(row[10]) if row[10] else 0,
                "outcome": row[11], "rtt_ms": row[12], "timeout_ms": row[13]}
        if origin_slot is not None:
            fact.update(origin_run_id=encode_id(origin_slot[0]), origin_slot_sequence=encode_id(origin_slot[1]))
        return {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id,
            **{name: encode_id(value) for name, value in ids.items()}, "role": role, "received_utc": received_utc,
            "evidence": "ENROLLED_TASKS_RAW_FACTS_RECONCILED" if native else "ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED",
            **({"raw_receipt_sha256": binding.raw_receipt_sha256} if native else {}),
            "fact": fact,
        }


    @app.get(f"{_PATH}/syslog-facts")
    def syslog_facts(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        received_from_ns: str, received_before_ns: str,
        device_id: str | None = None, address_id: str | None = None,
        source_ip: str | None = None, mapping_state: str | None = None,
        run_id: str | None = None, session_id: str | None = None,
        after_received_ns: str | None = None, after_session_id: str | None = None,
        after_raw_stream_id: str | None = None, after_sequence: str | None = None,
        limit: int = Query(32, ge=1, le=64), transport: str = "", keyword: str = "",
        raw_run_id: str | None = None, raw_segment_id: str | None = None, raw_session_id: str | None = None,
        raw_stream_id: str | None = None, raw_sequence: str | None = None, raw_received_ns: str | None = None,
        raw_origin: str | None = None, raw_sha256: str | None = None, segment_receipt_sha256: str | None = None,
    ):
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "device_id", "address_id", "source_ip", "mapping_state", "received_from_ns",
            "received_before_ns", "after_received_ns", "after_session_id", "after_raw_stream_id",
            "after_sequence", "limit", "run_id", "session_id", "transport", "keyword",
            "raw_run_id", "raw_segment_id", "raw_session_id", "raw_stream_id", "raw_sequence", "raw_received_ns",
            "raw_origin", "raw_sha256", "segment_receipt_sha256",
        }:
            raise HTTPException(400, "invalid enrolled Syslog Facts query", headers=_NO_STORE)
        if runtime_admission is None:
            raise HTTPException(403, "enrolled History runtime required", headers=_NO_STORE)
        unassociated = source_ip is not None or mapping_state is not None
        try:
            if unassociated:
                _require_unassociated_syslog_scope(source_ip, mapping_state)
                if {"device_id", "address_id", "run_id", "session_id", "transport", "keyword"}.intersection(keys):
                    raise ValueError("cannot mix mapped and unassociated Syslog scope")
            else:
                device, address = _id(device_id), _id(address_id)
            run, session = (_id(value) if value is not None else None for value in (run_id, session_id))
            start, end = (_id(value, zero=True) for value in (received_from_ns, received_before_ns))
            if not 0 <= start < end or end-start > 31*86_400*10**9:
                raise ValueError("invalid Syslog time range")
            if transport not in ("", "TCP", "UDP") or len(keyword)>128 or any(ord(char)<32 or ord(char)==127 for char in keyword):
                raise ValueError("invalid literal Syslog Facts filter")
            after = None
            cursor = (after_received_ns, after_session_id, after_raw_stream_id, after_sequence)
            if any(value is not None for value in cursor):
                if any(value is None for value in cursor):
                    raise ValueError("all Syslog cursor fields required")
                after = (_id(cursor[0], zero=True), *(_id(value) for value in cursor[1:]))
            raw_ids = (raw_session_id, raw_stream_id, raw_sequence, raw_run_id, raw_segment_id)
            raw_fields = (*raw_ids, raw_received_ns, raw_origin, raw_sha256, segment_receipt_sha256)
            raw_requested = any(value is not None for value in raw_fields)
            if unassociated and not raw_requested:
                raise ValueError("unassociated Syslog selection requires an exact Raw identity")
            if raw_requested:
                if (any(value is None for value in raw_fields) or raw_origin not in {"NATIVE_CAPTURE", "MACHINE_RETURN"}
                        or not all(re.fullmatch(r"[a-f0-9]{64}", value) for value in (raw_sha256, segment_receipt_sha256))):
                    raise ValueError("exact Syslog Raw identity required")
                raw_key = tuple(_id(value) for value in raw_ids)
                raw_received = _id(raw_received_ns, zero=True)
        except (TypeError, ValueError):
            raise HTTPException(400, "invalid enrolled Syslog Facts scope", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        from netconsole.backend.v2_product_runtime_syslog_history import read_enrolled_syslog_page, read_held_enrolled_syslog_page
        try:
            page = dict(received_from_ns=start, received_before_ns=end, after=after, limit=limit,
                        include_origins=True, include_radio_events=True, include_original_payloads=raw_requested)
            if unassociated:
                # The existing unassociated export requires a stopped site lease.
                with runtime_admission.hold_site(exclusive=True) as (site, root, _held):
                    rows, more, origins, radio, *originals = read_held_enrolled_syslog_page(
                        runtime_admission, site, root, source_ip=source_ip, mapping_state=mapping_state, **page,
                    )
            else:
                rows, more, origins, radio, *originals = read_enrolled_syslog_page(
                    runtime_admission, device_id=device, address_id=address, run_id=run, session_id=session,
                    transport=transport, keyword=keyword, **page,
                )
        except PermissionError:
            raise HTTPException(403, "exact committed Syslog evidence required", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "Syslog Raw/Facts evidence unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)

        if raw_requested:
            # Only a message from the same verified page and origin is exposed.
            selected = next(((payload, row[9]) for row, origin, (payload, _) in zip(rows, origins, originals[0], strict=True)
                             if row[:5] == raw_key and origin == raw_origin
                             and (not unassociated or (row[6] == source_ip and row[18:21] == (None, None, mapping_state)))
                             and (row[8], row[10], row[11]) == (raw_received, raw_sha256, segment_receipt_sha256)), None)
            if selected is None:
                raise HTTPException(403, "exact Syslog Raw evidence unavailable", headers=_NO_STORE)
            payload, raw_size = selected
            if len(payload) != raw_size or sha256(payload).hexdigest() != raw_sha256:
                raise HTTPException(403, "Syslog Raw digest differs from committed evidence", headers=_NO_STORE)
            return Response(payload, media_type="application/octet-stream", headers={
                **_NO_STORE, "X-NetConsole-Raw-Payload-SHA256": raw_sha256,
                "X-NetConsole-Raw-Receipt-SHA256": segment_receipt_sha256,
            })

        def cursor_for(row):
            return dict(zip(("received_ns", "session_id", "raw_stream_id", "sequence"),
                            (str(row[8]), *(encode_id(value) for value in row[:3])), strict=True))

        return {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id,
            "device_id": encode_id(device), "address_id": encode_id(address),
            "received_from_ns": str(start), "received_before_ns": str(end),
            **({"run_id": encode_id(run)} if run is not None else {}),
            **({"session_id": encode_id(session)} if session is not None else {}),
            "evidence": "ENROLLED_TASKS_RAW_FACTS_RECONCILED", "coverage": "MAPPED_COMMITTED_FACTS_ONLY",
            **({"filter":{"transport":transport,"keyword":keyword}} if transport or keyword else {}),
            "items": [{**cursor_for(row), "run_id": encode_id(row[3]), "segment_id": encode_id(row[4]),
                       "raw_evidence": {"size": row[9], "sha256": row[10], "segment_receipt_sha256": row[11]},
                       "transport": row[5], "source_ip": row[6], "source_port": row[7],
                       "parse_state": row[12], "format": row[13], "priority": row[14], "message": row[15],
                       "reported_time_text": row[16], "device_time_with_offset": row[17],
                       "device_id": encode_id(row[18]), "address_id": encode_id(row[19]), "mapping_state": row[20], "origin":origin,"radio_event":asdict(event)} for row,origin,event in zip(rows,origins,radio,strict=True)],
            "has_more": more, "next_cursor": cursor_for(rows[-1]) if more else None,
        }


    @app.get(f"{_PATH}/syslog-unassociated-facts")
    def syslog_unassociated_facts(
        request: Request,response: Response,site_id: str,requested_launch_id: str,
        source_ip: str,mapping_state: str,received_from_ns: str,received_before_ns: str,
        after_received_ns: str | None=None,after_session_id: str | None=None,
        after_raw_stream_id: str | None=None,after_sequence: str | None=None,
        limit: int=Query(32,ge=1,le=64),
    ):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(enrollment.site_id),launch_id):
            raise HTTPException(409,"persistent V2 History scope changed",headers=_NO_STORE)
        keys=[key for key,_ in request.query_params.multi_items()]
        if len(keys)!=len(set(keys)) or set(keys)-{"site_id","requested_launch_id","source_ip","mapping_state",
                "received_from_ns","received_before_ns","after_received_ns","after_session_id","after_raw_stream_id","after_sequence","limit"}:
            raise HTTPException(400,"invalid enrolled unassociated Syslog query",headers=_NO_STORE)
        if runtime_admission is None:
            raise HTTPException(403,"enrolled History runtime required",headers=_NO_STORE)
        try:
            _require_unassociated_syslog_scope(source_ip, mapping_state)
            start,end=(_id(value,zero=True) for value in (received_from_ns,received_before_ns))
            if not 0<=start<end or end-start>31*86_400*10**9: raise ValueError("invalid Syslog range")
            cursor=(after_received_ns,after_session_id,after_raw_stream_id,after_sequence)
            after=None
            if any(value is not None for value in cursor):
                if any(value is None for value in cursor): raise ValueError("all cursor fields required")
                after=(_id(cursor[0],zero=True),*(_id(value) for value in cursor[1:]))
        except (TypeError,ValueError):
            raise HTTPException(400,"invalid enrolled unassociated Syslog scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        from netconsole.backend.v2_product_runtime_syslog_history import read_enrolled_syslog_page
        try:
            rows,more,origins=read_enrolled_syslog_page(runtime_admission,source_ip=source_ip,mapping_state=mapping_state,
                   received_from_ns=start,received_before_ns=end,after=after,limit=limit,include_origins=True)
        except PermissionError:
            raise HTTPException(403,"exact committed Syslog evidence required",headers=_NO_STORE) from None
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError):
            raise HTTPException(503,"Syslog Raw/Facts evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        def cursor_for(row):
            return dict(zip(("received_ns","session_id","raw_stream_id","sequence"),(str(row[8]),*(encode_id(value) for value in row[:3])),strict=True))
        return {"model":"netconsole-v2-integer","schema_version":1,"site_id":encode_id(enrollment.site_id),"launch_id":launch_id,
                "source_ip":source_ip,"mapping_state":mapping_state,"received_from_ns":str(start),"received_before_ns":str(end),
                "evidence":"ENROLLED_TASKS_RAW_FACTS_RECONCILED","coverage":"UNASSOCIATED_COMMITTED_FACTS_ONLY",
                "items":[{**cursor_for(row),"run_id":encode_id(row[3]),"segment_id":encode_id(row[4]),"transport":row[5],
                           "raw_evidence":{"size":row[9],"sha256":row[10],"segment_receipt_sha256":row[11]},
                           "source_ip":row[6],"source_port":row[7],"parse_state":row[12],"format":row[13],"priority":row[14],
                           "message":row[15],"reported_time_text":row[16],"device_time_with_offset":row[17],
                           "device_id":None,"address_id":None,"mapping_state":row[20],"origin":origin} for row,origin in zip(rows,origins,strict=True)],
                "has_more":more,"next_cursor":cursor_for(rows[-1]) if more else None}

    @app.get(f"{_PATH}/ac-mesh-return")
    @app.get(f"{_PATH}/mr-mesh-return")
    def mr_mesh_return_page(request: Request, response: Response, site_id: str, requested_launch_id: str,
                            device_id: str, address_id: str, after_observed_at_ns: str, before_observed_at_ns: str,
                            after_task_id: str | None = None, role: str | None = None):
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
        from netconsole.application.rail_transit.v2_machine_transfer import _verify_imported_mesh_evidence
        from netconsole.backend.v2_persistent_catalog import _wire_collection_history_item
        operation="AC_MESH_LINK" if request.url.path==f"{_PATH}/ac-mesh-return" else "MR_MESH_LINK"
        _mr_return_scope(request, site_id, requested_launch_id, {
            "site_id","requested_launch_id","device_id","address_id","role","after_observed_at_ns","after_task_id","before_observed_at_ns",
        })
        try:
            target,address=_id(device_id),_id(address_id)
            if operation == "MR_MESH_LINK" and role is None:
                raise ValueError("returned MR Mesh-Link History requires an exact role scope")
            if role is not None and role not in {"PRIMARY", "BACKUP"}:
                raise ValueError("invalid returned Mesh-Link role")
            after=_id(after_observed_at_ns,zero=True)
            before=_id(before_observed_at_ns)
            if not 0<=after<before or before-after>86_400*10**9:
                raise ValueError("bounded 24-hour Mesh History window required")
            cursor=None if after_task_id is None else _id(after_task_id)
        except (TypeError,ValueError):
            raise HTTPException(400,"invalid returned Mesh-Link cursor",headers=_NO_STORE) from None
        try:
            # Stopped, bounded read; exact native files stay pinned throughout
            # each proof verification. Never enumerate a peer's other sites.
            with runtime_admission.hold_site(exclusive=True) as (site,root,held):
                page=read_collection_history(site, operation=operation,device_id=target,address_id=address,
                    after_observed_at_ns=after,after_task_id=cursor,before_observed_at_ns=before,limit=16,role=role)
                items=[]
                for item in page:
                    if item.raw_locator and item.raw_locator.startswith("machine-transfer/"):
                        _verify_imported_mesh_evidence(site,root,held,item,operation=operation)
                        wire=_wire_collection_history_item(item)
                        for field in ("task_id","session_id","site_id","source_id","generation_id","device_id","address_id"):
                            wire[field]=str(wire[field]) if wire[field] is not None else None
                        items.append(wire)
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,KeyError):
            raise HTTPException(503,"returned Mesh-Link evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {"site_id":site_id,"launch_id":launch_id,"operation":operation,"device_id":device_id,"address_id":address_id,
                **({"role": role} if role is not None else {}),
                "evidence":"MACHINE_RETURN_RECONCILED","items":items,"next_cursor":None if len(page)<16 else {
                    "observed_at_ns":str(page[-1].observed_at_ns),"task_id":str(page[-1].task_id)}}

    def _mr_return_scope(request,site_id,requested_launch_id,fields):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(enrollment.site_id),launch_id):
            raise HTTPException(409,"persistent V2 History scope changed",headers=_NO_STORE)
        keys=[key for key,_ in request.query_params.multi_items()]
        if len(keys)!=len(set(keys)) or set(keys)-fields:
            raise HTTPException(400,"invalid returned Mesh-Link scope",headers=_NO_STORE)
        if runtime_admission is None:
            raise HTTPException(403,"enrolled History runtime required",headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)

    @app.get(f"{_PATH}/ac-mesh-return/observations")
    @app.get(f"{_PATH}/mr-mesh-return/observations")
    def returned_mesh_observations(request: Request,response:Response,site_id:str,requested_launch_id:str,
                                  device_id:str,address_id:str,role:str,from_ns:str,before_ns:str,
                                  after_ns:str|None=None,after_task_id:str|None=None):
        from netconsole.backend.v2_product_runtime_mr_history import verified_peer_command
        from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
        from netconsole.repositories.v2_imported_mesh_timeline import read_imported_mesh_timeline
        _mr_return_scope(request,site_id,requested_launch_id,{"site_id","requested_launch_id","device_id","address_id","role",
                                          "from_ns","before_ns","after_ns","after_task_id"})
        operation="AC_MESH_LINK" if request.url.path==f"{_PATH}/ac-mesh-return/observations" else "MR_MESH_LINK"
        try:
            target,address,start,end=(_id(value) for value in (device_id,address_id,from_ns,before_ns))
            if role not in {"PRIMARY","BACKUP"} or not 0<end-start<=31*86400*10**9 or (after_ns is None)!=(after_task_id is None):
                raise ValueError("invalid peer Mesh-Link receive window")
            after=None if after_ns is None else (_id(after_ns),_id(after_task_id))
        except (ValueError,TypeError):
            raise HTTPException(400,"invalid peer Mesh-Link observations scope",headers=_NO_STORE) from None
        try:
            with runtime_admission.hold_site(exclusive=True) as (site,root,_held):
                _require_enrolled_history_target(site,target,address,role)
                page,more=read_imported_mesh_timeline(site,operation=operation,device_id=target,address_id=address,
                                     role=role,start=start,before=end,after=after)
                items=[]
                for item,received in page:
                    items.append(verified_peer_command(site,root,item,received,operation=operation))
        except PermissionError:
            raise HTTPException(403,"peer Mesh-Link observations scope unavailable",headers=_NO_STORE) from None
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,KeyError):
            raise HTTPException(503,"peer Mesh-Link observations evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {"site_id":encode_id(runtime_admission.enrollment.site_id),"launch_id":launch_id,"device_id":encode_id(target),
                "address_id":encode_id(address),"role":role,"from_ns":from_ns,"before_ns":before_ns,"operation":operation,
                "evidence":"MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED","items":items,"has_more":more,
                "next_cursor":None if not more else {"received_ns":items[-1]["received_ns"],"task_id":items[-1]["task_id"]}}

    @app.get(f"{_PATH}/ac-mesh-return/{{task_id}}/raw")
    @app.get(f"{_PATH}/mr-mesh-return/{{task_id}}/raw")
    def mr_mesh_return_raw(request: Request, task_id: str, site_id: str, requested_launch_id: str, device_id: str, address_id: str):
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        from netconsole.application.rail_transit.v2_machine_transfer import _verify_imported_mesh_evidence
        operation="AC_MESH_LINK" if request.url.path.startswith(f"{_PATH}/ac-mesh-return/") else "MR_MESH_LINK"
        _mr_return_scope(request,site_id,requested_launch_id,{"site_id","requested_launch_id","device_id","address_id"})
        try:
            task,target,address=_id(task_id),_id(device_id),_id(address_id)
        except (TypeError,ValueError):
            raise HTTPException(400,"invalid returned Mesh-Link task",headers=_NO_STORE) from None
        try:
            with runtime_admission.hold_site(exclusive=True) as (site,root,held):
                item=read_collection_history_task(site,task)
                if item is None or (item.operation,item.device_id,item.address_id)!=(operation,target,address):
                    raise PermissionError("returned Mesh-Link target differs")
                payload,_=_verify_imported_mesh_evidence(site,root,held,item,operation=operation)
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,KeyError):
            raise HTTPException(503,"returned Mesh-Link evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return Response(payload,media_type="application/octet-stream",headers={**_NO_STORE,
            "X-NetConsole-Raw-Receipt-SHA256":item.raw_receipt_sha256,"X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest()})

    @app.get(f"{_PATH}/resource-return")
    def resource_return_page(request: Request,response: Response,site_id: str,requested_launch_id: str,operation: str,
                             device_id: str,address_id: str,after_observed_at_ns: str,before_observed_at_ns: str,
                             after_task_id: str|None=None,source_id: str|None=None):
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_resource_history
        from netconsole.backend.v2_persistent_catalog import _wire_collection_history_item
        _mr_return_scope(request,site_id,requested_launch_id,{"site_id","requested_launch_id","operation","device_id","address_id",
            "after_observed_at_ns","before_observed_at_ns","after_task_id","source_id"})
        if operation not in {"AC_FIT_AP_RESOURCES","SWITCH_PORT_INVENTORY","SWITCH_LLDP","FIT_AP_OPTICAL"}:
            raise HTTPException(400,"unsupported resource return operation",headers=_NO_STORE)
        try:
            target,address=_id(device_id),_id(address_id)
            lower,upper=_id(after_observed_at_ns,zero=True),_id(before_observed_at_ns)
            if not 0<=lower<upper or upper-lower>86_400*10**9: raise ValueError("bounded History window required")
            cursor=None if after_task_id is None else _id(after_task_id)
            source=None if source_id is None else _id(source_id)
        except (TypeError,ValueError):
            raise HTTPException(400,"invalid returned resource scope",headers=_NO_STORE) from None
        try:
            with runtime_admission.hold_site(exclusive=True) as (site,root,held):
                page=read_collection_history(site,operation=operation,device_id=target,address_id=address,
                    after_observed_at_ns=lower,before_observed_at_ns=upper,after_task_id=cursor,limit=16)
                items=[];sources={}
                for item in page:
                    if not item.raw_locator or not item.raw_locator.startswith("machine-transfer/"): continue
                    _,_,facts,evidence,name,observed_at=verify_imported_resource_history(site,root,held,item)
                    sources[str(item.source_id)]=name
                    if source is not None and source!=item.source_id: continue
                    wire=_wire_collection_history_item(item)
                    for key in ("task_id","session_id","site_id","source_id","generation_id","device_id","address_id"):
                        wire[key]=str(wire[key]) if wire[key] is not None else None
                    items.append({**wire,"source_name":name,"capture_at_ns":str(observed_at),"resource_evidence":evidence,
                                  "observations":facts})
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,KeyError):
            raise HTTPException(503,"returned resource evidence unavailable",headers=_NO_STORE) from None
        if not lease_active(): raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {"site_id":site_id,"launch_id":launch_id,"operation":operation,"device_id":device_id,"address_id":address_id,
            "evidence":"MACHINE_RESOURCE_RETURN_RECONCILED","items":items,"sources":[{"source_id":key,"name":name} for key,name in sources.items()],
            "next_cursor":None if len(page)<16 else {"observed_at_ns":str(page[-1].observed_at_ns),"task_id":str(page[-1].task_id)}}

    @app.get(f"{_PATH}/resource-return/{{task_id}}/raw")
    def resource_return_raw(request: Request,task_id: str,site_id: str,requested_launch_id: str,operation: str,device_id: str,address_id: str):
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_resource_history
        _mr_return_scope(request,site_id,requested_launch_id,{"site_id","requested_launch_id","operation","device_id","address_id"})
        if operation not in {"AC_FIT_AP_RESOURCES","SWITCH_PORT_INVENTORY","SWITCH_LLDP","FIT_AP_OPTICAL"}:
            raise HTTPException(400,"unsupported resource return operation",headers=_NO_STORE)
        try:
            task,target,address=_id(task_id),_id(device_id),_id(address_id)
            with runtime_admission.hold_site(exclusive=True) as (site,root,held):
                item=read_collection_history_task(site,task)
                if item is None or (item.operation,item.device_id,item.address_id)!=(operation,target,address):
                    raise PermissionError("returned resource target differs")
                payload,*_=verify_imported_resource_history(site,root,held,item)
        except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,KeyError):
            raise HTTPException(503,"returned resource evidence unavailable",headers=_NO_STORE) from None
        if not lease_active(): raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return Response(payload,media_type="application/octet-stream",headers={**_NO_STORE,
            "X-NetConsole-Raw-Receipt-SHA256":item.raw_receipt_sha256,"X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest()})
