"""Trackside AP business surface on the authenticated integer Catalog."""
from contextlib import ExitStack, closing, contextmanager
import json
import math
import re
import sqlite3

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_ac_resources import _current_ac_history_item, verify_native_ac_current
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import read_capture_fit_ap_identity_periods
from netconsole.application.rail_transit.v2_trackside_ap_export import build_trackside_ap_workbook
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_optical import _verify_native_optical_page
from netconsole.backend.v2_product_runtime_switch_lldp import _verify_native_lldp_current
from netconsole.backend.v2_product_runtime_switch_ports import _verified_native_port_current
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.optical_rx_threshold import OPTICAL_BUSINESS_RX_MIN_DBM
from netconsole.core.paths import PathResolver
from netconsole.core.settings import (SettingsConflictError, SettingsFileInvalidError,
    read_optical_rx_threshold_snapshot, save_optical_rx_threshold)
from netconsole.repositories.v2_persistent_collector_source import read_local_source_identity
from netconsole.repositories.v2_persistent_switch_ports import _read_ports
from netconsole.repositories.v2_persistent_trackside_ap import (read_trackside_ap_business, read_trackside_ap_inventory_summary,
    read_trackside_ap_placement, read_trackside_ap_selection, TracksideEvidenceScopeLimit, validate_trackside_ap_evidence_filters)
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

_NO_STORE = {"Cache-Control": "no-store"}
_OPTICAL_PROOF_ERRORS = (OSError, ValueError, RuntimeError, sqlite3.DatabaseError)
_OPTICAL_SETTINGS_PATH = "/api/v2/integer/catalog/trackside-ap/optical-settings"
_OPTICAL_SETTINGS_QUERY = {"site_id", "requested_launch_id"}


@contextmanager
def _hold_native_trackside_optical_verifier(runtime, site, root):
    """Use the already-held lease; never allocate a source or retry a capture."""
    with ExitStack() as held:
        try:
            _, _, local, file_id = held.enter_context(hold_profile(runtime))
            if local is None:
                if runtime._local_profile_id is not None:
                    raise ValueError("trackside optical source profile disappeared")
            elif (local.state != "COMMITTED" or file_id != runtime._local_profile_id
                  or not read_local_source_identity(site, local.source_id, local.generation_id, local.name)):
                raise ValueError("trackside optical source profile differs")
        except _OPTICAL_PROOF_ERRORS:
            # Provenance is unavailable; don't guess which candidates are local.
            yield lambda *_: False
            return

        def verify(fit_ap_id, address_id, rows):
            try:
                target = preview_runtime_target(site, fit_ap_id, address_id)
                _verify_native_optical_page(site, root, rows, fit_ap_id=fit_ap_id,
                                            address_id=address_id, target=target, local=local)
            except _OPTICAL_PROOF_ERRORS:
                return False
            return True

        yield verify


_STATUS_PROOF_ERRORS = (OSError, ValueError, RuntimeError, sqlite3.DatabaseError)


@contextmanager
def _hold_native_trackside_lldp_verifier(runtime, site, root):
    """Prove bounded association candidates using the existing LLDP reader."""
    with ExitStack() as held:
        try:
            _, _, local, file_id = held.enter_context(hold_profile(runtime))
            # A missing collection profile does not invalidate independent LLDP.
            # Indexed native observations still require exact History/Raw proof.
            if local is not None and (local.state != "COMMITTED" or file_id != runtime._local_profile_id
                  or not read_local_source_identity(site, local.source_id, local.generation_id, local.name)):
                raise ValueError("trackside LLDP source profile differs")
        except _STATUS_PROOF_ERRORS:
            yield lambda *_: False
            return

        checked = {}

        def verify(candidate):
            identity = candidate[:6]
            if identity in checked:
                return checked[identity]
            try:
                device, address, source, generation = candidate[:4]
                native_required = local is not None and source == local.source_id
                if native_required and generation != local.generation_id:
                    raise ValueError("trackside LLDP local generation differs")
                target = preview_runtime_target(site, device, address)
                if target.kind != "switch":
                    raise ValueError("trackside LLDP target differs")
                with closing(site._open("dynamic")) as db:
                    row = db.execute("SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json "
                        "FROM switch_lldp_current WHERE device_id=? AND address_id=?", (device, address)).fetchone()
                if row is None or row[:6] != identity:
                    raise ValueError("trackside LLDP Current changed")
                with ExitStack() as raw_handles:
                    _verify_native_lldp_current(site, root, raw_handles, row, target, native_required=native_required)
                valid = True
            except _STATUS_PROOF_ERRORS:
                valid = False
            if len(checked) >= 128:
                checked.clear()
            checked[identity] = valid
            return valid

        yield verify


@contextmanager
def _hold_native_trackside_status_verifier(runtime, site, root, raw_handles):
    """Return Raw assignment evidence, or None if the observation cannot be verified."""
    with ExitStack() as held:
        try:
            _, _, local, file_id = held.enter_context(hold_profile(runtime))
            if local is None:
                # A cold start forgets the former profile id. Its absence
                # cannot prove that already-persisted Current is imported.
                raise ValueError("trackside status source profile unavailable")
            elif (local.state != "COMMITTED" or file_id != runtime._local_profile_id
                  or not read_local_source_identity(site, local.source_id, local.generation_id, local.name)):
                raise ValueError("trackside status source profile differs")
        except _STATUS_PROOF_ERRORS:
            yield lambda *_: None
            return

        def verify(current):
            local_source = current["source_id"] == local.source_id
            if local_source and current["generation_id"] != local.generation_id:
                return None
            try:
                target = preview_runtime_target(site, current["ac_id"], current["address_id"])
                if target.kind != "ac":
                    return None
                if local_source:
                    payload = verify_native_ac_current(site, root, raw_handles, current, role=target.role, address=target.address)
                    return read_capture_fit_ap_identity_periods(json.loads(payload))
                _current_ac_history_item(site, current, role=target.role)
            except _STATUS_PROOF_ERRORS:
                return None
            return {}

        yield verify


@contextmanager
def _hold_native_trackside_port_verifier(runtime, site, root):
    """Retain only bounded proof results inside this held site snapshot."""
    with ExitStack() as held:
        try:
            _, _, local, file_id = held.enter_context(hold_profile(runtime))
            if local is None:
                if runtime._local_profile_id is not None:
                    raise ValueError("trackside port source profile disappeared")
            elif (local.state != "COMMITTED" or file_id != runtime._local_profile_id
                  or not read_local_source_identity(site, local.source_id, local.generation_id, local.name)):
                raise ValueError("trackside port source profile unavailable")
        except _STATUS_PROOF_ERRORS:
            yield lambda *_: False
            return
        checked = {}

        def verify(row):
            device, address, source, generation, stamp, evidence, raw = row
            native_required = local is not None and source == local.source_id
            identity = row[:6]
            if identity in checked:
                return checked[identity]
            valid = False
            try:
                if native_required and generation != local.generation_id:
                    return False
                target = preview_runtime_target(site, device, address)
                if target.kind != "switch":
                    return False
                current = {"status": "observed", "observed_at_ns": str(stamp),
                    "evidence": evidence, "items": list(_read_ports(raw))}
                _verified_native_port_current(site, root, current, device_id=device, address_id=address,
                    role=target.role, address=target.address, source=source, generation=generation,
                    native_required=native_required)
                valid = True
            except _STATUS_PROOF_ERRORS:
                pass
            if len(checked) < 128:
                checked[identity] = valid
            return valid

        yield verify


def install_persistent_trackside_ap_route(app: FastAPI, site, launch_id: str, *,runtime=None) -> None:
    # Private parent action only: never a renderer file path or download route.
    app.state.capture_trackside_ap_workbook = (
        lambda: build_trackside_ap_workbook(site, launch_id=launch_id)
    ) if "dynamic" in getattr(site, "domains", ()) else None

    def require_scope(request: Request, response: Response, site_id: str, requested_launch_id: str, allowed: set[str]) -> None:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 trackside AP scope changed", headers=_NO_STORE)
        actual = [key for key, _ in request.query_params.multi_items()]
        if len(set(actual)) != len(actual) or set(actual) - allowed:
            raise HTTPException(400, "invalid trackside AP page scope", headers=_NO_STORE)

    @contextmanager
    def hold_optical_settings():
        if runtime is None or not runtime.matches(runtime.enrollment, launch_id):
            raise HTTPException(503, "V2 光衰设置存储不可用", headers=_NO_STORE)
        try:
            with runtime.hold_site() as (native, root, held):
                if native.site_id != site.site_id or root.canonical_root != runtime.enrollment.root:
                    raise PermissionError("native optical Settings scope changed")
                paths = PathResolver(data_root=root.canonical_root)
                yield paths, root, held
        except SettingsConflictError as exc:
            raise HTTPException(409, str(exc), headers=_NO_STORE) from None
        except SettingsFileInvalidError as exc:
            raise HTTPException(409, "光衰设置文件不可用，请检查配置文件", headers=_NO_STORE) from exc
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
            raise HTTPException(503, "V2 光衰设置存储不可用", headers=_NO_STORE) from exc

    def pin_optical_config(paths, root, held, *, create=False) -> bool:
        if create:
            paths.config_dir.mkdir(exist_ok=True)
        try:
            handle, identity = root.api.open_checked(paths.config_dir, held, directory=True, read_control=True)
        except FileNotFoundError:
            if create:
                raise
            return False
        except ValueError as exc:
            raise SettingsFileInvalidError("光衰设置目录无效") from exc
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id:
            raise PermissionError("native optical Settings crossed its approved volume")
        return True

    def optical_settings_response(threshold, version):
        return {"threshold_dbm": threshold, "version": version, "default_threshold_dbm": OPTICAL_BUSINESS_RX_MIN_DBM}

    @app.get(_OPTICAL_SETTINGS_PATH)
    def get_optical_settings(request: Request, response: Response, site_id: str, requested_launch_id: str):
        require_scope(request, response, site_id, requested_launch_id, _OPTICAL_SETTINGS_QUERY)
        with hold_optical_settings() as (paths, root, held):
            if not pin_optical_config(paths, root, held):
                return optical_settings_response(None, None)
            return optical_settings_response(*read_optical_rx_threshold_snapshot(paths, strict=True))

    @app.put(_OPTICAL_SETTINGS_PATH)
    def put_optical_settings(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        payload: dict[str, object] = Body(...),
    ):
        require_scope(request, response, site_id, requested_launch_id, _OPTICAL_SETTINGS_QUERY)
        if set(payload) != {"threshold_dbm", "expected_version"}:
            raise HTTPException(400, "光衰设置请求无效", headers=_NO_STORE)
        version = payload["expected_version"]
        if version is not None and (not isinstance(version, str) or re.fullmatch(r"[a-f0-9]{64}", version) is None):
            raise HTTPException(400, "光衰设置版本无效", headers=_NO_STORE)
        try:
            threshold = payload["threshold_dbm"]
            if type(threshold) not in (int, float) or not math.isfinite(threshold):
                raise ValueError
        except (OverflowError, ValueError):
            raise HTTPException(400, "光衰告警阈值必须为有限数值", headers=_NO_STORE) from None
        with hold_optical_settings() as (paths, root, held):
            if not pin_optical_config(paths, root, held, create=version is None):
                raise SettingsConflictError("光衰设置已变更，请重新加载后保存")
            return optical_settings_response(*save_optical_rx_threshold(paths, threshold, version))

    def require_filters(ap_name: str | None, station: str | None, station_id: str | None) -> int | None:
        for value in (ap_name, station):
            if value is not None and (not value or value != value.strip() or any(ord(char) < 32 for char in value)):
                raise HTTPException(400, "invalid trackside AP inventory filter", headers=_NO_STORE)
        try:
            if station_id is None:
                return None
            if station is not None or re.fullmatch(r"[1-9][0-9]{0,18}", station_id) is None:
                raise ValueError
            return require_id(int(station_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP station identity", headers=_NO_STORE) from None

    def require_organization(station: str | None, station_id: str | None, organization_id: str | None,
                             include_descendants: str | None) -> tuple[int | None, bool]:
        try:
            if include_descendants not in (None, "0", "1") or (
                organization_id is None and include_descendants is not None
            ):
                raise ValueError
            if organization_id is None:
                return None, False
            if station is not None or station_id is not None or re.fullmatch(r"[1-9][0-9]{0,18}", organization_id) is None:
                raise ValueError
            return require_id(int(organization_id)), include_descendants == "1"
        except ValueError:
            raise HTTPException(400, "invalid trackside AP organization scope", headers=_NO_STORE) from None

    @app.get("/api/v2/integer/catalog/trackside-ap/summary")
    def trackside_ap_summary(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19), include_descendants: str | None = Query(None, max_length=1),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id, {"site_id", "requested_launch_id", "ap_name", "station", "station_id", "organization_id", "include_descendants"})
        station_key = require_filters(ap_name, station, station_id)
        organization, descendants = require_organization(station, station_id, organization_id, include_descendants)
        try:
            options = dict(ap_name=ap_name, station=station, station_id=station_key,
                organization_id=organization, include_descendants=descendants)
            if runtime is not None and "dynamic" not in site.domains:
                try:
                    with runtime.hold_site() as (native, root, held), native.transaction_guard():
                        with ExitStack() as verifiers:
                            resources = verifiers.enter_context(_hold_native_trackside_status_verifier(runtime, native, root, held))
                            lldp = verifiers.enter_context(_hold_native_trackside_lldp_verifier(runtime, native, root))
                            summary = read_trackside_ap_inventory_summary(native, _verify_resources=resources,
                                _verify_lldp=lldp, **options)
                except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                    summary = read_trackside_ap_inventory_summary(site, **options)
            else:
                summary = read_trackside_ap_inventory_summary(site, **options)
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP summary unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **summary}

    @app.get("/api/v2/integer/catalog/trackside-ap")
    def trackside_ap(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        after_id: str | None = None, limit: int = Query(40, ge=1, le=40),
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19), include_descendants: str | None = Query(None, max_length=1),
        optical_state:str|None=Query(None,max_length=20),association_state:str|None=Query(None,max_length=20),planning_state:str|None=Query(None,max_length=20),
        optical_anomaly_only: str | None = Query(None, max_length=1),
        query: str | None = Query(None, max_length=200),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "after_id", "limit", "ap_name", "station", "station_id", "organization_id", "include_descendants", "optical_state", "association_state", "planning_state", "optical_anomaly_only", "query"})
        try:
            validate_trackside_ap_evidence_filters(optical_state,association_state,planning_state)
            if optical_anomaly_only not in (None, "0", "1"):
                raise ValueError("invalid optical anomaly filter")
        except ValueError:
            raise HTTPException(400,"invalid AP evidence filter",headers=_NO_STORE) from None
        query = query.strip() if query and query.strip() else None
        optical_threshold_dbm, optical_settings_version = (
            read_optical_rx_threshold_snapshot(PathResolver(data_root=runtime.enrollment.root))
            if runtime is not None else (None, None)
        )
        station_key = require_filters(ap_name, station, station_id)
        organization, descendants = require_organization(station, station_id, organization_id, include_descendants)
        try:
            if after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", after_id) is None:
                raise ValueError
            cursor = None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP cursor", headers=_NO_STORE) from None
        try:
            options=dict(after_id=cursor,limit=limit,ap_name=ap_name,station=station,station_id=station_key,
                organization_id=organization,include_descendants=descendants,optical_state=optical_state,association_state=association_state,planning_state=planning_state,query=query)
            options["optical_anomaly_only"] = optical_anomaly_only == "1"
            options["optical_threshold_dbm"] = optical_threshold_dbm
            options["optical_settings_version"] = optical_settings_version
            if runtime is not None and "dynamic" not in site.domains:
                try:
                    with runtime.hold_site() as (native,root,_),native.transaction_guard():
                        with ExitStack() as held:
                            optical=held.enter_context(_hold_native_trackside_optical_verifier(runtime,native,root))
                            ports=held.enter_context(_hold_native_trackside_port_verifier(runtime,native,root))
                            lldp=held.enter_context(_hold_native_trackside_lldp_verifier(runtime,native,root))
                            page=read_trackside_ap_business(native,_verify_optical=optical,_verify_ports=ports,_verify_lldp=lldp,**options)
                        if not native.active():
                            raise PermissionError("trackside AP native lease ended")
                except TracksideEvidenceScopeLimit:
                    raise
                except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
                    # Current cannot be inferred when the trusted read owner
                    # is temporarily unavailable; explicitly Static-only.
                    page=read_trackside_ap_business(site,**options)
            else:page=read_trackside_ap_business(site,**options)
        except TracksideEvidenceScopeLimit:
            raise HTTPException(409,"AP evidence range exceeds bounded scan; narrow inventory scope",headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP data unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **page}


    if runtime is not None:
        if not runtime.matches(runtime.enrollment,launch_id) or runtime.enrollment.site_id!=site.site_id or runtime.enrollment.root/str(site.site_id)!=site.directory:
            raise PermissionError("trackside export native owner differs from site")

        @app.get("/api/v2/integer/catalog/trackside-ap/export")
        def export_selected(request:Request,response:Response,site_id:str,requested_launch_id:str,mode:str,
            selected_ids:str|None=Query(None,max_length=1280),ap_name:str|None=Query(None,max_length=200),
            station:str|None=Query(None,max_length=200),station_id:str|None=None,organization_id:str|None=None,include_descendants:str|None=None,
            optical_state:str|None=Query(None,max_length=20),association_state:str|None=Query(None,max_length=20),planning_state:str|None=Query(None,max_length=20),
            optical_anomaly_only:str|None=Query(None,max_length=1),
            query:str|None=Query(None,max_length=200),
            expected_optical_settings_version:str|None=Query(None,max_length=64)):
            allowed={"site_id","requested_launch_id","mode","selected_ids","ap_name","station","station_id","organization_id","include_descendants","optical_state","association_state","planning_state","optical_anomaly_only","query","expected_optical_settings_version"}
            require_scope(request,response,site_id,requested_launch_id,allowed)
            anomaly_only = optical_anomaly_only == "1"
            expected_version = None if expected_optical_settings_version == "none" else expected_optical_settings_version
            if expected_version is not None and re.fullmatch(r"[a-f0-9]{64}",expected_version) is None:
                raise HTTPException(400,"invalid expected optical Settings version",headers=_NO_STORE)
            selected=()
            if mode=="selected":
                if selected_ids is None or set(request.query_params.keys()) & {"ap_name","station","station_id","organization_id","include_descendants","optical_state","association_state","planning_state","optical_anomaly_only","query"}:
                    raise HTTPException(400,"exact selected AP scope required",headers=_NO_STORE)
                try:
                    values=selected_ids.split(",")
                    if not 1<=len(values)<=64 or len(set(values))!=len(values) or any(re.fullmatch("[1-9][0-9]{0,18}",v) is None for v in values):raise ValueError
                    selected=tuple(require_id(int(v)) for v in values)
                except ValueError:raise HTTPException(400,"invalid selected AP identities",headers=_NO_STORE) from None
            elif mode!="filtered" or selected_ids is not None:
                raise HTTPException(400,"invalid AP export scope",headers=_NO_STORE)
            try:
                validate_trackside_ap_evidence_filters(optical_state,association_state,planning_state)
                if optical_anomaly_only not in (None, "0", "1"):
                    raise ValueError("invalid optical anomaly filter")
            except ValueError:
                raise HTTPException(400,"invalid AP evidence filter",headers=_NO_STORE) from None
            if anomaly_only and expected_version is None:
                raise HTTPException(400,"optical anomaly export requires the page optical Settings version",headers=_NO_STORE)
            query = query.strip() if query and query.strip() else None
            station_key=require_filters(ap_name,station,station_id)
            organization,descendants=require_organization(station,station_id,organization_id,include_descendants)
            if mode=="filtered" and not anomaly_only and all(v is None for v in (ap_name,station,station_key,organization,planning_state,query)):
                raise HTTPException(400,"explicit AP inventory filter required",headers=_NO_STORE)
            try:
                # A full multi-page Current report is a point-in-time read.
                # Acquire exclusive native scope; never stop another owner.
                if not runtime.collector_guard_drained:raise PermissionError("active native capture prevents consistent export")
                with runtime.hold_site(exclusive=True) as (native,root,_),native.transaction_guard():
                    optical_threshold_dbm, optical_settings_version = read_optical_rx_threshold_snapshot(
                        PathResolver(data_root=runtime.enrollment.root),
                    )
                    if (expected_optical_settings_version is not None
                            and expected_version != optical_settings_version):
                        raise HTTPException(409,"trackside AP optical Settings changed; refresh the business page and retry",headers=_NO_STORE)
                    with ExitStack() as held:
                        verify_optical = verify_ports = verify_lldp = None
                        if "dynamic" not in site.domains:
                            verify_optical = held.enter_context(_hold_native_trackside_optical_verifier(runtime,native,root))
                            verify_ports = held.enter_context(_hold_native_trackside_port_verifier(runtime,native,root))
                            verify_lldp = held.enter_context(_hold_native_trackside_lldp_verifier(runtime,native,root))
                        workbook=build_trackside_ap_workbook(native,launch_id=launch_id,ap_name=ap_name,station=station,
                            station_id=station_key,organization_id=organization,include_descendants=descendants,selected_ids=selected,
                            optical_state=optical_state,association_state=association_state,planning_state=planning_state,query=query,
                            optical_anomaly_only=anomaly_only,
                            optical_threshold_dbm=optical_threshold_dbm,optical_settings_version=optical_settings_version,
                            _verify_optical=verify_optical,_verify_ports=verify_ports,_verify_lldp=verify_lldp)
                    if not native.active():
                        raise PermissionError("trackside AP native lease ended")
                if not site.active():raise PermissionError("trackside AP export lease ended")
            except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
                raise HTTPException(409,"trackside AP export requires consistent available Current data; stop active capture if needed",headers=_NO_STORE) from None
            return Response(workbook.data,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={**_NO_STORE,"Content-Disposition":'attachment; filename="netconsole-v2-trackside-ap.xlsx"',"Content-Length":str(len(workbook.data))})

    @app.get("/api/v2/integer/catalog/trackside-ap/selection")
    def trackside_ap_selection(request: Request, response: Response, site_id: str, requested_launch_id: str,
        role: str, ap_name: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19),
        include_descendants: str | None = Query(None, max_length=1)) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "role", "ap_name", "station_id", "organization_id", "include_descendants"})
        station_key = require_filters(ap_name, None, station_id)
        organization, descendants = require_organization(None, station_id, organization_id, include_descendants)
        if role not in ("PRIMARY", "BACKUP") or station_key is None and organization is None:
            raise HTTPException(400, "exact AP organization and role required", headers=_NO_STORE)
        try:
            result = read_trackside_ap_selection(site, role=role, station_id=station_key, organization_id=organization,
                                                 include_descendants=descendants, ap_name=ap_name)
        except LookupError:
            raise HTTPException(404, "AP organization not enrolled", headers=_NO_STORE) from None
        except OverflowError:
            raise HTTPException(413, "AP selection exceeds 5000 devices", headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "AP selection unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **result}

    @app.get("/api/v2/integer/catalog/trackside-ap/placement")
    def trackside_ap_placement(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        fit_ap_id: str = Query(..., max_length=19), after_id: str | None = Query(None, max_length=19),
        limit: int = Query(40, ge=1, le=40),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "fit_ap_id", "after_id", "limit"})
        try:
            if re.fullmatch(r"[1-9][0-9]{0,18}", fit_ap_id) is None or (
                after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", after_id) is None
            ):
                raise ValueError
            ap = require_id(int(fit_ap_id))
            cursor = None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP placement identity", headers=_NO_STORE) from None
        try:
            placement = read_trackside_ap_placement(site, fit_ap_id=ap, after_id=cursor, limit=limit)
        except LookupError:
            raise HTTPException(404, "FIT-AP placement target not enrolled", headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent trackside AP placement unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **placement}
