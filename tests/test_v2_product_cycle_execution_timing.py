from threading import Event, Thread
from time import monotonic, sleep, time_ns
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_mesh_cycle as mesh
from netconsole.backend.v2_persistent_unattended import UnattendedCycleOwner


def _wait_for_timed_snapshot(owner):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        snapshot = owner.snapshot()
        if snapshot["next_eligible_time_ns"] is not None:
            return snapshot
        sleep(.01)
    raise AssertionError(owner.snapshot())


def _assert_round_timing(snapshot, started_at):
    last_run = int(snapshot["last_execution_time_ns"])
    next_due = int(snapshot["next_eligible_time_ns"])
    assert started_at <= last_run <= time_ns()
    assert next_due >= last_run + 1_000_000_000
    assert snapshot["last_execution_round"] == 1
    assert snapshot["rounds_started"] == snapshot["rounds_completed"] == 1


def test_unattended_timer_does_not_turn_resource_wait_into_next_execution():
    local_stop = Event()
    awaiting_capacity, release_capacity = Event(), Event()
    owner = UnattendedCycleOwner(Event())
    admissions = 0
    executions = 0
    results = [{"owner": "switch", "status": "COMPLETED"}]

    def await_admission():
        nonlocal admissions
        admissions += 1
        if admissions == 2:
            awaiting_capacity.set()
            assert release_capacity.wait(5)
        return None

    def run_round():
        nonlocal executions
        executions += 1
        return results, None

    started_at = time_ns()
    owner.start(1, run_round, local_stop=local_stop, await_round_admission=await_admission)
    try:
        timed = _wait_for_timed_snapshot(owner)
        _assert_round_timing(timed, started_at)
        assert timed["last_results"] == results == timed["last_execution_results"]
        assert awaiting_capacity.wait(5)
        held = owner.snapshot()
        assert held["state"] == "WAITING"
        assert held["next_eligible_time_ns"] is None
        assert held["rounds_started"] == held["rounds_completed"] == 1
        assert held["last_execution_time_ns"] == timed["last_execution_time_ns"]
        owner.request_local_stop(held["generation"])
        assert owner.snapshot()["next_eligible_time_ns"] is None
    finally:
        local_stop.set()
        release_capacity.set()
        owner._thread.join(timeout=5)
    assert owner.confirm_local_stop()
    assert executions == 1
    assert owner.snapshot()["last_execution_round"] == 1


def test_unattended_observer_has_no_independent_timer():
    local_stop = Event()
    owner = UnattendedCycleOwner(Event())
    observations = iter(((2, 1, None), (2, 1, "MR_MESH_ROUND_INCOMPLETE")))
    owner.start(1, observe_rounds=lambda: next(observations), local_stop=local_stop)
    owner._thread.join(timeout=5)
    state = owner.snapshot()
    assert not state["active"] and state["state"] == "FAILED"
    assert state["rounds_completed"] == 1
    assert state["last_execution_round"] is None
    assert state["last_execution_time_ns"] is None and state["next_eligible_time_ns"] is None


def test_native_mesh_time_follows_existing_member_wait_and_capacity_gate(monkeypatch):
    target = mesh.MeshCycleTarget("1", "2", "PRIMARY", "192.0.2.1")
    evidence = {"task_id": "4", "session_id": "5", "outcome": "OBSERVED", "fact_count": 1,
                "raw_receipt_sha256": "c" * 64, "observed_at_ns": "123"}
    capture_result = {"status": "observed", "task_id": "4", "session_id": "5", "count": 1,
                      "raw_receipt_sha256": "c" * 64}
    awaiting_capacity, release_capacity = Event(), Event()
    scheduler = object()
    site = SimpleNamespace(active=lambda: True)
    scopes = []

    def prepare(_token, device, address, dispatch, *, radio):
        scopes.append((device, address, dispatch, radio))
        return {"role": target.role, "address": target.address}, object()

    coordinator = SimpleNamespace(_admission=object(), operation="MR_MESH_LINK", prepare_cycle=prepare,
                                  provide=lambda *_args: None, release_cycle=lambda _token: None)
    owner = mesh.ProductMeshCycle(coordinator, scheduler, site)
    owner._begin("a" * 32, target, 1, object(), None, None)
    store = SimpleNamespace(resolve=lambda *_args, **_kwargs: SimpleNamespace(port=22, username="test", password="test"))
    monkeypatch.setattr(owner, "_credential", lambda *_args: "key")
    monkeypatch.setattr(owner, "_prove_terminal_after_dispatch", lambda *_args: evidence)
    monkeypatch.setattr(mesh, "run_native_finite_ssh_collection", lambda *_args, **_kwargs: capture_result)

    def wait_for_capacity(_scheduler, stop, _active):
        if scopes:
            awaiting_capacity.set()
            assert release_capacity.wait(5)
        return not stop.is_set()

    monkeypatch.setattr(mesh, "wait_for_catalog_connection_capacity", wait_for_capacity)
    worker = Thread(target=owner._run, args=(target, 1, store, "key", object()), daemon=True)
    started_at = time_ns()
    worker.start()
    try:
        timed = _wait_for_timed_snapshot(owner)
        _assert_round_timing(timed, started_at)
        assert timed["last"] == evidence
        assert awaiting_capacity.wait(5)
        held = owner.snapshot()
        assert held["next_eligible_time_ns"] is None
        assert held["rounds_started"] == held["rounds_completed"] == 1
        owner.stop()
    finally:
        owner._stop.set()
        release_capacity.set()
        worker.join(timeout=5)
    stopped = owner.snapshot()
    assert not stopped["active"] and stopped["state"] == "stopped"
    assert stopped["last_execution_time_ns"] == timed["last_execution_time_ns"]
    assert stopped["next_eligible_time_ns"] is None and len(scopes) == 1


def test_exact_resident_snapshot_rejects_other_pending_records_and_manual_replacement():
    owner = UnattendedCycleOwner(Event())
    pending_sha, wrong_sha = "a" * 64, "b" * 64
    local_stop = Event()
    results = [{"owner": "switch", "status": "COMPLETED"}]
    assert owner.resident_snapshot(pending_sha) is None
    with pytest.raises(ValueError, match="pending identity"):
        owner.start(60, lambda: (results, None), resident_pending_sha256=42)

    owner.start(60, lambda: (results, None), local_stop=local_stop, resident_pending_sha256=pending_sha)
    try:
        snapshot = _wait_for_timed_snapshot(owner)
        assert owner.resident_snapshot(pending_sha) == snapshot
        assert owner.resident_snapshot(wrong_sha) is None
        assert pending_sha not in repr(snapshot)
        owner.request_local_stop(snapshot["generation"])
        assert owner.resident_snapshot(pending_sha)["next_eligible_time_ns"] is None
    finally:
        local_stop.set()
        owner._thread.join(timeout=5)
    assert owner.confirm_local_stop()
    assert owner.resident_snapshot(pending_sha)["last_execution_results"] == results

    owner.start(60, lambda: ([], "START_FAILED"))
    owner._thread.join(timeout=5)
    assert owner.resident_snapshot(pending_sha) is None
    assert owner.snapshot()["last_execution_results"] == []


def test_unattended_empty_fault_keeps_prior_execution_result_bound_to_round():
    owner = UnattendedCycleOwner(Event())
    results = [{"owner": "switch", "status": "COMPLETED"}]
    rounds = iter(((results, None), ([], "RESOURCE_HOLD")))
    owner.start(1, lambda: next(rounds))
    owner._thread.join(timeout=5)
    state = owner.snapshot()
    assert not state["active"] and state["state"] == "FAILED"
    assert state["rounds_started"] == 2 and state["rounds_completed"] == 1
    assert state["last_results"] == [] and state["last_execution_results"] == results
    assert state["last_execution_round"] == 1 and state["last_execution_time_ns"] is not None
    assert state["next_eligible_time_ns"] is None


def test_native_mesh_group_retains_member_round_numbers_and_earliest_eligibility():
    coordinator = SimpleNamespace(_admission=object())
    group = mesh.ProductMeshCycleGroup(coordinator, object(), SimpleNamespace(active=lambda: True))
    group._cycle_id = "a" * 32
    group._members = group._slots
    now = time_ns()
    for position, member in enumerate(group._members, start=1):
        target = mesh.MeshCycleTarget(str(position), "3", "PRIMARY", f"192.0.2.{position}")
        member._begin(group._cycle_id, target, 60, object(), None, None)
        member._state = "waiting"
        member._record_round_result({"task_id": str(position + 4)})
        member._next_eligible = (monotonic() + 60, str(now + position * 1_000_000_000))

    snapshot = group.snapshot()
    assert snapshot["next_eligible_time_ns"] == str(now + 1_000_000_000)
    assert snapshot["last_execution_round"] is None and snapshot["last"] is None
    assert [member["last_execution_round"] for member in snapshot["members"]] == [1, 1]
    assert [member["last"]["task_id"] for member in snapshot["members"]] == ["5", "6"]
    group._slots[0]._stop.set()
    assert group.snapshot()["next_eligible_time_ns"] == str(now + 2_000_000_000)
    group._slots[1]._stop.set()
    assert group.snapshot()["next_eligible_time_ns"] is None
