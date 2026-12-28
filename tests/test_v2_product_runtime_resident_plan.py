import pytest

from netconsole.backend.v2_product_runtime_resident_plan import (
    _canonical,
    _parse_event,
    _verify_transitions,
)
from netconsole.core.v2_unattended_plan_contract import plan_digest
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401


_METADATA = {
    "kind": "netconsole-v2-resident-unattended-plan",
    "schema": 1,
    "site_id": "7",
    "root_volume_id": "a" * 16,
    "root_file_id": "b" * 32,
    "static_file_id": "c" * 32,
    "site_schema": 1,
    "source_schema": 1,
}
_PLAN = {
    "site_id": 7,
    "syslog_enabled": False,
    "period_seconds": 60,
    "quick_ping": [{"device_id": 10, "address_id": 11}],
    "heartbeat": [],
    "mr_mesh_link": [],
}
_SOURCE_ID = 21
_GENERATION_ID = 22
_LAUNCH_ID = "d" * 32


def _event(action, sequence, previous_sha256, *, launch_id=_LAUNCH_ID):
    return {
        **_METADATA,
        "source_id": _SOURCE_ID,
        "generation_id": _GENERATION_ID,
        "plan": _PLAN,
        "plan_digest": plan_digest(_PLAN),
        "syslog_revision": None,
        "sequence": sequence,
        "previous_sha256": previous_sha256,
        "action": action,
        "launch_id": launch_id,
        "created_at_ns": sequence,
    }


def test_resident_plan_event_requires_exact_json_types_and_scope():
    event = _event("START_PENDING", 1, "0" * 64)
    parsed = _parse_event(_canonical(event), _METADATA, sequence=1, previous_sha256="0" * 64)
    assert parsed == event

    for mutation in (
        {"schema": True},
        {"sequence": True},
        {"site_schema": True},
        {"source_id": True},
        {"plan_digest": 4},
    ):
        with pytest.raises((ValueError, TypeError)):
            _parse_event(_canonical(event | mutation), _METADATA, sequence=1, previous_sha256="0" * 64)


def test_resident_plan_transition_requires_drain_gated_revocation():
    pending = _event("START_PENDING", 1, "0" * 64)
    active = _event("ACTIVE", 2, "1" * 64)
    claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="e" * 32)
    resumed = _event("ACTIVE", 4, "3" * 64, launch_id="e" * 32)
    stop = _event("STOP_REQUESTED", 5, "4" * 64, launch_id="e" * 32)
    revoked = _event("REVOKED", 6, "5" * 64, launch_id="e" * 32)
    _verify_transitions([pending, active, claim, resumed, stop, revoked])

    with pytest.raises(PermissionError, match="overlaps"):
        _verify_transitions([pending, _event("START_PENDING", 2, "1" * 64)])
    with pytest.raises(PermissionError, match="revocation"):
        _verify_transitions([pending, active, _event("REVOKED", 3, "2" * 64)])
    with pytest.raises(PermissionError, match="recovery claim"):
        _verify_transitions([pending, active, claim, _event("RECOVERY_CLAIM", 4, "3" * 64, launch_id="f" * 32)])
    with pytest.raises(PermissionError, match="recovery claim"):
        _verify_transitions([pending, _event("RECOVERY_CLAIM", 2, "1" * 64, launch_id="f" * 32)])
    with pytest.raises(PermissionError, match="revocation"):
        _verify_transitions([pending, active, _event("REVOKED", 3, "2" * 64)])
    with pytest.raises(PermissionError, match="overlaps"):
        _verify_transitions([pending, active, claim, resumed, stop, _event("START_PENDING", 6, "5" * 64)])


def test_resident_plan_history_survives_runtime_admission_reopen(monkeypatch, tmp_path, enrolled):
    from test_v2_product_runtime_heartbeat import runtime_site_fixture
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    owner, _, _, _, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    plan = _PLAN | {"site_id": owner.enrollment.site_id}
    monkeypatch.setattr(resident, "_protected_profile", protected)
    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    original_pin = resident._pin_raw_object

    def pin_event(control, path, held, **kwargs):
        handle, file_id = original_pin(control, path, held, **kwargs)
        if path.name.startswith("unattended-resident-plan-"):
            return handle, "d" * 32
        return handle, file_id

    def create_event(control, path, stack, forbidden):
        handle, _identity = control.api.create_empty_raw_slot(path, stack)
        control.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", create_event)
    owner.register_local_source(11, 22)
    with owner.hold_site() as (site, _, __), owner.hold_local_source(site) as source:
        identity = (source.source_id, source.generation_id)

    pending = owner.append_resident_plan_event(
        "START_PENDING", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1],
    )
    active = owner.append_resident_plan_event(
        "ACTIVE", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1], prior=pending,
    )
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    latest = reopened.read_resident_plan_intent()
    assert latest.action == "ACTIVE" and latest.plan_digest == plan_digest(plan)

    claim = reopened.append_resident_plan_event(
        "RECOVERY_CLAIM", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1], prior=latest,
    )
    with pytest.raises(PermissionError, match="event changed"):
        reopened.append_resident_plan_event(
            "RECOVERY_CLAIM", plan=plan, syslog_revision=None,
            source_id=identity[0], generation_id=identity[1], prior=latest,
        )
    with pytest.raises(PermissionError, match="revocation"):
        reopened.append_resident_plan_event(
            "REVOKED", plan=plan, syslog_revision=None,
            source_id=identity[0], generation_id=identity[1], prior=claim,
        )
