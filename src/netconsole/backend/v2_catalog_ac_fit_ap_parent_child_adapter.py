"""Parent-service adapter for the native AC and FIT-AP collection owners."""

from dataclasses import dataclass
from threading import RLock


_OPERATION_BY_KIND = {
    "AC_RESOURCES": "AC_FIT_AP_RESOURCES",
    "FIT_AP_OPTICAL": "FIT_AP_OPTICAL",
}
_TERMINAL_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})
_ALLOWED_OUTCOMES = _TERMINAL_OUTCOMES | {"DRAIN_UNCONFIRMED"}


@dataclass(frozen=True, slots=True)
class PreparedAcFitApChild:
    parent_task_id: int
    child_ref: str
    child_kind: str
    operation: str
    request_id: str
    task_id: int
    session_id: int
    coordinator: object
    native_prepared: object


class CatalogAcFitApParentChildAdapter:
    """Bind one parent child kind to its existing native coordinator."""

    def __init__(self, coordinator, child_kind: str):
        if child_kind not in _OPERATION_BY_KIND:
            raise ValueError("unsupported AC/FIT-AP parent child kind")
        expected_operation = _OPERATION_BY_KIND[child_kind]
        if expected_operation not in getattr(coordinator, "operations", ()):
            raise ValueError("native coordinator does not own the requested parent child kind")
        self._coordinator = coordinator
        self._child_kind = child_kind
        self._operation = expected_operation
        self._prepared: dict[tuple[int, int], PreparedAcFitApChild] = {}
        self._lock = RLock()

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        if getattr(identity, "child_kind", None) != self._child_kind:
            raise PermissionError("AC/FIT-AP child kind differs from this adapter")
        native_prepared = self._coordinator.prepare_parent_child_target(
            parent_task_id=parent_task_id, child_ref=child_ref, scope=scope, identity=identity,
            request_id=request_id, admit=admit,
        )
        owner = getattr(native_prepared, "owner", None)
        binding = getattr(owner, "_runtime_binding", None)
        admission = getattr(binding, "admission", None)
        if (type(getattr(admission, "task_id", None)) is not int
                or type(getattr(admission, "session_id", None)) is not int
                or admission.operation != self._operation
                or (admission.device_id, admission.address_id, admission.role)
                    != (identity.target_id, identity.address_id, identity.address_role)):
            raise PermissionError("native AC/FIT-AP admission differs from exact parent child")
        prepared = PreparedAcFitApChild(
            parent_task_id, child_ref, self._child_kind, self._operation, request_id,
            admission.task_id, admission.session_id, self._coordinator, native_prepared,
        )
        key = (prepared.task_id, prepared.session_id)
        with self._lock:
            if key in self._prepared:
                raise PermissionError("native AC/FIT-AP task already belongs to a parent child")
            self._prepared[key] = prepared
        return prepared

    def dispatch_parent_child(self, prepared):
        if type(prepared) is not PreparedAcFitApChild or prepared.coordinator is not self._coordinator:
            raise PermissionError("exact prepared AC/FIT-AP child required")
        with self._lock:
            if self._prepared.get((prepared.task_id, prepared.session_id)) is not prepared:
                raise PermissionError("prepared AC/FIT-AP child identity changed")
        evidence = self._coordinator.dispatch_parent_child(prepared.native_prepared)
        self._verify_evidence(evidence, prepared.task_id, prepared.session_id, prepared.operation, require_terminal=True)
        self._forget_terminal(prepared.task_id, prepared.session_id)
        return evidence

    def read_parent_child(self, task_id: int, session_id: int):
        if type(task_id) is not int or type(session_id) is not int or task_id <= 0 or session_id <= 0:
            raise PermissionError("exact integer AC/FIT-AP Task and Session required")
        result = self._coordinator.read_parent_child(task_id, session_id)
        if (getattr(result, "task_id", None), getattr(result, "session_id", None)) != (task_id, session_id):
            raise PermissionError("native AC/FIT-AP persisted result identity differs")
        if hasattr(result, "operation"):
            self._verify_evidence(result, task_id, session_id, self._operation, require_terminal=False)
            if getattr(result, "outcome", None) in _TERMINAL_OUTCOMES:
                self._forget_terminal(task_id, session_id)
        return result

    def _forget_terminal(self, task_id: int, session_id: int) -> None:
        """Release strong owner references after exact terminal evidence is verified."""
        with self._lock:
            self._prepared.pop((task_id, session_id), None)

    @staticmethod
    def _verify_evidence(evidence, task_id, session_id, operation, *, require_terminal):
        if (type(getattr(evidence, "task_id", None)) is not int
                or type(getattr(evidence, "session_id", None)) is not int
                or (evidence.task_id, evidence.session_id, getattr(evidence, "operation", None))
                    != (task_id, session_id, operation)):
            raise PermissionError("native AC/FIT-AP result differs from exact integer Task")
        outcome = getattr(evidence, "outcome", None)
        if outcome not in _ALLOWED_OUTCOMES or require_terminal and outcome not in _TERMINAL_OUTCOMES:
            raise PermissionError("native AC/FIT-AP result is not a confirmed terminal outcome")
        if outcome in {"OBSERVED", "RAW_ONLY"}:
            digest = getattr(evidence, "raw_receipt_sha256", None)
            refs = getattr(evidence, "receipt_refs", None)
            if (type(digest) is not str or len(digest) != 64
                    or any(character not in "0123456789abcdef" for character in digest)
                    or type(refs) is not tuple or len(refs) != 2
                    or {item.get("kind") for item in refs if type(item) is dict}
                        != {"raw_payload", "raw_receipt"}
                    or any(type(item) is not dict or type(item.get("id")) is not str
                           or type(item.get("sha256")) is not str or len(item["sha256"]) != 64
                           or any(character not in "0123456789abcdef" for character in item["sha256"])
                           for item in refs)):
                raise PermissionError("native AC/FIT-AP success lacks exact Raw receipt references")

    def cancel_parent_child(self, task_id: int, session_id: int) -> bool:
        try:
            drained = self._coordinator.cancel_parent_child(task_id, session_id)
        except (LookupError, PermissionError, RuntimeError, ValueError):
            # A pruned binding can acknowledge cancellation only after the
            # persisted native evidence independently proves a terminal task.
            try:
                result = self.read_parent_child(task_id, session_id)
            except (LookupError, PermissionError, RuntimeError, ValueError):
                return False
            return getattr(result, "outcome", None) in _TERMINAL_OUTCOMES
        if type(drained) is not bool:
            raise PermissionError("native AC/FIT-AP drain result is not confirmed")
        return drained

    def cancel_unstarted_parent_child(self, task_id: int, session_id: int):
        return self._coordinator.cancel_unstarted_parent_child(task_id, session_id)


__all__ = ["CatalogAcFitApParentChildAdapter", "PreparedAcFitApChild"]
