"""Read the V2 AC FIT-AP resource snapshot through the authenticated Catalog."""

import json
import re
import sqlite3
from contextlib import closing, nullcontext
from functools import partial
from hashlib import sha256

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import fit_ap_serial_fingerprint
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.parsers.h3c.ac.state_mapper import (
    FIT_AP_RUNNING_STATE_DISPLAYS, FIT_AP_RUNNING_STATE_TOKENS, STATE_DISPLAY, normalize_fit_ap_state_token,
)
from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods
from netconsole.repositories.v2_persistent_device_metadata import _record as read_device_metadata_record
from netconsole.repositories.v2_persistent_device_replacement import read_device_replacement_ids
from netconsole.repositories.v2_persistent_fit_ap_discovery import _serial_claimants
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    _read_matching_mac_periods, fit_ap_mac_period_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    read_fit_ap_resource_current, read_fit_ap_resource_snapshot_event_page,
)

_NO_STORE = {"Cache-Control": "no-store"}


def _has_recorded_mac_identity(static, ap):
    return fit_ap_mac_period_schema_present(static) and static.execute(
        "SELECT 1 FROM fit_ap_mac_periods WHERE fit_ap_id=? LIMIT 1", (ap,),
    ).fetchone() is not None


def _read_replacement_observation(static, current, *, ap, ac, assignment_period):
    metadata = read_device_metadata_record(static, ap)
    serial = fit_ap_serial_identity_key(metadata.serial) if metadata is not None else ""
    if not serial or _serial_claimants(static, serial) != (ap,):
        return "unknown", "ap_serial_unconfirmed", None
    matches = [item for item in current["items"] if fit_ap_serial_identity_key(item.get("serial_number")) == serial]
    if len(matches) != 1:
        return "unknown", "ap_assignment_unconfirmed", None
    match = matches[0]
    mac = normalize_mac_key(match.get("ap_mac"))
    captured = current.get("assignment_periods", {}).get(fit_ap_serial_fingerprint(match.get("serial_number")))
    if (mac is None or captured != (ap, assignment_period)
            or sum(normalize_mac_key(item.get("ap_mac")) == mac for item in current["items"]) != 1):
        return "unknown", "ap_assignment_unconfirmed", None
    periods = _read_matching_mac_periods(static, "AP_CHASSIS_MAC", mac, current["observed_at_ns"])
    if len(periods) != 1 or (periods[0].fit_ap_id, periods[0].ac_id, periods[0].assignment_period, periods[0].vendor) != (
        ap, ac, assignment_period, "H3C",
    ):
        return "unknown", "ap_assignment_unconfirmed", None
    return "observed", None, match


def _id(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE) from None


def _history_timestamp(value: str) -> int:
    if re.fullmatch(r"0|[1-9][0-9]{0,18}", value) is None:
        raise ValueError("noncanonical AC resource History timestamp")
    parsed = int(value)
    if parsed > (1 << 63) - 1:
        raise ValueError("AC resource History timestamp is too large")
    return parsed


def _connection_history_window(from_ns, before_ns, after_ns, after_task_id):
    try:
        start, before = _history_timestamp(from_ns), _history_timestamp(before_ns)
        if (after_ns is None) != (after_task_id is None):
            raise ValueError("incomplete History cursor")
        after = None if after_ns is None else (_history_timestamp(after_ns), _id(after_task_id))
        if not 0 <= start < before or before - start > 31 * 86400 * 10**9:
            raise ValueError("invalid History window")
        if after is not None and not start <= after[0] < before:
            raise ValueError("invalid History cursor")
        return start, before, after
    except ValueError:
        raise HTTPException(400, "invalid AC connection History window or cursor", headers=_NO_STORE) from None


def _reported_states(items: list[dict]) -> dict[str, int]:
    """Count only explicit AP state in the selected immutable AC observation.

    Radio Up/Down and supplemental address-only rows are not AP online
    evidence. H3C joining/configuration/idle states are kept separate from
    explicit offline reports; unrecognized or conflicting evidence is unknown.
    """
    counts = {"running": 0, "offline": 0, "other_known": 0, "unknown": 0}
    for item in items:
        categories = set()
        for key in ("state_raw", "state"):
            value = item.get(key)
            if type(value) is not str or not value.strip():
                continue
            token = normalize_fit_ap_state_token(value)
            if token in FIT_AP_RUNNING_STATE_TOKENS or value.strip().casefold() in FIT_AP_RUNNING_STATE_DISPLAYS:
                categories.add("running")
            elif token in {"OFFLINE", "DOWN"} or value.strip() == "离线":
                categories.add("offline")
            elif token in STATE_DISPLAY or token == "IDLE":
                categories.add("other_known")
            else:
                categories.add("unknown")
        counts[next(iter(categories)) if len(categories) == 1 else "unknown"] += 1
    return counts


def install_persistent_fit_ap_resources_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductAcResourceOwner | None = None, runtime_owner=None, runtime=None,
) -> None:
    if owner is not None and (
        type(owner) is not ProductAcResourceOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("AC resource owner differs from authenticated Catalog scope")
    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
        if (type(runtime_owner) is not ProductRuntimeAcResourceCoordinator
                or not runtime_owner.matches(runtime_owner.live_static_enrollment.catalog,launch_id)
                or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
            raise ValueError("runtime AC resource owner differs from authenticated Catalog scope")

    def exact_current(ac,address,*,include_assignment_periods=False):
        if not site.active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            if runtime_owner is not None:
                return runtime_owner.read_current(ac_id=ac,address_id=address,include_assignment_periods=include_assignment_periods)
            if owner is not None and "dynamic" not in site.domains:
                return owner.read_current(ac_id=ac,address_id=address,include_assignment_periods=include_assignment_periods)
            return read_fit_ap_resource_current(site,ac_id=ac,address_id=address)
        except PermissionError:
            raise HTTPException(403,"operator AC resource read scope required",headers=_NO_STORE) from None
        except LookupError:
            raise HTTPException(404,"AC resource target is not enrolled",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,TypeError,ValueError,RuntimeError):
            raise HTTPException(503,"AC resource Current is unavailable",headers=_NO_STORE) from None

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail")
    def ac_fit_ap_resource_detail(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str, fit_ap_id: str, source_id: str | None = None,
        generation_id: str | None = None, observed_at_ns: str | None = None, evidence: str | None = None,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "FIT-AP detail scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "ac_id", "address_id", "fit_ap_id",
                   "source_id", "generation_id", "observed_at_ns", "evidence"}
        if len(keys) != len(set(keys)) or set(keys) - allowed:
            raise HTTPException(400, "invalid FIT-AP detail scope", headers=_NO_STORE)
        proof_values = (source_id, generation_id, observed_at_ns, evidence)
        if any(value is not None for value in proof_values) and any(value is None for value in proof_values):
            raise HTTPException(400, "complete AC observation binding required", headers=_NO_STORE)
        ac, address, ap = map(_id, (ac_id, address_id, fit_ap_id))
        try:
            with closing(site._open("static")) as static:
                static.execute("PRAGMA query_only=ON").close()
                static.execute("BEGIN").close()
                rows = static.execute(
                    "SELECT ac.name,ap.name,EXISTS ("
                    "SELECT 1 FROM fit_ap_ac peer JOIN devices other ON other.device_id=peer.fit_ap_id "
                    "WHERE peer.ac_id=r.ac_id AND peer.fit_ap_id<>r.fit_ap_id "
                    "AND other.kind='fit_ap' AND other.retired=0 AND other.name=ap.name) "
                    "FROM fit_ap_ac r "
                    "JOIN devices ac ON ac.device_id=r.ac_id "
                    "JOIN devices ap ON ap.device_id=r.fit_ap_id "
                    "JOIN management_addresses a ON a.device_id=ac.device_id "
                    "WHERE r.ac_id=? AND r.fit_ap_id=? AND a.address_id=? "
                    "AND ac.kind='ac' AND ac.retired=0 AND ap.kind='fit_ap' AND ap.retired=0",
                    (ac, ap, address),
                ).fetchall()
                if len(rows) != 1:
                    raise HTTPException(404, "FIT-AP is not enrolled under this AC address", headers=_NO_STORE)
                ac_name, ap_name, conflicting_ap = rows[0]
                assignment_period = read_fit_ap_assignment_periods(static, (ap,)).get(ap, 0)
                predecessor, _ = read_device_replacement_ids(static, ap)
                recorded_mac_identity = _has_recorded_mac_identity(static, ap)
                metadata = read_device_metadata_record(static, ap)
                archive_serial = fit_ap_serial_identity_key(metadata.serial) if metadata is not None else ""
                retired_peers = static.execute(
                    "SELECT other.device_id FROM fit_ap_ac peer JOIN devices other ON other.device_id=peer.fit_ap_id "
                    "WHERE peer.ac_id=? AND other.kind='fit_ap' AND other.retired=1 AND other.name=?",
                    (ac, ap_name),
                ).fetchall()
                serial_claimed_by_retired_ap = False
                if archive_serial:
                    for (retired_ap,) in retired_peers:
                        retired_metadata = read_device_metadata_record(static, retired_ap)
                        if (retired_metadata is not None
                            and fit_ap_serial_identity_key(retired_metadata.serial) == archive_serial):
                            serial_claimed_by_retired_ap = True
                            break
            current = exact_current(ac, address, include_assignment_periods=(
                assignment_period > 0 or predecessor is not None or recorded_mac_identity))
            replacement_observation = None
            with closing(site._open("static")) as static:
                static.execute("BEGIN").close()
                current_ap = static.execute("SELECT r.ac_id,d.retired FROM fit_ap_ac r JOIN devices d ON d.device_id=r.fit_ap_id "
                                            "WHERE r.fit_ap_id=?", (ap,)).fetchone()
                if (current_ap != (ac, 0) or read_fit_ap_assignment_periods(static, (ap,)).get(ap, 0) != assignment_period
                        or read_device_replacement_ids(static, ap)[0] != predecessor
                        or _has_recorded_mac_identity(static, ap) != recorded_mac_identity):
                    raise HTTPException(409, "FIT-AP controller assignment changed", headers=_NO_STORE)
                if (predecessor is not None or recorded_mac_identity) and current["status"] == "observed":
                    replacement_observation = _read_replacement_observation(static, current, ap=ap, ac=ac,
                                                                           assignment_period=assignment_period)
        except HTTPException:
            raise
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "FIT-AP detail Catalog is unavailable", headers=_NO_STORE) from None
        if current["status"] != "observed":
            if any(value is not None for value in proof_values):
                raise HTTPException(409, "AC resource observation is no longer available", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id,
                "ac_id": encode_id(ac), "address_id": encode_id(address), "fit_ap_id": encode_id(ap),
                "ac_name": ac_name, "ap_name": ap_name, "status": "unknown",
                "reason": "current_absent", "source_id": None, "generation_id": None,
                "observed_at_ns": None, "evidence": None, "resource": None,
            }
        actual = (current["source_id"], current["generation_id"], current["observed_at_ns"], current["evidence"])
        if any(value is not None for value in proof_values):
            expected = (_id(source_id), _id(generation_id), _id(observed_at_ns), evidence)
            if re.fullmatch(r"[a-f0-9]{64}", evidence or "") is None or actual != expected:
                raise HTTPException(409, "AC resource observation changed", headers=_NO_STORE)
        matches = [item for item in current["items"] if item.get("ap_name") == ap_name]
        if replacement_observation is not None:
            status, reason, resource = replacement_observation
        elif not matches:
            status, reason, resource = "unknown", "not_in_observation", None
        elif conflicting_ap or len(matches) != 1:
            status, reason, resource = "ambiguous", "ap_name_not_unique", None
        else:
            reported = matches[0].get("serial_number")
            reported_serial = fit_ap_serial_identity_key(reported) if isinstance(reported, str) else ""
            if archive_serial and reported_serial and (archive_serial != reported_serial or serial_claimed_by_retired_ap):
                status, reason, resource = "unknown", "ap_serial_conflict", None
            elif retired_peers and not (archive_serial and reported_serial):
                # The immutable AC snapshot can outlive the FIT-AP using this name.
                status, reason, resource = "unknown", "ap_serial_unconfirmed", None
            else:
                captured_period = current.get("assignment_periods", {}).get(fit_ap_serial_fingerprint(reported))
                if assignment_period and (
                    not archive_serial or archive_serial != reported_serial or captured_period != (ap, assignment_period)
                    or sum(fit_ap_serial_identity_key(item.get("serial_number")) == reported_serial
                           for item in current["items"]) != 1
                ):
                    status, reason, resource = "unknown", "ap_assignment_unconfirmed", None
                else:
                    status, reason, resource = "observed", None, matches[0]
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "address_id": encode_id(address), "fit_ap_id": encode_id(ap),
            "ac_name": ac_name, "ap_name": ap_name, "status": status, "reason": reason,
            "source_id": encode_id(current["source_id"]),
            "generation_id": encode_id(current["generation_id"]),
            "observed_at_ns": str(current["observed_at_ns"]),
            "evidence": current["evidence"], "resource": resource,
        }

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/export")
    def export_current(request:Request,site_id:str,requested_launch_id:str,ac_id:str,address_id:str,role:str,
                       address:str,source_id:str,generation_id:str,observed_at_ns:str,evidence:str):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"AC observation export scope changed",headers=_NO_STORE)
        keys=[key for key,_ in request.query_params.multi_items()]
        if set(keys)!={"site_id","requested_launch_id","ac_id","address_id","role","address","source_id","generation_id","observed_at_ns","evidence"} or len(keys)!=len(set(keys)):
            raise HTTPException(400,"exact AC observation export scope required",headers=_NO_STORE)
        if role not in {"PRIMARY","BACKUP"} or re.fullmatch("[a-f0-9]{64}",evidence) is None:
            raise HTTPException(400,"invalid AC observation export scope",headers=_NO_STORE)
        ac,endpoint=_id(ac_id),_id(address_id)
        expected=(_id(source_id),_id(generation_id),_id(observed_at_ns),evidence)
        current=exact_current(ac,endpoint)
        if current.get("status")!="observed" or (current["source_id"],current["generation_id"],current["observed_at_ns"],current["evidence"])!=expected:
            raise HTTPException(409,"AC observation changed; refresh before export",headers=_NO_STORE)
        try:
            from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
            from netconsole.repositories.v2_integer_catalog import IntegerCatalog
            from netconsole.application.rail_transit.v2_fit_ap_inventory_export import build_fit_ap_observation_workbook
            target=preview_runtime_target(site,ac,endpoint)
            catalog=IntegerCatalog(site)
            detail,profile=catalog.get_device(ac,limit=1),catalog.get_site_profile()
            if (target.kind,target.role,target.address)!=("ac",role,address) or detail is None:
                raise PermissionError("AC observation address changed")
            payload=build_fit_ap_observation_workbook(current,site_name=None if profile is None else profile.display_name,ac_name=detail.device.name,role=role,address=address)
            if not site.active():raise PermissionError("AC observation lease ended")
        except OverflowError:
            raise HTTPException(413,"AC observation workbook exceeds limits",headers=_NO_STORE) from None
        except PermissionError:
            raise HTTPException(409,"AC observation target changed",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,ValueError,TypeError,RuntimeError):
            raise HTTPException(503,"AC observation workbook unavailable",headers=_NO_STORE) from None
        return Response(payload,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={**_NO_STORE,
            "Content-Disposition":'attachment; filename="netconsole-v2-ac-observation.xlsx"',"Content-Length":str(len(payload))})

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/unauthenticated")
    def current_unauthenticated(request:Request,response:Response,site_id:str,requested_launch_id:str,
            ac_id:str,address_id:str,role:str,address:str,source_id:str,generation_id:str,observed_at_ns:str,evidence:str,
            offset:int=Query(0,ge=0,le=1_000_000),limit:int=Query(100,ge=1,le=1000)) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"AC unauthenticated scope changed",headers=_NO_STORE)
        keys=[key for key,_ in request.query_params.multi_items()]
        required={"site_id","requested_launch_id","ac_id","address_id","role","address","source_id","generation_id","observed_at_ns","evidence"}
        if not required<=set(keys) or set(keys)-required-{"offset","limit"} or len(keys)!=len(set(keys)):
            raise HTTPException(400,"exact AC unauthenticated scope required",headers=_NO_STORE)
        if role not in {"PRIMARY","BACKUP"} or re.fullmatch("[a-f0-9]{64}",evidence) is None or len(address)>45:
            raise HTTPException(400,"invalid AC unauthenticated scope",headers=_NO_STORE)
        if runtime_owner is None or not site.active():
            raise HTTPException(503,"native AC unauthenticated read scope unavailable",headers=_NO_STORE)
        ac,endpoint,source,generation,stamp=map(_id,(ac_id,address_id,source_id,generation_id,observed_at_ns))
        try:
            report=runtime_owner.read_unauthenticated(ac_id=ac,address_id=endpoint,role=role,address=address,
                source_id=source,generation_id=generation,observed_at_ns=stamp,evidence=evidence)
        except PermissionError:
            raise HTTPException(409,"AC unauthenticated selected evidence changed",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,ValueError,TypeError,RuntimeError):
            raise HTTPException(503,"AC unauthenticated evidence unavailable",headers=_NO_STORE) from None
        total=len(report["items"]) if report["status"]=="observed" else None
        if offset and (total is None or offset>=total):
            raise HTTPException(409,"AC unauthenticated page scope changed",headers=_NO_STORE)
        end=0 if total is None else min(offset+limit,total)
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"ac_id":encode_id(ac),"address_id":encode_id(endpoint),
            "role":role,"address":address,"source_id":encode_id(source),"generation_id":encode_id(generation),
            "observed_at_ns":str(stamp),"evidence":evidence,"status":report["status"],"reason":report["reason"],
            "items":report["items"][offset:end],"total_count":total,"next_offset":end if total is not None and end<total else None}

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources")
    def ac_fit_ap_resources(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str, limit: int = Query(100, ge=1, le=1000),
        cursor: str | None = Query(None, max_length=74), group_name: str | None = Query(None, max_length=200),
        ungrouped: bool = False, search: str = Query("", max_length=200),
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "persistent V2 AC resource scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed_keys = {
            "site_id", "requested_launch_id", "ac_id", "address_id",
            "limit", "cursor", "group_name", "ungrouped", "search",
        }
        if len(set(keys)) != len(keys) or set(keys) - allowed_keys:
            raise HTTPException(400, "invalid AC resource page scope", headers=_NO_STORE)
        if (group_name is not None and (not group_name.strip() or ungrouped)):
            raise HTTPException(400, "invalid AC resource group filter", headers=_NO_STORE)
        requested = None if cursor is None else re.fullmatch(r"([a-f0-9]{64}):([1-9][0-9]{0,8})", cursor)
        if cursor is not None and requested is None:
            raise HTTPException(400, "invalid AC resource cursor", headers=_NO_STORE)
        # FastAPI has already validated the bounded limit; identity and site
        # checks remain explicit because this route is also exposed in copies.
        ac, address = _id(ac_id), _id(address_id)
        current=exact_current(ac,address)
        snapshot_items = current["items"]
        group_names = sorted({
            item["group_name"] for item in snapshot_items
            if type(item.get("group_name")) is str and item["group_name"].strip()
        })
        if group_name is not None:
            filtered_items = [item for item in snapshot_items if item.get("group_name") == group_name]
        elif ungrouped:
            filtered_items = [
                item for item in snapshot_items
                if type(item.get("group_name")) is not str or not item["group_name"].strip()
            ]
        else:
            filtered_items = snapshot_items
        search_key = search.strip().casefold()
        if search_key:
            normalized_mac_search = normalize_mac_key(search_key)
            filtered_items = [
                item for item in filtered_items
                if any(
                    search_key in str(item.get(field) or "").casefold()
                    for field in ("ap_name", "ap_ip", "ap_mac")
                ) or (
                    normalized_mac_search is not None
                    and normalized_mac_search == normalize_mac_key(item.get("ap_mac"))
                )
            ]
        total = len(snapshot_items)
        filtered_total = len(filtered_items)
        offset = 0 if requested is None else int(requested[2])
        observation = None
        if current["status"] == "observed":
            # Bind continuation to the exact Current observation and filter.
            observation_scope = (
                site.site_id, launch_id, ac, address, current["source_id"],
                current["generation_id"], current["observed_at_ns"], current["evidence"],
                group_name, ungrouped, search_key,
            )
            observation = sha256(json.dumps(observation_scope).encode("utf-8")).hexdigest()
        if requested is not None and (requested[1] != observation or offset >= filtered_total):
            raise HTTPException(409, "AC resource observation changed", headers=_NO_STORE)
        end = min(offset + limit, filtered_total)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "address_id": encode_id(address),
            "status": current["status"],
            "source_id": None if current.get("source_id") is None else encode_id(current["source_id"]),
            "generation_id": None if current.get("generation_id") is None else encode_id(current["generation_id"]),
            "observed_at_ns": None if current.get("observed_at_ns") is None else str(current["observed_at_ns"]),
            "evidence": current.get("evidence"), "items": filtered_items[offset:end],
            "reported_states": _reported_states(snapshot_items) if observation is not None else None,
            "group_names": group_names, "total_count": total, "filtered_total_count": filtered_total,
            "next_cursor": f"{observation}:{end}" if end < filtered_total else None,
        }

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events")
    def ac_fit_ap_resource_history_events(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str,
        from_ns: str, before_ns: str, after_ns: str | None = None, after_task_id: str | None = None,
        limit: int = Query(100, ge=1, le=100),
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "AC resource History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "ac_id", "address_id",
                   "from_ns", "before_ns", "after_ns", "after_task_id", "limit"}
        if len(keys) != len(set(keys)) or set(keys) - allowed:
            raise HTTPException(400, "invalid AC resource History event scope", headers=_NO_STORE)
        if (after_ns is None) != (after_task_id is None):
            raise HTTPException(400, "complete AC resource History cursor required", headers=_NO_STORE)

        from netconsole.application.rail_transit.v2_persistent_ac_resources import verify_ac_resource_history_snapshot
        from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import read_observed_fit_ap_assignments
        from netconsole.application.rail_transit.v2_fit_ap_connection_time_updates import (
            project_capwap_establishment_updates, read_verified_connection_times,
        )
        from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import (
            index_fit_ap_snapshot_identity, project_fit_ap_snapshot_events,
        )
        from netconsole.backend.v2_product_tasks_history import _verify_task_raw_file_identity
        from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list

        try:
            ac, address = map(_id, (ac_id, address_id))
            start, before = _history_timestamp(from_ns), _history_timestamp(before_ns)
            after = None if after_ns is None else (_history_timestamp(after_ns), _id(after_task_id))
            captures = {}
            address_conflicts = {}
            identities = {}
            assignments = {}
            connection_time_updates = []
            previous_times = None
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, _):
                predecessor, snapshots, more = read_fit_ap_resource_snapshot_event_page(
                    owned, ac_id=ac, address_id=address,
                    from_ns=start, before_ns=before, after=after, limit=limit,
                )
                ordered_snapshots = ([predecessor] if predecessor is not None else []) + snapshots
                for snapshot in ordered_snapshots:
                    item, payload, capture = verify_ac_resource_history_snapshot(owned, snapshot)
                    if root is not None:
                        _verify_task_raw_file_identity(root, owned, item, payload)
                    outputs = json.loads(payload)
                    if capture is not None:
                        captures[item.task_id] = capture
                        inventory = parse_wlan_ap_list(outputs["display wlan ap all"])
                        identities[item.task_id], address_conflicts[item.task_id] = index_fit_ap_snapshot_identity(
                            inventory, outputs["display wlan ap all address"],
                        )
                        assignments[item.task_id] = read_observed_fit_ap_assignments(outputs, inventory)
                    current_times = read_verified_connection_times(snapshot, outputs, capture)
                    connection_time_updates.extend(project_capwap_establishment_updates(previous_times, current_times))
                    previous_times = current_times
            projected = project_fit_ap_snapshot_events(
                ordered_snapshots, captures=captures, address_conflicts=address_conflicts,
                identities=identities, assignments=assignments,
            )
        except HTTPException:
            raise
        except (PermissionError, LookupError):
            raise HTTPException(404, "AC resource History target is unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC resource History evidence is unavailable", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        return {
            "model": "netconsole-v2-ac-fit-ap-history-events", "schema_version": 1,
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "address_id": encode_id(address),
            "from_ns": str(start), "before_ns": str(before),
            "coverage": "COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS",
            "projection": "EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE",
            "scanned_snapshots": len(snapshots), "events": projected["events"],
            "capwap_establishment_updates": connection_time_updates,
            "unresolved": projected["unresolved"], "has_more": more,
            "next_cursor": ({"observed_at_ns": str(snapshots[-1]["observed_at_ns"]),
                              "task_id": encode_id(snapshots[-1]["task_id"])} if more else None),
        }

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/switch-over-report")
    def ac_fit_ap_switch_over_report(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        task_id: str, session_id: str, receipt_sha256: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "AC switch-over History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "task_id", "session_id", "receipt_sha256"}
        if len(keys) != len(allowed) or set(keys) != allowed or re.fullmatch(r"[0-9a-f]{64}", receipt_sha256) is None:
            raise HTTPException(400, "invalid AC switch-over History scope", headers=_NO_STORE)

        from netconsole.application.rail_transit.v2_persistent_ac_resources import read_ac_switch_over_report
        from netconsole.backend.v2_product_tasks_history import _verify_task_raw_file_identity

        try:
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, _):
                report, item, payload = read_ac_switch_over_report(owned, _id(task_id), _id(session_id), receipt_sha256)
                if root is not None:
                    _verify_task_raw_file_identity(root, owned, item, payload)
        except (PermissionError, LookupError):
            raise HTTPException(404, "AC switch-over History evidence is unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC switch-over History evidence could not be verified", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **report}

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/connection-history")
    def ac_fit_ap_connection_history(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str, role: str, address: str, ap_mac: str,
        from_ns: str, before_ns: str, after_ns: str | None = None, after_task_id: str | None = None,
        limit: int = Query(16, ge=1, le=16),
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "AC connection History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "ac_id", "address_id", "role", "address", "ap_mac",
                   "from_ns", "before_ns", "after_ns", "after_task_id", "limit"}
        mac = normalize_mac_key(ap_mac)
        if (len(keys) != len(set(keys)) or set(keys) - allowed or mac is None
                or role not in {"PRIMARY", "BACKUP"} or not address or len(address) > 253 or "%" in address
                or (after_ns is None) != (after_task_id is None)):
            raise HTTPException(400, "invalid AC connection History scope", headers=_NO_STORE)
        ac, address_key = map(_id, (ac_id, address_id))
        start, before, after = _connection_history_window(from_ns, before_ns, after_ns, after_task_id)
        from netconsole.application.rail_transit.v2_persistent_ac_resources import read_ac_connection_observation
        from netconsole.backend.v2_product_tasks_history import _verify_task_raw_file_identity

        try:
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, _):
                _, snapshots, more = read_fit_ap_resource_snapshot_event_page(
                    owned, ac_id=ac, address_id=address_key, from_ns=start, before_ns=before,
                    after=after, limit=limit, include_predecessor=False,
                )
                verify_raw = partial(_verify_task_raw_file_identity, root, owned) if root is not None else None
                observations = [read_ac_connection_observation(
                    owned, snapshot, mac=mac, role=role, address=address, verify_raw=verify_raw,
                ) for snapshot in snapshots]
        except (PermissionError, LookupError):
            raise HTTPException(404, "AC connection History target is unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC connection History evidence is unavailable", headers=_NO_STORE) from None

        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "address_id": encode_id(address_key), "role": role, "address": address,
            "ap_mac": mac, "from_ns": str(start), "before_ns": str(before),
            "observations": observations,
            "next_cursor": ({"observed_at_ns": str(snapshots[-1]["observed_at_ns"]),
                              "task_id": encode_id(snapshots[-1]["task_id"])} if more else None),
        }

    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/assignment-connection-history")
    def fit_ap_assignment_connection_history(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, fit_ap_id: str, assignment_period: str, from_ns: str, before_ns: str,
        after_ns: str | None = None, after_task_id: str | None = None,
        limit: int = Query(16, ge=1, le=16),
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "FIT-AP assignment History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "ac_id", "fit_ap_id", "assignment_period",
                   "from_ns", "before_ns", "after_ns", "after_task_id", "limit"}
        if len(keys) != len(set(keys)) or set(keys) - allowed:
            raise HTTPException(400, "invalid FIT-AP assignment History query", headers=_NO_STORE)
        ac, ap = map(_id, (ac_id, fit_ap_id))
        period = 0 if assignment_period == "0" else _id(assignment_period)
        start, before, after = _connection_history_window(from_ns, before_ns, after_ns, after_task_id)

        from netconsole.application.rail_transit.v2_persistent_ac_resources import read_ac_connection_observation
        from netconsole.backend.v2_product_tasks_history import _verify_task_raw_file_identity

        try:
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, _):
                _, snapshots, more = read_fit_ap_resource_snapshot_event_page(
                    owned, ac_id=ac, address_id=None, assignment=(ap, period),
                    from_ns=start, before_ns=before, after=after, limit=limit, include_predecessor=False,
                )
                verify_raw = partial(_verify_task_raw_file_identity, root, owned) if root is not None else None
                observations = []
                for snapshot in snapshots:
                    row = read_ac_connection_observation(
                        owned, snapshot, assignment=(ap, period), verify_raw=verify_raw,
                    )
                    if row is not None:
                        observations.append(row)
        except (PermissionError, LookupError):
            raise HTTPException(404, "FIT-AP assignment History target is unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "FIT-AP assignment History evidence is unavailable", headers=_NO_STORE) from None

        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        return {
            "model": "netconsole-v2-fit-ap-assignment-connection-history", "schema_version": 1,
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "fit_ap_id": encode_id(ap), "fit_ap_assignment_period": str(period),
            "from_ns": str(start), "before_ns": str(before), "observations": observations,
            "time_basis": "VERIFIED_AC_OBSERVATION_NS_BEFORE_EXCLUSIVE",
            "scanned_snapshots": len(snapshots),
            "next_cursor": ({"observed_at_ns": str(snapshots[-1]["observed_at_ns"]),
                             "task_id": encode_id(snapshots[-1]["task_id"])} if more else None),
        }
