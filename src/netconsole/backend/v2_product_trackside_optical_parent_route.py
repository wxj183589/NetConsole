"""HTTP lifecycle for the persisted all-site FIT-AP optical parent task.

This module owns only the product route adapter. Static scope capture, durable
journal writes and native child owners remain injected dependencies."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from typing import Any, Mapping

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from netconsole.application.rail_transit.v2_frozen_static_scope import (
    FrozenStaticScopeSnapshot, capture_frozen_static_scope,
)
from netconsole.backend.v2_product_trackside_optical_parent import (
    TracksideOpticalChildKind, TracksideOpticalParentService,
)

_PATH = "/api/v2/integer/catalog/fit-ap-optical/parent"
_OPERATION = "FIT_AP_OPTICAL_PARENT"
_ROLES = {"PRIMARY", "BACKUP"}


class OpticalParentSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: str | None = None
    include_descendants: bool = False
    ap_name: str | None = Field(default=None, max_length=255)
    role: str


def _id(value: object) -> str:
    if type(value) is not int or value <= 0:
        raise ValueError("invalid integer identity")
    return str(value)


def _scope_json(scope: FrozenStaticScopeSnapshot) -> dict[str, object]:
    return asdict(scope)


def _descendant_orgs(site, root: str | None, include_descendants: bool) -> set[int] | None:
    if root is None:
        return None
    root_id = int(root)
    if not include_descendants:
        return {root_id}
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
    raw = site.export_static_snapshot()
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    preflight = preflight_static_snapshot(raw, expected_site_id=site.site_id)
    rows = preflight.records.get("organizations", ())
    parents = {int(row["org_id"]): row.get("parent_org_id") for row in rows}
    selected = {root_id}
    changed = True
    while changed:
        changed = False
        for org_id, parent in parents.items():
            if org_id not in selected and parent in selected:
                selected.add(org_id)
                changed = True
    return selected


def _children(scope: FrozenStaticScopeSnapshot, *, organization_id: str | None, include_descendants: bool, ap_name: str | None, allowed_organizations: set[int] | None = None, ac_addresses: Mapping[int, tuple[str, str]] | None = None):
    allowed = allowed_organizations if organization_id is not None else None
    fit_targets = [target for target in scope.targets if target.kind == "fit_ap"]
    switches = [target for target in scope.targets if target.kind == "switch"]
    if allowed is not None:
        fit_targets = [t for t in fit_targets if t.organization_id is not None and int(t.organization_id) in allowed]
        switches = [t for t in switches if t.organization_id is not None and int(t.organization_id) in allowed]
    if ap_name:
        fit_targets = [t for t in fit_targets if t.name == ap_name]
    result: list[dict[str, object]] = []
    for target in switches:
        if len(target.addresses) != 1:
            continue
        address = target.addresses[0]
        result.append({"child_kind": TracksideOpticalChildKind.SWITCH_PORT_INVENTORY.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": None, "address_id": int(address.address_id), "address_role": address.role})
        result.append({"child_kind": TracksideOpticalChildKind.SWITCH_LLDP.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": None, "address_id": int(address.address_id), "address_role": address.role})
    ac_seen: set[tuple[int, int, str]] = set()
    for target in fit_targets:
        if len(target.addresses) != 1 or target.ac_id is None or target.ac_state != "ready":
            continue
        address = target.addresses[0]
        ac_address_id, ac_address = (ac_addresses or {}).get(int(target.ac_id), (address.address_id, address.address))
        key = (int(target.ac_id), int(ac_address_id), address.role)
        if key not in ac_seen:
            ac_seen.add(key)
            result.append({"child_kind": TracksideOpticalChildKind.AC_RESOURCES.value, "scope_target_id": int(target.device_id), "target_id": int(target.ac_id), "resource_id": None, "address_id": int(ac_address_id), "address_role": address.role})
        result.append({"child_kind": TracksideOpticalChildKind.FIT_AP_OPTICAL.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": int(target.ac_id), "address_id": int(address.address_id), "address_role": address.role})
    if not result:
        raise HTTPException(422, detail={"code": "FIT_AP_OPTICAL_EMPTY_SCOPE", "message": "选择范围没有可执行的光衰目标"})
    from netconsole.repositories.v2_parent_child_journal import ParentChildIdentity
    return tuple(ParentChildIdentity(**item) for item in result)

def _ac_addresses(site, role: str, static_revision: str) -> dict[int, tuple[str, str]]:
    from hashlib import sha256
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
    raw = site.export_static_snapshot()
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if sha256(raw).hexdigest() != static_revision:
        raise HTTPException(409, detail={"code": "STATIC_SCOPE_DRIFT", "message": "基础资料在冻结范围后发生变化，请重新启动"})
    preflight = preflight_static_snapshot(raw, expected_site_id=site.site_id)
    result: dict[int, tuple[str, str]] = {}
    for row in preflight.records.get("management_addresses", ()):
        if row["role"] == role:
            result.setdefault(int(row["device_id"]), (str(row["address_id"]), str(row["address"])))
    return result


class _Journal:
    pass

def _wire(parent: Any) -> dict[str, object]:
    return {
        "parent_task_id": str(parent.parent_task_id),
        "site_id": str(parent.site_id),
        "state": str(parent.aggregate_state).lower(),
        "revision": parent.revision,
        "cancel_requested": bool(parent.cancel_intent),
        "idempotency_key": parent.idempotency_key,
        "scope_snapshot_id": parent.scope_snapshot_id,
        "static_revision": parent.static_revision,
        "role": parent.address_role,
    }

def install_persistent_trackside_optical_parent_route(app, site, launch_id: str, *, adapters: Mapping[TracksideOpticalChildKind, object]) -> None:
    from netconsole.repositories.v2_parent_child_journal import (
        create_parent_journal, finish_child_attempt, finish_pending_child,
        read_parent_children, read_parent_journal,
        request_parent_cancel, resolve_child_drain, admit_parent_child_attempt,
        read_unfinished_parent_journals_page,
    )
    _Journal.create_parent_journal = staticmethod(create_parent_journal)
    _Journal.read_parent_children = staticmethod(read_parent_children)
    _Journal.admit_parent_child_attempt = staticmethod(admit_parent_child_attempt)
    _Journal.finish_child_attempt = staticmethod(finish_child_attempt)
    _Journal.read_parent_journal = staticmethod(read_parent_journal)
    _Journal.finish_pending_child = staticmethod(finish_pending_child)
    _Journal.request_parent_cancel = staticmethod(request_parent_cancel)
    _Journal.resolve_child_drain = staticmethod(resolve_child_drain)
    router = APIRouter(prefix=_PATH, tags=["v2-persistent-trackside-optical-parent"])
    service = TracksideOpticalParentService(_Journal(), adapters)

    def guard(request: Request, response: Response, requested_site: str, requested_launch_id: str) -> None:
        response.headers["Cache-Control"] = "no-store"
        if requested_site != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, detail="persistent V2 scope changed")

    @router.post("/start", status_code=status.HTTP_202_ACCEPTED)
    def start(request: Request, response: Response, selector: OpticalParentSelector = Body(...), site_id: str = Query(...), requested_launch_id: str = Query(...), idempotency_key: str = Header(..., alias="Idempotency-Key")):
        guard(request, response, site_id, requested_launch_id)
        if selector.role not in _ROLES:
            raise HTTPException(422, detail={"code": "INVALID_ADDRESS_ROLE", "message": "role must be PRIMARY or BACKUP"})
        if len(idempotency_key) != 32 or any(c not in "0123456789abcdef" for c in idempotency_key):
            raise HTTPException(422, detail="Idempotency-Key must be lowercase hex32")
        try:
            scope = capture_frozen_static_scope(site, address_role=selector.role)
            allowed_orgs = _descendant_orgs(site, selector.organization_id, selector.include_descendants)
            children = _children(scope, organization_id=selector.organization_id, include_descendants=selector.include_descendants, ap_name=selector.ap_name, allowed_organizations=allowed_orgs, ac_addresses=_ac_addresses(site, selector.role, scope.static_revision))
            parent = service.create(site, operation=_OPERATION, idempotency_key=idempotency_key, scope=scope, children=children)
            parent, _ = service.start_pending(site, parent, scope, request_id_factory=lambda: sha256(f"{parent.parent_task_id}:{parent.revision}".encode()).hexdigest()[:32])
            return _wire(parent)
        except HTTPException:
            raise
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.get("/current")
    def current(request: Request, response: Response, site_id: str = Query(...), requested_launch_id: str = Query(...)):
        guard(request, response, site_id, requested_launch_id)
        parents = read_unfinished_parent_journals_page(site, limit=64)
        if len(parents) > 1:
            raise HTTPException(409, detail={"code": "MULTIPLE_ACTIVE_PARENTS", "parent_task_ids": [str(item.parent_task_id) for item in parents]})
        return _wire(parents[0]) if parents else {"state": "idle", "site_id": str(site.site_id), "launch_id": launch_id}

    @router.get("/status")
    def status_route(request: Request, response: Response, parent_task_id: str = Query(...), site_id: str = Query(...), requested_launch_id: str = Query(...)):
        guard(request, response, site_id, requested_launch_id)
        try:
            return _wire(read_parent_journal(site, int(parent_task_id)))
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, detail="parent task not found") from exc

    @router.post("/stop")
    def stop(request: Request, response: Response, parent_task_id: str = Query(...), site_id: str = Query(...), requested_launch_id: str = Query(...)):
        guard(request, response, site_id, requested_launch_id)
        try:
            parent = read_parent_journal(site, int(parent_task_id))
            parent = service.cancel(site, parent.parent_task_id)
            return _wire(parent)
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    app.include_router(router)


__all__ = ["OpticalParentSelector", "install_persistent_trackside_optical_parent_route"]
