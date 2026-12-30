from threading import Event, Lock, current_thread

import pytest

from netconsole.backend.v2_persistent_unattended import UnattendedCycleOwner


@pytest.mark.parametrize("stop_plan", [True, False], ids=["local-stop", "launch-stop"])
def test_stop_before_round_admission_does_not_start_round(stop_plan: bool) -> None:
    launch_stop = Event()
    plan_stop = Event()
    worker_entering = Event()
    release_worker = Event()
    owner = UnattendedCycleOwner(launch_stop)
    test_thread = current_thread()
    lock = Lock()
    executed = Event()

    class PauseBeforeFirstWorkerLock:
        def __enter__(self):
            if current_thread() is not test_thread and not worker_entering.is_set():
                worker_entering.set()
                release_worker.wait(timeout=5)
            lock.acquire()

        def __exit__(self, *_exc):
            lock.release()

    def execute_round():
        executed.set()
        return [], None

    owner._lock = PauseBeforeFirstWorkerLock()
    owner.start(60, execute_round, local_stop=plan_stop)
    try:
        assert worker_entering.wait(timeout=5)
        if stop_plan:
            owner.request_local_stop(owner.snapshot()["generation"])
        else:
            launch_stop.set()
    finally:
        release_worker.set()
        owner._thread.join(timeout=5)

    assert not owner.active
    if stop_plan:
        assert owner.confirm_local_stop()
    stopped = owner.snapshot()
    assert not executed.is_set()
    assert stopped["state"] == "STOPPED"
    assert stopped["rounds_started"] == stopped["rounds_completed"] == 0


@pytest.mark.parametrize("resume", [True, False], ids=["capacity-restored", "stop-while-held"])
def test_round_wait_keeps_same_generation_without_advancing_round_counts(resume):
    plan_stop, held, release, executed = Event(), Event(), Event(), Event()
    owner = UnattendedCycleOwner(Event())

    def await_round_admission():
        held.set()
        assert release.wait(5)

    def execute_round():
        executed.set()
        return [], None

    owner.start(60, execute_round, local_stop=plan_stop, await_round_admission=await_round_admission)
    try:
        assert held.wait(5)
        waiting = owner.snapshot()
        assert waiting["active"] and waiting["state"] == "WAITING" and waiting["fault"] is None
        assert waiting["rounds_started"] == waiting["rounds_completed"] == 0
        if resume:
            release.set()
            assert executed.wait(5)
        owner.request_local_stop(waiting["generation"])
    finally:
        plan_stop.set()
        release.set()
        owner._thread.join(timeout=5)

    assert owner.confirm_local_stop()
    stopped = owner.snapshot()
    assert stopped["generation"] == waiting["generation"] and stopped["state"] == "STOPPED"
    assert stopped["rounds_started"] == int(resume)
    assert executed.is_set() == resume


@pytest.mark.parametrize("failure", ["round", "renewal", "startup"])
def test_failed_cycle_keeps_exact_local_stop_until_confirmed(monkeypatch, failure):
    owner = UnattendedCycleOwner(Event())
    plan_stop = Event()
    fault = {
        "round": "HEARTBEAT_WINDOW_FAILED",
        "renewal": "SYSLOG_RUNTIME_UNCONFIRMED",
        "startup": "WORKER_START_FAILED",
    }[failure]

    def execute_round():
        return [], fault if failure == "round" else None

    def check_renewal():
        return fault if failure == "renewal" else None

    if failure == "startup":
        def fail_start(_thread):
            raise RuntimeError("worker unavailable")

        with monkeypatch.context() as startup:
            startup.setattr("netconsole.backend.v2_persistent_unattended.Thread.start", fail_start)
            with pytest.raises(RuntimeError, match="worker unavailable"):
                owner.start(1, execute_round, local_stop=plan_stop, check_renewal=check_renewal)
    else:
        owner.start(1, execute_round, local_stop=plan_stop, check_renewal=check_renewal)
        owner._thread.join(timeout=5)

    failed = owner.snapshot()
    generation = failed["generation"]
    assert failed["state"] == "FAILED" and failed["fault"] == fault
    assert not failed["active"] and failed["local_stop_available"]
    assert owner.reserved and not owner.confirm_local_stop()
    with pytest.raises(ValueError, match="finite plan no longer selected"):
        owner.request_local_stop(generation + 1)
    with pytest.raises(RuntimeError, match="already active or stopping"):
        owner.start(1, execute_round)
    assert not plan_stop.is_set()

    owner.request_local_stop(generation)
    assert plan_stop.is_set()
    assert owner.reserved and owner.snapshot()["state"] == "STOPPING"
    assert owner.confirm_local_stop()
    stopped = owner.snapshot()
    assert stopped["state"] == "STOPPED" and stopped["fault"] == fault
    assert not stopped["local_stop_available"] and not owner.reserved
    with pytest.raises(ValueError, match="finite plan no longer selected"):
        owner.request_local_stop(generation)


def test_native_absolute_round_counts_preserve_skipped_prefix_and_fault():
    owner = UnattendedCycleOwner(Event())
    plan_stop = Event()
    observations = iter(((2, 0, None), (3, 2, None), (3, 2, "MR_MESH_ROUND_INCOMPLETE")))
    owner.start(5, observe_rounds=lambda: next(observations), local_stop=plan_stop)
    owner._thread.join(timeout=5)

    failed = owner.snapshot()
    assert not owner.active
    assert failed["state"] == "FAILED" and failed["fault"] == "MR_MESH_ROUND_INCOMPLETE"
    assert failed["rounds_started"] == 3 and failed["rounds_completed"] == 2
    assert failed["local_stop_available"] and owner.reserved


def test_failed_mixed_start_keeps_the_admission_results_after_drain():
    owner = UnattendedCycleOwner(Event())
    plan_stop = Event()
    owner.start(5, lambda: ([], "RESIDENT_ADMISSION_UNCONFIRMED"), local_stop=plan_stop)
    owner._thread.join(timeout=5)
    generation = owner.snapshot()["generation"]
    results = [{"owner": "syslog", "status": "ACCEPTED"}, {"owner": "ac_mesh_link", "status": "UNCONFIRMED"}]
    owner.retain_start_failure(generation, results)
    owner.request_local_stop(generation)
    assert owner.snapshot()["state"] == "STOPPING"
    assert owner.confirm_local_stop()
    drained = owner.snapshot()
    assert drained["state"] == "FAILED" and drained["last_results"] == results
    assert not drained["local_stop_available"] and not owner.reserved
    assert owner.drained_failed_start(generation)
    assert not owner.drained_failed_start(generation + 1)
