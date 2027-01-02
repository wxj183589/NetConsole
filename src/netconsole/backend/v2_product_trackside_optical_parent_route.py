"""HTTP lifecycle for the persisted all-site FIT-AP optical parent task.

This module owns only the product route adapter. Static scope capture, durable
journal writes and native child owners remain injected dependencies."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import asyncio
import logging
import re
from sqlite3 import DatabaseError
from threading import Event, Lock
from typing import Any, Mapping

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request, Response, status
from netconsole.core.v2_integer_identity import encode_id, require_id
from pydantic import BaseModel, ConfigDict, Field

from netconsole.application.rail_transit.v2_frozen_static_scope import (
    FrozenStaticScopeSnapshot, capture_frozen_static_scope, current_snapshot_addresses,
)
from netconsole.backend.v2_product_trackside_optical_parent import (
    TracksideOpticalChildKind, TracksideOpticalParentService,
)
from netconsole.backend.v2_product_trackside_optical_recovery import (
    TRACKSIDE_PARENT_OPERATION, recover_retired_trackside_owners,
)
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_parent_child_journal import (
    ResidentOpticalRound, TracksideTargetDrainConflict, read_parent_children, read_parent_journal, read_resident_optical_cycle,
    read_unfinished_parent_journals_page, resident_optical_round_launch,
)
from netconsole.repositories.v2_persistent_trackside_ap import trackside_ap_selection_fingerprint
from netconsole.repositories.v2_static_catalog_export import export_static_catalog

_PATH = "/api/v2/integer/catalog/fit-ap-optical/parent"
_OPERATION = TRACKSIDE_PARENT_OPERATION
_ROLES = {"PRIMARY", "BACKUP"}
_TERMINAL_STATES = {"SUCCEEDED": "completed", "PARTIAL": "partial", "FAILED": "failed", "CANCELLED": "cancelled"}
_ARCHIVE_PAGE_SIZE = 20
_SQLITE_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_LOG = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}
_CHILD_KINDS = ("FIT_AP_OPTICAL", "AC_RESOURCES", "SWITCH_PORT_INVENTORY", "SWITCH_LLDP")


class OpticalParentSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: str | None = None
    include_descendants: bool = False
    ap_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: str
    preview_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _id(value: object) -> str:
    if type(value) is not int or value <= 0:
        raise ValueError("invalid integer identity")
    return str(value)


def _parent_task_id(value: str) -> int:
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, detail="invalid parent task identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, detail="invalid parent task identity", headers=_NO_STORE) from None


def _descendant_orgs(site, root: str | None, include_descendants: bool, static_revision: str) -> set[int] | None:
    if root is None:
        return None
    root_id = int(root)
    if not include_descendants:
        return {root_id}
    raw = export_static_catalog(site, site_id=site.site_id)
    if sha256(raw).hexdigest() != static_revision:
        raise HTTPException(409, detail={"code": "STATIC_SCOPE_DRIFT", "message": "基础资料在冻结范围后发生变化，请重新启动"})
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


def _children(scope: FrozenStaticScopeSnapshot, *, ap_name: str | None, allowed: set[int] | None,
              ac_addresses: Mapping[int, list[int]], preview_fingerprint: str | None,
              fit_ap_ids: set[int] | None = None):
    fit_targets = [target for target in scope.targets if target.kind == "fit_ap"]
    switches = [] if ap_name or fit_ap_ids is not None else [target for target in scope.targets if target.kind == "switch"]
    if fit_ap_ids is not None:
        fit_targets = [target for target in fit_targets if int(target.device_id) in fit_ap_ids]
    if allowed is not None:
        fit_targets = [t for t in fit_targets if t.organization_id is not None and int(t.organization_id) in allowed]
        switches = [t for t in switches if t.organization_id is not None and int(t.organization_id) in allowed]
    if ap_name:
        # SQLite lower() folds ASCII only, including in the preview query.
        needle = ap_name.translate(_SQLITE_LOWER)
        fit_targets = [t for t in fit_targets if needle in t.name.translate(_SQLITE_LOWER)]
    result: list[dict[str, object]] = []
    rejected_switches = [
        {
            "device_id": int(target.device_id),
            "name": target.name,
            "address_state": (
                "missing_address"
                if target.address_state == "missing"
                else "ambiguous_address"
            ),
        }
        for target in switches
        if target.address_state != "ready" or len(target.addresses) != 1
    ]
    if rejected_switches:
        raise HTTPException(
            422,
            detail={
                "code": "SWITCH_OPTICAL_SCOPE_INCOMPLETE",
                "message": "整站范围内有交换机缺少唯一的所选管理地址，未创建采集任务",
                "details": {"switches": rejected_switches},
            },
        )
    for target in switches:
        address = target.addresses[0]
        result.append({"child_kind": TracksideOpticalChildKind.SWITCH_PORT_INVENTORY.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": None, "address_id": int(address.address_id), "address_role": address.role})
        result.append({"child_kind": TracksideOpticalChildKind.SWITCH_LLDP.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": None, "address_id": int(address.address_id), "address_role": address.role})
    ac_seen: set[tuple[int, int, str]] = set()
    dispatched_aps: list[tuple[int, int, int, str]] = []
    for target in fit_targets:
        if len(target.addresses) != 1 or target.ac_id is None or target.ac_state != "ready":
            continue
        address = target.addresses[0]
        ac_id = int(target.ac_id)
        candidates = ac_addresses.get(ac_id)
        if not candidates:
            # An AP management address is never valid evidence for its AC.
            continue
        if len(candidates) != 1:
            raise HTTPException(422, detail={
                "code": "AC_OPTICAL_ADDRESS_AMBIGUOUS",
                "message": "所选 AP 对应的 AC 在该地址角色下有多个当前管理地址，请核对设备档案",
                "details": {"ac_id": encode_id(ac_id), "role": address.role},
            })
        ac_address_id = candidates[0]
        dispatched_aps.append((int(target.device_id), ac_id, int(address.address_id), address.address))
        key = (ac_id, ac_address_id, address.role)
        if key not in ac_seen:
            ac_seen.add(key)
            result.append({"child_kind": TracksideOpticalChildKind.AC_RESOURCES.value, "scope_target_id": int(target.device_id), "target_id": ac_id, "resource_id": None, "address_id": ac_address_id, "address_role": address.role})
        result.append({"child_kind": TracksideOpticalChildKind.FIT_AP_OPTICAL.value, "scope_target_id": int(target.device_id), "target_id": int(target.device_id), "resource_id": ac_id, "address_id": int(address.address_id), "address_role": address.role})
    if preview_fingerprint is not None and (
        not 1 <= len(dispatched_aps) <= 1000
        or trackside_ap_selection_fingerprint(dispatched_aps) != preview_fingerprint
    ):
        raise HTTPException(409, detail={"code": "OPTICAL_AP_SCOPE_CHANGED", "message": "AP 目标或管理地址已变化或不可用，请重新预览"})
    if not result:
        raise HTTPException(422, detail={"code": "FIT_AP_OPTICAL_EMPTY_SCOPE", "message": "选择范围没有可执行的光衰目标"})
    from netconsole.repositories.v2_parent_child_journal import MAX_PARENT_CHILDREN, ParentChildIdentity
    if len(result) > MAX_PARENT_CHILDREN:
        raise HTTPException(
            422,
            detail={
                "code": "FIT_AP_OPTICAL_SCOPE_TOO_LARGE",
                "message": "冻结采集范围包含的设备任务超过上限，请缩小组织范围后重试",
            },
        )
    return tuple(ParentChildIdentity(**item) for item in result)

def _ac_addresses(site, role: str, static_revision: str) -> dict[int, list[int]]:
    raw = export_static_catalog(site, site_id=site.site_id)
    if sha256(raw).hexdigest() != static_revision:
        raise HTTPException(409, detail={"code": "STATIC_SCOPE_DRIFT", "message": "基础资料在冻结范围后发生变化，请重新启动"})
    preflight = preflight_static_snapshot(raw, expected_site_id=site.site_id)
    candidates: dict[int, list[int]] = {}
    for row in current_snapshot_addresses(preflight, role=role):
        candidates.setdefault(row["device_id"], []).append(row["address_id"])
    return candidates


class _Journal:
    pass

def _wire(parent: Any, children: tuple[object, ...], launch_id: str, site, *, readonly=False) -> dict[str, object]:
    states = {"OBSERVED": "observed", "RAW_ONLY": "raw_only", "FAILED": "failed",
              "CANCELLED": "cancelled", "DRAIN_UNCONFIRMED": "drain_unconfirmed",
              "PENDING": "queued", "RUNNING": "running", "PREPARING": "preparing"}
    by_kind = {key: {"total": 0, "completed": 0, "failed": 0, "cancelled": 0, "active": 0}
               for key in _CHILD_KINDS}
    frozen_scope = parent.restore_scope()
    frozen_targets = {int(target.device_id): target for target in frozen_scope.targets}
    current_addresses: dict[int, str] = {}
    try:
        raw = export_static_catalog(site, site_id=site.site_id)
        if sha256(raw).hexdigest() == parent.static_revision:
            preflight = preflight_static_snapshot(raw, expected_site_id=site.site_id)
            current_addresses = {int(row["address_id"]): str(row["address"])
                                 for row in preflight.records.get("management_addresses", ())}
    except (OSError, ValueError, RuntimeError):
        current_addresses = {}
    items = []
    for child in children:
        identity = child.identity
        kind = identity.child_kind
        if kind not in by_kind:
            continue
        state = states.get(child.state, "failed")
        if readonly and state in {"preparing", "running"}:
            state = "drain_unconfirmed"
        row = by_kind[kind]
        row["total"] += 1
        if state in {"observed", "raw_only"}:
            row["completed"] += 1
        elif state == "failed":
            row["failed"] += 1
        elif state == "cancelled":
            row["cancelled"] += 1
        else:
            row["active"] += 1
        attempt = child.latest_attempt
        address = current_addresses.get(identity.address_id, "")
        target = frozen_targets.get(identity.scope_target_id)
        if identity.target_id == identity.scope_target_id and target is not None:
            address = next((item.address for item in target.addresses if int(item.address_id) == identity.address_id), "")
        reason = "ADDRESS_UNAVAILABLE" if not address else ("DRAIN_UNCONFIRMED" if state == "drain_unconfirmed" else None)
        items.append({
            "kind": kind, "scope_target_id": str(identity.scope_target_id),
            "target_id": str(identity.target_id),
            "resource_id": None if identity.resource_id is None else str(identity.resource_id),
            "address_id": str(identity.address_id), "role": identity.address_role,
            "address": address, "state": state,
            "reason_code": reason,
            "task_id": None if attempt is None else encode_id(attempt.owner_task_id),
            "session_id": None if attempt is None else encode_id(attempt.owner_session_id),
            "fact_count": None if attempt is None else attempt.fact_count,
            "raw_receipt_sha256": None if attempt is None else attempt.raw_receipt_sha256,
            "fit_ap_id": str(identity.scope_target_id) if kind == "FIT_AP_OPTICAL" else None,
            "ac_id": (str(identity.resource_id) if kind == "FIT_AP_OPTICAL" else
                        str(identity.target_id) if kind == "AC_RESOURCES" else None),
        })
    aggregate = _TERMINAL_STATES.get(parent.aggregate_state)
    if aggregate is None:
        if readonly or any(item["state"] == "drain_unconfirmed" for item in items):
            aggregate = "drain_unconfirmed"
        elif parent.cancel_intent:
            aggregate = "cancel_requested"
        else:
            aggregate = "running" if parent.aggregate_state == "RUNNING" else "preparing"
    summary = {key: sum(row[key] for row in by_kind.values()) for key in ("total", "completed", "failed", "cancelled", "active")}
    summary["by_kind"] = by_kind
    return {
        "parent_task_id": encode_id(parent.parent_task_id),
        "site_id": encode_id(parent.site_id),
        "launch_id": launch_id, "status": aggregate, "summary": summary, "items": items,
    }


def read_unfinished_trackside_parents(site, *, after_parent_task_id=0, limit=64):
    return read_unfinished_parent_journals_page(
        site, operation=_OPERATION, after_parent_task_id=after_parent_task_id, limit=limit,
    )


def _guard(request, response, site, launch_id, requested_site, requested_launch_id):
    response.headers.update(_NO_STORE)
    if not getattr(request.state, "desktop_session_authenticated", False):
        raise HTTPException(401, detail="desktop session required", headers=_NO_STORE)
    if (requested_site, requested_launch_id) != (str(site.site_id), launch_id) or not site.active():
        raise HTTPException(409, detail="persistent V2 scope changed", headers=_NO_STORE)


def _install_parent_reads(router, site, launch_id, held_site, *, readonly=False):
    def wire_parent(parent, native_site):
        return _wire(parent, read_parent_children(native_site, parent.parent_task_id), launch_id, site, readonly=readonly)

    def require_scope(request, response, requested_site, requested_launch_id, *, exact_task=False):
        _guard(request, response, site, launch_id, requested_site, requested_launch_id)
        expected = ["parent_task_id", "requested_launch_id", "site_id"] if exact_task else ["requested_launch_id", "site_id"]
        if readonly and sorted(key for key, _ in request.query_params.multi_items()) != expected:
            raise HTTPException(400, detail="select exact persistent V2 parent scope", headers=_NO_STORE)

    @router.get("/current")
    def current(request: Request, response: Response, site_id: str = Query(...), requested_launch_id: str = Query(...)):
        require_scope(request, response, site_id, requested_launch_id)
        try:
            with held_site() as native_site:
                parents = read_unfinished_trackside_parents(native_site)
                if len(parents) > 1:
                    raise HTTPException(409, detail={"code": "MULTIPLE_ACTIVE_PARENTS", "parent_task_ids": [str(item.parent_task_id) for item in parents]}, headers=_NO_STORE)
                if parents:
                    return wire_parent(parents[0], native_site)
        except (KeyError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
            raise HTTPException(409, detail="persisted parent status unavailable", headers=_NO_STORE) from exc
        empty = {"total": 0, "completed": 0, "failed": 0, "cancelled": 0, "active": 0}
        return {"site_id": site_id, "launch_id": launch_id, "parent_task_id": None, "status": "idle",
                "summary": {**empty, "by_kind": {kind: empty for kind in _CHILD_KINDS}}, "items": []}

    @router.get("/status")
    def parent_status(request: Request, response: Response, parent_task_id: str = Query(...), site_id: str = Query(...), requested_launch_id: str = Query(...)):
        require_scope(request, response, site_id, requested_launch_id, exact_task=True)
        try:
            with held_site() as native_site:
                try:
                    parent = read_parent_journal(native_site, _parent_task_id(parent_task_id))
                except KeyError as exc:
                    raise HTTPException(404, detail="parent task not found", headers=_NO_STORE) from exc
                if parent.operation != _OPERATION:
                    raise HTTPException(404, detail="parent task not found", headers=_NO_STORE)
                return wire_parent(parent, native_site)
        except (KeyError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
            raise HTTPException(409, detail="persisted parent status unavailable", headers=_NO_STORE) from exc


def install_readonly_trackside_optical_parent_reads(app, site, launch_id):
    router = APIRouter(prefix=_PATH, tags=["v2-persistent-trackside-optical-parent"])
    _install_parent_reads(router, site, launch_id, lambda: nullcontext(site), readonly=True)
    app.include_router(router)


def install_persistent_trackside_optical_parent_route(
    app, site, launch_id: str, *, runtime, launch_stopping: Callable[[], bool],
    adapters: Mapping[TracksideOpticalChildKind, object],
    ground_optical_reserved: Callable[[], bool] = lambda: False,
) -> Callable[[], bool]:
    from netconsole.repositories.v2_parent_child_journal import (
        create_parent_journal, finish_child_attempt, finish_pending_child,
        request_parent_cancel, resolve_child_drain, admit_parent_child_attempt,
        read_terminal_parent_journal_summaries,
    )
    _Journal.read_parent_children = staticmethod(read_parent_children)
    _Journal.admit_parent_child_attempt = staticmethod(admit_parent_child_attempt)
    _Journal.finish_child_attempt = staticmethod(finish_child_attempt)
    _Journal.read_parent_journal = staticmethod(read_parent_journal)
    _Journal.finish_pending_child = staticmethod(finish_pending_child)
    _Journal.request_parent_cancel = staticmethod(request_parent_cancel)
    _Journal.resolve_child_drain = staticmethod(resolve_child_drain)
    router = APIRouter(prefix=_PATH, tags=["v2-persistent-trackside-optical-parent"])
    lifetime_lock = Lock()
    lifespan_stopping = Event()
    starts_in_progress = 0
    dispatch_tasks: set[asyncio.Task] = set()
    owned_parents: set[int] = set()
    recovery_task: asyncio.Task | None = None
    startup_recovery_lock = Lock()
    startup_recovery_complete = False

    def create_parent_for_launch(journal_site, **kwargs):
        with lifetime_lock:
            current_parent_ids = tuple(owned_parents)
        return create_parent_journal(journal_site, current_trackside_parent_ids=current_parent_ids, **kwargs)

    journal = _Journal()
    journal.create_parent_journal = create_parent_for_launch
    service = TracksideOpticalParentService(journal, adapters)

    def stopping():
        return lifespan_stopping.is_set() or launch_stopping()

    @contextmanager
    def held_site():
        with runtime.hold_site() as (native_site, _root, _held):
            from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

            if isinstance(native_site, _ReadOnlySite):
                yield native_site
                return
            # Keep the JournalPort facade inside the runtime lease lifetime.
            closed = Event()
            journal_site = _ReadOnlySite(
                native_site.directory, native_site.site_id, closed,
                _transaction_gate=getattr(native_site, '_transaction_gate', None),
            )
            try:
                yield journal_site
            finally:
                closed.set()

    def static_site_in(journal_site):
        if int(site.site_id) != int(journal_site.site_id) or site.directory != journal_site.directory:
            raise HTTPException(409, detail="persistent V2 site changed")
        return site

    def guard(request: Request, response: Response, requested_site: str, requested_launch_id: str) -> None:
        _guard(request, response, site, launch_id, requested_site, requested_launch_id)

    def execute_pending(journal_site, parent, start_revision, *, stop_requested):
        request_sequence = 0

        def next_request_id() -> str:
            nonlocal request_sequence
            value = sha256(f"{parent.parent_task_id}:{start_revision}:{request_sequence}".encode()).hexdigest()[:32]
            request_sequence += 1
            return value

        final, _ = service.start_pending(
            journal_site, parent, parent.restore_scope(), request_id_factory=next_request_id, stopping=stop_requested,
        )
        if final.aggregate_state in _TERMINAL_STATES:
            with lifetime_lock:
                owned_parents.discard(final.parent_task_id)
        return final

    def dispatch_parent(parent_task_id: int, start_revision: int) -> None:
        """Run dispatch against a fresh runtime lease after the HTTP response."""
        try:
            with held_site() as journal_site:
                parent = read_parent_journal(journal_site, parent_task_id)
                if parent.site_id != journal_site.site_id or stopping():
                    return
                execute_pending(journal_site, parent, start_revision, stop_requested=stopping)
        except Exception:
            # The durable parent and owner attempt remain the source of truth.
            # Startup recovery reconciles exact admitted owners without replay.
            _LOG.exception("Persistent optical parent dispatch failed for task %s", parent_task_id)

    def unfinished_parents(journal_site, *, include_current_resident=False):
        after_parent_task_id = 0
        while True:
            parents = read_unfinished_trackside_parents(
                journal_site, after_parent_task_id=after_parent_task_id, limit=64,
            )
            yield from (parent for parent in parents if include_current_resident
                        or resident_optical_round_launch(journal_site, parent.parent_task_id) != launch_id)
            if len(parents) < 64:
                return
            after_parent_task_id = parents[-1].parent_task_id

    def settle_unfinished_parents() -> None:
        try:
            recover_retired_trackside_owners(runtime, unfinished_parents)
        except (OSError, ValueError, RuntimeError, DatabaseError):
            _LOG.exception("Unable to recover retired Trackside native owners")
        try:
            with held_site() as journal_site:
                for parent in unfinished_parents(journal_site):
                    try:
                        # The service reconciles exact persisted attempts without dispatching owners.
                        service.recover(journal_site, parent.parent_task_id)
                    except Exception:
                        _LOG.exception(
                            "Persistent optical parent recovery failed for task %s", parent.parent_task_id,
                        )
        except Exception:
            _LOG.exception("Unable to open persistent optical parent journal for recovery")

    def recover_unfinished_parents() -> None:
        nonlocal startup_recovery_complete
        with startup_recovery_lock:
            if not startup_recovery_complete:
                settle_unfinished_parents()
                startup_recovery_complete = True

    async def schedule_startup_recovery() -> None:
        nonlocal recovery_task
        # Do not delay application readiness on potentially slow native-owner reads.
        with lifetime_lock:
            if not stopping():
                recovery_task = asyncio.create_task(asyncio.to_thread(recover_unfinished_parents))

    def request_parent_shutdown() -> None:
        with lifetime_lock:
            parent_ids = tuple(owned_parents)
        if parent_ids:
            with held_site() as journal_site:
                for parent_id in parent_ids:
                    with journal_site.transaction_guard():
                        parent = read_parent_journal(journal_site, parent_id)
                        if parent.aggregate_state not in _TERMINAL_STATES and not parent.cancel_intent:
                            request_parent_cancel(journal_site, parent_id, expected_revision=parent.revision)

    def parent_work_drained() -> bool:
        with lifetime_lock:
            if starts_in_progress or dispatch_tasks or (recovery_task is not None and not recovery_task.done()):
                return False
        if not stopping():
            return True
        drained = True
        with held_site() as journal_site:
            # A previous process can leave an unresolved parent outside owned_parents.
            for pending in unfinished_parents(journal_site, include_current_resident=True):
                try:
                    parent = service.cancel(journal_site, pending.parent_task_id)
                except (KeyError, ValueError, RuntimeError, OSError, DatabaseError):
                    drained = False
                    _LOG.exception("Persistent optical parent drain failed for task %s", pending.parent_task_id)
                    continue
                if parent.aggregate_state in _TERMINAL_STATES:
                    with lifetime_lock:
                        owned_parents.discard(parent.parent_task_id)
                else:
                    drained = False
        return drained

    def preflight_resident_optical(journal_site, targets):
        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

        role = targets[0]["role"]
        static_site = static_site_in(journal_site)
        scope = capture_frozen_static_scope(static_site, address_role=role)
        candidate = {int(target.device_id): target for target in scope.targets if target.kind == "fit_ap"}
        ac_addresses = _ac_addresses(static_site, role, scope.static_revision)
        credentials = {}
        for row in targets:
            ap, ac = row["device_id"], row["ac_id"]
            target = candidate.get(ap)
            if (target is None or (target.ac_id, target.ac_state) != (str(ac), "ready")
                    or tuple((item.address_id, item.role, item.address) for item in target.addresses)
                    != ((str(row["address_id"]), role, row["address"]),)
                    or ac_addresses.get(ac) != [row["ac_address_id"]]):
                raise PermissionError("saved resident optical identity or address role changed")
            endpoint = preview_runtime_target(journal_site, ac, row["ac_address_id"])
            if (endpoint.kind, endpoint.role, endpoint.address) != ("ac", role, row["ac_address"]):
                raise PermissionError("saved resident optical AC management address changed")
            credentials[(ap, row["address_id"])] = row["address"]
            credentials[(ac, row["ac_address_id"])] = row["ac_address"]
        store = ProductSshCredentialStore(runtime)
        for (device_id, address_id), address in credentials.items():
            status = store.status(device_id, address_id)
            if (status["configured"], status["unreadable"], status["role"], status["address"]) != (
                True, False, role, address,
            ):
                raise PermissionError("saved resident optical credentials changed")
        children = _children(scope, ap_name=None, allowed=None, ac_addresses=ac_addresses,
                             preview_fingerprint=None, fit_ap_ids={row["device_id"] for row in targets})
        return scope, children

    def require_resident_optical_parent_admission(journal_site):
        with journal_site.transaction_guard():
            if next(unfinished_parents(journal_site, include_current_resident=True), None) is not None:
                raise PermissionError("direct Trackside parent has not drained")

    def run_resident_optical(intent, round_number, round_stopping):
        from netconsole.core.v2_unattended_plan_contract import OPTICAL_PLAN_FIELD
        from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan

        def stop_requested():
            return stopping() or round_stopping()

        with held_site() as journal_site:
            if stop_requested():
                return None
            scope, children = preflight_resident_optical(journal_site, intent.plan[OPTICAL_PLAN_FIELD])
            binding = ResidentOpticalRound(intent.optical_cycle_id, round_number, launch_id, intent.record_sha256,
                                           intent.source_id, intent.generation_id)
            with journal_site.transaction_guard():
                if stop_requested() or runtime.read_resident_plan_intent() != intent:
                    return None
                if read_unattended_plan(journal_site) != intent.plan:
                    raise PermissionError("saved resident optical plan changed before round admission")
                parent = service.create(journal_site, operation=_OPERATION, idempotency_key=binding.idempotency_key,
                                        scope=scope, children=children, resident_round=binding)
                with lifetime_lock:
                    owned_parents.add(parent.parent_task_id)
            if stop_requested():
                return service.cancel(journal_site, parent.parent_task_id)
            return execute_pending(journal_site, parent, parent.revision, stop_requested=stop_requested)

    def stop_resident_optical(intent):
        with held_site() as journal_site:
            _, latest = read_resident_optical_cycle(journal_site, intent.optical_cycle_id)
            if latest is None:
                return True
            binding, parent_id = latest
            if ((binding.launch_id, binding.source_id, binding.generation_id)
                    != (launch_id, intent.source_id, intent.generation_id)):
                return read_parent_journal(journal_site, parent_id).aggregate_state in _TERMINAL_STATES
            parent = service.cancel(journal_site, parent_id)
            if parent.aggregate_state in _TERMINAL_STATES:
                with lifetime_lock:
                    owned_parents.discard(parent_id)
                return True
            return False

    def recover_resident_optical(intent):
        with held_site() as journal_site:
            _, latest = read_resident_optical_cycle(journal_site, intent.optical_cycle_id)
            if latest is None:
                return
            binding, parent_id = latest
            parent = read_parent_journal(journal_site, parent_id)
            if parent.aggregate_state in _TERMINAL_STATES:
                return
            if (binding.launch_id != runtime.recovered_writer_launch_id or binding.launch_id == launch_id
                    or (binding.source_id, binding.generation_id) != (intent.source_id, intent.generation_id)
                    or intent.action == "ACTIVE" and binding.activation_sha256 != intent.record_sha256):
                raise PermissionError("resident optical recovery differs from the previous writer")
        recover_retired_trackside_owners(runtime, lambda journal_site: (read_parent_journal(journal_site, parent_id),))
        with held_site() as journal_site:
            parent = service.recover(journal_site, parent_id)
            if parent.aggregate_state not in _TERMINAL_STATES:
                raise PermissionError("resident optical prior round remains unconfirmed")

    def forget_dispatch(task: asyncio.Task) -> None:
        with lifetime_lock:
            dispatch_tasks.discard(task)

    async def drain_dispatch_tasks() -> None:
        lifespan_stopping.set()
        try:
            await asyncio.to_thread(request_parent_shutdown)
        except Exception:
            _LOG.exception("Unable to record Trackside parent cancellation during shutdown")
        with lifetime_lock:
            workers = tuple(dispatch_tasks)
            if recovery_task is not None:
                workers += (recovery_task,)
        await asyncio.gather(*(asyncio.shield(worker) for worker in workers), return_exceptions=True)

    app.router.add_event_handler("startup", schedule_startup_recovery)
    app.router.add_event_handler("shutdown", drain_dispatch_tasks)
    app.state.recover_trackside_parents = recover_unfinished_parents
    app.state.request_trackside_parent_shutdown = request_parent_shutdown
    app.state.preflight_resident_optical = preflight_resident_optical
    app.state.require_resident_optical_parent_admission = require_resident_optical_parent_admission
    app.state.run_resident_optical = run_resident_optical
    app.state.stop_resident_optical = stop_resident_optical
    app.state.recover_resident_optical = recover_resident_optical

    @router.post("/start", status_code=status.HTTP_202_ACCEPTED)
    async def start(request: Request, response: Response, selector: OpticalParentSelector = Body(...), site_id: str = Query(...), requested_launch_id: str = Query(...), idempotency_key: str = Header(..., alias="Idempotency-Key")):
        nonlocal starts_in_progress
        guard(request, response, site_id, requested_launch_id)
        if selector.role not in _ROLES:
            raise HTTPException(422, detail={"code": "INVALID_ADDRESS_ROLE", "message": "role must be PRIMARY or BACKUP"})
        if not re.fullmatch(r"[0-9a-f]{32}", idempotency_key):
            raise HTTPException(422, detail="Idempotency-Key must be lowercase hex32")
        if stopping():
            raise HTTPException(409, detail="persistent V2 launch is stopping")
        if recovery_task is not None:
            await asyncio.shield(recovery_task)
        with lifetime_lock:
            if stopping():
                raise HTTPException(409, detail="persistent V2 launch is stopping")
            starts_in_progress += 1
        try:
            with held_site() as journal_site:
                static_site = static_site_in(journal_site)
                scope = capture_frozen_static_scope(static_site, address_role=selector.role)
                allowed_orgs = _descendant_orgs(static_site, selector.organization_id, selector.include_descendants, scope.static_revision)
                children = _children(
                    scope, ap_name=selector.ap_name, allowed=allowed_orgs,
                    ac_addresses=_ac_addresses(static_site, selector.role, scope.static_revision),
                    preview_fingerprint=selector.preview_fingerprint,
                )
                with journal_site.transaction_guard():
                    if ground_optical_reserved():
                        raise HTTPException(409, "Ground unattended owns FIT-AP optical collection", headers=_NO_STORE)
                    parent = service.create(journal_site, operation=_OPERATION, idempotency_key=idempotency_key,
                                            scope=scope, children=children)
                start_revision = parent.revision
                with lifetime_lock:
                    if parent.aggregate_state == "PENDING" and parent.parent_task_id not in owned_parents:
                        owned_parents.add(parent.parent_task_id)
                        # Starlette sends the 202 before dispatching any child owner.
                        task = asyncio.create_task(asyncio.to_thread(
                            dispatch_parent, parent.parent_task_id, start_revision,
                        ))
                        dispatch_tasks.add(task)
                        task.add_done_callback(forget_dispatch)
                return _wire(parent, read_parent_children(journal_site, parent.parent_task_id), launch_id, static_site)
        except HTTPException:
            raise
        except TracksideTargetDrainConflict as exc:
            raise HTTPException(409, detail={
                "code": "TRACKSIDE_TARGET_DRAIN_UNCONFIRMED",
                "message": "所选目标的原采集任务尚未确认排空，本次未创建采集任务。",
                "details": {
                    "parent_task_id": encode_id(exc.parent_task_id),
                    "task_id": encode_id(exc.task_id),
                    "session_id": encode_id(exc.session_id),
                },
            }, headers=_NO_STORE) from exc
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        finally:
            with lifetime_lock:
                starts_in_progress -= 1

    @router.get("/archive")
    def archive(
        request: Request, response: Response, site_id: str = Query(...), requested_launch_id: str = Query(...),
        before_parent_task_id: str | None = Query(None),
    ):
        guard(request, response, site_id, requested_launch_id)
        keys = sorted(key for key, _ in request.query_params.multi_items())
        if keys not in (["requested_launch_id", "site_id"], ["before_parent_task_id", "requested_launch_id", "site_id"]):
            raise HTTPException(400, detail="invalid parent archive query")
        before = None if before_parent_task_id is None else _parent_task_id(before_parent_task_id)
        try:
            with held_site() as native_site:
                static_site_in(native_site)
                rows = read_terminal_parent_journal_summaries(
                    native_site, operation=_OPERATION, before_parent_task_id=before, limit=_ARCHIVE_PAGE_SIZE + 1,
                )
        except (OSError, ValueError, RuntimeError, DatabaseError) as exc:
            raise HTTPException(409, detail="persisted parent archive unavailable", headers={"Cache-Control": "no-store"}) from exc
        page = rows[:_ARCHIVE_PAGE_SIZE]
        return {
            "site_id": site_id, "launch_id": launch_id,
            "items": [{"parent_task_id": str(task_id), "status": _TERMINAL_STATES[state],
                       "role": role, "created_at_ns": str(created_at_ns)}
                      for task_id, state, role, created_at_ns in page],
            "next_cursor": str(page[-1][0]) if len(rows) > _ARCHIVE_PAGE_SIZE else None,
        }

    @router.post("/stop")
    def stop(request: Request, response: Response, parent_task_id: str = Query(...), site_id: str = Query(...), requested_launch_id: str = Query(...)):
        guard(request, response, site_id, requested_launch_id)
        try:
            with held_site() as native_site:
                static_site = static_site_in(native_site)
                parent = read_parent_journal(native_site, _parent_task_id(parent_task_id))
                if parent.site_id != native_site.site_id:
                    raise HTTPException(404, detail="parent task not found", headers=_NO_STORE)
                if resident_optical_round_launch(native_site, parent.parent_task_id) is not None:
                    raise HTTPException(409, detail="stop this resident optical round from Ground Unattended", headers=_NO_STORE)
                parent = service.cancel(native_site, parent.parent_task_id)
                if parent.aggregate_state in _TERMINAL_STATES:
                    with lifetime_lock:
                        owned_parents.discard(parent.parent_task_id)
                return _wire(parent, read_parent_children(native_site, parent.parent_task_id), launch_id, static_site)
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @contextmanager
    def held_read_site():
        with held_site() as native_site:
            static_site_in(native_site)
            yield native_site

    _install_parent_reads(router, site, launch_id, held_read_site)
    app.include_router(router)
    return parent_work_drained


__all__ = ["OpticalParentSelector", "install_persistent_trackside_optical_parent_route"]
