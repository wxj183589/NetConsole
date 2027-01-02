"""Parent-owned adapter for exact native switch port and LLDP collection."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from sqlite3 import DatabaseError
from threading import RLock

from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import require_id

_MAX_RETAINED_BINDINGS = 128
_TERMINAL_TASK_STATES = frozenset({"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"})
_TERMINAL_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})
_TASK_STATE_BY_OUTCOME = {
    "OBSERVED": "COMPLETED",
    "RAW_ONLY": "RAW_ONLY",
    "FAILED": "FAILED",
    "CANCELLED": "CANCELLED",
    "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
}


@dataclass(frozen=True, slots=True)
class ParentChildEvidence:
    task_id: int
    session_id: int
    operation: str
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    outcome: str
    fact_count: int | None
    raw_receipt_sha256: str | None
    receipt_refs: tuple[dict[str, str], ...]


@dataclass(frozen=True, slots=True)
class ParentChildUnresolved:
    task_id: int
    session_id: int
    state: str
    reason: str


@dataclass(frozen=True, slots=True)
class PreparedSwitchChild:
    parent_task_id: int
    child_ref: str
    operation: str
    request_id: str
    device_id: int
    address_id: int
    coordinator: object
    owner: object


def provide_saved_switch_credentials(coordinator, prepared, role):
    store = ProductSshCredentialStore(coordinator._admission)
    status = store.status(prepared.device_id, prepared.address_id)
    if (status["configured"], status["unreadable"], status["role"]) != (True, False, role):
        raise PermissionError("saved exact switch SSH credential unavailable")
    config = store.resolve(prepared.device_id, prepared.address_id, expected_scope=status["scope_key"])
    if config is None:
        raise PermissionError("saved exact switch SSH credential unavailable")
    try:
        coordinator.provide(
            prepared.request_id, prepared.owner.pending.scope, config.port, config.username, config.password,
        )
    finally:
        del config


def read_switch_collection_evidence(runtime, task_id, session_id, *, admission=None):
    with runtime.hold_site() as (site, _, __):
        from netconsole.repositories.v2_persistent_collection_tasks import (
            read_collection_history_task, read_collection_raw_evidence, read_collection_task,
        )
        task = read_collection_task(site, task_id)
        if task is None or task.session_id != session_id:
            raise PermissionError("exact persisted switch child task unavailable")
        history = read_collection_history_task(site, task_id)
        if history is None:
            if admission is not None and task.state == "DRAIN_UNCONFIRMED":
                return ParentChildEvidence(
                    admission.task_id, admission.session_id, admission.operation, admission.source_id,
                    admission.generation_id, admission.device_id, admission.address_id, admission.role,
                    "DRAIN_UNCONFIRMED", None, None, (),
                )
            return ParentChildUnresolved(task_id, session_id, task.state, "terminal History evidence unavailable")
        if (history.site_id, history.session_id, history.operation) != (site.site_id, session_id, task.operation) or task.operation not in {
            "SWITCH_LLDP", "SWITCH_PORT_INVENTORY",
        }:
            raise PermissionError("switch child History identity differs from exact Tasks row")
        if (task.state, task.outcome, task.fact_count) != (
            _TASK_STATE_BY_OUTCOME.get(history.outcome), history.outcome, history.fact_count,
        ):
            raise PermissionError("switch child Tasks terminal facts differ from native History")
        if admission is not None:
            if (history.task_id, history.session_id, history.operation, history.source_id, history.generation_id,
                history.device_id, history.address_id, history.role) != (
                admission.task_id, admission.session_id, admission.operation, admission.source_id,
                admission.generation_id, admission.device_id, admission.address_id, admission.role,
            ):
                raise PermissionError("switch child History differs from exact native admission")
        refs = ()
        raw_fields = (
            history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id, history.raw_locator,
        )
        if history.outcome in {"OBSERVED", "RAW_ONLY"} and any(value is None for value in raw_fields):
            raise PermissionError("switch child terminal outcome lacks exact Raw receipt evidence")
        if any(value is not None for value in raw_fields):
            if any(value is None for value in raw_fields):
                raise PermissionError("switch child Raw receipt identity is incomplete")
            indexed, payload, receipt = read_collection_raw_evidence(site, task_id)
            receipt_sha256 = sha256(receipt).hexdigest()
            if indexed != history or receipt_sha256 != history.raw_receipt_sha256:
                raise PermissionError("switch child Raw receipt differs from native History")
            refs = (
                {"kind": "raw_payload", "id": str(history.raw_file_id), "sha256": sha256(payload).hexdigest()},
                {"kind": "raw_receipt", "id": str(history.receipt_file_id), "sha256": receipt_sha256},
            )
        return ParentChildEvidence(
            history.task_id, history.session_id, history.operation, history.source_id, history.generation_id,
            history.device_id, history.address_id, history.role, history.outcome, history.fact_count,
            history.raw_receipt_sha256, refs,
        )

class CatalogSwitchParentChildAdapter:
    """Bind parent admissions to the existing Catalog switch owners."""

    def __init__(self, service):
        self._service = service
        self._prepared: dict[tuple[int, int], PreparedSwitchChild] = {}
        self._lock = RLock()

    def _prune_terminal_bindings(self):
        with self._lock:
            candidates = tuple(self._prepared.items())
        terminal = []
        for key, binding in candidates:
            try:
                admission = binding.owner._drain_admission()
                snapshot = binding.owner.task_snapshot()
                tasks = snapshot.get("tasks")
                if (binding.owner.unattended_state not in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"}
                        and snapshot.get("status") == "READ" and isinstance(tasks, list) and len(tasks) == 1
                        and (tasks[0].get("task_id"), tasks[0].get("session_id")) ==
                            (str(admission.task_id), str(admission.session_id))
                        and tasks[0].get("state") in _TERMINAL_TASK_STATES):
                    terminal.append((key, binding))
            except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
                continue
        if terminal:
            with self._lock:
                for key, binding in terminal:
                    if self._prepared.get(key) is binding:
                        del self._prepared[key]

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        operation = getattr(identity, "child_kind", None)
        if operation not in {"SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}:
            raise PermissionError("exact switch child kind required")
        device_id = require_id(identity.target_id)
        targets = [target for target in scope.targets if target.device_id == str(device_id) and target.kind == "switch"]
        if len(targets) != 1:
            raise PermissionError("switch child target is absent or ambiguous in frozen Static scope")
        organization_id = targets[0].organization_id
        frozen_org = None if organization_id is None else require_id(int(organization_id))
        with self._lock:
            at_capacity = len(self._prepared) >= _MAX_RETAINED_BINDINGS
        if at_capacity:
            self._prune_terminal_bindings()
        with self._lock:
            if len(self._prepared) >= _MAX_RETAINED_BINDINGS:
                raise RuntimeError("parent switch evidence bindings are full")
            coordinator = self._service._owner(operation)
            # The native site lease excludes Catalog metadata writes through
            # task admission. Trackside dispatch keeps its lease until drain.
            with coordinator._admission.hold_site() as (site, _, __):
                with site.transaction_guard(), closing(site._open("static")) as db:
                    current = db.execute(
                        "SELECT org_id FROM devices WHERE device_id=? AND kind='switch' AND retired=0", (device_id,),
                    ).fetchone()
                if current != (frozen_org,):
                    raise PermissionError("switch organization differs from frozen parent scope")
                prepared = coordinator.prepare_parent_child_target(
                    parent_task_id=parent_task_id, child_ref=child_ref, scope=scope, identity=identity,
                    request_id=request_id, admit=admit,
                )
            owner = prepared.owner
            admission = owner._drain_admission()
            if (admission.device_id, admission.address_id, admission.operation) != (
                prepared.device_id, prepared.address_id, operation,
            ):
                raise PermissionError("prepared native switch task differs from parent child")
            binding = PreparedSwitchChild(
                parent_task_id, child_ref, operation, request_id, prepared.device_id, prepared.address_id,
                coordinator, owner,
            )
            key = (admission.task_id, admission.session_id)
            if key in self._prepared:
                raise PermissionError("native switch task already belongs to another parent child")
            self._prepared[key] = binding
        return binding

    def dispatch_parent_child(self, prepared, *, stop_requested=lambda: False):
        if type(prepared) is not PreparedSwitchChild:
            raise PermissionError("exact prepared switch parent child required")
        admission = prepared.owner._drain_admission()
        with self._lock:
            if self._prepared.get((admission.task_id, admission.session_id)) is not prepared:
                raise PermissionError("prepared switch child identity changed")
        rejection = "SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM"

        def prepare_connection():
            nonlocal rejection
            rejection = "SAVED_SWITCH_SSH_CREDENTIAL_UNAVAILABLE"
            provide_saved_switch_credentials(prepared.coordinator, prepared, admission.role)
            rejection = "SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM"

        try:
            self._service._run(
                prepared.coordinator, prepared.device_id, prepared.address_id, prepared.request_id,
                connection_hold_stop=prepared.owner._stop, admission_active=lambda: not stop_requested(),
                prepare_connection=prepare_connection,
            )
        except HostFitApSshCloseUnconfirmed:
            evidence = self.read_parent_child(admission.task_id, admission.session_id)
            if not isinstance(evidence, ParentChildEvidence) or evidence.outcome != "DRAIN_UNCONFIRMED":
                raise
            return evidence
        except (CatalogCollectionNotStarted, OSError, RuntimeError, ValueError, DatabaseError) as error:
            try:
                settled = prepared.owner.reject_unstarted(error_code=rejection)
            except (OSError, RuntimeError, ValueError, DatabaseError) as settle_error:
                raise error from settle_error
            if not settled:
                raise
        evidence = self.read_parent_child(admission.task_id, admission.session_id)
        if not isinstance(evidence, ParentChildEvidence):
            raise PermissionError("native switch child did not produce terminal History evidence")
        return evidence

    def read_parent_child(self, task_id, session_id):
        with self._lock:
            prepared = self._prepared.get((task_id, session_id))
        if prepared is None:
            return read_switch_collection_evidence(self._runtime_for_task(task_id, session_id), task_id, session_id)
        return read_switch_collection_evidence(
            prepared.coordinator._admission, task_id, session_id, admission=prepared.owner._drain_admission(),
        )

    def cancel_parent_child(self, task_id, session_id):
        with self._lock:
            prepared = self._prepared.get((task_id, session_id))
        if prepared is None:
            # A pruned binding can only have had a verified terminal native
            # Tasks row. Re-read persisted identity and History before
            # acknowledging drain to the parent journal.
            try:
                evidence = self.read_parent_child(task_id, session_id)
            except (AttributeError, LookupError, OSError, PermissionError, RuntimeError, TypeError, ValueError):
                return False
            return isinstance(evidence, ParentChildEvidence) and evidence.outcome in _TERMINAL_OUTCOMES
        coordinator, scheduler = prepared.coordinator, self._service.scheduler
        result = coordinator.cancel_exact_task(scheduler, task_id, session_id)
        if result.get("drain") == "DRAIN_PENDING":
            try:
                target = (prepared.device_id, prepared.address_id, prepared.request_id)
                admission = prepared.owner._drain_admission()
                if (admission.task_id, admission.session_id) != (task_id, session_id) or (
                    coordinator.exact_dispatch_owner(*target) is not prepared.owner
                ):
                    return False
                if not self._service.recover(prepared.operation, *target):
                    return False
            except (OSError, RuntimeError, ValueError, DatabaseError):
                return False
            # Native recovery can finish before the original scheduler job exits.
            result = coordinator.cancel_exact_task(scheduler, task_id, session_id)
        return result.get("drain") == "DRAINED"

    def cancel_unstarted_parent_child(self, task_id, session_id):
        with self._lock:
            prepared = self._prepared.get((task_id, session_id))
        if prepared is None:
            result = self.read_parent_child(task_id, session_id)
            if isinstance(result, ParentChildUnresolved):
                return result
            raise PermissionError("unmounted switch admission cannot be cancelled by numeric identity alone")
        runtime = prepared.coordinator._admission
        with runtime.hold_site() as (site, _, __):
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
            task = read_collection_task(site, task_id)
            if task is None or (task.session_id, task.operation, task.state) != (session_id, prepared.operation, "ADMITTED"):
                raise PermissionError("switch child is no longer the exact unstarted admission")
        prepared.owner.request_shutdown()
        return self.read_parent_child(task_id, session_id)

    def _runtime_for_task(self, task_id, session_id):
        for operation in ("SWITCH_PORT_INVENTORY", "SWITCH_LLDP"):
            try:
                return self._service._owner(operation)._admission
            except PermissionError:
                continue
        raise PermissionError("switch runtime is unavailable for exact persisted child read")


__all__ = ["CatalogSwitchParentChildAdapter", "ParentChildEvidence", "ParentChildUnresolved"]
