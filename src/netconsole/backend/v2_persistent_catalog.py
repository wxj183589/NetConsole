"""Authenticated, optional persistent V2 Catalog capability; no legacy fallback."""
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import os
import csv
from io import BytesIO, StringIO
from logging import getLogger
from pathlib import Path
import re
from secrets import token_hex
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic, time_ns

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from netconsole.application.rail_transit.v2_integer_syslog_desktop import IntegerSyslogDesktopRuntime
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    PublishedQuickPingCompletion, _select_verified_quick_ping_raw, read_approved_quick_ping_raw,
    read_enrolled_quick_ping_completion,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import quick_ping_configuration
from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    SyslogListenerConfig, syslog_listener_revision,
)
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication
from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped
from netconsole.backend.v2_persistent_collection_admission import (
    catalog_collection_job_id, open_catalog_collection_scheduler, run_catalog_collection, CatalogRuntimeResourceProbe,
    wait_for_catalog_connection_capacity,
)
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
from netconsole.backend.v2_persistent_ac_resources import install_persistent_ac_resource_route
from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_mesh_collect_route, install_persistent_mr_switch_history_collect_route
from netconsole.backend.v2_product_mr_mesh_approval import ProductMrMeshOwner
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch
from netconsole.backend.v2_product_runtime_quick_ping_recovery import (
    read_failed_quick_ping_history, read_interrupted_quick_ping_raw,
)
from netconsole.repositories.v2_unattended_live_summary import read_unattended_live_summary, BUCKET_MS, WINDOW_SECONDS
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_ac_mesh_approval import ProductAcMeshOwner
from netconsole.backend.v2_persistent_ac_mesh_link import install_persistent_ac_mesh_collect_route
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_ground_switch_cycle import (
    SWITCH_CYCLE_RESULT_OWNER,
    SWITCH_ROUND_UNCONFIRMED,
    reserve_ground_switch_cycle,
)
from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.backend.v2_persistent_heartbeat import install_persistent_heartbeat_routes
from netconsole.backend.v2_persistent_heartbeat_history import (
    TrustedProductHeartbeatHistoryReader, install_persistent_heartbeat_history_route,
)
from netconsole.backend.v2_product_heartbeat_approval import ProductHeartbeatFactory
from netconsole.backend.v2_persistent_history_index import (
    TrustedProductHistoryIndexReader, install_persistent_history_index_route,
)
from netconsole.backend.v2_product_syslog_approval import ProductSyslogFactory
from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog, install_runtime_syslog_settings_route
from netconsole.core.v2_unattended_plan_contract import (
    AC_MESH_PLAN_FIELD, AC_MESH_WIRE_FIELD, AC_PLAN_FIELD, MR_RADIO_PLAN_FIELD, MR_RADIO_WIRE_FIELD,
    OPTICAL_PLAN_FIELD, SWITCH_PLAN_FIELD, is_unattended_switch_ac_plan,
    is_unattended_switch_syslog_plan,
)
from netconsole.backend.v2_persistent_quick_ping_history import (
    TrustedQuickPingHistoryReader, TrustedQuickPingPriorRunReader, VerifiedQuickPingPriorHistory, page_verified_quick_ping_history,
    parse_quick_ping_history_range,
)
from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.backend.v2_persistent_unattended import UnattendedCycleOwner, install_persistent_unattended_routes
from netconsole.backend.v2_persistent_syslog_history import (
    TrustedProductSyslogHistoryReader, install_persistent_syslog_history_route,
)
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_device_metadata import read_device_metadata, write_device_metadata, DeviceMetadataConflict, validate_device_metadata_values
from netconsole.repositories.v2_persistent_device_engineering import (
    write_device_engineering, DeviceEngineeringConflict, validate_device_engineering_fields,
)
from netconsole.repositories.v2_persistent_catalog import (
    TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment, open_pinned_catalog_scope,
    open_pinned_live_static_catalog_scope,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_closed_collection_raw, read_closed_collection_task, read_collection_history, read_collection_raw_evidence,
    read_collection_history_task, read_collection_task,
    validate_collection_history_tasks_binding,
)
from netconsole.backend.v2_unattended_history_export import (
    build_enrolled_unattended_history_export, build_v2_unattended_history_export, iter_enrolled_export,
)
from netconsole.backend.v2_persistent_catalog_writer import (
    PersistentCatalogWriteBlocked, PersistentCatalogWriteOwner, PersistentCatalogWriteSession,
)
from netconsole.repositories.v2_persistent_syslog_facts import read_native_syslog_listener_settings
from netconsole.repositories.v2_resident_probe_execution import ResidentProbeExecution
from netconsole.repositories.v2_static_catalog_export import export_static_catalog

_NO_STORE = {"Cache-Control": "no-store"}
_RESIDENT_JOURNAL_READ_UNCONFIRMED = "RESIDENT_JOURNAL_READ_UNCONFIRMED"


def _select_enrolled_quick_ping_raw(probes, raw_pairs, *, origin, probe_sequence, receipt_sha256):
    matching_fact = next((fact for fact in probes if fact.probe_sequence == probe_sequence), None)
    if origin != "NATIVE_CAPTURE" or matching_fact is None or matching_fact.receipt_sha256 != receipt_sha256:
        raise PermissionError("Quick Ping Raw differs from enrolled completion Facts")
    return _select_verified_quick_ping_raw(raw_pairs, receipt_sha256)


def _quick_ping_failed_history_fields(raw_receipts):
    return {"evidence": "ENROLLED_TASKS_RAW_DEADLINE_RECONCILED", "reason": "QUICK_PING_NATIVE_DEADLINE",
            "raw_receipts": raw_receipts}


_logger = getLogger(__name__)


def _heartbeat_batch_status(result: dict) -> str:
    """Map the batch's declared terminal state without inferring success from counts."""
    state = result["state"]
    if state == "COMPLETED":
        return "COMPLETED"
    if state == "PARTIAL":
        return "PARTIAL"
    if state == "CANCELLED":
        return "CANCELLED"
    return "UNCONFIRMED"


def _optional_id(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError as exc:
        raise HTTPException(400, "invalid persistent V2 identity", headers=_NO_STORE) from exc


def _wire_optional_id(value: object, *, allow_none: bool = False) -> int | None:
    """Reject JSON integers that JavaScript cannot represent exactly."""
    if value is None and allow_none:
        return None
    if type(value) is int:
        if value > 2**53 - 1:
            raise ValueError("persistent V2 identity exceeds JSON safe integer range")
        return require_id(value)
    if type(value) is not str:
        raise ValueError("persistent V2 identity must be decimal text or a safe integer")
    return _optional_id(value)


def _wire_item(row) -> dict:
    payload = {
        key: encode_id(value) if value is not None and key.endswith("_id") else value
        for key, value in asdict(row).items() if not (key == "retired" and value is None)
    }
    if "engineering_updated_at_ns" in payload:
        payload["engineering_attributes"] = {
            "project_phase": payload.pop("project_phase"),
            "debugging_status": payload.pop("debugging_status"),
            "work_scope_status": payload.pop("work_scope_status"),
            "work_scope_reason": payload.pop("work_scope_reason"),
            "updated_at_ns": None if payload["engineering_updated_at_ns"] is None else str(payload["engineering_updated_at_ns"]),
        }
        payload.pop("engineering_updated_at_ns")
    return payload


def _wire_page(page) -> dict:
    return {
        "has_more": page.has_more,
        "next_cursor": None if page.next_cursor is None else encode_id(page.next_cursor),
        "items": [_wire_item(row) for row in page.items],
    }


def _wire_collection_history_item(item) -> dict:
    payload = asdict(item)
    for key in ("task_id", "session_id", "site_id", "source_id", "generation_id", "device_id", "address_id"):
        if payload[key] is not None:
            payload[key] = encode_id(payload[key])
    payload["observed_at_ns"] = str(payload["observed_at_ns"])
    return payload


def _read_catalog[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except (OSError, sqlite3.DatabaseError, ValueError) as exc:
        raise HTTPException(503, "persistent V2 Catalog unavailable", headers=_NO_STORE) from exc


def _install_catalog_device_reads(app, scope, binding):
    """Use the same native device queries for live and independently opened copy views."""
    _install_catalog_device_list(app, scope, binding)
    _install_catalog_device_import_template(app, scope, binding)
    _install_catalog_device_archive_export(app, scope, binding)
    _install_catalog_related_device_reads(app, scope, binding)


def _install_catalog_ordinary_device_reads(app, scope, binding):
    """Only ordinary list and archive export on a read-only site."""
    _install_catalog_device_list(app, scope, binding)
    _install_catalog_device_archive_export(app, scope, binding)


def _install_catalog_device_list(app, scope, binding):
    @app.get("/api/v2/integer/catalog/devices")
    def devices(response: Response, site_id: str, after_id: str | None = None,
                name: str | None = Query(None, max_length=100), device_id: str | None = None,
                inventory: bool = False, search: str | None = Query(None, max_length=100),
                org_id: str | None = None, unassigned: bool = False, kind: str | None = None,
                limit: int = Query(100, ge=1, le=500)) -> dict:
        catalog = scope(site_id, response)
        cursor = _optional_id(after_id)
        if kind is not None and kind not in {"switch", "ac", "fit_ap", "mr", "other"}:
            raise HTTPException(400, "invalid persistent V2 device kind", headers=_NO_STORE)
        if inventory:
            if name is not None or device_id is not None or (org_id is not None and unassigned) or (
                kind is not None and kind not in {"switch", "ac", "fit_ap", "mr", "other"}
            ) or (search is not None and (not search or search != search.strip() or any(ord(c) < 32 for c in search))):
                raise HTTPException(400, "invalid persistent V2 inventory filter", headers=_NO_STORE)
            organization = _optional_id(org_id)
            page = _read_catalog(lambda: catalog.list_inventory_devices(
                search=search, organization_id=organization, unassigned=unassigned, kind=kind, after_id=cursor, limit=limit,
            ))
        elif search is not None or org_id is not None or unassigned:
            raise HTTPException(400, "inventory filters require inventory mode", headers=_NO_STORE)
        elif name is None and device_id is None:
            page = _read_catalog(lambda: catalog.list_devices(after_id=cursor, limit=limit, kind=kind))
        else:
            identity = _optional_id(device_id)
            if name is not None and (
                identity is not None or not name or name != name.strip() or any(ord(c) < 32 for c in name)
            ):
                raise HTTPException(400, "invalid persistent V2 Catalog search", headers=_NO_STORE)
            page = _read_catalog(lambda: catalog.find_devices(
                name_contains=name, exact_device_id=identity, after_id=cursor, limit=limit, kind=kind,
            ))
        return {**binding, **_wire_page(page)}


def _install_catalog_device_import_template(app, scope, binding):
    @app.get("/api/v2/integer/catalog/devices/batch-create/template")
    def download_device_import_template(request: Request, response: Response, site_id: str,
                                        requested_launch_id: str) -> Response:
        from netconsole.services.v2_device_import_workbook import build_device_import_template

        catalog = scope(site_id, response)
        if (requested_launch_id != binding["launch_id"]
            or sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]):
            raise HTTPException(409, "device import template scope changed", headers=_NO_STORE)
        content = build_device_import_template()
        if not catalog.site.active():
            raise HTTPException(503, "device import template lease ended", headers=_NO_STORE)
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={**_NO_STORE, "Content-Disposition": 'attachment; filename="NetConsole-V2-device-import.xlsx"'})


def _install_catalog_device_archive_export(app, scope, binding):
    @app.get("/api/v2/integer/catalog/device-archive/export")
    def export_device_archive(request: Request, response: Response, site_id: str, requested_launch_id: str,
                              search: str | None = Query(None, max_length=100),
                              org_id: str | None = None, unassigned: bool = False,
                              kind: str | None = None, mode: str | None = None,
                              format: str = Query("csv"),
                              selected_ids: str | None = Query(None, max_length=2000)) -> Response:
        catalog = scope(site_id, response)
        if requested_launch_id != binding["launch_id"]:
            raise HTTPException(409, "persistent V2 archive scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "search", "org_id", "unassigned", "kind", "mode", "format", "selected_ids"}
        if (len(keys) != len(set(keys)) or set(keys) - allowed or mode not in (None, "selected")
                or format not in {"csv", "xlsx"}
                or (mode == "selected") != (selected_ids is not None)
                or (mode == "selected" and set(keys) & {"search", "org_id", "unassigned", "kind"})):
            raise HTTPException(400, "invalid persistent V2 archive selection", headers=_NO_STORE)
        selected = () if selected_ids is None else tuple(_optional_id(value) for value in selected_ids.split(","))
        if selected_ids is not None and (not selected or len(selected) > 100 or None in selected or len(set(selected)) != len(selected)):
            raise HTTPException(400, "invalid persistent V2 archive identities", headers=_NO_STORE)
        if (org_id is not None and unassigned) or (
            kind is not None and kind not in {"switch", "ac", "fit_ap", "mr", "other"}
        ) or (search is not None and (not search or search != search.strip() or any(ord(c) < 32 for c in search))):
            raise HTTPException(400, "invalid persistent V2 archive filter", headers=_NO_STORE)
        try:
            rows = _read_catalog(lambda: catalog.export_archive_inventory(search=search, organization_id=_optional_id(org_id),
                                                                         unassigned=unassigned, kind=kind, selected=selected))
        except LookupError:
            raise HTTPException(409, "selected archive identities unavailable in this site", headers=_NO_STORE) from None
        if len(rows) > 5000:
            raise HTTPException(413, "archive export exceeds 5000 devices; narrow the filter", headers=_NO_STORE)
        if not catalog.site.active():
            raise HTTPException(503, "persistent V2 archive lease ended", headers=_NO_STORE)
        # No internal IDs, credentials or unverified vendor/model/status fields.
        headers = (
            "局点", "设备名称", "设备类型", "组织归属", "管理 IP", "备用地址", "资源状态",
            "厂商", "型号", "序列号", "资料来源", "确认时间 UTC", "建设阶段", "参与调试", "参与收集",
            "当前工作状态说明",
        )
        kinds = {"switch": "交换机", "ac": "无线控制器 AC", "fit_ap": "FIT-AP", "mr": "MR", "other": "其他设备"}
        phases = {"phase_1": "一期", "phase_2": "二期", "phase_3": "三期", "other": "其他", "unspecified": "未设置"}
        participation = {"included": "是", "excluded": "否", "unspecified": "未设置"}
        export_rows = []
        for row in rows:
            export_rows.append((
                row[8], row[1], kinds[row[2]], row[7] if row[3] is not None else "未分组",
                row[5], row[6], "已退役" if row[4] else "在库", row[9], row[10], row[11],
                "用户确认" if row[12] else None,
                None if row[13] is None else datetime.fromtimestamp(row[13]//1_000_000_000,timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{row[13]%1_000_000_000:09d}Z",
                phases[row[14]], participation[row[15]], "是" if row[16] == "included" else "否",
                row[17],
            ))
        if format == "xlsx":
            from openpyxl import Workbook
            from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
            from openpyxl.cell import WriteOnlyCell

            workbook = Workbook(write_only=True)
            sheet = workbook.create_sheet("设备档案")
            for values in (headers, *export_rows):
                output = []
                for value in values:
                    text = ILLEGAL_CHARACTERS_RE.sub(lambda match: f"\\u{ord(match.group()):04x}", str(value)) if value is not None else ""
                    cell = WriteOnlyCell(sheet, value=text)
                    cell.data_type = "s"
                    output.append(cell)
                sheet.append(output)
            target = BytesIO()
            workbook.save(target)
            payload = target.getvalue()
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            filename = "netconsole-v2-device-archive.xlsx"
        else:
            target = StringIO(newline="")
            writer = csv.writer(target, quoting=csv.QUOTE_ALL)
            writer.writerow(headers)
            def cell(value):
                value = "" if value is None else str(value)
                # Spreadsheet formula injection: include tabs/CR/LF and leading whitespace.
                return "'" + value if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")) else value
            writer.writerows(tuple(cell(value) for value in values) for values in export_rows)
            payload = target.getvalue().encode("utf-8-sig")
            media_type = "text/csv"
            filename = "netconsole-v2-device-archive.csv"
        if len(payload) > 16 * 1024 * 1024:
            raise HTTPException(413, "archive export exceeds 16 MiB; narrow the filter", headers=_NO_STORE)
        return Response(payload, media_type=media_type, headers={**_NO_STORE,
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload))})


def _install_catalog_related_device_reads(app, scope, binding):
    @app.get("/api/v2/integer/catalog/fit-ap-inventory/export")
    def export_fit_ap_inventory(request: Request,response: Response,site_id:str,requested_launch_id:str,ac_id:str,
                                mode:str,search:str|None=Query(None,max_length=100),org_id:str|None=None,
                                unassigned:bool=False,selected_ids:str|None=Query(None,max_length=1280)):
        catalog=scope(site_id,response)
        query=request.query_params
        allowed={"site_id","requested_launch_id","ac_id","mode","search","org_id","unassigned","selected_ids"}
        if requested_launch_id!=binding["launch_id"]:raise HTTPException(409,"AC FIT-AP scope changed",headers=_NO_STORE)
        if (set(query.keys())-allowed or len(query.multi_items())!=len(query.keys())
                or mode not in {"filtered","selected","all"} or ("unassigned" in query and query["unassigned"]!="true")
                or (mode=="selected")!=(selected_ids is not None)
                or (mode!="filtered" and set(query.keys()) & {"search","org_id","unassigned"})
                or (org_id is not None and unassigned)):
            raise HTTPException(400,"invalid AC FIT-AP export scope",headers=_NO_STORE)
        try:
            controller=_optional_id(ac_id)
            selected=tuple(_optional_id(v) for v in selected_ids.split(",")) if selected_ids is not None else ()
            if controller is None or any(v is None for v in selected) or len(selected)>64 or len(set(selected))!=len(selected):raise ValueError
            from netconsole.application.rail_transit.v2_fit_ap_inventory_export import build_fit_ap_inventory_workbook
            payload=build_fit_ap_inventory_workbook(catalog,controller,mode=mode,search=search,org_id=_optional_id(org_id),unassigned=unassigned,selected=selected)
        except OverflowError:
            raise HTTPException(413,"AC FIT-AP workbook exceeds scope limit",headers=_NO_STORE) from None
        except PermissionError:
            raise HTTPException(409,"AC FIT-AP selected identity changed",headers=_NO_STORE) from None
        except (OSError,ValueError,sqlite3.DatabaseError):
            raise HTTPException(503,"AC FIT-AP workbook unavailable",headers=_NO_STORE) from None
        return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={**_NO_STORE,
            "Content-Disposition":'attachment; filename="netconsole-v2-fit-ap-inventory.xlsx"',"Content-Length":str(len(payload))})

    @app.get("/api/v2/integer/catalog/devices/{device_id}/archive-metadata")
    def device_archive_metadata(request: Request,response: Response,site_id: str,requested_launch_id: str,device_id: str):
        catalog=scope(site_id,response)
        if requested_launch_id != binding["launch_id"] or sorted(key for key,_ in request.query_params.multi_items()) != ["requested_launch_id","site_id"]:
            raise HTTPException(409,"device archive scope changed",headers=_NO_STORE)
        identity=_optional_id(device_id)
        try:
            value=_read_catalog(lambda:read_device_metadata(catalog.site,identity))
        except LookupError:
            raise HTTPException(404,"device archive not registered",headers=_NO_STORE) from None
        return {**binding,"device_id":encode_id(identity),"metadata":None if value is None else {
            "vendor":value.vendor,"model":value.model,"serial":value.serial,"source":value.source,"updated_at_ns":str(value.updated_at_ns)}}

    @app.get("/api/v2/integer/catalog/devices/{device_id}/management-address-history")
    def management_address_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                   device_id: str, before_address_id: str | None = None) -> dict:
        from netconsole.repositories.v2_persistent_management_address import read_closed_management_addresses

        catalog = scope(site_id, response)
        keys = [key for key, _ in request.query_params.multi_items()]
        expected = {"site_id", "requested_launch_id"}
        if before_address_id is not None:
            expected.add("before_address_id")
        if requested_launch_id != binding["launch_id"] or len(keys) != len(expected) or set(keys) != expected:
            raise HTTPException(409, "management address history scope changed", headers=_NO_STORE)
        identity, before = _optional_id(device_id), _optional_id(before_address_id)
        if identity is None or (before_address_id is not None and before is None):
            raise HTTPException(400, "management address history identities required", headers=_NO_STORE)
        result = _read_catalog(lambda: read_closed_management_addresses(catalog.site, identity, before_address_id=before))
        if not catalog.site.active():
            raise HTTPException(503, "management address history lease ended", headers=_NO_STORE)
        if result is None:
            raise HTTPException(404, "persistent V2 switch or MR not found", headers=_NO_STORE)
        items, next_cursor = result
        return {**binding, "device_id": encode_id(identity), "next_cursor": None if next_cursor is None else encode_id(next_cursor),
                "items": [{"address_id": encode_id(row.address_id), "role": row.role, "address": row.address,
                           "opened_at_ns": None if row.opened_at_ns is None else str(row.opened_at_ns),
                           "closed_at_ns": str(row.closed_at_ns)} for row in items]}

    @app.get("/api/v2/integer/catalog/devices/{device_id}/station-assignments")
    def station_assignments(request: Request, response: Response, site_id: str, requested_launch_id: str,
                            device_id: str, before_period_id: str | None = None) -> dict:
        from netconsole.repositories.v2_persistent_device_organization_periods import read_device_station_assignments

        catalog = scope(site_id, response)
        keys = [key for key, _ in request.query_params.multi_items()]
        expected = {"site_id", "requested_launch_id"}
        if before_period_id is not None:
            expected.add("before_period_id")
        if requested_launch_id != binding["launch_id"] or len(keys) != len(expected) or set(keys) != expected:
            raise HTTPException(409, "device station assignment scope changed", headers=_NO_STORE)
        identity, before = _optional_id(device_id), _optional_id(before_period_id)
        if identity is None or (before_period_id is not None and before is None):
            raise HTTPException(400, "device station assignment identities required", headers=_NO_STORE)
        result = _read_catalog(lambda: read_device_station_assignments(catalog.site, identity, before_period_id=before))
        if not catalog.site.active():
            raise HTTPException(503, "device station assignment lease ended", headers=_NO_STORE)
        if result is None:
            raise HTTPException(404, "persistent V2 device station assignments unavailable", headers=_NO_STORE)
        items, next_cursor = result
        return {
            **binding, "device_id": encode_id(identity),
            "next_cursor": None if next_cursor is None else encode_id(next_cursor),
            "items": [{
                "period_id": encode_id(row.period_id), "org_id": encode_id(row.org_id), "org_name": row.org_name,
                "station_org_id": encode_id(row.station_org_id), "station_name": row.station_name,
                "effective_from_ns": str(row.effective_from_ns),
                "effective_until_ns": None if row.effective_until_ns is None else str(row.effective_until_ns),
            } for row in items],
        }

    @app.get("/api/v2/integer/catalog/devices/{device_id}/fit-ap-controller-history")
    def fit_ap_controller_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                  device_id: str, before_assignment_period: str | None = None) -> dict:
        from netconsole.repositories.v2_persistent_fit_ap_controller_history import read_fit_ap_controller_history

        catalog = scope(site_id, response)
        keys = [key for key, _ in request.query_params.multi_items()]
        expected = {"site_id", "requested_launch_id"}
        if before_assignment_period is not None:
            expected.add("before_assignment_period")
        if requested_launch_id != binding["launch_id"] or len(keys) != len(expected) or set(keys) != expected:
            raise HTTPException(409, "FIT-AP controller history scope changed", headers=_NO_STORE)
        ap_id = _optional_id(device_id)
        if ap_id is None:
            raise HTTPException(400, "FIT-AP controller history requires a device identity", headers=_NO_STORE)
        before = _optional_id(before_assignment_period)
        result = _read_catalog(lambda: read_fit_ap_controller_history(catalog.site, ap_id, before_period=before))
        if not catalog.site.active():
            raise HTTPException(503, "FIT-AP controller history lease ended", headers=_NO_STORE)
        if result is None:
            raise HTTPException(404, "persistent V2 FIT-AP not found", headers=_NO_STORE)
        items, cursor, unwitnessed = result
        return {**binding, "device_id": encode_id(ap_id), "next_cursor": None if cursor is None else str(cursor),
                "unwitnessed_assignment": None if unwitnessed is None else {
                    "ac_id": encode_id(unwitnessed.ac_id), "ac_name": unwitnessed.ac_name, "assignment_period": "0",
                },
                "items": [{"assignment_period": str(row.assignment_period),
                           "previous_ac_id": None if row.previous_ac_id is None else encode_id(row.previous_ac_id),
                           "previous_ac_name": row.previous_ac_name, "ac_id": encode_id(row.ac_id), "ac_name": row.ac_name,
                           "effective_from_ns": str(row.effective_from_ns),
                           "effective_until_ns": None if row.effective_until_ns is None else str(row.effective_until_ns)} for row in items]}

    @app.get("/api/v2/integer/catalog/devices/{device_id}")
    def device(response: Response, site_id: str, device_id: str,
               after_address_id: str | None = None, after_port_id: str | None = None,
               inventory: bool = False, after_fit_ap_id: str | None = None,
               fit_ap_org_id: str | None = None, fit_ap_unassigned: bool = False,
               fit_ap_search: str | None = Query(None, max_length=100),
               include_replacements: bool = False,
               limit: int = Query(100, ge=1, le=500)) -> dict:
        catalog = scope(site_id, response)
        identity = _optional_id(device_id)
        if identity is None:
            raise HTTPException(400, "persistent V2 device identity is required", headers=_NO_STORE)
        address_cursor, port_cursor = _optional_id(after_address_id), _optional_id(after_port_id)
        if not inventory and (after_fit_ap_id is not None or fit_ap_org_id is not None or fit_ap_unassigned or fit_ap_search is not None):
            raise HTTPException(400, "FIT-AP filters require inventory detail", headers=_NO_STORE)
        if include_replacements and not inventory:
            raise HTTPException(400, "device replacements require inventory detail", headers=_NO_STORE)
        if (fit_ap_org_id is not None and fit_ap_unassigned) or (
            fit_ap_search is not None and (
                not fit_ap_search or fit_ap_search != fit_ap_search.strip() or any(ord(c) < 32 for c in fit_ap_search)
            )
        ):
            raise HTTPException(400, "invalid FIT-AP filter scope", headers=_NO_STORE)
        record = _read_catalog(lambda: catalog.get_device(
            identity, after_address_id=address_cursor, after_port_id=port_cursor,
            after_fit_ap_id=_optional_id(after_fit_ap_id), fit_ap_org_id=_optional_id(fit_ap_org_id),
            fit_ap_unassigned=fit_ap_unassigned, fit_ap_search=fit_ap_search, inventory=inventory,
            include_replacements=include_replacements, limit=limit,
        ))
        if record is None:
            raise HTTPException(404, "persistent V2 device not found", headers=_NO_STORE)
        detail = {
            **binding, "device": _wire_item(record.device),
            "controller_id": None if record.controller_id is None else encode_id(record.controller_id),
            "addresses": _wire_page(record.addresses), "ports": _wire_page(record.ports),
            **({"controller_name": record.controller_name, "fit_aps": _wire_page(record.fit_aps),
                "fit_ap_summary": record.fit_ap_summary} if inventory else {}),
        }
        if inventory and record.controller_assignment_period is not None:
            detail["controller_assignment_period"] = str(record.controller_assignment_period)
        if include_replacements:
            predecessor, successor = record.replacement_ids
            detail["replacements"] = {
                "predecessor_id": None if predecessor is None else encode_id(predecessor),
                "successor_id": None if successor is None else encode_id(successor),
            }
        return detail


def _syslog_address(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if (
        not isinstance(value, tuple) or len(value) != 2
        or not isinstance(value[0], str) or type(value[1]) is not int
        or not 0 < value[1] <= 65_535
    ):
        raise ValueError("invalid trusted Syslog listener address")
    return {"host": value[0], "port": value[1]}


def _device_write_values(payload: dict[str, object]) -> dict[str, object | None]:
    if type(payload["name"]) is not str or type(payload["kind"]) is not str:
        raise ValueError("device name and kind are required")
    if payload["kind"] == "fit_ap":
        raise ValueError("FIT-AP devices are managed through AC discovery and cannot be written as ordinary devices")
    org = _wire_optional_id(payload["org_id"], allow_none=True)
    if payload["org_id"] is not None and org is None:
        raise ValueError("invalid device organization")
    values: dict[str, object | None] = {"name": payload["name"], "kind": payload["kind"], "org_id": org}
    for key in ("primary_address", "backup_address"):
        value = payload[key]
        if value is not None and type(value) is not str:
            raise ValueError(f"{key} must be a string or null")
        values[key] = value
    return values


@contextmanager
def open_v2_persistent_catalog(
    enrollment: TrustedV2CatalogEnrollment, *, session_token: str, launch_id: str,
    quick_ping_application_factory=None, syslog_application_factory=None,
    live_static_enrollment: TrustedLiveStaticCatalogEnrollment | None = None,
    quick_ping_history: TrustedQuickPingHistoryReader | None = None,
    quick_ping_prior_history: TrustedQuickPingPriorRunReader | None = None,
    syslog_history_reader: TrustedProductSyslogHistoryReader | None = None,
    heartbeat_application_factory: ProductHeartbeatFactory | None = None,
    heartbeat_history_reader: TrustedProductHeartbeatHistoryReader | None = None,
    history_index_reader: TrustedProductHistoryIndexReader | None = None,
    fit_ap_optical_owner: ProductFitApOpticalOwner | None = None,
    switch_lldp_owner: ProductSwitchLldpOwner | None = None,
    switch_port_owner: ProductSwitchPortOwner | None = None,
    ac_resource_owner: ProductAcResourceOwner | None = None,
    mr_mesh_owner: ProductMrMeshOwner | None = None,
    ac_mesh_owner: ProductAcMeshOwner | None = None,
    catalog_write_owner: PersistentCatalogWriteOwner | None = None,
    runtime_admission: ProductRuntimeAdmission | None = None,
    runtime_finite_owners: dict[str, ProductRuntimeFiniteCoordinator] | None = None,
    runtime_terminal=None,
    internal_fit_replay_tasks_directory: Path | None = None,
    prior_launch_close_proof_missing: bool = False,
) -> Iterator[FastAPI]:
    """The authenticated backend capability, scoped to the parent-owned lease.

    Nothing is listened on or started while opening this capability. Optional
    Syslog controls operate only on a Host-injected approved application;
    renderer requests cannot supply its settings, path, or approval.
    """
    if (
        not isinstance(session_token, str) or not 32 <= len(session_token) <= 256
        or re.fullmatch("[A-Za-z0-9_-]+", session_token) is None
        or not isinstance(launch_id, str) or re.fullmatch("[0-9a-f]{32}", launch_id) is None
    ):
        raise ValueError("invalid persistent V2 parent session")
    if runtime_admission is not None and (
        type(runtime_admission) is not ProductRuntimeAdmission or not runtime_admission.matches(enrollment, launch_id)
        or runtime_admission.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("native runtime admission differs from parent site scope")
    if runtime_terminal is not None:
        from netconsole.backend.v2_product_runtime_terminal import ProductRuntimeTerminal
        if type(runtime_terminal) is not ProductRuntimeTerminal or runtime_terminal.admission is not runtime_admission:
            raise PermissionError("native terminal requires the exact product runtime admission")
    if internal_fit_replay_tasks_directory is not None and runtime_admission is None:
        raise PermissionError("internal FIT replay requires the exact product runtime admission")
    runtime_finite = dict(runtime_finite_owners or {})
    if runtime_finite and (runtime_admission is None or any(
        operation not in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS", "AC_MESH_LINK", "FIT_AP_OPTICAL", "AC_FIT_AP_RESOURCES", "SWITCH_LLDP", "SWITCH_PORT_INVENTORY", "CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"} or not isinstance(owner, ProductRuntimeFiniteCoordinator)
        or owner.operation != operation or not owner.matches(enrollment, launch_id)
        or owner.live_static_enrollment != live_static_enrollment
        for operation, owner in runtime_finite.items()
    )):
        raise ValueError("runtime finite collection requires exact trusted launch and enrolled site")
    runtime_mr = runtime_finite.get("MR_MESH_LINK")
    runtime_mr_switch = runtime_finite.get("MR_MESH_SWITCH_HISTORY")
    runtime_mr_channel_busy = runtime_finite.get("MR_CHANNEL_BUSY")
    runtime_mr_radio_statistics = runtime_finite.get("MR_RADIO_STATISTICS")
    runtime_ac = runtime_finite.get("AC_MESH_LINK")
    runtime_optical = runtime_finite.get("FIT_AP_OPTICAL")
    runtime_ac_resources = runtime_finite.get("AC_FIT_AP_RESOURCES")
    runtime_switch_lldp = runtime_finite.get("SWITCH_LLDP")
    runtime_switch_ports = runtime_finite.get("SWITCH_PORT_INVENTORY")
    runtime_config_snapshot = runtime_finite.get("CONFIG_SNAPSHOT")
    runtime_device_diagnostic = runtime_finite.get("DEVICE_DIAGNOSTIC")
    if quick_ping_history is not None and (
        type(quick_ping_history) is not TrustedQuickPingHistoryReader
        or not quick_ping_history.matches(enrollment, launch_id)
    ):
        raise ValueError("Quick Ping History approval does not match the Catalog launch")
    if quick_ping_prior_history is not None and (
        type(quick_ping_prior_history) is not TrustedQuickPingPriorRunReader
        or not quick_ping_prior_history.matches(enrollment, launch_id)
    ):
        raise ValueError("Quick Ping prior-run History approval does not match the Catalog launch")
    if heartbeat_application_factory is not None and (
        type(heartbeat_application_factory) is not ProductHeartbeatFactory
        or not heartbeat_application_factory.matches(enrollment, launch_id)
        or heartbeat_application_factory.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("Heartbeat owner requires its exact independently approved live Static Catalog")
    if type(syslog_application_factory) is ProductSyslogFactory and (
        not syslog_application_factory.matches(enrollment, launch_id)
        or syslog_application_factory.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("native Syslog owner requires its exact independently approved live Static Catalog")
    if fit_ap_optical_owner is not None and (
        type(fit_ap_optical_owner) is not ProductFitApOpticalOwner
        or not fit_ap_optical_owner.matches(enrollment, launch_id)
        or fit_ap_optical_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("FIT-AP optical owner requires its exact independently approved live Static Catalog")
    if switch_lldp_owner is not None and (
        type(switch_lldp_owner) is not ProductSwitchLldpOwner
        or not switch_lldp_owner.matches(enrollment, launch_id)
        or switch_lldp_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("switch LLDP owner requires its exact independently approved live Static Catalog")
    if switch_port_owner is not None and (
        type(switch_port_owner) is not ProductSwitchPortOwner
        or not switch_port_owner.matches(enrollment, launch_id)
        or switch_port_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("switch port owner requires its exact independently approved live Static Catalog")
    if ac_resource_owner is not None and (
        type(ac_resource_owner) is not ProductAcResourceOwner
        or not ac_resource_owner.matches(enrollment, launch_id)
        or ac_resource_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("AC resource owner requires its exact independently approved live Static Catalog")
    if mr_mesh_owner is not None and (
        type(mr_mesh_owner) is not ProductMrMeshOwner
        or not mr_mesh_owner.matches(enrollment, launch_id)
        or mr_mesh_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("MR Mesh-Link owner requires its exact independently approved live Static Catalog")
    if ac_mesh_owner is not None and (
        type(ac_mesh_owner) is not ProductAcMeshOwner
        or not ac_mesh_owner.matches(enrollment, launch_id)
        or ac_mesh_owner.live_static_enrollment != live_static_enrollment
    ):
        raise ValueError("AC Mesh-Link owner requires its exact independently approved live Static Catalog")
    if heartbeat_history_reader is not None and (
        type(heartbeat_history_reader) is not TrustedProductHeartbeatHistoryReader
        or (heartbeat_history_reader.approval.enrollment, heartbeat_history_reader.approval.audience_launch_id)
        != (enrollment, launch_id)
    ):
        raise ValueError("Heartbeat History reader does not match the authenticated Catalog lease")
    if history_index_reader is not None and (
        type(history_index_reader) is not TrustedProductHistoryIndexReader
        or (history_index_reader.approval.reservation.enrollment, history_index_reader.approval.audience_launch_id)
        != (enrollment, launch_id)
    ):
        raise ValueError("History metadata index reader does not match the authenticated Catalog lease")
    if catalog_write_owner is not None and runtime_admission is not None:
        raise ValueError("ordinary runtime and separate operator Catalog writer cannot be held together")
    if catalog_write_owner is not None and (
        type(catalog_write_owner) is not PersistentCatalogWriteOwner
        or not catalog_write_owner.matches(enrollment, launch_id)
    ):
        raise ValueError("Catalog write owner does not match the authenticated launch")
    # Stay on the ordinary pinned read-only contract by default. Only an
    # independently verified writer owner uses the explicit nonholding probe.
    pin_options = {} if catalog_write_owner is None and runtime_admission is None else {"hold_files": False}
    if live_static_enrollment is None:
        lease = open_pinned_catalog_scope(enrollment, **pin_options)
    else:
        if (
            type(live_static_enrollment) is not TrustedLiveStaticCatalogEnrollment
            or live_static_enrollment.catalog != enrollment
            or not (
                runtime_admission is not None or callable(quick_ping_application_factory) or heartbeat_application_factory is not None
                or type(syslog_application_factory) is ProductSyslogFactory
                or fit_ap_optical_owner is not None or switch_lldp_owner is not None
                or switch_port_owner is not None or ac_resource_owner is not None or mr_mesh_owner is not None or ac_mesh_owner is not None
            )
        ):
            raise ValueError("live Static scope requires an exact independently approved collector owner")
        # Do not hold read-only Windows handles on the peer writer's
        # independently pinned Tasks and History objects.
        lease = open_pinned_live_static_catalog_scope(live_static_enrollment, **pin_options)
    finite_owners = (fit_ap_optical_owner, switch_lldp_owner, switch_port_owner, ac_resource_owner, mr_mesh_owner, ac_mesh_owner)
    collection_resources = CatalogRuntimeResourceProbe(runtime_admission.enrollment.root) if runtime_admission is not None else None
    with lease as site, (
        runtime_admission.hold_identity(verify_exit=False) if runtime_admission is not None else nullcontext()
    ), (
        catalog_write_owner.open() if catalog_write_owner is not None else nullcontext()
    ) as write_session, (
        open_catalog_collection_scheduler(
            runtime_shared=runtime_admission is not None,
            data_root=runtime_admission.enrollment.root if runtime_admission is not None else None,
            resource_probe=collection_resources,
        ) if (
            runtime_admission is not None
            or any(owner is not None for owner in finite_owners)
            or quick_ping_application_factory is not None
            or heartbeat_application_factory is not None
        ) else nullcontext()
    ) as collection_scheduler:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        switch_collection_service = None
        if runtime_switch_lldp is not None or runtime_switch_ports is not None:
            switch_collection_service = CatalogSwitchCollectionService(
                site, collection_scheduler, lldp_owner=runtime_switch_lldp, port_owner=runtime_switch_ports,
            )
            app.state.catalog_switch_collection_service = switch_collection_service
        switch_cycle_operations = [operation for operation in ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")
                                   if runtime_finite.get(operation) is not None]
        app.add_middleware(DesktopSessionMiddleware, token=session_token)
        if runtime_admission is not None:
            from netconsole.backend.v2_runtime_diagnostics import install_runtime_request_diagnostics
            install_runtime_request_diagnostics(app,site,launch_id)
        from netconsole.backend.v2_local_network_calculator import install_local_network_calculator
        install_local_network_calculator(app)
        from netconsole.backend.v2_local_mesh_log import install_local_mesh_log_inspection
        install_local_mesh_log_inspection(app, site, launch_id, runtime_admission=runtime_admission)
        from netconsole.backend.v2_local_tcp_diagnostic import install_local_tcp_diagnostic
        local_tcp_diagnostic = install_local_tcp_diagnostic(app, site, launch_id)
        from netconsole.backend.v2_local_host_diagnostic import install_local_host_diagnostic
        local_host_diagnostic=install_local_host_diagnostic(app,site,launch_id)
        quick_ping_lock = Lock()
        quick_ping_stopping = Event()
        unattended_cycles = UnattendedCycleOwner(quick_ping_stopping)
        live_targets_lock = Lock()
        live_targets = {}
        live_plan_device_ids = frozenset()
        quick_ping_done = Event()
        quick_ping_done.set()
        quick_ping_application = None
        quick_ping_used = False
        runtime_quick_ping_history = None
        runtime_quick_ping_request = Lock()
        quick_ping_scope_lock = Lock()
        direct_batch_request = None
        aggregate_quick_ping_selected = False
        aggregate_heartbeat_selected = False
        aggregate_single_heartbeat_selected = False
        aggregate_pending_heartbeat_run_id = None
        aggregate_mesh_selected = False
        aggregate_mesh_cycle_id = None
        aggregate_ac_cycle_owner = None
        aggregate_ac_batch_id = None
        aggregate_switch_cycle = None
        runtime_heartbeat_request = Lock()
        runtime_heartbeat_stop_request = Lock()
        runtime_plan_write = Lock()
        resident_dedicated_owners = ()
        resident_recovery_fault = None

        def ground_optical_reserved():
            return ("fit_ap_optical" in resident_dedicated_owners
                    or resident_recovery_fault == "RESIDENT_OPTICAL_RECOVERY_BLOCKED")

        def aggregate_owns_quick_ping():
            # Caller holds quick_ping_scope_lock.  Only plans actually
            # selecting Quick Ping reserve its singleton request owner.
            return aggregate_quick_ping_selected and (aggregate_start_lock.locked() or unattended_cycles.reserved)

        def acquire_quick_ping_request(*, aggregate=False, direct_batch=None):
            nonlocal direct_batch_request
            with quick_ping_scope_lock:
                if not aggregate and aggregate_owns_quick_ping():
                    return False
                if runtime_quick_ping_batch.busy or not runtime_quick_ping_request.acquire(blocking=False):
                    return False
                direct_batch_request = direct_batch
                return True
        def heartbeat_aggregate_owns():
            return aggregate_heartbeat_selected and (aggregate_start_lock.locked() or unattended_cycles.reserved)

        def heartbeat_direct_available():
            return not (quick_ping_stopping.is_set() or heartbeat_aggregate_owns()
                        or (runtime_heartbeat_batch is not None and runtime_heartbeat_batch.busy))

        def acquire_heartbeat_request():
            with quick_ping_scope_lock:
                if not heartbeat_direct_available() or runtime_heartbeat_stop_request.locked():
                    return False
                return runtime_heartbeat_request.acquire(blocking=False)

        def acquire_heartbeat_stop_request():
            with quick_ping_scope_lock:
                if not heartbeat_direct_available():
                    return False
                # Explicit stop must still cancel a pending direct start.
                return runtime_heartbeat_stop_request.acquire(blocking=False)

        runtime_quick_ping_cancel = Event()
        runtime_quick_ping_batch = (
            ProductQuickPingBatch(runtime_admission, collection_scheduler,
                                  lease_active=lambda: site.active() and not quick_ping_stopping.is_set())
            if runtime_admission is not None else None
        )
        quick_ping_state = "READY"
        quick_ping_raw_records = 0
        quick_ping_facts = 0
        quick_ping_completion_witness = None
        quick_ping_task_id = None
        quick_ping_session_id = None
        syslog_stopping = Event()
        ground_syslog_scope = None
        ground_syslog_archive_confirmed = None
        resident_syslog_only_scope = None
        ground_syslog_stop_requested = None
        cycle_syslog_scope = None
        cycle_syslog_external = False

        runtime_heartbeat_batch = (
            ProductHeartbeatBatch(runtime_admission, collection_scheduler,
                                  lambda: site.active() and not quick_ping_stopping.is_set())
            if runtime_admission is not None else None
        )
        heartbeat_owner = install_persistent_heartbeat_routes(
            app, enrollment, launch_id, lease_active=site.active, factory=heartbeat_application_factory,
            runtime_admission=runtime_admission,scheduler=collection_scheduler,
            acquire_start=acquire_heartbeat_request, release_start=runtime_heartbeat_request.release,
            acquire_stop=acquire_heartbeat_stop_request, release_stop=runtime_heartbeat_stop_request.release,
            launch_stopping=quick_ping_stopping.is_set,
        )
        install_persistent_heartbeat_history_route(
            app, enrollment, launch_id, lease_active=site.active, reader=heartbeat_history_reader,
        )
        install_persistent_history_index_route(
            app, enrollment, launch_id, lease_active=site.active, reader=history_index_reader,
            runtime_admission=runtime_admission,
        )

        from netconsole.backend.v2_persistent_peer_source import install_peer_source_routes
        install_peer_source_routes(app,site,launch_id,runtime_admission)
        from netconsole.backend.v2_product_tasks_history import install_closed_task_summaries, install_persisted_task_history
        prior_launch_readonly = (prior_launch_close_proof_missing and runtime_admission is None
                                 and write_session is None and live_static_enrollment is None)
        vehicle_quality_exports = None
        fit_replay_admission = None
        if internal_fit_replay_tasks_directory is not None:
            from netconsole.backend.v2_fit_ap_replay_admission import ProductFitReplayAdmission
            # Internal-only capability: no Router, persistent task or download grant.
            fit_replay_admission = ProductFitReplayAdmission(runtime_admission, internal_fit_replay_tasks_directory)
            app.state.internal_fit_replay_admission = fit_replay_admission
        if runtime_admission is not None:
            install_persisted_task_history(app, site, launch_id, runtime_admission)
            from netconsole.backend.v2_vehicle_quality_exports import install_vehicle_quality_exports
            vehicle_quality_exports = install_vehicle_quality_exports(app, runtime_admission, lease_active=site.active)
        elif prior_launch_readonly:
            install_closed_task_summaries(app, site, launch_id)

        if runtime_admission is not None:
            from netconsole.backend.v2_product_resident_plan_execution_routes import install_resident_plan_execution_routes
            from netconsole.backend.v2_product_runtime_mr_history import install_runtime_mr_history
            install_resident_plan_execution_routes(app, runtime_admission, lease_active=site.active)
            install_runtime_mr_history(app, runtime_admission, lease_active=site.active)

        def fixed_syslog_evidence(*, task_id=None, after=0, before=None, limit=100, after_task_id=None):
            # Fixed-grant current owner only; enrolled runtime has its own
            # independently verified mapped History path. A Static lease
            # alone never becomes broad site-level History authority.
            if runtime_admission is not None or type(syslog_application_factory) is not ProductSyslogFactory:
                return ()
            if not syslog_lock.acquire(blocking=False):
                raise RuntimeError("Syslog owner is busy")
            try:
                if type(syslog_application) is not IntegerSyslogDesktopRuntime:
                    return ()
                tasks_file_id, entries = syslog_application.closed_collection_entries(
                    task_id=task_id, after=after, before=before,
                    limit=limit if task_id is not None else limit + 1, after_task_id=after_task_id,
                )
                if not entries:
                    return ()
                from netconsole.backend.v2_product_runtime_syslog_history import read_fixed_syslog_collection_evidence
                results = []
                for observed, admission, retained in entries:
                    try:
                        evidence = read_fixed_syslog_collection_evidence(
                            syslog_application_factory, tasks_file_id=tasks_file_id,
                            admission=admission, retained=retained,
                        )
                        if evidence.item.observed_at_ns != observed:
                            raise ValueError("Syslog current owner's verified History time changed")
                    except (ValueError, sqlite3.DatabaseError):
                        raise RuntimeError("fixed Syslog native collection evidence unavailable") from None
                    results.append(evidence)
                return tuple(results)
            finally:
                syslog_lock.release()

        def live_finite_task_evidence(task_id: int):
            if not site.active():
                raise RuntimeError("persistent V2 lease ended")
            exact_readers = (fit_ap_optical_owner, switch_lldp_owner, switch_port_owner, ac_resource_owner, mr_mesh_owner, ac_mesh_owner)
            matches = [owner for owner in exact_readers if owner is not None and owner.last_task_id == task_id]
            matches.extend(owner for owner in runtime_finite.values() if owner.owns_task(task_id))
            if not matches:
                syslog = fixed_syslog_evidence(task_id=task_id)
                if len(syslog) == 1:
                    return syslog[0]
            if len(matches) != 1:
                raise PermissionError("live collection readback requires an exact finite owner Task")
            try:
                return matches[0].read_collection_evidence(task_id)
            except (ValueError, sqlite3.DatabaseError):
                raise RuntimeError("finite collection evidence unavailable") from None

        def live_finite_history(operation: str, device: int, address: int):
            runtime_owner = runtime_finite.get(operation)
            if runtime_owner is not None:
                task_id = runtime_owner.latest_task_id(device, address)
                return () if task_id is None else (live_finite_task_evidence(task_id).item,)
            # A live Static lease is not a site-wide History grant. Only this
            # launch's finite approved owner's own exact result may be read.
            bindings = (
                ("FIT_AP_OPTICAL", fit_ap_optical_owner, "fit_ap_id"),
                ("SWITCH_LLDP", switch_lldp_owner, "device_id"),
                ("SWITCH_PORT_INVENTORY", switch_port_owner, "device_id"),
                ("AC_FIT_AP_RESOURCES", ac_resource_owner, "ac_id"),
                ("MR_MESH_LINK", mr_mesh_owner, "device_id"),
                ("AC_MESH_LINK", ac_mesh_owner, "ac_id"),
            )
            matches = [
                owner for name, owner, field in bindings if name == operation and owner is not None
                and (getattr(owner.request, field), owner.request.address_id) == (device, address)
            ]
            if len(matches) != 1:
                raise PermissionError("live collection History requires the exact finite owner scope")
            owner = matches[0]
            if owner.last_task_id is None:
                return ()
            return (live_finite_task_evidence(owner.last_task_id).item,)

        @app.get("/api/v2/integer/collection-history")
        def collection_history(
            request: Request, response: Response, site_id: str, requested_launch_id: str, operation: str,
            device_id: str | None = None, address_id: str | None = None, after_observed_at_ns: str = "0",
            before_observed_at_ns: str | None = None, limit: int = Query(default=100, ge=1, le=100),
            collection_id: str | None = None, role: str | None = None,
            after_task_id: str | None = None, task_id: str | None = None,
        ) -> dict:
            response.headers.update(_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
                raise HTTPException(409, "persistent V2 collection History scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            allowed = {
                "site_id", "requested_launch_id", "operation", "device_id", "address_id",
                "collection_id", "role", "after_observed_at_ns", "before_observed_at_ns", "limit", "after_task_id", "task_id",
            }
            if len(keys) != len(set(keys)) or set(keys) - allowed:
                raise HTTPException(400, "invalid collection History query", headers=_NO_STORE)
            try:
                if not re.fullmatch(r"(?:0|[1-9][0-9]{0,18})", after_observed_at_ns):
                    raise ValueError
                after = int(after_observed_at_ns)
                cursor_task = _optional_id(after_task_id)
                if after_task_id is not None and (cursor_task is None or not after):
                    raise ValueError
                before = None
                if before_observed_at_ns is not None:
                    if not re.fullmatch(r"[1-9][0-9]{0,18}", before_observed_at_ns):
                        raise ValueError
                    before = int(before_observed_at_ns)
                device, address, collection = _optional_id(device_id), _optional_id(address_id), _optional_id(collection_id)
                if role is not None and role not in {"PRIMARY", "BACKUP"}:
                    raise ValueError
                if operation == "SYSLOG" and (device is not None or address is not None):
                    raise ValueError
                if operation != "SYSLOG" and (device is None or address is None):
                    raise ValueError
                if after:
                    require_id(after)
                if before is not None and require_id(before) <= after:
                    raise ValueError
                exact_task = _optional_id(task_id)
                if exact_task is not None:
                    if operation not in {"AC_FIT_AP_RESOURCES", "CONFIG_SAVE_FORCE"} or collection is None or role is None or cursor_task is not None:
                        raise ValueError
                    if "history" in site.domains:
                        item = read_collection_history_task(site, exact_task)
                    else:
                        owner = runtime_finite.get(operation)
                        if owner is None or not owner.owns_task(exact_task):
                            raise PermissionError("exact collection History requires the current owner")
                        item = live_finite_task_evidence(exact_task).item
                    items = (item,) if item is not None and (
                        item.operation, item.device_id, item.address_id, item.role, item.session_id
                    ) == (operation, device, address, role, collection) and (
                        item.observed_at_ns >= after and (before is None or item.observed_at_ns < before)
                    ) else ()
                    if "history" in site.domains:
                        validate_collection_history_tasks_binding(site, items)
                elif "history" in site.domains:
                    items = read_collection_history(
                        site, operation=operation, device_id=device, address_id=address,
                        after_observed_at_ns=after, before_observed_at_ns=before, limit=limit,
                        role=role, include_lookahead=True,
                        after_task_id=cursor_task, collection_id=collection,
                    )
                    validate_collection_history_tasks_binding(site, items)
                elif operation == "SYSLOG":
                    if runtime_admission is not None or type(syslog_application_factory) is not ProductSyslogFactory:
                        raise PermissionError("live Syslog collection History requires exact current fixed owner")
                    items = tuple(evidence.item for evidence in fixed_syslog_evidence(
                        after=after, before=before, limit=limit, after_task_id=cursor_task,
                    ))
                else:
                    if cursor_task is not None:
                        raise PermissionError("collection History cursor requires approved History domain")
                    items = tuple(
                        item for item in live_finite_history(operation, device, address)
                        if item.observed_at_ns >= after and (before is None or item.observed_at_ns < before)
                        and (role is None or item.role == role)
                    )
                next_cursor = None
                if len(items) > limit:
                    items = items[:limit]
                    next_cursor = {
                        "observed_at_ns": str(items[-1].observed_at_ns),
                        "task_id": encode_id(items[-1].task_id),
                    }
            except PermissionError:
                raise HTTPException(403, "finite collection History readback not approved", headers=_NO_STORE) from None
            except (OSError, RuntimeError):
                raise HTTPException(503, "collection History evidence unavailable", headers=_NO_STORE) from None
            except (TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(400, "invalid collection History scope", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id, "operation": operation,
                "device_id": None if device is None else encode_id(device),
                "address_id": None if address is None else encode_id(address),
                "collection_id": None if collection is None else encode_id(collection),
                "next_cursor": next_cursor,
                "evidence": "COMMITTED_RAW_AND_CURRENT_INDEX", "items": [_wire_collection_history_item(item) for item in items],
            }

        @app.get("/api/v2/integer/collection-tasks/{task_id}")
        def collection_task_status(request: Request, response: Response, task_id: str, site_id: str, requested_launch_id: str) -> dict:
            response.headers.update(_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
                raise HTTPException(409, "persistent V2 collection Tasks scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) != {"site_id", "requested_launch_id"}:
                raise HTTPException(400, "invalid collection task query", headers=_NO_STORE)
            task = _optional_id(task_id)
            if task is None:
                raise HTTPException(400, "invalid collection task identity", headers=_NO_STORE)
            try:
                status = (read_closed_collection_task(site, task) if {"tasks", "history"}.issubset(site.domains)
                          else live_finite_task_evidence(task).task)
            except PermissionError:
                raise HTTPException(403, "finite collection Tasks readback not approved", headers=_NO_STORE) from None
            except (OSError, RuntimeError, sqlite3.DatabaseError, TypeError, ValueError):
                raise HTTPException(503, "collection task state unavailable", headers=_NO_STORE) from None
            if status is None:
                raise HTTPException(404, "collection task not found", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            payload = asdict(status)
            for key in ("task_id", "session_id"):
                payload[key] = encode_id(payload[key])
            if payload["completed_at_ns"] is not None:
                payload["completed_at_ns"] = str(payload["completed_at_ns"])
            return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **payload}

        @app.get("/api/v2/integer/collection-history/{task_id}/raw")
        def collection_history_raw(request: Request, task_id: str, site_id: str, requested_launch_id: str) -> Response:
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
                raise HTTPException(409, "persistent V2 collection Raw scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) != {"site_id", "requested_launch_id"}:
                raise HTTPException(400, "invalid collection Raw query", headers=_NO_STORE)
            task = _optional_id(task_id)
            if task is None:
                raise HTTPException(400, "invalid collection Raw task identity", headers=_NO_STORE)
            try:
                if "history" in site.domains:
                    item, payload = read_closed_collection_raw(site, task)
                else:
                    evidence = live_finite_task_evidence(task)
                    item, payload = evidence.item, evidence.payload
            except PermissionError:
                raise HTTPException(403, "finite collection Raw readback not approved", headers=_NO_STORE) from None
            except LookupError:
                raise HTTPException(404, "collection Raw evidence not found", headers=_NO_STORE) from None
            except (OSError, RuntimeError, sqlite3.DatabaseError, TypeError, ValueError):
                raise HTTPException(503, "collection Raw evidence unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            headers = dict(_NO_STORE)
            if item.raw_receipt_sha256 is not None:
                headers.update({
                    "X-NetConsole-Raw-Receipt-SHA256": item.raw_receipt_sha256,
                    "X-NetConsole-Raw-Payload-SHA256": sha256(payload).hexdigest(),
                })
            return Response(content=payload, media_type="text/plain", headers=headers)

        @app.get("/api/v2/integer/unattended/history/export")
        def unattended_history_export(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            operation: str, from_at: str, before_at: str, device_id: str | None = None,
            address_id: str | None = None, collection_id: str | None = None, format: str = "json", targets: str | None = None,
            role: str | None = None,
        ) -> Response:
            response.headers.update(_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
                raise HTTPException(409, "persistent V2 unattended export scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "operation", "from_at", "before_at",
                "device_id", "address_id", "collection_id", "format", "targets", "role",
            }:
                raise HTTPException(400, "invalid V2 unattended export query", headers=_NO_STORE)
            if format != "json":
                raise HTTPException(400, "V2 无人值守导出仅支持 JSON", headers=_NO_STORE)
            if operation not in ({"HEARTBEAT", "SYSLOG", "QUICK_PING", "PROBE_COMBINED", "FIT_AP_OPTICAL"} if runtime_admission is not None
                                 else {"HEARTBEAT", "SYSLOG"}):
                raise HTTPException(409, "当前 V2 无人值守导出不支持该业务范围", headers=_NO_STORE)
            probe = operation in {"HEARTBEAT", "QUICK_PING", "PROBE_COMBINED"}
            if role is not None and (runtime_admission is None or (not probe and operation != "FIT_AP_OPTICAL") or targets is not None
                                     or role not in {"PRIMARY", "BACKUP"}):
                raise HTTPException(400, "invalid V2 probe export role", headers=_NO_STORE)
            if runtime_admission is not None and operation in {"HEARTBEAT", "QUICK_PING", "FIT_AP_OPTICAL"} and targets is None and role is None:
                raise HTTPException(400, "FIT-AP 光衰导出缺少管理地址角色" if operation == "FIT_AP_OPTICAL" else "V2 探测导出缺少所选管理地址角色", headers=_NO_STORE)
            selected_targets=None
            if operation == 'FIT_AP_OPTICAL' and targets is not None:
                raise HTTPException(400, "FIT-AP 光衰导出不接受多地址范围", headers=_NO_STORE)
            if operation == 'PROBE_COMBINED' and targets is None:
                raise HTTPException(400,'combined probe export requires explicit targets',headers=_NO_STORE)
            if targets is not None:
                if runtime_admission is None or operation not in {"HEARTBEAT","QUICK_PING","PROBE_COMBINED"} or len(targets)>1024 or device_id is not None or address_id is not None:
                    raise HTTPException(400,"invalid enrolled V2 multi-target export scope",headers=_NO_STORE)
                import json
                try:
                    values=json.loads(targets)
                    if (type(values) is not list or not 1 <= len(values) <= 16
                            or any(type(target) is not list or len(target) != 3
                                   or any(type(value) is not str for value in target)
                                   or target[2] not in {"PRIMARY", "BACKUP"} for target in values)):
                        raise ValueError
                    selected_targets = tuple((_optional_id(device), _optional_id(address), selected_role)
                                             for device, address, selected_role in values)
                except (ValueError,TypeError,RecursionError):
                    raise HTTPException(400,"invalid enrolled V2 multi-target export selection",headers=_NO_STORE) from None
            if runtime_admission is not None:
                spool = None
                try:
                    # Build and verify the whole selected committed range before
                    # sending headers. The spool belongs to this request, never
                    # a site DATA path or a renderer-chosen destination.
                    spool = build_enrolled_unattended_history_export(
                        runtime_admission, operation=operation, from_at=from_at, before_at=before_at,
                        device_id=_optional_id(device_id), address_id=_optional_id(address_id),
                        collection_id=_optional_id(collection_id), targets=selected_targets, role=role,
                    )
                    if not site.active():
                        raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
                    size = os.fstat(spool.fileno()).st_size
                    return StreamingResponse(
                        iter_enrolled_export(spool), media_type="application/json",
                        headers={**_NO_STORE,
                                 "Content-Disposition": f'attachment; filename="netconsole-v2-unattended-{operation.lower()}.json"',
                                 "Content-Length": str(size)},
                        background=BackgroundTask(spool.close),
                    )
                except HTTPException:
                    if spool is not None:
                        spool.close()
                    raise
                except LookupError as exc:
                    if spool is not None:
                        spool.close()
                    raise HTTPException(404, str(exc), headers=_NO_STORE) from None
                except PermissionError:
                    if spool is not None:
                        spool.close()
                    raise HTTPException(403, "enrolled V2 export scope or native evidence unavailable", headers=_NO_STORE) from None
                except ValueError as exc:
                    if spool is not None:
                        spool.close()
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from None
                except (OSError, RuntimeError, sqlite3.DatabaseError, TypeError):
                    if spool is not None:
                        spool.close()
                    raise HTTPException(503, "enrolled V2 History export unavailable", headers=_NO_STORE) from None
                except BaseException:
                    if spool is not None:
                        spool.close()
                    raise

            if collection_id is not None:
                raise HTTPException(
                    409, "当前只读历史不支持按运行筛选导出。清空运行 ID 后可按时间范围导出。", headers=_NO_STORE,
                )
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
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return Response(
                content=payload, media_type="application/json", headers={
                    **_NO_STORE,
                    "Content-Disposition": f'attachment; filename="netconsole-v2-unattended-{operation.lower()}.json"',
                },
            )

        def signal_shutdowns(actions):
            failures = []
            for owner_name, action in actions:
                try:
                    action()
                except Exception:
                    # Request failure is not a drain proof. Continue signaling
                    # independent owners, then re-probe every native lifetime.
                    failures.append(owner_name)
            return failures

        def request_shutdown() -> list[str]:
            # Atomically close the request claim gate before observing drain.
            # No owner or scheduler action runs while this short gate is held.
            with quick_ping_scope_lock:
                quick_ping_stopping.set()
            syslog_stopping.set()
            actions = []
            trackside_parent_stop = getattr(app.state, "request_trackside_parent_shutdown", None)
            if trackside_parent_stop is not None:
                actions.append(("trackside_parent", trackside_parent_stop))
            if runtime_quick_ping_batch is not None:
                actions.append(("quick_ping_batch", runtime_quick_ping_batch.request_shutdown))
            actions.append(("heartbeat", heartbeat_owner.request_shutdown))
            if runtime_heartbeat_batch is not None:
                actions.append(("heartbeat_batch", runtime_heartbeat_batch.request_shutdown))
            owner = quick_ping_application
            if owner is not None:
                request_stop = getattr(owner, "request_stop", None)
                if callable(request_stop):
                    actions.append(("quick_ping", request_stop))
            for name, finite in (
                ("fit_ap_optical", fit_ap_optical_owner),
                ("switch_lldp", switch_lldp_owner),
                ("switch_port", switch_port_owner),
                ("ac_resources", ac_resource_owner),
                ("mr_mesh", mr_mesh_owner),
                ("ac_mesh", ac_mesh_owner),
            ):
                if finite is not None:
                    actions.append((name, finite.request_shutdown))
            for name, runtime_owner in runtime_finite.items():
                actions.append((name, runtime_owner.request_shutdown))
            if collection_scheduler is not None:
                actions.append(("scheduler", lambda: collection_scheduler.shutdown(wait=False)))
            owner = syslog_application
            if type(owner) in {IntegerSyslogDesktopRuntime, ProductRuntimeSyslog}:
                actions.append(("syslog", owner.request_shutdown))
            return signal_shutdowns(actions)

        def signal_local_product_shutdowns():
            actions = [
                ("local_diagnostic", local_host_diagnostic.request_shutdown),
                ("local_tcp_diagnostic", local_tcp_diagnostic.request_shutdown),
                ("local_mesh", app.state.request_local_mesh_shutdown),
            ]
            if runtime_terminal is not None:
                actions.append(("terminal", runtime_terminal.request_shutdown))
            if vehicle_quality_exports is not None:
                actions.append(("vehicle_quality_exports", vehicle_quality_exports.request_shutdown))
            if fit_replay_admission is not None:
                actions.append(("fit_replay", fit_replay_admission.request_shutdown))
            return signal_shutdowns(actions)

        def request_product_shutdown():
            request_shutdown()
            signal_local_product_shutdowns()

        app.state.request_quick_ping_shutdown = request_product_shutdown
        syslog_lock = Lock()
        syslog_application = None
        binding = {
            "model": "netconsole-v2-integer", "site_id": encode_id(site.site_id),
            "schema_version": 1, "launch_id": launch_id,
        }
        if runtime_admission is not None:
            from netconsole.backend.v2_persistent_config_save_force import install_persistent_config_save_force
            from netconsole.backend.v2_product_runtime_config_save_force import ProductRuntimeConfigSaveForceCoordinator

            def install_config_save_force(owner):
                # The Child calls this before serving, after exact startup recovery.
                if (type(owner) is not ProductRuntimeConfigSaveForceCoordinator
                        or not owner.matches(enrollment, launch_id)
                        or owner.live_static_enrollment != live_static_enrollment
                        or quick_ping_stopping.is_set() or owner.operation in runtime_finite):
                    raise PermissionError("configuration save requires a new exact current Catalog owner")
                install_persistent_config_save_force(
                    app, site, launch_id, owner=owner, scheduler=collection_scheduler,
                    launch_stopping=quick_ping_stopping.is_set,
                )
                runtime_finite[owner.operation] = owner

            app.state.install_config_save_force = install_config_save_force
        if runtime_terminal is not None:
            from netconsole.backend.v2_persistent_terminal import install_persistent_terminal_routes
            install_persistent_terminal_routes(app, site, launch_id, owner=runtime_terminal)
        install_persistent_fit_ap_optical_route(
            app, site, launch_id, owner=fit_ap_optical_owner, scheduler=collection_scheduler,
            runtime_owner=runtime_optical, ground_reserved=ground_optical_reserved,
        )
        install_persistent_fit_ap_resources_route(app, site, launch_id, owner=ac_resource_owner,
                                                  runtime_owner=runtime_ac_resources, runtime=runtime_admission)
        install_persistent_ac_resource_route(app, site, launch_id, owner=ac_resource_owner, scheduler=collection_scheduler, runtime_owner=runtime_ac_resources)
        install_persistent_switch_lldp_route(app, site, launch_id, owner=switch_lldp_owner, scheduler=collection_scheduler,
                                             runtime_owner=runtime_switch_lldp,
                                             child_service=switch_collection_service)
        install_persistent_switch_ports_route(app, site, launch_id, owner=switch_port_owner, scheduler=collection_scheduler,
                                              runtime_owner=runtime_switch_ports, runtime=runtime_admission,
                                              child_service=switch_collection_service)
        install_persistent_mr_mesh_collect_route(app, site, launch_id, owner=mr_mesh_owner, scheduler=collection_scheduler, runtime_owner=runtime_mr)
        install_persistent_mr_switch_history_collect_route(app, site, launch_id, scheduler=collection_scheduler, runtime_owner=runtime_mr_switch)
        from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_channel_busy_collect_route
        install_persistent_mr_channel_busy_collect_route(app, site, launch_id, scheduler=collection_scheduler,
                                                         runtime_owner=runtime_mr_channel_busy)
        from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_radio_statistics_collect_route
        install_persistent_mr_radio_statistics_collect_route(
            app, site, launch_id, scheduler=collection_scheduler, runtime_owner=runtime_mr_radio_statistics,
        )
        install_persistent_ac_mesh_collect_route(app, site, launch_id, owner=ac_mesh_owner, scheduler=collection_scheduler, runtime_owner=runtime_ac)
        if any(owner is not None for owner in (runtime_mr, runtime_ac, runtime_mr_channel_busy, runtime_mr_radio_statistics)):
            from netconsole.backend.v2_product_mesh_cycle import install_runtime_mesh_cycles
            install_runtime_mesh_cycles(
                app, site, launch_id, scheduler=collection_scheduler, mr=runtime_mr, ac=runtime_ac,
                channel_busy=runtime_mr_channel_busy, radio_statistics=runtime_mr_radio_statistics,
            )
        from netconsole.backend.v2_persistent_config_snapshot import install_persistent_config_snapshot_routes
        install_persistent_config_snapshot_routes(app, site, launch_id, owner=runtime_config_snapshot, scheduler=collection_scheduler)
        from netconsole.backend.v2_persistent_device_diagnostic import install_persistent_device_diagnostic_routes
        install_persistent_device_diagnostic_routes(
            app, site, launch_id, owner=runtime_device_diagnostic, scheduler=collection_scheduler, runtime=runtime_admission,
        )
        install_persistent_trackside_ap_route(app, site, launch_id,runtime=runtime_admission)
        install_persistent_syslog_history_route(
            app, enrollment, launch_id, lease_active=site.active, reader=syslog_history_reader,
        )

        # A metadata grant is not permission to change a target already
        # approved for live collection or independently approved history reads.
        address_correction_scope = not any(owner is not None for owner in (
            live_static_enrollment, quick_ping_application_factory, syslog_application_factory,
            heartbeat_application_factory, fit_ap_optical_owner, switch_lldp_owner, switch_port_owner,
            ac_resource_owner, mr_mesh_owner, ac_mesh_owner,
            quick_ping_history, quick_ping_prior_history, heartbeat_history_reader, syslog_history_reader,
        ))

        runtime_metadata = runtime_admission if write_session is None and runtime_admission is not None else None
        if runtime_metadata is not None:
            from netconsole.backend.v2_persistent_fit_ap_discovery import install_fit_ap_discovery_registration

            install_fit_ap_discovery_registration(app, runtime=runtime_metadata, active=site.active)

        def metadata_ready():
            if runtime_metadata is None or not site.active():
                return False
            try:
                with runtime_metadata.hold_site():
                    runtime_metadata.metadata_writer()
                    return True
            except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                return False

        @app.get("/api/v2/integer/ready")
        def ready(response: Response) -> dict:
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            write_enabled = write_session is not None and write_session.is_available(site.active)
            source_state = runtime_admission.local_source_state() if runtime_admission is not None else None
            ordinary_static_write = metadata_ready()
            return {
                **binding, "status": "ready", "profile": "persistent-readonly",
                **({"launch_fallback_reason": "PRIOR_LAUNCH_CLOSE_PROOF_MISSING"}
                   if prior_launch_readonly else {}),
                "write_enabled": write_enabled,
                "metadata_edit_enabled": write_enabled or ordinary_static_write,
                "device_archive_metadata_edit_enabled": ordinary_static_write,
                "rail_placement_edit_enabled": ordinary_static_write,
                "rail_vehicle_create_enabled": ordinary_static_write,
                "rail_vehicle_edit_enabled": ordinary_static_write,
                "rail_vehicle_assignment_write_enabled": ordinary_static_write,
                "device_create_enabled": ordinary_static_write,
                "device_retire_enabled": ordinary_static_write,
                "device_replacement_enabled": ordinary_static_write,
                "device_primary_address_change_enabled": ordinary_static_write,
                "device_backup_address_change_enabled": ordinary_static_write,
                "device_management_address_role_swap_enabled": ordinary_static_write,
                "device_batch_organization_enabled": ordinary_static_write,
                "device_batch_retire_enabled": ordinary_static_write,
                "device_batch_create_enabled": ordinary_static_write,
                "device_port_create_enabled": ordinary_static_write,
                "device_port_batch_create_enabled": ordinary_static_write,
                "fit_ap_controller_create_enabled": ordinary_static_write,
                "fit_ap_controller_replace_enabled": ordinary_static_write,
                "device_backup_add_enabled": ordinary_static_write,
                "device_primary_add_enabled": ordinary_static_write,
                "organization_rename_enabled": ordinary_static_write,
                "organization_move_enabled": ordinary_static_write,
                "organization_create_enabled": ordinary_static_write,
                "site_rename_enabled": ordinary_static_write,
                "site_health_check_enabled": runtime_admission is not None,
                "site_create_enabled": ordinary_static_write and runtime_metadata.static_receipt.primary_site_id is None if runtime_metadata is not None else False,
                "organization_retire_unused_enabled": ordinary_static_write,
                "address_correction_enabled": write_enabled and address_correction_scope,
                **({
                    "enrolled_history_read": True,
                    "collection_disk_resources": collection_resources.status(),
                    "collection_finite_budget": collection_scheduler.budget_snapshot(),
                    "quick_ping_runtime_admission": source_state == "READY",
                    "quick_ping_batch_supported": runtime_quick_ping_batch is not None,
                    "quick_ping_batch_admission": source_state == "READY",
                    "quick_ping_local_source_setup": source_state == "SETUP_REQUIRED",
                    "heartbeat_runtime_admission": source_state == "READY",
                    "syslog_runtime_admission": source_state == "READY",
                } if runtime_admission is not None else {}),
            }

        def scope(site_id: str, response: Response) -> IntegerCatalog:
            if site_id != str(binding["site_id"]):
                raise HTTPException(409, "persistent V2 site scope changed", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return IntegerCatalog(site)

        def write_scope(site_id: str, response: Response, *, metadata=False):
            scope(site_id, response)
            if metadata and runtime_metadata is not None:
                if not site.active():
                    raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
                return runtime_metadata
            if write_session is None:
                raise HTTPException(403, "operator Catalog write approval required", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return write_session

        from netconsole.repositories.v2_integer_foundation import (
            DeviceEditConflict, StaticSnapshotCapacityError, VehicleMrRetirementConflict,
        )

        def vehicle_mr_retirement_conflict(exc: VehicleMrRetirementConflict) -> HTTPException:
            end = exc.effective_until or "未设置失效时间"
            return HTTPException(409, detail={
                "code": "VEHICLE_MR_ASSIGNMENT_BLOCKS_RETIREMENT",
                "message": (
                    f"退役未执行。车辆「{exc.fleet_code}」与 MR「{exc.device_name}」的关联（{exc.address}，{exc.role}，"
                    f"{exc.effective_from} 至 {end}）尚未结束。"
                    "请在基础资料的「车辆 MR 地址关联」中核对失效时间，关联结束后再退役。"
                ),
                "details": {
                    "assignment_id": str(exc.assignment_id), "vehicle_id": str(exc.vehicle_id),
                    "fleet_code": exc.fleet_code, "device_id": str(exc.device_id), "device_name": exc.device_name,
                    "address_id": str(exc.address_id), "address": exc.address, "role": exc.role,
                    "effective_from": exc.effective_from, "effective_until": exc.effective_until,
                },
            }, headers=_NO_STORE)

        def mutate(write_session, operation, *, device_metadata=False, organization_retirement=False,
                   unattended_plan=False, unattended_ac_plan=False, unattended_switch_plan=False,
                   unattended_dedicated_plan=False, unattended_plan_generation=False, unattended_radio_plan=False,
                   device_engineering=False, device_replacement=False,
                   fit_ap_segment_periods=False, management_address_periods=False, fit_ap_point_metadata=False,
                   vehicle_operating_scope=False, device_organization_periods=False, fit_ap_controller_history=False,
                   fit_ap_mac_periods=False, management_address_role_swaps=False):
            if (device_metadata or organization_retirement or unattended_plan or device_engineering or device_replacement
                    or fit_ap_segment_periods or management_address_periods or fit_ap_point_metadata or vehicle_operating_scope
                    or device_organization_periods or fit_ap_controller_history or fit_ap_mac_periods
                    or management_address_role_swaps) and write_session is not runtime_metadata:
                raise HTTPException(403,"device metadata requires ordinary native runtime writer",headers=_NO_STORE)
            try:
                if write_session is runtime_metadata:
                    owner = runtime_metadata.metadata_writer()
                    with owner.open(runtime=runtime_metadata) as session:
                        return session.mutate(operation,device_metadata=device_metadata,organization_retirement=organization_retirement,
                                              unattended_plan=unattended_plan, device_engineering=device_engineering,
                                              device_replacement=device_replacement,
                                              **({"recover_replacement": True} if device_replacement else {}),
                                              **({"fit_ap_segment_periods": True} if fit_ap_segment_periods else {}),
                                              **({"management_address_periods": True} if management_address_periods else {}),
                                              **({"management_address_role_swaps": True} if management_address_role_swaps else {}),
                                              **({"fit_ap_point_metadata": True} if fit_ap_point_metadata else {}),
                                              **({"vehicle_operating_scope": True} if vehicle_operating_scope else {}),
                                              **({"device_organization_periods": True} if device_organization_periods else {}),
                                              **({"fit_ap_controller_history": True} if fit_ap_controller_history else {}),
                                              **({"fit_ap_mac_periods": True} if fit_ap_mac_periods else {}),
                                              **({"unattended_ac_plan": True} if unattended_ac_plan else {}),
                                              **({"unattended_switch_plan": True} if unattended_switch_plan else {}),
                                              **({"unattended_plan_generation": True} if unattended_plan_generation else {}),
                                              **({"unattended_radio_plan": True} if unattended_radio_plan else {}),
                                              **({"unattended_dedicated_plan": True} if unattended_dedicated_plan else {}))
                return write_session.mutate(operation)
            except StaticSnapshotCapacityError as exc:
                raise HTTPException(409, detail={
                    "code": "STATIC_SNAPSHOT_CAPACITY_EXCEEDED",
                    "message": "基础资料超过快照容量上限，变更未写入",
                }, headers=_NO_STORE) from exc
            except (PersistentCatalogWriteBlocked, OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(
                    409, "persistent V2 Catalog write stopped; approval or generation requires recovery",
                    headers=_NO_STORE,
                ) from exc

        from netconsole.repositories.v2_persistent_rail_placement import (
            read_rail_placements,
            add_rail_placement,
            register_rail_placement_segment,
            replace_rail_placement,
            remove_rail_placement,
        )

        def rail_placement_scope(request, response, site_id, requested_launch_id, extra_query_keys=()):
            scope(site_id,response)
            expected_keys=sorted(["requested_launch_id","site_id",*extra_query_keys])
            if requested_launch_id != launch_id or sorted(key for key,_ in request.query_params.multi_items()) != expected_keys:
                raise HTTPException(409,"rail placement scope changed",headers=_NO_STORE)

        from netconsole.repositories.v2_persistent_fit_ap_point_metadata import (
            FitApPointConflict, read_fit_ap_point_metadata, write_fit_ap_point_metadata,
        )
        from netconsole.repositories.v2_persistent_device_batch import _id as _point_id

        def point_station_view(station):
            return None if station is None else {"org_id": encode_id(station[0]), "name": station[1]}

        def point_metadata_view(ap, ac, *, writable):
            if runtime_metadata is None:
                value = read_fit_ap_point_metadata(site, ap, ac)
            else:
                with runtime_metadata.hold_site() as (current, _, __):
                    value = read_fit_ap_point_metadata(current, ap, ac)
            return {
                **binding, "fit_ap_id": encode_id(ap), "ac_id": encode_id(ac),
                "assignment_period": str(value.assignment_period),
                "updated_at_ns": None if value.updated_at_ns is None else str(value.updated_at_ns),
                "mileage": value.mileage, "location_note": value.location_note,
                "direction": value.direction, "editable": writable,
                "station_override": point_station_view(value.station_override),
                "effective_station": point_station_view(value.station_override or value.registered_station),
            }, value

        @app.get("/api/v2/integer/catalog/devices/{device_id}/fit-ap-point-metadata")
        def get_fit_ap_point_metadata(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                      device_id: str, ac_id: str):
            rail_placement_scope(request, response, site_id, requested_launch_id, ("ac_id",))
            try:
                ap, ac = _point_id(device_id), _point_id(ac_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc), headers=_NO_STORE) from None
            try:
                result, _ = point_metadata_view(ap, ac, writable=metadata_ready())
            except FitApPointConflict as exc:
                raise HTTPException(409, str(exc), headers=_NO_STORE) from None
            except (ValueError, RuntimeError, OSError, sqlite3.DatabaseError):
                raise HTTPException(503, "FIT-AP point metadata unavailable", headers=_NO_STORE) from None
            return result

        if runtime_metadata is not None:
            @app.patch("/api/v2/integer/catalog/devices/{device_id}/fit-ap-point-metadata")
            def patch_fit_ap_point_metadata(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                            device_id: str, ac_id: str, payload: object = Body(...)):
                rail_placement_scope(request, response, site_id, requested_launch_id, ("ac_id",))
                writer = write_scope(site_id, response, metadata=True)
                if type(payload) is not dict or set(payload) != {"expected_assignment_period", "expected_updated_at_ns", "fields"}:
                    raise HTTPException(422, "exact FIT-AP point metadata revision and patch required", headers=_NO_STORE)
                try:
                    ap, ac = _point_id(device_id), _point_id(ac_id)
                    period = payload["expected_assignment_period"]
                    period = 0 if period == "0" else _point_id(period)
                    revision = _point_id(payload["expected_updated_at_ns"], True)
                    fields = payload["fields"]
                    if type(fields) is dict and "station_org_id" in fields:
                        fields = {**fields, "station_org_id": _point_id(fields["station_org_id"], True)}
                    saved = mutate(writer, lambda current, **options: write_fit_ap_point_metadata(
                        current, ap, ac, expected_assignment_period=period, expected_updated_at_ns=revision,
                        fields=fields, **options,
                    ), fit_ap_point_metadata=True)
                    result, observed = point_metadata_view(ap, ac, writable=True)
                    if saved != observed:
                        raise FitApPointConflict("FIT-AP point metadata changed before readback")
                except FitApPointConflict as exc:
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from None
                except (RuntimeError, OSError, sqlite3.DatabaseError):
                    raise HTTPException(409, "FIT-AP point metadata write or readback unavailable", headers=_NO_STORE) from None
                except ValueError as exc:
                    raise HTTPException(422, str(exc), headers=_NO_STORE) from None
                return result

        @app.get("/api/v2/integer/catalog/rail-placement")
        def get_rail_placement(request: Request,response: Response,site_id: str,requested_launch_id: str):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            try:
                if runtime_metadata is not None:
                    with runtime_metadata.hold_site() as (current,_,__):
                        data=read_rail_placements(current)
                else:
                    data=read_rail_placements(site)
            except (ValueError,OSError,sqlite3.DatabaseError):
                raise HTTPException(503,"registered rail placement unavailable",headers=_NO_STORE) from None
            return {**binding,**data}

        @app.put("/api/v2/integer/catalog/rail-placement")
        def put_rail_placement(request: Request,response: Response,site_id: str,requested_launch_id: str,payload: object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"device_id","segment_id"} or any(type(v) is not str for v in payload.values()):
                raise HTTPException(422,"explicit registered AP and segment required",headers=_NO_STORE)
            try:
                device_id,segment_id=_optional_id(payload["device_id"]),_optional_id(payload["segment_id"])
                created=mutate(writer, lambda current, **options: add_rail_placement(current, device_id, segment_id, **options),
                               fit_ap_segment_periods=True)
                with runtime_metadata.hold_site() as (current,_,__):
                    data=read_rail_placements(current)
                if {"device_id":encode_id(device_id),"segment_id":encode_id(segment_id)} not in data["placements"]:
                    raise ValueError("rail placement readback mismatch")
            except (ValueError,LookupError):
                raise HTTPException(400,"registered active AP and station segment required",headers=_NO_STORE) from None
            return {**binding,"created":created,**data}

        @app.patch("/api/v2/integer/catalog/rail-placement")
        def patch_rail_placement(request: Request,response: Response,site_id: str,requested_launch_id: str,payload: object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            required={"device_id","expected_segment_id","replacement_device_id","replacement_segment_id"}
            if type(payload) is not dict or set(payload)!=required or any(type(v) is not str for v in payload.values()):
                raise HTTPException(422,"exact previous and replacement AP interval association required",headers=_NO_STORE)
            try:
                old_device=_optional_id(payload["device_id"])
                old_segment=_optional_id(payload["expected_segment_id"])
                new_device=_optional_id(payload["replacement_device_id"])
                new_segment=_optional_id(payload["replacement_segment_id"])
                mutate(writer, lambda current, **options: replace_rail_placement(
                    current, old_device, old_segment, new_device, new_segment, **options), fit_ap_segment_periods=True)
                with runtime_metadata.hold_site() as (current,_,__):
                    data=read_rail_placements(current)
                old_pair={"device_id":encode_id(old_device),"segment_id":encode_id(old_segment)}
                new_pair={"device_id":encode_id(new_device),"segment_id":encode_id(new_segment)}
                if (old_pair != new_pair and old_pair in data["placements"]) or new_pair not in data["placements"]:
                    raise ValueError("rail placement replacement readback mismatch")
            except ValueError as exc:
                raise HTTPException(409,"rail placement changed or replacement is invalid",headers=_NO_STORE) from exc
            return {**binding,**data}

        @app.delete("/api/v2/integer/catalog/rail-placement")
        def delete_rail_placement(request: Request,response: Response,site_id: str,requested_launch_id: str,device_id: str,segment_id: str):
            rail_placement_scope(request,response,site_id,requested_launch_id,("device_id","segment_id"))
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            try:
                ap_identity,segment_identity=_optional_id(device_id),_optional_id(segment_id)
                removed=mutate(writer,lambda current:remove_rail_placement(current,ap_identity,segment_identity))
                with runtime_metadata.hold_site() as (current,_,__):
                    data=read_rail_placements(current)
                pair={"device_id":encode_id(ap_identity),"segment_id":encode_id(segment_identity)}
                if pair in data["placements"]:
                    raise ValueError("rail placement removal readback mismatch")
            except ValueError as exc:
                raise HTTPException(409,"rail placement changed or removal could not be verified",headers=_NO_STORE) from exc
            return {**binding,"removed":removed,**data}

        @app.post("/api/v2/integer/catalog/rail-placement/segments")
        def create_rail_placement_segment(request: Request,response: Response,site_id: str,requested_launch_id: str,payload: object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"from_org_id","to_org_id","direction"} or any(type(v) is not str for v in payload.values()):
                raise HTTPException(422,"explicit registered station pair and direction required",headers=_NO_STORE)
            try:
                start,end=_optional_id(payload["from_org_id"]),_optional_id(payload["to_org_id"])
                identity=mutate(writer,lambda current:register_rail_placement_segment(current,start,end,payload["direction"]))
                with runtime_metadata.hold_site() as (current,_,__):
                    data=read_rail_placements(current)
                if {"segment_id":encode_id(identity),"from_org_id":encode_id(start),"to_org_id":encode_id(end),"direction":payload["direction"]} not in data["segments"]:
                    raise ValueError("rail segment readback mismatch")
            except (ValueError,LookupError) as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,"segment_id":encode_id(identity),**data}

        @app.put("/api/v2/integer/catalog/rail-placement/segments/{segment_id}")
        def update_rail_placement_segment(request:Request,response:Response,site_id:str,requested_launch_id:str,
                                          segment_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"expected_direction","direction"} or any(type(value) is not str for value in payload.values()):
                raise HTTPException(422,"exact current and replacement segment direction required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_placement import RailSegmentConflict,update_rail_placement_segment
            try:
                identity=_optional_id(segment_id)
                if identity is None:
                    raise ValueError("persistent rail segment identity required")
                mutate(writer,lambda current:update_rail_placement_segment(
                    current,identity,payload["expected_direction"],payload["direction"],
                ))
                with runtime_metadata.hold_site() as (current,_,__):
                    data=read_rail_placements(current)
                segment=next((row for row in data["segments"] if row["segment_id"]==encode_id(identity)),None)
                if segment is None or segment["direction"]!=payload["direction"]:
                    raise ValueError("rail segment direction readback mismatch")
            except RailSegmentConflict as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except (ValueError,LookupError) as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,"segment_id":encode_id(identity),**data}

        @app.post("/api/v2/integer/catalog/rail-placement/import/preview")
        @app.post("/api/v2/integer/catalog/rail-placement/import")
        def rail_placement_import(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary engineering writer unavailable",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_import import parse_rail_import,preview_rail_import,create_rail_import,readback_rail_import,RailImportRejected
            from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
            preview=request.url.path.endswith("/preview")
            try:
                text,digest=parse_rail_import(payload,commit=not preview)
                if preview:
                    with runtime_metadata.hold_site() as (current,_,__):result=preview_rail_import(current,text)
                else:
                    rows=mutate(writer, lambda current, **options: create_rail_import(current, text, digest, **options),
                                fit_ap_segment_periods=True)
                    with runtime_metadata.hold_site() as (current,_,__):result={"rows":readback_rail_import(current,rows)}
            except RailImportRejected as exc:
                raise HTTPException(409,detail={"code":"RAIL_IMPORT_REJECTED","message":"工程关联未写入，请重新预览","details":{"errors":exc.errors}},headers=_NO_STORE) from None
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**result}

        @app.get("/api/v2/integer/catalog/rail-base-data")
        def get_rail_base_data(request:Request,response:Response,site_id:str,requested_launch_id:str):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            from netconsole.repositories.v2_persistent_rail_base_data import read_rail_base_data
            try:
                if runtime_metadata is not None:
                    with runtime_metadata.hold_site() as (current,_,__):data=read_rail_base_data(current)
                else:data=read_rail_base_data(site)
            except (ValueError,OSError,sqlite3.DatabaseError):
                raise HTTPException(503,"registered rail base data unavailable",headers=_NO_STORE) from None
            return {**binding,**data}

        @app.get("/api/v2/integer/catalog/rail-base-data/export")
        def export_native_rail_base_data(request:Request,response:Response,site_id:str,requested_launch_id:str,category:str):
            scope(site_id,response)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["category","requested_launch_id","site_id"]:
                raise HTTPException(409,"rail base-data export scope changed",headers=_NO_STORE)
            if category not in ("stations","segments","vehicles"):
                raise HTTPException(400,"invalid rail base-data export category",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_base_data import export_rail_base_data
            try:
                if runtime_metadata is not None:
                    with runtime_metadata.hold_site() as (current,_,__):payload=export_rail_base_data(current,category)
                else:payload=export_rail_base_data(site,category)
            except (ValueError,OSError,sqlite3.DatabaseError):
                raise HTTPException(503,"rail base-data export unavailable",headers=_NO_STORE) from None
            return Response(payload,media_type="text/csv",headers={**_NO_STORE,
                "Content-Disposition":f'attachment; filename="netconsole-v2-rail-{category}.csv"',
                "Content-Length":str(len(payload))})

        @app.post("/api/v2/integer/catalog/rail-base-data/vehicles")
        def add_rail_vehicle(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary vehicle base-data writer unavailable",headers=_NO_STORE)
            fields = {"fleet_code", "home"}
            if type(payload) is not dict or set(payload) not in (fields, fields | {"operating_scope"}) or type(payload["fleet_code"]) is not str:
                raise HTTPException(422,"explicit fleet code and optional registered home required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_base_data import (
                read_rail_base_data, add_registered_vehicle, decode_vehicle_operating_scope,
            )
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                home=payload["home"]
                if home is not None:
                    if type(home) is not dict or set(home)!={"org_id","name","kind","parent_org_id"} or type(home["name"]) is not str or home["kind"] not in ("depot","parking_yard"):
                        raise ValueError("exact registered depot or parking yard required")
                    home=(_id(home["org_id"]),home["name"],home["kind"],_id(home["parent_org_id"],True))
                operating = decode_vehicle_operating_scope(payload["operating_scope"]) if "operating_scope" in payload else None
                identity = mutate(writer, lambda current, **options: add_registered_vehicle(
                    current, payload["fleet_code"], home, operating_scope=operating, **options,
                ), vehicle_operating_scope=operating is not None)
                with runtime_metadata.hold_site() as (current,_,__):data=read_rail_base_data(current)
                if not any(r["vehicle_id"]==encode_id(identity) and r["fleet_code"]==payload["fleet_code"].strip()
                           and r["home_org_id"]==(None if home is None else encode_id(home[0]))
                           and (operating is None or r["operating_scope"] == operating.wire()) for r in data["vehicles"]):
                    raise BatchScopeChanged("vehicle readback mismatch")
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,"vehicle_id":encode_id(identity),**data}

        @app.put("/api/v2/integer/catalog/rail-base-data/vehicles/{vehicle_id}")
        def edit_rail_vehicle(request:Request,response:Response,site_id:str,requested_launch_id:str,vehicle_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary vehicle base-data writer unavailable",headers=_NO_STORE)
            fields = {"fleet_code", "home", "expected_fleet_code", "expected_home_org_id"}
            if (type(payload) is not dict or set(payload) not in (fields, fields | {"operating_scope", "expected_operating_scope"})
                    or type(payload["fleet_code"]) is not str or type(payload["expected_fleet_code"]) is not str):
                raise HTTPException(422,"exact prior and requested vehicle metadata required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_base_data import (
                read_rail_base_data, edit_registered_vehicle, decode_vehicle_operating_scope,
            )
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                home=payload["home"]
                if home is not None:
                    if type(home) is not dict or set(home)!={"org_id","name","kind","parent_org_id"} or type(home["name"]) is not str or home["kind"] not in ("depot","parking_yard"):
                        raise ValueError("exact registered depot or parking yard required")
                    home=(_id(home["org_id"]),home["name"],home["kind"],_id(home["parent_org_id"],True))
                identity=_id(vehicle_id)
                expected=_id(payload["expected_home_org_id"],True)
                operating = None
                expected_operating = None
                if "operating_scope" in payload:
                    operating = decode_vehicle_operating_scope(payload["operating_scope"])
                    expected_operating = decode_vehicle_operating_scope(payload["expected_operating_scope"])
                mutate(writer, lambda current, **options: edit_registered_vehicle(
                    current, identity, payload["expected_fleet_code"], expected, payload["fleet_code"], home,
                    expected_operating_scope=expected_operating, operating_scope=operating, **options,
                ), vehicle_operating_scope=operating is not None)
                with runtime_metadata.hold_site() as (current,_,__):data=read_rail_base_data(current)
                if not any(r["vehicle_id"]==encode_id(identity) and r["fleet_code"]==payload["fleet_code"].strip()
                           and r["home_org_id"]==(None if home is None else encode_id(home[0]))
                           and (operating is None or r["operating_scope"] == operating.wire()) for r in data["vehicles"]):
                    raise BatchScopeChanged("vehicle readback mismatch")
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,"vehicle_id":encode_id(identity),**data}

        @app.post("/api/v2/integer/catalog/rail-base-data/vehicle-assignments")
        def add_rail_vehicle_assignment(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary vehicle assignment writer unavailable",headers=_NO_STORE)
            required={"vehicle_id","device_id","address_id","role","expected_address","effective_from"}
            if type(payload) is not dict or set(payload)!=required or any(type(payload[key]) is not str for key in ("role","expected_address","effective_from")):
                raise HTTPException(422,"exact vehicle, MR address identity and literal, role and effective time required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_base_data import read_rail_base_data,add_vehicle_device_address_assignment
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                vehicle_id,device_id,address_id=(_id(payload[key]) for key in ("vehicle_id","device_id","address_id"))
                assignment_id=mutate(writer,lambda current:add_vehicle_device_address_assignment(
                    current,vehicle_id=vehicle_id,device_id=device_id,address_id=address_id,
                    role=payload["role"],expected_address=payload["expected_address"],effective_from=payload["effective_from"]))
                with runtime_metadata.hold_site() as (current,_,__):data=read_rail_base_data(current)
                if not any(row["assignment_id"]==encode_id(assignment_id) for row in data["vehicle_assignments"]):
                    raise BatchScopeChanged("vehicle assignment readback mismatch")
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**data,"assignment_id":encode_id(assignment_id)}

        @app.put("/api/v2/integer/catalog/rail-base-data/vehicle-assignments/{assignment_id}")
        def close_rail_vehicle_assignment(request:Request,response:Response,site_id:str,requested_launch_id:str,assignment_id:str,payload:object=Body(...)):
            rail_placement_scope(request,response,site_id,requested_launch_id)
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary vehicle assignment writer unavailable",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"expected_effective_until","effective_until"} or (payload["expected_effective_until"] is not None and type(payload["expected_effective_until"]) is not str) or type(payload["effective_until"]) is not str:
                raise HTTPException(422,"exact assignment preimage and requested end time required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_rail_base_data import read_rail_base_data,close_vehicle_device_address_assignment
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                identity=_id(assignment_id)
                mutate(writer,lambda current:close_vehicle_device_address_assignment(
                    current,assignment_id=identity,expected_effective_until=payload["expected_effective_until"],effective_until=payload["effective_until"]))
                with runtime_metadata.hold_site() as (current,_,__):data=read_rail_base_data(current)
                if not any(row["assignment_id"]==encode_id(identity) and row["effective_until"]==payload["effective_until"] for row in data["vehicle_assignments"]):
                    raise BatchScopeChanged("vehicle assignment close readback mismatch")
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**data}

        # Shared with the private owned Desktop save action, never bound to a
        # renderer-supplied path or separate storage scope.
        app.state.capture_static_snapshot = lambda: export_static_catalog(site, site_id=site.site_id)

        def require_runtime_syslog_request(request: Request) -> None:
            if runtime_admission is None:
                return
            if sorted(key for key, _ in request.query_params.multi_items()) != ["launch_id", "site_id"]:
                raise HTTPException(400, "ordinary Syslog accepts only current site and launch", headers=_NO_STORE)
            if request.method == "POST" and (
                request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers
            ):
                raise HTTPException(400, "ordinary Syslog start and stop accept no payload", headers=_NO_STORE)

        def require_syslog_binding(response: Response, site_id: str, requested_launch_id: str) -> None:
            scope(site_id, response)
            if requested_launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)

        @contextmanager
        def syslog_application_for(response: Response, site_id: str, requested_launch_id: str):
            nonlocal syslog_application
            require_syslog_binding(response, site_id, requested_launch_id)
            if syslog_application_factory is None and runtime_admission is None:
                raise HTTPException(403, "operator Syslog approval required", headers=_NO_STORE)
            with syslog_lock:
                if syslog_stopping.is_set():
                    raise HTTPException(503, "integer Syslog owner is stopping", headers=_NO_STORE)
                if syslog_application is None:
                    try:
                        syslog_application = (ProductRuntimeSyslog(runtime_admission) if runtime_admission is not None
                                              else syslog_application_factory())
                    except PermissionError:
                        raise HTTPException(403, "operator Syslog approval required", headers=_NO_STORE) from None
                    except (OSError, RuntimeError, TypeError, ValueError):
                        raise HTTPException(503, "integer Syslog host application unavailable", headers=_NO_STORE) from None
                if not all(
                    callable(getattr(syslog_application, name, None))
                    for name in ("readback", "stop", "reopen")
                ):
                    raise HTTPException(503, "invalid trusted Syslog host application", headers=_NO_STORE)
                yield syslog_application

        def require_ordinary_syslog_control(application):
            # Called under syslog_lock. A normal workspace cannot replace
            # the exact run reserved by an active Ground plan. Exact run
            # cancellation from TaskCenter remains available.
            active_scope = (application, application.current_scope) if type(application) is ProductRuntimeSyslog else None
            if active_scope is not None and (resident_syslog_only_scope == active_scope or (
                    cycle_syslog_scope == active_scope and (aggregate_start_lock.locked() or unattended_cycles.reserved))):
                raise HTTPException(409,"Syslog belongs to current Ground monitoring plan",headers=_NO_STORE)

        @contextmanager
        def syslog_settings_application_for(response,site_id,requested_launch_id):
            with syslog_application_for(response,site_id,requested_launch_id) as application:
                require_ordinary_syslog_control(application)
                yield application

        def syslog_status(application) -> dict[str, object]:
            state = getattr(application, "state", None)
            state = getattr(state, "value", state)
            loss = getattr(application, "loss_snapshot", None)
            if callable(loss):
                loss = loss()
            saved_listener = getattr(application, "saved_listener", None)
            saved_revision = getattr(application, "saved_revision", None)
            if (
                not isinstance(state, str)
                or not isinstance(loss, dict)
                or type(saved_listener) is not SyslogListenerConfig
                or type(saved_revision) is not str
                or saved_revision != syslog_listener_revision(site.site_id, saved_listener)
            ):
                raise ValueError("invalid trusted Syslog status")
            return {
                **binding,
                "state": state,
                "saved_listener": {
                    **saved_listener.as_settings(),
                    "revision": saved_revision,
                },
                "address": _syslog_address(getattr(application, "address", None)),
                "tcp_address": _syslog_address(getattr(application, "tcp_address", None)),
                "udp_address": _syslog_address(getattr(application, "udp_address", None)),
                "loss": dict(loss),
                **(application.desktop_stop_status() if type(application) is IntegerSyslogDesktopRuntime else {}),
                **({"runtime_owner": True, "runtime_admission": application.runtime_admission,
                    "resources_released": application.shutdown_resources_released,
                    "storage": application.storage_snapshot,
                    "traffic": application.traffic_snapshot,
                    "bind_errors": application.bind_errors,
                    "receive_errors": application.receive_errors,
                    "confirmed_facts": application.confirmed_fact_count,
                    "finalization_recovery": application.finalization_recovery}
                   if type(application) is ProductRuntimeSyslog else {}),
            }

        def syslog_readback(application):
            if type(application) is ProductRuntimeSyslog:
                facts, total = application.readback_summary()
                if type(total) is not int or total < len(facts):
                    raise ValueError("invalid native Syslog readback total")
                metadata = {"total_count":total,"has_more":total>len(facts),"coverage":"LATEST_COMMITTED_PREVIEW"}
            else:
                facts = application.readback()
                metadata = {}
            if not isinstance(facts, tuple) or any(not isinstance(item, dict) for item in facts):
                raise ValueError("invalid trusted Syslog readback")
            return [dict(item) for item in facts], metadata

        def static_saved_listener() -> dict[str, object]:
            address, port, tcp_enabled, udp_enabled = read_native_syslog_listener_settings(site)
            config = SyslogListenerConfig(
                address=address, port=port, tcp_enabled=tcp_enabled, udp_enabled=udp_enabled,
            )
            return {
                **config.as_settings(),
                "revision": syslog_listener_revision(site.site_id, config),
            }

        @app.get("/api/v2/integer/syslog/config")
        def syslog_config(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_runtime_syslog_request(request)
            require_syslog_binding(response, site_id, launch_id)
            saved_listener = _read_catalog(static_saved_listener)
            return {**binding, "saved_listener": saved_listener}

        if runtime_admission is not None:
            install_runtime_syslog_settings_route(app, application_for=syslog_settings_application_for, binding=binding, status_for=syslog_status)

        @app.get("/api/v2/integer/syslog/status")
        def syslog_status_read(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_runtime_syslog_request(request)
            with syslog_application_for(response, site_id, launch_id) as application:
                try:
                    if type(application) is ProductRuntimeSyslog:
                        application.refresh_idle_config()
                    payload = syslog_status(application)
                    if type(application) is ProductRuntimeSyslog and payload["state"] not in {"READY", "STOPPED"}:
                        payload["live_raw_preview"] = application.live_raw_preview()
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "integer Syslog status unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return payload

        @app.get("/api/v2/integer/syslog/facts")
        def syslog_facts(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_runtime_syslog_request(request)
            with syslog_application_for(response, site_id, launch_id) as application:
                try:
                    facts, metadata = syslog_readback(application)
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "integer Syslog Facts unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return {**binding, "facts": facts, "count": len(facts), **metadata}

        @app.get("/api/v2/integer/syslog/readback")
        def syslog_readback_route(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_runtime_syslog_request(request)
            with syslog_application_for(response, site_id, launch_id) as application:
                try:
                    readback, metadata = syslog_readback(application)
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "integer Syslog readback unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return {**binding, "readback": readback, "count": len(readback), **metadata}

        @app.post("/api/v2/integer/syslog/stop")
        def syslog_stop(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            nonlocal ground_syslog_archive_confirmed,ground_syslog_stop_requested
            require_runtime_syslog_request(request)
            with syslog_application_for(response, site_id, launch_id) as application:
                require_ordinary_syslog_control(application)
                try:
                    if type(application) is ProductRuntimeSyslog and ground_syslog_scope==(application,application.current_scope):
                        ground_syslog_stop_requested=ground_syslog_scope
                    if application.stop() is not True:
                        raise RuntimeError("Syslog drain is not confirmed")
                    payload = syslog_status(application)
                    if type(application) is ProductRuntimeSyslog and ground_syslog_scope==(application,application.current_scope):
                        ground_syslog_archive_confirmed=ground_syslog_scope
                except HTTPException:
                    raise
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "integer Syslog drain not confirmed", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return payload

        @app.post("/api/v2/integer/syslog/reopen")
        def syslog_reopen(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            require_runtime_syslog_request(request)
            with syslog_application_for(response, site_id, launch_id) as application:
                require_ordinary_syslog_control(application)
                try:
                    address = application.reopen()
                    _syslog_address(address)
                    payload = syslog_status(application)
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "integer Syslog reopen failed", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return {**payload, "reopened": True}

        if runtime_admission is not None:
            @app.post("/api/v2/integer/syslog/retry-missing")
            def syslog_retry_missing(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
                require_runtime_syslog_request(request)
                with syslog_application_for(response, site_id, launch_id) as application:
                    if type(application) is not ProductRuntimeSyslog:
                        raise HTTPException(403, "ordinary Syslog owner required", headers=_NO_STORE)
                    try:
                        recovered = application.retry_missing_listener()
                        payload = syslog_status(application)
                    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                        raise HTTPException(409, "current Syslog listener retry unavailable", headers=_NO_STORE) from None
                response.headers.update(_NO_STORE)
                return {**payload, "recovered": recovered}

        def quick_ping_status_payload() -> dict[str, object]:
            payload: dict[str, object] = {
                **binding,
                "status": "failed" if quick_ping_state == "TIMED_OUT" else quick_ping_state.lower(),
                "facts": quick_ping_facts,
                "raw_records": quick_ping_raw_records,
                "drain_unconfirmed": quick_ping_state == "DRAIN_UNCONFIRMED",
            }
            if quick_ping_state == "TIMED_OUT":
                payload["reason"] = "QUICK_PING_NATIVE_DEADLINE"
            if quick_ping_task_id is not None:
                payload["task_id"] = encode_id(quick_ping_task_id)
            if quick_ping_session_id is not None:
                payload["session_id"] = encode_id(quick_ping_session_id)
            if quick_ping_completion_witness is not None:
                payload["completion_witness"] = quick_ping_completion_witness
            return payload

        def release_quick_ping() -> bool:
            """Run only under the lifecycle lock; retain an unconfirmed owner."""
            nonlocal quick_ping_application, quick_ping_state, quick_ping_raw_records
            application = quick_ping_application
            if application is None:
                return True
            try:
                confirmed = application.release_after_confirmed_exit() is True
                if type(application) is IntegerQuickPingDesktopApplication:
                    quick_ping_raw_records = application.raw_records
                if confirmed and type(application) is IntegerQuickPingDesktopApplication:
                    if application.settle_timeout():
                        quick_ping_state = "TIMED_OUT"
                    elif application.retry_stop_finalization():
                        quick_ping_state = "CANCELLED"
            except Exception:
                return False
            if confirmed:
                if runtime_admission is not None and type(application) is IntegerQuickPingDesktopApplication:
                    request = application.approval.start.scope.approved_request
                    collection_scheduler.release_parked_device(f"{site.site_id}:{request.device_id}", application)
                quick_ping_application = None
            return confirmed

        @app.get("/api/v2/integer/quick-ping/target")
        def quick_ping_target(response: Response, site_id: str, launch_id: str,
                              device_id: str | None = None, address_id: str | None = None) -> dict:
            """Expose the approved target and finite operation preview for renderer selection."""
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if runtime_admission is not None and (device_id is not None or address_id is not None):
                if device_id is None or address_id is None:
                    raise HTTPException(400, "device and address are required", headers=_NO_STORE)
                try:
                    target = runtime_admission.preview_target(_optional_id(device_id), _optional_id(address_id))
                except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                    raise HTTPException(403, "selected Quick Ping target is unavailable", headers=_NO_STORE) from None
                return {**binding, "device_id": encode_id(target.device_id), "address_id": encode_id(target.address_id),
                        "role": target.role, "address": target.address, "configuration": quick_ping_configuration()}
            reader = runtime_quick_ping_history if runtime_admission is not None else quick_ping_history
            if reader is None:
                raise HTTPException(403, "Quick Ping target not admitted", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            target = reader.approval.start.scope.approved_request
            return {
                **binding,
                "device_id": encode_id(target.device_id),
                "address_id": encode_id(target.address_id),
                "role": target.role,
                "address": reader.approval.start.approved_address,
                "configuration": quick_ping_configuration(),
            }

        @app.post("/api/v2/integer/runtime/local-source")
        def initialize_local_source(response: Response, site_id: str, launch_id: str, payload: object = Body(...)):
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if runtime_admission is None:
                raise HTTPException(403, "native local source setup unavailable", headers=_NO_STORE)
            if type(payload) is not dict or set(payload) != {"device_id", "address_id"} or not all(
                type(payload[key]) is str for key in payload
            ):
                raise HTTPException(400, "select a device and management address", headers=_NO_STORE)
            device_id, address_id = _optional_id(payload["device_id"]), _optional_id(payload["address_id"])
            def register():
                try:
                    runtime_admission.register_local_source(device_id, address_id)
                except (OSError, ValueError, RuntimeError, TypeError, LookupError, sqlite3.DatabaseError):
                    raise HTTPException(409, "local source setup blocked; existing identity preserved", headers=_NO_STORE) from None
                return {**binding, "status": "registered"}
            return run_catalog_collection(
                collection_scheduler, operation="LOCAL_SOURCE_ENROLLMENT", site_id=site.site_id, device_id=device_id,
                lease_active=lambda: site.active() and not quick_ping_stopping.is_set(), run=register,
            )

        @app.post("/api/v2/integer/quick-ping/start")
        def start_quick_ping(response: Response, site_id: str, launch_id: str, payload: object = Body(None)) -> dict:
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if quick_ping_stopping.is_set():
                raise HTTPException(503, "Quick Ping product host is stopping", headers=_NO_STORE)
            if runtime_admission is not None:
                if type(payload) is not dict or set(payload) != {"device_id", "address_id"} or not all(
                    type(payload[key]) is str for key in payload
                ):
                    raise HTTPException(400, "select a device and management address", headers=_NO_STORE)
                device_id, address_id = _optional_id(payload["device_id"]), _optional_id(payload["address_id"])
                with quick_ping_lock:
                    if not acquire_quick_ping_request():
                        raise HTTPException(409, "Quick Ping request is already admitted", headers=_NO_STORE)
                    runtime_quick_ping_cancel.clear()
                def run_selected():
                    try:
                        with runtime_admission.hold_site():
                            return execute_quick_ping(response, site_id, launch_id, (device_id, address_id))
                    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                        raise HTTPException(503, "native runtime identity unavailable", headers=_NO_STORE) from None

                try:
                    return run_catalog_collection(
                        collection_scheduler, operation="QUICK_PING", site_id=site.site_id, device_id=device_id,
                        lease_active=lambda: site.active() and not quick_ping_stopping.is_set() and not runtime_quick_ping_cancel.is_set(),
                        run=run_selected,
                    )
                finally:
                    runtime_quick_ping_request.release()
            if payload is not None:
                raise HTTPException(403, "native runtime admission unavailable", headers=_NO_STORE)
            if quick_ping_application_factory is None:
                raise HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE)
            if collection_scheduler is None:
                raise HTTPException(503, "Quick Ping scheduler unavailable", headers=_NO_STORE)
            device_id = getattr(quick_ping_application_factory, "device_id", None)
            if type(device_id) is not int or device_id < 1:
                raise HTTPException(503, "Quick Ping approved target unavailable", headers=_NO_STORE)
            return run_catalog_collection(
                collection_scheduler, operation="QUICK_PING", site_id=site.site_id,
                device_id=device_id,
                lease_active=lambda: site.active() and not quick_ping_stopping.is_set(),
                run=lambda: execute_quick_ping(response, site_id, launch_id),
            )

        def execute_quick_ping(response: Response, site_id: str, launch_id: str, selected=None) -> dict:
            """Run only a host-installed, already-approved one-shot application."""
            nonlocal quick_ping_application, quick_ping_used, quick_ping_state, runtime_quick_ping_history
            nonlocal quick_ping_raw_records, quick_ping_facts, quick_ping_completion_witness
            nonlocal quick_ping_task_id, quick_ping_session_id
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if quick_ping_application_factory is None and runtime_admission is None:
                raise HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE)
            with quick_ping_lock:
                if quick_ping_stopping.is_set() or selected is not None and runtime_quick_ping_cancel.is_set():
                    raise HTTPException(503, "Quick Ping product host is stopping", headers=_NO_STORE)
                if quick_ping_application is not None:
                    raise HTTPException(503, "Quick Ping drain is not confirmed", headers=_NO_STORE)
                if quick_ping_used and selected is None:
                    raise HTTPException(409, "operator Quick Ping approval already used", headers=_NO_STORE)
                try:
                    application = (runtime_admission.prepare_quick_ping(*selected) if selected is not None
                                   else quick_ping_application_factory())
                    run = getattr(application, "run", None)
                    release = getattr(application, "release_after_confirmed_exit", None)
                    if not callable(run) or not callable(release):
                        raise ValueError("invalid trusted Quick Ping host application")
                    if selected is None and quick_ping_history is not None and (
                        type(application) is not IntegerQuickPingDesktopApplication
                        or application.approval != quick_ping_history.approval
                    ):
                        raise PermissionError("Quick Ping owner differs from the approved History scope")
                    if selected is not None:
                        approval = application.approval
                        runtime_quick_ping_history = TrustedQuickPingHistoryReader(approval, lambda: runtime_admission.revalidate_quick_ping(approval))
                    quick_ping_application = application
                    quick_ping_used = True
                except PermissionError:
                    raise HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE) from None
                except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                    raise HTTPException(503, "Quick Ping execution failed", headers=_NO_STORE) from None
                quick_ping_state = "RUNNING"
                quick_ping_raw_records = 0
                quick_ping_facts = 0
                quick_ping_completion_witness = None
                quick_ping_done.clear()
                reader = runtime_quick_ping_history if selected is not None else quick_ping_history
                if reader is not None:
                    admitted = reader.approval.start.approved_admission
                    quick_ping_task_id = admitted.task_id
                    quick_ping_session_id = admitted.session_id

            completion = None
            error = None
            drain_confirmed = True
            try:
                if type(application) is IntegerQuickPingDesktopApplication:
                    completion = application.run_verified()
                    if (
                        type(completion) is not PublishedQuickPingCompletion
                        or completion.admitted != application.approval.start.approved_admission
                        or completion.launch_id != binding["launch_id"]
                        or completion.probes != quick_ping_configuration()["probe_count"]
                    ):
                        raise RuntimeError("Quick Ping completion scope changed")
                    facts = completion.probes
                else:
                    facts = run()
                if type(facts) is not int or facts < 1:
                    raise RuntimeError("Quick Ping completion was not confirmed")
                with quick_ping_lock:
                    quick_ping_state = "COMPLETED"
                    quick_ping_facts = facts
                    quick_ping_raw_records = int(getattr(application, "raw_records", 0))
            except QuickPingStopped:
                with quick_ping_lock:
                    quick_ping_state = "CANCELLED"
                    quick_ping_raw_records = int(getattr(application, "raw_records", 0))
            except PermissionError:
                error = HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE)
                with quick_ping_lock:
                    quick_ping_state = "FAILED"
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                error = HTTPException(503, "Quick Ping execution failed", headers=_NO_STORE)
                with quick_ping_lock:
                    quick_ping_state = "FAILED"
            finally:
                with quick_ping_lock:
                    drain_confirmed = release_quick_ping()
                    if not drain_confirmed:
                        quick_ping_state = "DRAIN_UNCONFIRMED"
                        if runtime_admission is not None and selected is not None:
                            collection_scheduler.park_device(f"{site.site_id}:{selected[0]}", application)
                    elif quick_ping_state in {"CANCELLED", "TIMED_OUT"}:
                        error = None
                    quick_ping_done.set()
            if not drain_confirmed:
                raise HTTPException(503, "Quick Ping drain is not confirmed", headers=_NO_STORE)
            if error is not None:
                raise error from None
            if completion is not None:
                with quick_ping_lock:
                    app.state.quick_ping_completion = completion
                    try:
                        saved = application.persist_completion(completion)
                    except (OSError, RuntimeError, TypeError, ValueError):
                        quick_ping_completion_witness = "UNCONFIRMED"
                    else:
                        quick_ping_completion_witness = "PERSISTED" if saved else "NOT_REQUESTED"
                    app.state.quick_ping_completion_witness = quick_ping_completion_witness
            response.headers.update(_NO_STORE)
            if quick_ping_state == "COMPLETED":
                completed = {**binding, "status": "completed", "facts": quick_ping_facts}
                if quick_ping_task_id is not None:
                    completed["task_id"] = encode_id(quick_ping_task_id)
                if quick_ping_session_id is not None:
                    completed["session_id"] = encode_id(quick_ping_session_id)
                if quick_ping_completion_witness is not None:
                    completed["completion_witness"] = quick_ping_completion_witness
                return completed
            return quick_ping_status_payload()

        @app.get("/api/v2/integer/quick-ping/status")
        def quick_ping_status(response: Response, site_id: str, launch_id: str) -> dict:
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if quick_ping_application_factory is None and runtime_admission is None:
                raise HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return quick_ping_status_payload()

        @app.post("/api/v2/integer/quick-ping/stop")
        def stop_quick_ping(response: Response, site_id: str, launch_id: str) -> dict:
            nonlocal quick_ping_state
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if quick_ping_application_factory is None and runtime_admission is None:
                raise HTTPException(403, "operator Quick Ping approval required", headers=_NO_STORE)
            with quick_ping_lock:
                application = quick_ping_application
                state = quick_ping_state
                if runtime_admission is not None:
                    runtime_quick_ping_cancel.set()
                    if application is None and runtime_quick_ping_request.locked():
                        raise HTTPException(409, "Quick Ping queued request cancellation is pending", headers=_NO_STORE)
            if state == "DRAIN_UNCONFIRMED" and application is not None and runtime_admission is not None:
                with quick_ping_lock:
                    if (quick_ping_application is application and release_quick_ping()
                            and quick_ping_state == "DRAIN_UNCONFIRMED"):
                        quick_ping_state = "FAILED"
            if state == "RUNNING" and application is not None:
                request_stop = getattr(application, "request_stop", None)
                if not callable(request_stop):
                    raise HTTPException(503, "Quick Ping owner cannot confirm stop", headers=_NO_STORE)
                request_stop()
                if not quick_ping_done.wait(12.0):
                    raise HTTPException(503, "Quick Ping drain is not confirmed", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return quick_ping_status_payload()

        def direct_quick_ping_control(task=None,session=None,*,cancel=False):
            nonlocal quick_ping_state
            with quick_ping_lock:
                reader=runtime_quick_ping_history
                if runtime_admission is None or reader is None:
                    raise PermissionError("ordinary Quick Ping task unavailable")
                admitted=reader.approval.start.approved_admission
                if task is not None and (admitted.task_id,admitted.session_id)!=(task,session):
                    raise PermissionError("original direct Quick Ping task differs")
                application=quick_ping_application
                if cancel and application is not None:
                    if application.approval!=reader.approval:
                        raise PermissionError("direct Quick Ping owner changed")
                    # Only this exact current application's signal; no batch
                    # stop or aggregate stopping flag. The request lock still
                    # excludes a replacement while the native worker drains.
                    runtime_quick_ping_cancel.set()
                    if quick_ping_state=="DRAIN_UNCONFIRMED":
                        if release_quick_ping() and quick_ping_state == "DRAIN_UNCONFIRMED":
                            quick_ping_state = "FAILED"
                    elif quick_ping_state=="RUNNING":
                        application.request_stop()
                state=reader.task_state()
                active=quick_ping_application is not None
                if cancel and not active and state=="ADMITTED":
                    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
                        TrustedQuickPingPreparationApproval,abandon_persistent_quick_ping_preparation,
                    )
                    approval=reader.approval; p=runtime_admission.pins
                    prepared=TrustedQuickPingPreparationApproval(approval.start.scope,p.static_file_id,p.history_file_id,approval.start.approved_address)
                    abandon_persistent_quick_ping_preparation(prepared,admitted)
                    state=reader.task_state()
                result={"task_id":encode_id(admitted.task_id),"session_id":encode_id(admitted.session_id),"operation":"QUICK_PING",
                        "state":state,"native_outcome":"FAILED" if quick_ping_state=="TIMED_OUT" else quick_ping_state,
                        "individual_cancel_available":active}
                return {**result,"drain":"DRAIN_PENDING" if active else "DRAINED"}

        def batch_scope(site_id, requested_launch, response):
            scope(site_id,response)
            if requested_launch != binding["launch_id"]:
                raise HTTPException(409,"persistent V2 launch scope changed",headers=_NO_STORE)
            if runtime_quick_ping_batch is None or not site.active():
                raise HTTPException(403,"native Quick Ping batch unavailable",headers=_NO_STORE)
            return runtime_quick_ping_batch

        @app.post("/api/v2/integer/quick-ping/batch/start")
        def start_quick_ping_batch(response: Response, site_id: str, launch_id: str, payload: object = Body(...), request_token: str | None = None):
            if request_token is not None and not re.fullmatch(r"[0-9a-f]{32}", request_token):
                raise HTTPException(400,"invalid Quick Ping request token",headers=_NO_STORE)
            return run_quick_ping_batch(response,site_id,launch_id,payload,aggregate=False,request_token=request_token)

        def run_quick_ping_batch(response,site_id,launch_id,payload,*,peer_complete=None,aggregate=False,
                                 on_device_complete=None,request_token=None,plan_stop=None,resident_execution=None):
            nonlocal direct_batch_request
            batch = batch_scope(site_id,launch_id,response)
            pending = None if aggregate else (request_token, Event())
            if not acquire_quick_ping_request(aggregate=aggregate,direct_batch=pending):
                raise HTTPException(409,"Quick Ping request already admitted",headers=_NO_STORE)
            try:
                with quick_ping_lock:
                    if quick_ping_application is not None or quick_ping_stopping.is_set():
                        raise HTTPException(409,"Quick Ping drain remains unconfirmed",headers=_NO_STORE)
                try:
                    return {**binding,**batch.start(payload,peer_complete=peer_complete,resident_execution=resident_execution,
                        **({"on_device_complete":on_device_complete} if on_device_complete is not None else {}),
                        **({"connection_hold_stop":plan_stop} if plan_stop is not None else {}),
                        **({"cancel_before_start":pending[1] if pending is not None else plan_stop} if pending is not None or plan_stop is not None else {}))}
                except ValueError:
                    raise HTTPException(400,"select valid distinct management addresses",headers=_NO_STORE) from None
                except RuntimeError:
                    raise HTTPException(409,"Quick Ping batch unavailable",headers=_NO_STORE) from None
            finally:
                with quick_ping_scope_lock:
                    direct_batch_request = None
                    runtime_quick_ping_request.release()

        @app.get("/api/v2/integer/quick-ping/batch/status")
        def quick_ping_batch_status(response: Response, site_id: str, launch_id: str):
            batch = batch_scope(site_id,launch_id,response)
            return {**binding,**batch.snapshot()}

        @app.post("/api/v2/integer/quick-ping/batch/stop")
        def stop_quick_ping_batch(response: Response, site_id: str, launch_id: str,
                                  request_token: str | None = None, expected_sequence: int | None = None):
            batch = batch_scope(site_id,launch_id,response)
            try:
                with quick_ping_scope_lock:
                    if aggregate_owns_quick_ping():
                        raise HTTPException(409, "Quick Ping is part of the unattended task; stop it from that workspace", headers=_NO_STORE)
                    if request_token is not None:
                        if (not re.fullmatch(r"[0-9a-f]{32}", request_token)
                                or direct_batch_request is None or direct_batch_request[0] != request_token):
                            raise HTTPException(409,"Quick Ping request changed or not yet admitted",headers=_NO_STORE)
                    if expected_sequence is not None:
                        current = batch.snapshot()
                        if current["batch_sequence"] != expected_sequence or current["status"] not in {"running","drain_unconfirmed"}:
                            raise HTTPException(409,"Quick Ping batch changed or not running",headers=_NO_STORE)
                    # The direct request already owns the gate but may still
                    # be before start(). Retain cancellation across its reset.
                    if direct_batch_request is not None:
                        direct_batch_request[1].set()
                    batch.request_stop()
                if batch.snapshot()["drain_unconfirmed"]:
                    batch.shutdown_drained()
            except (OSError, RuntimeError, ValueError):
                raise HTTPException(503,"Quick Ping batch stop unconfirmed",headers=_NO_STORE) from None
            return {**binding,**batch.snapshot()}

        @app.get("/api/v2/integer/quick-ping/batch/history")
        def quick_ping_batch_history(response: Response, site_id: str, launch_id: str, task_id: str, session_id: str):
            batch = batch_scope(site_id,launch_id,response)
            task, session = _optional_id(task_id), _optional_id(session_id)
            evidence = {}
            try:
                failed = batch.read_failed(task, session)
                if failed is None:
                    target, probes, address = batch.read_completed(task, session)
                else:
                    target, address, raw_receipts, _ = failed
                    probes = ()
                    evidence = _quick_ping_failed_history_fields(raw_receipts)
            except PermissionError:
                raise HTTPException(403,"batch item completion not confirmed",headers=_NO_STORE) from None
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503,"batch item History unavailable",headers=_NO_STORE) from None
            return {**binding,**evidence,"task_id":encode_id(task),"session_id":encode_id(session),
                    "target":{"device_id":encode_id(target.device_id),"address_id":encode_id(target.address_id),
                              "role":target.role,"approved_address":address},
                    "has_more":False,"next_cursor":None,
                    "facts":[{"probe_sequence":p.probe_sequence,"received_at":p.received_at,
                              "outcome":p.outcome,"rtt_ms":p.rtt_ms,
                              "raw_receipt_sha256":p.receipt_sha256} for p in probes]}

        @app.get("/api/v2/integer/quick-ping/history")
        def quick_ping_history_read(
            response: Response, site_id: str, launch_id: str, task_id: str, session_id: str,
            prior_launch_id: str | None = None,
            after_probe_sequence: int | None = Query(default=None, ge=0, le=2),
            limit: int | None = Query(default=None, ge=1, le=3),
            received_from: str | None = None, received_before: str | None = None,
        ) -> dict:
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            reader = runtime_quick_ping_history if runtime_admission is not None else quick_ping_history
            enrolled_read = runtime_admission is not None and quick_ping_prior_history is None
            requested_task, requested_session = _optional_id(task_id), _optional_id(session_id)
            live_reader_matches = (reader is not None and (requested_task, requested_session) == (
                reader.approval.start.approved_admission.task_id, reader.approval.start.approved_admission.session_id,
            ))
            if (prior_launch_id is None and not enrolled_read and not live_reader_matches
                    and quick_ping_prior_history is not None
                    and (requested_task, requested_session) != (None, None)):
                # The fixed prior-run Host approval supplies the capture launch.
                # Renderer task/session values only select within that approval.
                prior_launch_id = quick_ping_prior_history.prior_launch_id
            if prior_launch_id is None and reader is None and not enrolled_read:
                raise HTTPException(403, "operator Quick Ping History approval required", headers=_NO_STORE)
            ranged = received_from is not None or received_before is not None
            paged = after_probe_sequence is not None or limit is not None or ranged
            if prior_launch_id is None and not enrolled_read:
                admitted = reader.approval.start.approved_admission
                if (requested_task, requested_session) != (admitted.task_id, admitted.session_id):
                    raise HTTPException(409, "Quick Ping History task scope changed", headers=_NO_STORE)
            elif (quick_ping_prior_history is None and runtime_admission is None) or requested_task is None or requested_session is None:
                raise HTTPException(403, "operator Quick Ping History approval required", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            try:
                received_range = parse_quick_ping_history_range(received_from, received_before)
            except ValueError:
                raise HTTPException(400, "invalid Quick Ping History receive range", headers=_NO_STORE) from None
            page_meta = {}
            evidence_meta = {}
            failed = None
            try:
                if enrolled_read:
                    # Ordinary enrolled history is a cold proof lookup of
                    # exactly the selected persisted task/session/capture
                    # launch, including earlier runs in the current launch.
                    # It does not depend on or issue a live execution owner.
                    if prior_launch_id is not None and (
                            re.fullmatch("[a-f0-9]{32}", prior_launch_id) is None or prior_launch_id == launch_id):
                        raise ValueError("invalid prior Quick Ping capture launch")
                    capture_launch = prior_launch_id or launch_id
                    from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
                    with runtime_admission.hold_site() as (read_site, root, held):
                        failed = read_failed_quick_ping_history(
                            runtime_admission, read_site, root, held, launch=capture_launch,
                            task=requested_task, session=requested_session,
                        )
                        if failed is None:
                            verified, origin = read_enrolled_quick_ping_completion(
                                read_site, root, held, task_id=requested_task, session_id=requested_session,
                                capture_launch_id=capture_launch, include_origin=True,
                            )
                            target, probes, approved_address = verified
                            _require_enrolled_history_target(read_site, target.device_id, target.address_id, target.role)
                            evidence_meta = {"evidence": "ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED"
                                             if origin == "MACHINE_RETURN" else "ENROLLED_TASKS_RAW_FACTS_RECONCILED"}
                        else:
                            target, approved_address, receipts, _ = failed
                            probes = ()
                            if paged:
                                eligible = [receipt for receipt in receipts
                                            if (after_probe_sequence is None or receipt["sequence"] > after_probe_sequence)
                                            and (received_range is None or received_range[0] <=
                                                 datetime.fromisoformat(receipt["received_at"]) < received_range[1])]
                                receipts = eligible[:(3 if limit is None else limit)]
                                has_more = len(eligible) > len(receipts)
                                page_meta = {"has_more": has_more, "next_cursor": receipts[-1]["sequence"] if has_more else None}
                            evidence_meta = _quick_ping_failed_history_fields(receipts)
                elif prior_launch_id is None:
                    probes = reader.read()
                    target = reader.approval.start.scope.approved_request
                    approved_address = reader.approval.start.approved_address
                else:
                    verified = quick_ping_prior_history.read_proof(prior_launch_id, requested_task, requested_session)
                    if type(verified) is not VerifiedQuickPingPriorHistory or encode_id(verified.target.site_id) != binding["site_id"]:
                        raise PermissionError("Quick Ping historical target scope unconfirmed")
                    probes, target = verified.probes, verified.target
                    # The independent prior completion witness retains integer
                    # address identity, not the original literal IP. Never infer
                    # a historical address from current mutable Static.
                    approved_address = None
                if paged and failed is None:
                    probes, cursor = page_verified_quick_ping_history(
                        probes, after=after_probe_sequence, limit=3 if limit is None else limit,
                        received_range=received_range,
                    )
                    page_meta = {"has_more": cursor is not None, "next_cursor": cursor}
            except PermissionError:
                raise HTTPException(403, "operator Quick Ping History approval required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "Quick Ping History unavailable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return {
                **binding, **page_meta, **evidence_meta, "task_id": encode_id(requested_task), "session_id": encode_id(requested_session),
                "source_id": encode_id(target.source_id), "generation_id": encode_id(target.generation_id),
                **({"prior_launch_id": prior_launch_id} if prior_launch_id is not None else {}),
                "target": {"device_id": encode_id(target.device_id), "address_id": encode_id(target.address_id),
                           "role": target.role, "approved_address": approved_address},
                "facts": [
                    {"probe_sequence": p.probe_sequence, "received_at": p.received_at,
                     "outcome": p.outcome, "rtt_ms": p.rtt_ms, "raw_receipt_sha256": p.receipt_sha256}
                    for p in probes
                ],
            }

        @app.get("/api/v2/integer/quick-ping/history/{task_id}/raw")
        def quick_ping_history_raw(
            request: Request, response: Response, task_id: str, site_id: str, launch_id: str,
            session_id: str, probe_sequence: int, receipt_sha256: str, prior_launch_id: str | None = None,
        ) -> Response:
            scope(site_id, response)
            if launch_id != binding["launch_id"]:
                raise HTTPException(409, "persistent V2 launch scope changed", headers=_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "launch_id", "session_id", "probe_sequence", "receipt_sha256", "prior_launch_id",
            }:
                raise HTTPException(400, "invalid Quick Ping Raw query", headers=_NO_STORE)
            try:
                task, session = _optional_id(task_id), _optional_id(session_id)
                if (task is None or session is None or type(probe_sequence) is not int
                        or not 0 <= probe_sequence <= 2
                        or re.fullmatch(r"[a-f0-9]{64}", receipt_sha256) is None):
                    raise ValueError
                if prior_launch_id is not None and (
                    re.fullmatch(r"[a-f0-9]{32}", prior_launch_id) is None or prior_launch_id == launch_id
                ):
                    raise ValueError
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid exact Quick Ping Raw identity", headers=_NO_STORE) from None
            reader = runtime_quick_ping_history if runtime_admission is not None else quick_ping_history
            live_approval_matches = (reader is not None and prior_launch_id is None
                                     and (task, session) == (reader.approval.start.approved_admission.task_id,
                                                              reader.approval.start.approved_admission.session_id))
            try:
                if live_approval_matches and (runtime_admission is None or quick_ping_prior_history is not None):
                    payload = read_approved_quick_ping_raw(reader.approval, probe_sequence, receipt_sha256)
                elif quick_ping_prior_history is not None:
                    if prior_launch_id is not None and prior_launch_id != quick_ping_prior_history.prior_launch_id:
                        raise PermissionError("Quick Ping prior-run approval changed")
                    payload = quick_ping_prior_history.read_raw(task, session, probe_sequence, receipt_sha256)
                elif runtime_admission is not None:
                    capture_launch = prior_launch_id or launch_id
                    with runtime_admission.hold_site() as (read_site, root, held):
                        failed = read_failed_quick_ping_history(
                            runtime_admission, read_site, root, held, launch=capture_launch, task=task, session=session,
                            probe_sequence=probe_sequence, receipt_sha256=receipt_sha256,
                        )
                        if failed is not None:
                            payload = failed[3]
                        elif live_approval_matches:
                            payload = read_approved_quick_ping_raw(reader.approval, probe_sequence, receipt_sha256)
                        elif prior_launch_id is not None:
                            payload = read_interrupted_quick_ping_raw(
                                runtime_admission, read_site, root, launch=prior_launch_id, task=task, session=session,
                                probe_sequence=probe_sequence, receipt_sha256=receipt_sha256,
                            )
                        else:
                            payload = None
                        if payload is None:
                            verified, origin = read_enrolled_quick_ping_completion(
                                read_site, root, held, task_id=task, session_id=session,
                                capture_launch_id=capture_launch, include_raw=True, include_origin=True,
                            )
                            _completed, probes, _address, _rows, _proof, raw_pairs = verified
                            payload = _select_enrolled_quick_ping_raw(
                                probes, raw_pairs, origin=origin, probe_sequence=probe_sequence,
                                receipt_sha256=receipt_sha256,
                            )
                else:
                    raise PermissionError("Quick Ping Raw approval required")
            except PermissionError:
                raise HTTPException(403, "operator Quick Ping Raw approval required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "Quick Ping Raw unavailable or unverifiable", headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return Response(payload, media_type="application/octet-stream", headers={
                **_NO_STORE, "X-NetConsole-Raw-Receipt-SHA256": receipt_sha256,
                "X-NetConsole-Raw-Payload-SHA256": sha256(payload).hexdigest(),
            })

        @app.get("/api/v2/integer/quick-ping/imported-history")
        def imported_quick_ping_history_read(
            response: Response, site_id: str, start_time: datetime, end_time: datetime,
        ) -> dict:
            # Imported V1 summaries have no native three-probe completion proof.
            # Keep this route independent from the native Quick Ping contract.
            scope(site_id, response)
            if start_time.utcoffset() is None or end_time.utcoffset() is None or end_time < start_time:
                raise HTTPException(400, "invalid imported Quick Ping History time range", headers=_NO_STORE)
            enrolled = site
            try:
                from netconsole.application.rail_transit.v2_imported_quick_ping_history import (
                    read_imported_quick_ping_history,
                )
                with enrolled.transaction_guard():
                    with closing(enrolled._open("static")) as static_db:
                        current_addresses = {
                            row[0]: (row[1], row[2], row[3])
                            for row in static_db.execute(
                                "SELECT address_id,device_id,role,address FROM management_addresses"
                            )
                        }
                    with closing(enrolled._open("history")) as history_db:
                        result = read_imported_quick_ping_history(
                            history_db, site_id=enrolled.site_id, start_time=start_time.isoformat(),
                            end_time=end_time.isoformat(), current_addresses=current_addresses,
                        )
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "imported Quick Ping History unavailable", headers=_NO_STORE) from None
            if not enrolled.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return {**binding, **result}

        @app.get("/api/v2/integer/static-snapshot")
        def static_snapshot(response: Response, site_id: str) -> Response:
            scope(site_id, response)
            payload = _read_catalog(app.state.capture_static_snapshot)
            return Response(payload, media_type="application/json", headers=_NO_STORE)

        @app.post("/api/v2/integer/catalog/devices")
        def create_device(response: Response, site_id: str, payload: object = Body(...)) -> dict:
            writer = write_scope(site_id, response, metadata=True)
            if type(payload) is not dict or set(payload) != {
                "name", "kind", "org_id", "primary_address", "backup_address",
            }:
                raise HTTPException(422, "device payload must contain the native V2 fields", headers=_NO_STORE)
            try:
                values = _device_write_values(payload)
                device_id = mutate(writer, lambda site, **options: site.create_managed_device(**values, **options)
                                   if writer is runtime_metadata else site.save_device(**values),
                                   device_organization_periods=writer is runtime_metadata)
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(409, "persistent V2 Catalog write could not be committed", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "device_id": encode_id(device_id)}

        if runtime_metadata is not None:
            from netconsole.backend.v2_product_local_source import hold_profile
            from netconsole.backend.v2_product_runtime_resident_plan import _read_pinned_resident_plan_intent
            from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement

            def require_resident_devices_unselected(resident, device_ids, message):
                if resident is not None and any(
                    target["device_id"] in device_ids or target.get("ac_id") in device_ids
                    for source in ("quick_ping", "heartbeat", "mr_mesh_link", AC_PLAN_FIELD, SWITCH_PLAN_FIELD,
                                   OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD, MR_RADIO_PLAN_FIELD)
                    for target in resident.plan.get(source, ())
                ):
                    raise DeviceEditConflict(message)

            @contextmanager
            def hold_unattended_device_maintenance(device_ids, *, resident_message, cycle_message, retiring=False):
                if not aggregate_start_lock.acquire(blocking=False):
                    raise DeviceEditConflict("unattended plan admission is in progress")
                try:
                    if runtime_admission is not None and resident_cycle_launch_id is not None:
                        require_resident_devices_unselected(
                            runtime_admission.read_resident_plan_intent(), device_ids, resident_message,
                        )
                    with live_targets_lock:
                        if ((unattended_cycles.reserved or aggregate_switch_cycle is not None)
                                and (not device_ids.isdisjoint(live_plan_device_ids) if retiring
                                     else any(device in device_ids for _, device, _ in live_targets))):
                            raise DeviceEditConflict(cycle_message)
                    yield
                finally:
                    aggregate_start_lock.release()

            def retire_runtime_devices(device_ids, operation):
                message = "stop and drain the unattended plan before retiring its devices"

                def retire(current):
                    # Check again under the exclusive Static writer guard. A durable
                    # intent can outlive the in-memory Owner and its target snapshot.
                    require_resident_devices_unselected(
                        _read_pinned_resident_plan_intent(runtime_metadata), device_ids, message,
                    )
                    return operation(current)

                try:
                    with hold_unattended_device_maintenance(
                        device_ids, resident_message=message, cycle_message=message, retiring=True,
                    ):
                        return mutate(runtime_metadata, retire)
                except (OSError, RuntimeError, TypeError, sqlite3.DatabaseError) as exc:
                    raise HTTPException(409, "unattended device retirement authority could not be verified",
                                        headers=_NO_STORE) from exc

            @app.post("/api/v2/integer/catalog/devices/{device_id}/replace")
            def replace_device(request: Request, response: Response, site_id: str, requested_launch_id: str,
                               device_id: str, payload: object = Body(...)) -> dict:
                writer = write_scope(site_id, response, metadata=True)
                if (requested_launch_id != launch_id or
                        sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]):
                    raise HTTPException(409, "device replacement requires the exact active scope", headers=_NO_STORE)
                expected_fields = {
                    "name", "kind", "org_id", "primary_address", "backup_address", "expected_primary_address_id",
                }
                if (type(payload) is not dict or set(payload) not in
                        (expected_fields, expected_fields | {"expected_backup_address_id"})):
                    raise HTTPException(422, "exact replacement device and management identity required", headers=_NO_STORE)
                try:
                    original_id = require_id(_optional_id(device_id))
                    primary = payload["expected_primary_address_id"]
                    backup = payload.get("expected_backup_address_id")
                    primary_id = None if primary is None else decode_id(primary)
                    backup_id = None if backup is None else decode_id(backup)
                    values = _device_write_values(payload)
                    replacement_id = mutate(writer, lambda site, **options: register_device_replacement(
                        site, original_id, expected_primary_address_id=primary_id,
                        expected_backup_address_id=backup_id, **values, **options,
                    ), device_replacement=True, device_organization_periods=True)
                except DeviceEditConflict as exc:
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from exc
                except ValueError as exc:
                    raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
                return {**binding, "old_device_id": encode_id(original_id), "device_id": encode_id(replacement_id)}

            @contextmanager
            def hold_management_address_mutation(device, addresses, resident_message):
                if runtime_terminal is not None and runtime_terminal.has_live_device(device):
                    raise DeviceEditConflict("drain terminal and SFTP sessions for this device before changing its address")
                require_resident_devices_unselected(
                    _read_pinned_resident_plan_intent(runtime_metadata), {device}, resident_message,
                )
                with hold_profile(runtime_metadata) as (_, __, local, file_id):
                    if file_id != runtime_metadata._local_profile_id:
                        raise DeviceEditConflict("local collector source provenance changed; refresh before retrying")
                    if local is not None and local.device_id == device and local.address_id in addresses:
                        raise DeviceEditConflict("the current address is the enrolled local collector source endpoint")
                    yield

            def change_management_address(request: Request, response: Response, site_id: str,
                                          requested_launch_id: str, device_id: str, payload: object, *, role: str) -> dict:
                from netconsole.repositories.v2_persistent_management_address import (
                    change_management_address as write_management_address, read_current_management_address_successor,
                )

                writer = write_scope(site_id, response, metadata=True)
                if (requested_launch_id != launch_id or
                        sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]):
                    raise HTTPException(409, "management address change requires the exact active scope", headers=_NO_STORE)
                address_field = f"{role.lower()}_address"
                old_id_field = f"expected_{address_field}_id"
                old_address_field = f"expected_{address_field}"
                new_address_field = f"replacement_{address_field}"
                if (type(payload) is not dict or set(payload) != {old_id_field, old_address_field, new_address_field}
                        or any(type(value) is not str for value in payload.values())):
                    raise HTTPException(422, f"exact old and new {role.lower()} management addresses required", headers=_NO_STORE)
                try:
                    selected_device = require_id(_optional_id(device_id))
                    old_id = require_id(_optional_id(payload[old_id_field]))
                except ValueError as exc:
                    raise HTTPException(400, "invalid management address identity", headers=_NO_STORE) from exc
                addresses = {
                    "role": role, "expected_address_id": old_id, "expected_address": payload[old_address_field],
                    "replacement_address": payload[new_address_field],
                }

                device_ids = {selected_device}
                resident_message = "stop and drain the resident plan for this device before changing its address"

                def change(current, **options):
                    with hold_management_address_mutation(selected_device, {old_id}, resident_message):
                        return write_management_address(current, selected_device, **addresses, **options)

                try:
                    # Confirm a repeated request from the approved snapshot without creating another generation.
                    with runtime_metadata.hold_site() as (current, _, __):
                        successor = read_current_management_address_successor(current, selected_device, **addresses)
                    if successor is None:
                        with hold_unattended_device_maintenance(
                            device_ids, resident_message=resident_message,
                            cycle_message="drain the unattended plan for this device before changing its address",
                        ):
                            successor = mutate(writer, change, management_address_periods=True)
                            with runtime_metadata.hold_site() as (current, _, __):
                                readback = read_current_management_address_successor(current, selected_device, **addresses)
                            if readback != successor:
                                raise DeviceEditConflict("management address successor readback differs; refresh before retrying")
                except DeviceEditConflict as exc:
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from exc
                except (OSError, sqlite3.DatabaseError) as exc:
                    raise HTTPException(409, "management address authority or drain could not be verified", headers=_NO_STORE) from exc
                except ValueError as exc:
                    raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
                return {**binding, "device_id": encode_id(selected_device), "old_address_id": encode_id(old_id),
                        "address_id": encode_id(successor), address_field: addresses["replacement_address"]}

            @app.post("/api/v2/integer/catalog/devices/{device_id}/change-primary-address")
            def change_primary_address(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                       device_id: str, payload: object = Body(...)) -> dict:
                return change_management_address(request, response, site_id, requested_launch_id, device_id, payload, role="PRIMARY")

            @app.post("/api/v2/integer/catalog/devices/{device_id}/change-backup-address")
            def change_backup_address(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                      device_id: str, payload: object = Body(...)) -> dict:
                return change_management_address(request, response, site_id, requested_launch_id, device_id, payload, role="BACKUP")

            def address_role_scope(request, response, site_id, requested_launch_id, device_id):
                scope(site_id, response)
                if (requested_launch_id != launch_id or
                        sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]):
                    raise HTTPException(409, "management address role swap requires the exact active scope", headers=_NO_STORE)
                try:
                    return require_id(_optional_id(device_id))
                except ValueError as exc:
                    raise HTTPException(400, "invalid management address device identity", headers=_NO_STORE) from exc

            def address_role_response(device, state):
                return {**binding, "device_id": encode_id(device),
                        "role_revision": None if state.revision is None else str(state.revision),
                        "primary_address_id": encode_id(state.primary[0]), "primary_address": state.primary[1],
                        "backup_address_id": encode_id(state.backup[0]), "backup_address": state.backup[1]}

            @app.get("/api/v2/integer/catalog/devices/{device_id}/management-address-roles")
            def read_address_roles(request: Request, response: Response, site_id: str,
                                   requested_launch_id: str, device_id: str) -> dict:
                from netconsole.repositories.v2_persistent_management_address import read_management_address_roles

                device = address_role_scope(request, response, site_id, requested_launch_id, device_id)
                try:
                    with runtime_metadata.hold_site() as (current, _, __):
                        state = read_management_address_roles(current, device)
                except DeviceEditConflict as exc:
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from exc
                except (OSError, sqlite3.DatabaseError, ValueError) as exc:
                    raise HTTPException(409, "management address roles could not be verified", headers=_NO_STORE) from exc
                return address_role_response(device, state)

            @app.post("/api/v2/integer/catalog/devices/{device_id}/swap-management-address-roles")
            def swap_address_roles(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                   device_id: str, payload: object = Body(...)) -> dict:
                from netconsole.repositories.v2_persistent_management_address import (
                    ManagementAddressRoles, read_management_address_roles, swap_management_address_roles,
                )

                writer = write_scope(site_id, response, metadata=True)
                device = address_role_scope(request, response, site_id, requested_launch_id, device_id)
                fields = {"expected_primary_address_id", "expected_primary_address",
                          "expected_backup_address_id", "expected_backup_address"}
                if (type(payload) is not dict or set(payload) != fields | {"expected_role_revision"}
                        or any(type(payload[key]) is not str for key in fields)
                        or payload["expected_role_revision"] is not None and type(payload["expected_role_revision"]) is not str):
                    raise HTTPException(422, "exact management address pair and role revision required", headers=_NO_STORE)
                try:
                    revision = payload["expected_role_revision"]
                    expected = ManagementAddressRoles(
                        None if revision is None else require_id(_optional_id(revision)),
                        (require_id(_optional_id(payload["expected_primary_address_id"])), payload["expected_primary_address"]),
                        (require_id(_optional_id(payload["expected_backup_address_id"])), payload["expected_backup_address"]),
                    )
                    resident_message = "stop and drain the resident plan for this device before swapping its address roles"

                    def swap(current, **options):
                        with hold_management_address_mutation(device, {expected.primary[0], expected.backup[0]}, resident_message):
                            return swap_management_address_roles(current, device, expected=expected, **options)

                    with runtime_metadata.hold_site() as (current, _, __):
                        state = read_management_address_roles(current, device, retry_of=expected)
                    if state is None:
                        with hold_unattended_device_maintenance(
                            {device}, resident_message=resident_message,
                            cycle_message="drain the unattended plan for this device before swapping its address roles",
                        ):
                            state = mutate(writer, swap, management_address_role_swaps=True)
                            with runtime_metadata.hold_site() as (current, _, __):
                                if read_management_address_roles(current, device, retry_of=expected) != state:
                                    raise DeviceEditConflict("management address role swap readback differs; refresh before retrying")
                except DeviceEditConflict as exc:
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from exc
                except (OSError, sqlite3.DatabaseError) as exc:
                    raise HTTPException(409, "management address roles or drain could not be verified", headers=_NO_STORE) from exc
                except ValueError as exc:
                    raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
                return address_role_response(device, state)

        @app.post("/api/v2/integer/catalog/devices/batch-organization")
        @app.post("/api/v2/integer/catalog/devices/batch-retire")
        def batch_devices(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary native device batch writer unavailable",headers=_NO_STORE)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
                raise HTTPException(409,"device batch scope changed",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_device_batch import (parse_device_move,move_device_organizations,readback_device_organizations,
                parse_device_retirement,retire_device_selection,readback_retired_devices,BatchScopeChanged)
            try:
                if request.url.path.endswith("/batch-retire"):
                    targets=parse_device_retirement(payload)
                    retire_runtime_devices({target[0] for target in targets}, lambda current: retire_device_selection(current, targets))
                    with runtime_metadata.hold_site() as (current,_,__):receipt=readback_retired_devices(current,targets)
                else:
                    targets,destination=parse_device_move(payload)
                    changed = mutate(writer, lambda current, **options: move_device_organizations(
                        current, targets, destination, **options), device_organization_periods=True)
                    with runtime_metadata.hold_site() as (current,_,__):receipt=readback_device_organizations(current,targets,destination,changed)
            except VehicleMrRetirementConflict as exc:
                raise vehicle_mr_retirement_conflict(exc) from None
            except (BatchScopeChanged, DeviceEditConflict) as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**receipt}

        @app.post("/api/v2/integer/catalog/devices/batch-create/workbook")
        async def read_device_import_workbook(request: Request, response: Response, site_id: str,
                                              requested_launch_id: str, filename: str, sheet_name: str | None = None):
            from netconsole.services.v2_device_import_workbook import MAX_WORKBOOK_BYTES, read_device_workbook
            from netconsole.services.v2_device_csv_import import read_device_csv

            writer = write_scope(site_id, response, metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403, "ordinary native device import unavailable", headers=_NO_STORE)
            expected_keys = ["filename", "requested_launch_id", "site_id"]
            if sheet_name is not None:
                expected_keys.insert(2, "sheet_name")
            if requested_launch_id != launch_id or sorted(key for key, _ in request.query_params.multi_items()) != expected_keys:
                raise HTTPException(409, "device import scope changed", headers=_NO_STORE)
            suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            content_type = request.headers.get("content-type")
            if (suffix == "xlsx" and content_type != "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet") or (
                suffix == "csv" and content_type not in {"text/csv", "application/vnd.ms-excel"}
            ) or suffix not in {"xlsx", "csv"}:
                raise HTTPException(415, "请选择受支持的 .xlsx 或 .csv 文件", headers=_NO_STORE)
            if request.headers.get("content-encoding", "identity").lower() != "identity":
                raise HTTPException(415, "不支持压缩的上传请求", headers=_NO_STORE)
            raw_length = request.headers.get("content-length")
            if raw_length is not None:
                if not raw_length.isascii() or not raw_length.isdecimal():
                    raise HTTPException(400, "请求长度无效", headers=_NO_STORE)
                if int(raw_length) > MAX_WORKBOOK_BYTES:
                    raise HTTPException(413, "工作簿超过 1 MiB", headers=_NO_STORE)
            content = bytearray()
            async for chunk in request.stream():
                if len(content) + len(chunk) > MAX_WORKBOOK_BYTES:
                    raise HTTPException(413, "工作簿超过 1 MiB", headers=_NO_STORE)
                content.extend(chunk)
            try:
                if suffix == "csv":
                    if sheet_name is not None:
                        raise ValueError("CSV 不支持工作表选择")
                    sheets, table, source_columns = await run_in_threadpool(read_device_csv, filename, bytes(content))
                else:
                    sheets, table, source_columns = await run_in_threadpool(read_device_workbook, filename, bytes(content), sheet_name)
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from None
            return {**binding, "sheets": sheets, "sheet_name": None if table is None else sheet_name or sheets[0],
                    "text": table, "source_columns": source_columns}

        @app.post("/api/v2/integer/catalog/devices/batch-create/preview")
        @app.post("/api/v2/integer/catalog/devices/batch-create")
        def device_batch_create(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary native device import unavailable",headers=_NO_STORE)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
                raise HTTPException(409,"device import scope changed",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_device_import import (parse_import_scope,preview_device_import,create_device_import,
                readback_device_import,DeviceImportRejected,BatchScopeChanged)
            preview=request.url.path.endswith("/preview")
            try:
                text,destination,digest,match_strategy,write_mode=parse_import_scope(payload,commit=not preview)
                if preview:
                    with runtime_metadata.hold_site() as (current,_,__):result=preview_device_import(current,text,destination,match_strategy,write_mode)
                else:
                    rows = mutate(writer, lambda current, **options: create_device_import(
                        current, text, destination, digest, match_strategy, write_mode, **options),
                        device_organization_periods=True)
                    with runtime_metadata.hold_site() as (current,_,__):result={"rows":readback_device_import(current,destination,rows)}
            except DeviceImportRejected as exc:
                raise HTTPException(409,detail={"code":"DEVICE_IMPORT_REJECTED","message":"设备导入未写入，请重新预览","details":{"errors":exc.errors}},headers=_NO_STORE) from None
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**result}

        @app.post("/api/v2/integer/catalog/devices/{device_id}/ports")
        def add_device_registered_port(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,payload:object=Body(...)):
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary native port registration unavailable",headers=_NO_STORE)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
                raise HTTPException(409,"native port scope changed",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"device_name","device_kind","expected_org_id","port_name"} or any(type(payload[k]) is not str for k in ("device_name","device_kind","port_name")):
                raise HTTPException(422,"explicit registered device and port name required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_device_port_metadata import add_registered_port,readback_registered_port
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                identity=_id(device_id);org=_id(payload["expected_org_id"],True)
                port_id=mutate(writer,lambda current:add_registered_port(current,identity,payload["device_name"],payload["device_kind"],org,payload["port_name"]))
                with runtime_metadata.hold_site() as (current,_,__):result=readback_registered_port(current,identity,port_id,payload["port_name"])
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**result}

        @app.post("/api/v2/integer/catalog/devices/{device_id}/ports/batch")
        def add_device_registered_ports(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,payload:object=Body(...)):
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary native port registration unavailable",headers=_NO_STORE)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
                raise HTTPException(409,"native port scope changed",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"device_name","device_kind","expected_org_id","port_names"} or any(type(payload[k]) is not str for k in ("device_name","device_kind")):
                raise HTTPException(422,"explicit registered device and port names required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_device_port_metadata import add_registered_ports,readback_registered_ports
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                identity=_id(device_id);org=_id(payload["expected_org_id"],True)
                rows=mutate(writer,lambda current:add_registered_ports(current,identity,payload["device_name"],payload["device_kind"],org,payload["port_names"]))
                with runtime_metadata.hold_site() as (current,_,__):result=readback_registered_ports(current,identity,rows)
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**result}

        @app.get("/api/v2/integer/catalog/devices/{device_id}/fit-ap-mac-period")
        @app.post("/api/v2/integer/catalog/devices/{device_id}/fit-ap-mac-period")
        @app.put("/api/v2/integer/catalog/devices/{device_id}/fit-ap-mac-period")
        def fit_ap_mac_period(request: Request, response: Response, device_id: str, site_id: str,
                              requested_launch_id: str, ac_id: str, assignment_period: str,
                              payload: object = Body(None)) -> dict:
            from netconsole.repositories.v2_persistent_device_batch import _id
            from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
                FitApMacPeriodConflict, add_fit_ap_mac_period, close_fit_ap_mac_period, read_current_fit_ap_mac_period,
            )

            catalog = scope(site_id, response)
            if (requested_launch_id != launch_id
                    or sorted(key for key, _ in request.query_params.multi_items())
                    != ["ac_id", "assignment_period", "requested_launch_id", "site_id"]):
                raise HTTPException(409, "FIT-AP MAC period scope changed", headers=_NO_STORE)
            try:
                ap_id, controller_id = _id(device_id), _id(ac_id)
                period = 0 if assignment_period == "0" else _id(assignment_period)
                if request.method == "GET":
                    if runtime_admission is None:
                        row = read_current_fit_ap_mac_period(catalog.site, ap_id, controller_id, period)
                    else:
                        with runtime_admission.hold_site() as (site, _, __):
                            row = read_current_fit_ap_mac_period(site, ap_id, controller_id, period)
                else:
                    writer = write_scope(site_id, response, metadata=True)
                    if writer is not runtime_metadata:
                        raise HTTPException(403, "native FIT-AP MAC evidence registration unavailable", headers=_NO_STORE)
                    registering = request.method == "POST"
                    fields = {"mac", "vendor", "evidence_reference"} if registering else {"period_id", "evidence_reference"}
                    if type(payload) is not dict or set(payload) != fields or any(type(payload[key]) is not str for key in fields):
                        raise HTTPException(422, "explicit FIT-AP physical MAC evidence required", headers=_NO_STORE)
                    if registering:
                        row = mutate(writer, lambda current, **options: add_fit_ap_mac_period(
                            current, ap_id, controller_id, assignment_period=period, vendor=payload["vendor"],
                            mac=payload["mac"], effective_from_ns=None, effective_until_ns=None,
                            evidence_reference=payload["evidence_reference"], **options,
                        ), fit_ap_mac_periods=True)
                    else:
                        selected_period = _id(payload["period_id"])
                        row = mutate(writer, lambda current, before_commit, **_: close_fit_ap_mac_period(
                            current, selected_period, fit_ap_id=ap_id, ac_id=controller_id,
                            assignment_period=period, evidence_reference=payload["evidence_reference"], before_commit=before_commit,
                        ), fit_ap_mac_periods=True)
            except FitApMacPeriodConflict as exc:
                raise HTTPException(409, str(exc), headers=_NO_STORE) from None
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(503, "FIT-AP MAC evidence unavailable", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from None
            return {
                **binding, "fit_ap_id": encode_id(ap_id), "ac_id": encode_id(controller_id), "assignment_period": str(period),
                "period": None if row is None else {
                    "period_id": encode_id(row.period_id), "vendor": row.vendor, "mac": row.mac,
                    "effective_from_ns": str(row.effective_from_ns),
                    "effective_until_ns": None if row.effective_until_ns is None else str(row.effective_until_ns),
                    "evidence_reference": row.evidence_reference, "close_evidence_reference": row.close_evidence_reference,
                },
            }

        @app.post("/api/v2/integer/catalog/devices/{device_id}/fit-ap-controller")
        @app.put("/api/v2/integer/catalog/devices/{device_id}/fit-ap-controller")
        def write_fit_ap_controller(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,payload:object=Body(...)):
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary native engineering assignment unavailable",headers=_NO_STORE)
            if requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
                raise HTTPException(409,"engineering assignment scope changed",headers=_NO_STORE)
            replacing = request.method == "PUT"
            keys = {"ap_name","ap_org_id","ac_id","ac_name","ac_org_id","ac_primary_address","ac_backup_address"}
            strings = {"ap_name", "ac_name", "ac_id"}
            if replacing:
                keys.update(("expected_ac_id", "expected_assignment_period"))
                strings.update(("expected_ac_id", "expected_assignment_period"))
            if type(payload) is not dict or set(payload) != keys or any(type(payload[k]) is not str for k in strings):
                raise HTTPException(422,"explicit registered AP and AC required",headers=_NO_STORE)
            from netconsole.repositories.v2_persistent_fit_ap_assignment import (
                register_fit_ap_controller, replace_fit_ap_controller, readback_fit_ap_controller,
            )
            from netconsole.repositories.v2_persistent_device_batch import _id,BatchScopeChanged
            try:
                ap_id=_id(device_id);ac_id=_id(payload["ac_id"]);ap_org=_id(payload["ap_org_id"],True);ac_org=_id(payload["ac_org_id"],True)
                if any(value is not None and (type(value) is not str or not 1<=len(value)<=45) for value in (payload["ac_primary_address"],payload["ac_backup_address"])):
                    raise ValueError("exact selected AC address snapshot required")
                args = (ap_id, payload["ap_name"], ap_org, ac_id, payload["ac_name"], ac_org,
                        payload["ac_primary_address"], payload["ac_backup_address"])
                committed_period = 0
                if replacing:
                    expected_ac_id = _id(payload["expected_ac_id"])
                    period = payload["expected_assignment_period"]
                    expected_assignment_period = 0 if period == "0" else _id(period)
                    pending_optical = runtime_optical.hold_fit_ap_reassignment() if runtime_optical is not None else nullcontext()
                    with pending_optical:
                        mutate(writer, lambda current, **options: replace_fit_ap_controller(
                            current, *args, expected_ac_id=expected_ac_id,
                            expected_assignment_period=expected_assignment_period, **options,
                        ), fit_ap_controller_history=True)
                    committed_period = expected_assignment_period + 1
                else:
                    mutate(writer, lambda current, **options: register_fit_ap_controller(current, *args, **options),
                           fit_ap_controller_history=True)
                with runtime_metadata.hold_site() as (current, _, __):
                    result = readback_fit_ap_controller(current, ap_id, ac_id, committed_period)
            except BatchScopeChanged as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except OSError as exc:
                raise HTTPException(409, "FIT-AP controller operation unavailable or readback unconfirmed", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from None
            return {**binding,**result}

        @app.put("/api/v2/integer/catalog/devices/{device_id}")
        def update_device(response: Response, site_id: str, device_id: str, payload: object = Body(...)) -> dict:
            writer = write_scope(site_id, response, metadata=True)
            metadata_baseline = {"expected_name", "expected_kind", "expected_org_id"}
            address_baseline = {"expected_primary_address", "expected_backup_address"}
            if type(payload) is not dict or set(payload) not in (
                {"name", "kind", "org_id"},
                {"name", "kind", "org_id", "primary_address", "backup_address"},
                {"name", "kind", "org_id", *metadata_baseline},
                {"name", "kind", "org_id", *metadata_baseline, "primary_address", "backup_address", *address_baseline},
            ):
                raise HTTPException(422, "device edits require native V2 metadata and optional address pair", headers=_NO_STORE)
            correcting_address = "primary_address" in payload
            if correcting_address and writer is not runtime_metadata and not address_correction_scope:
                raise HTTPException(403, "management address correction requires a catalog-only owner with no approved collection or history read", headers=_NO_STORE)
            try:
                from netconsole.repositories.v2_integer_foundation import DeviceEditConflict
                identity = _optional_id(device_id)
                if identity is None:
                    raise ValueError("persistent V2 device identity required")
                values = _device_write_values({
                    **payload, "primary_address": payload.get("primary_address"),
                    "backup_address": payload.get("backup_address"),
                })
                if not correcting_address:
                    values.pop("primary_address")
                    values.pop("backup_address")
                expected_metadata = None
                expected_addresses = None
                if metadata_baseline.issubset(payload):
                    expected_org = _wire_optional_id(payload["expected_org_id"], allow_none=True)
                    if payload["expected_org_id"] is not None and expected_org is None:
                        raise ValueError("invalid expected device organization")
                    if any(type(payload[key]) is not str for key in ("expected_name", "expected_kind")):
                        raise ValueError("exact device metadata snapshot required")
                    expected_metadata = (payload["expected_name"], payload["expected_kind"], expected_org)
                    if correcting_address:
                        if not address_baseline.issubset(payload) or any(
                            payload[key] is not None and type(payload[key]) is not str
                            for key in ("expected_primary_address", "expected_backup_address")
                        ):
                            raise ValueError("exact management address snapshot required")
                        expected_addresses = (payload["expected_primary_address"], payload["expected_backup_address"])
                def edit_device(site, **options):
                    if writer is runtime_metadata:
                        if correcting_address:
                            return site.add_managed_device_address(
                                identity, **values, expected_metadata=expected_metadata, **options)
                        current = IntegerCatalog(site).get_device(identity, limit=1)
                        if current is None or current.device.kind != values["kind"] or current.device.retired:
                            raise ValueError("ordinary metadata edits cannot change device type or retired identity")
                    return site.save_device(**values, device_id=identity, expected_metadata=expected_metadata,
                                            expected_addresses=expected_addresses, **options)

                saved_id = mutate(writer, edit_device, device_organization_periods=writer is runtime_metadata)
            except DeviceEditConflict as exc:
                raise HTTPException(409, str(exc), headers=_NO_STORE) from None
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(409, "persistent V2 Catalog write could not be committed", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "device_id": encode_id(saved_id)}

        @app.put("/api/v2/integer/catalog/devices/{device_id}/archive-metadata")
        def update_device_archive_metadata(request: Request,response: Response,site_id: str,requested_launch_id: str,
                                           device_id: str,payload: object=Body(...)) -> dict:
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"ordinary archive metadata writer unavailable",headers=_NO_STORE)
            if requested_launch_id != binding["launch_id"] or sorted(key for key,_ in request.query_params.multi_items()) != ["requested_launch_id","site_id"]:
                raise HTTPException(409,"device archive scope changed",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"vendor","model","serial","expected_updated_at_ns"}:
                raise HTTPException(422,"exact user-confirmed device metadata required",headers=_NO_STORE)
            identity=_optional_id(device_id)
            try:
                revision=payload["expected_updated_at_ns"]
                if revision is not None and type(revision) is not str:
                    raise ValueError("exact archive version required")
                expected=_optional_id(revision)
                values=validate_device_metadata_values(payload["vendor"],payload["model"],payload["serial"])
                with runtime_metadata.hold_site() as (site,_,__):
                    prior=read_device_metadata(site,identity)
                if (None if prior is None else prior.updated_at_ns)!=expected:
                    raise DeviceMetadataConflict("archive metadata changed")
                if prior is None and all(v is None for v in values):
                    raise ValueError("no confirmed device metadata to save")
                value=mutate(writer,lambda site:write_device_metadata(site,identity,vendor=payload["vendor"],
                    model=payload["model"],serial=payload["serial"],expected_updated_at_ns=expected),device_metadata=True)
            except DeviceMetadataConflict:
                raise HTTPException(409,"device archive changed; refresh before editing",headers=_NO_STORE) from None
            except LookupError:
                raise HTTPException(404,"device archive not registered",headers=_NO_STORE) from None
            except PermissionError:
                raise HTTPException(403,"retired device archive cannot be edited",headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from exc
            return {**binding,"device_id":encode_id(identity),"metadata":{
                "vendor":value.vendor,"model":value.model,"serial":value.serial,"source":value.source,"updated_at_ns":str(value.updated_at_ns)}}

        @app.post("/api/v2/integer/catalog/device-engineering-attributes/batch")
        def update_device_engineering_batch(request: Request,response: Response,site_id: str,requested_launch_id: str,
                                            payload: object=Body(...)) -> dict:
            writer=write_scope(site_id,response,metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403,"device engineering attributes require ordinary native runtime writer",headers=_NO_STORE)
            if requested_launch_id != binding["launch_id"] or sorted(key for key,_ in request.query_params.multi_items()) != ["requested_launch_id","site_id"]:
                raise HTTPException(409,"device engineering scope changed",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"items"} or type(payload["items"]) is not list or not 1 <= len(payload["items"]) <= 500:
                raise HTTPException(422,"device engineering batch requires 1 to 500 items",headers=_NO_STORE)
            identities=[]
            for item in payload["items"]:
                if type(item) is not dict or set(item)!={"device_id","expected_updated_at_ns","fields"}:
                    raise HTTPException(422,"device engineering item shape is invalid",headers=_NO_STORE)
                identity=_optional_id(item["device_id"])
                revision=item["expected_updated_at_ns"]
                if revision is not None and type(revision) is not str:
                    raise HTTPException(422,"device engineering revision must be a decimal string or null",headers=_NO_STORE)
                identities.append(identity)
            if len(set(identities)) != len(identities):
                raise HTTPException(422,"device engineering batch contains duplicate device IDs",headers=_NO_STORE)
            results=[]
            for identity,item in zip(identities,payload["items"],strict=True):
                try:
                    fields=validate_device_engineering_fields(item["fields"])
                    revision=_optional_id(item["expected_updated_at_ns"])
                    value=mutate(writer,lambda selected:write_device_engineering(selected,identity,fields=fields,
                        expected_updated_at_ns=revision),device_engineering=True)
                    results.append({"device_id":encode_id(identity),"status":"SAVED" if value.updated_at_ns != revision else "UNCHANGED",
                        "engineering_attributes":{"project_phase":value.project_phase,"debugging_status":value.debugging_status,
                            "work_scope_status":value.work_scope_status,
                            "work_scope_reason":value.work_scope_reason,
                            "updated_at_ns":None if value.updated_at_ns is None else str(value.updated_at_ns)}})
                except DeviceEngineeringConflict:
                    results.append({"device_id":encode_id(identity),"status":"CONFLICT"})
                except LookupError:
                    results.append({"device_id":encode_id(identity),"status":"NOT_FOUND"})
                except PermissionError:
                    results.append({"device_id":encode_id(identity),"status":"FORBIDDEN"})
                except (ValueError,TypeError):
                    results.append({"device_id":encode_id(identity),"status":"INVALID"})
            return {**binding,"items":results}

        @app.delete("/api/v2/integer/catalog/devices/{device_id}")
        def retire_device(response: Response, site_id: str, device_id: str) -> dict:
            writer = write_scope(site_id, response, metadata=True)
            try:
                identity = _optional_id(device_id)
                retired = False
                if identity is not None:
                    if writer is runtime_metadata:
                        retired = retire_runtime_devices({identity}, lambda current: current.retire_managed_device(identity))
                    else:
                        retired = mutate(writer, lambda current: current.retire_device(
                            identity, require_ended_vehicle_assignments=True,
                        ))
                if not retired:
                    raise HTTPException(404, "persistent V2 device not found or already retired", headers=_NO_STORE)
            except HTTPException:
                raise
            except VehicleMrRetirementConflict as exc:
                raise vehicle_mr_retirement_conflict(exc) from None
            except DeviceEditConflict as exc:
                raise HTTPException(409, str(exc), headers=_NO_STORE) from exc
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(409, "persistent V2 Catalog write could not be committed", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "device_id": encode_id(identity), "retired": True}

        @app.post("/api/v2/integer/catalog/site-storage/health")
        def check_site_storage_health(request: Request,response: Response,site_id: str,requested_launch_id: str,
                                      payload: object=Body(...)) -> dict:
            scope(site_id,response)
            if (runtime_admission is None or requested_launch_id!=launch_id
                    or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]):
                raise HTTPException(409,"database health requires exact active native scope",headers=_NO_STORE)
            if type(payload) is not dict or payload!={"confirmed":True} or payload["confirmed"] is not True:
                raise HTTPException(422,"explicit read-only database check required",headers=_NO_STORE)
            from netconsole.backend.v2_product_site_health import check_stopped_database_health
            def idle():
                budget=collection_scheduler.budget_snapshot() if collection_scheduler is not None else {}
                return (not any(budget.get(key,0) for key in ("dispatched_slots","pending_tickets","parked_native_slots"))
                        and not unattended_cycles.reserved and site.active())
            try:
                report=check_stopped_database_health(runtime_admission,idle)
            except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError) as exc:
                raise HTTPException(409,"database health scope not confirmed; stop and drain collection first",headers=_NO_STORE) from exc
            return {**binding,"scope":"SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY",**report}

        @app.put("/api/v2/integer/catalog/site-profile/rename")
        def rename_product_site_profile(request: Request,response: Response,site_id: str,requested_launch_id: str,
                                        payload: object=Body(...)) -> dict:
            owner=write_scope(site_id,response,metadata=True)
            if (owner is not runtime_metadata or runtime_metadata is None or requested_launch_id!=launch_id
                    or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]):
                raise HTTPException(409,"ordinary site rename requires exact active scope",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"display_name","expected_name","confirmed"} or payload["confirmed"] is not True:
                raise HTTPException(422,"exact selected site label confirmation required",headers=_NO_STORE)
            from netconsole.backend.v2_product_site_create import rename_product_site
            try:
                saved=mutate(owner,lambda site:rename_product_site(owner,site,name=payload["display_name"],expected_name=payload["expected_name"]))
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from exc
            publish_label=getattr(app.state,"publish_site_label",None)
            if callable(publish_label):
                try:
                    publish_label(saved)
                except (OSError,RuntimeError):
                    pass  # Already committed, UI can reread current label.
            return {**binding,"display_name":saved}

        @app.post("/api/v2/integer/catalog/sites")
        def create_product_site(response: Response, site_id: str, requested_launch_id: str,
                                payload: object = Body(...)) -> dict:
            current = write_scope(site_id,response,metadata=True)
            if (current is not runtime_metadata or runtime_metadata is None
                or requested_launch_id != launch_id or current.static_receipt.primary_site_id is not None):
                raise HTTPException(403,"ordinary primary site creation requires exact active scope",headers=_NO_STORE)
            if type(payload) is not dict or set(payload)!={"display_name","confirmed"} or payload["confirmed"] is not True:
                raise HTTPException(422,"explicit new-site confirmation and name required",headers=_NO_STORE)
            from netconsole.backend.v2_product_site_create import create_empty_product_site
            try:
                new_site=create_empty_product_site(current,payload["display_name"])
            except ValueError as exc:
                raise HTTPException(400,str(exc),headers=_NO_STORE) from exc
            except (OSError,RuntimeError,sqlite3.DatabaseError) as exc:
                raise HTTPException(409,"site creation not confirmed; keep pending evidence and inspect before retry",headers=_NO_STORE) from exc
            return {**binding,"created_site_id":encode_id(new_site),"restart_required":True}

        @app.post("/api/v2/integer/catalog/organizations")
        def create_organization(request: Request, response: Response, site_id: str, requested_launch_id: str | None = None,
                                payload: object = Body(...)) -> dict:
            from netconsole.repositories.v2_integer_foundation import OrganizationParentConflict

            writer = write_scope(site_id, response, metadata=True)
            fields = {"name", "kind", "parent_id"}
            if type(payload) is not dict or set(payload) not in (fields, fields | {"expected_parent"}):
                raise HTTPException(422, "organization payload must contain the native V2 fields", headers=_NO_STORE)
            exact_parent = "expected_parent" in payload
            if writer is runtime_metadata and not exact_parent:
                raise HTTPException(422, "exact organization parent metadata required", headers=_NO_STORE)
            if exact_parent and (requested_launch_id != launch_id or sorted(k for k, _ in request.query_params.multi_items())
                                 != ["requested_launch_id", "site_id"]):
                raise HTTPException(409, "organization creation scope changed", headers=_NO_STORE)
            try:
                parent = _wire_optional_id(payload["parent_id"], allow_none=True)
                expected = None
                if exact_parent:
                    value = payload["expected_parent"]
                    if (parent is None or type(value) is not dict or set(value) != {"name", "kind", "parent_id"}
                            or type(value["name"]) is not str or type(value["kind"]) is not str):
                        raise ValueError("exact organization parent metadata required")
                    expected = (value["name"], value["kind"], _wire_optional_id(value["parent_id"], allow_none=True))
                org_id = mutate(writer, lambda site: site.register_managed_organization(
                    payload["name"], payload["kind"], parent, expected_parent=expected,
                ) if writer is runtime_metadata else site.register_organization(
                    payload["name"], payload["kind"], parent, expected_parent=expected,
                ))
            except OrganizationParentConflict as exc:
                raise HTTPException(409, detail={"code": "ORGANIZATION_PARENT_CHANGED", "message": "上级组织已变化，请刷新后重新选择。"},
                                    headers=_NO_STORE) from exc
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(409, "persistent V2 Catalog write could not be committed", headers=_NO_STORE) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "org_id": encode_id(org_id)}

        @app.put("/api/v2/integer/catalog/organizations/{org_id}")
        def update_organization(response: Response, site_id: str, org_id: str, payload: object = Body(...)) -> dict:
            writer = write_scope(site_id, response)
            if type(payload) is not dict or set(payload) not in ({"name", "parent_id"},
                                                                  {"name", "parent_id", "expected_name", "expected_kind", "expected_parent_id"}):
                raise HTTPException(422, "organization edits require name and parent_id", headers=_NO_STORE)
            identity = _optional_id(org_id)
            if identity is None:
                raise HTTPException(400, "persistent V2 organization identity is required", headers=_NO_STORE)
            try:
                parent = _wire_optional_id(payload["parent_id"], allow_none=True)
                expected = {}
                if "expected_name" in payload:
                    if type(payload["expected_name"] ) is not str or type(payload["expected_kind"]) is not str:
                        raise ValueError("exact organization metadata snapshot required")
                    expected_parent = _wire_optional_id(payload["expected_parent_id"], allow_none=True)
                    expected = {"expected_name": payload["expected_name"], "expected_kind": payload["expected_kind"], "expected_parent_id": expected_parent}
                saved_id = mutate(writer, lambda site, **options: site.update_organization(
                    identity, payload["name"], parent, **expected, **options),
                    device_organization_periods=writer is runtime_metadata)
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(409, "persistent V2 Catalog write could not be committed", headers=_NO_STORE) from exc
            except ValueError as exc:
                if "metadata changed" in str(exc):
                    raise HTTPException(409, str(exc), headers=_NO_STORE) from None
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "org_id": encode_id(saved_id)}

        @app.put("/api/v2/integer/catalog/organizations/{org_id}/rename")
        def rename_organization(response: Response, site_id: str, org_id: str,
                                payload: object = Body(...)) -> dict:
            writer = write_scope(site_id, response, metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403, "ordinary organization metadata writer unavailable", headers=_NO_STORE)
            if type(payload) is not dict or set(payload) != {"name", "expected_name", "expected_kind", "expected_parent_id"}:
                raise HTTPException(422, "exact organization rename metadata required", headers=_NO_STORE)
            identity = _optional_id(org_id)
            if identity is None:
                raise HTTPException(400, "persistent V2 organization identity is required", headers=_NO_STORE)
            try:
                parent = None if payload["expected_parent_id"] is None else decode_id(payload["expected_parent_id"])
                saved = mutate(writer, lambda site: site.rename_organization(
                    identity, payload["name"], expected_name=payload["expected_name"],
                    expected_kind=payload["expected_kind"], expected_parent_id=parent,
                ))
            except ValueError as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "org_id": encode_id(saved)}

        @app.put("/api/v2/integer/catalog/organizations/{org_id}/move")
        def move_registered_organization(request: Request, response: Response, site_id: str, requested_launch_id: str, org_id: str,
                                         payload: object = Body(...)) -> dict:
            from netconsole.repositories.v2_persistent_organization_move import move_organization, verify_organization_move
            writer = write_scope(site_id, response, metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403, "ordinary organization writer unavailable", headers=_NO_STORE)
            if requested_launch_id != launch_id or sorted(k for k,_ in request.query_params.multi_items()) != ["requested_launch_id","site_id"]:
                raise HTTPException(409, "organization move scope changed", headers=_NO_STORE)
            if type(payload) is not dict or set(payload) != {"expected", "target_id", "expected_target"}:
                raise HTTPException(422, "exact organization move scope required", headers=_NO_STORE)
            def expectation(value):
                if type(value) is not dict or set(value) != {"name", "kind", "parent_id"}:
                    raise ValueError("exact organization metadata required")
                if type(value["name"]) is not str or type(value["kind"]) is not str:
                    raise ValueError("invalid organization metadata")
                return (value["name"], value["kind"], None if value["parent_id"] is None else decode_id(value["parent_id"]))
            try:
                identity = require_id(_optional_id(org_id))
                target = decode_id(payload["target_id"])
                expected, expected_target = expectation(payload["expected"]), expectation(payload["expected_target"])
                saved = mutate(writer, lambda site, **options: move_organization(
                    site, identity, expected, target, expected_target, **options), device_organization_periods=True)
                with runtime_metadata.hold_site() as (current,_,__):
                    verify_organization_move(current, saved, target)
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "org_id": encode_id(saved), "parent_id": encode_id(target)}

        @app.delete("/api/v2/integer/catalog/organizations/{org_id}/retire")
        def retire_unused_organization(response: Response, site_id: str, org_id: str,
                                       payload: object = Body(...)) -> dict:
            writer = write_scope(site_id, response, metadata=True)
            if writer is not runtime_metadata:
                raise HTTPException(403, "ordinary organization writer unavailable", headers=_NO_STORE)
            if type(payload) is not dict or set(payload) != {"expected_name", "expected_kind", "expected_parent_id"}:
                raise HTTPException(422, "exact organization removal expectation required", headers=_NO_STORE)
            try:
                saved = mutate(writer, lambda site: site.retire_unused_organization(
                    require_id(_optional_id(org_id)), expected_name=payload["expected_name"],
                    expected_kind=payload["expected_kind"], expected_parent_id=decode_id(payload["expected_parent_id"]),
                ),organization_retirement=True)
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, str(exc), headers=_NO_STORE) from exc
            return {**binding, "org_id": encode_id(saved), "retired": True}

        if write_session is None:
            # Keep an unapproved persistent Catalog genuinely read-only: do not
            # expose mutation routes that can be mistaken for an authorization failure.
            write_paths = {
                "/api/v2/integer/catalog/devices",
                "/api/v2/integer/catalog/devices/{device_id}",
                "/api/v2/integer/catalog/devices/{device_id}/archive-metadata",
                "/api/v2/integer/catalog/device-engineering-attributes/batch",
                "/api/v2/integer/catalog/sites",
                "/api/v2/integer/catalog/site-profile/rename",
                "/api/v2/integer/catalog/organizations",
                "/api/v2/integer/catalog/organizations/{org_id}",
                "/api/v2/integer/catalog/organizations/{org_id}/rename",
                "/api/v2/integer/catalog/organizations/{org_id}/move",
                "/api/v2/integer/catalog/organizations/{org_id}/retire",
            }
            app.router.routes = [
                route for route in app.router.routes if route.path not in write_paths
                or (runtime_metadata is not None and route.path in {"/api/v2/integer/catalog/devices", "/api/v2/integer/catalog/organizations", "/api/v2/integer/catalog/sites"}
                    and "POST" in route.methods)
                or (runtime_metadata is not None and route.path in {"/api/v2/integer/catalog/devices/{device_id}",
                        "/api/v2/integer/catalog/organizations/{org_id}/retire"}
                    and "DELETE" in route.methods)
                or (runtime_metadata is not None and route.path in {
                    "/api/v2/integer/catalog/devices/{device_id}",
                    "/api/v2/integer/catalog/devices/{device_id}/archive-metadata",
                    "/api/v2/integer/catalog/organizations/{org_id}/rename",
                    "/api/v2/integer/catalog/site-profile/rename",
                "/api/v2/integer/catalog/organizations/{org_id}/move",
                }
                    and "PUT" in route.methods)
                or (runtime_metadata is not None and route.path == "/api/v2/integer/catalog/device-engineering-attributes/batch"
                    and "POST" in route.methods)
            ]

        # Register the nested collector router after pruning direct Catalog write routes.
        trackside_parent_drained = None
        if prior_launch_readonly:
            from netconsole.backend.v2_product_trackside_optical_parent_route import (
                install_readonly_trackside_optical_parent_reads, read_unfinished_trackside_parents,
            )

            install_readonly_trackside_optical_parent_reads(app, site, launch_id)
        if (runtime_admission is not None and switch_collection_service is not None
                and all(owner is not None for owner in (
                    runtime_optical, runtime_ac_resources, runtime_switch_lldp, runtime_switch_ports,
                ))):
            from netconsole.backend.v2_catalog_ac_fit_ap_parent_child_adapter import CatalogAcFitApParentChildAdapter
            from netconsole.backend.v2_catalog_switch_parent_child_adapter import CatalogSwitchParentChildAdapter
            from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
            from netconsole.backend.v2_product_trackside_optical_parent_route import install_persistent_trackside_optical_parent_route

            trackside_parent_drained = install_persistent_trackside_optical_parent_route(
                app, site, launch_id, runtime=runtime_admission, launch_stopping=quick_ping_stopping.is_set,
                ground_optical_reserved=ground_optical_reserved, adapters={
                    TracksideOpticalChildKind.AC_RESOURCES: CatalogAcFitApParentChildAdapter(
                        runtime_ac_resources, "AC_RESOURCES",
                    ),
                    TracksideOpticalChildKind.FIT_AP_OPTICAL: CatalogAcFitApParentChildAdapter(
                        runtime_optical, "FIT_AP_OPTICAL",
                    ),
                    TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: CatalogSwitchParentChildAdapter(
                        switch_collection_service,
                    ),
                    TracksideOpticalChildKind.SWITCH_LLDP: CatalogSwitchParentChildAdapter(
                        switch_collection_service,
                    ),
                },
            )

        _install_catalog_device_reads(app, scope, binding)
        if runtime_admission is not None:
            from netconsole.backend.v2_product_ac_web import install_ac_web_target

            install_ac_web_target(app, site, launch_id)

        @app.get("/api/v2/integer/catalog/organizations")
        def organizations(response: Response, site_id: str, after_id: str | None = None,
                          limit: int = Query(100, ge=1, le=500)) -> dict:
            catalog = scope(site_id, response)
            cursor = _optional_id(after_id)
            page = _read_catalog(lambda: catalog.list_organizations(after_id=cursor, limit=limit))
            return {**binding, **_wire_page(page)}

        @app.get("/api/v2/integer/catalog/site-profile")
        def site_profile(response: Response, site_id: str) -> dict:
            catalog = scope(site_id, response)
            profile = _read_catalog(catalog.get_site_profile)
            if profile is None:
                raise HTTPException(404, "persistent V2 site profile not found", headers=_NO_STORE)
            return {**binding, "site_profile": _wire_item(profile)}

        shutdown_lock = Lock()
        shutdown_result: str | None = None
        resident_stop_pending = None
        resident_stop_retry = False
        resident_uncertain_prior = None
        # (original application, original scope, exact archive confirmed).
        # Keep the initial terminal failure as the diagnostic record.
        syslog_terminal_recovery = None
        drain_observations: dict[str, str] = {}
        shutdown_error = "Collector owner exit remains unconfirmed"

        def terminal_result():
            recovery = syslog_terminal_recovery
            return "closed" if recovery is not None and recovery[2] else shutdown_result

        def drain_confirmed(probe):
            try:
                return probe() is True
            except Exception:
                # A failed ownership observation must remain pending, not
                # escape and tear down the exact Child/SQLite lease.
                return False

        def _probe_shutdown_locked() -> str:
            """Shared terminal drain; never restart or release an unconfirmed owner."""
            nonlocal shutdown_result, shutdown_error
            nonlocal ground_syslog_archive_confirmed
            nonlocal syslog_terminal_recovery, aggregate_switch_cycle
            if shutdown_result is not None:
                return terminal_result()
            signal_failures = request_shutdown()
            with quick_ping_scope_lock:
                switch_cycle = aggregate_switch_cycle
            switch_cycle_closed = switch_cycle is None or drain_confirmed(switch_cycle.stop)
            ping_closed = False
            if quick_ping_lock.acquire(blocking=False):
                try:
                    # The native child can exit before the direct worker retains its stop evidence.
                    ping_closed = quick_ping_done.is_set() and release_quick_ping()
                finally:
                    quick_ping_lock.release()

            if runtime_quick_ping_batch is not None:
                ping_closed = drain_confirmed(runtime_quick_ping_batch.shutdown_drained) and ping_closed

            syslog_closed = False
            syslog_released = False
            retryable_syslog = None
            if syslog_lock.acquire(blocking=False):
                try:
                    if syslog_application is None:
                        syslog_closed = True
                    else:
                        current_run = (
                            syslog_application.current_scope if type(syslog_application) is ProductRuntimeSyslog else None
                        )
                        ground_run = current_run is not None and ground_syslog_scope == (syslog_application, current_run)
                        try:
                            syslog_closed = syslog_application.stop() is True
                        except Exception:
                            syslog_closed = False
                        # A native run may have closed every owned resource but
                        # failed durable finalization. It must not report clean
                        # shutdown, nor keep an idle backend forever.
                        if type(syslog_application) in {IntegerSyslogDesktopRuntime, ProductRuntimeSyslog}:
                            syslog_released = syslog_application.shutdown_resources_released
                        if ground_run and syslog_closed and syslog_released:
                            ground_syslog_archive_confirmed = ground_syslog_scope
                        if (current_run is not None and not syslog_closed and syslog_released
                                and syslog_application.exact_finalization_retry_available):
                            retryable_syslog = (syslog_application, current_run, False)
                finally:
                    syslog_lock.release()
            heartbeat_closed = (drain_confirmed(heartbeat_owner.close) and not runtime_heartbeat_request.locked()
                                and not runtime_heartbeat_stop_request.locked())
            if runtime_heartbeat_batch is not None:
                heartbeat_closed = drain_confirmed(runtime_heartbeat_batch.shutdown_drained) and heartbeat_closed
            optical_closed = (fit_ap_optical_owner is None or drain_confirmed(lambda: fit_ap_optical_owner.shutdown_drained)) and (runtime_optical is None or drain_confirmed(lambda: runtime_optical.shutdown_drained))
            switch_closed = (switch_lldp_owner is None or drain_confirmed(lambda: switch_lldp_owner.shutdown_drained)) and (runtime_switch_lldp is None or drain_confirmed(lambda: runtime_switch_lldp.shutdown_drained))
            switch_port_closed = (switch_port_owner is None or drain_confirmed(lambda: switch_port_owner.shutdown_drained)) and (runtime_switch_ports is None or drain_confirmed(lambda: runtime_switch_ports.shutdown_drained))
            ac_resource_closed = (ac_resource_owner is None or drain_confirmed(lambda: ac_resource_owner.shutdown_drained)) and (runtime_ac_resources is None or drain_confirmed(lambda: runtime_ac_resources.shutdown_drained))
            mr_mesh_closed = mr_mesh_owner is None or (
                (collection_scheduler is None or collection_scheduler.job_state(
                    catalog_collection_job_id("MR_MESH_LINK", site.site_id, mr_mesh_owner.request.device_id),
                ) not in {"QUEUED", "RUNNING"}) and drain_confirmed(lambda: mr_mesh_owner.shutdown_drained)
            )
            ac_mesh_closed = ac_mesh_owner is None or (
                (collection_scheduler is None or collection_scheduler.job_state(
                    catalog_collection_job_id("AC_MESH_LINK", site.site_id, ac_mesh_owner.request.ac_id),
                ) not in {"QUEUED", "RUNNING"}) and drain_confirmed(lambda: ac_mesh_owner.shutdown_drained)
            )
            mr_mesh_closed = mr_mesh_closed and (runtime_mr is None or drain_confirmed(lambda: runtime_mr.shutdown_drained)) and (runtime_mr_switch is None or drain_confirmed(lambda: runtime_mr_switch.shutdown_drained)) and (runtime_mr_channel_busy is None or drain_confirmed(lambda: runtime_mr_channel_busy.shutdown_drained))
            if runtime_mr_radio_statistics is not None:
                mr_mesh_closed = mr_mesh_closed and drain_confirmed(lambda: runtime_mr_radio_statistics.shutdown_drained)
            ac_mesh_closed = ac_mesh_closed and (runtime_ac is None or drain_confirmed(lambda: runtime_ac.shutdown_drained))
            config_closed = runtime_config_snapshot is None or drain_confirmed(lambda: runtime_config_snapshot.shutdown_drained)
            diagnostic_closed = runtime_device_diagnostic is None or drain_confirmed(
                lambda: runtime_device_diagnostic.shutdown_drained,
            )
            save_owner = runtime_finite.get("CONFIG_SAVE_FORCE")
            config_save_closed = save_owner is None or drain_confirmed(lambda: save_owner.shutdown_drained)
            drain_observations.update(
                quick_ping="DRAINED" if ping_closed else "UNCONFIRMED",
                syslog="DRAINED" if syslog_closed else ("FINALIZATION_FAILED" if syslog_released else "UNCONFIRMED"),
                heartbeat="DRAINED" if heartbeat_closed else "UNCONFIRMED",
                fit_ap_optical="DRAINED" if optical_closed else "UNCONFIRMED",
                switch_lldp="DRAINED" if switch_closed else "UNCONFIRMED",
                switch_port_inventory="DRAINED" if switch_port_closed else "UNCONFIRMED",
                ac_fit_ap_resources="DRAINED" if ac_resource_closed else "UNCONFIRMED",
                mr_mesh_link="DRAINED" if mr_mesh_closed else "UNCONFIRMED",
                ac_mesh_link="DRAINED" if ac_mesh_closed else "UNCONFIRMED",
                config_snapshot="DRAINED" if config_closed else "UNCONFIRMED",
                device_diagnostic="DRAINED" if diagnostic_closed else "UNCONFIRMED",
            )
            if not ping_closed:
                shutdown_error = "Quick Ping owner exit remains unconfirmed"
            elif not syslog_closed:
                shutdown_error = "Syslog owner drain remains unconfirmed"
            elif not heartbeat_closed:
                shutdown_error = "Heartbeat owner drain remains unconfirmed"
            elif not optical_closed:
                shutdown_error = "FIT-AP optical owner drain remains unconfirmed"
            elif not switch_closed:
                shutdown_error = "switch LLDP owner drain remains unconfirmed"
            elif not switch_port_closed:
                shutdown_error = "switch port owner drain remains unconfirmed"
            elif not ac_resource_closed:
                shutdown_error = "AC resource owner drain remains unconfirmed"
            elif not mr_mesh_closed:
                shutdown_error = "MR Mesh-Link owner drain remains unconfirmed"
            elif not ac_mesh_closed:
                shutdown_error = "AC Mesh-Link owner drain remains unconfirmed"
            elif not config_closed:
                shutdown_error = "configuration owner drain remains unconfirmed"
            elif not diagnostic_closed:
                shutdown_error = "device diagnostic owner drain remains unconfirmed"
            elif not config_save_closed:
                shutdown_error = "configuration save owner drain remains unconfirmed"
            if signal_failures:
                shutdown_error = "Collector stop request remains unconfirmed: " + ", ".join(signal_failures)
                return "pending"
            if collection_scheduler is not None and (collection_scheduler.active_count or collection_scheduler.pending_count):
                shutdown_error = "finite collection scheduler drain remains unconfirmed"
                return "pending"
            if aggregate_start_lock.locked():
                shutdown_error = "unattended aggregate request exit remains unconfirmed"
                return "pending"
            if trackside_parent_drained is not None and not drain_confirmed(trackside_parent_drained):
                shutdown_error = "trackside optical parent work exit remains unconfirmed"
                return "pending"
            if runtime_plan_write.locked():
                shutdown_error = "saved plan native Static write remains unconfirmed"
                return "pending"
            if runtime_quick_ping_request.locked():
                shutdown_error = "Quick Ping native request exit remains unconfirmed"
                return "pending"
            if not switch_cycle_closed:
                shutdown_error = "Ground switch cycle drain remains unconfirmed"
                return "pending"
            if unattended_cycles.active:
                shutdown_error = "unattended cycle worker exit remains unconfirmed"
                return "pending"
            if runtime_admission is not None and not runtime_admission.collector_guard_drained:
                shutdown_error = "native runtime collector guard release remains unconfirmed"
                return "pending"
            if (
                not config_closed or not diagnostic_closed or not config_save_closed
                or not ac_mesh_closed or not mr_mesh_closed or not ping_closed or not (syslog_closed or syslog_released)
                or not heartbeat_closed or not optical_closed or not switch_closed or not switch_port_closed
                or not ac_resource_closed
            ):
                return "pending"
            with quick_ping_scope_lock:
                if switch_cycle is not None:
                    result, fault = switch_cycle.drained_round_result()
                    unattended_cycles.retain_drained_result(result, pending_fault=SWITCH_ROUND_UNCONFIRMED, fault=fault)
                aggregate_switch_cycle = None
                unattended_cycles.confirm_local_stop()
            syslog_terminal_recovery = retryable_syslog
            shutdown_result = "closed" if syslog_closed else "failed"
            return shutdown_result


        configured = {
            "quick_ping": runtime_admission is not None or quick_ping_application_factory is not None,
            "syslog": runtime_admission is not None or syslog_application_factory is not None,
            "heartbeat": runtime_admission is not None or heartbeat_application_factory is not None,
            "fit_ap_optical": fit_ap_optical_owner is not None or runtime_optical is not None,
            "switch_lldp": switch_lldp_owner is not None or runtime_switch_lldp is not None,
            "switch_port_inventory": switch_port_owner is not None or runtime_switch_ports is not None,
            "ac_fit_ap_resources": ac_resource_owner is not None or runtime_ac_resources is not None,
            "mr_mesh_link": any(owner is not None for owner in (
                mr_mesh_owner, runtime_mr, runtime_mr_switch, runtime_mr_channel_busy, runtime_mr_radio_statistics,
            )),
            "ac_mesh_link": ac_mesh_owner is not None or runtime_ac is not None,
            "config_snapshot": runtime_config_snapshot is not None,
            "device_diagnostic": runtime_device_diagnostic is not None,
        }

        def finite_owner_state(owner, operation: str, device_id: int) -> str:
            state = owner.unattended_state
            if state == "DRAIN_UNCONFIRMED" or collection_scheduler is None:
                return state
            admitted = collection_scheduler.job_state(
                catalog_collection_job_id(operation, site.site_id, device_id),
            )
            # Queue and dispatch do not prove that the native owner has yet
            # consumed a grant or created a durable Task row.
            if admitted == "QUEUED":
                return "QUEUED"
            if admitted == "RUNNING":
                return "BUSY"
            return state

        def runtime_mesh_state(runtime_owner, fixed_owner, operation, fixed_device):
            if runtime_owner is None:
                return finite_owner_state(fixed_owner, operation, fixed_device) if fixed_owner is not None else "NOT_STARTED"
            target = runtime_owner.current_target()
            state = runtime_owner.unattended_state
            if target is not None and state != "DRAIN_UNCONFIRMED" and collection_scheduler is not None:
                queued = collection_scheduler.job_state(catalog_collection_job_id(operation, site.site_id, target[0]))
                if queued == "QUEUED":
                    return "QUEUED"
                if queued == "RUNNING":
                    return "BUSY"
            return state

        def prior_trackside_drain_unconfirmed() -> bool:
            if not prior_launch_readonly:
                return False
            try:
                return bool(read_unfinished_trackside_parents(site, limit=1))
            except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                # A failed read also cannot establish that old work drained.
                return True

        def unattended_snapshot() -> dict:
            # Status does not construct any lazy applications, read grant files,
            # or perform a stop/probe. Busy means operation in flight, which
            # may be a readback, not necessarily active acquisition.
            if quick_ping_lock.acquire(blocking=False):
                try:
                    ping = "OWNED" if quick_ping_application is not None else (
                        "ATTEMPTED" if quick_ping_used else "NOT_STARTED"
                    )
                finally:
                    quick_ping_lock.release()
            else:
                ping = "BUSY"
            if runtime_quick_ping_batch is not None:
                batch_status = runtime_quick_ping_batch.snapshot()
                if batch_status["drain_unconfirmed"]:
                    ping = "DRAIN_UNCONFIRMED"
                elif runtime_quick_ping_batch.busy:
                    ping = "BUSY"
                elif batch_status["batch_sequence"]:
                    ping = {
                        "completed": "COMPLETED", "partial": "PARTIAL",
                        "cancelled": "STOPPED", "failed": "FAILED",
                    }.get(batch_status["status"], "ATTEMPTED")
            ground_listener=None
            syslog_drain = None
            if syslog_lock.acquire(blocking=False):
                try:
                    if syslog_application is None:
                        syslog = "NOT_STARTED"
                    else:
                        state = getattr(syslog_application, "state", None)
                        syslog = getattr(state, "value", state)
                        if not isinstance(syslog, str):
                            syslog = "UNKNOWN"
                        if (type(syslog_application) is ProductRuntimeSyslog and syslog_application.current_scope is not None
                                and ground_syslog_scope==(syslog_application,syslog_application.current_scope)):
                            current=syslog_application.current_scope
                            ground_listener={"run_id":encode_id(current.run_id),"session_id":encode_id(current.session_id),
                                "state":"ARCHIVED" if ground_syslog_archive_confirmed==ground_syslog_scope else
                                    "UNCONFIRMED" if (syslog_application.shutdown_resources_released or ground_syslog_stop_requested==ground_syslog_scope) else "STOP_AVAILABLE"}
                        if (type(syslog_application) is IntegerSyslogDesktopRuntime
                                and syslog_application.desktop_stop_status().get("resources_released") is True):
                            syslog_drain = ("FINALIZATION_FAILED" if syslog_application.loss_snapshot.get("failure_code") else "DRAINED")
                finally:
                    syslog_lock.release()
            else:
                syslog = "BUSY"
            hb_state = heartbeat_owner.unattended_state if configured["heartbeat"] else "NOT_STARTED"
            hb_batch_state = runtime_heartbeat_batch.snapshot() if runtime_heartbeat_batch is not None else None
            if hb_batch_state is not None and hb_batch_state["state"] != "READY" and hb_state not in {"RUNNING","BUSY"}:
                hb_state = hb_batch_state["state"]
                if hb_state == "CANCELLED":
                    hb_state = "STOPPED"
            states = {
                "quick_ping": ping, "syslog": syslog,
                "heartbeat": hb_state,
                "fit_ap_optical": runtime_mesh_state(runtime_optical, fit_ap_optical_owner, "FIT_AP_OPTICAL",
                    fit_ap_optical_owner.request.fit_ap_id if fit_ap_optical_owner is not None else None),
                "switch_lldp": runtime_mesh_state(runtime_switch_lldp, switch_lldp_owner, "SWITCH_LLDP",
                    switch_lldp_owner.request.device_id if switch_lldp_owner is not None else None),
                "switch_port_inventory": runtime_mesh_state(runtime_switch_ports, switch_port_owner, "SWITCH_PORT_INVENTORY",
                    switch_port_owner.request.device_id if switch_port_owner is not None else None),
                "ac_fit_ap_resources": runtime_mesh_state(runtime_ac_resources, ac_resource_owner, "AC_FIT_AP_RESOURCES",
                    ac_resource_owner.request.ac_id if ac_resource_owner is not None else None),
                "mr_mesh_link": runtime_mesh_state(runtime_mr, mr_mesh_owner, "MR_MESH_LINK",
                    mr_mesh_owner.request.device_id if mr_mesh_owner is not None else None),
                "mr_channel_busy": runtime_mesh_state(runtime_mr_channel_busy, None, "MR_CHANNEL_BUSY", None),
                "ac_mesh_link": runtime_mesh_state(runtime_ac, ac_mesh_owner, "AC_MESH_LINK",
                    ac_mesh_owner.request.ac_id if ac_mesh_owner is not None else None),
                "config_snapshot": runtime_mesh_state(runtime_config_snapshot, None, "CONFIG_SNAPSHOT", None),
                "device_diagnostic": runtime_mesh_state(runtime_device_diagnostic, None, "DEVICE_DIAGNOSTIC", None),
            }
            if runtime_mr_switch is not None:
                switch_state=runtime_mesh_state(runtime_mr_switch,None,"MR_MESH_SWITCH_HISTORY",None)
                if switch_state in {"DRAIN_UNCONFIRMED","BUSY","QUEUED"} or states["mr_mesh_link"]=="NOT_STARTED":
                    states["mr_mesh_link"]=switch_state
            if runtime_mr_radio_statistics is not None:
                radio_state = runtime_mesh_state(runtime_mr_radio_statistics, None, "MR_RADIO_STATISTICS", None)
                if radio_state in {"DRAIN_UNCONFIRMED", "BUSY", "QUEUED"} or states["mr_mesh_link"] == "NOT_STARTED":
                    states["mr_mesh_link"] = radio_state
            result = shutdown_result
            if (resident_stop_pending is not None or resident_stop_retry) and result == "closed":
                # Native owners may already be drained, while the exact
                # resident STOP_REQUESTED event still lacks durable REVOKED.
                # Keep the launch terminal and retryable until that transition
                # is confirmed by the journal.
                result = "pending"
            recovery = syslog_terminal_recovery if result == "failed" else None
            if recovery is not None and recovery[2]:
                result = "closed"
            stopping = result is not None or quick_ping_stopping.is_set()
            observations = dict(drain_observations)
            recovery_receipt = None
            if recovery is not None:
                application, run, recovered = recovery
                ground_run = ground_syslog_scope == (application, run)
                recovery_receipt = {"run_id": encode_id(run.run_id), "session_id": encode_id(run.session_id),
                                    "state": "RECOVERED" if recovered else "RETRY_AVAILABLE",
                                    "previous_drain": "FINALIZATION_FAILED"}
                if not ground_run:
                    recovery_receipt["origin"] = "INDEPENDENT"
                if recovered:
                    observations["syslog"] = "DRAINED"
                    ground_listener = ({"run_id": encode_id(run.run_id), "session_id": encode_id(run.session_id),
                                        "state": "ARCHIVED"} if ground_run else None)
            if not stopping and syslog_drain is not None:
                observations["syslog"] = syslog_drain
            configured_count = sum(configured.values())
            prior_trackside_pending = prior_trackside_drain_unconfirmed()
            state = (
                "DRAIN_PENDING" if prior_trackside_pending else
                "EMPTY" if configured_count == 0 else
                "DRAINED" if result == "closed" else
                "DRAIN_FAILED" if result == "failed" else
                "DRAIN_PENDING" if stopping else "OPEN"
            )
            with live_targets_lock:
                live_scope_targets = list(live_targets.values())
            mr_mesh_cycle=runtime_mr.cycle.snapshot() if runtime_mr is not None and runtime_mr.cycle is not None else None
            with quick_ping_scope_lock:
                aggregate_pending = result is None and aggregate_start_lock.locked()
                cycle_status = unattended_cycles.snapshot()
                if resident_recovery_fault is not None and cycle_status["state"] == "IDLE":
                    cycle_status.update(state="FAILED", fault=resident_recovery_fault)
                switch_reserved = aggregate_switch_cycle is not None
                cycle_reserved = (cycle_status["active"] or cycle_status["local_stop_pending"]
                                  or cycle_status["local_stop_available"])
                cycle_status["syslog_ownership"] = ("OWNED" if cycle_syslog_scope is not None else
                    "RETAINED_INDEPENDENT" if cycle_syslog_external else "NONE")
                reserved_owners = []
                if aggregate_pending or cycle_reserved:
                    if aggregate_quick_ping_selected:
                        reserved_owners.append("quick_ping")
                    if aggregate_heartbeat_selected:
                        reserved_owners.append("heartbeat")
                    if aggregate_mesh_selected:reserved_owners.append("mr_mesh_link")
                    if aggregate_ac_cycle_owner is not None:
                        reserved_owners.append("ac_fit_ap_resources")
                    if aggregate_switch_cycle is not None:
                        reserved_owners.extend(aggregate_switch_cycle.reserved_owners)
                    reserved_owners.extend(resident_dedicated_owners)
            return {
                "state": state, "terminal_for_launch": stopping or prior_trackside_pending,
                **({"prior_trackside_drain_unconfirmed": True} if prior_trackside_pending else {}),
                "aggregate_request_pending": aggregate_pending,
                "aggregate_start_available": (runtime_admission is not None and state == "OPEN"
                    and not aggregate_pending and not cycle_reserved and not switch_reserved
                    and resident_recovery_fault is None
                    and not runtime_heartbeat_batch.busy and runtime_admission.local_source_state() == "READY"),
                **({"cycle": cycle_status, "heartbeat_batch": hb_batch_state,"mr_mesh_cycle":mr_mesh_cycle,
                    "live_targets": live_scope_targets, "aggregate_reserved_owners": reserved_owners,
                    "switch_cycle_operations": switch_cycle_operations}
                   if runtime_admission is not None else {}),
                **({"ground_syslog_run": ground_listener} if ground_listener is not None
                    and (state == "OPEN" or (state == "DRAINED" and ground_listener["state"] == "ARCHIVED"))
                    and not aggregate_pending and not cycle_reserved else {}),
                **({"ground_syslog_terminal_recovery": recovery_receipt} if recovery_receipt is not None else {}),
                "availability": (
                    "EMPTY" if configured_count == 0 else
                    "PARTIAL" if configured_count < len(configured) else "ALL_CONFIGURED"
                ),
                "owners": {
                    name: {
                        "configured": available,
                        "state": states[name] if available else "NOT_CONFIGURED",
                        "drain": observations.get(name, "NOT_PROBED") if available else "NOT_CONFIGURED",
                    }
                    for name, available in configured.items()
                },
            }

        from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainCoordinator
        from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator

        @app.post("/api/v2/integer/unattended/tasks/{task_id}/cancel")
        def cancel_unattended_finite_task(request: Request,response: Response,task_id: str,
                                           site_id: str,launch_id: str,session_id: str,operation: str):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,launch_id)!=(str(site.site_id),binding["launch_id"]):
                raise HTTPException(409,"finite task launch changed",headers=_NO_STORE)
            if (sorted(k for k,_ in request.query_params.multi_items())!=["launch_id","operation","session_id","site_id"]
                    or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
                raise HTTPException(400,"exact finite task scope required",headers=_NO_STORE)
            try:
                if any(not value.isascii() or not value.isdecimal() or len(value)>19 or value.startswith("0") for value in (task_id,session_id)):
                    raise ValueError("noncanonical task identity")
                task,session=require_id(int(task_id)),require_id(int(session_id))
            except ValueError:
                raise HTTPException(400,"invalid finite task identity",headers=_NO_STORE) from None
            coordinator=runtime_finite.get(operation)
            is_quick_ping=operation=="QUICK_PING" and runtime_quick_ping_batch is not None
            if not is_quick_ping and not isinstance(coordinator,(RuntimeFiniteSshDrainCoordinator,ProductRuntimeOpticalCoordinator)):
                raise HTTPException(403,"individual cancellation unavailable for this owner",headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
            try:
                if is_quick_ping:
                    try:result=direct_quick_ping_control(task,session,cancel=True)
                    except PermissionError:result=runtime_quick_ping_batch.cancel_exact_task(task,session)
                else:result=coordinator.cancel_exact_task(collection_scheduler,task,session)
            except PermissionError:
                raise HTTPException(403,"exact current-launch task unavailable",headers=_NO_STORE) from None
            except (OSError,RuntimeError,ValueError,sqlite3.DatabaseError):
                raise HTTPException(503,"finite task drain not confirmed",headers=_NO_STORE) from None
            response.status_code=200 if result["drain"]=="DRAINED" else 202
            return {"site_id":encode_id(site.site_id),"launch_id":launch_id,**result}

        @app.post("/api/v2/integer/unattended/heartbeat-runs/{run_id}/stop")
        def stop_unattended_heartbeat_run(request: Request,response: Response,run_id: str,site_id: str,launch_id: str):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,launch_id)!=(str(site.site_id),binding["launch_id"]):
                raise HTTPException(409,"Heartbeat window launch changed",headers=_NO_STORE)
            if (sorted(k for k,_ in request.query_params.multi_items())!=["launch_id","site_id"]
                    or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
                raise HTTPException(400,"exact Heartbeat window scope required",headers=_NO_STORE)
            if runtime_admission is None or not site.active():
                raise HTTPException(403,"ordinary Heartbeat window unavailable",headers=_NO_STORE)
            try:
                if not run_id.isascii() or not run_id.isdecimal() or len(run_id)>19 or run_id.startswith("0"):raise ValueError("invalid run")
                selected=require_id(int(run_id))
            except ValueError:
                raise HTTPException(400,"invalid Heartbeat window identity",headers=_NO_STORE) from None
            try:
                try:result=heartbeat_owner.stop_exact_run(selected)
                except PermissionError:
                    if runtime_heartbeat_batch is None:raise
                    result=runtime_heartbeat_batch.stop_exact_run(selected)
            except PermissionError:
                raise HTTPException(403,"exact current Heartbeat window required",headers=_NO_STORE) from None
            response.status_code=200 if result["drain"]=="DRAINED" else 202
            return {"site_id":encode_id(site.site_id),"launch_id":launch_id,**result}

        @app.post("/api/v2/integer/unattended/syslog-runs/{run_id}/stop")
        def stop_unattended_syslog_run(request: Request,response: Response,run_id: str,site_id: str,launch_id: str,session_id: str):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,launch_id)!=(str(site.site_id),binding["launch_id"]):
                raise HTTPException(409,"Syslog run launch changed",headers=_NO_STORE)
            if (sorted(k for k,_ in request.query_params.multi_items())!=["launch_id","session_id","site_id"]
                    or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
                raise HTTPException(400,"exact Syslog run scope required",headers=_NO_STORE)
            if runtime_admission is None or not site.active():
                raise HTTPException(403,"ordinary Syslog run unavailable",headers=_NO_STORE)
            try:
                if any(not value.isascii() or not value.isdecimal() or len(value)>19 or value.startswith("0") for value in (run_id,session_id)):
                    raise ValueError("invalid run")
                selected,session=require_id(int(run_id)),require_id(int(session_id))
            except ValueError:
                raise HTTPException(400,"invalid Syslog run identity",headers=_NO_STORE) from None
            return stop_exact_syslog_run(response, selected, session, launch_id)

        def stop_exact_syslog_run(response, selected, session, launch_id, *, pause_intent=None):
            nonlocal ground_syslog_archive_confirmed, ground_syslog_stop_requested
            nonlocal syslog_terminal_recovery
            # Serialize exact retry with terminal drain's proof of all other owners.
            with shutdown_lock, syslog_lock:
                application=syslog_application
                raw_scope=application.current_scope if type(application) is ProductRuntimeSyslog else None
                if raw_scope is None or (raw_scope.run_id,raw_scope.session_id)!=(selected,session):
                    raise HTTPException(403,"exact current Syslog unified task required",headers=_NO_STORE)
                resident_run = resident_syslog_only_scope == (application, raw_scope)
                owned_cycle_run = cycle_syslog_scope == (application, raw_scope)
                start_pending = aggregate_start_lock.locked()
                switch_cycle = aggregate_switch_cycle
                if pause_intent is not None:
                    if not resident_run or start_pending:
                        raise HTTPException(409, "exact resident Syslog owner unavailable", headers=_NO_STORE)
                    try:
                        application.close_run_ingress(raw_scope)
                    except (OSError, RuntimeError, ValueError):
                        raise HTTPException(503, "resident Syslog ingress close is unconfirmed", headers=_NO_STORE) from None
                    record_resident_pause(pause_intent)
                if owned_cycle_run and switch_cycle is not None and not start_pending:
                    switch_cycle.close_admission()
                    cycle = unattended_cycles.snapshot()
                    if cycle["local_stop_available"]:
                        try:
                            # Prevent the next finite stage while this exact listener's archive is retried.
                            unattended_cycles.request_local_stop(cycle["generation"])
                        except ValueError:
                            pass  # A concurrent drain is stopping or has released this generation.
                # An explicit stop of the bound listener must also fence cold renewal of its plan.
                if ((resident_run and (start_pending or not request_resident_stop_locked()
                                       or resident_stop_pending is None))
                        or (owned_cycle_run and (start_pending
                            or not request_resident_stop_locked(switch_syslog_run_id=selected)))):
                    response.status_code = 202
                    return {"site_id": encode_id(site.site_id), "launch_id": launch_id, "run_id": encode_id(selected),
                            "session_id": encode_id(session), "drain": "DRAIN_PENDING", "archive_confirmed": False}
                if ground_syslog_scope==(application,raw_scope):
                    ground_syslog_stop_requested=ground_syslog_scope
                try:sealed=application.stop() is True
                except (OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError):sealed=False
                released=application.shutdown_resources_released
                drain="DRAINED" if sealed and released else "DRAIN_FAILED" if released else "DRAIN_PENDING"
                if drain=="DRAINED" and ground_syslog_scope==(application,raw_scope):
                    if resident_run and not confirm_resident_revoke_locked():
                        drain = "DRAIN_PENDING"
                    else:
                        ground_syslog_archive_confirmed=ground_syslog_scope
                if drain == "DRAINED" and syslog_terminal_recovery == (application, raw_scope, False):
                    if confirm_resident_revoke_locked():
                        syslog_terminal_recovery = (application, raw_scope, True)
                    else:
                        drain = "DRAIN_PENDING"
                result={"site_id":encode_id(site.site_id),"launch_id":launch_id,"run_id":encode_id(selected),
                        "session_id":encode_id(session),"drain":drain,"archive_confirmed":drain=="DRAINED"}
            response.status_code=200 if drain=="DRAINED" else 202 if drain=="DRAIN_PENDING" else 503
            return result

        def unattended_tasks_snapshot() -> dict:
            """One approved current admission, not a site-wide task inventory."""
            observed = unattended_snapshot()
            task_read = {"status": "NOT_BOUND", "task": None}
            reader = runtime_quick_ping_history if runtime_admission is not None else quick_ping_history
            if reader is not None:
                if not quick_ping_lock.acquire(blocking=False):
                    task_read["status"] = "BUSY"
                else:
                    try:
                        # Avoid touching the collector guard when an unresolved
                        # process already owns the current admission.
                        if quick_ping_application is not None:
                            task_read["status"] = "BUSY"
                        else:
                            try:
                                persisted = reader.task_state()
                            except PermissionError:
                                task_read["status"] = "NOT_AUTHORIZED"
                            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                task_read["status"] = "UNAVAILABLE"
                            else:
                                admitted = reader.approval.start.approved_admission
                                fact_evidence, count = "NOT_COMPLETED", None
                                if persisted == "COMPLETED":
                                    try:
                                        facts = reader.read()
                                        if len(facts) != 3:
                                            raise ValueError("incomplete Quick Ping Facts")
                                        fact_evidence, count = "VERIFIED", len(facts)
                                    except PermissionError:
                                        fact_evidence = "NOT_AUTHORIZED"
                                    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                        fact_evidence = "UNCONFIRMED"
                                task_read = {"status": "NOT_AUTHORIZED", "task": None} if fact_evidence == "NOT_AUTHORIZED" else {
                                    "status": "READ",
                                    "task": {
                                        "task_id": encode_id(admitted.task_id),
                                        "session_id": encode_id(admitted.session_id),
                                        "persisted_state": persisted,
                                        "fact_evidence": fact_evidence,
                                        "verified_facts": count,
                                    },
                                }
                    finally:
                        quick_ping_lock.release()
            direct_control=[]
            if runtime_admission is not None and quick_ping_application is not None:
                try:direct_control=[direct_quick_ping_control()]
                except (OSError,RuntimeError,ValueError,TypeError,sqlite3.DatabaseError):pass
            # Host-bound run identities remain distinct from Tasks primary
            # keys; attached shared task rows are returned separately.
            runs = []
            heartbeat_tasks = heartbeat_owner.run_snapshot() if configured["heartbeat"] else None
            if heartbeat_tasks is not None:
                runs.append({
                    "owner": "heartbeat",
                    "identity_origin": "HOST_BOUND_RUN",
                    "run_id": heartbeat_tasks["run_id"],
                    "session_id": None,
                    "tasks_binding": heartbeat_tasks["status"],
                    "tasks": heartbeat_tasks["tasks"],
                    **({"individual_stop_available":heartbeat_tasks["individual_stop_available"],"target":heartbeat_tasks["target"]} if "individual_stop_available" in heartbeat_tasks else {}),
                })
            if syslog_lock.acquire(blocking=False):
                try:
                    raw_scope = (
                        syslog_application.current_scope if type(syslog_application) is ProductRuntimeSyslog else
                        syslog_application_factory.grant.raw.scope if runtime_admission is None
                            and type(syslog_application_factory) is ProductSyslogFactory else None
                    )
                    if raw_scope is not None:
                        syslog_tasks = {"status": "NOT_STARTED", "tasks": []}
                        if syslog_application is not None:
                            try:
                                if type(syslog_application) is ProductRuntimeSyslog:
                                    rows, total = syslog_application.collection_tasks_preview()
                                else:
                                    rows = syslog_application.collection_tasks()
                                    total = len(rows)
                                syslog_tasks = {
                                    "status": "READ", "total_count": total,
                                    "tasks": [
                                        {**row, "task_id": encode_id(row["task_id"]),
                                         "session_id": encode_id(row["session_id"])}
                                        for row in rows
                                    ],
                                }
                            except (OSError, RuntimeError, TypeError, ValueError, KeyError):
                                syslog_tasks = {"status": "UNAVAILABLE", "tasks": []}
                        runs.append({
                            "owner": "syslog", "identity_origin": "HOST_BOUND_RUN",
                            "run_id": encode_id(raw_scope.run_id), "session_id": encode_id(raw_scope.session_id),
                            "tasks_binding": syslog_tasks["status"], "tasks": syslog_tasks["tasks"],
                            **({"tasks_total_count": syslog_tasks["total_count"],
                                "tasks_has_more": syslog_tasks["total_count"] > len(syslog_tasks["tasks"])}
                               if type(syslog_application) is ProductRuntimeSyslog and syslog_tasks["status"] == "READ" else {}),
                            **({"individual_stop_available":not syslog_application.shutdown_resources_released} if type(syslog_application) is ProductRuntimeSyslog else {}),
                        })
                finally:
                    syslog_lock.release()
            runtime_optical_tasks = runtime_optical.task_snapshot() if runtime_optical is not None else None
            if runtime_optical_tasks is not None:
                runs.append({
                    "owner": "fit_ap_optical",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": runtime_optical_tasks["session_id"],
                    "tasks_binding": runtime_optical_tasks["status"],
                    "tasks": runtime_optical_tasks["tasks"],
                })
            runtime_switch_tasks = runtime_switch_lldp.control_snapshot(collection_scheduler) if runtime_switch_lldp is not None else None
            if runtime_switch_tasks is not None:
                runs.append({
                    "owner": "switch_lldp",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": runtime_switch_tasks["session_id"],
                    "tasks_binding": runtime_switch_tasks["status"],
                    "tasks": runtime_switch_tasks["tasks"],
                })
            runtime_switch_port_tasks = runtime_switch_ports.control_snapshot(collection_scheduler) if runtime_switch_ports is not None else None
            if runtime_switch_port_tasks is not None:
                runs.append({
                    "owner": "switch_port_inventory",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": runtime_switch_port_tasks["session_id"],
                    "tasks_binding": runtime_switch_port_tasks["status"],
                    "tasks": runtime_switch_port_tasks["tasks"],
                })
            runtime_ac_resource_tasks = runtime_ac_resources.control_snapshot(collection_scheduler) if runtime_ac_resources is not None else None
            if runtime_ac_resource_tasks is not None:
                runs.append({
                    "owner": "ac_fit_ap_resources",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": runtime_ac_resource_tasks["session_id"],
                    "tasks_binding": runtime_ac_resource_tasks["status"],
                    "tasks": runtime_ac_resource_tasks["tasks"],
                })
            config_tasks = runtime_config_snapshot.control_snapshot(collection_scheduler) if runtime_config_snapshot is not None else None
            if config_tasks is not None:
                runs.append({
                    "owner": "config_snapshot", "identity_origin": "HOST_BOUND_SESSION", "run_id": None,
                    "session_id": config_tasks["session_id"], "tasks_binding": config_tasks["status"], "tasks": config_tasks["tasks"],
                })
            diagnostic_tasks = runtime_device_diagnostic.control_snapshot(collection_scheduler) if runtime_device_diagnostic is not None else None
            if diagnostic_tasks is not None:
                runs.append({
                    "owner": "device_diagnostic", "identity_origin": "HOST_BOUND_SESSION", "run_id": None,
                    "session_id": diagnostic_tasks["session_id"], "tasks_binding": diagnostic_tasks["status"], "tasks": diagnostic_tasks["tasks"],
                })
            mr_tasks = runtime_mr.control_snapshot(collection_scheduler) if runtime_mr is not None else (mr_mesh_owner.task_snapshot() if mr_mesh_owner is not None else None)
            if mr_tasks is not None:
                runs.append({
                    "owner": "mr_mesh_link",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": mr_tasks["session_id"],
                    "tasks_binding": mr_tasks["status"],
                    "tasks": mr_tasks["tasks"],
                })
            switch_history_tasks=switch_history_target=None
            if runtime_mr_switch is not None:
                with runtime_mr_switch._lock:
                    switch_history_tasks=runtime_mr_switch.control_snapshot(collection_scheduler)
                    switch_history_target=runtime_mr_switch.current_target()
            if switch_history_tasks is not None and switch_history_target is not None:
                runs.append({"owner":"mr_mesh_switch_history","identity_origin":"HOST_BOUND_SESSION","run_id":None,
                    "session_id":switch_history_tasks["session_id"],"tasks_binding":switch_history_tasks["status"],"tasks":switch_history_tasks["tasks"],
                    "selected_target": {"device_id":encode_id(switch_history_target[0]),"address_id":encode_id(switch_history_target[1])}})
            radio_tasks = (runtime_mr_radio_statistics.control_snapshot(collection_scheduler)
                           if runtime_mr_radio_statistics is not None else None)
            if radio_tasks is not None:
                runs.append({"owner": "mr_radio_statistics", "identity_origin": "HOST_BOUND_SESSION", "run_id": None,
                             "session_id": radio_tasks["session_id"], "tasks_binding": radio_tasks["status"],
                             "tasks": radio_tasks["tasks"]})
            channel_busy_tasks = runtime_mr_channel_busy.control_snapshot(collection_scheduler) if runtime_mr_channel_busy is not None else None
            if channel_busy_tasks is not None:
                runs.append({"owner":"mr_channel_busy","identity_origin":"HOST_BOUND_SESSION","run_id":None,
                    "session_id":channel_busy_tasks["session_id"],"tasks_binding":channel_busy_tasks["status"],"tasks":channel_busy_tasks["tasks"]})
            ac_tasks = runtime_ac.control_snapshot(collection_scheduler) if runtime_ac is not None else (ac_mesh_owner.task_snapshot() if ac_mesh_owner is not None else None)
            if ac_tasks is not None:
                runs.append({
                    "owner": "ac_mesh_link",
                    "identity_origin": "HOST_BOUND_SESSION",
                    "run_id": None,
                    "session_id": ac_tasks["session_id"],
                    "tasks_binding": ac_tasks["status"],
                    "tasks": ac_tasks["tasks"],
                })
            return {
                **observed,
                "quick_ping_task": task_read,
                "quick_ping_batch_tasks":direct_control+(runtime_quick_ping_batch.control_tasks() if runtime_quick_ping_batch is not None else []),
                "optical_tasks":runtime_optical.control_tasks(collection_scheduler) if runtime_optical is not None else [],
                "switch_port_tasks":runtime_switch_ports.control_tasks(collection_scheduler) if runtime_switch_ports is not None else [],
                **({"mesh_tasks":[task for owner in (runtime_mr,runtime_ac) if owner is not None
                              for task in owner.control_tasks(collection_scheduler)]} if runtime_mr is not None or runtime_ac is not None else {}),
                "heartbeat_batch_windows":runtime_heartbeat_batch.control_windows() if runtime_heartbeat_batch is not None else [],
                "other_runs": runs,
                "coverage": "CURRENT_HOST_BOUND_ONLY",
            }

        aggregate_start_lock = Lock()

        def mixed_finite_batches(response,site_id,requested_launch,targets,heartbeat_targets,*,
                                 plan_stop=None,resident_execution=None):
            """Reuse existing batch owners, with one shared scheduler slot each
            while independent devices overlap. Colliding Heartbeat device IDs
            wait for all selected Quick Ping addresses on that device to
            verify completion, or for the batch's final outcome.
            No queued duplicate-device ticket or deliberate 5s timeout."""
            wire={"targets":[{"device_id":str(t.device_id),"address_id":str(t.address_id)} for t in targets]}
            qp_devices=frozenset(t.device_id for t in targets)
            hb_devices=frozenset(t.device_id for t in heartbeat_targets)
            parallel=len(qp_devices|hb_devices)>1 and collection_scheduler.max_active==2
            def attempt_qp(peer_complete=None,on_device_complete=None):
                if quick_ping_stopping.is_set() or plan_stop is not None and plan_stop.is_set():return None
                try:
                    return run_quick_ping_batch(
                        response, site_id, requested_launch, wire, peer_complete=peer_complete, aggregate=True,
                        on_device_complete=on_device_complete, plan_stop=plan_stop, resident_execution=resident_execution,
                    )
                except (HTTPException,OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError):return None
            def attempt_hb(peer_complete=None,release_peer_slot=None,peer_device_ready=None,yield_peer_slot=None):
                if quick_ping_stopping.is_set() or plan_stop is not None and plan_stop.is_set():return None
                try:return runtime_heartbeat_batch.run(heartbeat_targets,
                    defer_devices=qp_devices&hb_devices if peer_complete is not None else frozenset(),
                    peer_complete=peer_complete,release_peer_slot=release_peer_slot,resident_execution=resident_execution,
                    **({"cancel_before_start":plan_stop,"connection_hold_stop":plan_stop} if plan_stop is not None else {}),
                    **({"peer_device_ready":peer_device_ready,"yield_peer_slot":yield_peer_slot} if peer_device_ready is not None else {}))
                except (HTTPException,OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError):return None
            if not parallel:
                qp=attempt_qp()
                return qp,attempt_hb()
            qp_finished,hb_slot_released,hb_finished=Event(),Event(),Event()
            qp_device_complete={device:Event() for device in qp_devices&hb_devices}
            peer_state_lock=Lock()
            def release_qp_device(device):
                released=qp_device_complete.get(device)
                if released is not None:
                    with peer_state_lock:
                        released.set()
                        if not hb_finished.is_set():hb_slot_released.clear()
            def peer_device_ready(device):
                proof=qp_device_complete.get(device)
                return proof is not None and proof.is_set()
            def yield_hb_slot(waiting_devices):
                with peer_state_lock:
                    # Recheck under the same lock as the per-device completion
                    # signal; do not hand the slot back after a new exact peer
                    # becomes eligible.
                    if not any(peer_device_ready(device) for device in waiting_devices):
                        hb_slot_released.set()
            outcome=[]
            def heartbeat_worker():
                try:outcome.append(attempt_hb(qp_finished,hb_slot_released,peer_device_ready,yield_hb_slot))
                finally:
                    with peer_state_lock:
                        hb_finished.set()
                        hb_slot_released.set()
            worker=Thread(target=heartbeat_worker,name="native-unattended-hb-batch-coordinator",daemon=True)
            try:worker.start()
            except (RuntimeError,OSError):
                qp=attempt_qp()
                return qp,attempt_hb()
            try:qp=attempt_qp(hb_slot_released,release_qp_device)
            finally:
                # Never leave a background owner behind the aggregate
                # request/cycle lifetime, including stop and error paths.
                qp_finished.set()
                worker.join()
            return qp,outcome[0] if outcome else None

        def resident_plan_selection(targets, heartbeat, heartbeat_targets, mesh_targets, syslog_revision, period, ac_targets,
                                    *, switch_targets, switch_endpoints, optical_targets, ac_mesh_targets, mr_radio_targets):
            syslog_only = syslog_revision is not None and not (
                targets or heartbeat or heartbeat_targets or mesh_targets or ac_targets or switch_targets
                or optical_targets or ac_mesh_targets or mr_radio_targets
            )
            if (runtime_admission is None or (period is None and not syslog_only)
                    or (switch_targets and switch_endpoints is None)):
                return None
            from netconsole.backend.v2_unattended_plan import ac_plan_target
            from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, SWITCH_PLAN_FIELD, plan_digest
            from netconsole.repositories.v2_persistent_unattended_plan import (
                read_unattended_plan, read_unattended_plan_generation,
            )

            selected_plan = {
                "site_id": site.site_id,
                "syslog_enabled": syslog_revision is not None,
                "period_seconds": period,
                "quick_ping": [{"device_id": target.device_id, "address_id": target.address_id}
                                for target in targets],
                "heartbeat": ([{"device_id": heartbeat[0], "address_id": heartbeat[1]}]
                               if heartbeat is not None else []) +
                              [{"device_id": target.device_id, "address_id": target.address_id}
                               for target in heartbeat_targets],
                "mr_mesh_link": [{"device_id": target.device_id, "address_id": target.address_id}
                                   for target in mesh_targets],
            }
            if ac_targets:
                selected_plan[AC_PLAN_FIELD] = [ac_plan_target(target) for target in ac_targets]
            if switch_targets:
                selected_plan[SWITCH_PLAN_FIELD] = [
                    {"operation": operation, "device_id": device, "address_id": address, "role": role, "address": ip}
                    for operation, device, address in switch_targets
                    for role, ip in (switch_endpoints[device, address],)
                ]
            if optical_targets:
                selected_plan[OPTICAL_PLAN_FIELD] = list(optical_targets)
            if ac_mesh_targets:
                selected_plan[AC_MESH_PLAN_FIELD] = list(ac_mesh_targets)
            if mr_radio_targets:
                selected_plan[MR_RADIO_PLAN_FIELD] = list(mr_radio_targets)
            with runtime_admission.hold_site() as (selected_site, _, __), selected_site.transaction_guard():
                saved_plan = read_unattended_plan(selected_site)
                plan_generation = read_unattended_plan_generation(selected_site)
            if saved_plan is None or plan_digest(saved_plan) != plan_digest(selected_plan):
                return None
            with runtime_admission.hold_site() as (selected_site, _, __), runtime_admission.hold_local_source(selected_site) as source:
                return selected_plan, source.source_id, source.generation_id, plan_generation

        # A superseded Catalog can drain its own resources, but cannot revoke
        # the successor's persistent intent.
        resident_cycle_launch_id = None

        def start_unattended_plan(response, site_id, requested_launch, targets, heartbeat, heartbeat_targets, mesh_targets,
                                  syslog_revision, period, *, ac_targets=(), switch_targets=(), switch_endpoints=None,
                                  optical_targets=(), ac_mesh_targets=(), mr_radio_targets=(), resident_recovery=None, resident_review=None):
            """Use existing admitted owners; never launch a duplicate scheduler or hidden test route."""
            nonlocal aggregate_quick_ping_selected, aggregate_heartbeat_selected, aggregate_single_heartbeat_selected,aggregate_mesh_selected
            nonlocal aggregate_pending_heartbeat_run_id
            nonlocal aggregate_mesh_cycle_id, aggregate_switch_cycle
            nonlocal live_plan_device_ids
            nonlocal aggregate_ac_cycle_owner, aggregate_ac_batch_id
            nonlocal cycle_syslog_scope,cycle_syslog_external
            nonlocal resident_cycle_launch_id, resident_recovery_fault, resident_uncertain_prior
            nonlocal resident_dedicated_owners
            dedicated_owners = tuple(name for name, selection in (
                ("fit_ap_optical", optical_targets), ("ac_mesh_link", ac_mesh_targets),
                (MR_RADIO_PLAN_FIELD, mr_radio_targets),
            ) if selection)
            with quick_ping_scope_lock:
                if (runtime_admission is None or quick_ping_stopping.is_set()
                        or unattended_cycles.reserved or aggregate_switch_cycle is not None
                        or runtime_plan_write.locked() or ((heartbeat is not None or heartbeat_targets) and (runtime_heartbeat_request.locked() or runtime_heartbeat_stop_request.locked()))
                        or not aggregate_start_lock.acquire(blocking=False)):
                    raise HTTPException(409, "unattended start unavailable or already pending", headers=_NO_STORE)
                aggregate_quick_ping_selected = bool(targets)
                aggregate_heartbeat_selected = heartbeat is not None or bool(heartbeat_targets)
                aggregate_single_heartbeat_selected = period is not None and heartbeat is not None
                aggregate_pending_heartbeat_run_id = None
                aggregate_mesh_selected=bool(mesh_targets)
                aggregate_mesh_cycle_id = None
                aggregate_ac_cycle_owner = None
                aggregate_ac_batch_id = None
                if resident_recovery is None and resident_cycle_launch_id is None:
                    resident_dedicated_owners = dedicated_owners
            ac_cycle_owner = object() if ac_targets else None
            ac_cycle_started = False
            switch_cycle = None
            retained = None
            resident_intent = None
            failed_generation = None
            try:
                if quick_ping_stopping.is_set() or not site.active() or unattended_cycles.reserved:
                    raise HTTPException(409, "unattended launch is stopping or continuation already active", headers=_NO_STORE)
                if resident_recovery_fault == _RESIDENT_JOURNAL_READ_UNCONFIRMED:
                    raise HTTPException(503, "resident unattended lifecycle is unconfirmed", headers=_NO_STORE)
                try:
                    selected_resident = resident_plan_selection(
                        targets, heartbeat, heartbeat_targets, mesh_targets, syslog_revision, period, ac_targets,
                        switch_targets=switch_targets, switch_endpoints=switch_endpoints,
                        optical_targets=optical_targets, ac_mesh_targets=ac_mesh_targets, mr_radio_targets=mr_radio_targets,
                    )
                    pending_resident_mesh = mesh_targets and (
                        resident_cycle_launch_id is not None or resident_stop_pending is not None
                    )
                    latest_resident = (runtime_admission.read_resident_plan_intent()
                                       if selected_resident is not None or ac_targets or switch_targets or pending_resident_mesh
                                       or dedicated_owners
                                       or resident_uncertain_prior is not None or resident_recovery_fault in {
                                           "RESIDENT_SWITCH_RECOVERY_BLOCKED", "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED",
                                       } else None)
                    terminal_resident = (runtime_admission.read_resident_plan_intent(include_revoked=True)
                                         if selected_resident is not None and latest_resident is None else None)
                except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                    raise HTTPException(503, "resident unattended lifecycle is unconfirmed", headers=_NO_STORE) from None
                if dedicated_owners and selected_resident is None:
                    raise HTTPException(409, "save and review the exact resident capture plan before starting", headers=_NO_STORE)
                if terminal_resident is not None and terminal_resident.action != "REVOKED":
                    raise HTTPException(409, "resident unattended lifecycle requires confirmed stop", headers=_NO_STORE)
                if resident_review is not None:
                    if selected_resident is None:
                        raise HTTPException(409, "resident plan changed before admission", headers=_NO_STORE)
                    try:
                        with runtime_admission.hold_site() as (current, _, __), current.transaction_guard():
                            current_review = resident_action_token(
                                current, selected_resident[0], selected_resident[3], terminal_resident,
                            )
                    except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                        raise HTTPException(503, "resident plan approval could not be verified", headers=_NO_STORE) from None
                    if resident_review != current_review:
                        raise HTTPException(409, "resident plan changed before admission", headers=_NO_STORE)
                elif (terminal_resident is not None and terminal_resident.stop_reason == "PAUSE"
                      and terminal_resident.plan_generation == selected_resident[3]):
                    raise HTTPException(409, "resume the explicitly paused resident plan", headers=_NO_STORE)
                if resident_recovery is not None:
                    if (selected_resident is None or latest_resident is None
                            or latest_resident.record_sha256 != resident_recovery.record_sha256
                            or selected_resident != (latest_resident.plan, latest_resident.source_id,
                                                     latest_resident.generation_id, latest_resident.plan_generation)
                            or not latest_resident.can_recover_in(runtime_admission.launch_id)):
                        raise HTTPException(409, "resident unattended recovery scope changed", headers=_NO_STORE)
                elif latest_resident is not None:
                    raise HTTPException(409, "resident unattended lifecycle requires confirmed stop", headers=_NO_STORE)
                mixed_dedicated = False
                if selected_resident is not None:
                    from netconsole.backend.v2_unattended_plan import require_distinct_mixed_plan_resources
                    from netconsole.core.v2_unattended_plan_contract import is_combined_dedicated_plan

                    try:
                        require_distinct_mixed_plan_resources(selected_resident[0])
                    except ValueError as exc:
                        raise HTTPException(409, str(exc), headers=_NO_STORE) from None
                    mixed_dedicated = is_combined_dedicated_plan(selected_resident[0])
                if targets and runtime_quick_ping_request.locked():
                    raise HTTPException(409, "Quick Ping owner is already admitted", headers=_NO_STORE)
                if collection_resources.status()["action"] in {"STOP_CAPTURE", "HOLD_NEW_CAPTURE"}:
                    raise HTTPException(503, "new unattended capture paused by disk safety budget", headers=_NO_STORE)
                if runtime_admission.local_source_state() != "READY":
                    raise HTTPException(403, "initialize current local collector source first", headers=_NO_STORE)
                if ac_targets and (runtime_ac_resources is None or runtime_ac_resources.batch is None):
                    raise HTTPException(409, "AC resource owner unavailable", headers=_NO_STORE)
                # No allocations or native process/socket starts occur until
                # every selected target, saved settings and owner readiness
                # have passed preflight. Individual owner starts still
                # independently revalidate current authority afterwards.
                try:
                    selected_live_targets = {}
                    resident_mr_targets = None
                    ac_mesh_cycle_targets = ()
                    mr_radio_cycle = None
                    radio_target = None
                    def preview(kind, device, address):
                        selected = runtime_admission.preview_target(device,address)
                        selected_live_targets[(kind,device,address)] = {"kind":kind,"device_id":encode_id(device),
                            "address_id":encode_id(address),"role":selected.role,"address":selected.address}
                        return selected
                    for target in targets:
                        preview("QUICK_PING",target.device_id,target.address_id)
                    if heartbeat is not None:
                        preview("HEARTBEAT",*heartbeat)
                    for hb_target in heartbeat_targets:
                        preview("HEARTBEAT",hb_target.device_id,hb_target.address_id)
                    if optical_targets:
                        preflight_optical = getattr(app.state, "preflight_resident_optical", None)
                        if preflight_optical is None or runtime_optical is None:
                            raise PermissionError("trackside optical parent owner unavailable")
                        runtime_optical.require_ground_admission()
                        with runtime_admission.hold_site() as (selected_site, _, __):
                            app.state.require_resident_optical_parent_admission(selected_site)
                            preflight_optical(selected_site, optical_targets)
                    if ac_mesh_targets:
                        from netconsole.backend.v2_product_mesh_cycle import MeshCycleTarget
                        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore

                        if (runtime_ac is None or runtime_ac.cycle is None or runtime_ac.cycle.active
                                or not drain_confirmed(lambda: runtime_ac.cycle.shutdown_drained)):
                            raise PermissionError("AC Mesh-Link cycle owner unavailable")
                        store = ProductSshCredentialStore(runtime_admission)
                        for row in ac_mesh_targets:
                            device, address_id, role, address = (row[key] for key in (
                                "device_id", "address_id", "role", "address",
                            ))
                            selected = runtime_admission.preview_target(device, address_id)
                            credential = store.status(device, address_id)
                            if ((selected.kind, selected.role, selected.address) != ("ac", role, address)
                                    or (credential["configured"], credential["unreadable"], credential["role"],
                                        credential["address"]) != (True, False, role, address)):
                                raise PermissionError("resident AC Mesh-Link endpoint or credential changed")
                        ac_mesh_cycle_targets = tuple(MeshCycleTarget(
                            str(row["device_id"]), str(row["address_id"]), row["role"], row["address"],
                        ) for row in ac_mesh_targets)
                    if mr_radio_targets:
                        from netconsole.backend.v2_product_mesh_cycle import MeshCycleTarget
                        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore

                        if runtime_mr_radio_statistics is not None:
                            mr_radio_cycle = runtime_mr_radio_statistics.cycle
                        if (mr_radio_cycle is None or mr_radio_cycle.active
                                or not drain_confirmed(lambda: mr_radio_cycle.shutdown_drained)):
                            raise PermissionError("MR radio cycle owner unavailable")
                        row, = mr_radio_targets
                        device, address_id = row["device_id"], row["address_id"]
                        selected = preview("MR_RADIO_STATISTICS", device, address_id)
                        credential = ProductSshCredentialStore(runtime_admission).status(device, address_id)
                        if ((selected.kind, selected.role, selected.address) != ("mr", row["role"], row["address"])
                                or (credential["configured"], credential["unreadable"], credential["role"],
                                    credential["address"]) != (True, False, row["role"], row["address"])):
                            raise PermissionError("resident MR radio endpoint or credential changed")
                        radio_target = MeshCycleTarget(str(device), str(address_id), selected.role, selected.address, row["radio"])
                    if mesh_targets:
                        from netconsole.backend.v2_product_mesh_cycle import MeshCycleTarget

                        cycle_targets = []
                        for target in mesh_targets:
                            selected = preview("MR_MESH_LINK", target.device_id, target.address_id)
                            if selected.kind != "mr":
                                raise PermissionError("MR Mesh cycle requires an exact MR endpoint")
                            cycle_targets.append(MeshCycleTarget(
                                str(target.device_id), str(target.address_id), selected.role, selected.address,
                            ))
                        cycle_targets = tuple(cycle_targets)
                        if selected_resident is not None:
                            from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore

                            store = ProductSshCredentialStore(runtime_admission)
                            resident_mr_targets = []
                            for target in cycle_targets:
                                device_id, address_id = int(target.device_id), int(target.address_id)
                                status = store.status(device_id, address_id)
                                if (status["configured"], status["unreadable"], status["role"], status["address"]) != (
                                    True, False, target.role, target.address,
                                ):
                                    raise PermissionError("resident MR cycle saved credential unavailable")
                                resident_mr_targets.append({"device_id": device_id, "address_id": address_id,
                                                            "role": target.role, "address": target.address})
                            if resident_recovery is not None and resident_mr_targets != resident_recovery.mr_cycle["targets"]:
                                raise PermissionError("resident MR cycle endpoint changed since activation")
                    if ac_targets:
                        runtime_ac_resources.reserve_cycle(ac_cycle_owner, ac_targets)
                        with quick_ping_scope_lock:
                            aggregate_ac_cycle_owner = ac_cycle_owner
                    if syslog_revision is not None:
                        with runtime_admission.hold_site() as (selected_site, _, __), selected_site.transaction_guard():
                            address, port, tcp, udp = read_native_syslog_listener_settings(selected_site)
                            config = SyslogListenerConfig(address, port, tcp, udp)
                            if syslog_listener_revision(selected_site.site_id, config) != syslog_revision:
                                raise ValueError("saved Syslog configuration changed")
                except PermissionError:
                    raise HTTPException(403, "unattended selected target unavailable", headers=_NO_STORE) from None
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    raise HTTPException(409, "unattended selected configuration unavailable", headers=_NO_STORE) from None
                if targets:
                    with quick_ping_lock:
                        if runtime_quick_ping_batch.busy or quick_ping_application is not None or runtime_quick_ping_request.locked():
                            raise HTTPException(409, "Quick Ping owner is already admitted", headers=_NO_STORE)
                if (heartbeat is not None or heartbeat_targets) and (runtime_heartbeat_batch.busy or heartbeat_owner.status()["drained"] is not True):
                    raise HTTPException(409, "Heartbeat owner is already admitted", headers=_NO_STORE)
                if mesh_targets and (runtime_mr is None or runtime_mr.cycle is None or runtime_mr.cycle.active
                                     or not drain_confirmed(lambda:runtime_mr.cycle.shutdown_drained)):
                    raise HTTPException(409,"MR Mesh cycle owner is already admitted or unconfirmed",headers=_NO_STORE)
                retained_instance = retained_scope = None

                def verified_live_syslog(application):
                    # Check the saved listener, exact native resources and
                    # healthy Raw writer without opening or replacing a run.
                    if (type(application) is not ProductRuntimeSyslog or application.shutdown_resources_released
                            or application.current_scope is None or application.current_scope.site_id != site.site_id
                            or application.saved_revision != syslog_revision or application.saved_listener != config):
                        return None
                    try:
                        actual = (
                            (config.tcp_enabled, _syslog_address(application.tcp_address)),
                            (config.udp_enabled, _syslog_address(application.udp_address)),
                        )
                        # Ingress can retire a socket while its peer stays live.
                        # Read the resulting state after the socket addresses.
                        state = application.state
                        if (state not in {"RUNNING", "PARTIAL"} or application.storage_snapshot.get("closed") is not False
                                or application.loss_snapshot.get("failure_code")):
                            return None
                    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                        return None
                    expected = {"host":config.address,"port":config.port}
                    if any(address is not None and (not enabled or address != expected) for enabled,address in actual):
                        return None
                    live = sum(address is not None for _,address in actual)
                    if not live or (state == "RUNNING" and live != sum(enabled for enabled,_ in actual)):
                        return None
                    return "RETAINED" if state == "RUNNING" else "RETAINED_PARTIAL"

                if syslog_revision is not None:
                    with syslog_lock:
                        if syslog_application is not None and not syslog_application.shutdown_resources_released:
                            if (mixed_dedicated or not (targets or heartbeat is not None or heartbeat_targets
                                     or mesh_targets or ac_targets or switch_targets)
                                    or verified_live_syslog(syslog_application) is None):
                                raise HTTPException(409, "Syslog owner is already admitted or unconfirmed", headers=_NO_STORE)
                            retained_instance,retained_scope=syslog_application,syslog_application.current_scope

                if switch_targets:
                    try:
                        switch_cycle = reserve_ground_switch_cycle(
                            switch_collection_service, runtime_admission, switch_targets, expected_endpoints=switch_endpoints,
                        )
                        with quick_ping_scope_lock:
                            aggregate_switch_cycle = switch_cycle
                    except PermissionError:
                        raise HTTPException(403, "unattended selected target unavailable", headers=_NO_STORE) from None
                    except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                        raise HTTPException(409, "unattended selected configuration unavailable", headers=_NO_STORE) from None

                # Bind the verified listener before publishing any cycle admission.
                with syslog_lock:
                    cycle_syslog_scope = None
                    cycle_syslog_external = False
                    if retained_scope is not None:
                        if (syslog_application is retained_instance and syslog_application.current_scope == retained_scope
                                and not syslog_stopping.is_set() and not quick_ping_stopping.is_set()):
                            retained = verified_live_syslog(syslog_application)
                        if retained is None:
                            raise HTTPException(409, "existing Syslog owner changed before resuming selected finite capture", headers=_NO_STORE)
                        if period is not None and heartbeat is None:
                            if ground_syslog_scope == (retained_instance, retained_scope):
                                cycle_syslog_scope = ground_syslog_scope
                            else:
                                if resident_recovery is not None and is_unattended_switch_syslog_plan(resident_recovery.plan):
                                    raise HTTPException(409, "resident Switch and Syslog requires its own listener", headers=_NO_STORE)
                                cycle_syslog_external = True

                with live_targets_lock:
                    if quick_ping_stopping.is_set() or not site.active():
                        raise HTTPException(409, "unattended launch stopped during preflight", headers=_NO_STORE)
                    live_targets.clear()
                    live_targets.update(selected_live_targets)
                    live_plan_device_ids = frozenset(
                        {device for _, device, _ in selected_live_targets}
                        | {device for _, device, _ in switch_targets}
                        | {int(target.ac_id) for target in ac_targets}
                        | {row["device_id"] for row in (*optical_targets, *ac_mesh_targets)}
                        | {row["ac_id"] for row in optical_targets}
                    )

                if selected_resident is not None:
                    # A preflight refusal must leave the prior ACTIVE intent
                    # available for the next launch to recover.
                    pending_action = "RECOVERY_CLAIM" if resident_recovery is not None else "START_PENDING"
                    if switch_cycle is not None or dedicated_owners:
                        # The exact intent may have reached disk before its publication readback failed.
                        resident_cycle_launch_id = runtime_admission.launch_id
                    try:
                        resident_intent = runtime_admission.append_resident_plan_event(
                            pending_action, plan=selected_resident[0], syslog_revision=syslog_revision,
                            source_id=selected_resident[1], generation_id=selected_resident[2], prior=resident_recovery,
                            **({"plan_generation": selected_resident[3]} if selected_resident[3] != 1 else {}),
                            **({"mr_targets": resident_mr_targets} if resident_mr_targets is not None else {}),
                            **({"switch_cycle_id": switch_cycle.cycle_id} if switch_cycle is not None else {}),
                        )
                        resident_cycle_launch_id = resident_intent.launch_id
                    except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                        has_probes = bool(targets or heartbeat or heartbeat_targets)
                        mixed_syslog_probes = syslog_revision is not None and period is not None and has_probes
                        if (resident_recovery is not None and not switch_targets
                                and (ac_targets or has_probes or resident_mr_targets is not None or dedicated_owners)):
                            # Either the prior intent or our new claim can be the latest durable event.
                            resident_uncertain_prior = resident_recovery
                            resident_cycle_launch_id = runtime_admission.launch_id
                            resident_recovery_fault = ("RESIDENT_MR_RECOVERY_UNCONFIRMED"
                                                       if resident_mr_targets is not None and not mixed_syslog_probes
                                                       else "RESIDENT_ADMISSION_UNCONFIRMED")
                        if dedicated_owners and resident_recovery is None:
                            resident_recovery_fault = _RESIDENT_JOURNAL_READ_UNCONFIRMED
                        if switch_cycle is not None:
                            # A failed claim write may leave either the predecessor or its successor as owner.
                            try:
                                latest = runtime_admission.read_resident_plan_intent()
                            except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                                resident_uncertain_prior = resident_recovery
                                resident_recovery_fault = "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED"
                            else:
                                if latest is None:
                                    resident_cycle_launch_id = None
                                else:
                                    if latest == resident_recovery:
                                        resident_cycle_launch_id = resident_recovery.launch_id
                                    resident_recovery_fault = "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED"
                        raise HTTPException(409, "resident unattended admission could not be confirmed", headers=_NO_STORE) from None

                mesh_cycle_result=None
                mesh_cycle_id = None
                if mesh_targets:
                    resident_mr_cycle = resident_intent.mr_cycle if resident_intent is not None else None
                    mesh_cycle_id = resident_mr_cycle["cycle_id"] if resident_mr_cycle is not None else token_hex(16)
                    # A partial worker start can publish this ID before raising.
                    aggregate_mesh_cycle_id = mesh_cycle_id
                    mesh_cycle_result = {"owner": "mr_mesh_link", "status": "QUEUED", "cycle_id": mesh_cycle_id}
                    try:
                        if resident_mr_cycle is None:
                            runtime_mr.cycle.start(mesh_cycle_id, cycle_targets, period, stop_group_on_failure=True)
                    except (OSError,RuntimeError,TypeError,ValueError,PermissionError):
                        mesh_cycle_result["status"] = "UNCONFIRMED"

                heartbeat_collides = heartbeat is not None and any(target.device_id==heartbeat[0] for target in targets)
                results = []
                if mesh_cycle_result is not None:results.append(mesh_cycle_result)
                def attempt(name, action):
                    # A failure in a later owner never hides earlier admitted
                    # work; explicit status and aggregate drain remain usable.
                    if quick_ping_stopping.is_set():
                        results.append({"owner": name, "status": "NOT_STARTED"})
                        return
                    try:
                        result = action()
                        result_state = result.get("state", result.get("status"))
                        accepted = result_state in {"running", "completed", "RUNNING", "COMPLETED"}
                        state = ("PARTIAL" if result_state in {"partial", "PARTIAL"} else
                                 "CANCELLED" if result_state in {"cancelled", "CANCELLED"} else
                                 "ACCEPTED" if accepted else "UNCONFIRMED")
                        results.append({"owner": name, "status": state})
                    except (HTTPException, OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                        results.append({"owner": name, "status": "UNCONFIRMED"})

                if retained is not None:
                    results.append({"owner": "syslog", "status": retained})

                def start_saved_syslog():
                    nonlocal ground_syslog_scope,cycle_syslog_scope,ground_syslog_archive_confirmed,ground_syslog_stop_requested
                    nonlocal resident_syslog_only_scope
                    from netconsole.backend.v2_product_runtime_resident_plan import (
                        _uses_bound_syslog_listener, bind_resident_pending_syslog,
                    )

                    with syslog_application_for(response, site_id, requested_launch) as application:
                        application.refresh_idle_config()
                        if application.saved_revision != syslog_revision:
                            raise ValueError("saved Syslog configuration changed before start")
                        if not application.shutdown_resources_released:
                            raise ValueError("another Syslog run was admitted before Ground")
                        previous=application.current_scope
                        try:
                            if resident_intent is not None and _uses_bound_syslog_listener(resident_intent.plan):
                                def bind_listener(run_id):
                                    bind_resident_pending_syslog(runtime_admission, resident_intent, run_id)

                                _syslog_address(application.reopen(bind_before_start=bind_listener))
                            else:
                                _syslog_address(application.reopen())
                            return syslog_status(application)
                        finally:
                            # Only this explicit Ground start may acquire
                            # ownership. Even a partially failed native start
                            # can leave an exact Raw owner to drain.
                            current=application.current_scope
                            if current is not None and current!=previous:
                                ground_syslog_scope=(application,current)
                                ground_syslog_archive_confirmed=None
                                ground_syslog_stop_requested=None
                                if resident_intent is not None and period is None:
                                    resident_syslog_only_scope = ground_syslog_scope
                                if period is not None and heartbeat is None:
                                    cycle_syslog_scope=ground_syslog_scope

                resident_active = None

                def append_resident_active(*, switch_syslog_run_id=None):
                    return runtime_admission.append_resident_plan_event(
                        "ACTIVE", plan=resident_intent.plan, syslog_revision=resident_intent.syslog_revision,
                        source_id=resident_intent.source_id, generation_id=resident_intent.generation_id,
                        prior=resident_intent, switch_syslog_run_id=switch_syslog_run_id,
                    )

                def activate_resident_intent():
                    nonlocal resident_active
                    successful = any(result["status"] in {"QUEUED", "ACCEPTED", "RETAINED", "RETAINED_PARTIAL", "PARTIAL"}
                                     for result in results)
                    uncertain = any(result["status"] == "UNCONFIRMED" for result in results)
                    if not successful or uncertain:
                        return False
                    try:
                        from netconsole.backend.v2_product_runtime_resident_plan import _is_mixed_syslog_probe_plan

                        owns_listener = (mixed_dedicated and syslog_revision is not None
                                         or is_unattended_switch_syslog_plan(resident_intent.plan) and not cycle_syslog_external
                                         or _is_mixed_syslog_probe_plan(resident_intent.plan) and retained_scope is None)
                        if owns_listener:
                            with syslog_lock:
                                if ground_syslog_scope is None:
                                    raise PermissionError("resident plan lacks its exact owned Syslog listener")
                                application, scope = ground_syslog_scope
                                if (application is not syslog_application or application.current_scope != scope
                                        or syslog_stopping.is_set() or verified_live_syslog(application) is None
                                        or (scope.session_id, scope.raw_stream_id) != (scope.run_id, scope.run_id)):
                                    raise PermissionError("resident Syslog listener changed before activation")
                                resident_active = append_resident_active(switch_syslog_run_id=scope.run_id)
                        else:
                            resident_active = append_resident_active()
                    except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                        results.append({"owner": "resident_plan", "status": "UNCONFIRMED"})
                        return False
                    return True

                if period is not None:
                    # Start the saved listener only once. Its actual Raw
                    # owner remains live while finite sibling windows renew.
                    syslog_start_unconfirmed = False
                    if syslog_revision is not None and retained_scope is None:
                        attempt("syslog", start_saved_syslog)
                        syslog_start_unconfirmed = results[-1]["status"] not in {"ACCEPTED", "PARTIAL"}
                    expected_syslog = ((retained_instance, retained_scope) if retained_scope is not None
                                       else ground_syslog_scope if syslog_revision is not None else None)

                    def syslog_runtime_fault():
                        if syslog_revision is None:
                            return None
                        with syslog_lock:
                            if expected_syslog is not None:
                                application, expected_scope = expected_syslog
                                if (syslog_application is application and application.current_scope == expected_scope
                                        and not syslog_stopping.is_set() and verified_live_syslog(application) is not None):
                                    return None
                        return "SYSLOG_RUNTIME_UNCONFIRMED"

                    wire_targets = {"targets": [{"device_id":str(target.device_id),"address_id":str(target.address_id)}
                                                for target in targets]}

                    single_heartbeat_cycle = (heartbeat is not None and not targets and not heartbeat_targets
                                              and syslog_revision is None)
                    plan_stop = Event() if heartbeat is None or single_heartbeat_cycle else None
                    round_stop = plan_stop if plan_stop is not None else quick_ping_stopping

                    def round_stopping():
                        return quick_ping_stopping.is_set() or plan_stop is not None and plan_stop.is_set()

                    expected_mesh_cycle = mesh_cycle_result.get("cycle_id") if mesh_cycle_result is not None else None
                    mesh_only_plan = bool(mesh_targets) and not (
                        targets or heartbeat is not None or heartbeat_targets or ac_targets or switch_targets or dedicated_owners
                    )

                    def selected_mesh_members():
                        if expected_mesh_cycle is None:
                            return ()
                        cycle = runtime_mr.cycle.snapshot()
                        if cycle["cycle_id"] != expected_mesh_cycle:
                            return ()
                        members = cycle.get("members", (cycle,))
                        if len(members) != len(cycle_targets):
                            return ()
                        for member, target in zip(members, cycle_targets, strict=True):
                            if (member["cycle_id"] != expected_mesh_cycle
                                    or member["target"] != {"device_id": target.device_id, "address_id": target.address_id,
                                                            "role": target.role, "address": target.address}):
                                return ()
                        return members

                    def stop_mesh_cycle():
                        if mesh_cycle_id is not None:
                            runtime_mr.cycle.stop_if_current(mesh_cycle_id)

                    def stop_native_mesh_cycles():
                        stop_mesh_cycle()
                        if ac_mesh_targets:
                            runtime_ac.cycle.stop_if_current(resident_intent.ac_mesh_cycle_id)
                        if mr_radio_cycle is not None:
                            mr_radio_cycle.stop_if_current(resident_intent.mr_radio_cycle_id)

                    def mesh_members_fault(members):
                        if members and all(member["active"] and member["state"] != "stopping"
                                           and (member["last"] is None or member["last"]["outcome"] == "OBSERVED")
                                           for member in members):
                            return None
                        return "MR_MESH_ROUND_INCOMPLETE"

                    def completed_mesh_rounds(members):
                        # A non-observed terminal round is outside the verified prefix.
                        return min((member["rounds_completed"] - int(
                            member["last"] is not None and member["last"]["outcome"] != "OBSERVED"
                        ) for member in members), default=0)

                    verified_mixed_mr_rounds = 0
                    verified_mixed_ac_mesh_rounds = 0

                    def confirm_mixed_mr_round():
                        nonlocal verified_mixed_mr_rounds
                        while not round_stopping():
                            members = selected_mesh_members()
                            fault = mesh_members_fault(members)
                            if fault is not None:
                                return fault
                            if completed_mesh_rounds(members) > verified_mixed_mr_rounds:
                                verified_mixed_mr_rounds += 1
                                return None
                            (plan_stop if plan_stop is not None else quick_ping_stopping).wait(.1)
                        return None

                    def mesh_cycle_fault():
                        fault = mesh_members_fault(selected_mesh_members())
                        if fault is not None:
                            stop_mesh_cycle()
                        return fault

                    def selected_ac_mesh_members():
                        cycle = runtime_ac.cycle.snapshot()
                        cycle_id = resident_intent.ac_mesh_cycle_id
                        members = cycle.get("members", (cycle,))
                        if cycle["cycle_id"] != cycle_id or len(members) != len(ac_mesh_cycle_targets):
                            return ()
                        for member, target in zip(members, ac_mesh_cycle_targets, strict=True):
                            if (member["cycle_id"] != cycle_id or member["target"] != {
                                "device_id": target.device_id, "address_id": target.address_id,
                                "role": target.role, "address": target.address,
                            }):
                                return ()
                        return members

                    def confirm_mixed_ac_mesh_round():
                        nonlocal verified_mixed_ac_mesh_rounds
                        while not round_stopping():
                            members = selected_ac_mesh_members()
                            if mesh_members_fault(members) is not None:
                                return "AC_MESH_ROUND_INCOMPLETE"
                            if completed_mesh_rounds(members) > verified_mixed_ac_mesh_rounds:
                                verified_mixed_ac_mesh_rounds += 1
                                return None
                            plan_stop.wait(.1)
                        return None

                    def round_admission_fault():
                        if round_stopping() or not site.active():
                            return "LEASE_ENDED"
                        pressure = collection_scheduler.resource_pressure()
                        if not pressure.may_start_capture and not pressure.connection_limited:
                            return "RESOURCE_HOLD"
                        if runtime_admission.local_source_state() != "READY":
                            return "SOURCE_UNAVAILABLE"
                        return None

                    def run_ac_resource_round(batch_id, *, bind_switch_round):
                        nonlocal aggregate_ac_batch_id
                        batch = runtime_ac_resources.batch
                        try:
                            with quick_ping_scope_lock:
                                if round_stopping():
                                    return "CANCELLED"
                                if bind_switch_round:
                                    switch_cycle.begin_ac_round(batch_id, activation_sha256=resident_active.record_sha256)
                                try:
                                    runtime_ac_resources.start_batch(
                                        batch_id, ac_targets, cycle_owner=ac_cycle_owner, resident=resident_active,
                                    )
                                finally:
                                    # A failed worker start can still publish the exact batch.
                                    if batch.snapshot(summary=True)["batch_id"] == batch_id:
                                        aggregate_ac_batch_id = batch_id
                            while not round_stopping():
                                state = batch.snapshot(summary=True, group=batch_id)["status"]
                                if state == "completed":
                                    rows = batch.snapshot(group=batch_id)["items"]
                                    observed = len(rows) == len(ac_targets) and all(row["state"] == "observed" for row in rows)
                                    return "COMPLETED" if observed else "PARTIAL"
                                if state not in {"preflight", "running"}:
                                    return {"partial": "PARTIAL", "cancelled": "CANCELLED"}.get(state, "UNCONFIRMED")
                                plan_stop.wait(.1)
                            return "CANCELLED"
                        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                            return "UNCONFIRMED"

                    def optical_round():
                        try:
                            parent = app.state.run_resident_optical(
                                resident_active, unattended_cycles.snapshot()["rounds_started"], round_stopping,
                            )
                        except (HTTPException, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError) as exc:
                            _logger.warning("RESIDENT_OPTICAL_ROUND_UNCONFIRMED site=%s error=%s",
                                            site.site_id, exc.__class__.__name__)
                            return "UNCONFIRMED", "OPTICAL_ROUND_UNCONFIRMED"
                        if parent is None:
                            return "CANCELLED", None if round_stopping() else "OPTICAL_ADMISSION_ENDED"
                        status = {"SUCCEEDED": "COMPLETED", "PARTIAL": "PARTIAL", "FAILED": "PARTIAL",
                                  "CANCELLED": "CANCELLED"}.get(parent.aggregate_state, "UNCONFIRMED")
                        return status, "OPTICAL_ROUND_UNCONFIRMED" if status == "UNCONFIRMED" else None

                    def execute_round():
                        nonlocal aggregate_pending_heartbeat_run_id
                        outcomes = []
                        fault = round_admission_fault()
                        if fault is not None:
                            return outcomes, fault
                        resident_execution = None
                        if resident_active is not None and (targets or heartbeat is not None or heartbeat_targets):
                            resident_execution = ResidentProbeExecution(
                                resident_active, unattended_cycles.snapshot()["rounds_started"],
                            )
                        if optical_targets:
                            status, fault = optical_round()
                            outcomes.append({"owner": "fit_ap_optical", "status": status})
                            if fault is not None or round_stopping() or not mixed_dedicated:
                                return outcomes, fault
                        heartbeat_started = False
                        heartbeat_run_id = None
                        if heartbeat is not None and not heartbeat_collides and not round_stopping():
                            try:
                                hb = heartbeat_owner.start(
                                    heartbeat, connection_hold_stop=round_stop, resident_execution=resident_execution,
                                )
                                heartbeat_started = hb["state"] in {"RUNNING", "COMPLETED", "STOPPED"}
                                heartbeat_run_id = hb.get("run_id")
                            except (HTTPException, OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                pass
                            if not heartbeat_started:
                                if round_stopping():
                                    outcomes.append({"owner":"heartbeat","status":"CANCELLED"})
                                else:
                                    fault = fault or "HEARTBEAT_WINDOW_FAILED"
                                    outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                        if targets and heartbeat_targets:
                            batch, result = mixed_finite_batches(
                                Response(), site_id, requested_launch, targets, heartbeat_targets,
                                plan_stop=round_stop, resident_execution=resident_execution,
                            )
                            qp_state=batch.get("status") if batch else "cancelled" if round_stopping() else None
                            outcomes.append({"owner":"quick_ping","status":"COMPLETED" if qp_state=="completed" else
                                             "CANCELLED" if qp_state=="cancelled" else "PARTIAL" if qp_state=="partial" else "UNCONFIRMED"})
                            if qp_state!="completed" and not round_stopping():
                                fault=fault or "QUICK_PING_ROUND_INCOMPLETE"
                            hb_state=result.get("state") if result else "CANCELLED" if round_stopping() else None
                            hb_complete=bool(result and result["complete_windows"])
                            outcomes.append({"owner":"heartbeat","status":"COMPLETED" if hb_state=="COMPLETED" else
                                             "PARTIAL" if hb_state=="PARTIAL" else "CANCELLED" if hb_state=="CANCELLED" else "UNCONFIRMED"})
                            if not hb_complete and not round_stopping():
                                fault=fault or "HEARTBEAT_WINDOW_FAILED"
                        elif targets and not round_stopping():
                            try:
                                # Existing batch scheduler and durable native run;
                                # this call waits until its own jobs terminate.
                                batch = run_quick_ping_batch(
                                    Response(), site_id, requested_launch, wire_targets, aggregate=True,
                                    plan_stop=round_stop, resident_execution=resident_execution,
                                )
                                state = batch["status"]
                                outcomes.append({"owner":"quick_ping","status":(
                                    "COMPLETED" if state == "completed" else "CANCELLED" if state == "cancelled"
                                    else "PARTIAL" if state == "partial" else "UNCONFIRMED")})
                                if state != "completed" and not round_stopping():
                                    fault = fault or "QUICK_PING_ROUND_INCOMPLETE"
                            except (HTTPException, OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                outcomes.append({"owner":"quick_ping","status":"UNCONFIRMED"})
                                fault = fault or "QUICK_PING_ROUND_INCOMPLETE"
                        if heartbeat_collides and not round_stopping():
                            try:
                                hb = heartbeat_owner.start(
                                    heartbeat, connection_hold_stop=round_stop, resident_execution=resident_execution,
                                )
                                heartbeat_started = hb["state"] in {"RUNNING", "COMPLETED", "STOPPED"}
                                heartbeat_run_id = hb.get("run_id")
                            except (HTTPException, OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                pass
                            if not heartbeat_started:
                                if round_stopping():
                                    outcomes.append({"owner":"heartbeat","status":"CANCELLED"})
                                else:
                                    fault = fault or "HEARTBEAT_WINDOW_FAILED"
                                    outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                        if heartbeat_targets and not targets:
                            if round_stopping():
                                outcomes.append({"owner":"heartbeat","status":"CANCELLED"})
                            else:
                                try:
                                    result = runtime_heartbeat_batch.run(
                                        heartbeat_targets, cancel_before_start=round_stop, connection_hold_stop=round_stop,
                                        resident_execution=resident_execution,
                                    )
                                    status = _heartbeat_batch_status(result)
                                    outcomes.append({"owner":"heartbeat","status":status})
                                    if status == "UNCONFIRMED" and not round_stopping():
                                        fault=fault or "HEARTBEAT_WINDOW_FAILED"
                                except (OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError,HTTPException):
                                    outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                                    fault=fault or "HEARTBEAT_WINDOW_FAILED"
                        if heartbeat_started:
                            try:
                                deadline = monotonic() + 45.0
                                while not round_stopping():
                                    hb = heartbeat_owner.status()
                                    if hb["drained"]:
                                        break
                                    if monotonic() >= deadline:
                                        hb = heartbeat_owner.stop()
                                        break
                                    quick_ping_stopping.wait(0.25)
                                if round_stopping():
                                    if single_heartbeat_cycle and plan_stop is not None and plan_stop.is_set() and heartbeat_run_id is not None:
                                        # Retain the exact run if the round exits before its drain is confirmed.
                                        aggregate_pending_heartbeat_run_id = int(heartbeat_run_id)
                                        drained = heartbeat_owner.stop_exact_run(aggregate_pending_heartbeat_run_id)
                                        if drained["drain"] == "DRAINED":
                                            aggregate_pending_heartbeat_run_id = None
                                            outcomes.append({"owner": "heartbeat", "status": "CANCELLED"})
                                        else:
                                            outcomes.append({"owner": "heartbeat", "status": "UNCONFIRMED"})
                                            fault = fault or "HEARTBEAT_DRAIN_UNCONFIRMED"
                                    else:
                                        outcomes.append({"owner":"heartbeat","status":"CANCELLED"})
                                elif not hb["drained"] or hb["state"] not in {"COMPLETED","STOPPED"}:
                                    outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                                    fault = fault or "HEARTBEAT_WINDOW_FAILED"
                                else:
                                    evidence = heartbeat_owner.run_snapshot()
                                    tasks = evidence["tasks"] if evidence and evidence["status"] == "READ" else []
                                    observed = sum(task["outcome"] == "OBSERVED" and task["fact_count"] == 1 for task in tasks)
                                    if not observed or any(task["outcome"] in {"FAILED","DRAIN_UNCONFIRMED"} for task in tasks):
                                        outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                                        fault = fault or "HEARTBEAT_WINDOW_FAILED"
                                    else:
                                        # A timer-bounded window can end with
                                        # unused slots; never imply they all
                                        # were observed just because it drained.
                                        outcomes.append({"owner":"heartbeat","status":"COMPLETED" if observed == len(tasks) else "PARTIAL"})
                            except (HTTPException, OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                                outcomes.append({"owner":"heartbeat","status":"UNCONFIRMED"})
                                fault = fault or "HEARTBEAT_WINDOW_FAILED"
                        switch_ac_batch_id = None
                        if ac_targets and fault is None and not round_stopping():
                            batch_id = token_hex(16)
                            bind_switch_round = resident_active is not None and is_unattended_switch_ac_plan(resident_active.plan)
                            status = run_ac_resource_round(batch_id, bind_switch_round=bind_switch_round)
                            outcomes.append({"owner": "ac_fit_ap_resources", "status": status})
                            if bind_switch_round and status == "COMPLETED":
                                switch_ac_batch_id = batch_id
                            if status != "COMPLETED" and not round_stopping():
                                fault = "AC_RESOURCE_ROUND_INCOMPLETE"
                        if switch_cycle is not None and fault is None and not round_stopping():
                            confirm_listener = (lambda: syslog_runtime_fault() is None and not round_stopping()) if (
                                resident_active is not None and resident_active.switch_syslog_run_id is not None
                            ) else None
                            switch_results, fault = switch_cycle.run_round(
                                ac_batch_id=switch_ac_batch_id, confirm_listener=confirm_listener,
                            )
                            outcomes.extend(switch_results)
                        # Keep the finite siblings' evidence, but a selected
                        # listener that never started makes this round ineligible
                        # for automatic renewal. Leave its drain to the exact owner.
                        if not round_stopping():
                            if syslog_start_unconfirmed:
                                fault = "SYSLOG_CAPTURE_UNCONFIRMED"
                            else:
                                fault = syslog_runtime_fault() or fault
                            if mesh_targets:
                                fault = mesh_members_fault(selected_mesh_members()) or fault
                                if fault is None and (resident_mr_targets is not None or switch_cycle is not None):
                                    fault = confirm_mixed_mr_round()
                            if ac_mesh_targets and fault is None:
                                fault = confirm_mixed_ac_mesh_round()
                                outcomes.append({"owner": "ac_mesh_link", "status": (
                                    "UNCONFIRMED" if fault else "CANCELLED" if round_stopping() else "COMPLETED"
                                )})
                        return outcomes, fault

                    names = (["heartbeat"] if heartbeat is not None or heartbeat_targets else []) + (["quick_ping"] if targets else [])
                    if ac_targets:
                        names.append("ac_fit_ap_resources")
                    if switch_cycle is not None:
                        names.append(SWITCH_CYCLE_RESULT_OWNER)
                    names.extend(dedicated_owners)
                    resident_activation_gate = Event() if resident_intent is not None else None
                    resident_activation_confirmed = Event() if resident_intent is not None else None

                    def resident_activation_fault():
                        if resident_activation_gate is not None:
                            if not resident_activation_gate.wait(30.0) or not resident_activation_confirmed.is_set():
                                return "RESIDENT_ADMISSION_UNCONFIRMED"
                        return None

                    def await_round_admission():
                        fault = resident_activation_fault()
                        if fault is None and not wait_for_catalog_connection_capacity(
                            collection_scheduler, round_stop, lambda: site.active() and not round_stopping(),
                        ):
                            fault = "LEASE_ENDED"
                        if fault is not None:
                            stop_native_mesh_cycles()
                        return fault

                    def execute_admitted_round():
                        try:
                            outcomes, fault = execute_round()
                        except Exception:
                            stop_native_mesh_cycles()
                            raise
                        if fault is not None:
                            stop_native_mesh_cycles()
                        return outcomes, fault

                    next_mesh_admission_check = 0.0

                    def observe_mesh_rounds():
                        nonlocal next_mesh_admission_check
                        fault = resident_activation_fault()
                        now = monotonic()
                        if fault is None and now >= next_mesh_admission_check:
                            # Native members enforce their own admission. Keep the
                            # aggregate's storage and source checks at its period.
                            fault = round_admission_fault()
                            next_mesh_admission_check = now + period
                        if fault is None:
                            fault = "SYSLOG_CAPTURE_UNCONFIRMED" if syslog_start_unconfirmed else syslog_runtime_fault()
                        if fault is not None:
                            stop_mesh_cycle()
                            return 0, 0, fault
                        members = selected_mesh_members()
                        started = max((member["rounds_started"] for member in members), default=0)
                        completed = completed_mesh_rounds(members)
                        fault = mesh_members_fault(members)
                        if fault is not None:
                            stop_mesh_cycle()
                        return started, completed, fault

                    def observe_ac_mesh_rounds():
                        nonlocal next_mesh_admission_check
                        fault = resident_activation_fault()
                        now = monotonic()
                        if fault is None and now >= next_mesh_admission_check:
                            fault = round_admission_fault()
                            next_mesh_admission_check = now + period
                            with runtime_admission.hold_site() as (native_site, _, __):
                                from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan

                                if read_unattended_plan(native_site) != resident_active.plan:
                                    fault = "AC_MESH_PLAN_CHANGED"
                        cycle_id = resident_intent.ac_mesh_cycle_id
                        if fault is not None:
                            runtime_ac.cycle.stop_if_current(cycle_id)
                            return 0, 0, fault, [{"owner": "ac_mesh_link", "status": "UNCONFIRMED"}]
                        members = selected_ac_mesh_members()
                        if not members:
                            return 0, 0, "AC_MESH_CYCLE_CHANGED", [{"owner": "ac_mesh_link", "status": "UNCONFIRMED"}]
                        started = max(member["rounds_started"] for member in members)
                        completed = completed_mesh_rounds(members)
                        fault = "AC_MESH_ROUND_INCOMPLETE" if mesh_members_fault(members) else None
                        if fault is not None:
                            runtime_ac.cycle.stop_if_current(cycle_id)
                        status = "UNCONFIRMED" if fault else "COMPLETED" if completed else "QUEUED"
                        return started, completed, fault, [{"owner": "ac_mesh_link", "status": status}]

                    def observe_mr_radio_rounds():
                        nonlocal next_mesh_admission_check
                        cycle_id = resident_intent.mr_radio_cycle_id
                        fault = resident_activation_fault()
                        now = monotonic()
                        if fault is None and now >= next_mesh_admission_check:
                            fault = round_admission_fault()
                            next_mesh_admission_check = now + period
                            with runtime_admission.hold_site() as (native_site, _, __):
                                from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan

                                if read_unattended_plan(native_site) != resident_active.plan:
                                    fault = "MR_RADIO_PLAN_CHANGED"
                        cycle = mr_radio_cycle.snapshot()
                        if cycle["cycle_id"] != cycle_id:
                            fault = fault or "MR_RADIO_CYCLE_CHANGED"
                            started = completed = 0
                        else:
                            started = cycle["rounds_started"]
                            completed = completed_mesh_rounds((cycle,))
                            if mesh_members_fault((cycle,)) is not None:
                                fault = fault or "MR_RADIO_ROUND_INCOMPLETE"
                        if fault is not None:
                            mr_radio_cycle.stop_if_current(cycle_id)
                        status = "UNCONFIRMED" if fault else "COMPLETED" if completed else "QUEUED"
                        return started, completed, fault, [{"owner": MR_RADIO_PLAN_FIELD, "status": status}]

                    def renewal_fault():
                        fault = syslog_runtime_fault()
                        if fault is not None:
                            stop_native_mesh_cycles()
                        return fault

                    def inter_round_fault():
                        fault = renewal_fault() or (mesh_cycle_fault() if mesh_targets else None)
                        if fault is None and ac_mesh_targets and mesh_members_fault(selected_ac_mesh_members()) is not None:
                            fault = "AC_MESH_ROUND_INCOMPLETE"
                        if fault is not None:
                            stop_native_mesh_cycles()
                        return fault

                    def activate_before_mesh_dispatch():
                        if round_stopping() or not activate_resident_intent():
                            raise RuntimeError("resident Mesh-Link activation remains unconfirmed")

                    def start_ac_mesh_cycle():
                        runtime_ac.cycle.start_resident(
                            resident_intent.ac_mesh_cycle_id, ac_mesh_cycle_targets, period,
                            before_dispatch=activate_before_mesh_dispatch,
                        )

                    round_admissions = [{"owner": name, "status": "QUEUED"} for name in names]
                    results.extend(round_admissions)
                    try:
                        observation = (observe_mr_radio_rounds if mr_radio_cycle is not None
                                       else observe_ac_mesh_rounds if ac_mesh_targets and not mixed_dedicated
                                       else observe_mesh_rounds if mesh_only_plan else None)
                        unattended_cycles.start(period, None if observation is not None else execute_admitted_round,
                                                observe_rounds=observation,
                                                local_stop=plan_stop,
                                                await_round_admission=await_round_admission if observation is None else None,
                                                check_renewal=renewal_fault if syslog_revision is not None and not mesh_only_plan else None,
                                                check_wait=inter_round_fault if (mesh_targets or ac_mesh_targets or syslog_revision is not None)
                                                and not mesh_only_plan else None,
                                                allow_resume_after_resource_hold=not (mesh_targets or ac_targets or switch_targets)
                                                and resident_intent is None,
                                                resident_pending_sha256=(resident_intent.record_sha256
                                                                         if resident_intent is not None else None))
                        ac_cycle_started = ac_cycle_owner is not None
                        if resident_mr_targets is not None:
                            runtime_mr.cycle.start_resident(
                                mesh_cycle_id, cycle_targets, period,
                                before_dispatch=start_ac_mesh_cycle if ac_mesh_targets else activate_before_mesh_dispatch,
                            )
                        elif ac_mesh_targets:
                            start_ac_mesh_cycle()
                        elif mr_radio_cycle is not None:
                            mr_radio_cycle.start_resident(
                                resident_intent.mr_radio_cycle_id, radio_target, period,
                                before_dispatch=activate_before_mesh_dispatch, radio_plan_sha256=resident_intent.record_sha256,
                            )
                    except (RuntimeError, ValueError, OSError, TypeError, sqlite3.DatabaseError):
                        stop_native_mesh_cycles()
                        if mesh_cycle_result is not None:
                            mesh_cycle_result["status"] = "UNCONFIRMED"
                        for entry in round_admissions:
                            entry["status"] = "UNCONFIRMED"
                    if resident_activation_gate is not None:
                        if resident_mr_targets is None and not ac_mesh_targets and mr_radio_cycle is None:
                            activate_resident_intent()
                        if resident_active is not None and resident_active.action == "ACTIVE":
                            resident_activation_confirmed.set()
                        elif mixed_dedicated:
                            cycle = unattended_cycles.snapshot()
                            if cycle["local_stop_available"]:
                                failed_generation = cycle["generation"]
                                if not any(result["status"] == "UNCONFIRMED" for result in results):
                                    results.append({"owner": "resident_plan", "status": "UNCONFIRMED"})
                                unattended_cycles.retain_start_failure(failed_generation, results)
                        resident_activation_gate.set()
                    return results

                if heartbeat is not None and not heartbeat_collides:
                    attempt("heartbeat", lambda: heartbeat_owner.start(heartbeat))
                if syslog_revision is not None and retained_scope is None:
                    attempt("syslog", start_saved_syslog)
                # The existing batch endpoint waits for its native scheduler
                # jobs; start the persistent sources first so they actually
                # overlap with Quick Ping rather than waiting for its result.
                if targets and heartbeat_targets:
                    qp,hb=mixed_finite_batches(response,site_id,requested_launch,targets,heartbeat_targets)
                    for name,result in (("quick_ping",qp),("heartbeat",hb)):
                        state=result.get("state",result.get("status")) if result else None
                        results.append({"owner":name,"status":("ACCEPTED" if state in {"running","completed","RUNNING","COMPLETED"} else
                            "PARTIAL" if state in {"partial","PARTIAL"} else "CANCELLED" if state in {"cancelled","CANCELLED"} else
                            "NOT_STARTED" if result is None and quick_ping_stopping.is_set() else "UNCONFIRMED")})
                elif targets:
                    attempt("quick_ping", lambda: run_quick_ping_batch(
                        response, site_id, requested_launch, {"targets": [
                            {"device_id": str(target.device_id), "address_id": str(target.address_id)} for target in targets
                        ]},aggregate=True,
                    ))
                if heartbeat_collides:
                    attempt("heartbeat", lambda: heartbeat_owner.start(heartbeat))
                if heartbeat_targets and not targets:
                    attempt("heartbeat",lambda:runtime_heartbeat_batch.run(heartbeat_targets))
                if resident_intent is not None:
                    if not activate_resident_intent() and syslog_revision is not None and period is None:
                        resident_recovery_fault = "RESIDENT_ADMISSION_UNCONFIRMED"
                return results
            finally:
                try:
                    if retained is not None and not unattended_cycles.reserved:
                        with syslog_lock:
                            cycle_syslog_scope = None
                            cycle_syslog_external = False
                    if aggregate_ac_cycle_owner is not None and not ac_cycle_started:
                        with quick_ping_scope_lock:
                            runtime_ac_resources.batch.release_cycle(aggregate_ac_cycle_owner)
                            aggregate_ac_cycle_owner = None
                finally:
                    # Startup can fail after reserving a switch but before binding the continuation.
                    if switch_cycle is not None and not unattended_cycles.reserved:
                        if resident_intent is not None:
                            resident_recovery_fault = "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED"
                        if drain_confirmed(switch_cycle.stop):
                            with quick_ping_scope_lock:
                                aggregate_switch_cycle = None
                    if resident_cycle_launch_id is None and not unattended_cycles.reserved:
                        resident_dedicated_owners = ()
                    aggregate_start_lock.release()
                    if failed_generation is not None:
                        drain_failed_finite_start(failed_generation)

        @app.get("/api/v2/integer/unattended/live-summary")
        def unattended_live_summary(request: Request, response: Response, site_id: str, launch_id: str,
                                    kind: str, device_id: str, address_id: str, window_seconds: int=300,
                                    event_page: int=1, anchor_end_ms: int | None=None):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,launch_id)!=(str(site.site_id),binding["launch_id"]):
                raise HTTPException(409,"unattended live scope changed",headers=_NO_STORE)
            keys=[key for key,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-{"site_id","launch_id","kind","device_id","address_id","window_seconds","event_page","anchor_end_ms"}:
                raise HTTPException(400,"invalid live trend query",headers=_NO_STORE)
            if runtime_admission is None or not site.active():
                raise HTTPException(403,"enrolled live trend unavailable",headers=_NO_STORE)
            device,address=_optional_id(device_id),_optional_id(address_id)
            with live_targets_lock:
                selected=live_targets.get((kind,device,address))
            if selected is None:
                raise HTTPException(403,"select an exact address in the current unattended configuration",headers=_NO_STORE)
            now_end=(time_ns()//1_000_000//BUCKET_MS)*BUCKET_MS
            end=now_end if anchor_end_ms is None else anchor_end_ms
            if not now_end-600_000<=end<=now_end or end%BUCKET_MS or window_seconds not in WINDOW_SECONDS:
                raise HTTPException(400,"live trend anchor or window out of bounds",headers=_NO_STORE)
            try:
                # Hold the same native runtime lease and current local source,
                # never the renderer's arbitrary History path or old store.
                with runtime_admission.hold_site() as (selected_site,_,__), runtime_admission.hold_local_source(selected_site) as identity:
                    current=preview_runtime_target(selected_site,device,address)
                    if (current.role,current.address)!=(selected["role"],selected["address"]):
                        raise PermissionError("current address differs from selected plan")
                    result=read_unattended_live_summary(selected_site,kind=kind,device_id=device,address_id=address,
                        role=current.role,source_id=identity.source_id,generation_id=identity.generation_id,
                        end_ms=end,window_seconds=window_seconds,event_page=event_page)
                if not site.active():
                    raise PermissionError("live site lease ended")
                return {**binding, **selected, **result}
            except PermissionError:
                raise HTTPException(403,"live address scope or source changed",headers=_NO_STORE) from None
            except ValueError as exc:
                raise HTTPException(409,str(exc),headers=_NO_STORE) from None
            except (OSError,RuntimeError,TypeError,sqlite3.DatabaseError):
                raise HTTPException(503,"bounded live History query unavailable",headers=_NO_STORE) from None

        @app.get("/api/v2/integer/unattended/live-loss-groups")
        def unattended_live_loss_groups(request:Request,response:Response,site_id:str,launch_id:str,
                                        window_seconds:int=300,group_page:int=1,anchor_end_ms:int|None=None):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,launch_id)!=(str(site.site_id),binding["launch_id"]):
                raise HTTPException(409,"unattended live scope changed",headers=_NO_STORE)
            keys=[key for key,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-{"site_id","launch_id","window_seconds","group_page","anchor_end_ms"}:
                raise HTTPException(400,"invalid live group query",headers=_NO_STORE)
            if runtime_admission is None or not site.active():
                raise HTTPException(403,"enrolled live groups unavailable",headers=_NO_STORE)
            now_end=(time_ns()//1_000_000//BUCKET_MS)*BUCKET_MS
            end=now_end if anchor_end_ms is None else anchor_end_ms
            if not now_end-600_000<=end<=now_end or end%BUCKET_MS or window_seconds not in WINDOW_SECONDS or not 1<=group_page<=32:
                raise HTTPException(400,"live group anchor or window out of bounds",headers=_NO_STORE)
            with live_targets_lock:
                snapshot=dict(live_targets)
            grouped={}
            for (kind,device,address),selected in sorted(snapshot.items(),key=lambda pair:(pair[0][1],pair[0][2],pair[0][0])):
                grouped.setdefault((device,address),[]).append((kind,selected))
            if len(grouped)>128 or any(len(items)>2 for items in grouped.values()):
                raise HTTPException(503,"live group target budget unavailable",headers=_NO_STORE)
            offset=(group_page-1)*4
            selected_groups=list(grouped.items())[offset:offset+4]
            groups=[]
            try:
                with runtime_admission.hold_site() as (selected_site,_,__), runtime_admission.hold_local_source(selected_site) as identity:
                    for (device,address),sources in selected_groups:
                        selected=sources[0][1]
                        group={"device_id":selected["device_id"],"address_id":selected["address_id"],"address":selected["address"],
                               "role":selected["role"],"sources":[]}
                        for kind,target in sources:
                            source={"kind":kind,"status":"UNAVAILABLE","observed":None,"lost":None,"event_total":None,"events":[]}
                            try:
                                current=preview_runtime_target(selected_site,device,address)
                                if (current.role,current.address)!=(target["role"],target["address"]) or (current.role,current.address)!=(group["role"],group["address"]):
                                    raise PermissionError("selected address changed")
                                summary=read_unattended_live_summary(selected_site,kind=kind,device_id=device,address_id=address,
                                       role=current.role,source_id=identity.source_id,generation_id=identity.generation_id,end_ms=end,
                                       window_seconds=window_seconds,event_page=1)
                            except (PermissionError,ValueError,OSError,RuntimeError,TypeError,sqlite3.DatabaseError):
                                # Per-source failure stays explicit and never becomes an observed zero.
                                pass
                            else:
                                source.update(status="READY",observed=summary["observed"],lost=summary["lost"],
                                              event_total=summary["event_total"],events=summary["events"][:4])
                            group["sources"].append(source)
                        groups.append(group)
                if not site.active():
                    raise PermissionError("live site lease ended")
                with live_targets_lock:
                    if snapshot!=live_targets:
                        raise HTTPException(409,"unattended plan changed",headers=_NO_STORE)
                return {**binding,"coverage":"COMMITTED_LOCAL_SOURCE_FACTS_ONLY","start_ms":end-window_seconds*1000,
                        "end_ms":end,"group_page":group_page,"group_total":len(grouped),
                        "more_groups":offset+4<len(grouped),"groups":groups}
            except PermissionError:
                raise HTTPException(403,"live group source unavailable",headers=_NO_STORE) from None
            except (OSError,RuntimeError,ValueError,TypeError,sqlite3.DatabaseError):
                raise HTTPException(503,"bounded live groups unavailable",headers=_NO_STORE) from None

        def resident_action_token(current, plan, generation, intent):
            import json

            from netconsole.backend.v2_unattended_plan import read_resident_address_role_revisions
            from netconsole.core.v2_unattended_plan_contract import plan_digest

            journal_revision = "" if intent is None else intent.record_sha256
            role_revisions = read_resident_address_role_revisions(current, plan)
            review = (binding["launch_id"], generation, plan_digest(plan), journal_revision, role_revisions)
            return sha256(json.dumps(review, separators=(",", ":")).encode()).hexdigest()

        def read_resident_plan_view():
            from netconsole.backend.v2_product_runtime_resident_plan import (
                _is_resident_plan, _read_pinned_resident_plan_intent,
            )
            from netconsole.backend.v2_unattended_plan import reviewed_unattended_plan
            from netconsole.repositories.v2_persistent_unattended_plan import (
                read_unattended_plan, read_unattended_plan_generation, unattended_plan_schema_present,
            )

            try:
                with runtime_metadata.hold_site() as (current, _, __), current.transaction_guard():
                    plan = read_unattended_plan(current)
                    generation = read_unattended_plan_generation(current)
                    result = reviewed_unattended_plan(current, plan, schema_ready=unattended_plan_schema_present(current))
                    try:
                        intent = _read_pinned_resident_plan_intent(runtime_metadata, include_revoked=True)
                        journal_available = True
                    except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                        intent = None
                        journal_available = False
                    token = None
                    if plan is not None and journal_available:
                        token = resident_action_token(current, plan, generation, intent)
            except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                raise HTTPException(503, "saved unattended configuration or lifecycle unavailable", headers=_NO_STORE) from None

            same_plan = plan is not None and intent is not None and intent.plan_generation == generation
            unresolved = intent is not None and intent.action != "REVOKED"
            matching_owner = same_plan and result["revision"] == intent.plan_digest
            idle = not (aggregate_start_lock.locked() or unattended_cycles.reserved or aggregate_switch_cycle is not None)
            journal_available = journal_available and (intent is None or intent.plan_generation <= generation)
            available = (journal_available and not quick_ping_stopping.is_set()
                         and resident_recovery_fault != _RESIDENT_JOURNAL_READ_UNCONFIRMED)
            state = "ABSENT" if plan is None else "READY"
            if not journal_available:
                state = "BLOCKED"
            elif unresolved:
                if same_plan and intent.action == "STOP_REQUESTED":
                    state = "PAUSE_PENDING" if intent.stop_reason == "PAUSE" else "STOP_PENDING"
                elif not matching_owner or intent.launch_id != binding["launch_id"]:
                    state = "BLOCKED"
                elif intent.action == "ACTIVE":
                    state = "ACTIVE"
                else:
                    state = "STARTING"
            elif same_plan:
                state = "PAUSED" if intent.stop_reason == "PAUSE" else "STOPPED"

            result["management"] = {
                "state": state,
                "plan_generation": str(generation) if plan is not None else None,
                "execution": None,
                "action_token": token,
                "can_pause": (available and not aggregate_start_lock.locked()
                              and state in {"ACTIVE", "STARTING", "PAUSE_PENDING"}),
                "can_resume": (available and idle and not unresolved and plan is not None and _is_resident_plan(plan)
                               and resident_recovery_fault is None),
                "can_delete": available and idle and not unresolved and plan is not None,
            }
            return result, plan, generation, intent

        def read_saved_unattended_plan():
            from netconsole.backend.v2_product_runtime_resident_plan import _read_pinned_resident_plan_intent
            from netconsole.backend.v2_resident_plan_execution import read_resident_plan_execution
            from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan_generation

            view, _, generation, intent = read_resident_plan_view()
            management = view["management"]
            if management["state"] != "ACTIVE" or quick_ping_stopping.is_set():
                return view
            execution = read_resident_plan_execution(
                intent, unattended_cycles, mr_cycle=runtime_mr.cycle if runtime_mr is not None else None,
                ac_cycle=runtime_ac.cycle if runtime_ac is not None else None,
                mr_radio_cycle=runtime_mr_radio_statistics.cycle if runtime_mr_radio_statistics is not None else None,
            )
            if execution is None:
                return view
            try:
                # Mesh cycle locks can acquire the site transaction during
                # dispatch. Recheck authority after releasing those locks.
                with runtime_metadata.hold_site() as (current, _, __), current.transaction_guard():
                    latest = _read_pinned_resident_plan_intent(runtime_metadata, include_revoked=True)
                    if (latest is not None and latest.record_sha256 == intent.record_sha256
                            and read_unattended_plan_generation(current) == generation and not quick_ping_stopping.is_set()):
                        management["execution"] = execution
            except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                # The saved configuration view remains useful without a verified live result.
                pass
            return view

        def require_resident_plan_action(operation, expected, token):
            view, plan, generation, intent = read_resident_plan_view()
            management = view["management"]
            if (expected != view["revision"] or token != management["action_token"]
                    or not management[f"can_{operation}"]):
                raise HTTPException(409, "resident plan or lifecycle changed; refresh before retrying", headers=_NO_STORE)
            return plan, generation, intent

        @contextmanager
        def reserve_resident_plan_write():
            with quick_ping_scope_lock:
                if (quick_ping_stopping.is_set() or aggregate_start_lock.locked()
                        or not runtime_plan_write.acquire(blocking=False)):
                    raise HTTPException(409, "resident plan action already pending or launch is stopping", headers=_NO_STORE)
            try:
                yield
            finally:
                runtime_plan_write.release()

        def delete_saved_unattended_plan(response, site_id, expected, token):
            from netconsole.backend.v2_product_runtime_resident_plan import _read_pinned_resident_plan_intent
            from netconsole.repositories.v2_persistent_unattended_plan import delete_unattended_plan

            with reserve_resident_plan_write():
                _, generation, _ = require_resident_plan_action("delete", expected, token)
                writer = write_scope(site_id, response, metadata=True)
                if writer is not runtime_metadata:
                    raise HTTPException(403, "ordinary saved plan writer unavailable", headers=_NO_STORE)

                def delete(current):
                    if _read_pinned_resident_plan_intent(runtime_metadata) is not None:
                        raise HTTPException(409, "resident plan owner has not drained", headers=_NO_STORE)
                    return delete_unattended_plan(current, expected, generation)

                try:
                    next_generation = mutate(writer, delete, unattended_plan=True, unattended_plan_generation=True)
                    view, plan, saved_generation, _ = read_resident_plan_view()
                    if plan is not None or saved_generation != next_generation or not view["schema_ready"]:
                        raise RuntimeError("deleted resident plan readback differs")
                except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                    raise HTTPException(409, "resident plan deletion could not be confirmed", headers=_NO_STORE) from None
                return view

        def resume_saved_unattended_plan(response, site_id, launch_id, expected, token, syslog_revision):
            from netconsole.backend.v2_persistent_unattended import parse_saved_resident_start

            plan, _, _ = require_resident_plan_action("resume", expected, token)
            try:
                (targets, heartbeat, heartbeat_targets, mesh_targets, revision, period, ac_targets,
                 switch_targets, switch_endpoints, optical_targets, ac_mesh_targets, mr_radio_targets) = parse_saved_resident_start(
                    plan, syslog_revision,
                )
            except (ValueError, TypeError):
                raise HTTPException(409, "saved resident selection or Syslog settings require review", headers=_NO_STORE) from None
            results = start_unattended_plan(
                response, site_id, launch_id, targets, heartbeat, heartbeat_targets, mesh_targets, revision, period,
                ac_targets=ac_targets, switch_targets=switch_targets, switch_endpoints=switch_endpoints,
                optical_targets=optical_targets, ac_mesh_targets=ac_mesh_targets, mr_radio_targets=mr_radio_targets, resident_review=token,
            )
            return {**read_saved_unattended_plan(), "start_results": results}

        def save_saved_unattended_plan(response, site_id, plan, expected, syslog_revision):
            from netconsole.backend.v2_unattended_plan import require_distinct_mixed_plan_resources, reviewed_unattended_plan
            from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan,read_unattended_plan,plan_digest
            target_fields = ("quick_ping_targets", "heartbeat_targets", "mr_mesh_targets", "ac_resource_targets",
                             "switch_targets", OPTICAL_PLAN_FIELD, AC_MESH_WIRE_FIELD, MR_RADIO_WIRE_FIELD)
            with quick_ping_scope_lock:
                if (quick_ping_stopping.is_set() or aggregate_start_lock.locked() or unattended_cycles.reserved
                        or resident_syslog_only_scope is not None
                        or (collection_scheduler is not None and (collection_scheduler.active_count or collection_scheduler.pending_count))
                        or not runtime_plan_write.acquire(blocking=False)):
                    raise HTTPException(409,"stop current unattended capture before saving its configuration",headers=_NO_STORE)
            try:
                writer=write_scope(site_id,response,metadata=True)
                if writer is not runtime_metadata:
                    raise HTTPException(403,"ordinary saved plan writer unavailable",headers=_NO_STORE)
                def review_desired(current):
                    selection = plan.repository_payload(current.site_id)
                    require_distinct_mixed_plan_resources(selection)
                    desired=reviewed_unattended_plan(current,selection,schema_ready=True)["plan"]
                    if any(row["state"] != "READY" for key in target_fields for row in desired.get(key, ())):
                        raise ValueError("saved plan target unavailable")
                    if plan.syslog:
                        address,port,tcp,udp=read_native_syslog_listener_settings(current)
                        if syslog_listener_revision(current.site_id,SyslogListenerConfig(address,port,tcp,udp))!=syslog_revision:
                            raise ValueError("saved Syslog listener changed")
                # Invalid scope/targets/config or a stale CAS cannot trigger
                # the first explicit extension backup.
                with runtime_metadata.hold_site() as (current,_,__),current.transaction_guard():
                    previous=read_unattended_plan(current)
                    if expected!=(None if previous is None else plan_digest(previous)):
                        raise ValueError("saved unattended plan changed")
                    review_desired(current)
                def write(current):
                    review_desired(current)
                    return save_unattended_plan(current,plan.repository_payload(current.site_id),expected)
                saved = mutate(writer, write, unattended_plan=True, unattended_ac_plan=bool(plan.ac_resource_targets),
                               unattended_switch_plan=bool(plan.switch_targets),
                               unattended_radio_plan=bool(plan.mr_radio_targets),
                               unattended_dedicated_plan=bool(plan.fit_ap_optical_targets or plan.ac_mesh_targets))
                if saved!=plan.repository_payload(site.site_id):
                    raise ValueError("saved plan commit differs")
                result=read_saved_unattended_plan()
                if (result["revision"]!=plan.revision(site.site_id) or not result["schema_ready"]
                        or any(row["state"] != "READY" for key in target_fields for row in result["plan"].get(key, ()))):
                    raise ValueError("saved plan cold readback differs")
                return result
            except PermissionError:
                raise HTTPException(403,"saved unattended configuration writer unavailable",headers=_NO_STORE) from None
            except (ValueError,OSError,RuntimeError,sqlite3.DatabaseError):
                raise HTTPException(409,"saved plan changed or current acquisition prevents safe configuration save; refresh",headers=_NO_STORE) from None
            finally:
                runtime_plan_write.release()

        finite_plan_stop_lock=Lock()
        def stop_finite_unattended_plan(generation, *, pause_intent=None):
            nonlocal cycle_syslog_scope,cycle_syslog_external
            nonlocal aggregate_pending_heartbeat_run_id
            nonlocal aggregate_mesh_selected, aggregate_mesh_cycle_id, aggregate_switch_cycle
            nonlocal aggregate_ac_cycle_owner, aggregate_ac_batch_id
            nonlocal ground_syslog_archive_confirmed
            nonlocal resident_cycle_launch_id, resident_stop_pending, resident_recovery_fault
            nonlocal resident_dedicated_owners
            if not finite_plan_stop_lock.acquire(blocking=False):
                raise HTTPException(409,"finite plan stop already being checked",headers=_NO_STORE)
            try:
                with quick_ping_scope_lock:
                    if aggregate_start_lock.locked():
                        raise HTTPException(409,"finite plan start pending",headers=_NO_STORE)
                    cycle_status = unattended_cycles.snapshot()
                    if unattended_cycles.drained_failed_start(generation):
                        return True
                    if not cycle_status["local_stop_available"] or cycle_status["generation"] != generation:
                        raise HTTPException(409,"exact active finite plan unavailable",headers=_NO_STORE)
                resident = resident_stop = None
                if runtime_admission is not None and resident_cycle_launch_id is not None:
                    resident = runtime_admission.read_resident_plan_intent()
                    if resident is not None and resident.launch_id == resident_cycle_launch_id and resident.action in {
                        "START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "STOP_REQUESTED",
                    }:
                        if resident.plan["period_seconds"] is None or unattended_cycles.snapshot()["generation"] != generation:
                            raise HTTPException(409, "resident unattended cycle generation changed", headers=_NO_STORE)
                        if pause_intent is None:
                            resident_stop = resident if resident.action == "STOP_REQUESTED" else runtime_admission.append_resident_plan_event(
                                "STOP_REQUESTED", plan=resident.plan, syslog_revision=resident.syslog_revision,
                                source_id=resident.source_id, generation_id=resident.generation_id, prior=resident,
                            )
                            resident_cycle_launch_id = resident_stop.launch_id
                if pause_intent is not None and resident != pause_intent:
                    raise HTTPException(409, "exact resident cycle changed before pause", headers=_NO_STORE)
                with quick_ping_scope_lock:
                    try:unattended_cycles.request_local_stop(generation)
                    except ValueError:
                        raise HTTPException(409,"exact active finite plan unavailable",headers=_NO_STORE) from None
                    ping_selected=aggregate_quick_ping_selected
                    hb_selected=aggregate_heartbeat_selected
                    owned_syslog=cycle_syslog_scope
                    mesh_cycle_id = aggregate_mesh_cycle_id
                    ac_cycle_owner = aggregate_ac_cycle_owner
                    ac_batch_id = aggregate_ac_batch_id
                    switch_cycle = aggregate_switch_cycle
                # The selected owners remain reserved until both real native
                # drain and the continuation thread's exit are confirmed.
                if ping_selected:runtime_quick_ping_batch.request_stop()
                if hb_selected:runtime_heartbeat_batch.request_stop()
                if mesh_cycle_id is not None:
                    runtime_mr.cycle.stop_if_current(mesh_cycle_id)
                mr_radio_cycle_id = resident.mr_radio_cycle_id if resident is not None else None
                if mr_radio_cycle_id is not None:
                    runtime_mr_radio_statistics.cycle.stop_if_current(mr_radio_cycle_id)
                if pause_intent is not None:
                    # All exact local admissions close before the durable pause
                    # fence is published. Previously admitted work uses the
                    # same native drain and can still seal its original Raw.
                    if switch_cycle is not None:
                        switch_cycle.close_admission()
                    if pause_intent.ac_mesh_cycle_id is not None:
                        runtime_ac.cycle.stop_if_current(pause_intent.ac_mesh_cycle_id)
                    if owned_syslog is not None:
                        with syslog_lock:
                            application, expected_scope = owned_syslog
                            if syslog_application is not application or owned_syslog != ground_syslog_scope:
                                raise RuntimeError("Ground Syslog owner changed before pause")
                            application.close_run_ingress(expected_scope)
                    resident_stop = record_resident_pause(pause_intent)
                dedicated_drained = True
                if resident_stop is not None and resident_stop.optical_cycle_id is not None:
                    dedicated_drained = drain_confirmed(lambda: app.state.stop_resident_optical(resident_stop))
                if resident_stop is not None and resident_stop.ac_mesh_cycle_id is not None:
                    runtime_ac.cycle.stop_if_current(resident_stop.ac_mesh_cycle_id)
                    dedicated_drained = (drain_confirmed(lambda: runtime_ac.cycle.drained_for_cycle(resident_stop.ac_mesh_cycle_id))
                                         and dedicated_drained)
                if mr_radio_cycle_id is not None:
                    dedicated_drained = drain_confirmed(
                        lambda: runtime_mr_radio_statistics.cycle.drained_for_cycle(mr_radio_cycle_id),
                    ) and dedicated_drained
                switch_drained = switch_cycle is None or (
                    (pause_intent is None or not unattended_cycles.active) and drain_confirmed(switch_cycle.stop)
                )
                ac_drained = True
                if ac_batch_id is not None:
                    batch = runtime_ac_resources.batch
                    batch.stop(ac_batch_id)
                    ac_drained = batch.recover(ac_batch_id)
                # An owned listener can delay plan closure while the other
                # selected collectors independently confirm their own drain.
                syslog_drained = owned_syslog is None
                if owned_syslog is not None and syslog_lock.acquire(blocking=False):
                    try:
                        application,expected_scope=owned_syslog
                        if (syslog_application is not application or application.current_scope!=expected_scope
                                or owned_syslog!=ground_syslog_scope):
                            raise RuntimeError("Ground Syslog owner changed without drain proof")
                        try:sealed=application.stop() is True
                        except (OSError,RuntimeError,TypeError,ValueError,sqlite3.DatabaseError):sealed=False
                        resources_released = application.shutdown_resources_released
                        syslog_drained = sealed and resources_released
                        if syslog_drained:
                            ground_syslog_archive_confirmed = owned_syslog
                        elif resources_released:
                            unattended_cycles.mark_local_drain_fault("SYSLOG_ARCHIVE_UNCONFIRMED")
                    finally:
                        syslog_lock.release()
                if unattended_cycles.active:return False
                if aggregate_pending_heartbeat_run_id is not None:
                    # The stopped worker left this generation reserved until native drain is proven.
                    drained = heartbeat_owner.stop_exact_run(aggregate_pending_heartbeat_run_id)
                    if drained["drain"] != "DRAINED":
                        return False
                    aggregate_pending_heartbeat_run_id = None
                ping_drained = not ping_selected or (not runtime_quick_ping_request.locked()
                    and drain_confirmed(runtime_quick_ping_batch.shutdown_drained))
                hb_drained = not hb_selected or (
                    (not aggregate_single_heartbeat_selected or heartbeat_owner.status()["drained"] is True)
                    and drain_confirmed(runtime_heartbeat_batch.shutdown_drained)
                )
                mesh_drained = mesh_cycle_id is None or drain_confirmed(lambda: runtime_mr.cycle.drained_for_cycle(mesh_cycle_id))
                if not (syslog_drained and ping_drained and hb_drained and mesh_drained and ac_drained and switch_drained
                        and dedicated_drained):
                    return False
                with quick_ping_scope_lock:
                    # Keep the exact stop retryable until the resident journal
                    # confirms revocation, even after every owner has drained.
                    if resident_stop is not None:
                        runtime_admission.append_resident_plan_event(
                            "REVOKED", plan=resident_stop.plan, syslog_revision=resident_stop.syslog_revision,
                            source_id=resident_stop.source_id, generation_id=resident_stop.generation_id,
                            prior=resident_stop,
                        )
                        if resident_stop_pending == resident_stop:
                            resident_stop_pending = None
                        resident_recovery_fault = None
                    if ac_cycle_owner is not None:
                        runtime_ac_resources.batch.release_cycle(ac_cycle_owner)
                    if switch_cycle is not None:
                        result, fault = switch_cycle.drained_round_result()
                        unattended_cycles.retain_drained_result(result, pending_fault=SWITCH_ROUND_UNCONFIRMED, fault=fault)
                    if not unattended_cycles.confirm_local_stop():return False
                    resident_cycle_launch_id = None
                    resident_dedicated_owners = ()
                    cycle_syslog_scope=None
                    cycle_syslog_external=False
                    aggregate_mesh_selected=False
                    aggregate_mesh_cycle_id = None
                    aggregate_ac_cycle_owner = None
                    aggregate_ac_batch_id = None
                    aggregate_switch_cycle = None
                    return True
            except (OSError,RuntimeError,ValueError,sqlite3.DatabaseError):
                raise HTTPException(503,"finite plan drain remains unconfirmed",headers=_NO_STORE) from None
            finally:
                finite_plan_stop_lock.release()

        def record_resident_pause(intent):
            nonlocal resident_cycle_launch_id, resident_stop_pending
            try:
                if runtime_admission.read_resident_plan_intent() != intent:
                    raise HTTPException(409, "resident plan changed before pause", headers=_NO_STORE)
                if intent.action != "STOP_REQUESTED":
                    intent = runtime_admission.append_resident_plan_event(
                        "STOP_REQUESTED", plan=intent.plan, syslog_revision=intent.syslog_revision,
                        source_id=intent.source_id, generation_id=intent.generation_id, prior=intent,
                        stop_reason="PAUSE",
                    )
                resident_stop_pending = intent
                resident_cycle_launch_id = intent.launch_id
                return intent
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                raise HTTPException(503, "resident plan pause fence is unconfirmed", headers=_NO_STORE) from None

        def pause_saved_unattended_plan(response, expected, token):
            with reserve_resident_plan_write():
                _, _, intent = require_resident_plan_action("pause", expected, token)
                cycle = unattended_cycles.snapshot()
                if (intent.launch_id == binding["launch_id"] and intent.plan["period_seconds"] is not None
                        and cycle["local_stop_available"]):
                    drained = stop_finite_unattended_plan(cycle["generation"], pause_intent=intent)
                elif intent.launch_id == binding["launch_id"] and resident_syslog_only_scope is not None:
                    _, scope = resident_syslog_only_scope
                    drained = stop_exact_syslog_run(
                        response, scope.run_id, scope.session_id, binding["launch_id"], pause_intent=intent,
                    )["archive_confirmed"]
                else:
                    # An unbound startup has no local admission handle. For a
                    # retired run, only the existing journal proof can close it.
                    with shutdown_lock:
                        record_resident_pause(intent)
                        drained = intent.launch_id != binding["launch_id"] and confirm_resident_revoke_locked()
                result = read_saved_unattended_plan()
                response.status_code = 200 if drained and result["management"]["state"] == "PAUSED" else 202
                return result

        def drain_failed_finite_start(generation):
            def drain():
                deadline = monotonic() + 20.0
                while not quick_ping_stopping.is_set():
                    try:
                        if stop_finite_unattended_plan(generation):
                            return
                    except HTTPException:
                        cycle = unattended_cycles.snapshot()
                        if cycle["generation"] != generation or not cycle["local_stop_available"]:
                            return
                    if monotonic() >= deadline:
                        return
                    quick_ping_stopping.wait(.1)

            try:
                Thread(target=drain, daemon=True, name="native-unattended-failed-start-drain").start()
            except RuntimeError:
                # The exact pending generation remains available if a retry worker cannot start.
                try:
                    stop_finite_unattended_plan(generation)
                except HTTPException:
                    _logger.warning("RESIDENT_FAILED_START_DRAIN_PENDING site=%s generation=%s", site.site_id, generation)

        def recover_resident_unattended_plan():
            nonlocal resident_cycle_launch_id, resident_stop_pending, resident_recovery_fault
            nonlocal resident_dedicated_owners
            if runtime_admission is None:
                return
            from netconsole.backend.v2_product_runtime_resident_plan import (
                is_resident_syslog_only_plan, recover_staged_switch_syslog_revocation,
            )
            from netconsole.core.v2_unattended_plan_contract import SWITCH_PLAN_FIELD

            intent = None
            try:
                recover_staged_switch_syslog_revocation(runtime_admission)
                intent = runtime_admission.read_resident_plan_intent()
                if intent is None:
                    return
                # Saved configuration governs renewal. Keep the existing
                # journal owner available for stop even if that read fails.
                resident_cycle_launch_id = intent.launch_id
                if intent.action == "STOP_REQUESTED":
                    # A dependent recovery failure cannot discard the exact
                    # stop already verified in the resident journal.
                    resident_stop_pending = intent
                switch_rows = intent.plan.get(SWITCH_PLAN_FIELD)
                optical_rows = intent.plan.get(OPTICAL_PLAN_FIELD)
                ac_mesh_rows = intent.plan.get(AC_MESH_PLAN_FIELD)
                mr_radio_rows = intent.plan.get(MR_RADIO_PLAN_FIELD)
                resident_dedicated_owners = tuple(name for name, selection in (
                    ("fit_ap_optical", optical_rows), ("ac_mesh_link", ac_mesh_rows),
                    (MR_RADIO_PLAN_FIELD, mr_radio_rows),
                ) if selection)
                if switch_rows:
                    resident_recovery_fault = "RESIDENT_SWITCH_RECOVERY_BLOCKED"
                if optical_rows:
                    resident_recovery_fault = "RESIDENT_OPTICAL_RECOVERY_BLOCKED"
                    recover_optical = getattr(app.state, "recover_resident_optical", None)
                    if recover_optical is None:
                        return
                    recover_optical(intent)
                if ac_mesh_rows:
                    resident_recovery_fault = "RESIDENT_AC_MESH_RECOVERY_BLOCKED"
                pending_syslog = is_resident_syslog_only_plan(intent.plan) and intent.action in {
                    "START_PENDING", "RECOVERY_CLAIM",
                }
                if pending_syslog:
                    resident_recovery_fault = "RESIDENT_ADMISSION_UNCONFIRMED"
                if intent.action == "STOP_REQUESTED":
                    if intent.stop_reason == "PAUSE":
                        # A killed launch can leave only the durable pause fence.
                        # The normal revocation gate must prove its original drain.
                        with shutdown_lock:
                            confirm_resident_revoke_locked()
                    return
                can_recover = intent.can_recover_in(runtime_admission.launch_id)
                if switch_rows and not can_recover:
                    return
                if intent.plan["mr_mesh_link"]:
                    if intent.mr_cycle is None:
                        resident_recovery_fault = "RESIDENT_MR_OWNER_UNBOUND"
                        return
                saved = read_saved_unattended_plan()["plan"]
                if saved is None:
                    if intent.plan["mr_mesh_link"] and not switch_rows:
                        resident_recovery_fault = "RESIDENT_MR_RECOVERY_UNCONFIRMED"
                    return
                if saved["period_seconds"] is None and (not saved["syslog"] or any(
                    saved[key] for key in ("quick_ping_targets", "heartbeat_targets", "mr_mesh_targets")
                )):
                    return
                if not can_recover:
                    if intent.plan["mr_mesh_link"] and intent.launch_id != runtime_admission.launch_id:
                        resident_recovery_fault = "RESIDENT_MR_RECOVERY_UNCONFIRMED"
                    return
                if switch_rows:
                    from netconsole.backend.v2_product_runtime_resident_plan import verify_resident_switch_recovery

                    verify_resident_switch_recovery(runtime_admission, intent)
                from netconsole.backend.v2_persistent_unattended import parse_saved_resident_start

                if ac_mesh_rows:
                    from netconsole.backend.v2_product_mesh_cycle import MeshCycleTarget

                    if runtime_ac is None or runtime_ac.cycle is None:
                        return
                    previous_targets = tuple(MeshCycleTarget(
                        str(row["device_id"]), str(row["address_id"]), row["role"], row["address"],
                    ) for row in ac_mesh_rows)
                    runtime_ac.cycle.read_resident_rounds(
                        origin_launch_id=intent.launch_id, cycle_id=intent.ac_mesh_cycle_id, targets=previous_targets,
                    )
                (targets, heartbeat, heartbeat_targets, mesh_targets, revision, period, ac_targets,
                 switch_targets, switch_endpoints, optical_targets, ac_mesh_targets, mr_radio_targets) = parse_saved_resident_start(
                    intent.plan, intent.syslog_revision,
                )
                recover_trackside_parents = getattr(app.state, "recover_trackside_parents", None)
                if recover_trackside_parents is not None and getattr(runtime_admission, "recovered_writer_launch_id", None):
                    # Settle retired parents before a new cycle acquires the site's collector lease.
                    recover_trackside_parents()
                results = start_unattended_plan(
                    Response(), str(site.site_id), binding["launch_id"], targets, heartbeat, heartbeat_targets,
                    mesh_targets, revision, period, ac_targets=ac_targets, resident_recovery=intent,
                    switch_targets=switch_targets, switch_endpoints=switch_endpoints,
                    optical_targets=optical_targets, ac_mesh_targets=ac_mesh_targets, mr_radio_targets=mr_radio_targets,
                )
                if any(result["status"] == "UNCONFIRMED" for result in results):
                    raise RuntimeError("resident unattended owner admission remains unconfirmed")
                if switch_rows or pending_syslog or optical_rows or ac_mesh_rows or mr_radio_rows:
                    resident_recovery_fault = None
            except (HTTPException, OSError, PermissionError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError) as exc:
                if intent is None:
                    resident_recovery_fault = _RESIDENT_JOURNAL_READ_UNCONFIRMED
                elif not intent.plan.get(SWITCH_PLAN_FIELD) and intent.plan["mr_mesh_link"] and resident_uncertain_prior is None:
                    resident_recovery_fault = "RESIDENT_MR_RECOVERY_UNCONFIRMED"
                _logger.error(
                    "RESIDENT_UNATTENDED_RECOVERY_BLOCKED site=%s error=%s",
                    site.site_id, exc.__class__.__name__,
                )

        def confirm_resident_revoke_locked() -> bool:
            nonlocal resident_stop_pending, resident_cycle_launch_id, resident_recovery_fault
            nonlocal resident_syslog_only_scope, resident_dedicated_owners
            resident_stop = resident_stop_pending
            if resident_stop is None:
                return True
            try:
                latest = runtime_admission.read_resident_plan_intent()
                if latest is not None:
                    # The journal verifies retired-launch evidence under the
                    # same transaction as the exact stop transition.
                    if latest != resident_stop:
                        return False
                    runtime_admission.append_resident_plan_event(
                        "REVOKED", plan=resident_stop.plan, syslog_revision=resident_stop.syslog_revision,
                        source_id=resident_stop.source_id, generation_id=resident_stop.generation_id, prior=resident_stop,
                    )
            except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                return False
            # The validated append-only history may already end in REVOKED
            # after an uncertain publication or an overlapping cycle stop.
            resident_cycle_launch_id = None
            resident_stop_pending = None
            resident_syslog_only_scope = None
            resident_recovery_fault = None
            resident_dedicated_owners = ()
            return True

        def request_resident_stop_locked(*, switch_syslog_run_id=None) -> bool:
            nonlocal resident_cycle_launch_id, resident_stop_pending, resident_uncertain_prior
            nonlocal resident_recovery_fault
            retry_unknown_journal = (switch_syslog_run_id is None
                                     and resident_recovery_fault == _RESIDENT_JOURNAL_READ_UNCONFIRMED)
            if (resident_stop_pending is None and runtime_admission is not None
                    and (resident_cycle_launch_id is not None or retry_unknown_journal)):
                try:
                    resident = runtime_admission.read_resident_plan_intent()
                    if switch_syslog_run_id is not None and (
                        resident is None or resident.switch_syslog_run_id != switch_syslog_run_id
                    ):
                        return True
                    confirmed_stop_retry = False
                    if retry_unknown_journal:
                        if resident_uncertain_prior is None:
                            if resident is None:
                                resident_recovery_fault = None
                                return True
                            resident_uncertain_prior = resident
                        elif resident != resident_uncertain_prior:
                            # A failed append may already have published the fence.
                            # Accept only this launch's fence for the exact record read.
                            confirmed_stop_retry = (resident is not None and resident.action == "STOP_REQUESTED"
                                and resident.launch_id == runtime_admission.launch_id
                                and resident.previous_sha256 == resident_uncertain_prior.record_sha256)
                            if not confirmed_stop_retry:
                                return False
                    if resident is not None and (resident.launch_id == resident_cycle_launch_id
                            or resident == resident_uncertain_prior or confirmed_stop_retry):
                        prior = resident_uncertain_prior
                        if prior is not None and resident != prior and resident_recovery_fault in {
                            "RESIDENT_ADMISSION_UNCONFIRMED", "RESIDENT_MR_RECOVERY_UNCONFIRMED",
                        }:
                            if (resident.plan_digest != prior.plan_digest
                                    or (resident.source_id, resident.generation_id, resident.syslog_revision)
                                    != (prior.source_id, prior.generation_id, prior.syslog_revision)):
                                return False
                            offset = resident.sequence - prior.sequence
                            if not (resident.action == "RECOVERY_CLAIM" and offset == 1
                                    or resident.action == "STOP_REQUESTED" and offset in {1, 2}):
                                return False
                        resident_stop_pending = resident if resident.action == "STOP_REQUESTED" else runtime_admission.append_resident_plan_event(
                            "STOP_REQUESTED", plan=resident.plan, syslog_revision=resident.syslog_revision,
                            source_id=resident.source_id, generation_id=resident.generation_id, prior=resident,
                        )
                        resident_cycle_launch_id = resident_stop_pending.launch_id
                        resident_uncertain_prior = None
                    elif resident_uncertain_prior is not None:
                        return False
                except (PermissionError, OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                    return False
            return True

        # In-memory only: an explicit stop must survive ordinary Product quit
        # until this same launch records it. A killed writer with no durable
        # stop record cannot tell its successor what the operator requested.
        explicit_resident_stop = False

        def _drain_unattended_and_revoke_locked():
            nonlocal resident_stop_retry
            if not request_resident_stop_locked():
                if resident_recovery_fault == _RESIDENT_JOURNAL_READ_UNCONFIRMED:
                    resident_stop_retry = True
                # Journal failure blocks durable closure, not revocation
                # of this launch's in-memory admission or stop signals.
                request_shutdown()
                return "pending"
            result = _probe_shutdown_locked()
            if result == "closed":
                # A concurrent start can publish after the first journal read.
                # The native probe has now closed admission and drained the start request.
                resident_stop_retry = not request_resident_stop_locked()
                if resident_stop_retry or not confirm_resident_revoke_locked():
                    return "pending"
            return result

        def stop_unattended_and_revoke():
            nonlocal explicit_resident_stop
            with shutdown_lock:
                explicit_resident_stop = True
                return _drain_unattended_and_revoke_locked()

        def stop_for_product_quit():
            if not shutdown_lock.acquire(blocking=False):
                return "pending"
            try:
                if explicit_resident_stop:
                    return _drain_unattended_and_revoke_locked()
                # Normal quit with no explicit stop keeps the resident intent
                # for a successor to renew under the existing recovery rules.
                return _probe_shutdown_locked()
            finally:
                shutdown_lock.release()

        recover_resident_unattended_plan()
        install_persistent_unattended_routes(
            app, binding, lease_active=site.active, snapshot=unattended_snapshot,
            drain=None if prior_launch_readonly else stop_unattended_and_revoke,
            tasks_snapshot=unattended_tasks_snapshot,
            start_plan=start_unattended_plan if runtime_admission is not None else None,
            stop_finite_plan=stop_finite_unattended_plan if runtime_admission is not None else None,
            read_saved_plan=read_saved_unattended_plan if runtime_metadata is not None else None,
            save_saved_plan=save_saved_unattended_plan if runtime_metadata is not None else None,
            delete_saved_plan=delete_saved_unattended_plan if runtime_metadata is not None else None,
            pause_saved_plan=pause_saved_unattended_plan if runtime_metadata is not None else None,
            resume_saved_plan=resume_saved_unattended_plan if runtime_metadata is not None else None,
        )

        def product_probe_shutdown():
            signal_failures = signal_local_product_shutdowns()
            result = stop_for_product_quit()
            if signal_failures:
                return "pending"
            if runtime_terminal is not None and not drain_confirmed(lambda: runtime_terminal.shutdown_drained):
                return "pending"
            if not drain_confirmed(lambda: local_host_diagnostic.shutdown_drained):
                return "pending"
            if not drain_confirmed(lambda: local_tcp_diagnostic.shutdown_drained):
                return "pending"
            if not drain_confirmed(app.state.local_mesh_shutdown_drained):
                return "pending"
            if vehicle_quality_exports is not None and not drain_confirmed(lambda: vehicle_quality_exports.shutdown_drained):
                return "pending"
            if fit_replay_admission is not None and not drain_confirmed(lambda: fit_replay_admission.shutdown_drained):
                return "pending"
            return result

        app.state.probe_owned_shutdown = product_probe_shutdown
        if type(write_session) is PersistentCatalogWriteSession:
            def capture_catalog_successor():
                # Private Host-only snapshot after the real collector drain.
                # A writer updates its receipt only after all native generation
                # publications have independently read back successfully.
                if terminal_result() != "closed" or not write_session.is_available(site.active):
                    return None
                return write_session.receipt if write_session.receipt != catalog_write_owner.receipt else None

            app.state.capture_catalog_successor = capture_catalog_successor
        elif runtime_metadata is not None:
            original_runtime_receipt = runtime_metadata.static_receipt
            def capture_runtime_catalog_successor():
                if terminal_result() != "closed":
                    return None
                with runtime_metadata.hold_site():
                    return runtime_metadata.static_receipt if runtime_metadata.static_receipt != original_runtime_receipt else None

            app.state.capture_catalog_successor = capture_runtime_catalog_successor
            app.state.catalog_successor_is_runtime = True
        try:
            yield app
        finally:
            result = product_probe_shutdown()
            if result != "closed":
                raise RuntimeError(shutdown_error or "native terminal shutdown unconfirmed")
