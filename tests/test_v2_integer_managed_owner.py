"""H2 synthetic checks for the mounted integer TEST owner seam."""

from threading import BoundedSemaphore, Event, Thread

import pytest

from netconsole.application.rail_transit import v2_integer_managed_owner as owner_module
from netconsole.application.rail_transit.v2_integer_managed_owner import (
    IntegerManagedCapacityFull, IntegerManagedOwner, IntegerManagedProfile, IntegerManagedStartUsed,
    IntegerManagedTask, IntegerManagedTestManifest, IntegerManagedWorkerNotStarted,
)
from netconsole.services.job_center.local_process_adapter import ProcessBudget


@pytest.fixture
def manifest_raw(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    return {
        "site_id": 1, "task_id": 2, "session_id": 3, "source_id": 4,
        "generation_id": 5, "device_id": 6, "address_id": 7,
        "task": "quick_ping", "profile": "quick_ping", "role": "PRIMARY",
        "launch_id": "launch", "start_capability": "a" * 48,
    }


def _manifest(
    raw,
    *,
    task=IntegerManagedTask.QUICK_PING,
    profile=IntegerManagedProfile.QUICK_PING,
):
    return IntegerManagedTestManifest.from_raw(
        raw,
        launch_id="launch",
        session_token="s" * 32,
        expected_task=task,
        expected_profile=profile,
    )


def test_manifest_requires_typed_profile_and_canonical_ids(manifest_raw):
    manifest = _manifest(manifest_raw)
    assert (manifest.task, manifest.profile, manifest.source_id, manifest.role) == (
        IntegerManagedTask.QUICK_PING, IntegerManagedProfile.QUICK_PING, 4, "PRIMARY",
    )

    cross_profile = {**manifest_raw, "profile": "heartbeat"}
    with pytest.raises(ValueError, match="task/profile"):
        _manifest(cross_profile)

    invalid_id = {**manifest_raw, "task_id": 0}
    with pytest.raises(ValueError, match="resource IDs"):
        _manifest(invalid_id)


def test_bad_authority_is_rejected_before_capture_or_thread_spawn(manifest_raw):
    called = []
    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=lambda: called.append("capture"),
        stop=lambda: None,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "FAILED",
        thread_name="h2-test-owner",
    )

    with pytest.raises(PermissionError, match="authority"):
        owner.start(["d" * 48])
    assert called == [] and owner.snapshot().state == "READY"


def test_shutdown_records_cancellation_and_confirms_child_drain(manifest_raw):
    started = Event()
    stopped = Event()

    def capture():
        started.set()
        assert stopped.wait(2)
        raise RuntimeError("synthetic cancellation")

    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=capture,
        stop=stopped.set,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED",
        thread_name="h2-test-owner",
    )
    owner.start(["a" * 48])
    assert started.wait(2)
    assert owner.stop_and_join()
    assert owner.snapshot().state == "CANCELLED"
    assert not owner.snapshot().drain_unconfirmed


def test_shutdown_keeps_unconfirmed_drain_evidence(manifest_raw):
    finished = []
    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=lambda: None,
        stop=lambda: None,
        child_exit_confirmed=lambda: False,
        on_completed=finished.append,
        on_failed=lambda _error: "FAILED",
        thread_name="h2-test-owner",
        native_process_budget=BoundedSemaphore(1),
    )
    owner.start(["a" * 48])
    assert not owner.stop_and_join()
    assert owner.snapshot().drain_unconfirmed
    assert owner.snapshot().state == "FAILED_UNCONFIRMED"
    assert finished == []


def test_stop_signal_wins_while_worker_start_is_blocked(manifest_raw, monkeypatch):
    worker_start_entered = Event()
    release_worker_start = Event()
    stopper_entered = Event()
    stop_called = Event()
    start_result = []
    stop_result = []

    class GatedWorker:
        def __init__(self, *, target, name, daemon):
            self._thread = Thread(target=target, name=name, daemon=daemon)

        def start(self):
            worker_start_entered.set()
            assert release_worker_start.wait(2)
            self._thread.start()

        def join(self, timeout):
            self._thread.join(timeout)

        def is_alive(self):
            return self._thread.is_alive()

    monkeypatch.setattr(owner_module, "Thread", GatedWorker)

    def capture():
        assert stop_called.is_set()
        raise RuntimeError("synthetic cancellation")

    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=capture,
        stop=stop_called.set,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED",
        thread_name="h2-test-owner",
    )

    def start_owner():
        try:
            start_result.append(owner.start(["a" * 48]))
        except Exception as error:  # noqa: BLE001 - report the worker thread failure below
            start_result.append(error)

    def stop_owner():
        stopper_entered.set()
        stop_result.append(owner.stop_and_join())

    starter = Thread(target=start_owner)
    stopper = Thread(target=stop_owner)
    starter.start()
    assert worker_start_entered.wait(2)
    stopper.start()
    assert stopper_entered.wait(2)
    try:
        assert stop_called.wait(2)
        assert owner.is_shutting_down()
        assert starter.is_alive()
    finally:
        release_worker_start.set()
        starter.join(2)
        stopper.join(2)

    assert not starter.is_alive() and not stopper.is_alive()
    assert start_result and start_result[0].state == "RUNNING"
    assert stop_result == [True]
    assert owner.snapshot().state == "CANCELLED"


def test_native_process_budget_refusal_preserves_authority_and_releases_on_terminal(manifest_raw):
    budget = BoundedSemaphore(1)
    holder_stop = Event()
    candidate_stop = Event()

    def cancelled_capture(stop_event):
        assert stop_event.wait(2)
        raise RuntimeError("synthetic cancellation")

    holder = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=lambda: cancelled_capture(holder_stop),
        stop=holder_stop.set,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED",
        thread_name="quick-ping-budget-holder",
        native_process_budget=budget,
    )
    candidate_raw = {
        **manifest_raw,
        "task_id": 12,
        "session_id": 13,
        "source_id": 14,
        "generation_id": 15,
        "device_id": 16,
        "address_id": 17,
        "task": "heartbeat",
        "profile": "heartbeat",
        "start_capability": "b" * 48,
    }
    candidate = IntegerManagedOwner(
        _manifest(
            candidate_raw,
            task=IntegerManagedTask.HEARTBEAT,
            profile=IntegerManagedProfile.HEARTBEAT,
        ),
        capture=lambda: cancelled_capture(candidate_stop),
        stop=candidate_stop.set,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED",
        thread_name="heartbeat-budget-candidate",
        native_process_budget=budget,
    )

    holder.start(["a" * 48])
    with pytest.raises(IntegerManagedCapacityFull, match="capacity"):
        candidate.start(["b" * 48])
    assert candidate.snapshot().state == "READY"

    assert holder.stop_and_join()
    candidate.start(["b" * 48])
    with pytest.raises(IntegerManagedStartUsed):
        candidate.start(["b" * 48])
    assert candidate.stop_and_join()


def test_shared_process_budget_rejects_peer_and_releases_after_confirmed_exit(manifest_raw):
    budget = ProcessBudget(limit=1)
    holder_stop = Event()
    candidate_stop = Event()

    def cancelled_capture(stop_event):
        assert stop_event.wait(2)
        raise RuntimeError("synthetic cancellation")

    holder = IntegerManagedOwner(
        _manifest(manifest_raw), capture=lambda: cancelled_capture(holder_stop), stop=holder_stop.set,
        child_exit_confirmed=lambda: True, on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED", thread_name="shared-budget-holder", process_budget=budget,
    )
    candidate_raw = {
        **manifest_raw, "task_id": 12, "session_id": 13, "source_id": 14, "generation_id": 15,
        "device_id": 16, "address_id": 17, "task": "heartbeat", "profile": "heartbeat",
        "start_capability": "b" * 48,
    }
    candidate = IntegerManagedOwner(
        _manifest(candidate_raw, task=IntegerManagedTask.HEARTBEAT, profile=IntegerManagedProfile.HEARTBEAT),
        capture=lambda: cancelled_capture(candidate_stop), stop=candidate_stop.set,
        child_exit_confirmed=lambda: True, on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED", thread_name="shared-budget-candidate", process_budget=budget,
    )

    holder.start(["a" * 48])
    with pytest.raises(IntegerManagedCapacityFull, match="全局 Worker 进程预算已满"):
        candidate.start(["b" * 48])
    assert candidate.snapshot().state == "READY"
    assert holder.stop_and_join()
    candidate.start(["b" * 48])
    assert candidate.stop_and_join()


@pytest.mark.parametrize("probe_fails", (False, True))
def test_unconfirmed_child_exit_blocks_peer_until_positive_owner_recheck(manifest_raw, probe_fails):
    budget = BoundedSemaphore(1)
    exited = Event()

    def confirm():
        if probe_fails and not exited.is_set():
            raise OSError("synthetic child probe unavailable")
        return exited.is_set()

    def capture():
        raise RuntimeError("worker ended but its native child might still live")

    holder = IntegerManagedOwner(
        _manifest(manifest_raw), capture=capture, stop=lambda: None,
        child_exit_confirmed=confirm, on_completed=lambda _: pytest.fail("claimed completion"),
        on_failed=lambda _: "FAILED", thread_name="quick-ping-unconfirmed-exit",
        native_process_budget=budget,
    )
    peer = IntegerManagedOwner(
        _manifest({**manifest_raw, "task": "heartbeat", "profile": "heartbeat", "start_capability": "b" * 48},
                  task=IntegerManagedTask.HEARTBEAT, profile=IntegerManagedProfile.HEARTBEAT),
        capture=lambda: None, stop=lambda: None, child_exit_confirmed=lambda: True,
        on_completed=lambda _: None, on_failed=lambda _: "FAILED", thread_name="heartbeat-retry",
        native_process_budget=budget,
    )
    holder.start(["a" * 48])
    assert not holder.stop_and_join()
    assert holder.snapshot().drain_unconfirmed
    with pytest.raises(IntegerManagedCapacityFull):
        peer.start(["b" * 48])
    assert peer.snapshot().state == "READY"
    exited.set()
    assert holder.stop_and_join()
    peer.start(["b" * 48])
    assert peer.stop_and_join()


def test_thread_start_failure_releases_capacity_to_another_owner(manifest_raw, monkeypatch):
    budget = BoundedSemaphore(1)

    def make_owner():
        return IntegerManagedOwner(
            _manifest(manifest_raw), capture=lambda: None, stop=lambda: None,
            child_exit_confirmed=lambda: True, on_completed=lambda _: None,
            on_failed=lambda _: "FAILED", thread_name="synthetic-thread-start",
            native_process_budget=budget,
        )

    class UnstartedThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            raise RuntimeError("synthetic thread did not start")

    broken = make_owner()
    with monkeypatch.context() as patch:
        patch.setattr(owner_module, "Thread", UnstartedThread)
        with pytest.raises(IntegerManagedWorkerNotStarted):
            broken.start(["a" * 48])
    assert broken.snapshot().state == "FAILED_UNCONFIRMED"
    peer = make_owner()
    peer.start(["a" * 48])
    assert peer.stop_and_join()


def test_implicit_old_manifest_is_only_for_explicitly_approved_quick_ping_mount(manifest_raw):
    raw = {key: value for key, value in manifest_raw.items() if key not in {"task", "profile"}}
    with pytest.raises(ValueError, match="manifest"):
        _manifest(raw)
    owner = IntegerManagedTestManifest.from_raw(
        raw, launch_id="launch", session_token="s" * 32,
        expected_task=IntegerManagedTask.QUICK_PING, expected_profile=IntegerManagedProfile.QUICK_PING,
        allow_existing_quick_ping_manifest=True,
    )
    assert owner.task is IntegerManagedTask.QUICK_PING and owner.profile is IntegerManagedProfile.QUICK_PING
    with pytest.raises(ValueError, match="manifest"):
        IntegerManagedTestManifest.from_raw(
            raw, launch_id="launch", session_token="s" * 32,
            expected_task=IntegerManagedTask.HEARTBEAT, expected_profile=IntegerManagedProfile.HEARTBEAT,
            allow_existing_quick_ping_manifest=True,
        )
