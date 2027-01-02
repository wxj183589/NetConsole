"""Independently approved exact native AC Mesh-Link History observation reader.

Installation belongs to the trusted product host, never a renderer-provided grant.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import AcMeshProjection, read_ac_mesh
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

_NO_STORE = {"Cache-Control": "no-store"}
_PATH = "/api/v2/integer/ac/mesh-link/history"


@dataclass(frozen=True, slots=True)
class ApprovedAcMeshHistory:
    """Separate Host read approval, not inferred from the capture's receipt."""

    projection: AcMeshProjection
    launch_id: str

    def __post_init__(self):
        if (type(self.projection) is not AcMeshProjection or type(self.launch_id) is not str
            or not re.fullmatch("[0-9a-f]{32}", self.launch_id)):
            raise ValueError("explicit independent AC Mesh-Link History audience required")


@dataclass(frozen=True, slots=True)
class AcMeshHistoryReader:
    approval: ApprovedAcMeshHistory
    revalidate: Callable[[], ApprovedAcMeshHistory | None] = field(repr=False)

    def __post_init__(self):
        if type(self.approval) is not ApprovedAcMeshHistory or not callable(self.revalidate):
            raise ValueError("trusted AC Mesh-Link read approval required")

    def require_current(self):
        current = self.revalidate()
        if type(current) is not ApprovedAcMeshHistory or current != self.approval:
            raise PermissionError("AC Mesh-Link History read approval changed")


def install_ac_mesh_history_route(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], reader: AcMeshHistoryReader | None = None,
) -> None:
    if (type(enrollment) is not TrustedV2CatalogEnrollment or type(launch_id) is not str
        or not re.fullmatch("[0-9a-f]{32}", launch_id) or not callable(lease_active)
        or (reader is not None and (type(reader) is not AcMeshHistoryReader
            or reader.approval.projection.slot.reservation.enrollment != enrollment
            or reader.approval.launch_id != launch_id))):
        raise ValueError("AC Mesh-Link reader differs from the product lease")

    @app.get(_PATH)
    def history(request: Request, response: Response, site_id: str, requested_launch_id: str) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "AC Mesh-Link History scope changed", headers=_NO_STORE)
        if reader is None:
            raise HTTPException(403, "independent AC Mesh-Link History approval required", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            reader.require_current()
            projection = reader.approval.projection
            slot = projection.slot
            rows = read_ac_mesh(projection)
            reader.require_current()
        except PermissionError:
            raise HTTPException(403, "AC Mesh-Link History approval unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "AC Mesh-Link History observation unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id,
            "ac_id": encode_id(slot.target.ac_id), "address_id": encode_id(slot.target.address_id),
            "management_role": slot.target.role, "management_address": slot.address,
            # No raw paths, internal proof or other response scopes. The status
            # is a positive reported observation, not a live connection state.
            "source_mode": "ac-mesh-link-verified-observations",
            "items": [
                {"received_ns": str(row[7]), "device_clock": row[8], "local_ap_name": row[9], "peer_name": row[10],
                 "peer_mac": row[11], "local_mac": row[12], "reported_state": row[13], "rssi": row[14],
                 "rx_packets": row[15], "tx_packets": row[16]}
                for row in rows
            ],
        }


def install_persistent_ac_mesh_collect_route(app: FastAPI, site, launch_id: str, *, owner=None, scheduler=None, runtime_owner=None) -> None:
    """Independent AC grant route; never accepts internal task or credential data."""
    from netconsole.backend.v2_product_ac_mesh_approval import ProductAcMeshOwner
    from netconsole.backend.v2_persistent_mr_mesh_link import _install_mesh_collect_route
    _install_mesh_collect_route(
        app, site, launch_id, owner=owner, scheduler=scheduler, owner_type=ProductAcMeshOwner,
        operation="AC_MESH_LINK", route_name="ac-mesh-link", request_header="x-netconsole-ac-mesh-request",
        target_id=lambda target: target.ac_id, runtime_owner=runtime_owner,
    )


    @app.get("/api/v2/integer/catalog/ac-mesh-link/observations")
    def observations(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     device_id: str, address_id: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "AC Mesh-Link scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != [
            "address_id", "device_id", "requested_launch_id", "site_id",
        ]:
            raise HTTPException(400, "exact AC Mesh-Link identity required", headers=_NO_STORE)
        from netconsole.core.v2_integer_identity import require_id
        try:
            if any(re.fullmatch(r"[1-9][0-9]{0,18}", value) is None for value in (device_id, address_id)):
                raise ValueError("invalid identity")
            device, address = require_id(int(device_id)), require_id(int(address_id))
        except ValueError:
            raise HTTPException(400, "invalid integer AC Mesh-Link identity", headers=_NO_STORE) from None
        if runtime_owner is None and (owner is None or (device_id, address_id) != (str(owner.request.ac_id), str(owner.request.address_id))):
            raise HTTPException(403, "independent AC Mesh-Link approval required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        retained = None
        try:
            if runtime_owner is not None:
                state, command, same_task = runtime_owner.read_current_observation(device, address)
                items = []
                if command is not None:
                    items = [
                        {"received_ns": command["received_ns"], "device_clock": row["device_clock"],
                         "local_ap_name": row["local_ap_name"], "peer_name": row["peer_name"],
                         "peer_mac": row["peer_mac"], "local_mac": row["local_mac"],
                         "reported_state": row["reported_link_state"], "rssi": row["rssi"],
                         "rx_packets": str(row["rx_packets"]), "tx_packets": str(row["tx_packets"])}
                        for row in command["observations"]
                    ]
                    if not same_task:
                        retained = {"task_id": command["task_id"], "session_id": command["session_id"],
                                    "received_ns": command["received_ns"], "items": items}
                        items = []
            else:
                state, rows = owner.read_current_observation()
                items = [
                    {"received_ns": str(row[7]), "device_clock": row[8], "local_ap_name": row[9], "peer_name": row[10],
                     "peer_mac": row[11], "local_mac": row[12], "reported_state": row[13], "rssi": row[14],
                     "rx_packets": str(row[15]), "tx_packets": str(row[16])}
                    for row in rows
                ]
        except PermissionError:
            raise HTTPException(403, "AC Mesh-Link current observation unavailable", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "AC Mesh-Link observation not confirmed", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        result = {
            "site_id": site_id, "launch_id": launch_id, "device_id": device_id, "address_id": address_id,
            "source_mode": "ac-mesh-link-verified-observations", "task_state": state,
            "items": items,
        }
        if retained is not None:
            result["last_verified_observation"] = retained
        return result
