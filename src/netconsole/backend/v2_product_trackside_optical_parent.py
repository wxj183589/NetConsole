"""Parent lifecycle orchestration for exact all-site optical child owners.

The service injects the durable B journal and native C/F owner adapters. It
never implements device collection and cannot dispatch until B confirms the
atomic owner admission.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from enum import StrEnum
from json import dumps
from typing import Protocol

from netconsole.repositories.v2_parent_child_journal import ParentJournalConflict


class TracksideOpticalChildKind(StrEnum):
    SWITCH_PORT_INVENTORY = "SWITCH_PORT_INVENTORY"
    SWITCH_LLDP = "SWITCH_LLDP"
    AC_RESOURCES = "AC_RESOURCES"
    FIT_AP_OPTICAL = "FIT_AP_OPTICAL"


class TracksideOpticalParentState(StrEnum):
    PREPARING = "PREPARING"
    RUNNING = "RUNNING"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    DRAIN_UNCONFIRMED = "DRAIN_UNCONFIRMED"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


_SETTLED_CHILD_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})
_SETTLED_PARENT_STATES = frozenset({"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"})
_JOURNAL_WRITE_ATTEMPTS = 3


def _canonical_id(value: object, field_name: str) -> str:
    if (
        type(value) is not str
        or not value.isascii()
        or not value.isdecimal()
        or value.startswith("0")
    ):
        raise ValueError(f"{field_name} must be a canonical decimal string")
    return value


def _copy_mapping(value: Mapping[str, object] | None) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("evidence must be a mapping")
    return dict(value)


@dataclass(frozen=True, slots=True)
class TracksideOpticalChildStart:
    parent_id: str
    child_group_id: str
    kind: TracksideOpticalChildKind
    scope_snapshot_id: str
    site_id: str
    launch_id: str
    targets: tuple[Mapping[str, str], ...]

    def __post_init__(self) -> None:
        for name in ("parent_id", "child_group_id", "site_id", "launch_id"):
            if type(getattr(self, name)) is not str or not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if not isinstance(self.kind, TracksideOpticalChildKind):
            raise ValueError("unsupported trackside optical child kind")
        if type(self.scope_snapshot_id) is not str or not self.scope_snapshot_id.strip():
            raise ValueError("scope_snapshot_id is required")
        if type(self.targets) is not tuple or not self.targets:
            raise ValueError("child targets must be a non-empty frozen tuple")
        target_fields = {
            TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: {"device_id", "address_id", "role", "address"},
            TracksideOpticalChildKind.SWITCH_LLDP: {"device_id", "address_id", "role", "address"},
            TracksideOpticalChildKind.AC_RESOURCES: {"ac_id", "address_id", "role", "address"},
            TracksideOpticalChildKind.FIT_AP_OPTICAL: {"device_id", "address_id", "ac_id", "role", "address"},
        }[self.kind]
        identity_field = "ac_id" if self.kind is TracksideOpticalChildKind.AC_RESOURCES else "device_id"
        seen: set[tuple[str, ...]] = set()
        for target in self.targets:
            if not isinstance(target, Mapping) or set(target) != target_fields:
                raise ValueError(f"invalid target shape for {self.kind.value}")
            _canonical_id(target[identity_field], identity_field)
            _canonical_id(target["address_id"], "address_id")
            if self.kind is TracksideOpticalChildKind.FIT_AP_OPTICAL:
                _canonical_id(target["ac_id"], "ac_id")
            if target["role"] not in {"PRIMARY", "BACKUP"} or type(target["address"]) is not str:
                raise ValueError("invalid target role or address")
            identity = tuple(str(target[key]) for key in sorted(target_fields))
            if identity in seen:
                raise ValueError("duplicate child target")
            seen.add(identity)


@dataclass(frozen=True, slots=True)
class TracksideOpticalChildItem:
    target_key: str
    state: str
    task_id: str | None = None
    session_id: str | None = None
    reason_code: str | None = None
    receipt: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.target_key) is not str or not self.target_key.strip():
            raise ValueError("target_key is required")
        if type(self.state) is not str or not self.state.strip():
            raise ValueError("child item state is required")
        object.__setattr__(self, "receipt", _copy_mapping(self.receipt))


@dataclass(frozen=True, slots=True)
class TracksideOpticalChildRef:
    parent_id: str
    child_group_id: str
    kind: TracksideOpticalChildKind
    scope_snapshot_id: str
    site_id: str
    launch_id: str
    targets: tuple[Mapping[str, str], ...]
    state: str
    items: tuple[TracksideOpticalChildItem, ...] = ()
    drain_confirmed: bool = False
    receipt: Mapping[str, object] = field(default_factory=dict)

    @classmethod
    def pending(cls, request: TracksideOpticalChildStart) -> TracksideOpticalChildRef:
        return cls(
            request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
            request.site_id, request.launch_id, request.targets, "PREPARING",
        )

    def __post_init__(self) -> None:
        object.__setattr__(self, "receipt", _copy_mapping(self.receipt))

    def assert_matches(self, request: TracksideOpticalChildStart) -> None:
        actual = (
            self.parent_id, self.child_group_id, self.kind, self.scope_snapshot_id,
            self.site_id, self.launch_id, self.targets,
        )
        expected = (
            request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
            request.site_id, request.launch_id, request.targets,
        )
        if actual != expected:
            raise ValueError("child adapter returned a mismatched parent handoff reference")

    def to_record(self) -> dict[str, object]:
        return {
            "parent_id": self.parent_id,
            "child_group_id": self.child_group_id,
            "kind": self.kind.value,
            "scope_snapshot_id": self.scope_snapshot_id,
            "site_id": self.site_id,
            "launch_id": self.launch_id,
            "targets": [dict(target) for target in self.targets],
            "state": self.state,
            "items": [
                {
                    "target_key": item.target_key,
                    "state": item.state,
                    "task_id": item.task_id,
                    "session_id": item.session_id,
                    "reason_code": item.reason_code,
                    "receipt": dict(item.receipt),
                }
                for item in self.items
            ],
            "drain_confirmed": self.drain_confirmed,
            "receipt": dict(self.receipt),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, object]) -> TracksideOpticalChildRef:
        return cls(
            parent_id=str(record["parent_id"]),
            child_group_id=str(record["child_group_id"]),
            kind=TracksideOpticalChildKind(str(record["kind"])),
            scope_snapshot_id=str(record["scope_snapshot_id"]),
            site_id=str(record["site_id"]),
            launch_id=str(record["launch_id"]),
            targets=tuple(dict(target) for target in record["targets"]),
            state=str(record["state"]),
            items=tuple(TracksideOpticalChildItem(**dict(item)) for item in record.get("items", [])),
            drain_confirmed=bool(record.get("drain_confirmed", False)),
            receipt=dict(record.get("receipt", {})),
        )


class TracksideOpticalChildAdapter(Protocol):
    """Required backend-owner surface. This module does not implement it."""

    def start(self, request: TracksideOpticalChildStart) -> TracksideOpticalChildRef: ...
    def read(self, ref: TracksideOpticalChildRef) -> TracksideOpticalChildRef: ...
    def cancel(self, ref: TracksideOpticalChildRef) -> None: ...
    def recover(self, ref: TracksideOpticalChildRef) -> TracksideOpticalChildRef: ...


class ParentChildAdmission(Protocol):
    """Structural view of B's committed atomic admission result."""

    admission: object
    child_ref: str
    attempt_number: int
    parent_revision: int


class ParentChildEvidence(Protocol):
    """Exact native-owner evidence returned by a C/F adapter."""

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
    receipt_refs: tuple[Mapping[str, str], ...]


class DurableParentJournalPort(Protocol):
    """B repository calls used by the parent orchestration."""

    def create_parent_journal(self, site, *, operation: str, idempotency_key: str, scope: object, children: tuple[object, ...]): ...
    def read_parent_children(self, site, parent_task_id: int) -> tuple[object, ...]: ...
    def admit_parent_child_attempt(self, site, parent_task_id: int, child_ref: str, *, expected_revision: int, source_id: int, generation_id: int) -> ParentChildAdmission: ...
    def finish_child_attempt(self, site, parent_task_id: int, child_ref: str, attempt_number: int, *, expected_revision: int, outcome: str, fact_count: int | None, raw_receipt_sha256: str | None, receipt_refs: tuple[Mapping[str, str], ...]): ...
    def read_parent_journal(self, site, parent_task_id: int): ...
    def finish_pending_child(self, site, parent_task_id: int, child_ref: str, *, expected_revision: int, outcome: str): ...
    def request_parent_cancel(self, site, parent_task_id: int, *, expected_revision: int): ...
    def resolve_child_drain(
        self, site, parent_task_id: int, child_ref: str, attempt_number: int, *, expected_revision: int,
    ): ...


class ParentOwnedChildAdapter(Protocol):
    """C/F adapter contract. Preparation persists and binds, but never dispatches."""

    def prepare_parent_child_target(
        self, *, parent_task_id: int, child_ref: str, scope: object, identity: object,
        request_id: str, admit: object,
    ) -> object: ...
    def dispatch_parent_child(self, prepared: object, *, stop_requested: Callable[[], bool],
                              ac_current_is_usable: Callable[[], bool] | None = None) -> ParentChildEvidence: ...
    def read_parent_child(self, task_id: int, session_id: int) -> ParentChildEvidence | object: ...
    def cancel_parent_child(self, task_id: int, session_id: int) -> bool: ...
    def cancel_unstarted_parent_child(self, task_id: int, session_id: int) -> ParentChildEvidence | object: ...


class TracksideOpticalParentService:
    """Persist parent attempts before native dispatch and record only exact receipts.

    The repository and adapters are injected so this service can use B's durable
    journal and C/F's real owner paths without reimplementing either contract.
    Each child admission is serialized through the parent's current revision.
    Native dispatch starts only after the atomic admission callback returns.
    """

    _OWNER_OPERATIONS = {
        TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: "SWITCH_PORT_INVENTORY",
        TracksideOpticalChildKind.SWITCH_LLDP: "SWITCH_LLDP",
        TracksideOpticalChildKind.AC_RESOURCES: "AC_FIT_AP_RESOURCES",
        TracksideOpticalChildKind.FIT_AP_OPTICAL: "FIT_AP_OPTICAL",
    }

    def __init__(self, repository: DurableParentJournalPort, adapters: Mapping[TracksideOpticalChildKind, ParentOwnedChildAdapter]):
        self._repository = repository
        self._adapters = dict(adapters)

    def create(self, site, *, operation: str, idempotency_key: str, scope: object, children: tuple[object, ...],
               resident_round=None):
        """Persist the frozen scope and entire expected-child set before any owner work."""
        if not children:
            raise ValueError("a parent task requires a complete non-empty child set")
        return self._repository.create_parent_journal(
            site, operation=operation, idempotency_key=idempotency_key, scope=scope, children=children,
            **({"resident_round": resident_round} if resident_round is not None else {}),
        )

    def start_pending(self, site, parent, scope: object, *, request_id_factory, stopping=lambda: False):
        """Admit then dispatch each still-pending exact child of a persisted parent."""
        if parent.site_id != site.site_id or parent.restore_scope() != scope:
            raise ValueError("parent scope or site differs from its durable journal")
        current = self._repository.read_parent_journal(site, parent.parent_task_id)

        def stop_requested():
            return stopping() or self._repository.read_parent_journal(site, parent.parent_task_id).cancel_intent

        results = []
        # Journal order is based on content hashes. Move AC refreshes ahead
        # of their dependent FIT-AP work while keeping the remaining order.
        children = self._repository.read_parent_children(site, parent.parent_task_id)
        children = sorted(children, key=lambda item: item.identity.child_kind != TracksideOpticalChildKind.AC_RESOURCES)
        selected_aps: dict[tuple[int, str], list[int]] = {}
        for child in children:
            identity = child.identity
            if (identity.child_kind == TracksideOpticalChildKind.FIT_AP_OPTICAL
                    and identity.target_id == identity.scope_target_id and identity.resource_id is not None):
                selected_aps.setdefault((identity.resource_id, identity.address_role), []).append(identity.target_id)
        failures: list[tuple[str, Exception]] = []
        for child in children:
            if stopping():
                self._ensure_cancel_intent(site, parent.parent_task_id)
            current = self._repository.read_parent_journal(site, parent.parent_task_id)
            if current.cancel_intent and child.state == "PENDING":
                current = self._settle_pending_child(site, current, child.child_ref)
                continue
            if child.state != "PENDING":
                continue
            kind = TracksideOpticalChildKind(child.identity.child_kind)
            if kind is TracksideOpticalChildKind.FIT_AP_OPTICAL and not self._fit_ap_ac_current_is_usable(
                site, parent.parent_task_id, scope, child,
            ):
                # No FIT-AP Tasks owner is admitted without current AC resource
                # evidence from the exact successful AC child attempt.  The
                # durable child remains an explicit failed dependency outcome.
                current = self._repository.read_parent_journal(site, parent.parent_task_id)
                current = self._settle_pending_child(site, current, child.child_ref)
                continue
            adapter = self._adapters[kind]
            admitted: list[ParentChildAdmission] = []

            def admit(source_id: int, generation_id: int, *, exact_child=child) -> ParentChildAdmission:
                nonlocal current
                identity = exact_child.identity
                indirect_ac = kind is TracksideOpticalChildKind.AC_RESOURCES and identity.scope_target_id != identity.target_id
                expected_revision = current.revision
                # Keep the live relationship check and Tasks admission within the site gate.
                with site.transaction_guard() if indirect_ac else nullcontext():
                    if indirect_ac and not _has_selected_ap_on_ac(
                        site, identity.target_id, selected_aps.get((identity.target_id, identity.address_role), ()),
                    ):
                        raise PermissionError("no selected FIT-AP still belongs to the frozen AC")
                    result = self._repository.admit_parent_child_attempt(
                        site, current.parent_task_id, exact_child.child_ref,
                        expected_revision=expected_revision, source_id=source_id, generation_id=generation_id,
                    )
                admitted.append(result)
                if result.child_ref != exact_child.child_ref or result.parent_revision != expected_revision + 1:
                    raise ValueError("atomic child admission returned a different identity or revision")
                current = _journal_with_revision(current, result.parent_revision)
                if result.admission.operation != self._OWNER_OPERATIONS[kind]:
                    raise ValueError("atomic owner operation differs from the parent child kind")
                if (result.admission.device_id, result.admission.address_id, result.admission.role) != (
                    exact_child.identity.target_id, exact_child.identity.address_id, exact_child.identity.address_role,
                ):
                    raise ValueError("atomic owner target differs from the frozen parent child")
                return result

            preparation_error = None
            try:
                prepared = adapter.prepare_parent_child_target(
                    parent_task_id=current.parent_task_id, child_ref=child.child_ref, scope=scope,
                    identity=child.identity, request_id=request_id_factory(), admit=admit,
                )
            except Exception as exc:
                if admitted:
                    preparation_error = exc
                else:
                    fresh = self._repository.read_parent_journal(site, parent.parent_task_id)
                    current = self._settle_pending_child(site, fresh, child.child_ref)
                    continue
            if len(admitted) != 1:
                raise ValueError("owner preparation did not perform exactly one atomic admission")
            try:
                if preparation_error is None:
                    if kind is TracksideOpticalChildKind.FIT_AP_OPTICAL:
                        evidence = adapter.dispatch_parent_child(
                            prepared, stop_requested=stop_requested,
                            ac_current_is_usable=lambda: self._fit_ap_ac_current_is_usable(
                                site, parent.parent_task_id, scope, child,
                            ),
                        )
                    else:
                        evidence = adapter.dispatch_parent_child(prepared, stop_requested=stop_requested)
                else:
                    # Preparation can fail after the exact owner commits its failure.
                    owner = admitted[0].admission
                    evidence = adapter.read_parent_child(owner.task_id, owner.session_id)
                    if not _is_evidence(evidence) or evidence.outcome != "FAILED":
                        raise preparation_error
                self._verify_evidence(child.identity, admitted[0], evidence)
                current = self._repository.read_parent_journal(site, parent.parent_task_id)
                current = self._repository.finish_child_attempt(
                    site, current.parent_task_id, child.child_ref, admitted[0].attempt_number,
                    expected_revision=current.revision, outcome=evidence.outcome,
                    fact_count=evidence.fact_count, raw_receipt_sha256=evidence.raw_receipt_sha256,
                    receipt_refs=evidence.receipt_refs,
                )
                results.append(evidence)
            except Exception as exc:
                # The exact admitted child stays unresolved for recovery, but
                # its failure must not strand independent pending children.
                failures.append((child.child_ref, exc))
        if failures:
            raise failures[0][1]
        return current, tuple(results)

    def _fit_ap_ac_current_is_usable(self, site, parent_task_id, scope, child) -> bool:
        """Require exact AC Current published by its preceding parent child."""
        identity = child.identity
        frozen_targets = [target for target in scope.targets if target.device_id == str(identity.scope_target_id)]
        if len(frozen_targets) != 1 or frozen_targets[0].kind != "fit_ap":
            return False
        frozen = frozen_targets[0]
        if frozen.ac_state != "ready" or frozen.ac_id is None:
            return False
        current_children = self._repository.read_parent_children(site, parent_task_id)
        ac_children = [
            item for item in current_children
            if item.identity.child_kind == TracksideOpticalChildKind.AC_RESOURCES.value
            and item.identity.target_id == int(frozen.ac_id)
        ]
        if len(ac_children) != 1:
            return False
        ac_child = ac_children[0]
        attempt = ac_child.latest_attempt
        if ac_child.state != "OBSERVED" or attempt is None or attempt.outcome != "OBSERVED":
            return False
        return _ac_current_matches_attempt(site, ac_child.identity, attempt)

    def cancel(self, site, parent_task_id: int, *, request_cancel: bool = True):
        """Stop exact active owners and terminalize only children with no owner."""
        if request_cancel:
            self._ensure_cancel_intent(site, parent_task_id)
        children = self._repository.read_parent_children(site, parent_task_id)
        failures: list[tuple[str, Exception]] = []
        for child in children:
            try:
                self._cancel_child(site, parent_task_id, child)
            except Exception as exc:
                # Keep this child's persisted owner unresolved and continue
                # draining independent owners before reporting stop incomplete.
                failures.append((child.child_ref, exc))
        if failures:
            child_ref, error = failures[0]
            raise RuntimeError(
                f"parent stop incomplete for {len(failures)} child(s), first child {child_ref}"
            ) from error
        return self._repository.read_parent_journal(site, parent_task_id)

    def _ensure_cancel_intent(self, site, parent_task_id):
        for attempt in range(_JOURNAL_WRITE_ATTEMPTS):
            current = self._repository.read_parent_journal(site, parent_task_id)
            if current.cancel_intent or current.aggregate_state in _SETTLED_PARENT_STATES:
                return
            try:
                self._repository.request_parent_cancel(site, parent_task_id, expected_revision=current.revision)
                return
            except ParentJournalConflict:
                if attempt + 1 == _JOURNAL_WRITE_ATTEMPTS:
                    raise

    def _settle_pending_child(self, site, current, child_ref, *, cancel_only=False):
        parent_task_id = current.parent_task_id
        for attempt in range(_JOURNAL_WRITE_ATTEMPTS):
            outcome = "CANCELLED" if current.cancel_intent or cancel_only else "FAILED"
            try:
                return self._repository.finish_pending_child(
                    site, parent_task_id, child_ref, expected_revision=current.revision, outcome=outcome,
                )
            except ParentJournalConflict:
                current = self._repository.read_parent_journal(site, parent_task_id)
                child = next((item for item in self._repository.read_parent_children(site, parent_task_id)
                              if item.child_ref == child_ref), None)
                if child is None or child.latest_attempt is not None:
                    raise
                if child.state in {"FAILED", "CANCELLED"}:
                    return current
                if child.state != "PENDING" or attempt + 1 == _JOURNAL_WRITE_ATTEMPTS:
                    raise

    def _cancel_child(self, site, parent_task_id: int, child) -> None:
        """Cancel one exact owner and persist only its verified terminal evidence."""
        current = self._repository.read_parent_journal(site, parent_task_id)
        if child.latest_attempt is None:
            if child.state == "PENDING":
                self._settle_pending_child(site, current, child.child_ref, cancel_only=True)
            return
        if child.state in _SETTLED_CHILD_OUTCOMES:
            return
        adapter = self._adapters[TracksideOpticalChildKind(child.identity.child_kind)]
        attempt = child.latest_attempt
        drained = adapter.cancel_parent_child(attempt.owner_task_id, attempt.owner_session_id)
        result = adapter.read_parent_child(attempt.owner_task_id, attempt.owner_session_id)
        if not _is_evidence(result):
            return
        self._verify_attempt_evidence(child, result)
        if result.outcome != "DRAIN_UNCONFIRMED" and (not drained or result.outcome not in _SETTLED_CHILD_OUTCOMES):
            return
        current = self._repository.read_parent_journal(site, parent_task_id)
        if child.state == "DRAIN_UNCONFIRMED" and result.outcome == "FAILED":
            self._repository.resolve_child_drain(
                site, parent_task_id, child.child_ref, attempt.number,
                expected_revision=current.revision,
            )
            return
        self._repository.finish_child_attempt(
            site, parent_task_id, child.child_ref, attempt.number,
            expected_revision=current.revision, outcome=result.outcome,
            fact_count=result.fact_count, raw_receipt_sha256=result.raw_receipt_sha256,
            receipt_refs=result.receipt_refs,
        )

    def recover(self, site, parent_task_id: int):
        """Reconcile persisted attempts. Never dispatch an owner after restart."""
        failures: list[tuple[str, Exception]] = []
        for child in self._repository.read_parent_children(site, parent_task_id):
            try:
                self._recover_child(site, parent_task_id, child)
            except Exception as exc:
                # A failed owner lookup must remain unresolved, but one broken
                # native adapter cannot prevent independent children from
                # reconciling their exact durable attempts.
                failures.append((child.child_ref, exc))
        if failures:
            child_ref, error = failures[0]
            raise RuntimeError(
                f"parent recovery incomplete for {len(failures)} child(s), first child {child_ref}"
            ) from error
        return self._repository.read_parent_journal(site, parent_task_id)

    def _recover_child(self, site, parent_task_id: int, child):
        """Reconcile one child without dispatching or inventing owner evidence."""
        current = self._repository.read_parent_journal(site, parent_task_id)
        if child.latest_attempt is None:
            if current.cancel_intent and child.state == "PENDING":
                return self._repository.finish_pending_child(
                    site, parent_task_id, child.child_ref,
                    expected_revision=current.revision, outcome="CANCELLED",
                )
            if child.state == "PENDING":
                return self._repository.finish_pending_child(
                    site, parent_task_id, child.child_ref,
                    expected_revision=current.revision, outcome="FAILED",
                )
            return current
        if child.state in _SETTLED_CHILD_OUTCOMES:
            return current
        adapter = self._adapters[TracksideOpticalChildKind(child.identity.child_kind)]
        attempt = child.latest_attempt
        try:
            evidence = adapter.read_parent_child(attempt.owner_task_id, attempt.owner_session_id)
        except LookupError:
            # The exact owner can still be durably ADMITTED after a cold
            # restart, with no terminal History row yet. Keep it unresolved.
            return current
        if getattr(attempt, "state", None) == "DRAIN_UNCONFIRMED":
            if _is_evidence(evidence):
                self._verify_attempt_evidence(child, evidence)
                if evidence.outcome == "FAILED":
                    current = self._repository.read_parent_journal(site, parent_task_id)
                    return self._repository.resolve_child_drain(
                        site, parent_task_id, child.child_ref, attempt.number,
                        expected_revision=current.revision,
                    )
            return current
        if not _is_evidence(evidence):
            adapter.cancel_unstarted_parent_child(attempt.owner_task_id, attempt.owner_session_id)
            evidence = adapter.read_parent_child(attempt.owner_task_id, attempt.owner_session_id)
        if not _is_evidence(evidence):
            return current
        self._verify_attempt_evidence(child, evidence)
        if evidence.outcome not in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"}:
            return current
        current = self._repository.read_parent_journal(site, parent_task_id)
        return self._repository.finish_child_attempt(
            site, parent_task_id, child.child_ref, attempt.number,
            expected_revision=current.revision, outcome=evidence.outcome,
            fact_count=evidence.fact_count, raw_receipt_sha256=evidence.raw_receipt_sha256,
            receipt_refs=evidence.receipt_refs,
        )

    def _verify_attempt_evidence(self, child, evidence: ParentChildEvidence) -> None:
        attempt = child.latest_attempt
        identity = child.identity
        if (evidence.task_id, evidence.session_id, evidence.source_id, evidence.generation_id) != (
            attempt.owner_task_id, attempt.owner_session_id, attempt.source_id, attempt.generation_id,
        ):
            raise ValueError("recovered evidence differs from the exact persisted owner attempt")
        if (evidence.operation, evidence.device_id, evidence.address_id, evidence.role) != (
            self._OWNER_OPERATIONS[TracksideOpticalChildKind(identity.child_kind)],
            identity.target_id, identity.address_id, identity.address_role,
        ):
            raise ValueError("recovered evidence differs from the frozen parent child identity")

    @staticmethod
    def _verify_evidence(identity: object, admitted: ParentChildAdmission, evidence: ParentChildEvidence) -> None:
        owner = admitted.admission
        if (
            type(evidence.task_id) is not int or type(evidence.session_id) is not int
            or (evidence.task_id, evidence.session_id, evidence.operation, evidence.source_id,
                evidence.generation_id, evidence.device_id, evidence.address_id, evidence.role)
            != (owner.task_id, owner.session_id, owner.operation, owner.source_id, owner.generation_id,
                owner.device_id, owner.address_id, owner.role)
            or (evidence.device_id, evidence.address_id, evidence.role)
            != (identity.target_id, identity.address_id, identity.address_role)
        ):
            raise ValueError("native evidence is not bound to the exact admitted parent child")
        if evidence.outcome in {"OBSERVED", "RAW_ONLY"}:
            if (type(evidence.raw_receipt_sha256) is not str or len(evidence.raw_receipt_sha256) != 64
                    or not evidence.receipt_refs):
                raise ValueError("successful parent child lacks typed Raw receipt evidence")


def _journal_with_revision(parent, revision: int):
    from dataclasses import replace

    if type(revision) is not int or revision != parent.revision + 1:
        raise ValueError("parent journal revision must advance exactly once")
    return replace(parent, revision=revision, aggregate_state="RUNNING")


def _has_selected_ap_on_ac(site, ac_id: int, ap_ids: list[int] | tuple[int, ...]) -> bool:
    with closing(site._open("static")) as db:
        return db.execute(
            """SELECT 1 FROM fit_ap_ac AS relation
               JOIN devices AS ap ON ap.device_id=relation.fit_ap_id AND ap.kind='fit_ap' AND ap.retired=0
               WHERE relation.ac_id=? AND relation.fit_ap_id IN (SELECT value FROM json_each(?))
               LIMIT 1""", (ac_id, dumps(ap_ids)),
        ).fetchone() is not None


def _ac_current_matches_attempt(site, identity, attempt) -> bool:
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current

    payload_digests = [ref.get("sha256") for ref in attempt.receipt_refs if ref.get("kind") == "raw_payload"]
    if len(payload_digests) != 1 or type(payload_digests[0]) is not str or attempt.raw_receipt_sha256 is None:
        return False
    with site.transaction_guard():
        current = read_fit_ap_resource_current(site, ac_id=identity.target_id, address_id=identity.address_id)
        if (current.get("status"), current.get("source_id"), current.get("generation_id"), current.get("evidence")) != (
            "observed", attempt.source_id, attempt.generation_id, payload_digests[0],
        ) or not current.get("items"):
            return False
        history = read_collection_history_task(site, attempt.owner_task_id)
        return history is not None and (
            history.session_id, history.operation, history.source_id, history.generation_id,
            history.device_id, history.address_id, history.role, history.outcome, history.observed_at_ns,
            history.fact_count, history.raw_receipt_sha256,
        ) == (
            attempt.owner_session_id, "AC_FIT_AP_RESOURCES", attempt.source_id, attempt.generation_id,
            identity.target_id, identity.address_id, identity.address_role, "OBSERVED", current["observed_at_ns"],
            len(current["items"]), attempt.raw_receipt_sha256,
        )


def _is_evidence(value: object) -> bool:
    return all(hasattr(value, name) for name in (
        "task_id", "session_id", "operation", "source_id", "generation_id", "device_id",
        "address_id", "role", "outcome", "fact_count", "raw_receipt_sha256", "receipt_refs",
    ))


__all__ = [
    "TracksideOpticalChildAdapter",
    "TracksideOpticalChildItem",
    "TracksideOpticalChildKind",
    "TracksideOpticalChildRef",
    "TracksideOpticalChildStart",
    "TracksideOpticalParentState",
    "TracksideOpticalParentService",
]
