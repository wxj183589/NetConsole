"""Exact independently authorized native MR command-observation GET adapter."""

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import ApprovedMrMeshProjection, read_mr_mesh
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

_NO_STORE = {"Cache-Control": "no-store"}
_PATH = "/api/v2/integer/mr/mesh-link/history"


@dataclass(frozen=True, slots=True)
class ApprovedMrMeshHistory:
    """A separate trusted Host read approval, not inferred from capture."""

    projection: ApprovedMrMeshProjection
    launch_id: str

    def __post_init__(self):
        if (type(self.projection) is not ApprovedMrMeshProjection or type(self.launch_id) is not str
            or not re.fullmatch("[0-9a-f]{32}", self.launch_id)):
            raise ValueError("MR Mesh-Link independent History audience required")


@dataclass(frozen=True, slots=True)
class MrMeshHistoryReader:
    approval: ApprovedMrMeshHistory
    revalidate: Callable[[], ApprovedMrMeshHistory | None] = field(repr=False)

    def __post_init__(self):
        if type(self.approval) is not ApprovedMrMeshHistory or not callable(self.revalidate):
            raise ValueError("MR Mesh-Link trusted History approval required")

    def require_current(self):
        current = self.revalidate()
        if type(current) is not ApprovedMrMeshHistory or current != self.approval:
            raise PermissionError("MR Mesh-Link History approval changed")


def install_mr_mesh_history_route(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], reader: MrMeshHistoryReader | None = None,
) -> None:
    if (type(enrollment) is not TrustedV2CatalogEnrollment or type(launch_id) is not str
        or not re.fullmatch("[0-9a-f]{32}", launch_id) or not callable(lease_active)
        or (reader is not None and (type(reader) is not MrMeshHistoryReader
            or reader.approval.projection.slot.reservation.enrollment != enrollment
            or reader.approval.launch_id != launch_id))):
        raise ValueError("MR Mesh-Link reader differs from native Catalog lease")

    @app.get(_PATH)
    def history(request: Request, response: Response, site_id: str, requested_launch_id: str) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "MR Mesh-Link History scope changed", headers=_NO_STORE)
        if reader is None:
            raise HTTPException(403, "independent MR Mesh-Link History approval required", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            reader.require_current()
            approval = reader.approval.projection
            slot = approval.slot
            rows = read_mr_mesh(approval)
            reader.require_current()
        except PermissionError:
            raise HTTPException(403, "MR Mesh-Link History approval unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "MR Mesh-Link observation unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id,
            "device_id": encode_id(slot.target.device_id), "address_id": encode_id(slot.target.address_id),
            "management_role": slot.target.role, "management_address": slot.address,
            "source_mode": "mr-mesh-link-verified-command-observations",
            # Raw paths, proof digests, inferred radio number and device clock
            # do not appear. This is one received command, not a live state.
            "items": [
                {"received_ns": str(row[7]), "device_clock": None, "peer_name": row[8],
                 "peer_mac": row[9], "bssid": row[10], "interface": row[11], "reported_link_state": row[12],
                 "reported_rssi": row[13], "radio_mode": row[14], "reported_online_time": row[15]}
                for row in rows
            ],
        }


def _install_mesh_collect_route(app: FastAPI, site, launch_id: str, *, owner, scheduler,
                               owner_type, operation, route_name, request_header, target_id, runtime_owner=None,
                               radio_selector=False) -> None:
    """Install the product-only finite command without accepting user-supplied task or grant parameters."""
    from netconsole.core.v2_integer_identity import require_id
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection

    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
        if (type(runtime_owner) is not ProductRuntimeMeshCoordinator or runtime_owner.operation != operation
                or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
                or not runtime_owner.matches(runtime_owner.live_static_enrollment.catalog, launch_id)):
            raise ValueError("runtime Mesh-Link coordinator differs from authenticated Catalog scope")
    if (owner is not None or runtime_owner is not None) and type(scheduler) is not CollectionScheduler:
        raise ValueError("Host Mesh-Link owner requires the shared Catalog scheduler")

    if owner is not None and (
        type(owner) is not owner_type or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("Mesh-Link collection owner differs from authenticated Catalog scope")

    @app.post(f"/api/v2/integer/catalog/{route_name}/collect")
    def collect_mesh(request: Request, response: Response, site_id: str, requested_launch_id: str,
                        device_id: str, address_id: str, radio: str | None = None) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "persistent V2 Mesh-Link scope changed", headers=_NO_STORE)
        if (
            sorted(key for key, _ in request.query_params.multi_items())
            != (["address_id", "device_id", "radio", "requested_launch_id", "site_id"] if radio_selector
                else ["address_id", "device_id", "requested_launch_id", "site_id"])
            or request.headers.get("content-length") not in (None, "0")
            or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "Mesh-Link accepts exact identity scope only", headers=_NO_STORE)
        try:
            if any(re.fullmatch(r"[1-9][0-9]{0,18}", value) is None for value in (device_id, address_id)):
                raise ValueError("invalid identity")
            device, address = require_id(int(device_id)), require_id(int(address_id))
            selected_radio = int(radio) if radio_selector and radio is not None else None
            if radio_selector and (radio is None or radio not in {"1", "2", "3"}):
                raise ValueError("invalid radio")
        except ValueError:
            raise HTTPException(400, "invalid integer Mesh-Link identity", headers=_NO_STORE) from None
        if runtime_owner is None and (owner is None or (device, address) != (target_id(owner.request), owner.request.address_id)):
            raise HTTPException(403, "operator Mesh-Link approval required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        dispatch_id = request.headers.get(request_header)
        try:
            if radio_selector and runtime_owner is not None:
                runtime_owner.require_prepared_radio(device, address, dispatch_id, selected_radio)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id,
                "device_id": encode_id(device), "address_id": encode_id(address),
                **({"radio": selected_radio} if radio_selector else {}),
                **run_native_finite_ssh_collection(scheduler,site=site,operation=operation,
                    device_id=device,address_id=address,dispatch_id=dispatch_id,
                    runtime_owner=runtime_owner,fixed_owner=owner if runtime_owner is None else None),
            }
        except PermissionError:
            raise HTTPException(403, "operator Mesh-Link approval unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "Mesh-Link did not confirm publication", headers=_NO_STORE) from None

    @app.post(f"/api/v2/integer/catalog/{route_name}/collect/recover")
    def recover_mesh(request: Request,response: Response,site_id: str,requested_launch_id: str,
                     device_id: str,address_id: str,radio: str | None = None) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"persistent V2 Mesh-Link scope changed",headers=_NO_STORE)
        expected_keys = (["address_id","device_id","radio","requested_launch_id","site_id"] if radio_selector
                         else ["address_id","device_id","requested_launch_id","site_id"])
        if (sorted(k for k,_ in request.query_params.multi_items())!=expected_keys
                or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400,"exact Mesh-Link recovery scope required",headers=_NO_STORE)
        try:
            if any(re.fullmatch(r"[1-9][0-9]{0,18}",value) is None for value in (device_id,address_id)):
                raise ValueError("invalid identity")
            device,address=require_id(int(device_id)),require_id(int(address_id))
            selected_radio = int(radio) if radio_selector and radio is not None else None
            if radio_selector and (radio is None or radio not in {"1", "2", "3"}):
                raise ValueError("invalid radio")
        except ValueError:
            raise HTTPException(400,"invalid integer Mesh-Link identity",headers=_NO_STORE) from None
        ticket=request.headers.get(request_header)
        if runtime_owner is None or not runtime_owner.has_request(ticket):
            raise HTTPException(403,"original Mesh-Link owner required",headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            if radio_selector and runtime_owner is not None:
                runtime_owner.require_prepared_radio(device, address, ticket, selected_radio)
            confirmed=runtime_owner.recover_exact(device,address,ticket)
        except PermissionError:
            raise HTTPException(403,"original Mesh-Link recovery scope differs",headers=_NO_STORE) from None
        except (OSError,RuntimeError,ValueError,DatabaseError):
            confirmed=False
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"device_id":encode_id(device),
                "address_id":encode_id(address),**({"radio":selected_radio} if radio_selector else {}),
                "status":"drained" if confirmed else "unconfirmed"}


def install_persistent_mr_mesh_collect_route(app: FastAPI, site, launch_id: str, *, owner=None, scheduler=None, runtime_owner=None) -> None:
    from netconsole.backend.v2_product_mr_mesh_approval import ProductMrMeshOwner
    _install_mesh_collect_route(
        app, site, launch_id, owner=owner, scheduler=scheduler, owner_type=ProductMrMeshOwner,
        operation="MR_MESH_LINK", route_name="mr-mesh-link", request_header="x-netconsole-mr-mesh-request",
        target_id=lambda target: target.device_id, runtime_owner=runtime_owner,
    )

def install_persistent_mr_switch_history_collect_route(app: FastAPI, site, launch_id: str, *, scheduler=None, runtime_owner=None) -> None:
    from netconsole.backend.v2_product_runtime_mesh import RuntimeMrSwitchHistoryOwner
    _install_mesh_collect_route(
        app, site, launch_id, owner=None, scheduler=scheduler, owner_type=RuntimeMrSwitchHistoryOwner,
        operation="MR_MESH_SWITCH_HISTORY", route_name="mr-mesh-switch-history",
        request_header="x-netconsole-mr-switch-history-request",
        target_id=lambda target: target.device_id, runtime_owner=runtime_owner,
    )


def install_persistent_mr_channel_busy_collect_route(app: FastAPI, site, launch_id: str, *, scheduler=None, runtime_owner=None) -> None:
    from netconsole.backend.v2_product_runtime_mesh import RuntimeMrChannelBusyOwner
    _install_mesh_collect_route(
        app, site, launch_id, owner=None, scheduler=scheduler, owner_type=RuntimeMrChannelBusyOwner,
        operation="MR_CHANNEL_BUSY", route_name="mr-channel-busy",
        request_header="x-netconsole-mr-channel-busy-request",
        target_id=lambda target: target.device_id, runtime_owner=runtime_owner, radio_selector=True,
    )


def install_persistent_mr_radio_statistics_collect_route(app: FastAPI, site, launch_id: str, *, scheduler=None, runtime_owner=None) -> None:
    from netconsole.backend.v2_product_runtime_mesh import RuntimeMrRadioStatisticsOwner

    _install_mesh_collect_route(
        app, site, launch_id, owner=None, scheduler=scheduler, owner_type=RuntimeMrRadioStatisticsOwner,
        operation="MR_RADIO_STATISTICS", route_name="mr-radio-statistics",
        request_header="x-netconsole-mr-radio-statistics-request",
        target_id=lambda target: target.device_id, runtime_owner=runtime_owner, radio_selector=True,
    )
