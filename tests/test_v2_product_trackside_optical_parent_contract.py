from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_trackside_optical_parent import (
    TracksideOpticalChildItem,
    TracksideOpticalChildKind,
    TracksideOpticalChildRef,
    TracksideOpticalChildStart,
    TracksideOpticalParentService,
)


def _request(kind=TracksideOpticalChildKind.SWITCH_LLDP):
    if kind is TracksideOpticalChildKind.AC_RESOURCES:
        target = {"ac_id": "11", "address_id": "12", "role": "PRIMARY", "address": "192.0.2.11"}
    elif kind is TracksideOpticalChildKind.FIT_AP_OPTICAL:
        target = {"device_id": "21", "address_id": "22", "ac_id": "11", "role": "BACKUP", "address": "192.0.2.21"}
    else:
        target = {"device_id": "21", "address_id": "22", "role": "PRIMARY", "address": "192.0.2.21"}
    return TracksideOpticalChildStart(
        parent_id="parent-1",
        child_group_id="child-1",
        kind=kind,
        scope_snapshot_id="opaque-snapshot-from-D",
        site_id="site-1",
        launch_id="launch-1",
        targets=(target,),
    )


@pytest.mark.parametrize("kind", list(TracksideOpticalChildKind))
def test_child_start_accepts_each_exact_owner_target_shape(kind):
    request = _request(kind)
    assert request.kind is kind
    assert request.scope_snapshot_id == "opaque-snapshot-from-D"
    assert len(request.targets) == 1


def test_child_start_rejects_noncanonical_numeric_identity():
    request = _request(TracksideOpticalChildKind.AC_RESOURCES)
    target = dict(request.targets[0], ac_id="011")
    with pytest.raises(ValueError, match="canonical decimal"):
        TracksideOpticalChildStart(
            request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
            request.site_id, request.launch_id, (target,),
        )


def test_child_start_rejects_ambiguous_shape_or_duplicate_target():
    request = _request()
    with pytest.raises(ValueError, match="target shape"):
        TracksideOpticalChildStart(
            request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
            request.site_id, request.launch_id, ({**request.targets[0], "ap_name": "ambiguous"},),
        )
    with pytest.raises(ValueError, match="duplicate child target"):
        TracksideOpticalChildStart(
            request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
            request.site_id, request.launch_id, (request.targets[0], request.targets[0]),
        )


def test_ref_record_round_trip_preserves_exact_scope_target_and_receipts():
    request = _request(TracksideOpticalChildKind.FIT_AP_OPTICAL)
    ref = TracksideOpticalChildRef(
        request.parent_id, request.child_group_id, request.kind, request.scope_snapshot_id,
        request.site_id, request.launch_id, request.targets, "PARTIAL",
        items=(TracksideOpticalChildItem(
            target_key="21|22|BACKUP", state="FAILED", task_id="task-9",
            session_id="session-4", reason_code="capture_failed",
            receipt={"raw_receipt_sha256": "abc123"},
        ),),
        drain_confirmed=True,
        receipt={"terminal_receipt": "group-1"},
    )

    restored = TracksideOpticalChildRef.from_record(ref.to_record())
    restored.assert_matches(request)
    assert restored.items[0].task_id == "task-9"
    assert restored.items[0].receipt["raw_receipt_sha256"] == "abc123"
    assert restored.receipt["terminal_receipt"] == "group-1"
    assert restored.drain_confirmed is True


def test_ref_rejects_mismatched_parent_child_or_snapshot_scope():
    request = _request()
    ref = TracksideOpticalChildRef.pending(request)
    for changed in (
        {"parent_id": "other-parent"},
        {"child_group_id": "other-child"},
        {"scope_snapshot_id": "other-snapshot"},
    ):
        values = {
            "parent_id": ref.parent_id,
            "child_group_id": ref.child_group_id,
            "kind": ref.kind,
            "scope_snapshot_id": ref.scope_snapshot_id,
            "site_id": ref.site_id,
            "launch_id": ref.launch_id,
            "targets": ref.targets,
            "state": ref.state,
        }
        values.update(changed)
        with pytest.raises(ValueError, match="mismatched"):
            TracksideOpticalChildRef(**values).assert_matches(request)


@dataclass(frozen=True)
class _Parent:
    parent_task_id: int = 5
    site_id: int = 1
    revision: int = 0
    cancel_intent: bool = False
    aggregate_state: str = "PENDING"

    def restore_scope(self):
        return "frozen-scope"


@dataclass(frozen=True)
class _Admission:
    site_id: int = 1
    task_id: int = 20
    session_id: int = 21
    operation: str = "SWITCH_LLDP"
    source_id: int = 2
    generation_id: int = 3
    device_id: int = 10
    address_id: int = 11
    role: str = "PRIMARY"


@dataclass(frozen=True)
class _AttemptAdmission:
    admission: _Admission = _Admission()
    child_ref: str = "a" * 64
    attempt_number: int = 1
    parent_revision: int = 1


@dataclass(frozen=True)
class _Evidence:
    task_id: int = 20
    session_id: int = 21
    operation: str = "SWITCH_LLDP"
    source_id: int = 2
    generation_id: int = 3
    device_id: int = 10
    address_id: int = 11
    role: str = "PRIMARY"
    outcome: str = "OBSERVED"
    fact_count: int | None = 1
    raw_receipt_sha256: str | None = "b" * 64
    receipt_refs: tuple = ({"kind": "raw", "id": "raw-1", "sha256": "c" * 64},)


@dataclass(frozen=True)
class _Child:
    child_ref: str
    identity: object
    state: str
    latest_attempt: object | None = None


class _FakeRepository:
    def __init__(self, child_state="PENDING", latest_attempt=None):
        identity = SimpleNamespace(
            child_kind="SWITCH_LLDP", scope_target_id=10, target_id=10,
            resource_id=None, address_id=11, address_role="PRIMARY",
        )
        self.child = _Child(
            child_ref="a" * 64, identity=identity, state=child_state, latest_attempt=latest_attempt,
        )
        self.parent = _Parent(revision=1 if latest_attempt is not None else 0,
                              aggregate_state="RUNNING" if latest_attempt is not None else "PENDING")
        self.calls = []

    def read_parent_children(self, site, parent_task_id):
        return (self.child,)

    def read_parent_journal(self, site, parent_task_id):
        return self.parent

    def admit_parent_child_attempt(self, site, parent_task_id, child_ref, *, expected_revision, source_id, generation_id):
        self.calls.append(("admit", child_ref, expected_revision, source_id, generation_id))
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
        return _AttemptAdmission(parent_revision=self.parent.revision)

    def finish_child_attempt(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision, outcome, fact_count, raw_receipt_sha256, receipt_refs):
        self.calls.append(("finish", outcome, attempt_number, expected_revision))
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state=outcome)
        self.child = replace(self.child, state=outcome)
        return self.parent

    def finish_pending_child(self, site, parent_task_id, child_ref, *, expected_revision, outcome):
        self.calls.append(("finish-pending", outcome, expected_revision))
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state=outcome)
        self.child = replace(self.child, state=outcome)
        return self.parent

    def request_parent_cancel(self, site, parent_task_id, *, expected_revision):
        self.parent = replace(self.parent, revision=expected_revision + 1, cancel_intent=True)
        return self.parent

    def resolve_child_drain(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision):
        self.calls.append(("resolve-drain", child_ref, attempt_number, expected_revision))
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="FAILED")
        self.child = replace(self.child, state="FAILED")
        return self.parent


class _FakeAdapter:
    def __init__(self, *, fail_before_admit=False, evidence=None, drained=True, read_error=None):
        self.fail_before_admit = fail_before_admit
        self.evidence = evidence or _Evidence()
        self.drained = drained
        self.read_error = read_error
        self.dispatched = 0
        self.reads = 0

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        if self.fail_before_admit:
            raise ValueError("target preflight failed")
        admit(2, 3)
        return object()

    def dispatch_parent_child(self, prepared, *, stop_requested, ac_current_is_usable=None):
        if ac_current_is_usable is not None:
            assert ac_current_is_usable()
        self.dispatched += 1
        return self.evidence

    def read_parent_child(self, task_id, session_id):
        self.reads += 1
        if self.read_error is not None:
            raise self.read_error
        return self.evidence

    def cancel_parent_child(self, task_id, session_id):
        return self.drained

    def cancel_unstarted_parent_child(self, task_id, session_id):
        return True


def _parent_service(repository, adapter):
    return TracksideOpticalParentService(repository, {TracksideOpticalChildKind.SWITCH_LLDP: adapter})


def test_parent_start_uses_one_atomic_admission_and_records_exact_terminal_receipt():
    repository, adapter = _FakeRepository(), _FakeAdapter()
    parent, results = _parent_service(repository, adapter).start_pending(
        SimpleNamespace(site_id=1), repository.parent, "frozen-scope", request_id_factory=lambda: "d" * 32,
    )
    assert adapter.dispatched == 1
    assert [call[0] for call in repository.calls] == ["admit", "finish"]
    assert parent.aggregate_state == "OBSERVED"
    assert results[0].raw_receipt_sha256 == "b" * 64


@pytest.mark.parametrize("cancel_during_preparation", [False, True])
def test_parent_pre_admission_failure_terminalizes_without_inventing_owner(cancel_during_preparation):
    repository = _FakeRepository()

    class Adapter(_FakeAdapter):
        def prepare_parent_child_target(self, **kwargs):
            if cancel_during_preparation:
                repository.request_parent_cancel(None, repository.parent.parent_task_id, expected_revision=0)
            return super().prepare_parent_child_target(**kwargs)

    adapter = Adapter(fail_before_admit=True)
    parent, results = _parent_service(repository, adapter).start_pending(
        SimpleNamespace(site_id=1), repository.parent, "frozen-scope", request_id_factory=lambda: "d" * 32,
    )
    assert not results
    assert adapter.dispatched == 0
    outcome = "CANCELLED" if cancel_during_preparation else "FAILED"
    assert repository.calls == [("finish-pending", outcome, int(cancel_during_preparation))]
    assert parent.aggregate_state == outcome


def test_parent_dispatch_failure_does_not_strand_independent_pending_child():
    class _TwoChildRepository(_FakeRepository):
        def __init__(self):
            super().__init__()
            second_identity = SimpleNamespace(
                child_kind="SWITCH_PORT_INVENTORY", scope_target_id=12, target_id=12,
                resource_id=None, address_id=13, address_role="BACKUP",
            )
            self.second = _Child("b" * 64, second_identity, "PENDING")
            self.finished = []

        def read_parent_children(self, site, parent_task_id):
            return self.child, self.second

        def admit_parent_child_attempt(self, site, parent_task_id, child_ref, *, expected_revision, source_id, generation_id):
            child = next(item for item in (self.child, self.second) if item.child_ref == child_ref)
            operation = "SWITCH_LLDP" if child is self.child else "SWITCH_PORT_INVENTORY"
            admission = _Admission(
                operation=operation, source_id=source_id, generation_id=generation_id,
                device_id=child.identity.target_id, address_id=child.identity.address_id, role=child.identity.address_role,
            )
            self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
            return _AttemptAdmission(admission=admission, child_ref=child_ref, parent_revision=self.parent.revision)

        def finish_child_attempt(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision,
                                 outcome, fact_count, raw_receipt_sha256, receipt_refs):
            self.finished.append((child_ref, outcome))
            self.second = replace(self.second, state=outcome)
            self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
            return self.parent

    class _DispatchFailureAdapter(_FakeAdapter):
        def dispatch_parent_child(self, prepared, *, stop_requested):
            self.dispatched += 1
            raise OSError("native dispatch failed after exact admission")

    repository = _TwoChildRepository()
    failed = _DispatchFailureAdapter()
    healthy = _FakeAdapter(evidence=_Evidence(
        operation="SWITCH_PORT_INVENTORY", device_id=12, address_id=13, role="BACKUP",
    ))
    service = TracksideOpticalParentService(repository, {
        TracksideOpticalChildKind.SWITCH_LLDP: failed,
        TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: healthy,
    })

    with pytest.raises(OSError, match="native dispatch failed"):
        service.start_pending(
            SimpleNamespace(site_id=1), repository.parent, "frozen-scope",
            request_id_factory=lambda: "d" * 32,
        )

    assert failed.dispatched == healthy.dispatched == 1
    assert repository.child.state == "PENDING"
    assert repository.second.state == "OBSERVED"
    assert repository.finished == [("b" * 64, "OBSERVED")]


def test_cold_recovery_reads_exact_admission_and_never_dispatches_it_again():
    attempt = SimpleNamespace(number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3)
    repository, adapter = _FakeRepository("RUNNING", attempt), _FakeAdapter()
    service = _parent_service(repository, adapter)
    parent = service.recover(SimpleNamespace(site_id=1), 5)
    assert adapter.reads == 1
    assert adapter.dispatched == 0
    assert repository.calls == [("finish", "OBSERVED", 1, 1)]
    assert parent.aggregate_state == "OBSERVED"


def test_cold_recovery_continues_independent_children_after_one_owner_read_failure():
    first_attempt = SimpleNamespace(
        number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3,
    )
    second_attempt = SimpleNamespace(
        number=1, owner_task_id=30, owner_session_id=31, source_id=4, generation_id=5,
    )

    class _TwoChildRepository(_FakeRepository):
        def __init__(self):
            super().__init__("RUNNING", first_attempt)
            self.second = _Child(
                "b" * 64,
                SimpleNamespace(
                    child_kind="SWITCH_PORT_INVENTORY", scope_target_id=12, target_id=12,
                    resource_id=None, address_id=13, address_role="BACKUP",
                ),
                "RUNNING", second_attempt,
            )
            self.finished_children = []

        def read_parent_children(self, site, parent_task_id):
            return self.child, self.second

        def finish_child_attempt(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision,
                                 outcome, fact_count, raw_receipt_sha256, receipt_refs):
            self.finished_children.append((child_ref, outcome))
            self.second = replace(self.second, state=outcome)
            self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
            return self.parent

    repository = _TwoChildRepository()
    failed_adapter = _FakeAdapter(read_error=OSError("native owner history temporarily unavailable"))
    healthy_adapter = _FakeAdapter(evidence=_Evidence(
        task_id=30, session_id=31, operation="SWITCH_PORT_INVENTORY", source_id=4, generation_id=5,
        device_id=12, address_id=13, role="BACKUP",
    ))
    service = TracksideOpticalParentService(repository, {
        TracksideOpticalChildKind.SWITCH_LLDP: failed_adapter,
        TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: healthy_adapter,
    })

    with pytest.raises(RuntimeError, match="recovery incomplete"):
        service.recover(SimpleNamespace(site_id=1), 5)

    assert failed_adapter.reads == 1
    assert healthy_adapter.reads == 1
    assert repository.finished_children == [("b" * 64, "OBSERVED")]
    assert repository.child.state == "RUNNING"
    assert repository.second.state == "OBSERVED"
    assert repository.parent.aggregate_state == "RUNNING"


class _DependencyRepository:
    def __init__(self, scope):
        self.parent = _DependencyParent(71, 1, 0, False, scope)
        self.children = [
            _Child(
                "0" * 64,
                SimpleNamespace(child_kind="FIT_AP_OPTICAL", scope_target_id=21, target_id=21,
                                resource_id=30, address_id=22, address_role="PRIMARY"),
                "PENDING",
            ),
            _Child(
                "f" * 64,
                SimpleNamespace(child_kind="AC_RESOURCES", scope_target_id=21, target_id=30,
                                resource_id=None, address_id=31, address_role="PRIMARY"),
                "PENDING",
            ),
        ]
        self.calls = []

    def read_parent_journal(self, site, parent_task_id):
        return self.parent

    def read_parent_children(self, site, parent_task_id):
        return tuple(self.children)

    def admit_parent_child_attempt(self, site, parent_task_id, child_ref, *, expected_revision, source_id, generation_id):
        child = next(item for item in self.children if item.child_ref == child_ref)
        operation = "AC_FIT_AP_RESOURCES" if child.identity.child_kind == "AC_RESOURCES" else "FIT_AP_OPTICAL"
        admission = replace(
            _Admission(operation=operation, device_id=child.identity.target_id,
                       address_id=child.identity.address_id, role=child.identity.address_role),
            source_id=source_id, generation_id=generation_id,
        )
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
        return _AttemptAdmission(admission=admission, child_ref=child_ref, parent_revision=self.parent.revision)

    def finish_child_attempt(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision, outcome,
                             fact_count, raw_receipt_sha256, receipt_refs):
        self.calls.append(("finish", child_ref, outcome))
        old = next(item for item in self.children if item.child_ref == child_ref)
        attempt = SimpleNamespace(
            number=attempt_number, owner_task_id=20, owner_session_id=21,
            source_id=2, generation_id=3, state=outcome, outcome=outcome,
            raw_receipt_sha256=raw_receipt_sha256, receipt_refs=receipt_refs,
        )
        self.children[self.children.index(old)] = replace(old, state=outcome, latest_attempt=attempt)
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state=outcome)
        return self.parent

    def finish_pending_child(self, site, parent_task_id, child_ref, *, expected_revision, outcome):
        self.calls.append(("finish-pending", child_ref, outcome))
        old = next(item for item in self.children if item.child_ref == child_ref)
        self.children[self.children.index(old)] = replace(old, state=outcome)
        self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state=outcome)
        return self.parent


class _OperationAdapter(_FakeAdapter):
    def __init__(self, operation, device_id, address_id, *, outcome="OBSERVED"):
        super().__init__()
        self.evidence = replace(
            self.evidence, operation=operation, device_id=device_id, address_id=address_id,
            role="PRIMARY", outcome=outcome,
            fact_count=1 if outcome == "OBSERVED" else None,
            raw_receipt_sha256=("b" * 64) if outcome == "OBSERVED" else None,
            receipt_refs=({"kind": "raw_payload", "id": "raw-1", "sha256": "c" * 64},) if outcome == "OBSERVED" else (),
        )


@dataclass(frozen=True)
class _DependencyParent:
    parent_task_id: int
    site_id: int
    revision: int
    cancel_intent: bool
    scope: object
    aggregate_state: str = "PENDING"

    def restore_scope(self):
        return self.scope


@pytest.mark.parametrize("current_changes,ac_outcome,expected_fit_dispatch", [
    ({}, "OBSERVED", 1),
    ({"status": "absent"}, "OBSERVED", 0),
    ({"evidence": "b" * 64}, "OBSERVED", 0),
    ({"observed_at_ns": 102}, "OBSERVED", 0),
    ({"generation_id": 5}, "OBSERVED", 0),
    ({"items": []}, "OBSERVED", 0),
    ({}, "FAILED", 0),
])
def test_parent_starts_ac_before_fit_ap_and_requires_exact_ac_current(
    monkeypatch, current_changes, ac_outcome, expected_fit_dispatch,
):
    from netconsole.backend import v2_product_trackside_optical_parent
    from netconsole.repositories import v2_persistent_collection_tasks, v2_persistent_fit_ap_resources

    scope = SimpleNamespace(
        targets=(SimpleNamespace(device_id="21", kind="fit_ap", ac_id="30", ac_state="ready"),),
    )
    repository = _DependencyRepository(scope)
    ac_adapter = _OperationAdapter("AC_FIT_AP_RESOURCES", 30, 31, outcome=ac_outcome)
    fit_adapter = _OperationAdapter("FIT_AP_OPTICAL", 21, 22)
    monkeypatch.setattr(
        v2_product_trackside_optical_parent, "_has_selected_ap_on_ac",
        lambda site, ac_id, ap_ids: (ac_id, ap_ids) == (30, [21]),
    )
    monkeypatch.setattr(
        v2_persistent_fit_ap_resources, "read_fit_ap_resource_current",
        lambda site, *, ac_id, address_id: {
            "status": "observed", "source_id": 2, "generation_id": 3, "evidence": "c" * 64,
            "observed_at_ns": 101, "items": [{}], **current_changes,
        },
    )
    monkeypatch.setattr(
        v2_persistent_collection_tasks, "read_collection_history_task",
        lambda site, task_id: SimpleNamespace(
            session_id=21, operation="AC_FIT_AP_RESOURCES", source_id=2, generation_id=3,
            device_id=30, address_id=31, role="PRIMARY", outcome="OBSERVED", observed_at_ns=101,
            fact_count=1, raw_receipt_sha256="b" * 64,
        ),
    )
    service = TracksideOpticalParentService(repository, {
        TracksideOpticalChildKind.AC_RESOURCES: ac_adapter,
        TracksideOpticalChildKind.FIT_AP_OPTICAL: fit_adapter,
    })

    site = SimpleNamespace(site_id=1, transaction_guard=nullcontext)
    service.start_pending(site, repository.parent, scope, request_id_factory=lambda: "d" * 32)

    assert ac_adapter.dispatched == 1
    assert fit_adapter.dispatched == expected_fit_dispatch
    assert repository.calls[0][1:] == ("f" * 64, "OBSERVED" if ac_outcome == "OBSERVED" else "FAILED")
    fit_child = next(item for item in repository.children if item.identity.child_kind == "FIT_AP_OPTICAL")
    assert fit_child.state == ("OBSERVED" if expected_fit_dispatch else "FAILED")
    if not expected_fit_dispatch:
        assert fit_child.latest_attempt is None


def test_parent_evidence_must_match_exact_admission_identity():
    repository = _FakeRepository()
    adapter = _FakeAdapter(evidence=_Evidence(device_id=999))
    with pytest.raises(ValueError, match="exact admitted"):
        _parent_service(repository, adapter).start_pending(
            SimpleNamespace(site_id=1), repository.parent, "frozen-scope", request_id_factory=lambda: "d" * 32,
        )
    assert adapter.dispatched == 1
    assert [call[0] for call in repository.calls] == ["admit"]


def test_cancel_pending_parent_child_without_owner_or_receipt():
    repository, adapter = _FakeRepository(), _FakeAdapter()
    service = _parent_service(repository, adapter)
    parent = service.cancel(SimpleNamespace(site_id=1), 5)
    assert adapter.dispatched == 0
    assert repository.calls == [("finish-pending", "CANCELLED", 1)]
    assert parent.aggregate_state == "CANCELLED"


@pytest.mark.parametrize("operation", ["cancel", "recover"])
@pytest.mark.parametrize("state", ["OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"])
def test_parent_reconciliation_leaves_settled_children_untouched(operation, state):
    attempt = SimpleNamespace(
        number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3, state=state,
    )
    repository = _FakeRepository(state, attempt)
    service = _parent_service(repository, object())
    getattr(service, operation)(SimpleNamespace(site_id=1), 5)
    assert repository.child.state == state
    assert repository.calls == []


def test_cancel_records_only_unconfirmed_drain_without_terminal_receipt():
    attempt = SimpleNamespace(number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3)
    repository = _FakeRepository("RUNNING", attempt)
    adapter = _FakeAdapter(evidence=_Evidence(outcome="DRAIN_UNCONFIRMED", fact_count=None,
                                              raw_receipt_sha256=None, receipt_refs=()), drained=False)
    parent = _parent_service(repository, adapter).cancel(SimpleNamespace(site_id=1), 5)
    assert [call[0] for call in repository.calls] == ["finish"]
    assert repository.calls[0][1] == "DRAIN_UNCONFIRMED"
    assert parent.aggregate_state == "DRAIN_UNCONFIRMED"


def test_stop_continues_independent_children_after_one_owner_cancel_failure():
    first_attempt = SimpleNamespace(
        number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3,
    )
    second_attempt = SimpleNamespace(
        number=1, owner_task_id=30, owner_session_id=31, source_id=4, generation_id=5,
    )

    class _TwoChildRepository(_FakeRepository):
        def __init__(self):
            super().__init__("RUNNING", first_attempt)
            self.second = _Child(
                "b" * 64,
                SimpleNamespace(
                    child_kind="SWITCH_PORT_INVENTORY", scope_target_id=12, target_id=12,
                    resource_id=None, address_id=13, address_role="BACKUP",
                ),
                "RUNNING", second_attempt,
            )
            self.finished_children = []

        def read_parent_children(self, site, parent_task_id):
            return self.child, self.second

        def finish_child_attempt(self, site, parent_task_id, child_ref, attempt_number, *, expected_revision,
                                 outcome, fact_count, raw_receipt_sha256, receipt_refs):
            self.finished_children.append((child_ref, outcome, raw_receipt_sha256, receipt_refs))
            self.second = replace(self.second, state=outcome)
            self.parent = replace(self.parent, revision=expected_revision + 1, aggregate_state="RUNNING")
            return self.parent

    class _CancelFailureAdapter(_FakeAdapter):
        def cancel_parent_child(self, task_id, session_id):
            raise OSError("native owner cancellation temporarily unavailable")

    repository = _TwoChildRepository()
    failed_adapter = _CancelFailureAdapter()
    healthy_adapter = _FakeAdapter(evidence=_Evidence(
        task_id=30, session_id=31, operation="SWITCH_PORT_INVENTORY", source_id=4, generation_id=5,
        device_id=12, address_id=13, role="BACKUP",
    ))
    service = TracksideOpticalParentService(repository, {
        TracksideOpticalChildKind.SWITCH_LLDP: failed_adapter,
        TracksideOpticalChildKind.SWITCH_PORT_INVENTORY: healthy_adapter,
    })

    with pytest.raises(RuntimeError, match="stop incomplete"):
        service.cancel(SimpleNamespace(site_id=1), 5)

    assert failed_adapter.reads == 0
    assert healthy_adapter.reads == 1
    assert repository.child.state == "RUNNING"
    assert repository.second.state == "OBSERVED"
    assert repository.finished_children == [(
        "b" * 64, "OBSERVED", "b" * 64,
        ({"kind": "raw", "id": "raw-1", "sha256": "c" * 64},),
    )]
    assert repository.parent.cancel_intent is True


@pytest.mark.parametrize("outcome,expected_calls", [
    ("FAILED", ["resolve-drain"]),
    ("OBSERVED", []),
])
def test_recovery_resolves_only_drain_with_durable_failed_owner(outcome, expected_calls):
    attempt = SimpleNamespace(number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3,
                              state="DRAIN_UNCONFIRMED")
    repository = _FakeRepository("DRAIN_UNCONFIRMED", attempt)
    adapter = _FakeAdapter(evidence=_Evidence(outcome=outcome))
    parent = _parent_service(repository, adapter).recover(SimpleNamespace(site_id=1), 5)
    assert [call[0] for call in repository.calls] == expected_calls
    if outcome == "OBSERVED":
        assert parent.aggregate_state == "RUNNING"
    else:
        assert parent.aggregate_state == "FAILED"


def test_cold_recovery_keeps_owner_without_terminal_history_unresolved():
    attempt = SimpleNamespace(number=1, owner_task_id=20, owner_session_id=21, source_id=2, generation_id=3,
                              state="RUNNING")
    repository = _FakeRepository("RUNNING", attempt)
    adapter = _FakeAdapter(read_error=LookupError("owner has no terminal History evidence"))
    parent = _parent_service(repository, adapter).recover(SimpleNamespace(site_id=1), 5)
    assert adapter.reads == 1
    assert repository.calls == []
    assert repository.child.state == "RUNNING"
    assert parent.aggregate_state == "RUNNING"
