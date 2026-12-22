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
