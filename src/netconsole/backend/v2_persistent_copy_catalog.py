"""Actual authenticated product read-only Catalog over stopped-copy manifest evidence.

This app has no production enrollment, writer owners, collector grant consumer,
source database, or generic path/SQL API. Stable Catalog/Facts queries are
shared with the normal product; only the HTTP read surface is bound here.
"""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from ipaddress import ip_address
import json
import re
import sqlite3
import socket
from threading import Event, Thread

import uvicorn

from fastapi import FastAPI, HTTPException, Query, Request, Response
from starlette.responses import JSONResponse

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_catalog import _install_catalog_device_reads, _optional_id, _read_catalog, _wire_item, _wire_page, _wire_collection_history_item
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history, read_collection_raw_evidence, read_collection_task,
)
from netconsole.backend.v2_unattended_history_export import build_v2_unattended_history_export
from netconsole.backend.v2_product_copy_reader import copy_reader_binding, hold_approved_product_copy_reader
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
from netconsole.backend.v2_persistent_history_index import _id, _wire_cursor, _wire_item as _wire_history_item
from netconsole.backend.v2_persistent_quick_ping_history import (
    page_verified_quick_ping_history, parse_quick_ping_history_range,
)
from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.core.v2_history_index_scope import HistoryIndexCursor, HistoryIndexSelection, history_utc_millis
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_site_copy_read import TrustedStoppedSiteCopyEnrollment, open_verified_stopped_site_copy
from netconsole.repositories.v2_persistent_history_index import HistoryIndexCursorInvalid, HistoryIndexUnavailable, read_history_index
from netconsole.repositories.v2_persistent_quick_ping_facts import read_stopped_copy_quick_ping_facts
from netconsole.repositories.v2_persistent_heartbeat_facts import read_stopped_copy_heartbeat_fact
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_stopped_copy_syslog_facts, read_stopped_copy_unassociated_syslog_facts,
)

_NO_STORE = {"Cache-Control": "no-store"}


class _ReadOnlyCopyMethods:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] not in {"GET", "HEAD"}:
            await JSONResponse(
                {"detail": "stopped site copy is read-only"}, status_code=405, headers=_NO_STORE,
            )(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
        else:
            await self.app(scope, receive, send)


@contextmanager
def open_v2_stopped_copy_catalog(
    enrollment: TrustedStoppedSiteCopyEnrollment, manifest: bytes, *, session_token: str, launch_id: str, pin_destination=None,
):
    """One independently verified copied site, not a normal product writable root."""
    if (
        type(enrollment) is not TrustedStoppedSiteCopyEnrollment or type(manifest) is not bytes
        or not isinstance(session_token, str) or not 32 <= len(session_token) <= 256
        or re.fullmatch("[A-Za-z0-9_-]+", session_token) is None
        or not isinstance(launch_id, str) or re.fullmatch("[0-9a-f]{32}", launch_id) is None
    ):
        raise PermissionError("invalid stopped-copy product session")
    with open_verified_stopped_site_copy(enrollment, manifest, **({"pin_destination":pin_destination} if pin_destination is not None else {})) as site:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        app.add_middleware(_ReadOnlyCopyMethods)
        app.add_middleware(DesktopSessionMiddleware, token=session_token)
        from netconsole.backend.v2_runtime_diagnostics import install_runtime_request_diagnostics
        install_runtime_request_diagnostics(app,site,launch_id,stopped_copy=True)
        app.state.begin_copy_shutdown = site.begin_shutdown
        app.state.wait_copy_drained = site.wait_drained
        profile=IntegerCatalog(site).get_site_profile()
        if profile is not None and isinstance(profile.display_name,str) and profile.display_name.strip() and len(profile.display_name)<=255 and all(ord(c)>=32 and ord(c)!=127 for c in profile.display_name):
            app.state.verified_site_label=profile.display_name
        # The existing lease has already validated the exact canonical source
        # manifest and pinned every destination entry. This is a bounded
        # aggregate of that immutable input, not another filesystem scan or
        # a claim that all historical business records were collected.
        entries = json.loads(manifest)["entries"]
        files = [entry for entry in entries if "bytes" in entry]
        copy_verification = {
            "scope": "STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN",
            "manifest_sha256": enrollment.approved_manifest_sha256,
            "file_count": len(files),
            "directory_count": len(entries) - len(files),
            "total_bytes": sum(entry["bytes"] for entry in files),
        }
        binding = {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
        }

        def scope(site_id, response):
            if site_id != str(site.site_id):
                raise HTTPException(409, "stopped-copy site scope changed", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return IntegerCatalog(site)

        @app.get("/api/v2/integer/ready")
        def ready(response: Response):
            scope(str(site.site_id), response)
            return {**binding, "status": "ready", "profile": "persistent-readonly", "stopped_copy_readonly": True,
                    "copy_verification": copy_verification}

        _install_catalog_device_reads(app, scope, binding)
        from netconsole.backend.v2_stopped_copy_mesh_history import install_stopped_copy_mesh_history
        install_stopped_copy_mesh_history(app,site,launch_id,enrollment.approved_manifest_sha256,scope)
        from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
        install_persisted_task_history(app, site, launch_id, None, stopped_copy=True)

        @app.get("/api/v2/integer/catalog/organizations")
        def organizations(response: Response, site_id: str, after_id: str | None = None,
                          limit: int = Query(100, ge=1, le=500)):
            catalog = scope(site_id, response)
            page = _read_catalog(lambda: catalog.list_organizations(after_id=_optional_id(after_id), limit=limit))
            return {**binding, **_wire_page(page)}

        @app.get("/api/v2/integer/catalog/site-profile")
        def site_profile(response: Response, site_id: str):
            catalog = scope(site_id, response)
            profile = _read_catalog(catalog.get_site_profile)
            if profile is None:
                raise HTTPException(404, "persistent V2 site profile not found", headers=_NO_STORE)
            return {**binding, "site_profile": _wire_item(profile)}

        install_persistent_fit_ap_optical_route(app, site, launch_id)
        install_persistent_fit_ap_resources_route(app, site, launch_id)
        install_persistent_switch_lldp_route(app, site, launch_id)
        install_persistent_switch_ports_route(app, site, launch_id)
        install_persistent_trackside_ap_route(app, site, launch_id)
        # The copied site is for read/analysis only. Do not expose the
        # private export callback installed by the shared AP table.
        app.state.capture_trackside_ap_workbook = None

        @app.get("/api/v2/integer/collection-history")
        def copy_collection_history(
            request: Request, response: Response, site_id: str, requested_launch_id: str, operation: str,
            device_id: str, address_id: str, after_observed_at_ns: str = "0",
            before_observed_at_ns: str | None = None, limit: int = Query(100, ge=1, le=100),
            after_task_id: str | None = None,
        ) -> dict:
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy collection History scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "operation", "device_id", "address_id",
                "after_observed_at_ns", "before_observed_at_ns", "after_task_id", "limit",
            }:
                raise HTTPException(400, "invalid stopped-copy collection History query", headers=_NO_STORE)
            try:
                device, address = _id(device_id), _id(address_id)
                after = _id(after_observed_at_ns, zero=True)
                before = None if before_observed_at_ns is None else _id(before_observed_at_ns)
                cursor = None if after_task_id is None else _id(after_task_id)
                with site.transaction_guard():
                    items = read_collection_history(site, operation=operation, device_id=device, address_id=address,
                        after_observed_at_ns=after, before_observed_at_ns=before, after_task_id=cursor, limit=limit)
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid stopped-copy collection History scope", headers=_NO_STORE) from None
            except (OSError, sqlite3.DatabaseError, RuntimeError):
                raise HTTPException(503, "stopped-copy collection History unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            last = items[-1] if len(items) == limit else None
            return {**binding, "operation":operation, "device_id":encode_id(device), "address_id":encode_id(address),
                    "evidence":"MANIFEST_BOUND_COLLECTION_HISTORY_INDEX", "items":[_wire_collection_history_item(item) for item in items],
                    "next_cursor":None if last is None else {"observed_at_ns":str(last.observed_at_ns),"task_id":encode_id(last.task_id)}}

        @app.get("/api/v2/integer/collection-history/{task_id}/raw")
        def copy_collection_raw(request: Request, response: Response, task_id: str, site_id: str, requested_launch_id: str) -> Response:
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy collection Raw scope changed", headers=_NO_STORE)
            if sorted(key for key,_ in request.query_params.multi_items()) != ["requested_launch_id","site_id"]:
                raise HTTPException(400, "invalid stopped-copy collection Raw query", headers=_NO_STORE)
            try:
                task = _id(task_id)
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid stopped-copy collection task identity", headers=_NO_STORE) from None
            try:
                with site.transaction_guard():
                    item, payload, _receipt = read_collection_raw_evidence(site, task)
                    status = read_collection_task(site, task)
                    state = {"OBSERVED":"COMPLETED","RAW_ONLY":"RAW_ONLY"}.get(item.outcome)
                    if (item.operation == "SYSLOG" or state is None or status is None
                        or (status.task_id,status.session_id,status.operation,status.state,status.outcome,status.fact_count,status.completed_at_ns)
                        != (item.task_id,item.session_id,item.operation,state,item.outcome,item.fact_count,item.observed_at_ns)):
                        raise ValueError("copied Tasks and indexed Raw binding differ")
            except LookupError:
                raise HTTPException(404, "stopped-copy indexed Raw evidence not found", headers=_NO_STORE) from None
            except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
                raise HTTPException(503, "stopped-copy indexed Raw evidence unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            return Response(content=payload,media_type="text/plain",headers={**_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256":item.raw_receipt_sha256,
                "X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest()})

        @app.get("/api/v2/integer/unattended/history/export")
        def unattended_history_export(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            operation: str, from_at: str, before_at: str, device_id: str | None = None,
            address_id: str | None = None, format: str = "json",
        ) -> Response:
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy V2 unattended export scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "operation", "from_at", "before_at",
                "device_id", "address_id", "format",
            }:
                raise HTTPException(400, "invalid V2 unattended export query", headers=_NO_STORE)
            if format != "json":
                raise HTTPException(400, "V2 无人值守导出仅支持 JSON", headers=_NO_STORE)
            try:
                payload = build_v2_unattended_history_export(
                    site, operation=operation, from_at=from_at, before_at=before_at,
                    device_id=_optional_id(device_id), address_id=_optional_id(address_id),
                    read_history=read_collection_history, read_task=read_collection_task,
                    read_raw=read_collection_raw_evidence,
                )
            except LookupError as exc:
                raise HTTPException(404, str(exc), headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(409, str(exc), headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            return Response(
                content=payload, media_type="application/json", headers={
                    **_NO_STORE,
                    "Content-Disposition": f'attachment; filename="netconsole-v2-unattended-{operation.lower()}.json"',
                },
            )

        @app.get("/api/v2/integer/history-index")
        def history_index(
            request: Request, response: Response, site_id: str, requested_launch_id: str, kind: str,
            device_id: str, address_id: str, role: str, received_from: str, received_before: str,
            after_received_utc: str | None = None, after_collection_id: str | None = None,
            after_sequence: str | None = None, limit: int = Query(32, ge=1, le=100),
        ):
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy history scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "kind", "device_id", "address_id", "role",
                "received_from", "received_before", "after_received_utc", "after_collection_id", "after_sequence", "limit",
            }:
                raise HTTPException(400, "invalid History metadata query", headers=_NO_STORE)
            try:
                selection = HistoryIndexSelection(kind, _id(device_id), _id(address_id), role,
                                                  history_utc_millis(received_from), history_utc_millis(received_before))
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
            try:
                items, more = read_history_index(site, selection, after=cursor, limit=limit)
            except HistoryIndexCursorInvalid:
                raise HTTPException(400, "invalid History metadata cursor", headers=_NO_STORE) from None
            except HistoryIndexUnavailable:
                raise HTTPException(503, "copied History index unavailable; copy unchanged", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied History metadata unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id, "kind": kind,
                "device_id": encode_id(selection.device_id), "address_id": encode_id(selection.address_id), "role": role,
                "received_from": selection.received_from, "received_before": selection.received_before,
                "evidence": "COMMITTED_FACT_METADATA_ONLY", "coverage": "RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
                "items": [_wire_history_item(item, kind) for item in items], "has_more": more,
                "next_cursor": _wire_cursor(items[-1].cursor()) if more else None,
            }

        @app.get("/api/v2/integer/history-index/heartbeat-fact")
        def heartbeat_fact(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            run_id: str, sequence: str, source_id: str, generation_id: str, device_id: str,
            address_id: str, role: str, received_utc: str,
        ):
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy Heartbeat scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "run_id", "sequence", "source_id", "generation_id",
                "device_id", "address_id", "role", "received_utc",
            }:
                raise HTTPException(400, "invalid copied Heartbeat Fact query", headers=_NO_STORE)
            try:
                ids = tuple(_id(value) for value in (run_id, sequence, source_id, generation_id, device_id, address_id))
                if role not in {"PRIMARY", "BACKUP"} or received_utc != history_utc_millis(received_utc):
                    raise ValueError("invalid copied Heartbeat selection")
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid copied Heartbeat Fact scope", headers=_NO_STORE) from None
            try:
                row = read_stopped_copy_heartbeat_fact(
                    site, **dict(zip(("run_id", "sequence", "source_id", "generation_id", "device_id", "address_id"),
                                    ids, strict=True)), role=role, received_utc=received_utc,
                )
            except PermissionError:
                if not site.active():
                    raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE) from None
                raise HTTPException(403, "exact copied Heartbeat observation required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied Heartbeat Fact unavailable", headers=_NO_STORE) from None
            return {
                **binding, **{name: encode_id(value) for name, value in zip(("run_id", "sequence", "source_id",
                    "generation_id", "device_id", "address_id"), ids, strict=True)},
                "role": role, "received_utc": received_utc, "evidence": "MANIFEST_BOUND_COMMITTED_FACTS",
                "fact": {"observed_target": row[8], "received_at": row[9],
                         "probe_sequence": encode_id(row[10]) if row[10] else 0,
                         "outcome": row[11], "rtt_ms": row[12], "timeout_ms": row[13]},
            }

        @app.get("/api/v2/integer/history-index/syslog-facts")
        def syslog_facts(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            device_id: str, address_id: str, received_from_ns: str, received_before_ns: str,
            after_received_ns: str | None = None, after_session_id: str | None = None,
            after_raw_stream_id: str | None = None, after_sequence: str | None = None,
            limit: int = Query(32, ge=1, le=64),
        ):
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy Syslog scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "device_id", "address_id", "received_from_ns",
                "received_before_ns", "after_received_ns", "after_session_id", "after_raw_stream_id",
                "after_sequence", "limit",
            }:
                raise HTTPException(400, "invalid copied Syslog Facts query", headers=_NO_STORE)
            try:
                device, address = _id(device_id), _id(address_id)
                start, end = (_id(value, zero=True) for value in (received_from_ns, received_before_ns))
                if not 0 <= start < end or end - start > 31 * 86_400 * 10**9:
                    raise ValueError("invalid copied Syslog range")
                after = None
                cursor = (after_received_ns, after_session_id, after_raw_stream_id, after_sequence)
                if any(value is not None for value in cursor):
                    if any(value is None for value in cursor):
                        raise ValueError("all copied Syslog cursor fields required")
                    after = (_id(cursor[0], zero=True), *(_id(value) for value in cursor[1:]))
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid copied Syslog Facts scope", headers=_NO_STORE) from None
            try:
                rows, more = read_stopped_copy_syslog_facts(
                    site, device_id=device, address_id=address, received_from_ns=start,
                    received_before_ns=end, after=after, limit=limit,
                )
            except PermissionError:
                if not site.active():
                    raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE) from None
                raise HTTPException(403, "exact copied Syslog cursor required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied Syslog Facts unavailable", headers=_NO_STORE) from None

            def cursor_for(row):
                return dict(zip(("received_ns", "session_id", "raw_stream_id", "sequence"),
                                (str(row[8]), *(encode_id(value) for value in row[:3])), strict=True))

            return {**binding, "device_id": encode_id(device), "address_id": encode_id(address),
                    "received_from_ns": str(start), "received_before_ns": str(end),
                    "evidence": "MANIFEST_BOUND_COMMITTED_FACTS", "coverage": "MAPPED_COMMITTED_FACTS_ONLY",
                    "items": [{**cursor_for(row), "run_id": encode_id(row[3]), "segment_id": encode_id(row[4]),
                               "transport": row[5], "source_ip": row[6], "source_port": row[7],
                               "parse_state": row[12], "format": row[13], "priority": row[14], "message": row[15],
                               "reported_time_text": row[16], "device_time_with_offset": row[17],
                               "device_id": encode_id(row[18]), "address_id": encode_id(row[19]),
                               "mapping_state": row[20]} for row in rows],
                    "has_more": more, "next_cursor": cursor_for(rows[-1]) if more else None}

        @app.get("/api/v2/integer/history-index/syslog-unassociated-facts")
        def syslog_unassociated_facts(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            source_ip: str, mapping_state: str, received_from_ns: str, received_before_ns: str,
            after_received_ns: str | None = None, after_session_id: str | None = None,
            after_raw_stream_id: str | None = None, after_sequence: str | None = None,
            limit: int = Query(32, ge=1, le=64),
        ):
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy Syslog scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "source_ip", "mapping_state", "received_from_ns",
                "received_before_ns", "after_received_ns", "after_session_id", "after_raw_stream_id",
                "after_sequence", "limit",
            }:
                raise HTTPException(400, "invalid copied unassociated Syslog query", headers=_NO_STORE)
            try:
                if ("%" in source_ip or str(ip_address(source_ip)) != source_ip
                        or mapping_state not in {"UNMAPPED", "AMBIGUOUS"}):
                    raise ValueError("exact saved source/state required")
                start, end = (_id(value, zero=True) for value in (received_from_ns, received_before_ns))
                if not 0 <= start < end or end - start > 31 * 86_400 * 10**9:
                    raise ValueError("invalid copied Syslog range")
                after = None
                cursor = (after_received_ns, after_session_id, after_raw_stream_id, after_sequence)
                if any(value is not None for value in cursor):
                    if any(value is None for value in cursor):
                        raise ValueError("all copied Syslog cursor fields required")
                    after = (_id(cursor[0], zero=True), *(_id(value) for value in cursor[1:]))
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid copied unassociated Syslog scope", headers=_NO_STORE) from None
            try:
                rows, more = read_stopped_copy_unassociated_syslog_facts(
                    site, source_ip=source_ip, mapping_state=mapping_state, received_from_ns=start,
                    received_before_ns=end, after=after, limit=limit,
                )
            except PermissionError:
                if not site.active():
                    raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE) from None
                raise HTTPException(403, "exact copied Syslog cursor required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied unassociated Syslog Facts unavailable", headers=_NO_STORE) from None

            def cursor_for(row):
                return dict(zip(("received_ns", "session_id", "raw_stream_id", "sequence"),
                                (str(row[8]), *(encode_id(value) for value in row[:3])), strict=True))

            return {**binding, "source_ip": source_ip, "mapping_state": mapping_state,
                    "received_from_ns": str(start), "received_before_ns": str(end),
                    "evidence": "MANIFEST_BOUND_COMMITTED_FACTS", "coverage": "UNASSOCIATED_COMMITTED_FACTS_ONLY",
                    "items": [{**cursor_for(row), "run_id": encode_id(row[3]), "segment_id": encode_id(row[4]),
                               "transport": row[5], "source_ip": row[6], "source_port": row[7],
                               "parse_state": row[12], "format": row[13], "priority": row[14], "message": row[15],
                               "reported_time_text": row[16], "device_time_with_offset": row[17],
                               "device_id": None, "address_id": None, "mapping_state": row[20]} for row in rows],
                    "has_more": more, "next_cursor": cursor_for(rows[-1]) if more else None}

        @app.get("/api/v2/integer/quick-ping/history")
        def quick_ping_history(
            request: Request, response: Response, site_id: str, launch_id: str, task_id: str, session_id: str,
            prior_launch_id: str | None = None,
            after_probe_sequence: int | None = Query(default=None, ge=0, le=2),
            limit: int | None = Query(default=None, ge=1, le=3),
            received_from: str | None = None, received_before: str | None = None,
        ):
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "stopped-copy launch scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "launch_id", "task_id", "session_id", "prior_launch_id",
                "after_probe_sequence", "limit", "received_from", "received_before",
            }:
                raise HTTPException(400, "invalid copied Quick Ping History query", headers=_NO_STORE)
            # An independently opened copy has no current-launch collector.
            if prior_launch_id is None or prior_launch_id == launch_id:
                raise HTTPException(403, "copied Quick Ping History requires its prior launch", headers=_NO_STORE)
            if re.fullmatch("[a-f0-9]{32}", prior_launch_id) is None:
                raise HTTPException(400, "invalid copied Quick Ping prior launch", headers=_NO_STORE)
            requested_task, requested_session = _optional_id(task_id), _optional_id(session_id)
            try:
                received_range = parse_quick_ping_history_range(received_from, received_before)
            except ValueError:
                raise HTTPException(400, "invalid Quick Ping History receive range", headers=_NO_STORE) from None
            page_meta = {}
            try:
                target, probes = read_stopped_copy_quick_ping_facts(
                    site, task_id=requested_task, session_id=requested_session, prior_launch_id=prior_launch_id,
                )
                if after_probe_sequence is not None or limit is not None or received_range is not None:
                    probes, cursor = page_verified_quick_ping_history(
                        probes, after=after_probe_sequence, limit=3 if limit is None else limit,
                        received_range=received_range,
                    )
                    page_meta = {"has_more": cursor is not None, "next_cursor": cursor}
            except PermissionError:
                if not site.active():
                    raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE) from None
                raise HTTPException(403, "exact completed copied Quick Ping scope required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied Quick Ping History unavailable", headers=_NO_STORE) from None
            return {
                **binding, **page_meta, "task_id": encode_id(requested_task), "session_id": encode_id(requested_session),
                "prior_launch_id": prior_launch_id, "evidence": "MANIFEST_BOUND_COMMITTED_FACTS",
                "target": {"device_id": encode_id(target.device_id), "address_id": encode_id(target.address_id),
                           "role": target.role, "approved_address": None},
                "facts": [
                    {"probe_sequence": p.probe_sequence, "received_at": p.received_at,
                     "outcome": p.outcome, "rtt_ms": p.rtt_ms}
                    for p in probes
                ],
            }

        yield app


def serve_stopped_copy_from_parent(
    control, output, *, operator, request, read_control, event, mount_renderer,
):
    """The actual managed product child copy-only mode, with no source enrollment or writer."""
    with ExitStack() as held:
        pin_destination=None
        if "copy_reader_selection" in request:
            from netconsole.backend.v2_product_copy_reader import hold_selected_copy_reader
            from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection,read_approved_catalog_receipt
            from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory
            from pathlib import Path
            selected=request["copy_reader_selection"]
            if type(selected) is not dict or selected.keys()!={"directory","manifest_path"} or not all(type(v) is str for v in selected.values()):
                raise PermissionError("invalid private selected copy")
            origin=read_fixed_catalog_selection(operator)
            receipt=read_approved_catalog_receipt(origin.location,expected_site_id=origin.site_id,expected_site_schema=3,additive=origin.additive)
            enrollment,manifest,binding=held.enter_context(hold_selected_copy_reader(operator,receipt.root,Path(selected["directory"]),Path(selected["manifest_path"])))
            pin_destination=pin_selected_windows_directory
        else:
            enrollment, manifest = held.enter_context(hold_approved_product_copy_reader(operator))
            binding=copy_reader_binding(enrollment)
        if binding != request["copy_reader_digest"]:
            raise PermissionError("copy reader approval changed since native confirmation")
        app = held.enter_context(open_v2_stopped_copy_catalog(
            enrollment, manifest, session_token=request["session_token"], launch_id=request["launch_id"],pin_destination=pin_destination,
        ))
        held.enter_context(pin_operator_private_windows_profile(operator / "catalog-runtime"))
        mount_renderer(app)
        listener = held.enter_context(closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)))
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(
            app, access_log=False, log_config=None, proxy_headers=False, lifespan="off",
            timeout_keep_alive=3, timeout_graceful_shutdown=5, limit_concurrency=16,
        ))

        clean_shutdown = Event()

        def stop():
            try:
                # No copy, export, mutation or collection commands exist.
                if read_control(control) == {"command": "shutdown"}:
                    clean_shutdown.set()
            except (OSError, ValueError):
                pass
            finally:
                # Revoke the read lease before requesting server exit. SQLite
                # work in a sync route checks cancellation on its own thread.
                app.state.begin_copy_shutdown()
                server.should_exit = True

        event(output, "listening", port=listener.getsockname()[1], site_id=str(enrollment.site_id),
              site_choices=[str(enrollment.site_id)], requested_launch_id=request["launch_id"],
              launch_id=request["launch_id"], stopped_copy_readonly=True,
              **({"site_labels":{str(enrollment.site_id):app.state.verified_site_label}} if hasattr(app.state,"verified_site_label") else {}))
        Thread(target=stop, name="v2-copy-readonly-control", daemon=True).start()
        server.run(sockets=[listener])
        if not server.started or not clean_shutdown.is_set() or not app.state.wait_copy_drained():
            return 1
    event(output, "closed")
    return 0


__all__ = ["open_v2_stopped_copy_catalog", "serve_stopped_copy_from_parent"]
