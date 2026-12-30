from types import SimpleNamespace

import pytest

from netconsole.backend.v2_catalog_ac_fit_ap_parent_child_adapter import (
    CatalogAcFitApParentChildAdapter,
)


class _Coordinator:
    def __init__(self, operation, evidence):
        self.operations = frozenset({operation})
        self.evidence = evidence
        self.native_prepared = None
        self.dispatched = None

    def prepare_parent_child_target(self, **kwargs):
        admission = kwargs["admit"](7, 8)
        owner = SimpleNamespace(_runtime_binding=SimpleNamespace(admission=admission))
        self.native_prepared = SimpleNamespace(request_id=kwargs["request_id"], owner=owner)
        return self.native_prepared

    def dispatch_parent_child(self, prepared, *, stop_requested):
        self.dispatched = prepared
        return self.evidence

    def read_parent_child(self, task_id, session_id):
        return self.evidence

    def cancel_parent_child(self, task_id, session_id):
        return True

    def cancel_unstarted_parent_child(self, task_id, session_id):
        return self.evidence


def _evidence(operation, *, task_id=101, session_id=102, outcome="OBSERVED", refs=None, digest=None):
    if refs is None and outcome in {"OBSERVED", "RAW_ONLY"}:
        refs = (
            {"kind": "raw_payload", "id": "raw-id", "sha256": "a" * 64},
            {"kind": "raw_receipt", "id": "receipt-id", "sha256": "c" * 64},
        )
    return SimpleNamespace(
        task_id=task_id, session_id=session_id, operation=operation, source_id=7, generation_id=8,
        device_id=21, address_id=31, role="PRIMARY", outcome=outcome, fact_count=1,
        raw_receipt_sha256=digest or ("c" * 64 if outcome in {"OBSERVED", "RAW_ONLY"} else None),
        receipt_refs=() if refs is None else refs,
    )


def _prepare(adapter, operation):
    kind = "AC_RESOURCES" if operation == "AC_FIT_AP_RESOURCES" else "FIT_AP_OPTICAL"
    identity = SimpleNamespace(
        child_kind=kind, target_id=21, address_id=31, address_role="PRIMARY", scope_target_id=21,
    )
    admission = SimpleNamespace(
        task_id=101, session_id=102, operation=operation, source_id=7, generation_id=8,
        device_id=21, address_id=31, role="PRIMARY", child_ref="d" * 64, attempt_number=1, parent_revision=2,
    )
    return adapter.prepare_parent_child_target(
        parent_task_id=99, child_ref="d" * 64, scope=object(), identity=identity, request_id="e" * 32,
        admit=lambda source_id, generation_id: admission,
    )


@pytest.mark.parametrize(
    "child_kind,operation",
    [("AC_RESOURCES", "AC_FIT_AP_RESOURCES"), ("FIT_AP_OPTICAL", "FIT_AP_OPTICAL")],
)
def test_adapter_dispatch_preserves_exact_integer_task_and_raw_receipt(child_kind, operation):
    coordinator = _Coordinator(operation, _evidence(operation))
    adapter = CatalogAcFitApParentChildAdapter(coordinator, child_kind)
    prepared = _prepare(adapter, operation)

    result = adapter.dispatch_parent_child(prepared)

    assert coordinator.dispatched is prepared.native_prepared
    assert (result.task_id, result.session_id, result.operation) == (101, 102, operation)
    assert result.raw_receipt_sha256 == "c" * 64
    assert {item["kind"] for item in result.receipt_refs} == {"raw_payload", "raw_receipt"}
    assert adapter._prepared == {}
    assert adapter._identities == {}
    assert adapter.read_parent_child(101, 102) is result


@pytest.mark.parametrize(
    "evidence",
    [
        _evidence("FIT_AP_OPTICAL", task_id=999),
        _evidence("FIT_AP_OPTICAL", session_id=999),
        _evidence("FIT_AP_OPTICAL", outcome="DRAIN_UNCONFIRMED"),
        _evidence("FIT_AP_OPTICAL", refs=()),
        _evidence("FIT_AP_OPTICAL", digest="bad"),
    ],
)
def test_adapter_rejects_nonterminal_or_incomplete_fit_ap_evidence(evidence):
    coordinator = _Coordinator("FIT_AP_OPTICAL", evidence)
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")

    with pytest.raises(PermissionError):
        adapter.dispatch_parent_child(prepared)


@pytest.mark.parametrize(
    "outcome,fact_count",
    [("OBSERVED", None), ("OBSERVED", -1), ("RAW_ONLY", -1)],
)
def test_adapter_rejects_success_evidence_with_invalid_fact_count(outcome, fact_count):
    evidence = _evidence("FIT_AP_OPTICAL", outcome=outcome)
    evidence.fact_count = fact_count
    coordinator = _Coordinator("FIT_AP_OPTICAL", evidence)
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")

    with pytest.raises(PermissionError, match="invalid fact count"):
        adapter.dispatch_parent_child(prepared)


@pytest.mark.parametrize("field,value", [
    ("source_id", 70),
    ("generation_id", 80),
    ("device_id", 210),
    ("address_id", 310),
    ("role", "BACKUP"),
])
@pytest.mark.parametrize("read_result", [False, True], ids=["dispatch", "read"])
def test_adapter_rejects_evidence_identity_drift(field, value, read_result):
    evidence = _evidence("FIT_AP_OPTICAL")
    setattr(evidence, field, value)
    coordinator = _Coordinator("FIT_AP_OPTICAL", evidence)
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")

    with pytest.raises(PermissionError, match="result identity differs"):
        if read_result:
            adapter.read_parent_child(101, 102)
        else:
            adapter.dispatch_parent_child(prepared)


@pytest.mark.parametrize("read_result", [False, True], ids=["dispatch", "read"])
def test_adapter_rejects_raw_receipt_reference_digest_drift(read_result):
    evidence = _evidence(
        "FIT_AP_OPTICAL",
        refs=(
            {"kind": "raw_payload", "id": "raw-id", "sha256": "a" * 64},
            {"kind": "raw_receipt", "id": "receipt-id", "sha256": "b" * 64},
        ),
    )
    coordinator = _Coordinator("FIT_AP_OPTICAL", evidence)
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")

    with pytest.raises(PermissionError, match="receipt digest differs"):
        if read_result:
            adapter.read_parent_child(101, 102)
        else:
            adapter.dispatch_parent_child(prepared)


def test_adapter_rejects_cross_kind_binding_and_forged_prepared_object():
    coordinator = _Coordinator("AC_FIT_AP_RESOURCES", _evidence("AC_FIT_AP_RESOURCES"))
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "AC_RESOURCES")
    prepared = _prepare(adapter, "AC_FIT_AP_RESOURCES")

    with pytest.raises(PermissionError, match="exact prepared"):
        adapter.dispatch_parent_child(SimpleNamespace(**{
            name: getattr(prepared, name) for name in prepared.__dataclass_fields__
        }))
    with pytest.raises(PermissionError, match="child kind"):
        adapter.prepare_parent_child_target(
            parent_task_id=99, child_ref="d" * 64, scope=object(),
            identity=SimpleNamespace(child_kind="FIT_AP_OPTICAL"), request_id="f" * 32, admit=lambda *_: None,
        )


def test_adapter_releases_retained_owner_after_later_terminal_read():
    coordinator = _Coordinator("AC_FIT_AP_RESOURCES", _evidence("AC_FIT_AP_RESOURCES"))
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "AC_RESOURCES")
    prepared = _prepare(adapter, "AC_FIT_AP_RESOURCES")

    def interrupted_dispatch(_prepared, *, stop_requested):
        raise RuntimeError("dispatch interrupted")

    coordinator.dispatch_parent_child = interrupted_dispatch

    with pytest.raises(RuntimeError, match="dispatch interrupted"):
        adapter.dispatch_parent_child(prepared)
    assert adapter._prepared == {(101, 102): prepared}

    result = adapter.read_parent_child(101, 102)

    assert result.outcome == "OBSERVED"
    assert adapter._prepared == {}


def test_adapter_preserves_unconfirmed_drain_for_parent_recovery():
    evidence = _evidence(
        "FIT_AP_OPTICAL", outcome="DRAIN_UNCONFIRMED", refs=(), digest=None,
    )
    evidence.fact_count = None
    coordinator = _Coordinator("FIT_AP_OPTICAL", evidence)
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")

    result = adapter.dispatch_parent_child(prepared)

    assert result.outcome == "DRAIN_UNCONFIRMED"
    assert adapter._prepared[(101, 102)] is prepared
    assert adapter.read_parent_child(101, 102) == result
    assert adapter._prepared[(101, 102)] is prepared


def test_adapter_prunes_only_exact_terminal_native_owner_bindings():
    coordinator = _Coordinator("AC_FIT_AP_RESOURCES", _evidence("AC_FIT_AP_RESOURCES"))
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "AC_RESOURCES")
    prepared = _prepare(adapter, "AC_FIT_AP_RESOURCES")
    owner = prepared.native_prepared.owner
    owner.unattended_state = "IDLE"
    owner.task_snapshot = lambda: {
        "status": "READ",
        "tasks": [{
            "task_id": "101", "session_id": "102",
            "operation": "AC_FIT_AP_RESOURCES", "state": "COMPLETED",
        }],
    }

    adapter._prune_terminal_bindings()

    assert adapter._prepared == {}
    assert adapter._identities == {}


def test_adapter_retains_unconfirmed_owner_when_binding_capacity_is_full(monkeypatch):
    from netconsole.backend import v2_catalog_ac_fit_ap_parent_child_adapter as adapter_module

    monkeypatch.setattr(adapter_module, "_MAX_RETAINED_BINDINGS", 1)
    coordinator = _Coordinator("FIT_AP_OPTICAL", _evidence("FIT_AP_OPTICAL", outcome="DRAIN_UNCONFIRMED"))
    adapter = CatalogAcFitApParentChildAdapter(coordinator, "FIT_AP_OPTICAL")
    prepared = _prepare(adapter, "FIT_AP_OPTICAL")
    coordinator.evidence.fact_count = None

    with pytest.raises(RuntimeError, match="Owner retention is full"):
        _prepare(adapter, "FIT_AP_OPTICAL")

    assert adapter._prepared[(prepared.task_id, prepared.session_id)] is prepared
